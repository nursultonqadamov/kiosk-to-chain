"""A scripted player, for screenshots and for reviewers who want a populated game in one command.

    python manage.py demo_game            # wipes the current game!

The script plays by the same rules as a human: it orders from the market, grows
the business only when the stage conditions are met, sets up automation rules,
takes some money out, and deliberately lets one product run out for a while so
the adaptation page has something to show.
"""
from django.db import transaction

from . import engine, orders, stages
from .ledger import Book, LedgerError
from .models import AutomationRule, Game, Product, Stage, StockItem, Store, Supplier
from .seed import new_game

STARVE_SKU = "milk"
STARVE_DAYS = range(8, 17)       # days on which the first store does not restock this product


def _restock(game, supplier, target, skip=()):
    book = Book(game)
    for store in book.stores.values():
        lines = []
        for (sid, pid), item in book.stock.items():
            product = book.products[pid]
            if sid != store.id or product.min_stage > game.stage or product.sku in skip:
                continue
            if AutomationRule.objects.filter(store=store, product=product, enabled=True).exists():
                continue
            if item.quantity < target // 2:
                lines.append((pid, max(target - item.quantity, supplier.min_batch)))
        if lines:
            try:
                with transaction.atomic():
                    orders.place_order(book, store.id, supplier, lines, day=game.day)
                    book.flush()
            except LedgerError:
                pass


def _add_rules(store, supplier, threshold, qty, day):
    game = Game.objects.get()
    for product in Product.objects.filter(min_stage__lte=game.stage):
        AutomationRule.objects.get_or_create(
            store=store, product=product,
            defaults=dict(supplier=supplier, threshold=threshold, order_qty=max(qty, supplier.min_batch),
                          created_day=day),
        )


def play_demo(days=70, seed=None):
    new_game(seed)
    market = Supplier.objects.get(min_stage=1)
    log = {"upgrades": [], "stores_opened": [], "withdrawn": 0}
    for _ in range(days):
        game = Game.objects.get()
        main = Store.objects.get(is_main=True)

        st = stages.status(game)
        if not st["final"] and st["can_upgrade"]:
            name = stages.upgrade(game)
            log["upgrades"].append((game.day, name))
            game = Game.objects.get()
            if game.stage == Stage.SHOP:
                _add_rules(main, Supplier.objects.get(min_stage=2), 12, 30, game.day)

        if game.stage == Stage.CHAIN and Store.objects.count() < 3:
            try:
                store = stages.open_store(game, f"Точка {Store.objects.count() + 1}", main.id)
                log["stores_opened"].append((game.day, store.name))
                _add_rules(store, Supplier.objects.get(min_stage=3), 25, 40, game.day)
            except LedgerError:
                pass

        if game.day % 10 == 0 and main.cash > 30_000:
            book = Book(game)
            book.withdraw(main.id, 10_000, game.day)
            book.flush()
            log["withdrawn"] += 10_000

        skip = (STARVE_SKU,) if game.day in STARVE_DAYS else ()
        # the first store is restocked by hand; skipped product stays empty to hurt its popularity
        _restock(game, market, 12 if game.stage == Stage.KIOSK else 24, skip)
        engine.close_day()

    game = Game.objects.get()
    log["day"], log["stage"] = game.day, game.stage
    return log
