"""
Local backtester. Uses the exact same engine as the leaderboard.

  python backtest.py --data ../data/week1           # all training days
  python backtest.py --data ../data/week1 --days 0  # one day
  python backtest.py --data ../data/week1 --plot    # PnL curve (needs matplotlib)
  python backtest.py --data ../data/week1 --isolated  # run exactly like the leaderboard does

Your score on the leaderboard comes from hidden days generated the same way
as the training days. A bot tuned too tightly to these days will do worse there.
"""
import argparse
import importlib
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from engine import IsolatedTrader, load_round, normalize_result, run_day  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, help="folder with round.json and the day CSVs")
    ap.add_argument("--days", type=int, nargs="*", help="which days (default: all)")
    ap.add_argument("--trader", default="trader", help="module name of your bot (default trader)")
    ap.add_argument("--plot", action="store_true", help="save pnl.png")
    ap.add_argument("--isolated", action="store_true", help="run the bot in a separate process like the leaderboard does")
    args = ap.parse_args()

    meta, days = load_round(args.data, args.days)
    limits = meta["limits"]
    grand = 0.0
    curves = {}
    t0 = time.time()

    for day in days:
        if args.isolated:
            bot = IsolatedTrader(HERE, quiet=False)
            bot.reset(day.products)
            decide = bot.decide
        else:
            mod = importlib.import_module(args.trader)
            importlib.reload(mod)          # fresh Trader each day, like the leaderboard
            trader = mod.Trader()
            valid = set(day.products)

            def decide(state, trader=trader, valid=valid):
                return normalize_result(trader.run(state), valid)

        res = run_day(day, limits, decide, record_pnl_every=10 if args.plot else 0)
        if args.isolated:
            bot.close()
            for e in bot.errors:
                print("trader error:", e)
        total = sum(res["pnl"].values())
        grand += total
        curves[day.day] = res["curve"]
        print(f"\nDay {day.day}: total PnL {total:>12,.0f}")
        for p, v in sorted(res["pnl"].items()):
            print(f"   {p:<10} {v:>12,.0f}   end position {res['final_position'][p]:>5}")
        if res["rejections"]:
            print(f"   ! {res['rejections']} order batches rejected for breaking position limits")

    print(f"\nTOTAL over {len(days)} day(s): {grand:,.0f}   ({time.time() - t0:.1f}s)")

    if args.plot:
        try:
            import matplotlib.pyplot as plt
        except ImportError:
            print("pip install matplotlib to use --plot")
            return
        for d, c in curves.items():
            plt.plot([x[0] for x in c], [x[1] for x in c], label=f"day {d}")
        plt.xlabel("timestamp")
        plt.ylabel("PnL")
        plt.legend()
        plt.savefig("pnl.png", dpi=120)
        print("saved pnl.png")


if __name__ == "__main__":
    main()
