from game import automation, engine, orders
from game.ledger import InvalidOperation
from game.models import AutomationLog, AutomationRule, PurchaseOrder, Store, Supplier

from .base import GameTestCase


class AutomationTests(GameTestCase):
    def setUp(self):
        super().setUp()
        self.to_stage(2)
        self.wholesaler = Supplier.objects.get(min_stage=2)

    def rule(self, sku="water", supplier=None, threshold=10, qty=30):
        return AutomationRule.objects.create(
            store=self.store, product=self.product(sku), supplier=supplier or self.wholesaler,
            threshold=threshold, order_qty=qty,
        )

    def test_rules_are_locked_in_the_kiosk_stage(self):
        game = self.to_stage(1)
        with self.assertRaises(InvalidOperation):
            automation.validate_rule(game, self.store.id, self.product("water"), self.market, 5, 10)
        self.rule(supplier=self.market, qty=10)
        self.assertEqual(automation.run(self.book(), 1), [])

    def test_low_stock_creates_an_order_and_logs_before_and_after(self):
        rule = self.rule()
        book = self.book()
        logs = automation.run(book, 1)
        book.flush()
        self.assertEqual(len(logs), 1)
        log = AutomationLog.objects.get()
        self.assertEqual((log.status, log.stock_before, log.quantity), ("ordered", 0, 30))
        self.assertIn("приедет на день 2", log.message)
        order = PurchaseOrder.objects.get()
        self.assertEqual((order.source, order.status, order.arrives_day), ("auto", "pending", 2))
        rule.refresh_from_db()
        self.assertEqual((rule.trigger_count, rule.last_triggered_day), (1, 1))

    def test_goods_already_in_transit_do_not_trigger_a_second_order(self):
        self.rule()
        book = self.book()
        automation.run(book, 1)
        automation.run(book, 1)
        self.assertEqual(PurchaseOrder.objects.count(), 1)
        self.assertEqual(AutomationLog.objects.count(), 1)

    def test_stock_above_the_threshold_does_nothing(self):
        self.buy("water", 40)
        orders_before = PurchaseOrder.objects.count()     # the purchase above is an order too
        self.rule()
        self.assertEqual(automation.run(self.book(), 1), [])
        self.assertEqual(PurchaseOrder.objects.count(), orders_before)

    def test_instant_supplier_restocks_on_the_spot_and_log_shows_the_change(self):
        self.rule(supplier=self.market, qty=20)
        book = self.book()
        automation.run(book, 1)
        book.flush()
        log = AutomationLog.objects.get()
        self.assertEqual((log.stock_before, log.stock_after), (0, 20))
        self.assertIn("уже на полке", log.message)
        self.assertEqual(self.item("water").quantity, 20)
        self.assertEqual(self.cash(), 10_000 - 20 * 40)

    def test_no_money_is_logged_not_hidden(self):
        self.rule()
        Store.objects.filter(pk=self.store.pk).update(cash=100)
        book = self.book()
        automation.run(book, 1)
        log = AutomationLog.objects.get()
        self.assertEqual(log.status, "no_funds")
        self.assertIn("Не хватает", log.message)
        self.assertEqual(PurchaseOrder.objects.count(), 0)

    def test_disabled_rules_are_ignored(self):
        rule = self.rule()
        rule.enabled = False
        rule.save()
        self.assertEqual(automation.run(self.book(), 1), [])

    def test_rule_validation(self):
        game = self.to_stage(2)
        p = self.product("water")
        with self.assertRaises(InvalidOperation):
            automation.validate_rule(game, self.store.id, p, self.wholesaler, 5, 5)   # below min batch
        with self.assertRaises(InvalidOperation):
            automation.validate_rule(game, self.store.id, self.product("cheese"), self.market, 5, 5)
        automation.validate_rule(game, self.store.id, p, self.wholesaler, 5, 10)

    def test_full_cycle_order_arrives_and_stops_reordering(self):
        self.rule(threshold=10, qty=30)
        engine.close_day()          # day 1 -> 2: rule fires at the start of day 2, order arrives day 3
        self.assertEqual(PurchaseOrder.objects.filter(status="pending").count(), 1)
        engine.close_day()          # day 2 -> 3: order arrives
        self.assertEqual(PurchaseOrder.objects.filter(status="delivered").count(), 1)
        self.assertEqual(PurchaseOrder.objects.count(), 1)       # in-transit goods blocked a duplicate
        self.assertGreater(self.item("water").quantity, 10)
