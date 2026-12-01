"""Position sizing and risk limits for the BTC race bot.

All amounts are integer quote units (micro-USDC). The sizing rule is the
risk control that keeps the race drawdown far under the 25% guardrail:

* A breakout entry risks at most 60% of the cash on hand; a dip entry at
  most 30%. Never all-in on one signal, and never more than the position
  cap (max_weight_bps of equity) or the cash actually held.
* Every position carries a hard stop: 1% under its cost, and a take-profit
  at 2% over it. At 60% size a stopped-out trade costs about 0.6% of equity
  plus ~13 bps of round-trip fees -- a bad day of several stopped trades
  still leaves equity down only a few percent.
* A drawdown guard watches equity against its peak: if equity ever falls
  5% from its peak, the position is flattened and entries halt for the
  rest of the window. 5% is far inside the 25% race limit, so the guard
  binds only in a scenario the backtests never produced.
"""


#: Basis points per unit.
BPS = 10_000

#: Share of cash a breakout entry may spend.
BREAKOUT_FRACTION_BPS = 6_000
#: Share of cash a capitulation-dip entry may spend.
DIP_FRACTION_BPS = 3_000
#: Take-profit: exit when the position is worth this much over its cost.
TAKE_PROFIT_BPS = 200
#: Stop-loss: exit when the position is worth this much under its cost.
STOP_LOSS_BPS = 100
#: Drawdown guard: flatten and halt once equity falls this far from its peak.
MAX_DRAWDOWN_GUARD_BPS = 500


def buy_notional(cash, equity, weight_room, min_notional, fraction_bps):
    """How many quote units a buy may spend, or 0 when it may not buy.

    The smallest of the fraction of cash, the cash on hand, and the room
    under the position cap. Below the minimum notional, no order at all.
    """
    amount = cash * fraction_bps // BPS
    if amount > cash:
        amount = cash
    if amount > weight_room:
        amount = weight_room
    if amount < min_notional:
        return 0
    return amount


def take_profit_reached(value, cost):
    """True when the position is worth TAKE_PROFIT_BPS over its cost."""
    return value * BPS >= cost * (BPS + TAKE_PROFIT_BPS)


def stop_loss_reached(value, cost):
    """True when the position is worth STOP_LOSS_BPS under its cost."""
    return value * BPS <= cost * (BPS - STOP_LOSS_BPS)


def drawdown_guard_tripped(equity, peak_equity):
    """True when equity has fallen MAX_DRAWDOWN_GUARD_BPS from its peak."""
    if peak_equity <= 0:
        return False
    return equity * BPS <= peak_equity * (BPS - MAX_DRAWDOWN_GUARD_BPS)
