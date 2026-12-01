# BTC 24h race bot — robust 1-minute scalper with drawdown guard

[![make.fun bounty](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)
[![rank](https://make.fun/badge/btc-race-24h-20261201-1800/abdulkemal76-tech/makefun-btc-race-bot-20261201/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)
[![reward](https://make.fun/badge/btc-race-24h-20261201-1800/abdulkemal76-tech/makefun-btc-race-bot-20261201/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)

Entry for the make.fun bounty [Race a BTC trading bot live for 24 hours](https://make.fun/bounty/btc-race-24h-20261201-1800).

A Python 3.13 (stdlib only) bot speaking `agent-fun/bars-replay/v1`: it reads
one closed 1-minute bar of Coinbase Wrapped BTC (cbBTC/USDC) at a time and
answers with buy/sell orders. Paper money only — nothing is traded for real.

## Strategy

Donchian breakout + capitulation dip, long only:

- **Breakout entry** — buy when the close beats the highest close of the
  previous 120 bars (60% of cash). Entries work with partial history from
  30 bars onward, judged against however many bars are available.
- **Dip entry** — buy on a capitulation dip (60-bar return ≤ −150 bps and
  RSI(14) < 25, 30% of cash), so a falling window still trades.
- **Exits** — whole position out on close below the lowest close of the
  previous 60 bars, take-profit +2%, stop-loss −1%.
- **Risk control** — 60-bar cooldown after any exit; a 5% equity drawdown
  guard flattens the position and halts trading. Never all-in on one signal.

## Dev-window results (frozen 24h, kit grade-local)

| Metric | Value |
|---|---|
| Net PnL | **+$19.77** |
| Trades | 6 |
| Max drawdown | 0.65% |
| Return | +1.98% |
| Net PnL at 2× fees | +$18.31 |
| Determinism | two runs byte-identical |

Every stress slice (mirrored downtrend, flat chop, amplified moves, sharp
−4% drop injected) stays sane with max drawdown ≤ 1.39% — far under the
25% race limit.

## Layout

- `main.py` — entrypoint: wires hello/batch to the strategy via the vendored shim
- `strategy.py` — DonchianBot: entries, exits, cooldown, drawdown guard
- `indicators.py` — rolling highs/lows, Wilder's RSI(14), 60-bar return
- `sizing.py` — position sizing and risk limits
- `vendor/makefun_bars.py` — kit Python SDK shim, byte-for-byte copy
- `tools/backtest.py` — dev-only harness replaying the dev bars through the
  real `main.py` over the protocol with the kit fill model

## License

MIT — see [LICENSE](LICENSE).
