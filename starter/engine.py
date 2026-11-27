"""
OFFICIAL FILE - do not modify. The leaderboard re-runs this exact engine to
score you, so editing your copy cannot change your score, it only makes your
local results disagree with the leaderboard.

Exchange simulator with Prosperity-style rules:

* Every timestamp your Trader sees the bots' order book and returns orders.
* Your orders first trade against the visible book at the BOOK's prices.
* Whatever is left can then be filled by the market trades that happen in
  that same timestamp (bots arriving to trade). A resting buy at price P is
  filled by a market trade at price <= P, at YOUR price P (sells mirrored).
  When a trade names its buyer, that bot was buying, so it can only fill
  your sells; a named seller can only fill your buys.
* Anything still unfilled is cancelled at the end of the timestamp.
* Position limits: if all your buy orders (or all your sell orders) for a
  product could take you past the limit, EVERY order for that product in that
  timestamp is rejected. This is exactly how Prosperity behaves.
* Days are independent. Position and cash reset each day. Leftover
  inventory at the end of a day is valued at the last mid price.
"""
import csv
import json
import os
import sys
import traceback
from typing import Callable, Dict, List, Optional, Tuple

from datamodel import Listing, OrderDepth, Trade, TradingState

PRICES_FILE = "prices_day_{day}.csv"
TRADES_FILE = "trades_day_{day}.csv"
ROUND_FILE = "round.json"


# --------------------------------------------------------------------------
# Loading data
# --------------------------------------------------------------------------
class DayData:
    def __init__(self, day: int):
        self.day = day
        self.timestamps: List[int] = []
        # books[ts][product] = (bids [(price, vol)] best first, asks [(price, vol)] best first)
        self.books: Dict[int, Dict[str, Tuple[List[Tuple[int, int]], List[Tuple[int, int]]]]] = {}
        self.mids: Dict[int, Dict[str, float]] = {}
        # trades[ts] = [(symbol, price, qty, buyer, seller)]
        self.trades: Dict[int, List[Tuple[str, int, int, str, str]]] = {}
        self.products: List[str] = []


def _int_or_none(x: str) -> Optional[int]:
    x = x.strip()
    if x == "":
        return None
    return int(float(x))


def load_day(data_dir: str, day: int) -> DayData:
    d = DayData(day)
    products = set()
    with open(os.path.join(data_dir, PRICES_FILE.format(day=day)), newline="") as f:
        for row in csv.DictReader(f, delimiter=";"):
            ts = int(row["timestamp"])
            product = row["product"]
            products.add(product)
            bids, asks = [], []
            for i in (1, 2, 3):
                bp, bv = _int_or_none(row[f"bid_price_{i}"]), _int_or_none(row[f"bid_volume_{i}"])
                if bp is not None and bv:
                    bids.append((bp, bv))
                ap, av = _int_or_none(row[f"ask_price_{i}"]), _int_or_none(row[f"ask_volume_{i}"])
                if ap is not None and av:
                    asks.append((ap, abs(av)))
            if ts not in d.books:
                d.books[ts] = {}
                d.mids[ts] = {}
            d.books[ts][product] = (sorted(bids, reverse=True), sorted(asks))
            if row["mid_price"].strip():
                d.mids[ts][product] = float(row["mid_price"])
    d.timestamps = sorted(d.books)
    d.products = sorted(products)

    trades_path = os.path.join(data_dir, TRADES_FILE.format(day=day))
    if os.path.exists(trades_path):
        with open(trades_path, newline="") as f:
            for row in csv.DictReader(f, delimiter=";"):
                ts = int(row["timestamp"])
                d.trades.setdefault(ts, []).append(
                    (row["symbol"], int(float(row["price"])), int(row["quantity"]),
                     row.get("buyer", "") or "", row.get("seller", "") or ""))
    return d


