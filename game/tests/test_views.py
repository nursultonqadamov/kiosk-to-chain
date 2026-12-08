import csv
import io
from unittest import mock

from django.urls import reverse

from game import config, engine
from game.models import (
    AutomationRule, Game, Operation, OpType, PurchaseOrder, StockItem, Store, Supplier,
)

from .base import GameTestCase
from .test_engine import fill_shelves

PAGES = ["dashboard", "inventory", "orders", "ledger", "automation", "reports", "adaptation", "network"]


class ViewTestCase(GameTestCase):
    def post(self, name, data=None, args=None):
        response = self.client.post(reverse(name, args=args), data or {}, follow=True)
        self.messages = [str(m) for m in response.context["messages"]]
        self.message_text = " ".join(self.messages)
        return response


class PageTests(ViewTestCase):
    def test_every_page_opens_on_a_fresh_game(self):
        for name in PAGES:
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_every_page_opens_in_the_chain_stage_with_lots_of_data(self):
        self.to_stage(3)
        book = self.book()
        book.capital(self.store.id, 200_000, 1)
        book.flush()
        from game import stages
        stages.open_store(Game.objects.get(), "Вторая", self.store.id)
        fill_shelves(qty=3000)
        engine.simulate_days(25)
        for name in PAGES:
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)
        self.assertEqual(self.client.get(reverse("ledger") + "?page=2").status_code, 200)

    def test_actions_refuse_get(self):
        for name in ("next_day", "simulate", "manual_sale", "withdraw", "order_create", "new_game"):
            with self.subTest(action=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 405)

    def test_first_visit_hints_at_empty_shelves(self):
        self.assertContains(self.client.get(reverse("dashboard")), "Полки пусты")


class SafetyTests(ViewTestCase):
    def test_next_param_cannot_redirect_off_site(self):
        response = self.client.post(reverse("next_day"), {"next": "https://evil.example/steal"})
        self.assertRedirects(response, reverse("dashboard"), fetch_redirect_response=False)
        response = self.client.post(reverse("next_day"), {"next": "/ledger/"})
        self.assertRedirects(response, "/ledger/", fetch_redirect_response=False)


class DayActionTests(ViewTestCase):
    def test_close_day_reports_what_happened(self):
        self.post("next_day")
        self.assertEqual(Game.objects.get().day, 2)
        self.assertIn("День 1 (Пн) закрыт", self.message_text)

    def test_simulate_validates_the_number_of_days(self):
        for bad in ("0", "abc", "", str(config.MAX_SIM_DAYS + 1)):
            with self.subTest(days=bad):
                self.post("simulate", {"days": bad})
                self.assertEqual(Game.objects.get().day, 1)
                self.assertTrue(self.messages)
        self.post("simulate", {"days": "5"})
        self.assertEqual(Game.objects.get().day, 6)


