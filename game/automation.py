"""Automation rules: "if stock (including goods in transit) <= N, order M units".

Rules run at the start of each new day, after deliveries arrive. Every time a rule
fires (or can't) it writes an AutomationLog row with stock before/after, so the
player can see exactly what automation did.
"""
from . import orders
from .ledger import InsufficientFunds, InvalidOperation, LedgerError
from .models import AutomationLog, AutomationRule, Source, Stage


def run(book, day):
    """Evaluate all enabled rules. Returns the list of log rows created."""
    if book.game.stage < Stage.SHOP:
        return []
    logs = []
    incoming = orders.incoming_units()
    rules = AutomationRule.objects.filter(enabled=True).select_related("supplier", "product")
    for rule in rules:
        item = book.stock.get((rule.store_id, rule.product_id))
        if item is None:
            continue
        coming = incoming.get((rule.store_id, rule.product_id), 0)
        if item.quantity + coming > rule.threshold:
            continue
        before = item.quantity
        base = dict(day=day, store_id=rule.store_id, rule=rule, product=rule.product,
                    stock_before=before, incoming_before=coming)
        try:
            order = orders.place_order(
                book, rule.store_id, rule.supplier, [(rule.product_id, rule.order_qty)],
                day=day, source=Source.AUTO,
            )
        except InsufficientFunds as exc:
            logs.append(AutomationLog(
                **base, status=AutomationLog.Status.NO_FUNDS, stock_after=before, message=exc.message))
            continue
        except LedgerError as exc:  # InvalidOperation: min batch, locked supplier, ...
            logs.append(AutomationLog(
                **base, status=AutomationLog.Status.INVALID, stock_after=before, message=exc.message))
            continue
        after = item.quantity
        arrival = "товар уже на полке" if order.status == "delivered" else f"приедет на день {order.arrives_day}"
        logs.append(AutomationLog(
            **base, status=AutomationLog.Status.ORDERED, stock_after=after, quantity=rule.order_qty,
            cost=order.total_cost, order=order,
            message=f"Остаток {before} шт. (в пути {coming}) ≤ порога {rule.threshold}: {arrival}.",
        ))
        rule.last_triggered_day = day
        rule.trigger_count += 1
        rule.save(update_fields=["last_triggered_day", "trigger_count"])
    AutomationLog.objects.bulk_create(logs)
    return logs


def validate_rule(game, store_id, product, supplier, threshold, order_qty):
    if game.stage < Stage.SHOP:
        raise InvalidOperation("Автоматизация откроется на этапе «Магазин».")
    if product.min_stage > game.stage:
        raise InvalidOperation(f"«{product.name}» ещё не открыт.")
    if supplier.min_stage > game.stage:
        raise InvalidOperation(f"Поставщик «{supplier.name}» ещё не открыт.")
    if threshold < 0:
        raise InvalidOperation("Порог не может быть отрицательным.")
    if order_qty < max(1, supplier.min_batch):
        raise InvalidOperation(
            f"Размер заказа не меньше минимальной партии поставщика: {max(1, supplier.min_batch)} шт."
        )
