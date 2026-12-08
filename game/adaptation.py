"""Adaptation: customers learn which shelves are reliable.

Every store/product pair has a `popularity` factor (starts at 1.0). It scales
how likely customers are to pick that product. After each day:

    fill_rate = units sold / units customers wanted
    delta     = rate * (fill_rate - target)
    popularity = clamp(popularity * (1 + delta), min, max)

* an empty shelf (fill_rate well below target) makes the product less popular
* a shelf that always has stock makes it slowly more popular

It only affects FUTURE customers; recorded operations are never touched.
Parameters live on the Game row; `reset` restores the defaults and 1.0 factors.
"""
from . import config
from .models import AdaptationLog, StockItem


def next_factor(factor, fill_rate, rate, target, lo, hi):
    delta = rate * (fill_rate - target)
    return min(hi, max(lo, factor * (1 + delta)))


def reset(game):
    d = config.ADAPTATION_DEFAULTS
    game.adaptation_enabled = d["enabled"]
    game.adaptation_rate = d["rate"]
    game.adaptation_target = d["target"]
    game.adaptation_min = d["min_factor"]
    game.adaptation_max = d["max_factor"]
    game.save()
    StockItem.objects.update(popularity=1.0)
    AdaptationLog.objects.create(
        day=game.day, kind="reset",
        description="Сброс: все коэффициенты интереса = 1,00, параметры возвращены к начальным.",
    )


def update_settings(game, *, enabled, rate, target, lo, hi):
    if not (0 < rate <= 0.5):
        raise ValueError("Скорость обучения должна быть от 0,01 до 0,50.")
    if not (0.3 <= target <= 1.0):
        raise ValueError("Целевая доля обслуженного спроса — от 0,30 до 1,00.")
    if not (0.1 <= lo <= 1.0 <= hi <= 5.0):
        raise ValueError("Границы коэффициента: минимум от 0,1 до 1,0, максимум от 1,0 до 5,0.")
    old = (game.adaptation_enabled, game.adaptation_rate, game.adaptation_target,
           game.adaptation_min, game.adaptation_max)
    game.adaptation_enabled, game.adaptation_rate, game.adaptation_target = enabled, rate, target
    game.adaptation_min, game.adaptation_max = lo, hi
    game.save()
    new = (enabled, rate, target, lo, hi)
    if old != new:
        AdaptationLog.objects.create(
            day=game.day, kind="settings",
            description=(
                f"Параметры: {'вкл' if enabled else 'выкл'}, скорость {rate:g}, цель {target:g}, "
                f"границы {lo:g}–{hi:g}."
            ),
        )
    # keep existing factors inside the new bounds
    for item in StockItem.objects.all():
        clamped = min(hi, max(lo, item.popularity))
        if clamped != item.popularity:
            item.popularity = clamped
            item.save(update_fields=["popularity"])
