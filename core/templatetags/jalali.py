from django import template

from core.jalali import format_date, format_day_month

register = template.Library()


@register.filter
def jdate(value):
    """۲۹ آذر ۱۴۰۵"""
    return format_date(value)


@register.filter
def jdate_weekday(value):
    """شنبه ۲۹ آذر ۱۴۰۵"""
    return format_date(value, weekday=True)


@register.filter
def jdatetime(value):
    """۲۹ آذر ۱۴۰۵، ساعت ۱۰:۴۵"""
    return format_date(value, with_time=True)


@register.filter
def jdate_short(value):
    """۱۴۰۵/۰۹/۲۹"""
    return format_date(value, short=True)


@register.filter
def jdate_dm(value):
    """۲۹ آذر"""
    return format_day_month(value)
