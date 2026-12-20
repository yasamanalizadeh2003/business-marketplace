"""
نمایش تاریخ‌ها در پنل مدیریت به شمسی.

جنگو تاریخ‌ها را با تابع‌های display_for_field و display_for_value نشان می‌دهد
(در فهرست‌ها و فیلدهای فقط‌خواندنی). اینجا فقط برای تاریخ و تاریخ‌وزمان
نسخه‌ی شمسی جایگزین می‌شود و همه‌چیز دیگر به خود جنگو سپرده می‌شود.
فیلدهای ویرایشیِ تاریخ (ورودی‌های فرم) همان میلادی می‌مانند.
"""

import datetime

from django.contrib.admin import helpers, utils
from django.contrib.admin.templatetags import admin_list
from django.db import models
from django.utils import timezone

from core.jalali import format_date, persian_digits

_original_display_for_field = utils.display_for_field
_original_display_for_value = utils.display_for_value


def jalali_text(value):
    """۱۴۰۵/۰۹/۲۹، ۱۳:۴۵ برای تاریخ‌وزمان و ۱۴۰۵/۰۹/۲۹ برای تاریخ."""

    if isinstance(value, datetime.datetime):
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        return f'{format_date(value, short=True)}، {persian_digits(value.strftime("%H:%M"))}'

    return format_date(value, short=True)


def display_for_field(value, field, empty_value_display, avoid_link=False):
    if (
        isinstance(field, models.DateField)
        and isinstance(value, datetime.date)
        and not getattr(field, 'flatchoices', None)
    ):
        return jalali_text(value)

    return _original_display_for_field(value, field, empty_value_display, avoid_link=avoid_link)


def display_for_value(value, empty_value_display, boolean=False):
    if not boolean and isinstance(value, datetime.date):
        return jalali_text(value)

    return _original_display_for_value(value, empty_value_display, boolean=boolean)


def install():
    """جایگزینی در همه‌ی ماژول‌هایی که این دو تابع را مستقیم import کرده‌اند."""

    for module in (utils, helpers, admin_list):
        if getattr(module, 'display_for_field', None) is _original_display_for_field:
            module.display_for_field = display_for_field

        if getattr(module, 'display_for_value', None) is _original_display_for_value:
            module.display_for_value = display_for_value
