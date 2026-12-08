from game import adaptation, config, engine
from game.models import AdaptationLog, DailyStat, Game, Operation, StockItem

from .base import GameTestCase
from .test_engine import fill_shelves


class NextFactorTests(GameTestCase):
    def test_serving_everyone_slowly_raises_interest(self):
        new = adaptation.next_factor(1.0, 1.0, rate=0.12, target=0.9, lo=0.6, hi=1.8)
        self.assertAlmostEqual(new, 1.012)

    def test_empty_shelf_lowers_interest_faster(self):
        new = adaptation.next_factor(1.0, 0.0, rate=0.12, target=0.9, lo=0.6, hi=1.8)
        self.assertAlmostEqual(new, 1 - 0.12 * 0.9)

    def test_factor_stays_inside_bounds(self):
        self.assertEqual(adaptation.next_factor(0.61, 0.0, 0.5, 0.9, 0.6, 1.8), 0.6)
        self.assertEqual(adaptation.next_factor(1.79, 1.0, 0.5, 0.1, 0.6, 1.8), 1.8)


class AdaptationInGameTests(GameTestCase):
    def test_stockouts_lower_popularity_and_the_evidence_is_saved(self):
        engine.close_day()                          # shelves are empty
        item = self.item("water")
        self.assertLess(item.popularity, 1.0)
        stat = DailyStat.objects.get(store=self.store, product__sku="water", day=1)
        self.assertEqual((stat.popularity_before, stat.sold_units), (1.0, 0))
        self.assertAlmostEqual(stat.popularity_after, item.popularity)

    def test_reliable_shelves_raise_popularity(self):
        fill_shelves()
        engine.simulate_days(5)
        popularities = [i.popularity for i in StockItem.objects.all()]
        self.assertTrue(all(p >= 1.0 for p in popularities))
        self.assertTrue(any(p > 1.0 for p in popularities))

    def test_starved_product_loses_share_of_sales(self):
        fill_shelves(qty=100_000)
        starve = self.item("milk")
        starve.quantity = starve.cost_basis = 0
        starve.save()
        engine.simulate_days(15)
        self.assertLess(self.item("milk").popularity, 0.5 + 0.2)   # fell towards the minimum
        self.assertGreaterEqual(self.item("milk").popularity, self.game.adaptation_min)

    def test_adaptation_can_be_switched_off(self):
        game = Game.objects.get()
        game.adaptation_enabled = False
        game.save()
        engine.simulate_days(3)
        self.assertTrue(all(i.popularity == 1.0 for i in StockItem.objects.all()))

    def test_changing_or_resetting_never_touches_recorded_operations(self):
        fill_shelves()
        engine.simulate_days(4)
        snapshot = list(Operation.objects.order_by("id").values_list(
            "id", "day", "type", "product_id", "quantity", "amount", "cash_delta", "cash_after"))
        adaptation.update_settings(Game.objects.get(), enabled=True, rate=0.3, target=0.8, lo=0.5, hi=2.0)
        adaptation.reset(Game.objects.get())
        after = list(Operation.objects.order_by("id").values_list(
            "id", "day", "type", "product_id", "quantity", "amount", "cash_delta", "cash_after"))
        self.assertEqual(snapshot, after)

    def test_reset_restores_defaults_and_logs_it(self):
        engine.simulate_days(3)
        adaptation.update_settings(Game.objects.get(), enabled=False, rate=0.3, target=0.8, lo=0.5, hi=2.0)
        adaptation.reset(Game.objects.get())
        game = Game.objects.get()
        d = config.ADAPTATION_DEFAULTS
        self.assertEqual(
            (game.adaptation_enabled, game.adaptation_rate, game.adaptation_target,
             game.adaptation_min, game.adaptation_max),
            (d["enabled"], d["rate"], d["target"], d["min_factor"], d["max_factor"]),
        )
        self.assertTrue(all(i.popularity == 1.0 for i in StockItem.objects.all()))
        kinds = list(AdaptationLog.objects.values_list("kind", flat=True))
        self.assertIn("reset", kinds)
        self.assertIn("settings", kinds)

    def test_settings_are_validated(self):
        game = Game.objects.get()
        bad = [
            dict(rate=0.0, target=0.9, lo=0.6, hi=1.8),
            dict(rate=0.9, target=0.9, lo=0.6, hi=1.8),
            dict(rate=0.1, target=0.1, lo=0.6, hi=1.8),
            dict(rate=0.1, target=0.9, lo=1.2, hi=1.8),
            dict(rate=0.1, target=0.9, lo=0.6, hi=0.9),
        ]
        for kwargs in bad:
            with self.assertRaises(ValueError):
                adaptation.update_settings(game, enabled=True, **kwargs)

    def test_narrower_bounds_pull_existing_factors_inside(self):
        item = self.item("water")
        item.popularity = 1.7
        item.save()
        adaptation.update_settings(Game.objects.get(), enabled=True, rate=0.1, target=0.9, lo=0.8, hi=1.2)
        self.assertEqual(self.item("water").popularity, 1.2)