class SaleAndOrderTests(ViewTestCase):
    def test_order_then_sale_changes_stock_and_cash(self):
        self.post("order_create", {"supplier": self.market.id, f"qty_{self.product('bread').id}": "10"})
        self.assertIn("товар на полке", self.message_text)
        self.assertEqual(self.item("bread").quantity, 10)
        self.assertEqual(self.cash(), 10_000 - 600)
        self.post("manual_sale", {"product": self.product("bread").id, "qty": "4"})
        self.assertIn("Продано 4", self.message_text)
        self.assertEqual(self.item("bread").quantity, 6)
        self.assertEqual(self.cash(), 10_000 - 600 + 400)

    def test_cannot_sell_what_is_not_there_and_player_is_told_why(self):
        ops = Operation.objects.count()
        self.post("manual_sale", {"product": self.product("bread").id, "qty": "1"})
        self.assertIn("на складе 0", self.message_text)
        self.assertEqual(Operation.objects.count(), ops)

    def test_not_enough_money_for_an_order_is_explained(self):
        self.post("order_create", {"supplier": self.market.id, f"qty_{self.product('milk').id}": "500"})
        self.assertIn("Не хватает", self.message_text)
        self.assertIn("Максимум", self.message_text)
        self.assertEqual(PurchaseOrder.objects.count(), 0)
        self.assertEqual(self.cash(), 10_000)

    def test_bad_quantities(self):
        self.post("order_create", {"supplier": self.market.id})
        self.assertIn("нет ни одного товара", self.message_text)
        self.post("order_create", {"supplier": self.market.id, f"qty_{self.product('milk').id}": "abc"})
        self.assertIn("целое число", self.message_text)
        self.post("manual_sale", {"product": self.product("milk").id, "qty": "0"})
        self.assertIn("не меньше 1", self.message_text)

    def test_cancel_pending_order(self):
        self.to_stage(2)
        wholesaler = Supplier.objects.get(min_stage=2)
        self.post("order_create", {"supplier": wholesaler.id, f"qty_{self.product('water').id}": "20"})
        order = PurchaseOrder.objects.get()
        self.assertEqual(order.status, "pending")
        self.post("order_cancel", args=[order.id])
        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")


class MoneyActionTests(ViewTestCase):
    def test_withdraw_goes_to_owner_wallet(self):
        self.post("withdraw", {"amount": "12.50"})
        self.assertEqual(Game.objects.get().owner_cash, 1_250)
        self.assertEqual(self.cash(), 10_000 - 1_250)
        self.assertContains(self.client.get(reverse("dashboard")), "$12.50")

    def test_withdraw_validation(self):
        for bad in ("", "abc", "1.234", "-5", "0", "999999"):
            with self.subTest(amount=bad):
                self.post("withdraw", {"amount": bad})
                self.assertEqual(Game.objects.get().owner_cash, 0)
                self.assertTrue(self.messages)

    def test_set_price(self):
        item = self.item("water")
        self.post("set_price", {"item": item.id, "price": "0.95"})
        self.assertEqual(self.item("water").price, 95)
        self.assertIn("часть покупателей пройдёт мимо", self.message_text)
        self.post("set_price", {"item": item.id, "price": "0"})
        self.assertEqual(self.item("water").price, 95)
        self.post("set_price", {"item": item.id, "price": "500"})
        self.assertIn("слишком высокая", self.message_text)

    def test_upgrade_is_refused_until_conditions_are_met(self):
        self.post("upgrade_stage")
        self.assertIn("Условия расширения не выполнены", self.message_text)
        self.assertEqual(Game.objects.get().stage, 1)
        with mock.patch.dict(config.UPGRADE[2], {"cost": 1_000, "min_profit": -10**9, "min_days": 0}):
            self.post("upgrade_stage")
        self.assertEqual(Game.objects.get().stage, 2)


class AutomationViewTests(ViewTestCase):
    def test_locked_in_the_kiosk_stage(self):
        self.assertContains(self.client.get(reverse("automation")), "Откроется на этапе")
        self.post("rule_create", {"product": self.product("water").id, "supplier": self.market.id,
                                  "threshold": "5", "order_qty": "10"})
        self.assertIn("откроется", self.message_text)
        self.assertEqual(AutomationRule.objects.count(), 0)

    def test_create_toggle_delete(self):
        self.to_stage(2)
        wholesaler = Supplier.objects.get(min_stage=2)
        data = {"product": self.product("water").id, "supplier": wholesaler.id, "threshold": "5", "order_qty": "20"}
        self.post("rule_create", data)
        rule = AutomationRule.objects.get()
        self.post("rule_create", data)
        self.assertIn("уже есть", self.message_text)
        self.post("rule_toggle", args=[rule.id])
        rule.refresh_from_db()
        self.assertFalse(rule.enabled)
        self.post("rule_delete", args=[rule.id])
        self.assertEqual(AutomationRule.objects.count(), 0)

    def test_batch_size_is_validated(self):
        self.to_stage(2)
        wholesaler = Supplier.objects.get(min_stage=2)
        self.post("rule_create", {"product": self.product("water").id, "supplier": wholesaler.id,
                                  "threshold": "5", "order_qty": "3"})
        self.assertIn("минимальной партии", self.message_text)


