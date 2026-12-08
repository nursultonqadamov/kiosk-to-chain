"""Data model.

The single source of truth for money and stock is the `Operation` journal.
`Store.cash`, `StockItem.quantity/cost_basis` and `Game.owner_cash` are cached
running totals that must always equal the sums over the journal
(see game/reports.py::reconcile).
"""
from django.db import models
from django.db.models import Q

from . import config


class Stage(models.IntegerChoices):
    KIOSK = 1, "Ларёк"
    SHOP = 2, "Магазин"
    CHAIN = 3, "Торговая сеть"


class OpType(models.TextChoices):
    CAPITAL = "capital", "Стартовый капитал"
    DELIVERY = "delivery", "Поставка"
    SALE = "sale", "Продажа"
    RENT = "rent", "Аренда"
    OPENING_FEE = "opening_fee", "Открытие точки"
    UPGRADE = "upgrade", "Расширение"
    WITHDRAWAL = "withdrawal", "Вывод владельцу"
    TRANSFER_OUT = "transfer_out", "Перевод: отправлено"
    TRANSFER_IN = "transfer_in", "Перевод: получено"


# Operations that reduce profit.
EXPENSE_TYPES = (OpType.RENT, OpType.OPENING_FEE, OpType.UPGRADE)


class Source(models.TextChoices):
    PLAYER = "player", "Игрок"
    AUTO = "auto", "Автоматизация"
    SIM = "sim", "Симуляция покупателей"
    SYSTEM = "system", "Система"


class Game(models.Model):
    """Singleton (pk=1): global game state and adaptation parameters."""

    day = models.PositiveIntegerField(default=1)
    stage = models.PositiveSmallIntegerField(choices=Stage.choices, default=Stage.KIOSK)
    stage_since_day = models.PositiveIntegerField(default=1)
    owner_cash = models.BigIntegerField(default=0)
    seed = models.IntegerField(default=config.DEFAULT_SEED)
    last_day_summary = models.JSONField(default=dict, blank=True)

    adaptation_enabled = models.BooleanField(default=config.ADAPTATION_DEFAULTS["enabled"])
    adaptation_rate = models.FloatField(default=config.ADAPTATION_DEFAULTS["rate"])
    adaptation_target = models.FloatField(default=config.ADAPTATION_DEFAULTS["target"])
    adaptation_min = models.FloatField(default=config.ADAPTATION_DEFAULTS["min_factor"])
    adaptation_max = models.FloatField(default=config.ADAPTATION_DEFAULTS["max_factor"])

    def __str__(self):
        return f"Game(day={self.day}, stage={self.stage})"

    @property
    def stage_config(self):
        return config.STAGES[self.stage]


class Store(models.Model):
    name = models.CharField(max_length=80)
    cash = models.BigIntegerField(default=0)
    rent_per_day = models.PositiveIntegerField(default=0)
    traffic = models.FloatField(default=1.0)
    opened_day = models.PositiveIntegerField(default=1)
    is_main = models.BooleanField(default=False)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return self.name


class Product(models.Model):
    sku = models.SlugField(unique=True)
    name = models.CharField(max_length=60)
    emoji = models.CharField(max_length=8)
    unit_cost = models.PositiveIntegerField(help_text="Market purchase price, cents")
    base_price = models.PositiveIntegerField(help_text="Reference retail price, cents")
    weight = models.FloatField(default=1.0, help_text="Base popularity among customers")
    min_stage = models.PositiveSmallIntegerField(default=1)

    class Meta:
        ordering = ["min_stage", "id"]

    def __str__(self):
        return self.name


class Supplier(models.Model):
    name = models.CharField(max_length=80)
    cost_percent = models.PositiveIntegerField(default=100)
    lead_days = models.PositiveIntegerField(default=0)
    min_batch = models.PositiveIntegerField(default=1)
    min_stage = models.PositiveSmallIntegerField(default=1)
    description = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["min_stage", "id"]

    def __str__(self):
        return self.name


class StockItem(models.Model):
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="stock")
    product = models.ForeignKey(Product, on_delete=models.CASCADE)
    quantity = models.IntegerField(default=0)
    cost_basis = models.BigIntegerField(default=0, help_text="Total cost of units on hand, cents")
    price = models.PositiveIntegerField(help_text="Retail price in this store, cents")
    popularity = models.FloatField(default=1.0, help_text="Adaptive customer-interest factor")

    class Meta:
        unique_together = [("store", "product")]
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gte=0), name="stock_qty_non_negative"),
        ]

    @property
    def avg_cost(self):
        return self.cost_basis / self.quantity if self.quantity else 0


