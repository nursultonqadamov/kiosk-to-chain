import csv
import decimal
from functools import wraps

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.http import StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from . import adaptation, automation, config, engine, orders, reports, seed, stages
from .ledger import Book, LedgerError, cents_to_text
from .models import (
    AdaptationLog, AutomationLog, AutomationRule, DailyStat, Operation, OpType, Product, PurchaseOrder,
    Source, Stage, StockItem, Store, Supplier,
)


# ------------------------------------------------------------------ helpers
def parse_int(raw, label, minimum=None, maximum=None):
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        raise ValueError(f"{label}: введите целое число.")
    if minimum is not None and value < minimum:
        raise ValueError(f"{label}: не меньше {minimum}.")
    if maximum is not None and value > maximum:
        raise ValueError(f"{label}: не больше {maximum}.")
    return value


def parse_float(raw, label):
    try:
        return float(str(raw).strip().replace(",", "."))
    except (TypeError, ValueError):
        raise ValueError(f"{label}: введите число, например 0.15.")


def parse_money(raw, label="Сумма"):
    try:
        value = decimal.Decimal(str(raw).replace(" ", "").replace(",", "."))
    except decimal.InvalidOperation:
        raise ValueError(f"{label}: введите число, например 12.50.")
    if not value.is_finite() or value != value.quantize(decimal.Decimal("0.01")):
        raise ValueError(f"{label}: не больше двух знаков после запятой.")
    return int(value * 100)


def back(request, default="dashboard"):
    target = request.POST.get("next", "")
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        return redirect(target)
    return redirect(default)


