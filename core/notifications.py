"""
ارسال اعلان داخل سایت.

اعلان در همان تراکنشی ساخته می‌شود که رویداد در آن رخ داده؛ اگر تراکنش برگردد،
اعلان هم ساخته نمی‌شود. بعداً ارسال پیامک هم می‌تواند به همین تابع‌ها اضافه شود.
"""

from django.contrib.auth import get_user_model

from core.models import Notification

BUYER = Notification.Audience.BUYER
SELLER = Notification.Audience.SELLER
ADMIN = Notification.Audience.ADMIN


def notify(user, title, message='', link='', audience=BUYER):
    if user is None:
        return None

    return Notification.objects.create(
        user=user,
        audience=audience,
        title=title[:200],
        message=message,
        link=link[:300],
    )


def notify_staff(title, message='', link=''):
    staff = get_user_model().objects.filter(is_staff=True, is_active=True)

    Notification.objects.bulk_create([
        Notification(
            user=user,
            audience=ADMIN,
            title=title[:200],
            message=message,
            link=link[:300],
        )
        for user in staff
    ])
