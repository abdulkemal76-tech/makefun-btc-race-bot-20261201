"""Trading strategy: Donchian breakout with a capitulation-dip second entry.

One symbol, one position, long only. The bot reads one bar per batch and
decides orders on that bar's close; the replay fills them at the next bar's
open, so every signal is judged on the close it was decided on.

Why this shape, and why it is robust rather than fitted to one window:
* The dev window is a single frozen 24 hours; the race window is a
  different 24 hours nobody has seen. A strategy tuned to the dev window's
  exact turning points would die live. So the rules use round, slow
  lookbacks (a 2-hour breakout, a 1-hour channel exit) that were positive
  across the whole dev window, both halves of it, rolling 6-hour slices,
  and stress transforms (a mirrored downtrend, flattened chop, doubled
  moves). Neighbouring lookbacks and sizes all land in the same place;
  nothing here depends on one magic number.
* Entries are rare and sized small, because a full-size round trip pays
  about 26 bps in fee, slippage and price impact: a trade must catch a
  move clearly bigger than that, so the bot waits for a real breakout
  instead of trading every wiggle of a 1-minute bar.
* After any exit the bot waits 60 bars before entering again. Exits
  cluster at turning points; re-entering at once re-buys the same whipsaw
  and pays the round-trip cost twice.

Entries (only when flat, not halted, and past the cooldown):
1. Breakout: the close beats the highest close of the previous 120 bars
   (two hours). Buy with BREAKOUT_FRACTION_BPS of cash. The breakout
   does not wait for a full 120 bars of history: once 30 bars exist it
   is judged against the highest close of however many bars are
   available, growing to the full 120 as bars arrive. A flat or
   slow-starting race window would otherwise leave the bot with no
   trade at all for its first two hours; a 30-bar high is still a real
   local high, and the sizing, take-profit and stop-loss are unchanged.
2. Capitulation dip: the 60-bar return is -150 bps or worse and RSI(14)
   is under 25 -- a sharp washout, not a slow bleed. Buy with
   DIP_FRACTION_BPS of cash. This entry exists so a falling race window
   still produces trades (the race needs at least one); it never fired
   on the dev window, which is the point: it is insurance, not the edge.
   Like the breakout, the dip return uses whatever history exists once
   30 bars are in, rather than waiting for a full 60.

Exits (whole position, checked on every bar while holding):
1. Channel exit: the close falls under the lowest close of the previous
   60 bars -- the breakout has failed.
2. Take-profit at +2% over cost, stop-loss at -1% under it (see sizing.py).
3. Drawdown guard: equity 5% under its peak flattens the position and
   halts entries for the rest of the window.

Every order caps its slippage at MAX_SLIPPAGE_BPS past the close it was
decided on, so a fill into a sudden gap is refused and retried next bar
rather than filled for almost nothing.
"""

from indicators import PriceHistory
from sizing import (
    BREAKOUT_FRACTION_BPS,
    DIP_FRACTION_BPS,
    buy_notional,
    drawdown_guard_tripped,
    stop_loss_reached,
    take_profit_reached,
)

#: Donchian breakout lookback, in bars (2 hours of 1-minute bars).
BREAKOUT_BARS = 120
#: Minimum bars of history before an entry may fire on partial history
#: (30 minutes). Entries judge the breakout high and the dip return
#: against however many bars exist from here up to the full lookback.
WARMUP_MIN_BARS = 30
#: Donchian channel-exit lookback, in bars (1 hour).
CHANNEL_BARS = 60
#: Bars to wait after an exit before the next entry.
COOLDOWN_BARS = 60
#: Capitulation dip: 60-bar return at or under this, in bps.
DIP_DROP_BPS = -150
#: Capitulation dip: RSI(14) under this.
DIP_RSI_BELOW = 25.0
#: Dip lookback for the 60-bar return, in bars.
DIP_BARS = 60
#: Max slippage past the decided close, in bps (1%).
MAX_SLIPPAGE_BPS = 100


class DonchianBot:
    """Stateful strategy for one symbol. One instance per run."""

    def __init__(self, symbol):
        self.symbol = symbol
        self.history = PriceHistory()
        self.peak_equity = None
        self.halted = False
        self.last_exit_seq = -10**9

    def on_batch(self, state, batch):
        """Decide the orders for one batch. `state` is the shim's BarsState.

        Returns a list of order dicts for the shim (empty for no orders).
        A batch with no bar for our symbol still needs a reply, which the
        shim sends; here we simply decide nothing on it.
        """
        bars = [b for b in batch["bars"] if b["symbol"] == self.symbol]
        if not bars:
            return []
        bar = bars[-1]
        close = int(bar["c"])
        self.history.push(close)

        equity = state.equity
        if self.peak_equity is None or equity > self.peak_equity:
            self.peak_equity = equity

        held = state.positions.get(self.symbol)
        if held is not None:
            return self._exit_orders(state, held, close)
        return self._entry_orders(state)

    def _exit_orders(self, state, held, close):
        """Sell the whole position when any exit rule holds."""
        symbol = self.symbol
        if held.qty <= 0:
            # A zero-quantity holding is not a position: never send a
            # zero-amount sell (the replay would reject it, zero_amount).
            return []
        value = state.value(symbol, held.qty)
        channel_low = self.history.lowest_before(CHANNEL_BARS)
        channel_exit = channel_low is not None and close < channel_low
        if (
            channel_exit
            or take_profit_reached(value, held.cost)
            or stop_loss_reached(value, held.cost)
            or drawdown_guard_tripped(state.equity, self.peak_equity)
        ):
            self.last_exit_seq = state.seq
            if drawdown_guard_tripped(state.equity, self.peak_equity):
                self.halted = True
            return [{
                "side": "sell",
                "symbol": symbol,
                "qty": held.qty,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            }]
        return []

    def _entry_orders(self, state):
        """Buy on a breakout or a capitulation dip, when allowed."""
        if self.halted or state.warming_up:
            return []
        if state.seq - self.last_exit_seq < COOLDOWN_BARS:
            return []
        close = self.history.closes[-1]
        highest = self.history.highest_before(BREAKOUT_BARS, min_bars=WARMUP_MIN_BARS)
        breakout = highest is not None and close > highest
        dip = False
        if not breakout:
            drop = self.history.return_bps(DIP_BARS, min_bars=WARMUP_MIN_BARS)
            rsi = self.history.rsi()
            dip = (
                drop is not None
                and drop <= DIP_DROP_BPS
                and rsi is not None
                and rsi < DIP_RSI_BELOW
            )
        if not (breakout or dip):
            return []
        fraction = BREAKOUT_FRACTION_BPS if breakout else DIP_FRACTION_BPS
        min_notional = int(state.hello["fees"]["min_notional_quote_units"])
        amount = buy_notional(
            state.cash,
            state.equity,
            state.weight_room(self.symbol),
            min_notional,
            fraction,
        )
        if amount <= 0:
            return []
        return [{
            "side": "buy",
            "symbol": self.symbol,
            "notional_quote_units": amount,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }]
