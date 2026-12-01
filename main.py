"""BTC 24h race bot: Donchian breakout + capitulation dip, long only.

Speaks agent-fun/bars-replay/v1 (NDJSON on stdin/stdout): the harness sends
one hello, then one batch per minute -- each batch carrying the bar that
just closed, the fills of the orders sent on the previous batch, and the
account -- and this bot answers every batch with exactly one reply echoing
its seq, carrying its orders for that bar.

The wire is owned by the vendored shim (vendor/makefun_bars.py, a
byte-for-byte copy of the kit's Python SDK shim); the decisions live in
strategy.py, the indicators in indicators.py, the sizing and risk limits
in sizing.py. Only the standard library is used, there is no network, no
wall clock, no file access and no unseeded randomness, so two runs on the
same bars produce the same orders byte for byte. Entries need only 30
bars of history (the breakout high and the dip return are judged
against however many bars exist from 30 up to the full lookback), so
the bot can trade from early in a window instead of waiting two hours
for a full 120-bar lookback; exits still demand their full lookback.

Run by the grader as: python3 -P -s /bot/main.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import makefun_bars
from strategy import DonchianBot


def main():
    bot = None

    def on_hello(state):
        nonlocal bot
        # One symbol in this competition (CBBTC); take it from hello so the
        # bot follows the universe it is actually given.
        symbol = state.hello["symbols"][0]["symbol"]
        bot = DonchianBot(symbol)

    def on_batch(state, batch):
        # The hello arrives before the first batch, so bot is set here.
        # A strategy error must never kill the run: in the live race a
        # crash fails the entry outright, while an empty reply on one bar
        # just skips that bar. So an unexpected error is reported on
        # stderr (diagnostics never go to stdout, which carries replies
        # only) and the batch is answered with no orders. The strategy
        # itself is deterministic, so this path never fires on the same
        # bars twice -- it is a guard for the unseen race window, not a
        # branch the dev window exercises.
        try:
            return bot.on_batch(state, batch)
        except Exception as exc:  # noqa: BLE001 - survive the bar
            print(f"batch {state.seq}: strategy error: {exc!r}", file=sys.stderr)
            return []

    makefun_bars.run(on_batch, on_hello=on_hello)


if __name__ == "__main__":
    main()
