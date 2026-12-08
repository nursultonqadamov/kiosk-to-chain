from django import template
from django.utils.html import format_html

from .. import config
from ..ledger import cents_to_text

register = template.Library()


@register.filter
def money(cents):
    """12345 -> $123.45"""
    return cents_to_text(cents or 0)


@register.filter
def smoney(cents):
    """Signed: +$1.20 / −$1.20"""
    cents = cents or 0
    return ("+" if cents > 0 else "") + cents_to_text(cents)


@register.filter
def tone(cents):
    """CSS class by sign."""
    cents = cents or 0
    return "pos" if cents > 0 else "neg" if cents < 0 else "zero"


@register.filter
def dayname(day):
    return config.DAY_NAMES[(int(day) - 1) % 7]


@register.filter
def f2(value):
    return f"{value:.2f}"


@register.filter
def num(value):
    """Plain number for <input> values (always a dot)."""
    return f"{value:g}"


@register.filter
def pct(value):
    return f"{round(value * 100)}%"


@register.filter
def dollars(cents):
    """Input value for money fields: 1250 -> 12.50"""
    return f"{(cents or 0) / 100:.2f}"


@register.filter
def get(mapping, key):
    try:
        return mapping.get(key)
    except AttributeError:
        return None


@register.simple_tag
def sparkline(values, width=260, height=56):
    """Inline SVG polyline for a list of numbers (no JS, no libraries)."""
    values = list(values)
    if len(values) < 2:
        return ""
    lo, hi = min(min(values), 0), max(max(values), 0)
    span = (hi - lo) or 1
    pad = 4
    step = (width - 2 * pad) / (len(values) - 1)
    pts = [
        f"{pad + i * step:.1f},{height - pad - (v - lo) / span * (height - 2 * pad):.1f}"
        for i, v in enumerate(values)
    ]
    zero_y = f"{height - pad - (0 - lo) / span * (height - 2 * pad):.1f}"
    return format_html(
        '<svg class="spark" viewBox="0 0 {} {}" role="img" aria-label="График по дням" preserveAspectRatio="none">'
        '<line x1="0" x2="{}" y1="{}" y2="{}" class="spark-zero"/>'
        '<polyline points="{}" class="spark-line"/></svg>',
        width, height, width, zero_y, zero_y, " ".join(pts),
    )
