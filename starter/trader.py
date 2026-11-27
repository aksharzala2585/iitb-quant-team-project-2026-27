"""
YOUR BOT. This is the only file you need to change (you can add your own
helper .py files next to it too).

Rules of the game:
  * Trader.run(state) is called once per timestamp.
  * Return (orders, conversions, traderData), just like IMC Prosperity.
      orders      {product: [Order(product, price, quantity), ...]}
                  quantity > 0 buys, quantity < 0 sells
      conversions always 0 in this league
      traderData  a string handed back to you next timestamp (your memory;
                  json.dumps whatever you need). Instance attributes also
                  persist within a day, but traderData is the Prosperity way.
  * Allowed imports: the Python standard library, numpy, pandas.
  * Do not read files or the network. Your bot runs in a sandbox and only
    gets the current TradingState.

This baseline quotes one tick inside the bots' spread around the current
mid price on every product. It makes a little money and loses some too.
Beat it.
"""
import json
from typing import Dict, List

from datamodel import Order, OrderDepth, TradingState

LIMITS = {"TEAK": 50, "COPPER": 50, "SAFFRON": 50, "HAMPER": 60, "DATES": 180, "FIGS": 120}


class Trader:
    def run(self, state: TradingState):
        memory = json.loads(state.traderData) if state.traderData else {}
        result: Dict[str, List[Order]] = {}

        for product, depth in state.order_depths.items():
            orders = self.market_make(product, depth, state.position.get(product, 0))
            if orders:
                result[product] = orders

        memory["last_timestamp"] = state.timestamp
        return result, 0, json.dumps(memory)

    def market_make(self, product: str, depth: OrderDepth, position: int) -> List[Order]:
        if not depth.buy_orders or not depth.sell_orders:
            return []
        best_bid = max(depth.buy_orders)
        best_ask = min(depth.sell_orders)
        limit = LIMITS.get(product, 20)

        # Room left before hitting the position limit. Never ask for more than
        # this, otherwise ALL orders for the product get rejected.
        can_buy = limit - position
        can_sell = limit + position

        orders = []
        if best_ask - best_bid >= 2:   # there is space to quote inside the spread
            size = 5
            if can_buy > 0:
                orders.append(Order(product, best_bid + 1, min(size, can_buy)))
            if can_sell > 0:
                orders.append(Order(product, best_ask - 1, -min(size, can_sell)))
        return orders
