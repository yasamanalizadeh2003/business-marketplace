"""
قرارداد همکاری فروشندگان چارسو.

متن قرارداد در sellers/partials/agreement_text.html است و عددهایش (کمیسیون،
مهلت‌ها و دوره‌ی نگهداری پول) از تنظیمات فعلی سایت خوانده می‌شوند تا با رفتار
واقعی سایت یکی باشند. با هر تغییر مهم در متن، AGREEMENT_VERSION را عوض کنید تا
از فروشنده‌های فعلی خواسته شود نسخه‌ی تازه را بپذیرند.
"""

from django.conf import settings
from django.utils import timezone

from core.models import PlatformSetting

AGREEMENT_VERSION = '1405.2'
AGREEMENT_TITLE = 'قرارداد همکاری فروشندگان چارسو'


def agreement_terms():
    """عددهای متغیر قرارداد، همان‌هایی که سایت با آن‌ها کار می‌کند."""

    from finance.services import holding_days, payout_min_amount
    from orders.services import PAYMENT_TIMEOUT_MINUTES

    setting = PlatformSetting.objects.filter(singleton_key=1).first()
    rate = setting.commission_rate if setting else None

    if rate is not None:
        rate = rate.normalize()
        rate = f'{rate:f}'

    return {
        'version': AGREEMENT_VERSION,
        'title': AGREEMENT_TITLE,
        'commission_rate': rate,
        'holding_days': holding_days(),
        'auto_complete_days': getattr(settings, 'FINANCE_AUTO_COMPLETE_DAYS', 10),
        'payout_min': payout_min_amount(),
        'dispute_days': getattr(settings, 'DISPUTE_WINDOW_DAYS', 7),
        'custom_response_hours': getattr(settings, 'CUSTOM_ORDER_SELLER_RESPONSE_HOURS', 24),
        'custom_payment_hours': getattr(settings, 'CUSTOM_ORDER_PAYMENT_HOURS', 24),
        'payment_minutes': PAYMENT_TIMEOUT_MINUTES,
    }


def has_current_agreement(seller):
    return bool(
        seller
        and seller.agreement_accepted_at
        and seller.agreement_version == AGREEMENT_VERSION
    )


def accept_agreement(seller, *, save=True):
    seller.agreement_version = AGREEMENT_VERSION
    seller.agreement_accepted_at = timezone.now()

    if save:
        seller.save(update_fields=['agreement_version', 'agreement_accepted_at'])

    return seller
