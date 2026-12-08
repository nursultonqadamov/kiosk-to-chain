from django.test import TestCase

from game import reports
from game.demo import play_demo
from game.models import AutomationLog, DailyStat, Game, Operation, Store


class DemoTests(TestCase):
    def test_scripted_player_grows_the_business_by_the_rules_and_the_books_balance(self):
        log = play_demo(days=45)
        game = Game.objects.get()
        self.assertEqual(game.day, 46)
        self.assertGreaterEqual(game.stage, 2)
        self.assertTrue(log["upgrades"])
        self.assertTrue(AutomationLog.objects.filter(status="ordered").exists())
        self.assertTrue(DailyStat.objects.filter(missed_units__gt=0).exists())   # the starved product
        rec = reports.reconcile()
        self.assertTrue(rec["ok"], rec["issues"])
        self.assertTrue(rec["identity"]["ok"])
        self.assertGreaterEqual(Store.objects.count(), 1)

    def test_demo_is_repeatable(self):
        def totals():
            play_demo(days=20, seed=3)
            r = reports.aggregate(Operation.objects.all())
            return r["revenue"], r["ops"]

        self.assertEqual(totals(), totals())
