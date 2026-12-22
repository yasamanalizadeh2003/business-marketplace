"""
آمار سفارش‌ها در پنل مدیریت: تعداد هر وضعیت و داده‌ی نمودارها.

هر سفارش در هر لحظه فقط یک وضعیت دارد و یک بار شمرده می‌شود، پس جمع وضعیت‌ها همیشه
برابر کل سفارش‌هاست. وضعیت از خود سفارش و سفارش‌های فروشنده‌هایش به دست می‌آید؛ سفارشی
که از چند فروشگاه است، در مرحله‌ی عقب‌ترین فروشگاهش شمرده می‌شود.

فهرست سفارش‌های پنل هم از همین تعریف استفاده می‌کند تا عدد هر وضعیت با فهرستش یکی باشد.
"""

from collections import Counter, defaultdict
from datetime import datetime, time, timedelta

from django.db.models import Case, CharField, Count, Exists, Min, OuterRef, Q, Value, When
from django.db.models.functions import TruncDate
from django.utils import timezone

from core.jalali import MONTHS, format_date, format_day_month, gregorian_to_jalali, persian_digits
from custom_orders.models import CustomOrderRequest
from orders.models import Order, SellerOrder

O = Order.Status
S = SellerOrder.Status

# --------------------------------------------------
# وضعیت‌ها
# --------------------------------------------------

SHIPPED, ACTIVE, CLOSED = 'shipped', 'active', 'closed'

# رنگ هر گروه در charsoo.css: ‎.cs-tone-shipped و بقیه
GROUPS = (
    (SHIPPED, 'ارسال شده'),
    (ACTIVE, 'در جریان'),
    (CLOSED, 'لغو، رد یا منقضی'),
)

# (کلید، عنوان، گروه، توضیح) به ترتیب مسیر سفارش
STATES = (
    ('awaiting_payment', 'در انتظار پرداخت', ACTIVE, 'ثبت شده ولی هنوز پرداخت نشده'),
    ('new', 'در انتظار بررسی فروشنده', ACTIVE, 'پرداخت شده و منتظر پذیرش فروشنده'),
    ('accepted', 'پذیرفته شده', ACTIVE, 'فروشنده پذیرفته و هنوز شروع نکرده'),
    ('processing', 'در حال آماده‌سازی', ACTIVE, 'فروشنده مشغول آماده کردن است'),
    ('ready', 'آماده ارسال', ACTIVE, 'آماده است و هنوز فرستاده نشده'),
    ('shipped', 'ارسال شده', SHIPPED, 'فروشنده ارسال را ثبت کرده'),
    ('cancelled', 'لغو شده', CLOSED, 'خریدار یا پشتیبانی لغو کرده'),
    ('rejected', 'رد شده', CLOSED, 'فروشنده سفارش را نپذیرفته'),
    ('expired', 'منقضی شده', CLOSED, 'در مهلت پرداخت، پرداخت نشده'),
)

STATE_LABELS = {key: label for key, label, _, _ in STATES}
STATE_GROUPS = {key: group for key, _, group, _ in STATES}


def with_state(queryset):
    """وضعیت یکتای هر سفارش را با نام state به queryset سفارش‌ها اضافه می‌کند."""

    parts = SellerOrder.objects.filter(order_id=OuterRef('pk'))

    def has(*statuses):
        return Exists(parts.filter(status__in=statuses))

    return queryset.annotate(
        state=Case(
            When(status=O.PENDING_PAYMENT, then=Value('awaiting_payment')),
            When(status=O.EXPIRED, then=Value('expired')),
            When(status=O.COMPLETED, then=Value('shipped')),
            When(Q(status=O.CANCELLED) & Q(has(S.REJECTED)) & ~Q(has(S.CANCELLED)), then=Value('rejected')),
            When(status=O.CANCELLED, then=Value('cancelled')),
            # پرداخت‌شده: از عقب‌ترین مرحله به جلو
            When(has(S.PENDING, S.PENDING_PAYMENT), then=Value('new')),
            When(has(S.ACCEPTED), then=Value('accepted')),
            When(has(S.PROCESSING), then=Value('processing')),
            When(has(S.READY), then=Value('ready')),
            When(has(S.SHIPPED), then=Value('shipped')),
            When(has(S.REJECTED), then=Value('rejected')),
            When(has(S.CANCELLED), then=Value('cancelled')),
            default=Value('new'),
            output_field=CharField(),
        ),
    )


# --------------------------------------------------
# بازه‌ی زمانی (تاریخ ثبت سفارش، به وقت تهران)
# --------------------------------------------------

