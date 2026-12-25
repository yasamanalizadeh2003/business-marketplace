import logging

from django.db.models import Count
from django.utils import timezone
from django.utils.functional import cached_property

from core.models import Notification


class NotificationCounts:
    """
    تعداد اعلان‌های خوانده‌نشده؛ فقط وقتی قالب از آن استفاده کند از دیتابیس خوانده می‌شود.
    """

    def __init__(self, user):
        self.user = user

    @cached_property
    def by_audience(self):
        return dict(
            Notification.objects
            .filter(user=self.user, is_read=False)
            .values('audience')
            .annotate(count=Count('id'))
            .values_list('audience', 'count')
        )

    @property
    def total(self):
        return sum(self.by_audience.values())

    @property
    def seller(self):
        return self.by_audience.get(Notification.Audience.SELLER, 0)

    @property
    def buyer(self):
        return self.by_audience.get(Notification.Audience.BUYER, 0)

    @property
    def admin(self):
        return self.by_audience.get(Notification.Audience.ADMIN, 0)

    @cached_property
    def custom_requests(self):
        """درخواست‌های اختصاصی که منتظر پاسخ همین فروشنده‌اند."""
        from custom_orders.models import CustomOrderRequest

        return CustomOrderRequest.objects.filter(
            seller__user=self.user,
            status=CustomOrderRequest.Status.PENDING,
            seller_deadline__gt=timezone.now(),
        ).count()


class PaymentInfo:
    """روش پرداخت فعال سایت؛ فقط وقتی قالب از آن استفاده کند از دیتابیس خوانده می‌شود."""

    @cached_property
    def by_card(self):
        from orders.payment_services import pays_by_card

        return pays_by_card()


def notifications(request):
    user = getattr(request, 'user', None)

    if user is None or not user.is_authenticated:
        return {}

    return {'notification_counts': NotificationCounts(user)}


def payment(request):
    return {'payment_info': PaymentInfo()}


def site(request):
    """آدرس Alpine.js: نسخه محلی (اگر ALPINE_JS_LOCAL روشن است) یا CDN."""
    from django.conf import settings
    from django.templatetags.static import static

    if settings.ALPINE_JS_LOCAL:
        try:
            return {'ALPINE_JS_SRC': static('vendor/alpinejs/alpine.min.js')}
        except ValueError:
            # فایل در collectstatic نبود؛ سایت با CDN کار کند تا از کار نیفتد
            logging.getLogger(__name__).warning(
                'ALPINE_JS_LOCAL=True ولی vendor/alpinejs/alpine.min.js در فایل‌های ثابت نیست.'
            )

    return {'ALPINE_JS_SRC': settings.ALPINE_JS_CDN}
