from . import engine
from .models import Stage

NAV = [
    ("dashboard", "Магазин"),
    ("inventory", "Склад"),
    ("orders", "Закупки"),
    ("ledger", "Журнал"),
    ("automation", "Автоматизация"),
    ("reports", "Отчёты"),
    ("adaptation", "Адаптация"),
    ("network", "Сеть"),
]


def shell(request):
    game = getattr(request, "game", None)
    if game is None:
        return {}
    match = request.resolver_match
    current = match.url_name if match else ""
    nav = [
        {
            "name": name, "label": label, "active": name == current,
            "locked": name == "automation" and game.stage < Stage.SHOP,
        }
        for name, label in NAV
    ]
    return {
        "game": game,
        "stores": request.stores,
        "active_store": request.store,
        "day_label": engine.day_label(game.day),
        "stage_name": game.stage_config["name"],
        "network_cash": sum(s.cash for s in request.stores),
        "nav": nav,
        "next_day_label": engine.day_label(game.day + 1),
    }
