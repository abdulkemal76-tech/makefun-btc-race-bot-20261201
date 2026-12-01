"""Backtest harness: drives the real main.py over agent-fun/bars-replay/v1.

Builds the hello and one batch per bar from a bar list, feeds them to
`python3 -P -s main.py` on stdin, reads one reply per batch on stdout, and
applies the kit's fill model to the orders it sends:

* an order decided on bar k fills at bar k+1's open, at the open moved by
  2 bps of slippage plus constant-product impact against that bar's open
  depth (a buy pays open * 1.0002 * (1 + a/D), a sell receives
  open * 0.9998 / (1 + a/D), a in USDC, D the open depth in USDC);
* a 4 bps fee on every fill (a buy's notional, a sell's gross proceeds);
* max_slippage_bps is measured from the close the order was decided on:
  a buy filling more than that above it, or a sell more than that below
  it, is rejected;
* an order decided on the last batch never fills (after_end);
* everything still held at the end is sold at the last close against the
  last close's depth, with the same fee, slippage and impact.

This is a dev tool only: main.py never imports it, and the graded entry
does not depend on it. It reports net PnL, trade count and max drawdown,
and writes the bot's action log (one JSON line per reply) so two runs can
be diffed for determinism.

Usage:
    python3 tools/backtest.py [--bars PATH] [--slice full|first|second]
        [--roll6h] [--stress reversed|chop|amp|drop] [--log PATH]
        [--start N] [--end N]
"""

import argparse
import gzip
import json
import subprocess
import sys

KIT = "/home/hatch/workspace/makefun-btc-race-24h-20261201/btc-race-24h-20261201-1800-kit"
ENTRY = "/home/hatch/workspace/makefun-btc-race-24h-20261201-entry"
FEE_BPS = 4
SLIP_BPS = 2
START_CASH = 1000.0


def load_bars(path):
    bars = []
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt") as fh:
        for line in fh:
            line = line.strip()
            if line:
                bars.append(json.loads(line))
    return bars


def hello(first_close_ms):
    return {
        "type": "hello",
        "protocol": "agent-fun/bars-replay/v1",
        "seed": "1",
        "symbols": [{
            "symbol": "CBBTC",
            "mint": "cbbtcf3aa214zXHbiAZQwf4122FBYbraNdFqgw4iMij",
            "price_scale": 5,
            "qty_scale": 8,
        }],
        "capital": {"quote": "USDC", "quote_scale": 6, "quote_units": "1000000000"},
        "bar_interval": "1m",
        "first_close_ms": first_close_ms,
        "caps": {
            "max_open_positions": 1,
            "max_orders_per_bar": 16,
            "max_weight_bps": 10000,
            "shorts": False,
            "leverage": False,
        },
        "fees": {
            "fee_bps": FEE_BPS,
            "slippage_bps": SLIP_BPS,
            "min_notional_quote_units": "1000000",
        },
        "latency_bars": 1,
    }


def clean_bar(bar):
    return {
        "symbol": "CBBTC",
        "t": int(bar["t"]),
        "o": str(bar["o"]),
        "h": str(bar["h"]),
        "l": str(bar["l"]),
        "c": str(bar["c"]),
        "v": None,
        "o_depth": [str(d) for d in bar["o_depth"]],
        "c_depth": [str(d) for d in bar["c_depth"]],
    }


