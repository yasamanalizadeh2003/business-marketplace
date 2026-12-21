"""
نمایش نام فروشگاه همه‌جا با واژه‌ی «فروشگاه» در ابتدا؛ مثلاً «فروشگاه گلدوزی رعنا».

اگر خود نام با «فروشگاه» شروع شده باشد، دوباره اضافه نمی‌شود.
"""

PREFIX = 'فروشگاه'


def shop_label(name):
    name = ' '.join(str(name or '').split())

    if not name:
        return ''

    if name == PREFIX or name.startswith(PREFIX + ' ') or name.startswith(PREFIX + '\u200c'):
        return name

    return f'{PREFIX} {name}'