RANGES = (
    ('all', 'همه'),
    ('7', '۷ روز اخیر'),
    ('30', '۳۰ روز اخیر'),
    ('90', '۹۰ روز اخیر'),
    ('year', '۱۲ ماه اخیر'),
)

RANGE_LABELS = dict(RANGES)
ONE_DAY = timedelta(days=1)


def _jalali(day):
    return gregorian_to_jalali(day.year, day.month, day.day)


def _month_start(day):
    return day - timedelta(days=_jalali(day)[2] - 1)


def range_start(key, today):
    """اولین روز بازه؛ «۱۲ ماه اخیر» از اول ماه شمسی حساب می‌شود. برای «همه» None."""

    if key == 'year':
        start = _month_start(today)

        for _ in range(11):
            start = _month_start(start - ONE_DAY)

        return start

    if key in ('7', '30', '90'):
        return today - timedelta(days=int(key) - 1)

    return None


def in_range(queryset, key):
    start = range_start(key, timezone.localdate())

    if start is None:
        return queryset

    return queryset.filter(created_at__gte=timezone.make_aware(datetime.combine(start, time.min)))


# --------------------------------------------------
# تقسیم بازه به ستون‌های نمودار
# --------------------------------------------------

UNIT_LABELS = {'day': 'روز', 'week': 'هفته', 'month': 'ماه', 'year': 'سال'}


def _unit(days):
    """ریزی ستون‌ها: بازه‌ی کوتاه روزانه و بازه‌ی بلند هفتگی، ماهانه یا سالانه."""

    if days <= 31:
        return 'day'

    if days <= 120:
        return 'week'

    return 'month' if days <= 800 else 'year'


def _week_end(day):
    """جمعه‌ی همان هفته (هفته از شنبه شروع می‌شود)."""

    return day + timedelta(days=(4 - day.weekday()) % 7)


def _month_end(day):
    # ۳۱ روز بعد از اول ماه همیشه در ماه بعد است
    return _month_start(_month_start(day) + timedelta(days=31)) - ONE_DAY


def _year_end(day):
    end = _month_end(day)

    while _jalali(end)[1] != 12:
        end = _month_end(end + ONE_DAY)

    return end


UNIT_END = {'day': lambda day: day, 'week': _week_end, 'month': _month_end, 'year': _year_end}


def _names(unit, first, last, *, is_current, long_months):
    """(عنوان کوتاه زیر ستون، عنوان کامل برای راهنما و جدول)"""

    year, month, _ = _jalali(first)

    if unit == 'day':
        return ('امروز' if is_current else format_day_month(first)), format_date(first, weekday=True)

    if unit == 'week':
        if first == last:
            return format_day_month(first), format_date(first)

        same_month = _jalali(first)[1] == _jalali(last)[1]
        start = persian_digits(_jalali(first)[2]) if same_month else format_day_month(first)
        return format_day_month(first), f'{start} تا {format_date(last)}'

    now = ' (تا امروز)' if is_current else ''

    if unit == 'month':
        full = persian_digits(f'{MONTHS[month - 1]} {year}')
        return (full if long_months else MONTHS[month - 1]), full + now

    return persian_digits(year), f'سال {persian_digits(year)}{now}'


def _buckets(first, last):
    unit = _unit((last - first).days + 1)
    spans = []
    start = first

    while start <= last:
        end = min(UNIT_END[unit](start), last)
        spans.append((start, end))
        start = end + ONE_DAY

    return unit, [
        {
            'first': start,
            'last': end,
            'names': _names(unit, start, end, is_current=end == last, long_months=len(spans) > 12),
        }
        for start, end in spans
    ]


