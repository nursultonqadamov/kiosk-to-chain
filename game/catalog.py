"""Static catalog: products and suppliers. Prices are in cents."""

PRODUCTS = [
    # Kiosk
    dict(sku="water", name="Вода 0,5 л", emoji="💧", unit_cost=40, base_price=70, weight=1.6, min_stage=1),
    dict(sku="bread", name="Хлеб", emoji="🍞", unit_cost=60, base_price=100, weight=1.5, min_stage=1),
    dict(sku="milk", name="Молоко 1 л", emoji="🥛", unit_cost=110, base_price=170, weight=1.2, min_stage=1),
    dict(sku="chips", name="Чипсы", emoji="🥔", unit_cost=90, base_price=150, weight=1.0, min_stage=1),
    dict(sku="choco", name="Шоколад", emoji="🍫", unit_cost=80, base_price=140, weight=0.9, min_stage=1),
    # Shop
    dict(sku="eggs", name="Яйца, 10 шт", emoji="🥚", unit_cost=150, base_price=230, weight=1.0, min_stage=2),
    dict(sku="juice", name="Сок 1 л", emoji="🧃", unit_cost=120, base_price=200, weight=0.9, min_stage=2),
    dict(sku="pasta", name="Макароны", emoji="🍝", unit_cost=100, base_price=170, weight=0.8, min_stage=2),
    dict(sku="tea", name="Чай", emoji="🍵", unit_cost=180, base_price=290, weight=0.7, min_stage=2),
    dict(sku="soap", name="Мыло", emoji="🧼", unit_cost=70, base_price=130, weight=0.6, min_stage=2),
    # Chain
    dict(sku="cheese", name="Сыр", emoji="🧀", unit_cost=450, base_price=700, weight=0.7, min_stage=3),
    dict(sku="coffee", name="Кофе", emoji="☕", unit_cost=600, base_price=950, weight=0.6, min_stage=3),
    dict(sku="icecream", name="Мороженое", emoji="🍦", unit_cost=130, base_price=230, weight=0.9, min_stage=3),
]

SUPPLIERS = [
    dict(
        name="Рынок «Центральный»", cost_percent=100, lead_days=0, min_batch=1, min_stage=1,
        description="Платишь сегодня, товар на полке сегодня. Самая высокая цена.",
    ),
    dict(
        name="Оптовик «Бахор»", cost_percent=82, lead_days=1, min_batch=10, min_stage=2,
        description="Дешевле на 18%, привозит на следующий день. От 10 шт. на позицию.",
    ),
    dict(
        name="Центральный склад", cost_percent=70, lead_days=2, min_batch=30, min_stage=3,
        description="Дешевле на 30%, привозит через 2 дня. От 30 шт. на позицию.",
    ),
]
