"""
فیلترها و تگ‌های عمومی قالب‌ها؛ در settings به‌صورت builtin ثبت شده‌اند و {% load %} نمی‌خواهند.

- «shop»: نام فروشگاه با پیشوند «فروشگاه»
- «fa»: عدد با رقم فارسی (مثلاً 24 → ۲۴)
- «fa_count»: تعداد با رقم فارسی و جداکننده‌ی هزارگان (1284 → ۱٬۲۸۴)
- «bank_card» و «bank_iban»: شماره کارت و شبا، چهار رقم چهار رقم (با dir="ltr" نشان داده شوند)
- «asset»: آدرس CSS و JS خود چارسو که بعد از هر به‌روزرسانی، مرورگر نسخه‌ی تازه‌اش را می‌گیرد
"""

import os

from django import template
from django.conf import settings
from django.contrib.staticfiles import finders
from django.templatetags.static import static

from core.banking import group_card, group_iban
from core.shop_names import shop_label

register = template.Library()

FA_DIGITS = str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹')


@register.filter(name='shop')
def shop(name):
    return shop_label(name)


@register.filter(name='fa')
def fa(value):
    if value is None:
        return ''
    return str(value).translate(FA_DIGITS)


@register.filter(name='fa_count')
def fa_count(value):
    return f'{int(value or 0):,}'.replace(',', '٬').translate(FA_DIGITS)


register.filter('bank_card', group_card)
register.filter('bank_iban', group_iban)


@register.simple_tag(name='asset')
def asset(path):
    """
    مثل {% static %}، ولی در حالت توسعه (DEBUG) «?v=زمان آخرین تغییر فایل» به آدرس اضافه می‌شود.
    بدون آن، مرورگر CSS و JS قبلی را از کش می‌خواند و صفحه‌های تازه بی‌ظاهر دیده می‌شوند.
    روی سرور لازم نیست: collectstatic با DJANGO_STATIC_MANIFEST=True خودش نام فایل را هش‌دار می‌کند.
    """

    url = static(path)

    if not settings.DEBUG:
        return url

    found = finders.find(path)

    if not found:
        return url

    try:
        version = int(os.path.getmtime(found))
    except OSError:
        return url

    return f'{url}?v={version}'