def load_round(data_dir: str, days: Optional[List[int]] = None):
    """Returns (meta, [DayData]). meta comes from round.json."""
    with open(os.path.join(data_dir, ROUND_FILE)) as f:
        meta = json.load(f)
    if days is None:
        days = meta["days"]
    return meta, [load_day(data_dir, day) for day in days]


# --------------------------------------------------------------------------
# Exchange
# --------------------------------------------------------------------------
class Exchange:
    def __init__(self, day: DayData, limits: Dict[str, int]):
        self.day = day
        self.limits = limits
        self.products = [p for p in day.products if p in limits]
        self.position = {p: 0 for p in self.products}
        self.cash = {p: 0.0 for p in self.products}
        self.last_mid: Dict[str, float] = {}
        self.own_trades_prev: Dict[str, List[Trade]] = {p: [] for p in self.products}
        self.market_trades_prev: Dict[str, List[Trade]] = {p: [] for p in self.products}
        self.listings = {p: Listing(p, p) for p in self.products}
        self.rejections = 0

    def state(self, ts: int, trader_data: str) -> TradingState:
        depths = {}
        for p in self.products:
            od = OrderDepth()
            bids, asks = self.day.books[ts].get(p, ([], []))
            od.buy_orders = {price: vol for price, vol in bids}
            od.sell_orders = {price: -vol for price, vol in asks}
            depths[p] = od
        return TradingState(
            traderData=trader_data,
            timestamp=ts,
            listings=self.listings,
            order_depths=depths,
            own_trades={p: list(v) for p, v in self.own_trades_prev.items()},
            market_trades={p: list(v) for p, v in self.market_trades_prev.items()},
            position=dict(self.position),
        )

    def execute(self, ts: int, orders: Dict[str, List[Tuple[int, int]]]) -> List[Tuple[str, int, int, str]]:
        """orders: {product: [(price, signed_qty), ...]}.
        Returns fills [(product, price, signed_qty, counterparty)]."""
        fills: List[Tuple[str, int, int, str]] = []
        own_now: Dict[str, List[Trade]] = {p: [] for p in self.products}
        book = self.day.books.get(ts, {})
        mtrades_now = self.day.trades.get(ts, [])

        # market trades this timestamp, per product, as mutable [price, qty, buyer, seller]
        mkt: Dict[str, List[list]] = {p: [] for p in self.products}
        for sym, price, qty, buyer, seller in mtrades_now:
            if sym in mkt:
                mkt[sym].append([price, qty, buyer, seller])

        for p, olist in orders.items():
            if p not in self.limits or not olist:
                continue
            limit = self.limits[p]
            pos = self.position[p]
            buy_total = sum(q for _, q in olist if q > 0)
            sell_total = -sum(q for _, q in olist if q < 0)
            if pos + buy_total > limit or pos - sell_total < -limit:
                self.rejections += 1
                continue

            bids, asks = book.get(p, ([], []))
            bids = [[pr, v] for pr, v in bids]
            asks = [[pr, v] for pr, v in asks]

            for price, qty in olist:
                if qty > 0:
                    remaining = qty
                    for lvl in asks:
                        if remaining == 0 or lvl[0] > price:
                            break
                        take = min(remaining, lvl[1])
                        if take > 0:
                            lvl[1] -= take
                            remaining -= take
                            fills.append((p, lvl[0], take, ""))
                    for mt in mkt[p]:
                        if remaining == 0:
                            break
                        # a named BUYER was taking liquidity: they never sell to you
                        if mt[1] > 0 and mt[0] <= price and not mt[2]:
                            take = min(remaining, mt[1])
                            mt[1] -= take
                            remaining -= take
                            fills.append((p, price, take, mt[3]))
                elif qty < 0:
                    remaining = -qty
                    for lvl in bids:
                        if remaining == 0 or lvl[0] < price:
                            break
                        take = min(remaining, lvl[1])
                        if take > 0:
                            lvl[1] -= take
                            remaining -= take
                            fills.append((p, lvl[0], -take, ""))
                    for mt in mkt[p]:
                        if remaining == 0:
                            break
                        # a named SELLER was taking liquidity: they never buy from you
                        if mt[1] > 0 and mt[0] >= price and not mt[3]:
                            take = min(remaining, mt[1])
                            mt[1] -= take
                            remaining -= take
                            fills.append((p, price, -take, mt[2]))

        for p, price, q, other in fills:
            self.position[p] += q
            self.cash[p] -= price * q
            if q > 0:
                own_now[p].append(Trade(p, price, q, "SUBMISSION", other, ts))
            else:
                own_now[p].append(Trade(p, price, -q, other, "SUBMISSION", ts))

        self.own_trades_prev = own_now
        self.market_trades_prev = {
            p: [Trade(p, mt[0], mt[1], mt[2], mt[3], ts) for mt in mkt[p] if mt[1] > 0]
            for p in self.products
        }
        for p, mid in self.day.mids.get(ts, {}).items():
            self.last_mid[p] = mid
        return fills

    def pnl(self) -> Dict[str, float]:
        return {p: self.cash[p] + self.position[p] * self.last_mid.get(p, 0.0) for p in self.products}


