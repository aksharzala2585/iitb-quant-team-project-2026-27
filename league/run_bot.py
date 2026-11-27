"""
Official runner, used by the scoring workflow. Members never run this.

It is started as the unprivileged user `nobody`, with no network and a
private empty /tmp, inside a folder that holds the member's .py files, the
official engine and one copy of the hidden days. The member's files are in
./bot, so they cannot replace anything this runner imports.

  python run_bot.py <data_dir> <orders_out.csv> <status_out.json>

1. Loads the hidden days into memory and deletes the files.
2. Starts the member's Trader in a separate process. That process only
   ever receives the TradingState for the current timestamp.
3. Writes every order the bot sent. The workflow then re-simulates those
   orders itself, so nothing the bot does here can change its PnL.
"""
import csv
import ctypes
import io
import json
import os
import shutil
import signal
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from engine import IsolatedTrader, load_round, run_day  # noqa: E402


def _no_peeking():
    """Makes this process's memory unreadable to the bot (PR_SET_DUMPABLE = 0),
    since this process holds every hidden day in memory."""
    try:
        ctypes.CDLL(None, use_errno=True).prctl(4, 0, 0, 0, 0)
    except Exception:
        pass


def _write_fresh(path, text):
    """Writes a brand new regular file, never through a link the bot planted."""
    if os.path.lexists(path):
        os.unlink(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
    with os.fdopen(fd, "w") as f:
        f.write(text)


def main():
    data_dir, orders_out, status_out = sys.argv[1], sys.argv[2], sys.argv[3]
    _no_peeking()
    meta, days = load_round(data_dir)
    shutil.rmtree(data_dir, ignore_errors=True)

    t0 = time.time()
    all_orders = []
    # member files live in ./bot so they can never shadow the modules this runner imports
    bot = IsolatedTrader(os.path.join(HERE, "bot"), quiet=True)
    status = {"ok": True, "error": ""}
    try:
        for day in days:
            bot.reset(day.products)
            res = run_day(day, meta["limits"], bot.decide, record_orders=True)
            all_orders.extend(res["orders"])
    except Exception:  # Trader() raised or trader.py failed to import
        status = {"ok": False, "error": "trader failed to start"}
    finally:
        bot.close()
    # In the sandbox, kill every other process of this user (anything the bot
    # left running) before writing results, so nothing can touch them.
    if os.getuid() == 65534:
        try:
            os.kill(-1, signal.SIGKILL)
        except Exception:
            pass
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "day", "timestamp", "product", "price", "quantity"])
    for i, (day, ts, sym, price, qty) in enumerate(all_orders):
        w.writerow([i, day, ts, sym, price, qty])
    _write_fresh(orders_out, buf.getvalue())
    status.update({"exceptions": len(bot.errors), "seconds": round(time.time() - t0, 1),
                   "orders": len(all_orders)})
    _write_fresh(status_out, json.dumps(status))


if __name__ == "__main__":
    main()
