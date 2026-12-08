from game import config, engine, reports, seed
from game.models import DailyStat, Game, Operation, OpType, Source, StockItem, Store

from .base import GameTestCase


def fill_shelves(qty=500, price_ratio=None):
    """Plenty of stock everywhere (journal-consistent shortcuts are not needed for these tests)."""
    for item in StockItem.objects.select_related("product"):
        item.quantity = qty
        item.cost_basis = qty * item.product.unit_cost
        if price_ratio:
            item.price = int(item.product.base_price * price_ratio)
        item.save()


class DayCycleTests(GameTestCase):
    def test_closing_a_day_moves_the_calendar_and_charges_rent(self):
        summary = engine.close_day()
        self.assertEqual(Game.objects.get().day, 2)
        self.assertEqual(summary["day"], 1)
        rent = Operation.objects.get(type=OpType.RENT)
        self.assertEqual((rent.amount, rent.day, rent.source), (400, 1, Source.SYSTEM))
        self.assertEqual(self.cash(), 10_000 - 400)

    def test_empty_shelves_mean_missed_demand_not_sales(self):
        summary = engine.close_day()
        self.assertEqual(Operation.objects.filter(type=OpType.SALE).count(), 0)
        self.assertEqual(summary["revenue"], 0)
        self.assertGreater(summary["customers"], 0)
        stats = DailyStat.objects.all()
        self.assertTrue(stats.exists())
        for st in stats:
            self.assertEqual((st.sold_units, st.missed_units), (0, st.demand_units))
        self.assertEqual(summary["missed"], sum(s.demand_units for s in stats))

    def test_customers_buy_what_is_on_the_shelves(self):
        fill_shelves()
        summary = engine.close_day()
        sales = Operation.objects.filter(type=OpType.SALE)
        self.assertGreater(sales.count(), 0)
        self.assertEqual(summary["missed"], 0)
        self.assertEqual(sum(o.amount for o in sales), summary["revenue"])
        self.assertTrue(all(o.source == Source.SIM and o.customer for o in sales))
        self.assertEqual(self.cash(), 10_000 + summary["revenue"] - 400)

    def test_never_sells_more_than_the_shelf_holds(self):
        self.buy("water", 3)
        engine.close_day()
        self.assertGreaterEqual(self.item("water").quantity, 0)
        sold = sum(o.quantity for o in Operation.objects.filter(type=OpType.SALE, product__sku="water"))
        self.assertLessEqual(sold, 3)

    def test_same_seed_same_day(self):
        def run(seed_value):
            seed.new_game(seed=seed_value)      # database ids differ between runs, results must not
            fill_shelves()
            s = engine.simulate_days(3)
            return (s["customers"], s["units"], s["revenue"])

        a, b, c = run(7), run(7), run(8)
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_higher_prices_sell_fewer_units(self):
        def units(ratio):
            seed.new_game(seed=5)
            fill_shelves(qty=5000, price_ratio=ratio)
            return engine.simulate_days(10)["units"]

        self.assertGreater(units(1.0), units(1.8))

    def test_weekend_calendar(self):
        self.assertEqual([engine.is_weekend(d) for d in range(1, 9)],
                         [False] * 5 + [True, True, False])
        self.assertEqual(engine.day_label(6), "День 6 (Сб)")

    def test_simulation_is_limited_and_consistent(self):
        fill_shelves(qty=2000)
        total = engine.simulate_days(config.MAX_SIM_DAYS + 500)
        self.assertEqual(total["days"], config.MAX_SIM_DAYS)
        self.assertEqual(Game.objects.get().day, 1 + config.MAX_SIM_DAYS)
        self.assertEqual(
            Operation.objects.filter(type=OpType.RENT).count(), config.MAX_SIM_DAYS
        )


class JournalIntegrityTests(GameTestCase):
    def test_cached_totals_always_match_the_journal(self):
        # a busy mix: orders, sales, rent, withdrawal, many days
        for sku in ("water", "bread", "milk", "chips", "choco"):
            self.buy(sku, 20)
        book = self.book()
        book.withdraw(self.store.id, 500, day=1)
        book.flush()
        engine.simulate_days(40)
        result = reports.reconcile()
        self.assertTrue(result["ok"], result["issues"])
        self.assertTrue(result["identity"]["ok"])
        self.assertGreater(result["ops_count"], 100)

    def test_reconcile_detects_tampering(self):
        self.buy("water", 5)
        Store.objects.filter(pk=self.store.pk).update(cash=1)
        result = reports.reconcile()
        self.assertFalse(result["ok"])
        self.assertTrue(any("Касса" in issue for issue in result["issues"]))