# --------------------------------------------------------------------------
# Running a trader over a day
# --------------------------------------------------------------------------
def normalize_result(out, valid_products) -> Tuple[Dict[str, List[Tuple[int, int]]], str]:
    """Accepts what Trader.run returns (Prosperity 3 style: (result, conversions, traderData),
    older style: (result, traderData), or just result) and turns it into plain tuples."""
    trader_data = ""
    result = out
    if isinstance(out, tuple):
        result = out[0]
        if len(out) >= 3:
            trader_data = out[2]
        elif len(out) == 2 and isinstance(out[1], str):
            trader_data = out[1]
    orders: Dict[str, List[Tuple[int, int]]] = {}
    if result:
        for sym, olist in result.items():
            if sym not in valid_products:
                continue
            clean = []
            for o in olist:
                q = int(o.quantity)
                if q != 0:
                    clean.append((int(o.price), q))
            if clean:
                orders[sym] = clean
    if not isinstance(trader_data, str):
        trader_data = str(trader_data)
    return orders, trader_data


Decider = Callable[[TradingState], Tuple[Dict[str, List[Tuple[int, int]]], str]]


def run_day(day: DayData, limits: Dict[str, int], decide: Decider,
            record_orders: bool = False, record_pnl_every: int = 0):
    """Runs one day. Returns dict with pnl per product, order log, pnl curve."""
    ex = Exchange(day, limits)
    trader_data = ""
    order_log = []
    curve = []
    for i, ts in enumerate(day.timestamps):
        state = ex.state(ts, trader_data)
        orders, trader_data = decide(state)
        if record_orders:
            for sym, olist in orders.items():
                for price, qty in olist:
                    order_log.append((day.day, ts, sym, price, qty))
        ex.execute(ts, orders)
        if record_pnl_every and i % record_pnl_every == 0:
            curve.append((ts, sum(ex.pnl().values())))
    return {"pnl": ex.pnl(), "orders": order_log, "curve": curve,
            "rejections": ex.rejections, "final_position": dict(ex.position)}


def replay_decider(recorded: Dict[int, Dict[str, List[Tuple[int, int]]]]) -> Decider:
    """Used by the scorer: plays back the orders a bot sent, ignoring the state."""
    def decide(state: TradingState):
        return recorded.get(state.timestamp, {}), ""
    return decide


