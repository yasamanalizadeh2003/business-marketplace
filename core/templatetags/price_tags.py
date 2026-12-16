from django import template

register = template.Library()


@register.filter
def price(value):
    """نمایش عدد با جداکننده هزارگان؛ مثلاً 500000 → 500,000"""
    try:
        return f'{int(value):,}'
    except (TypeError, ValueError):
        return value
