from django import template

from staff_panel.order_stats import CLOSED, SHIPPED, STATE_GROUPS, STATE_LABELS

register = template.Library()

# رنگ نشان وضعیت‌ها (همه‌ی کلاس‌ها در CSS ساخته‌شده‌ی سایت وجود دارند)
TONES = {
    'PENDING': 'bg-amber-50 text-amber-700',
    'OPEN': 'bg-amber-50 text-amber-700',
    'UNPAID': 'bg-amber-50 text-amber-700',
    'PENDING_PAYMENT': 'bg-amber-50 text-amber-700',
    'REVIEW': 'bg-amber-50 text-amber-700',
    'APPROVED': 'bg-green-50 text-green-700',
    'VERIFIED': 'bg-green-50 text-green-700',
    'PAID': 'bg-green-50 text-green-700',
    'DONE': 'bg-green-50 text-green-700',
    'COMPLETED': 'bg-green-50 text-green-700',
    'SUCCESS': 'bg-green-50 text-green-700',
    'CLOSED': 'bg-cream text-ink',
    'REJECTED': 'bg-red-50 text-red-700',
    'CANCELLED': 'bg-red-50 text-red-700',
    'FAILED': 'bg-red-50 text-red-700',
    'EXPIRED': 'bg-red-50 text-red-700',
    'REFUND_REQUIRED': 'bg-red-50 text-red-700',
    'REFUNDED': 'bg-cream text-ink',
    'DEACTIVATED': 'bg-cream text-muted',
    'INACTIVE': 'bg-cream text-muted',
    'WITHDRAWN': 'bg-cream text-muted',
}


@register.filter
def tone(status):
    return TONES.get(str(status), 'bg-gold-soft text-primary')


STATE_TONES = {SHIPPED: 'bg-green-50 text-green-700', CLOSED: 'bg-red-50 text-red-700'}
TONES.update({state: STATE_TONES[group] for state, group in STATE_GROUPS.items() if group in STATE_TONES})


@register.filter
def order_state(state):
    """عنوان فارسی وضعیت یکتای سفارش (staff_panel/order_stats.py)."""
    return STATE_LABELS.get(state, state)


GATEWAY_LABELS = {
    'offline': 'پرداخت بیرون از سایت (ثبت مدیر)',
    'fake': 'درگاه آزمایشی',
    'zarinpal': 'زرین‌پال',
    'card': 'واریز به کارت',
}


@register.filter
def gateway_label(code):
    """نام فارسی درگاه پرداخت؛ برای درگاه ناشناخته همان کد نشان داده می‌شود."""
    return GATEWAY_LABELS.get(code, code or '—')


@register.filter
def stars(rating):
    """امتیاز ۱ تا ۵ به ستاره."""
    try:
        value = max(0, min(5, int(rating)))
    except (TypeError, ValueError):
        return ''
    return '★' * value + '☆' * (5 - value)
