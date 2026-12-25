from django.conf import settings
from django.core.checks import Error, Tags, Warning, register


@register(Tags.security, deploy=True)
def payment_gateway_settings(app_configs, **kwargs):
    """
    جلوگیری از اجرای سایت واقعی با درگاه آزمایشی یا تنظیمات ناقص زرین‌پال.

    با «python manage.py check --deploy» اجرا می‌شود. جدا از این بررسی،
    درگاه آزمایشی در حالت DEBUG=False اصلاً کار نمی‌کند.
    """

    messages = []
    gateway = getattr(settings, 'PAYMENT_GATEWAY', 'fake')

    if gateway == 'fake' and not settings.DEBUG:
        messages.append(Error(
            'درگاه آزمایشی (fake) در حالت DEBUG=False فعال است؛ '
            'هر کسی می‌تواند بدون پرداخت سفارش ثبت کند.',
            hint='در .env مقدار PAYMENT_GATEWAY را zarinpal بگذارید؛ یا none، اگر فقط واریز به کارت دارید.',
            id='orders.E001',
        ))

    if gateway == 'zarinpal' and not getattr(settings, 'ZARINPAL_MERCHANT_ID', ''):
        messages.append(Error(
            'ZARINPAL_MERCHANT_ID تنظیم نشده است.',
            hint='شناسه پذیرنده زرین‌پال را در .env بگذارید؛ یا PAYMENT_GATEWAY=none، اگر فقط واریز به کارت دارید.',
            id='orders.E002',
        ))

    if (
        gateway == 'zarinpal'
        and getattr(settings, 'ZARINPAL_SANDBOX', False)
        and not settings.DEBUG
    ):
        messages.append(Warning(
            'زرین‌پال روی حالت sandbox است ولی DEBUG خاموش است؛ پرداخت واقعی انجام نمی‌شود.',
            hint='برای سایت واقعی ZARINPAL_SANDBOX=False بگذارید.',
            id='orders.W001',
        ))

    if gateway not in ('fake', 'zarinpal', 'none'):
        messages.append(Error(
            f'درگاه پرداخت ناشناخته: {gateway}',
            hint='مقدار مجاز PAYMENT_GATEWAY: fake، zarinpal یا none',
            id='orders.E003',
        ))

    return messages
