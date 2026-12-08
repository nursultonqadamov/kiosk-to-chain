"""Business growth: kiosk -> shop -> chain, and opening extra stores."""
from django.db import transaction

from . import config, reports
from .ledger import Book, InsufficientFunds, InvalidOperation, cents_to_text
from .models import Game, OpType, Product, Source, Stage, StockItem, Store


def ensure_stock_items(game):
    """Make sure every store has a shelf slot for every product unlocked at the current stage."""
    existing = set(StockItem.objects.values_list("store_id", "product_id"))
    new = [
        StockItem(store=store, product=product, price=product.base_price)
        for store in Store.objects.all()
        for product in Product.objects.filter(min_stage__lte=game.stage)
        if (store.id, product.id) not in existing
    ]
    StockItem.objects.bulk_create(new)


def status(game):
    """Everything the UI needs to show progress to the next stage."""
    if game.stage >= Stage.CHAIN:
        return {"final": True, "stage_name": game.stage_config["name"]}
    nxt = game.stage + 1
    cfg = config.UPGRADE[nxt]
    main = Store.objects.filter(is_main=True).first()
    profit = reports.net_profit_total()
    days = game.day - game.stage_since_day
    conditions = [
        {"label": "Чистая прибыль за всё время", "current": profit, "required": cfg["min_profit"],
         "money": True, "ok": profit >= cfg["min_profit"]},
        {"label": "Дней на этом этапе", "current": days, "required": cfg["min_days"],
         "money": False, "ok": days >= cfg["min_days"]},
        {"label": "Деньги в кассе главной точки (на оплату расширения)", "current": main.cash,
         "required": cfg["cost"], "money": True, "ok": main.cash >= cfg["cost"]},
    ]
    for c in conditions:
        c["pct"] = max(0, min(100, int(100 * c["current"] / c["required"]))) if c["required"] else 100
    return {
        "final": False,
        "next_stage": nxt,
        "next_name": config.STAGES[nxt]["name"],
        "cost": cfg["cost"],
        "conditions": conditions,
        "can_upgrade": all(c["ok"] for c in conditions),
        "unlocks": config.UNLOCKS[nxt],
        "stage_name": game.stage_config["name"],
    }


@transaction.atomic
def upgrade(game):
    st = status(game)
    if st["final"]:
        raise InvalidOperation("Это последний этап: у вас уже торговая сеть.")
    if not st["can_upgrade"]:
        missing = [c["label"] for c in st["conditions"] if not c["ok"]]
        raise InvalidOperation("Условия расширения не выполнены: " + "; ".join(missing) + ".")
    main = Store.objects.get(is_main=True)
    nxt = st["next_stage"]
    book = Book(game)
    book.charge(
        main.id, OpType.UPGRADE, st["cost"], game.day, source=Source.PLAYER,
        note=f"Расширение до этапа «{config.STAGES[nxt]['name']}»",
    )
    game.stage = nxt
    game.stage_since_day = game.day
    main.rent_per_day = config.STAGES[nxt]["rent"]
    main.save(update_fields=["rent_per_day"])
    book.flush()
    ensure_stock_items(game)
    return config.STAGES[nxt]["name"]


@transaction.atomic
def open_store(game, name, source_store_id):
    """Chain stage: open a new point. Fee is an expense, seed capital is a transfer."""
    cfg = config.STORE_OPEN
    if game.stage < Stage.CHAIN:
        raise InvalidOperation("Новые точки открываются на этапе «Торговая сеть».")
    if Store.objects.count() >= cfg["max_stores"]:
        raise InvalidOperation(f"В сети уже {cfg['max_stores']} точек — это максимум.")
    name = (name or "").strip()
    if not name:
        raise InvalidOperation("Назовите новую точку.")
    source = Store.objects.get(id=source_store_id)
    need = cfg["fee"] + cfg["seed_capital"]
    if source.cash < need:
        raise InsufficientFunds(
            f"Для открытия нужно {cents_to_text(need)} в кассе «{source.name}» "
            f"({cents_to_text(cfg['fee'])} взнос + {cents_to_text(cfg['seed_capital'])} стартовых денег "
            f"новой точке), сейчас там {cents_to_text(source.cash)}.",
            need=need, have=source.cash,
        )
    store = Store.objects.create(
        name=name, cash=0, rent_per_day=config.STAGES[game.stage]["rent"],
        traffic=cfg["traffic"], opened_day=game.day,
    )
    ensure_stock_items(game)
    book = Book(game)
    book.charge(source.id, OpType.OPENING_FEE, cfg["fee"], game.day, source=Source.PLAYER,
                note=f"Открытие точки «{name}»")
    book.transfer(source.id, store.id, cfg["seed_capital"], game.day, note=f"Стартовые деньги для «{name}»")
    book.flush()
    return store
