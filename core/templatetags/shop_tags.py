"""
فیلترهای عمومی قالب‌ها؛ در settings به‌صورت builtin ثبت شده‌اند و {% load %} نمی‌خواهند.

- «shop»: نام فروشگاه با پیشوند «فروشگاه»
- «fa»: عدد با رقم فارسی (مثلاً 24 → ۲۴)
"""

from django import template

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