class PurchaseOrder(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "В пути"
        DELIVERED = "delivered", "Доставлен"
        FAILED = "failed", "Не доставлен"
        CANCELLED = "cancelled", "Отменён"

    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="orders")
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT)
    placed_day = models.PositiveIntegerField()
    arrives_day = models.PositiveIntegerField()
    delivered_day = models.PositiveIntegerField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.PLAYER)
    total_cost = models.BigIntegerField(default=0)
    failure_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        indexes = [models.Index(fields=["status", "arrives_day"])]


class PurchaseOrderLine(models.Model):
    order = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name="lines")
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    quantity = models.PositiveIntegerField()
    unit_cost = models.PositiveIntegerField(help_text="Frozen at placement, cents")


class Operation(models.Model):
    """One journal entry. Immutable once written."""

    day = models.PositiveIntegerField()
    store = models.ForeignKey(Store, on_delete=models.PROTECT, related_name="operations")
    type = models.CharField(max_length=20, choices=OpType.choices)
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.PLAYER)
    product = models.ForeignKey(Product, null=True, blank=True, on_delete=models.PROTECT)
    quantity = models.IntegerField(default=0)
    unit_price = models.IntegerField(default=0)
    amount = models.BigIntegerField(default=0, help_text="Gross value, always positive")
    cogs = models.BigIntegerField(default=0, help_text="Cost of goods sold (sales only)")
    cash_delta = models.BigIntegerField(default=0)
    stock_delta = models.IntegerField(default=0)
    cost_delta = models.BigIntegerField(default=0, help_text="Change of inventory value at cost")
    owner_delta = models.BigIntegerField(default=0, help_text="Change of owner's wallet")
    cash_after = models.BigIntegerField(default=0)
    stock_after = models.IntegerField(null=True, blank=True)
    order = models.ForeignKey(PurchaseOrder, null=True, blank=True, on_delete=models.SET_NULL)
    related_store = models.ForeignKey(
        Store, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    customer = models.PositiveIntegerField(null=True, blank=True, help_text="Receipt number within the day")
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["store", "day"]),
            models.Index(fields=["type", "day"]),
            models.Index(fields=["product", "day"]),
        ]


class DailyStat(models.Model):
    """Customer demand per store/product/day, including the part we could not serve."""

    store = models.ForeignKey(Store, on_delete=models.CASCADE)
    product = models.ForeignKey(Product, on_delete=models.CASCADE)
    day = models.PositiveIntegerField()
    demand_units = models.PositiveIntegerField()
    sold_units = models.PositiveIntegerField()
    missed_units = models.PositiveIntegerField()
    popularity_before = models.FloatField()
    popularity_after = models.FloatField()

    class Meta:
        unique_together = [("store", "product", "day")]
        indexes = [models.Index(fields=["store", "product", "day"])]


class AutomationRule(models.Model):
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="rules")
    product = models.ForeignKey(Product, on_delete=models.CASCADE)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT)
    threshold = models.PositiveIntegerField(help_text="Reorder when stock (incl. in transit) <= this")
    order_qty = models.PositiveIntegerField()
    enabled = models.BooleanField(default=True)
    created_day = models.PositiveIntegerField(default=1)
    last_triggered_day = models.PositiveIntegerField(null=True, blank=True)
    trigger_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["id"]
        unique_together = [("store", "product")]


class AutomationLog(models.Model):
    class Status(models.TextChoices):
        ORDERED = "ordered", "Заказ создан"
        NO_FUNDS = "no_funds", "Не хватило денег"
        INVALID = "invalid", "Правило не выполнено"

    day = models.PositiveIntegerField()
    store = models.ForeignKey(Store, on_delete=models.CASCADE)
    rule = models.ForeignKey(AutomationRule, null=True, on_delete=models.SET_NULL)
    product = models.ForeignKey(Product, on_delete=models.CASCADE)
    status = models.CharField(max_length=10, choices=Status.choices)
    stock_before = models.IntegerField()
    incoming_before = models.IntegerField(default=0)
    stock_after = models.IntegerField()
    quantity = models.IntegerField(default=0)
    cost = models.BigIntegerField(default=0)
    order = models.ForeignKey(PurchaseOrder, null=True, blank=True, on_delete=models.SET_NULL)
    message = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-id"]


class AdaptationLog(models.Model):
    """Changes of adaptation parameters made by the player (settings and resets)."""

    day = models.PositiveIntegerField()
    kind = models.CharField(max_length=20)
    description = models.CharField(max_length=300)

    class Meta:
        ordering = ["-id"]
