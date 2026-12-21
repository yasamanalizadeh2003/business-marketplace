"""فیلتر «shop» برای نمایش نام فروشگاه؛ در settings به‌صورت builtin ثبت شده و {% load %} نمی‌خواهد."""

from django import template

from core.shop_names import shop_label

register = template.Library()


@register.filter(name='shop')
def shop(name):
    return shop_label(name)