def action(view):
    """POST-only view; ledger and validation errors become a message for the player."""

    @wraps(view)
    @require_POST
    def wrapper(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except LedgerError as exc:
            messages.error(request, exc.message)
        except ValueError as exc:
            messages.error(request, str(exc))
        return back(request)

    return wrapper


def _unlocked_items(game, store):
    return (
        StockItem.objects.filter(store=store, product__min_stage__lte=game.stage)
        .select_related("product").order_by("product__min_stage", "product_id")
    )


def _store_filter(raw):
    """'all' / '' -> None, '3' -> [3]"""
    if raw and str(raw).isdigit() and Store.objects.filter(id=int(raw)).exists():
        return [int(raw)]
    return None


# ---------------------------------------------------------------- dashboard
def dashboard(request):
    game, store = request.game, request.store
    cap = game.stage_config["shelf_capacity"]
    incoming = orders.incoming_units(store.id)
    shelves = []
    for item in _unlocked_items(game, store):
        level = "out" if item.quantity == 0 else "low" if item.quantity <= max(3, cap * 0.2) else "ok"
        shelves.append({
            "item": item, "p": item.product, "level": level,
            "fill": min(100, round(100 * item.quantity / cap)),
            "incoming": incoming.get((store.id, item.product_id), 0),
        })
    day = game.day
    last = (game.last_day_summary or {}).get("stores", {}).get(str(store.id))
    series = reports.daily_series(max(1, day - 14), day - 1, [store.id]) if day > 1 else []
    week = reports.period_report(max(1, day - 7), day - 1, [store.id]) if day > 1 else None
    all_items = StockItem.objects.filter(store=store)
    total_units = sum(i.quantity for i in all_items)
    reserved = orders.reserved_cash(store.id)
    recent = Operation.objects.filter(store=store).select_related("product").order_by("-id")[:8]
    context = {
        "shelves": shelves,
        "sellable": [s for s in shelves if s["item"].quantity > 0],
        "last": last,
        "last_summary": game.last_day_summary or None,
        "walkers": list(range(min((last or {}).get("customers", 0), 9))),
        "series": series,
        "profit_series": [r["profit"] for r in series],
        "week": week,
        "store_inventory": sum(i.cost_basis for i in all_items),
        "network_inventory": StockItem.objects.aggregate(t=Sum("cost_basis"))["t"] or 0,
        "reserved": reserved,
        "available": store.cash - reserved,
        "recent": recent,
        "stage": stages.status(game),
        "empty_start": total_units == 0 and not Operation.objects.filter(type=OpType.SALE).exists(),
        "low_items": [s for s in shelves if s["level"] != "ok"],
        "max_days": config.MAX_SIM_DAYS,
        "stores_count": len(request.stores),
    }
    return render(request, "game/dashboard.html", context)


@action
def next_day(request):
    s = engine.close_day()
    parts = [
        f"{engine.day_label(s['day'])} закрыт: покупателей {s['customers']}, продано {s['units']} шт., "
        f"выручка {cents_to_text(s['revenue'])}, аренда {cents_to_text(s['rent'])}."
    ]
    if s["missed"]:
        parts.append(f"Из-за пустых полок упущено {s['missed']} шт.")
    if s["delivered"]:
        parts.append(f"Привезли заказов: {s['delivered']}.")
    if s["auto_orders"]:
        parts.append(f"Автоматизация заказала товар: {s['auto_orders']}.")
    if s["failed_orders"]:
        parts.append(f"Не доставлено из-за нехватки денег: {s['failed_orders']}.")
    messages.success(request, " ".join(parts))
    return back(request)


@action
def simulate(request):
    n = parse_int(request.POST.get("days"), "Количество дней", 1, config.MAX_SIM_DAYS)
    t = engine.simulate_days(n)
    messages.success(
        request,
        f"Прошло дней: {t['days']} (с {t['from_day']} по {t['to_day'] - 1}). Покупателей {t['customers']}, "
        f"продано {t['units']} шт., выручка {cents_to_text(t['revenue'])}, упущено {t['missed']} шт. "
        f"Заказов автоматизации: {t['auto_orders']}. Все операции — в журнале.",
    )
    return back(request)


@action
def manual_sale(request):
    store = request.store
    product = get_object_or_404(Product, id=parse_int(request.POST.get("product"), "Товар"))
    qty = parse_int(request.POST.get("qty", "1"), "Количество", 1)
    book = Book(request.game)
    op = book.sell(store.id, product.id, qty, day=request.game.day, source=Source.PLAYER)
    book.flush()
    messages.success(
        request,
        f"Продано {qty} × {product.name} за {cents_to_text(op.amount)}. "
        f"На полке осталось {op.stock_after} шт.",
    )
    return back(request)


@action
def withdraw(request):
    store = get_object_or_404(Store, id=parse_int(request.POST.get("store", request.store.id), "Точка"))
    amount = parse_money(request.POST.get("amount"), "Сумма вывода")
    book = Book(request.game)
    book.withdraw(store.id, amount, request.game.day)
    book.flush()
    messages.success(
        request,
        f"Вы забрали {cents_to_text(amount)} из кассы «{store.name}». Теперь это ваши личные деньги: "
        f"в прибыль магазина они не входят.",
    )
    return back(request)


@action
def upgrade_stage(request):
    name = stages.upgrade(request.game)
    messages.success(request, f"Новый этап: «{name}». Загляните в «Склад» и «Закупки» — там появились новые возможности.")
    return redirect("dashboard")


@action
def select_store(request):
    store = get_object_or_404(Store, id=parse_int(request.POST.get("store"), "Точка"))
    request.session["store_id"] = store.id
    return back(request)


@action
def new_game(request):
    raw = request.POST.get("seed", "").strip()
    seed.new_game(parse_int(raw, "Seed") if raw else None)
    request.session.flush()
    messages.success(request, "Новая игра: один ларёк и стартовый капитал. Прежние данные удалены.")
    return redirect("dashboard")


# ---------------------------------------------------------------- inventory
def inventory(request):
    game, store = request.game, request.store
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    incoming = orders.incoming_units(store.id)
    since = max(1, game.day - 7)
    sold7 = {
        r["product_id"]: r["s"]
        for r in DailyStat.objects.filter(store=store, day__gte=since)
        .values("product_id").annotate(s=Sum("sold_units"))
    }
    rows = []
    for item in _unlocked_items(game, store):
        p = item.product
        if q and q.lower() not in p.name.lower():
            continue
        if status == "out" and item.quantity != 0:
            continue
        if status == "in" and item.quantity == 0:
            continue
        if status == "low" and not (0 < item.quantity <= 10):
            continue
        rows.append({
            "item": item, "p": p, "incoming": incoming.get((store.id, p.id), 0),
            "sold7": sold7.get(p.id, 0),
            "value_cost": item.cost_basis, "value_retail": item.quantity * item.price,
            "margin": round(100 * (item.price - item.avg_cost) / item.price, 1)
            if item.quantity and item.price else None,
        })
    totals = {
        "units": sum(r["item"].quantity for r in rows),
        "cost": sum(r["value_cost"] for r in rows),
        "retail": sum(r["value_retail"] for r in rows),
    }
    locked = Product.objects.filter(min_stage__gt=game.stage).order_by("min_stage", "id")
    return render(request, "game/inventory.html", {
        "rows": rows, "totals": totals, "q": q, "status": status, "locked": locked,
        "next_stage_name": config.STAGES.get(game.stage + 1, {}).get("name"),
    })


@action
def set_price(request):
    item = get_object_or_404(
        StockItem.objects.select_related("product"), id=parse_int(request.POST.get("item"), "Товар"),
        store_id=request.store.id,
    )
    price = parse_money(request.POST.get("price"), "Цена")
    if price < 1:
        raise ValueError("Цена должна быть не меньше $0.01.")
    if price > item.product.base_price * 10:
        raise ValueError(f"Цена слишком высокая: не больше {cents_to_text(item.product.base_price * 10)}.")
    old = item.price
    item.price = price
    item.save(update_fields=["price"])
    hint = ""
    if price > item.product.base_price:
        hint = " Дороже привычной цены — часть покупателей пройдёт мимо."
    messages.success(request, f"«{item.product.name}»: цена {cents_to_text(old)} → {cents_to_text(price)}.{hint}")
    return back(request, "inventory")


# ------------------------------------------------------------------- orders
def orders_page(request):
    game, store = request.game, request.store
    suppliers = list(Supplier.objects.all())
    available_suppliers = [s for s in suppliers if s.min_stage <= game.stage]
    locked_suppliers = [s for s in suppliers if s.min_stage > game.stage]
    pending = (
        PurchaseOrder.objects.filter(store=store, status=PurchaseOrder.Status.PENDING)
        .select_related("supplier").prefetch_related("lines__product").order_by("arrives_day", "id")
    )
    history = (
        PurchaseOrder.objects.filter(store=store).exclude(status=PurchaseOrder.Status.PENDING)
        .select_related("supplier").prefetch_related("lines__product").order_by("-id")[:25]
    )
    reserved = orders.reserved_cash(store.id)
    selected = request.GET.get("supplier")
    default_supplier = next((s for s in available_suppliers if str(s.id) == selected), available_suppliers[0])
    incoming = orders.incoming_units(store.id)
    rows = [
        {
            "item": it, "p": it.product, "incoming": incoming.get((store.id, it.product_id), 0),
            "cost": orders.unit_cost(default_supplier, it.product),
        }
        for it in _unlocked_items(game, store)
    ]
    return render(request, "game/orders.html", {
        "suppliers": available_suppliers, "locked_suppliers": locked_suppliers, "pending": pending,
        "history": history, "reserved": reserved, "available": store.cash - reserved, "rows": rows,
        "default_supplier": default_supplier,
    })


@action
def order_create(request):
    store, game = request.store, request.game
    supplier = get_object_or_404(Supplier, id=parse_int(request.POST.get("supplier"), "Поставщик"))
    lines = []
    for product in Product.objects.filter(min_stage__lte=game.stage):
        raw = request.POST.get(f"qty_{product.id}", "").strip()
        if raw:
            lines.append((product.id, parse_int(raw, f"«{product.name}»", 0)))
    book = Book(game)
    order = orders.place_order(book, store.id, supplier, lines, day=game.day, source=Source.PLAYER)
    book.flush()
    if order.status == PurchaseOrder.Status.DELIVERED:
        messages.success(
            request,
            f"Заказ №{order.id} принят: товар на полке, из кассы ушло {cents_to_text(order.total_cost)}.",
        )
    else:
        messages.success(
            request,
            f"Заказ №{order.id} отправлен: приедет в день {order.arrives_day}. Деньги "
            f"({cents_to_text(order.total_cost)}) спишутся при доставке, пока они зарезервированы.",
        )
    return back(request, "orders")


@action
def order_cancel(request, order_id):
    order = get_object_or_404(PurchaseOrder, id=order_id, store_id=request.store.id)
    orders.cancel_order(order)
    messages.success(request, f"Заказ №{order.id} отменён, резерв денег снят.")
    return back(request, "orders")


# ------------------------------------------------------------------- ledger
def _search_q(q):
    """SQLite's LIKE is case-sensitive for Cyrillic, so names and labels are matched in Python."""
    ql = q.lower()
    products = [p.id for p in Product.objects.all() if ql in p.name.lower()]
    stores = [s.id for s in Store.objects.all() if ql in s.name.lower()]
    types = [value for value, label in OpType.choices if ql in label.lower()]
    sources = [value for value, label in Source.choices if ql in label.lower()]
    return (
        Q(product_id__in=products) | Q(store_id__in=stores) | Q(type__in=types)
        | Q(source__in=sources) | Q(note__icontains=q)
    )


def _ledger_queryset(request):
    g = request.GET
    f = {k: g.get(k, "").strip() for k in ("store", "type", "source", "product", "q", "day_from", "day_to")}
    qs = Operation.objects.select_related("store", "product", "related_store")
    if f["store"].isdigit():
        qs = qs.filter(store_id=int(f["store"]))
    if f["type"] in OpType.values:
        qs = qs.filter(type=f["type"])
    if f["source"] in Source.values:
        qs = qs.filter(source=f["source"])
    if f["product"].isdigit():
        qs = qs.filter(product_id=int(f["product"]))
    if f["q"]:
        qs = qs.filter(_search_q(f["q"]))
    if f["day_from"].isdigit():
        qs = qs.filter(day__gte=int(f["day_from"]))
    if f["day_to"].isdigit():
        qs = qs.filter(day__lte=int(f["day_to"]))
    return f, qs.order_by("-id")


class _Echo:
    def write(self, value):
        return value


def _cents(value):
    return f"{value / 100:.2f}"


def _ledger_csv(qs):
    writer = csv.writer(_Echo())
    header = ["№", "День", "Точка", "Тип", "Источник", "Товар", "Кол-во", "Цена за ед.", "Сумма",
              "Себестоимость", "Изменение кассы", "Изменение остатка", "Касса после", "Остаток после",
              "Изменение у владельца", "Примечание"]

    def rows():
        yield "﻿" + writer.writerow(header)
        for op in qs.order_by("id").iterator(chunk_size=2000):
            yield writer.writerow([
                op.id, op.day, op.store.name, op.get_type_display(), op.get_source_display(),
                op.product.name if op.product else "", op.quantity or "", _cents(op.unit_price) if op.unit_price else "",
                _cents(op.amount), _cents(op.cogs) if op.cogs else "", _cents(op.cash_delta), op.stock_delta or "",
                _cents(op.cash_after), "" if op.stock_after is None else op.stock_after,
                _cents(op.owner_delta) if op.owner_delta else "", op.note,
            ])

    response = StreamingHttpResponse(rows(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="journal.csv"'
    return response


def ledger(request):
    f, qs = _ledger_queryset(request)
    if request.GET.get("format") == "csv":
        return _ledger_csv(qs)
    totals = reports.aggregate(qs.order_by())
    page = Paginator(qs, config.PAGE_SIZE).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    params.pop("format", None)
    csv_params = params.copy()
    csv_params["format"] = "csv"
    return render(request, "game/ledger.html", {
        "page": page, "f": f, "totals": totals, "op_types": OpType.choices, "sources": Source.choices,
        "products": Product.objects.all(), "qs_no_page": params.urlencode(), "csv_query": csv_params.urlencode(),
        "filtered": any(f.values()),
    })


# ------------------------------------------------------------------ reports
def reports_page(request):
    game = request.game
    last_day = game.day
    g = request.GET
    ids = _store_filter(g.get("store"))
    preset = g.get("range", "all")
    error = None
    d0, d1 = 1, last_day
    if preset == "7":
        d0 = max(1, last_day - 6)
    elif preset == "30":
        d0 = max(1, last_day - 29)
    elif preset == "custom":
        try:
            d0 = parse_int(g.get("day_from", "1"), "С дня", 1, last_day)
            d1 = parse_int(g.get("day_to", last_day), "По день", 1, last_day)
            if d0 > d1:
                raise ValueError("Начало периода позже конца: поменяйте дни местами.")
        except ValueError as exc:
            error = str(exc)
            d0, d1 = 1, last_day
    report = reports.period_report(d0, d1, ids)
    series = reports.daily_series(max(d0, d1 - 59), d1, ids)
    by_store = []
    if ids is None and len(request.stores) > 1:
        for s in request.stores:
            r = reports.period_report(d0, d1, [s.id])
            by_store.append({"store": s, "r": r})
    return render(request, "game/reports.html", {
        "report": report, "series": series, "series_truncated": d1 - d0 + 1 > 60,
        "profit_series": [r["profit"] for r in series], "by_store": by_store, "d0": d0, "d1": d1,
        "preset": preset, "store_param": str(ids[0]) if ids else "all", "error": error,
        "rec": reports.reconcile(), "last_day": last_day,
    })


# --------------------------------------------------------------- automation
def automation_page(request):
    game, store = request.game, request.store
    locked = game.stage < Stage.SHOP
    rules = AutomationRule.objects.filter(store=store).select_related("product", "supplier")
    incoming = orders.incoming_units(store.id)
    rule_rows = []
    for rule in rules:
        item = StockItem.objects.filter(store=store, product=rule.product).first()
        rule_rows.append({
            "rule": rule, "stock": item.quantity if item else 0,
            "incoming": incoming.get((store.id, rule.product_id), 0),
        })
    used = set(rules.values_list("product_id", flat=True))
    free_products = [p for p in Product.objects.filter(min_stage__lte=game.stage) if p.id not in used]
    logs = AutomationLog.objects.filter(store=store).select_related("product", "order")[:40]
    return render(request, "game/automation.html", {
        "locked": locked, "rule_rows": rule_rows, "free_products": free_products,
        "suppliers": Supplier.objects.filter(min_stage__lte=game.stage), "logs": logs,
        "unlock_stage": config.STAGES[Stage.SHOP]["name"],
    })


@action
def rule_create(request):
    game, store = request.game, request.store
    product = get_object_or_404(Product, id=parse_int(request.POST.get("product"), "Товар"))
    supplier = get_object_or_404(Supplier, id=parse_int(request.POST.get("supplier"), "Поставщик"))
    threshold = parse_int(request.POST.get("threshold"), "Порог", 0)
    qty = parse_int(request.POST.get("order_qty"), "Размер заказа", 1)
    automation.validate_rule(game, store.id, product, supplier, threshold, qty)
    if AutomationRule.objects.filter(store=store, product=product).exists():
        raise ValueError(f"Для «{product.name}» правило уже есть: измените или удалите его.")
    AutomationRule.objects.create(
        store=store, product=product, supplier=supplier, threshold=threshold, order_qty=qty,
        created_day=game.day,
    )
    messages.success(
        request,
        f"Правило создано: когда «{product.name}» (с учётом товара в пути) останется {threshold} шт. или меньше, "
        f"заказывать {qty} шт. у «{supplier.name}».",
    )
    return back(request, "automation")


@action
def rule_toggle(request, rule_id):
    rule = get_object_or_404(AutomationRule, id=rule_id, store_id=request.store.id)
    rule.enabled = not rule.enabled
    rule.save(update_fields=["enabled"])
    messages.success(request, f"Правило для «{rule.product.name}» {'включено' if rule.enabled else 'выключено'}.")
    return back(request, "automation")


@action
def rule_delete(request, rule_id):
    rule = get_object_or_404(AutomationRule, id=rule_id, store_id=request.store.id)
    name = rule.product.name
    rule.delete()
    messages.success(request, f"Правило для «{name}» удалено. История срабатываний осталась в журнале автоматизации.")
    return back(request, "automation")


# --------------------------------------------------------------- adaptation
def adaptation_page(request):
    game, store = request.game, request.store
    since = max(1, game.day - 14)
    stats = DailyStat.objects.filter(store=store, day__gte=since).order_by("-day")
    by_product = {}
    for st in stats:
        by_product.setdefault(st.product_id, []).append(st)
    rows = []
    for item in _unlocked_items(game, store):
        history = by_product.get(item.product_id, [])
        demand = sum(s.demand_units for s in history)
        sold = sum(s.sold_units for s in history)
        lo, hi = game.adaptation_min, game.adaptation_max
        rows.append({
            "item": item, "p": item.product, "history": history[:6],
            "demand": demand, "sold": sold, "missed": demand - sold,
            "fill": round(100 * sold / demand) if demand else None,
            "pos": max(0, min(100, round(100 * (item.popularity - lo) / (hi - lo)))) if hi > lo else 50,
            "changed": abs(item.popularity - 1.0) > 0.005,
        })
    return render(request, "game/adaptation.html", {
        "rows": rows, "log": AdaptationLog.objects.all()[:15], "defaults": config.ADAPTATION_DEFAULTS,
        "is_default": (
            game.adaptation_enabled == config.ADAPTATION_DEFAULTS["enabled"]
            and game.adaptation_rate == config.ADAPTATION_DEFAULTS["rate"]
            and game.adaptation_target == config.ADAPTATION_DEFAULTS["target"]
            and game.adaptation_min == config.ADAPTATION_DEFAULTS["min_factor"]
            and game.adaptation_max == config.ADAPTATION_DEFAULTS["max_factor"]
        ),
        "any_changed": any(r["changed"] for r in rows),
        "window": since,
        "drop_pct": round(game.adaptation_rate * game.adaptation_target * 100, 1),
        "grow_pct": round(game.adaptation_rate * (1 - game.adaptation_target) * 100, 1),
    })


@action
def adaptation_settings(request):
    p = request.POST
    adaptation.update_settings(
        request.game,
        enabled=p.get("enabled") == "on",
        rate=parse_float(p.get("rate"), "Скорость обучения"),
        target=parse_float(p.get("target"), "Целевая доля"),
        lo=parse_float(p.get("min_factor"), "Минимум"),
        hi=parse_float(p.get("max_factor"), "Максимум"),
    )
    messages.success(request, "Параметры адаптации сохранены. Они влияют только на будущие дни.")
    return back(request, "adaptation")


@action
def adaptation_reset(request):
    adaptation.reset(request.game)
    messages.success(request, "Адаптация сброшена: интерес покупателей снова 1,00 у всех товаров, параметры — начальные. "
                              "Проведённые операции не изменились.")
    return back(request, "adaptation")


# ------------------------------------------------------------------ network
def network(request):
    game = request.game
    day = game.day
    cards = []
    for s in request.stores:
        week = reports.period_report(max(1, day - 7), max(1, day - 1), [s.id]) if day > 1 else None
        last = (game.last_day_summary or {}).get("stores", {}).get(str(s.id))
        cards.append({
            "store": s, "week": week, "last": last,
            "inventory": StockItem.objects.filter(store=s).aggregate(t=Sum("cost_basis"))["t"] or 0,
        })
    cfg = config.STORE_OPEN
    return render(request, "game/network.html", {
        "cards": cards, "cfg": cfg, "need": cfg["fee"] + cfg["seed_capital"],
        "can_open": game.stage >= Stage.CHAIN and len(request.stores) < cfg["max_stores"],
        "chain": game.stage >= Stage.CHAIN, "full": len(request.stores) >= cfg["max_stores"],
        "stage": stages.status(game),
    })


@action
def store_open(request):
    store = stages.open_store(request.game, request.POST.get("name"), parse_int(request.POST.get("source"), "Касса"))
    request.session["store_id"] = store.id
    messages.success(
        request,
        f"Открыта точка «{store.name}». Она получила {cents_to_text(config.STORE_OPEN['seed_capital'])} "
        f"стартовых денег — полки пустые, закажите товар.",
    )
    return redirect("dashboard")