def run_bot(bars, log_path=None):
    """Replay `bars` through main.py; return (metrics, action_log_lines)."""
    proc = subprocess.Popen(
        [sys.executable, "-P", "-s", ENTRY + "/main.py"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, bufsize=1,
    )
    log_lines = []

    def send(msg):
        proc.stdin.write(json.dumps(msg, separators=(",", ":")) + "\n")
        proc.stdin.flush()

    def read_reply():
        line = proc.stdout.readline()
        if not line:
            raise RuntimeError("bot closed stdout early; stderr: " + proc.stderr.read())
        log_lines.append(line.rstrip("\n"))
        return json.loads(line)

    cash, qty, cost = START_CASH, 0.0, 0.0
    peak, max_dd, trades = START_CASH, 0.0, 0
    pending = []  # orders decided on the previous bar, to fill at this open
    prev_close = None
    equity_curve = []

    send(hello(int(bars[0]["t"])))
    for i, bar in enumerate(bars):
        op = int(bar["o"]) / 1e5
        cl = int(bar["c"]) / 1e5
        depth = int(bar["o_depth"][0]) / 1e6
        fills = []
        if pending:
            for order in pending:
                if order["side"] == "buy":
                    notional = int(order["notional_quote_units"]) / 1e6
                    fee = notional * FEE_BPS / 10000
                    a = notional - fee
                    px = op * (1 + SLIP_BPS / 10000) * (1 + a / depth)
                    if px <= prev_close * (1 + order["max_slippage_bps"] / 10000):
                        q = a / px
                        qty += q
                        cash -= notional
                        cost += notional
                        trades += 1
                        fills.append({"client_id": order["client_id"], "side": "buy",
                                      "status": "filled", "price": px, "qty": q})
                    else:
                        fills.append({"client_id": order["client_id"], "side": "buy",
                                      "status": "rejected", "reason": "max_slippage"})
                else:
                    q = min(int(order["qty"]) / 1e8, qty)
                    if q > 0:
                        a = q * op
                        px = op * (1 - SLIP_BPS / 10000) / (1 + a / depth)
                        if px >= prev_close * (1 - order["max_slippage_bps"] / 10000):
                            gross = q * px
                            cash += gross * (1 - FEE_BPS / 10000)
                            cost = cost * (qty - q) / qty if qty > 0 else 0.0
                            qty -= q
                            # A whole-position sell empties the position
                            # exactly; drop float residue below one qty
                            # unit so no phantom zero-quantity position
                            # is reported to the bot afterwards.
                            if qty < 1e-8:
                                qty = 0.0
                                cost = 0.0
                            trades += 1
                            fills.append({"client_id": order["client_id"], "side": "sell",
                                          "status": "filled", "price": px, "qty": q})
                        else:
                            fills.append({"client_id": order["client_id"], "side": "sell",
                                          "status": "rejected", "reason": "max_slippage"})
            pending = []
        positions = []
        if qty > 0 and int(round(qty * 1e8)) > 0:
            positions.append({"symbol": "CBBTC", "qty": str(int(round(qty * 1e8))),
                              "cost_quote_units": str(int(round(cost * 1e6)))})
        equity = cash + qty * cl
        equity_curve.append(equity)
        if equity > peak:
            peak = equity
        max_dd = max(max_dd, (peak - equity) / peak)
        batch = {
            "type": "batch", "seq": i, "t": int(bar["t"]),
            "bars": [clean_bar(bar)], "fills": fills,
            "account": {
                "cash_quote_units": str(int(round(cash * 1e6))),
                "positions": positions,
                "equity_quote_units": str(int(round(equity * 1e6))),
            },
        }
        send(batch)
        reply = read_reply()
        if reply.get("type") != "reply" or reply.get("seq") != i:
            raise RuntimeError(f"bad reply on batch {i}: {reply}")
        pending = reply.get("orders", [])
        prev_close = cl

    # Final flatten at the last close against the last close's depth.
    if qty > 0:
        cl = int(bars[-1]["c"]) / 1e5
        depth = int(bars[-1]["c_depth"][0]) / 1e6
        a = qty * cl
        px = cl * (1 - SLIP_BPS / 10000) / (1 + a / depth)
        cash += qty * px * (1 - FEE_BPS / 10000)
        qty = 0.0
    if cash > peak:
        peak = cash
    max_dd = max(max_dd, (peak - cash) / peak)

    send({"type": "done", "seq": len(bars), "reason": "end_of_data",
          "account": {"cash_quote_units": str(int(round(cash * 1e6))),
                      "positions": [],
                      "equity_quote_units": str(int(round(cash * 1e6)))}})
    proc.stdin.close()
    proc.wait(timeout=30)
    if proc.returncode != 0:
        raise RuntimeError("bot exited %s; stderr: %s" % (proc.returncode, proc.stderr.read()))
    if log_path:
        with open(log_path, "w") as fh:
            fh.write("\n".join(log_lines) + "\n")
    return {"pnl": cash - START_CASH, "trades": trades, "maxdd": max_dd * 100,
            "final": cash}, log_lines


def stress_bars(kind, bars):
    closes = [int(b["c"]) / 1e5 for b in bars]
    if kind == "reversed":
        new = [closes[0]]
        for i in range(1, len(closes)):
            new.append(new[-1] * closes[i - 1] / closes[i])
    elif kind == "chop":
        new = [closes[0]]
        for i in range(1, len(closes)):
            new.append(new[-1] * (1 + (closes[i] / closes[i - 1] - 1) * 0.3))
    elif kind == "amp":
        new = [closes[0]]
        for i in range(1, len(closes)):
            new.append(new[-1] * (1 + (closes[i] / closes[i - 1] - 1) * 2.0))
    elif kind == "drop":
        new = list(closes)
        base = closes[600]
        for j in range(60):
            new[600 + j] = base * (1 - 0.04 * (j + 1) / 60)
        for j in range(60, 120):
            new[600 + j] = base * 0.96
    else:
        raise ValueError(kind)
    out = []
    for b, c in zip(bars, new):
        nb = dict(b)
        nb["o"] = nb["h"] = nb["l"] = nb["c"] = str(int(round(c * 1e5)))
        out.append(nb)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bars", default=KIT + "/dataset/bars/CBBTC.ndjson.gz")
    ap.add_argument("--slice", default="full", choices=["full", "first", "second"])
    ap.add_argument("--roll6h", action="store_true")
    ap.add_argument("--stress", default=None,
                    choices=["reversed", "chop", "amp", "drop"])
    ap.add_argument("--log", default=None)
    args = ap.parse_args()

    bars = load_bars(args.bars)
    if args.stress:
        bars = stress_bars(args.stress, bars)
    if args.slice == "first":
        bars = bars[:720]
    elif args.slice == "second":
        bars = bars[720:]

    if args.roll6h:
        for s in range(0, 1440 - 360 + 1, 180):
            m, _ = run_bot(bars[s:s + 360])
            print(f"6h@{s // 60:02d}:00 pnl={m['pnl']:+7.2f} trades={m['trades']:3d} "
                  f"maxdd={m['maxdd']:5.2f}%")
        return
    m, _ = run_bot(bars, args.log)
    print(f"pnl={m['pnl']:+.2f} trades={m['trades']} maxdd={m['maxdd']:.2f}% "
          f"final={m['final']:.2f}")


if __name__ == "__main__":
    main()