# --------------------------------------------------------------------------
# Isolated runner: your Trader runs in a separate process that only ever sees
# the current TradingState, never the data files.
# --------------------------------------------------------------------------
def _child_main(recv_conn, send_conn, workdir: str, quiet: bool):
    # Replies to the parent are sent as JSON, never pickle, so bot code
    # cannot make the parent process run anything.
    def reply(*msg):
        send_conn.send_bytes(json.dumps(msg).encode())

    if quiet:
        sys.stdout = open(os.devnull, "w")
    sys.path.insert(0, workdir)
    trader_obj = None
    valid = set()
    try:
        import trader as trader_module  # noqa: E402  (participant code)
    except Exception:
        reply("fatal", traceback.format_exc())
        return
    while True:
        msg = recv_conn.recv()
        kind = msg[0]
        if kind == "reset":
            valid = set(msg[1])
            try:
                trader_obj = trader_module.Trader()
                reply("ok")
            except Exception:
                reply("fatal", traceback.format_exc())
                return
        elif kind == "state":
            try:
                out = trader_obj.run(msg[1])
                orders, td = normalize_result(out, valid)
                reply("ok", orders, td)
            except Exception:
                reply("err", traceback.format_exc())
        else:
            return


def _parse_reply(raw: bytes, valid) -> tuple:
    msg = json.loads(raw.decode())
    if not isinstance(msg, list) or not msg or msg[0] not in ("ok", "err", "fatal"):
        raise RuntimeError("bad reply from trader process")
    if msg[0] != "ok" or len(msg) == 1:
        return tuple(str(x) for x in msg)
    orders = {}
    for sym, olist in dict(msg[1]).items():
        if sym in valid:
            orders[sym] = [(int(p), int(q)) for p, q in olist]
    return "ok", orders, str(msg[2])


class IsolatedTrader:
    def __init__(self, workdir: str, quiet: bool = True):
        import multiprocessing as mp
        ctx = mp.get_context("spawn")
        # one-way pipes (plain OS pipes, no sockets needed)
        self._to_child_r, self._to_child_w = ctx.Pipe(duplex=False)
        self._from_child_r, self._from_child_w = ctx.Pipe(duplex=False)
        self.proc = ctx.Process(target=_child_main,
                                args=(self._to_child_r, self._from_child_w, workdir, quiet),
                                daemon=True)
        self.proc.start()
        self.errors: List[str] = []
        self.last_trader_data = ""
        self.valid = set()

    def reset(self, products):
        self.valid = set(products)
        self._to_child_w.send(("reset", list(products)))
        reply = _parse_reply(self._from_child_r.recv_bytes(), self.valid)
        if reply[0] == "fatal":
            raise RuntimeError("Your trader could not start:\n" + reply[1])
        self.last_trader_data = ""

    def decide(self, state: TradingState):
        self._to_child_w.send(("state", state))
        reply = _parse_reply(self._from_child_r.recv_bytes(), self.valid)
        if reply[0] == "ok":
            self.last_trader_data = reply[2]
            return reply[1], reply[2]
        if reply[0] == "fatal":
            raise RuntimeError(reply[1])
        # exception inside run(): no orders this timestamp, keep the old traderData
        if len(self.errors) < 5:
            self.errors.append(f"t={state.timestamp}: {reply[1]}")
        return {}, self.last_trader_data

    def close(self):
        try:
            self._to_child_w.send(("stop",))
        except Exception:
            pass
        self.proc.join(timeout=5)
        if self.proc.is_alive():
            self.proc.kill()


def write_orders_csv(path: str, order_log) -> None:
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "day", "timestamp", "product", "price", "quantity"])
        for i, (day, ts, sym, price, qty) in enumerate(order_log):
            w.writerow([i, day, ts, sym, price, qty])


def read_orders_csv(path: str) -> Dict[int, Dict[int, Dict[str, List[Tuple[int, int]]]]]:
    """Returns {day: {timestamp: {product: [(price, qty)]}}}."""
    out: Dict[int, Dict[int, Dict[str, List[Tuple[int, int]]]]] = {}
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            day = int(row["day"])
            ts = int(row["timestamp"])
            out.setdefault(day, {}).setdefault(ts, {}).setdefault(row["product"], []).append(
                (int(row["price"]), int(row["quantity"])))
    return out
