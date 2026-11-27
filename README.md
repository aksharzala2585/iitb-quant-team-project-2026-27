# IITB Quant League: competitor guide

<!-- You read the source. Good instinct. Now do the same with the trades files: who trades right before the price moves? -->

A 3-week trading competition in the style of IMC Prosperity. You write a Python bot that trades
on market days nobody has seen. A live leaderboard ranks everyone by profit.

**Leaderboard:** the link is in this repo's *About* box (top right).

| Week | Products | Theme |
|---|---|---|
| 1 | TEAK, COPPER | Market making |
| 2 | SAFFRON, HAMPER, DATES, FIGS | Mean reversion and baskets |
| 3 | All six | Grand final. Conditions may have changed, so don't trust old numbers |

Each week also has a manual puzzle on a Google Form, worth 15% of that week's score. The link is shared in the group.

---

## What you need

* A GitHub account
* Python 3.10 or newer, and git
* `pip install numpy pandas matplotlib`

---

## Step 1: Get the starter kit and data

```bash
git clone https://github.com/aksharzala2585/iitb-quant-team-project-2026-27.git
cd iitb-quant-team-project-2026-27
```

You now have:

```
starter/trader.py     <- your bot (the only file you edit)
starter/backtest.py   <- test your bot on the training days
starter/engine.py     <- the exchange simulator (same one the leaderboard uses)
starter/datamodel.py  <- Order, OrderDepth, TradingState ... (same as Prosperity)
data/week1/           <- 3 training days
```

When a new week starts, run `git pull` inside this folder to get its data.

## Step 2: Look at the data

`data/week1/prices_day_*.csv` and `trades_day_*.csv` are in Prosperity's format: semicolon separated,
up to 3 bid and ask levels, and ask volumes are negative.

```python
import pandas as pd
prices = pd.read_csv("data/week1/prices_day_0.csv", sep=";")
trades = pd.read_csv("data/week1/trades_day_0.csv", sep=";")
```

Spend time here before coding. The hidden days are generated the same way as the training days.

## Step 3: Write and test your bot

Edit `starter/trader.py`. The baseline inside already runs, so improve it.

```bash
cd starter
python backtest.py --data ../data/week1               # all training days
python backtest.py --data ../data/week1 --days 0      # just one day
python backtest.py --data ../data/week1 --plot        # also saves pnl.png
python backtest.py --data ../data/week1 --isolated    # runs exactly like the leaderboard
```

Run `--isolated` once before submitting. If it works there, it will work on the leaderboard.

## Step 4: Create your submission repo (one time only)

1. On GitHub, click **+** (top right) → **New repository**.
2. Name it exactly **`quant-bot`**, set it to **Private**, and click **Create repository**.
3. In that new repo, go to **Settings → Collaborators → Add people**, type **`aksharzala2585`**
   and add them. This is how the scoring robot reads your bot. It accepts the invite by itself.
4. Push your bot to it. From the `starter` folder:

```bash
mkdir ~/quant-bot && cp trader.py ~/quant-bot/
cd ~/quant-bot
git init -b main
git add trader.py
git commit -m "first bot"
git remote add origin https://github.com/<your-username>/quant-bot.git
git push -u origin main
```

If git asks for a password, use a GitHub token, not your account password: GitHub → Settings →
Developer settings → Personal access tokens → Tokens (classic) → Generate, tick `repo`.
You can also skip the command line: open the repo on github.com, choose **Add file → Upload files**,
and drop in `trader.py`.

**What goes in the repo:** `trader.py` in the top level (not in a subfolder), plus any helper `.py`
files it imports, also in the top level. Don't worry about `engine.py` or `datamodel.py`.
The league uses its own copies.

## Step 5: Submit again (every time)

Every push is a submission:

```bash
cp ~/path/to/iitb-quant-team-project-2026-27/starter/trader.py ~/quant-bot/    # or edit it there directly
cd ~/quant-bot
git commit -am "better market making"
git push
```

Your bot is usually scored **1–2 minutes** after you push. Refresh the leaderboard to see it.

* At most **5 commits a day** are scored (days in IST). If you push more, your newest commit is
  scored the next day.
* Only your **latest** commit is scored. If you push 3 times in one minute, only the last one counts.
* Your **latest successful** submission is what's on the board. A broken push doesn't wipe your
  last good score.

## Step 6: Read the leaderboard

| You see | Meaning |
|---|---|
| A PnL number | Your latest working bot's profit on **hidden day 1** |
| Per-product columns | Where that profit (or loss) came from |
| `last commit: no trader.py in repo root` | `trader.py` is missing or in a subfolder |
| `last commit: trader failed to start` | `trader.py` crashes on import or in `Trader()`. Run `backtest.py --isolated` |
| `last commit: time limit (600s)` | Your bot is too slow (10 minutes for all 3 days) |
| `last commit: crashed` | The run died. Usually it ran out of memory or called `exit()` |
| `N exception(s) in run()` | `run()` raised errors on some timestamps. Those timestamps sent no orders |
| 🎯 Organizer benchmark | The organizer's own bot, scored the same way. It isn't ranked; it's there to beat |
| Your name isn't there | No push yet, or the organizer isn't a collaborator on your `quant-bot` repo |

When the week ends, the board switches to **Final**: the ranking on hidden days 2 and 3, which you
never saw. That's the ranking that counts. A bot tuned too tightly to day 1 can drop a lot.

---

## Rules

### Your bot
* `Trader.run(state)` returns `(orders, conversions, traderData)`, the same as Prosperity.
  `conversions` is always 0 here.
* `quantity > 0` buys, `quantity < 0` sells. Prices are whole numbers.
* `traderData` is a string handed back to you next timestamp. Use `json.dumps` to keep memory.
* Every day starts fresh: position 0, a new `Trader()` and empty `traderData`.
* Allowed imports: the Python standard library, numpy and pandas.

### The exchange
* Your orders first trade against the visible bot book, at the book's prices.
* What's left can be filled by bots trading in that timestamp, at **your** price.
* Anything still open is cancelled at the end of the timestamp. Nothing rests.
* **Position limits:** if all your buy orders (or all your sell orders) for a product could take you
  past its limit, **every** order for that product in that timestamp is rejected.
  `backtest.py` warns you when this happens.
* Leftover inventory at the end of a day is valued at the last mid price.
* **Trades name the bot that took liquidity**, both in `trades_day_*.csv` and in `state.market_trades`.
  A named buyer was buying, so it can only fill your sell orders; a named seller can only fill your buys.
  Different bots behave differently, so it pays to study who trades when.

### Fair play
* Your bot runs with no internet and no files, and only sees the current `TradingState`.
  Trying to get around that is cheating.
* AI tools are allowed. The point is still to understand your own bot.
* The organizer can read every `quant-bot` repo and will check the top bots.

## FAQ

**Can teams share one bot?** Only if the organizer says so for that week. By default it's one person, one repo.

**My score on the board differs from my backtest.** It should. The board uses hidden days, not the training days.

**I renamed or deleted my `quant-bot` repo.** Create it again with the same name and re-add the organizer.

**Week 2 started. Do I need a new repo?** No. Keep pushing to the same `quant-bot`. Make sure your bot
handles the new products.
