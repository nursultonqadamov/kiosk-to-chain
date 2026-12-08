"""Reports are always computed from the journal, never from cached totals.

    revenue      = Σ amount of sales
    cogs         = Σ cost of goods sold (weighted-average cost of the units sold)
    expenses     = rent + opening fees + expansion
    net profit   = revenue − cogs − expenses

Purchases are NOT an expense (they turn into inventory) and owner withdrawals
are NOT an expense (they are shown separately).
"""
from django.db.models import Count, Q, Sum
from django.db.models.functions import Coalesce

from .models import Game, Operation, OpType, StockItem, Store


def _sum(field, **flt):
    return Coalesce(Sum(field, filter=Q(**flt) if flt else None), 0)


AGGREGATES = dict(
    ops=Count("id"),
    revenue=_sum("amount", type=OpType.SALE),
    cogs=_sum("cogs", type=OpType.SALE),
    units_sold=_sum("quantity", type=OpType.SALE),
    sales_count=Count("id", filter=Q(type=OpType.SALE)),
    purchases=_sum("amount", type=OpType.DELIVERY),
    rent=_sum("amount", type=OpType.RENT),
    opening_fees=_sum("amount", type=OpType.OPENING_FEE),
    upgrades=_sum("amount", type=OpType.UPGRADE),
    withdrawals=_sum("amount", type=OpType.WITHDRAWAL),
    capital=_sum("amount", type=OpType.CAPITAL),
    transfers_in=_sum("amount", type=OpType.TRANSFER_IN),
    transfers_out=_sum("amount", type=OpType.TRANSFER_OUT),
    cash_delta=_sum("cash_delta"),
    stock_delta=_sum("stock_delta"),
    cost_delta=_sum("cost_delta"),
    owner_delta=_sum("owner_delta"),
)


def aggregate(qs):
    data = qs.aggregate(**AGGREGATES)
    data["expenses"] = data["rent"] + data["opening_fees"] + data["upgrades"]
    data["gross_profit"] = data["revenue"] - data["cogs"]
    data["net_profit"] = data["gross_profit"] - data["expenses"]
    data["margin_pct"] = round(100 * data["gross_profit"] / data["revenue"], 1) if data["revenue"] else None
    return data


def period_report(day_from, day_to, store_ids=None):
    qs = Operation.objects.all()
    if store_ids is not None:
        qs = qs.filter(store_id__in=store_ids)
    opening_cash = qs.filter(day__lt=day_from).aggregate(c=Coalesce(Sum("cash_delta"), 0))["c"]
    data = aggregate(qs.filter(day__gte=day_from, day__lte=day_to))
    data["opening_cash"] = opening_cash
    data["closing_cash"] = opening_cash + data["cash_delta"]
    # Cash flow breakdown: where did the till money go?
    data["cash_flow"] = [
        ("Выручка от продаж", data["revenue"]),
        ("Закупки товара", -data["purchases"]),
        ("Аренда", -data["rent"]),
        ("Открытие точек и расширение", -(data["opening_fees"] + data["upgrades"])),
        ("Забрал владелец", -data["withdrawals"]),
        ("Стартовый капитал", data["capital"]),
        ("Переводы между точками (сальдо)", data["transfers_in"] - data["transfers_out"]),
    ]
    data["cash_flow_check"] = sum(v for _, v in data["cash_flow"]) == data["cash_delta"]
    return data


def daily_series(day_from, day_to, store_ids=None):
    qs = Operation.objects.filter(day__gte=day_from, day__lte=day_to)
    if store_ids is not None:
        qs = qs.filter(store_id__in=store_ids)
    rows = qs.values("day").annotate(
        revenue=_sum("amount", type=OpType.SALE),
        cogs=_sum("cogs", type=OpType.SALE),
        expenses=_sum("amount", type__in=[OpType.RENT, OpType.OPENING_FEE, OpType.UPGRADE]),
        units=_sum("quantity", type=OpType.SALE),
    ).order_by("day")
    by_day = {r["day"]: r for r in rows}
    series = []
    for day in range(day_from, day_to + 1):
        r = by_day.get(day, {"revenue": 0, "cogs": 0, "expenses": 0, "units": 0})
        series.append({
            "day": day, "revenue": r["revenue"], "cogs": r["cogs"], "expenses": r["expenses"],
            "units": r["units"], "profit": r["revenue"] - r["cogs"] - r["expenses"],
        })
    return series


def net_profit_total():
    return aggregate(Operation.objects.all())["net_profit"]


def reconcile():
    """Recompute every cached total from the journal and compare.

    Returns a dict with per-store rows, per-product rows, the owner wallet and
    the accounting identity   cash + owner wallet + inventory(at cost) = capital + net profit.
    """
    game = Game.objects.get()
    issues = []

    cash_rows = []
    journal = {
        r["store_id"]: r
        for r in Operation.objects.values("store_id").annotate(
            cash=_sum("cash_delta"), cost=_sum("cost_delta")
        )
    }
    for store in Store.objects.all():
        j = journal.get(store.id, {"cash": 0, "cost": 0})
        ok = j["cash"] == store.cash
        cash_rows.append({"store": store, "stored": store.cash, "journal": j["cash"], "ok": ok})
        if not ok:
            issues.append(f"Касса «{store.name}»: хранится {store.cash}, по журналу {j['cash']}")

    stock_journal = {
        (r["store_id"], r["product_id"]): r
        for r in Operation.objects.filter(product__isnull=False)
        .values("store_id", "product_id")
        .annotate(units=_sum("stock_delta"), cost=_sum("cost_delta"))
    }
    stock_rows = []
    for item in StockItem.objects.select_related("store", "product"):
        j = stock_journal.get((item.store_id, item.product_id), {"units": 0, "cost": 0})
        ok = j["units"] == item.quantity and j["cost"] == item.cost_basis
        stock_rows.append({"item": item, "journal_units": j["units"], "journal_cost": j["cost"], "ok": ok})
        if not ok:
            issues.append(
                f"Остаток «{item.product.name}» в «{item.store.name}»: хранится {item.quantity} шт. / "
                f"{item.cost_basis}, по журналу {j['units']} шт. / {j['cost']}"
            )

    owner_journal = Operation.objects.aggregate(o=Coalesce(Sum("owner_delta"), 0))["o"]
    owner_ok = owner_journal == game.owner_cash
    if not owner_ok:
        issues.append(f"Деньги владельца: хранится {game.owner_cash}, по журналу {owner_journal}")

    totals = aggregate(Operation.objects.all())
    cash_total = sum(r["stored"] for r in cash_rows)
    inventory = sum(i.cost_basis for i in StockItem.objects.all())
    left = cash_total + game.owner_cash + inventory
    right = totals["capital"] + totals["net_profit"]
    identity_ok = left == right
    if not identity_ok:
        issues.append(f"Баланс не сошёлся: {left} ≠ {right}")

    return {
        "ok": not issues,
        "issues": issues,
        "cash_rows": cash_rows,
        "stock_rows": stock_rows,
        "owner": {"stored": game.owner_cash, "journal": owner_journal, "ok": owner_ok},
        "identity": {
            "cash": cash_total, "owner": game.owner_cash, "inventory": inventory, "left": left,
            "capital": totals["capital"], "net_profit": totals["net_profit"], "right": right,
            "ok": identity_ok,
        },
        "ops_count": totals["ops"],
    }
