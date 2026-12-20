"""
تبدیل تاریخ میلادی به شمسی برای نمایش (بدون کتابخانه بیرونی).

الگوریتم حسابی رایج (۳۳ساله) است و برای سال‌های اخیر با تقویم رسمی یکی است.
"""

import datetime

from django.utils import timezone

MONTHS = (
    'فروردین', 'اردیبهشت', 'خرداد', 'تیر', 'مرداد', 'شهریور',
    'مهر', 'آبان', 'آذر', 'دی', 'بهمن', 'اسفند',
)

# datetime.weekday(): دوشنبه = 0
WEEKDAYS = ('دوشنبه', 'سه‌شنبه', 'چهارشنبه', 'پنجشنبه', 'جمعه', 'شنبه', 'یکشنبه')

PERSIAN_DIGITS = str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹')


def gregorian_to_jalali(gy, gm, gd):
    g_d_m = (0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334)

    if gy > 1600:
        jy = 979
        gy -= 1600
    else:
        jy = 0
        gy -= 621

    gy2 = gy + 1 if gm > 2 else gy
    days = (
        365 * gy + (gy2 + 3) // 4 - (gy2 + 99) // 100 + (gy2 + 399) // 400
        - 80 + gd + g_d_m[gm - 1]
    )

    jy += 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461

    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365

    if days < 186:
        jm = 1 + days // 31
        jd = 1 + days % 31
    else:
        jm = 7 + (days - 186) // 30
        jd = 1 + (days - 186) % 30

    return jy, jm, jd


def _as_date(value):
    if isinstance(value, datetime.datetime):
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        return value.date(), value

    return value, None


def persian_digits(text):
    return str(text).translate(PERSIAN_DIGITS)


def format_day_month(value):
    """«۲۹ آذر»؛ برای جاهای کم‌جا مثل نوار مراحل سفارش."""

    if not value:
        return ''

    day, _ = _as_date(value)
    _, jm, jd = gregorian_to_jalali(day.year, day.month, day.day)
    return persian_digits(f'{jd} {MONTHS[jm - 1]}')


def format_date(value, *, weekday=False, with_time=False, short=False):
    if not value:
        return ''

    day, moment = _as_date(value)
    jy, jm, jd = gregorian_to_jalali(day.year, day.month, day.day)

    if short:
        text = f'{jy}/{jm:02d}/{jd:02d}'
    else:
        text = f'{jd} {MONTHS[jm - 1]} {jy}'

        if weekday:
            text = f'{WEEKDAYS[day.weekday()]} {text}'

    if with_time and moment is not None:
        text = f'{text}، ساعت {moment:%H:%M}'

    return persian_digits(text)
