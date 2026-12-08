"""Day engine.

`close_day` plays one day:
  1. customers come to every store (deterministic: seeded by game seed, day and store)
  2. rent is charged
  3. adaptation updates customer interest from what happened
  4. the calendar moves to the next day
  5. deliveries due that day arrive
  6. automation rules run

Everything happens inside one transaction.
"""
import math
import random

from django.db import transaction

from . import adaptation, automation, config, orders
from .ledger import Book
from .models import DailyStat, Game, OpType, Source


def day_label(day):
    return f"День {day} ({config.DAY_NAMES[(day - 1) % 7]})"


def is_weekend(day):
    return (day - 1) % 7 in (5, 6)


def _rng(game, day, store_ordinal):
    # Seeded by the store's position in the network, not its database id:
    # database ids keep growing after "new game", ordinals do not.
    return random.Random(f"{game.seed}:{day}:{store_ordinal}")


def _weighted_sample(rng, items, weights, k):
    items, weights, chosen = list(items), list(weights), []
    for _ in range(min(k, len(items))):
        idx = rng.choices(range(len(items)), weights=weights)[0]
        chosen.append(items.pop(idx))
        weights.pop(idx)
    return chosen


def acceptance(product, price):
    """Chance that a customer who picked this product still buys it at `price`.

    At or below the reference price everybody buys; above it, fewer do
    (1.5x the reference price -> about half of them walk past)."""
    return min(1.0, (product.base_price / max(price, 1)) ** config.PRICE_ELASTICITY)


def attraction(product, price):
    """Cheaper than the reference price draws a little more attention (capped at 2x)."""
    return min(2.0, max(1.0, product.base_price / max(price, 1)))


def simulate_store_day(book, store, day):
    """Customers visit one store. Returns (customers, stats, revenue)."""
    game = book.game
    rng = _rng(game, day, list(book.stores).index(store.id))
    cfg = game.stage_config
    lam = cfg["base_customers"] * store.traffic * (config.WEEKEND_FACTOR if is_weekend(day) else 1.0)
    customers = max(0, round(rng.gauss(lam, math.sqrt(lam))))

    items = [
        it for (sid, pid), it in book.stock.items()
        if sid == store.id and book.products[pid].min_stage <= game.stage
    ]
    weights = [
        book.products[it.product_id].weight * it.popularity * attraction(book.products[it.product_id], it.price)
        for it in items
    ]
    accept = {it.product_id: acceptance(book.products[it.product_id], it.price) for it in items}
    stats = {it.product_id: [0, 0, 0] for it in items}   # demand, sold, missed
    revenue = 0
    for receipt in range(1, customers + 1):
        n_lines = rng.choices(*config.LINES_PER_CUSTOMER)[0]
        for it in _weighted_sample(rng, items, weights, n_lines):
            qty = rng.choices(*config.QTY_PER_LINE)[0]
            if rng.random() >= accept[it.product_id]:
                continue                       # too expensive: not demand we failed to serve
            st = stats[it.product_id]
            st[0] += qty
            take = min(qty, it.quantity)
            if take:
                op = book.sell(store.id, it.product_id, take, day=day, source=Source.SIM, customer=receipt)
                revenue += op.amount
                st[1] += take
            st[2] += qty - take
    return customers, stats, revenue


def record_and_adapt(book, store, day, stats):
    """Save demand facts and let customer interest react to them."""
    game = book.game
    rows = []
    for pid, (demand, sold, missed) in stats.items():
        if demand == 0:
            continue
        item = book.stock[(store.id, pid)]
        before = item.popularity
        if game.adaptation_enabled:
            item.popularity = adaptation.next_factor(
                before, sold / demand, game.adaptation_rate, game.adaptation_target,
                game.adaptation_min, game.adaptation_max,
            )
        rows.append(DailyStat(
            store_id=store.id, product_id=pid, day=day, demand_units=demand, sold_units=sold,
            missed_units=missed, popularity_before=before, popularity_after=item.popularity,
        ))
    DailyStat.objects.bulk_create(rows)


def _close_day(game):
    book = Book(game)
    day = game.day
    summary = {"day": day, "stores": {}, "customers": 0, "units": 0, "revenue": 0, "missed": 0, "rent": 0}

    for store in book.stores.values():
        customers, stats, revenue = simulate_store_day(book, store, day)
        record_and_adapt(book, store, day, stats)
        book.charge(
            store.id, OpType.RENT, store.rent_per_day, day, source=Source.SYSTEM,
            note=f"Аренда за день {day}", allow_overdraft=True,
        )
        units = sum(s[1] for s in stats.values())
        missed = sum(s[2] for s in stats.values())
        summary["stores"][str(store.id)] = {
            "name": store.name, "customers": customers, "units": units, "missed": missed,
            "revenue": revenue, "rent": store.rent_per_day,
        }
        summary["customers"] += customers
        summary["units"] += units
        summary["missed"] += missed
        summary["revenue"] += revenue
        summary["rent"] += store.rent_per_day

    game.day = day + 1
    delivered, failed = orders.deliver_due(book, game.day)
    logs = automation.run(book, game.day)
    summary["delivered"] = len(delivered)
    summary["failed_orders"] = len(failed)
    summary["auto_orders"] = sum(1 for l in logs if l.status == "ordered")
    summary["auto_skipped"] = sum(1 for l in logs if l.status != "ordered")
    game.last_day_summary = summary
    book.flush()
    return summary


@transaction.atomic
def close_day():
    return _close_day(Game.objects.get())


@transaction.atomic
def simulate_days(n):
    """Play `n` days in a row (automation rules still work, the player does not act)."""
    n = max(1, min(int(n), config.MAX_SIM_DAYS))
    game = Game.objects.get()
    total = {"days": n, "customers": 0, "units": 0, "revenue": 0, "missed": 0, "auto_orders": 0,
             "failed_orders": 0, "from_day": game.day}
    for _ in range(n):
        s = _close_day(game)
        for key in ("customers", "units", "revenue", "missed", "auto_orders", "failed_orders"):
            total[key] += s[key]
    total["to_day"] = game.day
    return total
