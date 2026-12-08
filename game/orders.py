"""Purchase orders.

Rules:
* Money is taken when goods ARRIVE (delivery = stock up, cash down).
* When an order is placed, its total is *reserved*: cash that is already
  promised to orders in transit cannot be promised again.
* A supplier with `lead_days = 0` delivers immediately.
"""
from django.db.models import F, Sum

from . import ledger
from .ledger import InsufficientFunds, InvalidOperation, cents_to_text
from .models import PurchaseOrder, PurchaseOrderLine, Source


def unit_cost(supplier, product):
    return (product.unit_cost * supplier.cost_percent + 50) // 100


def reserved_cash(store_id):
    total = (
        PurchaseOrder.objects.filter(store_id=store_id, status=PurchaseOrder.Status.PENDING)
        .aggregate(t=Sum("total_cost"))["t"]
    )
    return total or 0


def incoming_units(store_id=None):
    """{(store_id, product_id): units} for orders still in transit."""
    qs = PurchaseOrderLine.objects.filter(order__status=PurchaseOrder.Status.PENDING)
    if store_id is not None:
        qs = qs.filter(order__store_id=store_id)
    rows = qs.values("order__store_id", "product_id").annotate(units=Sum("quantity"))
    return {(r["order__store_id"], r["product_id"]): r["units"] for r in rows}


def place_order(book, store_id, supplier, lines, *, day, source=Source.PLAYER):
    """`lines` is a list of (product_id, quantity). Returns the created order.

    Raises InvalidOperation / InsufficientFunds with a message for the player.
    """
    game = book.game
    store = book.stores[store_id]
    lines = [(pid, qty) for pid, qty in lines if qty > 0]
    if not lines:
        raise InvalidOperation("В заказе нет ни одного товара: укажите количество хотя бы у одной позиции.")
    if supplier.min_stage > game.stage:
        raise InvalidOperation(f"Поставщик «{supplier.name}» откроется на следующем этапе.")

    priced = []
    for pid, qty in lines:
        product = book.products[pid]
        if product.min_stage > game.stage:
            raise InvalidOperation(f"«{product.name}» ещё не открыт.")
        if (store_id, pid) not in book.stock:
            raise InvalidOperation(f"«{product.name}» в этой точке не продаётся.")
        if qty < supplier.min_batch:
            raise InvalidOperation(
                f"«{supplier.name}» везёт от {supplier.min_batch} шт. на позицию, "
                f"а «{product.name}» заказано {qty} шт."
            )
        priced.append((product, qty, unit_cost(supplier, product)))

    total = sum(qty * cost for _, qty, cost in priced)
    reserved = reserved_cash(store_id)
    available = store.cash - reserved
    if total > available:
        details = dict(need=total, cash=store.cash, reserved=reserved, available=available)
        message = (
            f"Не хватает {cents_to_text(total - max(available, 0))}: заказ стоит {cents_to_text(total)}, "
            f"свободно {cents_to_text(max(available, 0))} "
            f"(в кассе {cents_to_text(store.cash)}"
            + (f", {cents_to_text(reserved)} уже занято заказами в пути" if reserved else "")
            + ")."
        )
        if len(priced) == 1:
            product, qty, cost = priced[0]
            max_units = max(available, 0) // cost
            details["max_units"] = max_units
            message += (
                f" Максимум, что можно взять сейчас: {max_units} шт. «{product.name}»."
                if max_units >= supplier.min_batch
                else f" На «{product.name}» не хватает даже на минимальную партию ({supplier.min_batch} шт.)."
            )
        raise InsufficientFunds(message, **details)

    order = PurchaseOrder.objects.create(
        store_id=store_id, supplier=supplier, placed_day=day, arrives_day=day + supplier.lead_days,
        source=source, total_cost=total,
    )
    PurchaseOrderLine.objects.bulk_create(
        [PurchaseOrderLine(order=order, product=p, quantity=q, unit_cost=c) for p, q, c in priced]
    )
    if supplier.lead_days == 0:
        deliver(book, order, day)
    return order


def deliver(book, order, day):
    lines = list(order.lines.all())
    book.receive_order(order, lines, day)
    order.status = PurchaseOrder.Status.DELIVERED
    order.delivered_day = day
    order.save(update_fields=["status", "delivered_day"])


def deliver_due(book, day):
    """Deliver everything due on or before `day`. An order the till can't pay for fails loudly."""
    delivered, failed = [], []
    due = PurchaseOrder.objects.filter(
        status=PurchaseOrder.Status.PENDING, arrives_day__lte=day
    ).select_related("supplier").order_by("id")
    for order in due:
        try:
            deliver(book, order, day)
            delivered.append(order)
        except InsufficientFunds as exc:
            order.status = PurchaseOrder.Status.FAILED
            order.failure_reason = f"При доставке на день {day} не хватило денег. {exc.message}"
            order.save(update_fields=["status", "failure_reason"])
            failed.append(order)
    return delivered, failed


def cancel_order(order):
    if order.status != PurchaseOrder.Status.PENDING:
        raise InvalidOperation("Отменить можно только заказ, который ещё в пути.")
    order.status = PurchaseOrder.Status.CANCELLED
    order.save(update_fields=["status"])
