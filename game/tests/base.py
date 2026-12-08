from django.test import TestCase

from game import orders, seed, stages
from game.ledger import Book
from game.models import Game, Product, StockItem, Store, Supplier


class GameTestCase(TestCase):
    """Fresh game before every test: one kiosk with 100.00 in the till."""

    def setUp(self):
        self.game = seed.new_game()
        self.store = Store.objects.get(is_main=True)
        self.market = Supplier.objects.get(min_stage=1)

    # helpers -----------------------------------------------------------
    def product(self, sku):
        return Product.objects.get(sku=sku)

    def item(self, sku, store=None):
        return StockItem.objects.get(store=store or self.store, product__sku=sku)

    def cash(self, store=None):
        return Store.objects.get(pk=(store or self.store).pk).cash

    def book(self):
        return Book(Game.objects.get())

    def buy(self, sku, qty, supplier=None, store=None):
        """Place an order with the market (instant delivery by default)."""
        game = Game.objects.get()
        store = store or self.store
        book = Book(game)
        order = orders.place_order(
            book, store.id, supplier or self.market, [(self.product(sku).id, qty)], day=game.day
        )
        book.flush()
        return order

    def to_stage(self, stage):
        game = Game.objects.get()
        game.stage = stage
        game.save()
        stages.ensure_stock_items(game)
        return game
