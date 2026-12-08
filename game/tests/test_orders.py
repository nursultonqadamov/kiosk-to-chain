from game import orders
from game.ledger import InsufficientFunds, InvalidOperation
from game.models import Operation, OpType, PurchaseOrder, Store, Supplier

from .base import GameTestCase


class OrderRulesTests(GameTestCase):
    def setUp(self):
        super().setUp()
        self.to_stage(2)
        self.wholesaler = Supplier.objects.get(min_stage=2)

    def place(self, sku, qty, supplier=None, day=1):
        book = self.book()
        order = orders.place_order(
            book, self.store.id, supplier or self.wholesaler, [(self.product(sku).id, qty)], day=day
        )
        book.flush()
        return order

    def test_supplier_prices_apply(self):
        # milk costs 1.10 at the market, 82% of that at the wholesaler: 0.90
        order = self.place("milk", 10)
        self.assertEqual(order.total_cost, 10 * 90)

    def test_order_in_transit_takes_no_money_yet_but_reserves_it(self):
        order = self.place("water", 100)            # 100 x 0.33 = 33.00
        self.assertEqual(order.status, PurchaseOrder.Status.PENDING)
        self.assertEqual(self.cash(), 10_000)
        self.assertEqual(orders.reserved_cash(self.store.id), 3_300)
        self.assertEqual(self.item("water").quantity, 0)

    def test_reserved_money_cannot_be_promised_twice(self):
        self.place("water", 100)                    # 33.00
        self.place("bread", 100)                    # 49.00
        with self.assertRaises(InsufficientFunds) as ctx:
            self.place("milk", 30)                  # 27.00, only 18.00 is free
        self.assertIn("занято заказами в пути", ctx.exception.message)
        self.assertEqual(ctx.exception.details["available"], 1_800)
        self.assertEqual(PurchaseOrder.objects.count(), 2)

    def test_goods_arrive_on_the_due_day(self):
        order = self.place("water", 20, day=1)      # 1 day lead time -> day 2
        book = self.book()
        delivered, _ = orders.deliver_due(book, 1)
        self.assertEqual(delivered, [])
        delivered, failed = orders.deliver_due(book, 2)
        book.flush()
        self.assertEqual((len(delivered), len(failed)), (1, 0))
        order.refresh_from_db()
        self.assertEqual((order.status, order.delivered_day), (PurchaseOrder.Status.DELIVERED, 2))
        self.assertEqual(self.item("water").quantity, 20)
        self.assertEqual(self.cash(), 10_000 - 20 * 33)
        self.assertEqual(Operation.objects.get(type=OpType.DELIVERY).day, 2)

    def test_delivery_fails_loudly_if_the_money_is_gone(self):
        order = self.place("water", 100)            # 33.00 reserved
        Store.objects.filter(pk=self.store.pk).update(cash=1_000)   # money spent elsewhere
        book = self.book()
        delivered, failed = orders.deliver_due(book, 2)
        book.flush()
        self.assertEqual((len(delivered), len(failed)), (0, 1))
        order.refresh_from_db()
        self.assertEqual(order.status, PurchaseOrder.Status.FAILED)
        self.assertIn("не хватило денег", order.failure_reason)
        self.assertEqual(self.item("water").quantity, 0)

    def test_minimum_batch_is_enforced(self):
        with self.assertRaises(InvalidOperation) as ctx:
            self.place("water", 5)
        self.assertIn("от 10 шт.", ctx.exception.message)

    def test_cancelling_releases_the_reservation(self):
        order = self.place("water", 100)
        orders.cancel_order(order)
        self.assertEqual(orders.reserved_cash(self.store.id), 0)
        with self.assertRaises(InvalidOperation):
            orders.cancel_order(order)

    def test_empty_order_is_refused(self):
        book = self.book()
        with self.assertRaises(InvalidOperation):
            orders.place_order(book, self.store.id, self.market, [(self.product("water").id, 0)], day=1)


class StageLockTests(GameTestCase):
    def test_wholesaler_is_locked_in_the_kiosk_stage(self):
        wholesaler = Supplier.objects.get(min_stage=2)
        book = self.book()
        with self.assertRaises(InvalidOperation):
            orders.place_order(book, self.store.id, wholesaler, [(self.product("water").id, 20)], day=1)

    def test_shop_products_are_locked_in_the_kiosk_stage(self):
        book = self.book()
        with self.assertRaises(InvalidOperation):
            orders.place_order(book, self.store.id, self.market, [(self.product("eggs").id, 5)], day=1)
