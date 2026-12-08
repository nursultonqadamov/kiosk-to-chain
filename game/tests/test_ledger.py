from game import reports
from game.ledger import InsufficientFunds, InsufficientStock, InvalidOperation
from game.models import Game, Operation, OpType, PurchaseOrder, Source, Store

from .base import GameTestCase


class SaleTests(GameTestCase):
    def test_sale_lowers_stock_and_raises_cash(self):
        self.buy("water", 10)                       # 10 x 0.40 = 4.00
        cash_before = self.cash()
        book = self.book()
        op = book.sell(self.store.id, self.product("water").id, 3, day=1, source=Source.PLAYER)
        book.flush()

        item = self.item("water")
        self.assertEqual(item.quantity, 7)
        self.assertEqual(item.cost_basis, 280)      # 7 x 0.40 left on the shelf
        self.assertEqual(self.cash(), cash_before + 3 * 70)
        self.assertEqual((op.cash_delta, op.stock_delta, op.cogs), (210, -3, 120))
        self.assertEqual((op.cash_after, op.stock_after), (cash_before + 210, 7))

    def test_cannot_sell_more_than_in_stock(self):
        self.buy("water", 2)
        ops_before = Operation.objects.count()
        book = self.book()
        with self.assertRaises(InsufficientStock) as ctx:
            book.sell(self.store.id, self.product("water").id, 3, day=1, source=Source.PLAYER)
        self.assertIn("на складе 2", ctx.exception.message)
        self.assertEqual(ctx.exception.details["available"], 2)
        self.assertEqual(Operation.objects.count(), ops_before)   # nothing was written
        self.assertEqual(self.item("water").quantity, 2)

    def test_cannot_sell_from_empty_shelf(self):
        book = self.book()
        with self.assertRaises(InsufficientStock):
            book.sell(self.store.id, self.product("bread").id, 1, day=1, source=Source.PLAYER)

    def test_quantity_must_be_positive(self):
        book = self.book()
        for qty in (0, -1):
            with self.assertRaises(InvalidOperation):
                book.sell(self.store.id, self.product("bread").id, qty, day=1, source=Source.PLAYER)

    def test_sale_uses_store_price(self):
        self.buy("bread", 5)
        item = self.item("bread")
        item.price = 250
        item.save()
        book = self.book()
        op = book.sell(self.store.id, self.product("bread").id, 2, day=1, source=Source.PLAYER)
        self.assertEqual(op.amount, 500)

    def test_last_unit_takes_the_remaining_cost_so_nothing_drifts(self):
        self.buy("water", 3)
        item = self.item("water")
        item.cost_basis = 100                       # 3 units for 1.00: not divisible
        item.save()
        book = self.book()
        cogs = [
            book.sell(self.store.id, self.product("water").id, 1, day=1, source=Source.PLAYER).cogs
            for _ in range(3)
        ]
        self.assertEqual(sum(cogs), 100)
        self.assertEqual(book.stock[(self.store.id, self.product("water").id)].cost_basis, 0)


class DeliveryTests(GameTestCase):
    def test_delivery_raises_stock_and_lowers_cash(self):
        cash_before = self.cash()
        order = self.buy("milk", 10)                # 10 x 1.10
        item = self.item("milk")
        self.assertEqual((item.quantity, item.cost_basis), (10, 1100))
        self.assertEqual(self.cash(), cash_before - 1100)
        op = Operation.objects.get(type=OpType.DELIVERY)
        self.assertEqual((op.cash_delta, op.stock_delta, op.order_id), (-1100, 10, order.id))
        self.assertEqual(order.status, PurchaseOrder.Status.DELIVERED)

    def test_not_enough_money_refuses_the_whole_order_and_explains(self):
        with self.assertRaises(InsufficientFunds) as ctx:
            self.buy("milk", 1000)                  # 1100.00 > 100.00
        exc = ctx.exception
        self.assertEqual(exc.details["max_units"], 10_000 // 110)
        self.assertIn("Не хватает", exc.message)
        self.assertIn("Максимум", exc.message)
        self.assertEqual(self.cash(), 10_000)
        self.assertEqual(Operation.objects.filter(type=OpType.DELIVERY).count(), 0)
        self.assertEqual(PurchaseOrder.objects.count(), 0)

    def test_nothing_is_delivered_when_one_line_is_too_expensive_for_the_total(self):
        from game import orders
        book = self.book()
        lines = [(self.product("water").id, 10), (self.product("milk").id, 100)]
        with self.assertRaises(InsufficientFunds):
            orders.place_order(book, self.store.id, self.market, lines, day=1)
        self.assertEqual(self.item("water").quantity, 0)


class OwnerMoneyTests(GameTestCase):
    def test_withdrawal_moves_money_to_the_owner_wallet_only(self):
        profit_before = reports.net_profit_total()
        book = self.book()
        op = book.withdraw(self.store.id, 3_000, day=1)
        book.flush()
        self.assertEqual(self.cash(), 7_000)
        self.assertEqual(Game.objects.get().owner_cash, 3_000)
        self.assertEqual((op.cash_delta, op.owner_delta), (-3_000, 3_000))
        self.assertEqual(reports.net_profit_total(), profit_before)   # not an expense

    def test_cannot_withdraw_more_than_the_till_holds(self):
        book = self.book()
        with self.assertRaises(InsufficientFunds):
            book.withdraw(self.store.id, 10_001, day=1)
        with self.assertRaises(InvalidOperation):
            book.withdraw(self.store.id, 0, day=1)
        self.assertEqual(Game.objects.get().owner_cash, 0)

    def test_transfer_between_stores_keeps_the_network_total(self):
        other = Store.objects.create(name="Вторая точка")
        book = self.book()
        book.transfer(self.store.id, other.id, 4_000, day=1)
        book.flush()
        self.assertEqual((self.cash(), self.cash(other)), (6_000, 4_000))
        self.assertEqual(Operation.objects.filter(type__startswith="transfer").count(), 2)
        self.assertTrue(reports.reconcile()["ok"])

    def test_transfer_needs_money_and_two_different_stores(self):
        other = Store.objects.create(name="Вторая точка")
        book = self.book()
        with self.assertRaises(InsufficientFunds):
            book.transfer(self.store.id, other.id, 99_999, day=1)
        with self.assertRaises(InvalidOperation):
            book.transfer(self.store.id, self.store.id, 100, day=1)
