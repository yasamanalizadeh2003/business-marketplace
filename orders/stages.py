"""
مراحل سفارش هر فروشنده؛ برای فیلتر مرحله‌ای پنل فروشنده و نوار پیشرفت سفارش.

مسیر: جدید ← پذیرفته‌شده ← در حال آماده‌سازی ← آماده ارسال ← ارسال‌شده.
فروشنده مرحله‌ها را یکی‌یکی تأیید می‌کند و «ارسال‌شده» آخرین مرحله است.
ردشده و لغوشده هم پایان مسیر هستند. (سفارش‌های قدیمی‌ای که مرحله‌ای را جا
انداخته‌اند، آن مرحله را «ردشده» نشان می‌دهند.)
"""

from orders.models import SellerOrder

S = SellerOrder.Status

FLOW = (
    (S.PENDING, 'سفارش جدید'),
    (S.ACCEPTED, 'پذیرش'),
    (S.PROCESSING, 'آماده‌سازی'),
    (S.READY, 'آماده ارسال'),
    (S.SHIPPED, 'ارسال'),
)

FLOW_STATUSES = [status for status, _ in FLOW]

STOPPED = {
    S.REJECTED: 'رد شد',
    S.CANCELLED: 'لغو شد',
}

# فیلترهای فهرست سفارش‌های فروشنده: هر مرحله یک زبانه
STAGE_FILTERS = (
    ('new', 'جدید', (S.PENDING,)),
    ('accepted', 'پذیرفته‌شده', (S.ACCEPTED,)),
    ('processing', 'در حال آماده‌سازی', (S.PROCESSING,)),
    ('ready', 'آماده ارسال', (S.READY,)),
    ('shipped', 'ارسال‌شده', (S.SHIPPED,)),
)

CLOSED_FILTER = ('rejected', 'ردشده و لغوشده', (S.REJECTED, S.CANCELLED))

# نشانی‌های قدیمی (?status=active) همچنان کار می‌کنند.
LEGACY_FILTERS = {
    'active': (S.ACCEPTED, S.PROCESSING, S.READY),
}


def filter_statuses(key):
    for name, _, statuses in (*STAGE_FILTERS, CLOSED_FILTER):
        if name == key:
            return statuses

    return LEGACY_FILTERS.get(key)


def stage_tabs(counts, current):
    """زبانه‌های مرحله با تعداد هر مرحله. counts: {status: تعداد}"""

    tabs = []

    for key, label, statuses in (*STAGE_FILTERS, CLOSED_FILTER):
        tabs.append({
            'key': key,
            'label': label,
            'count': sum(counts.get(status, 0) for status in statuses),
            'active': key == current,
            'closed': key == CLOSED_FILTER[0],
        })

    return tabs


def stage_position(status):
    """شماره‌ی مرحله (از ۱) در مسیر عادی؛ برای سفارش ردشده یا لغوشده None."""

    if status in FLOW_STATUSES:
        return FLOW_STATUSES.index(status) + 1

    return None


def progress_bars(status):
    """نوار کوچک پیشرفت در فهرست سفارش‌ها: یک خانه برای هر مرحله."""

    position = stage_position(status) or 0
    return [index < position for index in range(len(FLOW))]


def build_steps(seller_order, history=None):
    """
    مراحل نوار پیشرفت یک سفارش با تاریخ رسیدن به هر مرحله.
    history: تاریخچه‌ی وضعیت (اگر از قبل خوانده شده باشد).
    """

    if history is None:
        history = seller_order.status_history.order_by('created_at', 'id')

    reached = {}

    for entry in history:
        reached.setdefault(entry.to_status, entry.created_at)

    status = seller_order.status
    position = stage_position(status)

    # برای سفارش ردشده یا لغوشده، آخرین مرحله‌ای که به آن رسیده بود
    if position is None:
        position = max(
            (FLOW_STATUSES.index(step) + 1 for step in reached if step in FLOW_STATUSES),
            default=1,
        )
        stopped = True
    else:
        stopped = False

    steps = []

    for index, (step_status, label) in enumerate(FLOW, start=1):
        date = reached.get(step_status)

        if index == 1 and date is None:
            date = getattr(seller_order.order, 'paid_at', None) or seller_order.created_at

        if index < position:
            state = 'done' if date else 'skipped'
        elif index == position:
            # آخرین مرحله (ارسال) وقتی رسید، کامل است نه «در جریان»
            state = 'done' if stopped or step_status == FLOW_STATUSES[-1] else 'current'
        else:
            state = 'todo'

        steps.append({'label': label, 'state': state, 'date': date if state in ('done', 'current') else None})

    if stopped:
        steps = steps[:position]
        steps.append({
            'label': STOPPED.get(status, status),
            'state': 'stopped',
            'date': reached.get(status),
        })

    return steps
