"""Price-history indicators for one symbol, in raw integer price units.

Everything here works on the bar closes exactly as the harness sends them
(decimal strings at the symbol's price_scale, converted to ints). Ratios are
scale-invariant, so no scale conversion is needed for the signals: a Donchian
breakout compares closes with closes, an RSI compares changes with changes,
and a 60-bar drop is a pure ratio. All arithmetic is deterministic: integer
comparisons, and float division in a fixed order (IEEE 754, same result on
every run of the same data).
"""


class PriceHistory:
    """Rolling window of closes for one symbol, plus Wilder's RSI(14).

    The history keeps every close seen (1440 bars in a window: tiny). The
    Donchian lookbacks read slices of it; the RSI updates incrementally.
    """

    RSI_BARS = 14

    def __init__(self):
        self.closes = []
        self._prev_close = None
        self._first_changes = []
        self._avg_gain = None
        self._avg_loss = None

    def push(self, close):
        """Record one bar's close (int, raw price units)."""
        if self._prev_close is not None:
            change = close - self._prev_close
            if self._avg_gain is None:
                self._first_changes.append(change)
                if len(self._first_changes) == self.RSI_BARS:
                    gains = sum(c for c in self._first_changes if c > 0)
                    losses = sum(-c for c in self._first_changes if c < 0)
                    self._avg_gain = gains / self.RSI_BARS
                    self._avg_loss = losses / self.RSI_BARS
            else:
                up = change if change > 0 else 0
                down = -change if change < 0 else 0
                n = self.RSI_BARS
                self._avg_gain = (self._avg_gain * (n - 1) + up) / n
                self._avg_loss = (self._avg_loss * (n - 1) + down) / n
        self._prev_close = close
        self.closes.append(close)

    def rsi(self):
        """Wilder's RSI(14) over closes, or None before 14 changes. 50 when flat."""
        if self._avg_gain is None:
            return None
        moved = self._avg_gain + self._avg_loss
        if moved == 0:
            return 50.0
        return 100.0 * self._avg_gain / moved

    def highest_before(self, lookback, min_bars=None):
        """Highest close among the `lookback` bars before the latest one.

        Returns None until that many earlier bars exist. The latest close
        itself is excluded: a breakout must beat the past, not itself.

        `min_bars` (default: the full lookback) lets a caller accept
        partial history: once that many earlier bars exist, the highest
        of however many are available is returned, growing to the full
        lookback as bars arrive. Entries use this so the bot can trade
        before a full lookback of bars exists; exits keep the default
        and still demand the full lookback.
        """
        if min_bars is None:
            min_bars = lookback
        if len(self.closes) <= min_bars:
            return None
        return max(self.closes[-lookback - 1:-1])

    def lowest_before(self, lookback):
        """Lowest close among the `lookback` bars before the latest one."""
        if len(self.closes) <= lookback:
            return None
        return min(self.closes[-lookback - 1:-1])

    def return_bps(self, lookback, min_bars=None):
        """Return over the last `lookback` bars in basis points, or None.

        With `min_bars` set, the return over however many bars are
        available is returned once that many bars exist (see
        highest_before): the dip entry uses this so it can fire before a
        full 60 bars of history exists.
        """
        if min_bars is None:
            min_bars = lookback
        if len(self.closes) <= min_bars:
            return None
        now = self.closes[-1]
        then = self.closes[max(0, len(self.closes) - lookback - 1)]
        if then == 0:
            return None
        return (now - then) * 10000.0 / then
