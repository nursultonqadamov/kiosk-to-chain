from unittest import mock

from game import config, reports, stages
from game.ledger import InsufficientFunds, InvalidOperation
from game.models import Game, Operation, OpType, Product, Source, StockItem, Store

from .base import GameTestCase

EASY = {"cost": 1_000, "min_profit": -10**9, "min_days": 0}


class StageTests(GameTestCase):
    def test_conditions_are_visible_and_block_the_upgrade(self):
        st = stages.status(Game.objects.get())
        self.assertFalse(st["final"])
        self.assertFalse(st["can_upgrade"])
        self.assertEqual(len(st["conditions"]), 3)
        with self.assertRaises(InvalidOperation) as ctx:
            stages.upgrade(Game.objects.get())
        self.assertIn("Условия расширения не выполнены", ctx.exception.message)
        self.assertEqual(Game.objects.get().stage, 1)

    def test_upgrade_charges_unlocks_and_raises_rent(self):
        with mock.patch.dict(config.UPGRADE[2], EASY):
            self.assertTrue(stages.status(Game.objects.get())["can_upgrade"])
            stages.upgrade(Game.objects.get())
        game = Game.objects.get()
        self.assertEqual(game.stage, 2)
        self.assertEqual(self.cash(), 10_000 - 1_000)
        self.assertEqual(Operation.objects.filter(type=OpType.UPGRADE).count(), 1)
        self.assertEqual(Store.objects.get(pk=self.store.pk).rent_per_day, config.STAGES[2]["rent"])
        # new products appear on the shelves
        self.assertEqual(StockItem.objects.filter(store=self.store).count(),
                         Product.objects.filter(min_stage__lte=2).count())
        self.assertTrue(reports.reconcile()["ok"])

    def test_cannot_upgrade_without_money_for_it(self):
        patched = dict(EASY, cost=999_999)
        with mock.patch.dict(config.UPGRADE[2], patched):
            with self.assertRaises(InvalidOperation) as ctx:
                stages.upgrade(Game.objects.get())
        self.assertIn("Деньги в кассе", ctx.exception.message)

    def test_last_stage_has_no_next_step(self):
        self.to_stage(3)
        self.assertTrue(stages.status(Game.objects.get())["final"])
        with self.assertRaises(InvalidOperation):
            stages.upgrade(Game.objects.get())


class OpenStoreTests(GameTestCase):
    def rich_chain(self):
        game = self.to_stage(3)
        book = self.book()
        book.capital(self.store.id, 100_000, game.day, note="тест")
        book.flush()
        return Game.objects.get()

    def test_opening_a_store_costs_a_fee_and_moves_seed_money(self):
        game = self.rich_chain()
        before = self.cash()
        store = stages.open_store(game, "Точка на углу", self.store.id)
        fee, seed_money = config.STORE_OPEN["fee"], config.STORE_OPEN["seed_capital"]
        self.assertEqual(self.cash(), before - fee - seed_money)
        self.assertEqual(self.cash(store), seed_money)
        self.assertEqual(Operation.objects.filter(type=OpType.OPENING_FEE).count(), 1)
        self.assertEqual(Operation.objects.filter(type__startswith="transfer").count(), 2)
        self.assertEqual(StockItem.objects.filter(store=store).count(), Product.objects.count())
        self.assertTrue(reports.reconcile()["ok"])

    def test_not_enough_money_in_the_source_till(self):
        game = self.to_stage(3)
        with self.assertRaises(InsufficientFunds) as ctx:
            stages.open_store(game, "Точка", self.store.id)
        self.assertIn("нужно", ctx.exception.message)
        self.assertEqual(Store.objects.count(), 1)

    def test_only_in_the_chain_stage_and_up_to_the_limit(self):
        with self.assertRaises(InvalidOperation):
            stages.open_store(Game.objects.get(), "Точка", self.store.id)
        game = self.rich_chain()
        for i in range(config.STORE_OPEN["max_stores"] - 1):
            book = self.book()
            book.capital(self.store.id, 50_000, game.day)
            book.flush()
            stages.open_store(Game.objects.get(), f"Точка {i}", self.store.id)
        with self.assertRaises(InvalidOperation) as ctx:
            stages.open_store(Game.objects.get(), "Лишняя", self.store.id)
        self.assertIn("максимум", ctx.exception.message)


class ReportTests(GameTestCase):
    def scenario(self):
        self.buy("water", 10)                       # purchase 4.00 (not an expense)
        book = self.book()
        book.sell(self.store.id, self.product("water").id, 4, day=1, source=Source.PLAYER)   # 2.80, cogs 1.60
        book.charge(self.store.id, OpType.RENT, 400, 1, allow_overdraft=True)
        book.withdraw(self.store.id, 1_000, 1)      # not an expense
        book.flush()

    def test_profit_formula(self):
        self.scenario()
        r = reports.period_report(1, 1)
        self.assertEqual((r["revenue"], r["cogs"], r["expenses"]), (280, 160, 400))
        self.assertEqual(r["gross_profit"], 120)
        self.assertEqual(r["net_profit"], 120 - 400)
        self.assertEqual((r["purchases"], r["withdrawals"]), (400, 1_000))

    def test_cash_flow_adds_up_to_the_change_of_cash(self):
        self.scenario()
        r = reports.period_report(1, 1)
        self.assertTrue(r["cash_flow_check"])
        self.assertEqual(r["closing_cash"], self.cash())
        self.assertEqual(r["closing_cash"], 10_000 - 400 + 280 - 400 - 1_000)

    def test_accounting_identity_holds(self):
        self.scenario()
        rec = reports.reconcile()
        self.assertTrue(rec["ok"], rec["issues"])
        i = rec["identity"]
        self.assertEqual(i["left"], i["right"])
        self.assertEqual(i["owner"], 1_000)
        self.assertEqual(i["inventory"], 6 * 40)

    def test_period_and_store_filters(self):
        self.scenario()
        other = Store.objects.create(name="Другая")
        self.assertEqual(reports.period_report(1, 1, [other.id])["revenue"], 0)
        self.assertEqual(reports.period_report(2, 5)["revenue"], 0)
        self.assertEqual(reports.period_report(2, 5)["opening_cash"], reports.period_report(1, 1)["closing_cash"])

    def test_daily_series_has_one_row_per_day(self):
        self.scenario()
        series = reports.daily_series(1, 4)
        self.assertEqual([row["day"] for row in series], [1, 2, 3, 4])
        self.assertEqual(series[0]["profit"], 280 - 160 - 400)
        self.assertEqual(series[1]["revenue"], 0)
