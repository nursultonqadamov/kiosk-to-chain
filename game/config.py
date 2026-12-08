"""Game balance constants. Money is always stored as integer cents."""

CURRENCY = "$"
DEFAULT_SEED = 2026
START_CAPITAL = 10_000          # 100.00 invested into the first kiosk
MAX_SIM_DAYS = 365              # per "simulate" click
PAGE_SIZE = 50
DAY_NAMES = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]

# Customers
WEEKEND_FACTOR = 1.25           # days 6 and 7 of each week
PRICE_ELASTICITY = 1.8          # demand weight ~ (reference_price / price) ** elasticity
LINES_PER_CUSTOMER = ((1, 2, 3), (55, 30, 15))   # (values, weights)
QTY_PER_LINE = ((1, 2, 3), (70, 22, 8))

# Stages: 1 = kiosk, 2 = shop, 3 = chain
STAGES = {
    1: {"name": "Ларёк", "base_customers": 14, "rent": 400, "shelf_capacity": 30},
    2: {"name": "Магазин", "base_customers": 26, "rent": 1200, "shelf_capacity": 60},
    3: {"name": "Торговая сеть", "base_customers": 26, "rent": 1200, "shelf_capacity": 100},
}

# Conditions and cost to move INTO the given stage.
UPGRADE = {
    2: {"cost": 8_000, "min_profit": 12_000, "min_days": 7},
    3: {"cost": 40_000, "min_profit": 60_000, "min_days": 10},
}

# What a stage opens up (shown to the player).
UNLOCKS = {
    2: [
        "5 новых товаров: яйца, сок, макароны, чай, мыло",
        "Оптовик «Бахор»: цена ниже на 18%, доставка за 1 день",
        "Автоматизация: правила автозаказа",
        "Больше покупателей и более дорогая аренда",
    ],
    3: [
        "Премиальные товары: сыр, кофе, мороженое",
        "Центральный склад: цена ниже на 30%, доставка за 2 дня",
        "Открытие новых точек (до 5 всего); стартовые деньги точке — из кассы выбранной точки",
    ],
}

# Opening an additional store (chain stage only).
STORE_OPEN = {"fee": 25_000, "seed_capital": 15_000, "max_stores": 5, "traffic": 0.85}

# Adaptation of customer interest (see game/adaptation.py).
ADAPTATION_DEFAULTS = {
    "enabled": True,
    "rate": 0.12,        # learning rate
    "target": 0.90,      # target share of demand that must be served
    "min_factor": 0.60,
    "max_factor": 1.80,
}
