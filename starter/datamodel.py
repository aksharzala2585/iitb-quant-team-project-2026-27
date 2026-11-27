"""
OFFICIAL FILE - do not modify.

Data classes passed to your Trader. They mirror the IMC Prosperity datamodel,
so a bot written for this league can be moved to Prosperity with few changes.
"""
from typing import Dict, List, Optional

Symbol = str
Product = str
Position = int
UserId = str
Time = int


class Listing:
    def __init__(self, symbol: Symbol, product: Product, denomination: str = "SEASHELLS"):
        self.symbol = symbol
        self.product = product
        self.denomination = denomination

    def __repr__(self) -> str:
        return f"Listing({self.symbol})"


class OrderDepth:
    """Visible order book for one product.

    buy_orders:  {price: volume}  volumes are positive
    sell_orders: {price: volume}  volumes are NEGATIVE (same as Prosperity)
    """

    def __init__(self):
        self.buy_orders: Dict[int, int] = {}
        self.sell_orders: Dict[int, int] = {}

    def __repr__(self) -> str:
        return f"OrderDepth(buys={self.buy_orders}, sells={self.sell_orders})"


class Trade:
    def __init__(self, symbol: Symbol, price: int, quantity: int,
                 buyer: UserId = "", seller: UserId = "", timestamp: int = 0):
        self.symbol = symbol
        self.price = price
        self.quantity = quantity
        self.buyer = buyer
        self.seller = seller
        self.timestamp = timestamp

    def __repr__(self) -> str:
        return (f"Trade({self.symbol}, {self.buyer or '?'} << {self.seller or '?'}, "
                f"{self.price} x {self.quantity}, t={self.timestamp})")


class Order:
    """quantity > 0 means BUY, quantity < 0 means SELL."""

    def __init__(self, symbol: Symbol, price: int, quantity: int):
        self.symbol = symbol
        self.price = int(price)
        self.quantity = int(quantity)

    def __repr__(self) -> str:
        return f"Order({self.symbol}, {self.price}, {self.quantity})"


class Observation:
    """Kept for Prosperity compatibility. Empty in this league."""

    def __init__(self):
        self.plainValueObservations: Dict[Product, int] = {}
        self.conversionObservations: Dict[Product, object] = {}


class TradingState:
    def __init__(self,
                 traderData: str,
                 timestamp: Time,
                 listings: Dict[Symbol, Listing],
                 order_depths: Dict[Symbol, OrderDepth],
                 own_trades: Dict[Symbol, List[Trade]],
                 market_trades: Dict[Symbol, List[Trade]],
                 position: Dict[Product, Position],
                 observations: Optional[Observation] = None):
        self.traderData = traderData
        self.timestamp = timestamp
        self.listings = listings
        self.order_depths = order_depths
        self.own_trades = own_trades
        self.market_trades = market_trades
        self.position = position
        self.observations = observations if observations is not None else Observation()