class AdaptationViewTests(ViewTestCase):
    def test_settings_and_reset(self):
        engine.simulate_days(3)
        self.post("adaptation_settings", {"enabled": "on", "rate": "0.2", "target": "0.8",
                                          "min_factor": "0.5", "max_factor": "2"})
        game = Game.objects.get()
        self.assertEqual((game.adaptation_rate, game.adaptation_target), (0.2, 0.8))
        self.assertContains(self.client.get(reverse("adaptation")), "Параметры:")
        self.post("adaptation_reset")
        self.assertEqual(Game.objects.get().adaptation_rate, config.ADAPTATION_DEFAULTS["rate"])
        self.assertTrue(all(i.popularity == 1.0 for i in StockItem.objects.all()))

    def test_unchecked_box_switches_it_off_and_bad_input_is_explained(self):
        self.post("adaptation_settings", {"rate": "0.1", "target": "0.9", "min_factor": "0.6", "max_factor": "1.8"})
        self.assertFalse(Game.objects.get().adaptation_enabled)
        self.post("adaptation_settings", {"enabled": "on", "rate": "9", "target": "0.9",
                                          "min_factor": "0.6", "max_factor": "1.8"})
        self.assertIn("Скорость обучения", self.message_text)
        self.post("adaptation_settings", {"enabled": "on", "rate": "x", "target": "0.9",
                                          "min_factor": "0.6", "max_factor": "1.8"})
        self.assertIn("введите число", self.message_text)


class NetworkViewTests(ViewTestCase):
    def test_open_store_and_switch(self):
        self.to_stage(3)
        book = self.book()
        book.capital(self.store.id, 100_000, 1)
        book.flush()
        self.post("store_open", {"name": "У вокзала", "source": self.store.id})
        self.assertEqual(Store.objects.count(), 2)
        self.assertIn("Открыта точка", self.message_text)
        new = Store.objects.get(name="У вокзала")
        self.assertEqual(self.client.session["store_id"], new.id)
        self.assertContains(self.client.get(reverse("dashboard")), "У вокзала")
        self.post("select_store", {"store": self.store.id})
        self.assertEqual(self.client.session["store_id"], self.store.id)

    def test_locked_before_the_chain_stage(self):
        self.post("store_open", {"name": "Рано", "source": self.store.id})
        self.assertIn("Торговая сеть", self.message_text)
        self.assertEqual(Store.objects.count(), 1)


class NewGameTests(ViewTestCase):
    def test_new_game_wipes_progress(self):
        fill_shelves()
        engine.simulate_days(5)
        self.post("new_game", {"seed": "77"})
        game = Game.objects.get()
        self.assertEqual((game.day, game.seed, game.stage), (1, 77, 1))
        self.assertEqual(Operation.objects.count(), 1)
        self.assertEqual(Operation.objects.get().type, OpType.CAPITAL)

    def test_bad_seed(self):
        self.post("new_game", {"seed": "abc"})
        self.assertIn("Seed", self.message_text)
        self.assertEqual(Game.objects.get().seed, config.DEFAULT_SEED)


