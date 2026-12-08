"""Creating a fresh game, and a scripted demo."""
from django.db import transaction

from . import catalog, config
from .ledger import Book
from .models import (
    AdaptationLog, AutomationLog, AutomationRule, DailyStat, Game, Operation, Product, PurchaseOrder,
    PurchaseOrderLine, Stage, StockItem, Store, Supplier,
)
from .stages import ensure_stock_items


@transaction.atomic
def new_game(seed=None):
    """Wipe everything and start from one kiosk with the starting capital."""
    for model in (
        AutomationLog, AutomationRule, AdaptationLog, DailyStat, Operation,
        PurchaseOrderLine, PurchaseOrder, StockItem, Store, Supplier, Product, Game,
    ):
        model.objects.all().delete()

    game = Game.objects.create(pk=1, seed=config.DEFAULT_SEED if seed is None else seed)
    Product.objects.bulk_create([Product(**p) for p in catalog.PRODUCTS])
    Supplier.objects.bulk_create([Supplier(**s) for s in catalog.SUPPLIERS])
    store = Store.objects.create(
        name="Ларёк «У дома»", rent_per_day=config.STAGES[Stage.KIOSK]["rent"], is_main=True,
    )
    ensure_stock_items(game)
    book = Book(game)
    book.capital(store.id, config.START_CAPITAL, game.day)
    book.flush()
    return game


def get_game():
    game = Game.objects.first()
    return game if game else new_game()