def _axis(highest):
    """عددهای گرد محور عمودی، از صفر تا کمی بالاتر از بلندترین ستون (حداکثر ۵ خط)."""

    step = 1
    factors = (2, 2.5, 2)  # ۱، ۲، ۵، ۱۰، ۲۰، ۵۰، …
    index = 0

    while highest > step * 4:
        step = int(step * factors[index % 3])
        index += 1

    lines = max(-(-highest // step), 2)
    return [step * line for line in range(lines + 1)]


def _share(part, whole):
    """سهم از کل، آماده‌ی نمایش: «۶۶٪». سهم خیلی کوچک صفر نشان داده نمی‌شود."""

    if not part:
        return '۰٪'

    percent = round(part / whole * 100)
    return f'{persian_digits(percent)}٪' if percent else 'کمتر از ۱٪'


def _trend(by_day, first, last):
    """ستون‌های نمودار «سفارش‌های ثبت‌شده در طول زمان»؛ هر ستون به سه گروه تقسیم می‌شود."""

    unit, buckets = _buckets(first, last)

    for bucket in buckets:
        groups = Counter()
        day = bucket['first']

        while day <= bucket['last']:
            groups.update(by_day.get(day, {}))
            day += ONE_DAY

        bucket['total'] = sum(groups.values())
        bucket['parts'] = [
            {'key': key, 'label': label, 'count': groups[key]}
            for key, label in GROUPS
        ]

    ticks = _axis(max(bucket['total'] for bucket in buckets))
    top = ticks[-1]
    # زیر همه‌ی ستون‌ها جا برای نوشته نیست: حداکثر ۷ عنوان در دسکتاپ و نصفش در موبایل
    every = -(-len(buckets) // 7)

    for index, bucket in enumerate(buckets):
        from_end = len(buckets) - 1 - index
        bucket['short'], bucket['title'] = bucket.pop('names')
        bucket['height'] = f'{bucket["total"] / top * 100:.2f}'
        bucket['labelled'] = from_end % every == 0
        bucket['minor'] = from_end % (every * 2) != 0

    return {
        'unit': UNIT_LABELS[unit],
        'columns': buckets,
        # از بالا به پایین، همراه جای هر خط در نمودار
        'ticks': [{'value': tick, 'at': f'{tick / top * 100:.2f}'} for tick in reversed(ticks)],
    }


# --------------------------------------------------
# همه‌ی داده‌ی صفحه‌ی آمار
# --------------------------------------------------

def order_stats(range_key):
    today = timezone.localdate()
    by_state = Counter()
    by_day = defaultdict(Counter)

    rows = (
        with_state(in_range(Order.objects.all(), range_key))
        .annotate(day=TruncDate('created_at'))
        .order_by()
        .values_list('day', 'state')
        .annotate(count=Count('pk'))
    )

    for day, state, count in rows:
        by_state[state] += count
        by_day[day][STATE_GROUPS[state]] += count

    total = sum(by_state.values())
    longest = max(by_state.values(), default=0)

    states = [
        {
            'key': key,
            'label': label,
            'group': group,
            'hint': hint,
            'count': by_state[key],
            'share': _share(by_state[key], total),
            'width': f'{by_state[key] / longest * 100:.2f}' if longest else '0',
        }
        for key, label, group, hint in STATES
    ]

    groups = []

    for key, label in GROUPS:
        count = sum(item['count'] for item in states if item['group'] == key)
        groups.append({'key': key, 'label': label, 'count': count, 'share': _share(count, total)})

    # بازه‌ی «همه» از اولین سفارش شروع می‌شود؛ دست‌کم یک هفته تا نمودار یک‌ستونی نشود
    first = range_start(range_key, today) or min([*by_day, today - timedelta(days=6)])

    return {
        'total': total,
        'today': sum(by_day.get(today, {}).values()),
        'groups': groups,
        'active_states': [item for item in states if item['group'] == ACTIVE],
        'done_states': [item for item in states if item['group'] != ACTIVE],
        'states': states,
        'trend': _trend(by_day, first, today) if total else None,
        'custom_requests': custom_request_stats(range_key),
    }


REQUEST_LABELS = (
    (CustomOrderRequest.Status.PENDING, 'منتظر پاسخ فروشنده'),
    (CustomOrderRequest.Status.ACCEPTED, 'پذیرفته شده، منتظر پرداخت'),
    (CustomOrderRequest.Status.CONVERTED, 'پرداخت شده'),
    (CustomOrderRequest.Status.REJECTED, 'رد شده'),
    (CustomOrderRequest.Status.CANCELLED, 'لغو شده'),
    (CustomOrderRequest.Status.EXPIRED, 'منقضی شده'),
)


def custom_request_stats(range_key):
    """
    درخواست‌های سفارش اختصاصی قبل از پذیرش فروشنده هنوز سفارش نیستند و در آمار بالا
    نمی‌آیند؛ جدا شمرده می‌شوند. اگر درخواستی نباشد None.
    """

    counts = dict(
        in_range(CustomOrderRequest.objects.all(), range_key)
        .order_by()
        .values_list('status')
        .annotate(count=Count('pk'))
    )

    if not counts:
        return None

    return {
        'total': sum(counts.values()),
        'rows': [{'label': label, 'count': counts.get(status, 0)} for status, label in REQUEST_LABELS],
    }