class LedgerViewTests(ViewTestCase):
    def setUp(self):
        super().setUp()
        for sku in ("bread", "water", "milk"):
            self.buy(sku, 30)
        engine.simulate_days(6)

    def rows(self, query=""):
        response = self.client.get(reverse("ledger") + query)
        return response, list(response.context["page"].object_list)

    def test_pagination_and_page_size(self):
        response, rows = self.rows()
        total = Operation.objects.count()
        self.assertEqual(len(rows), min(config.PAGE_SIZE, total))
        self.assertEqual(response.context["page"].paginator.count, total)
        self.assertEqual(rows[0].id, Operation.objects.latest("id").id)       # newest first

    def test_filters(self):
        _, rows = self.rows(f"?type={OpType.SALE}")
        self.assertTrue(rows and all(r.type == OpType.SALE for r in rows))
        _, rows = self.rows(f"?product={self.product('bread').id}")
        self.assertTrue(rows and all(r.product.sku == "bread" for r in rows))
        _, rows = self.rows("?day_from=2&day_to=3")
        self.assertTrue(rows and all(2 <= r.day <= 3 for r in rows))
        _, rows = self.rows("?source=sim")
        self.assertTrue(rows and all(r.source == "sim" for r in rows))

    def test_search_ignores_case_in_cyrillic(self):
        _, rows = self.rows("?q=хлеб")
        self.assertTrue(rows and all(r.product and r.product.sku == "bread" for r in rows))
        _, rows = self.rows("?q=аренда")
        self.assertTrue(rows and all(r.type == OpType.RENT for r in rows))
        _, rows = self.rows("?q=такого-нет-нигде")
        self.assertEqual(rows, [])

    def test_empty_filter_result_says_so(self):
        response = self.client.get(reverse("ledger") + "?q=такого-нет-нигде")
        self.assertContains(response, "Под этот фильтр записей нет")

    def test_totals_follow_the_filter_not_the_page(self):
        response, _ = self.rows(f"?type={OpType.SALE}")
        sales = Operation.objects.filter(type=OpType.SALE)
        self.assertEqual(response.context["totals"]["ops"], sales.count())
        self.assertEqual(response.context["totals"]["revenue"], sum(o.amount for o in sales))

    def test_csv_export_matches_the_journal(self):
        response = self.client.get(reverse("ledger") + "?format=csv")
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        body = b"".join(response.streaming_content).decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(body)))
        self.assertEqual(len(rows) - 1, Operation.objects.count())
        cash_col = rows[0].index("Изменение кассы")
        self.assertEqual(round(sum(float(r[cash_col]) for r in rows[1:]) * 100), sum(
            Operation.objects.values_list("cash_delta", flat=True)))

    def test_csv_respects_filters(self):
        response = self.client.get(reverse("ledger") + f"?format=csv&type={OpType.RENT}")
        body = b"".join(response.streaming_content).decode("utf-8-sig")
        self.assertEqual(len(list(csv.reader(io.StringIO(body)))) - 1,
                         Operation.objects.filter(type=OpType.RENT).count())


class ReportViewTests(ViewTestCase):
    def setUp(self):
        super().setUp()
        for sku in ("bread", "water"):
            self.buy(sku, 40)
        engine.simulate_days(10)

    def test_presets_and_store_filter(self):
        for query in ("", "?range=7", "?range=30", f"?store={self.store.id}", "?range=custom&day_from=2&day_to=5"):
            with self.subTest(query=query):
                self.assertEqual(self.client.get(reverse("reports") + query).status_code, 200)
        response = self.client.get(reverse("reports") + "?range=custom&day_from=2&day_to=5")
        self.assertEqual((response.context["d0"], response.context["d1"]), (2, 5))

    def test_bad_custom_period_is_explained_and_falls_back(self):
        response = self.client.get(reverse("reports") + "?range=custom&day_from=9&day_to=3")
        self.assertIn("позже конца", response.context["error"])
        self.assertEqual(response.context["d0"], 1)
        response = self.client.get(reverse("reports") + "?range=custom&day_from=x&day_to=3")
        self.assertIn("целое число", response.context["error"])

    def test_page_shows_a_reconciled_journal(self):
        response = self.client.get(reverse("reports"))
        self.assertTrue(response.context["rec"]["ok"])
        self.assertContains(response, "всё сходится")
