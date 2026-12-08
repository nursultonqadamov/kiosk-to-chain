"""The only module that changes money and stock.

`Book` is a unit of work: it loads stores and stock into memory, applies
operations there, and `flush()` writes the journal and the cached totals in
a few bulk queries. Callers wrap a Book in `transaction.atomic()`, so a failed
operation leaves no partial state behind.
"""
from .models import Operation, OpType, Product, Source, StockItem, Store


class LedgerError(Exception):
    """Base error. `message` is shown to the player as is."""

    def __init__(self, message, **details):
        super().__init__(message)
        self.message = message
        self.details = details


class InsufficientStock(LedgerError):
    pass


class InsufficientFunds(LedgerError):
    pass


class InvalidOperation(LedgerError):
    pass


def cents_to_text(cents):
    sign = "−" if cents < 0 else ""
    cents = abs(int(cents))
    return f"{sign}${cents // 100:,}.{cents % 100:02d}".replace(",", " ")


class Book:
    def __init__(self, game):
        self.game = game
        self.stores = {s.id: s for s in Store.objects.all()}
        self.products = {p.id: p for p in Product.objects.all()}
        self.stock = {(si.store_id, si.product_id): si for si in StockItem.objects.all()}
        self.ops = []

    # ------------------------------------------------------------------ core
    def _add_op(self, store, op_type, day, *, source, product=None, quantity=0, unit_price=0,
                amount=0, cogs=0, cash_delta=0, stock_delta=0, cost_delta=0, owner_delta=0,
                stock_after=None, order=None, customer=None, related_store=None, note=""):
        store.cash += cash_delta
        self.game.owner_cash += owner_delta
        op = Operation(
            day=day, store_id=store.id, type=op_type, source=source,
            product_id=product.id if product else None,
            quantity=quantity, unit_price=unit_price, amount=amount, cogs=cogs,
            cash_delta=cash_delta, stock_delta=stock_delta, cost_delta=cost_delta,
            owner_delta=owner_delta, cash_after=store.cash, stock_after=stock_after,
            order_id=order.id if order else None, customer=customer,
            related_store_id=related_store.id if related_store else None, note=note,
        )
        self.ops.append(op)
        return op

    def flush(self):
        if self.ops:
            Operation.objects.bulk_create(self.ops, batch_size=500)
            self.ops = []
        Store.objects.bulk_update(list(self.stores.values()), ["cash"])
        StockItem.objects.bulk_update(
            list(self.stock.values()), ["quantity", "cost_basis", "price", "popularity"], batch_size=200
        )
        self.game.save()

    # ------------------------------------------------------------- operations
    def capital(self, store_id, amount, day, note="Стартовый капитал владельца"):
        store = self.stores[store_id]
        return self._add_op(
            store, OpType.CAPITAL, day, source=Source.SYSTEM, amount=amount, cash_delta=amount, note=note
        )

    def sell(self, store_id, product_id, qty, *, day, source, price=None, customer=None):
        """Sale: stock goes down, cash goes up. Selling more than we have is refused."""
        product = self.products[product_id]
        if qty <= 0:
            raise InvalidOperation("Количество должно быть больше нуля.")
        item = self.stock.get((store_id, product_id))
        if item is None:
            raise InvalidOperation(f"«{product.name}» в этой точке пока не продаётся.")
        if qty > item.quantity:
            raise InsufficientStock(
                f"Нельзя продать {qty} шт. «{product.name}»: на складе {item.quantity} шт.",
                requested=qty, available=item.quantity,
            )
        price = item.price if price is None else price
        amount = price * qty
        # Cost of goods sold = weighted-average cost; the last unit takes the remainder
        # so the inventory value never drifts from the journal.
        if qty == item.quantity:
            cogs = item.cost_basis
        else:
            cogs = (item.cost_basis * qty + item.quantity // 2) // item.quantity
        item.quantity -= qty
        item.cost_basis -= cogs
        return self._add_op(
            self.stores[store_id], OpType.SALE, day, source=source, product=product, quantity=qty,
            unit_price=price, amount=amount, cogs=cogs, cash_delta=amount, stock_delta=-qty,
            cost_delta=-cogs, stock_after=item.quantity, customer=customer,
        )

    def receive_order(self, order, lines, day):
        """Delivery: stock goes up, cash goes down. Needs the full amount in the till."""
        store = self.stores[order.store_id]
        total = sum(l.quantity * l.unit_cost for l in lines)
        if store.cash < total:
            raise InsufficientFunds(
                f"В кассе {cents_to_text(store.cash)}, а поставка стоит {cents_to_text(total)}.",
                need=total, have=store.cash,
            )
        for line in lines:
            item = self.stock[(order.store_id, line.product_id)]
            value = line.quantity * line.unit_cost
            item.quantity += line.quantity
            item.cost_basis += value
            self._add_op(
                store, OpType.DELIVERY, day, source=order.source, product=self.products[line.product_id],
                quantity=line.quantity, unit_price=line.unit_cost, amount=value, cash_delta=-value,
                stock_delta=line.quantity, cost_delta=value, stock_after=item.quantity, order=order,
                note=f"Заказ №{order.id}",
            )
        return total

    def charge(self, store_id, op_type, amount, day, *, source=Source.SYSTEM, note="", allow_overdraft=False):
        """Expense paid from a store's till (rent, opening fee, expansion)."""
        store = self.stores[store_id]
        if amount < 0:
            raise InvalidOperation("Сумма не может быть отрицательной.")
        if not allow_overdraft and store.cash < amount:
            raise InsufficientFunds(
                f"В кассе «{store.name}» {cents_to_text(store.cash)}, нужно {cents_to_text(amount)}.",
                need=amount, have=store.cash,
            )
        return self._add_op(
            store, op_type, day, source=source, amount=amount, cash_delta=-amount, note=note
        )

    def withdraw(self, store_id, amount, day, *, source=Source.PLAYER):
        """The owner takes money out of a till. Tracked apart from the store's money."""
        store = self.stores[store_id]
        if amount <= 0:
            raise InvalidOperation("Сумма вывода должна быть больше нуля.")
        if amount > store.cash:
            raise InsufficientFunds(
                f"Нельзя забрать {cents_to_text(amount)}: в кассе «{store.name}» {cents_to_text(store.cash)}.",
                need=amount, have=store.cash,
            )
        return self._add_op(
            store, OpType.WITHDRAWAL, day, source=source, amount=amount, cash_delta=-amount,
            owner_delta=amount, note="Деньги владельца",
        )

    def transfer(self, from_id, to_id, amount, day, *, source=Source.PLAYER, note=""):
        """Move money between tills. Two journal entries, zero effect on the network total."""
        src, dst = self.stores[from_id], self.stores[to_id]
        if from_id == to_id:
            raise InvalidOperation("Перевод нужен между разными точками.")
        if amount <= 0:
            raise InvalidOperation("Сумма перевода должна быть больше нуля.")
        if amount > src.cash:
            raise InsufficientFunds(
                f"В кассе «{src.name}» {cents_to_text(src.cash)}, перевести {cents_to_text(amount)} нельзя.",
                need=amount, have=src.cash,
            )
        self._add_op(src, OpType.TRANSFER_OUT, day, source=source, amount=amount, cash_delta=-amount,
                     related_store=dst, note=note or f"В «{dst.name}»")
        self._add_op(dst, OpType.TRANSFER_IN, day, source=source, amount=amount, cash_delta=amount,
                     related_store=src, note=note or f"Из «{src.name}»")
