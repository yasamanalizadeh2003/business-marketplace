"""
بررسی‌های مخصوص چارسو برای «python manage.py check --deploy».
بررسی‌های امنیتی خود جنگو (DEBUG، HTTPS، کوکی‌ها و ...) هم همان‌جا اجرا می‌شوند.
"""

from pathlib import Path

from django.conf import settings
from django.core.checks import Error, Tags, Warning, register

LOCAL_HOSTS = {'localhost', '127.0.0.1', '[::1]', 'testserver'}


def _inside(child, parent):
    try:
        Path(child).resolve().relative_to(Path(parent).resolve())
    except ValueError:
        return False

    return True


@register(Tags.security, deploy=True)
def charsoo_deploy_settings(app_configs, **kwargs):
    messages = []
    private = getattr(settings, 'PRIVATE_MEDIA_ROOT', None)

    if private:
        for name in ('MEDIA_ROOT', 'STATIC_ROOT'):
            public = getattr(settings, name, None)

            if public and _inside(private, public):
                messages.append(Error(
                    f'PRIVATE_MEDIA_ROOT داخل {name} است؛ عکس‌های خصوصی (پشتیبانی، سفارش اختصاصی) '
                    'با آدرس مستقیم برای همه باز می‌شوند.',
                    hint='DJANGO_PRIVATE_MEDIA_ROOT را به پوشه‌ای بیرون از media و staticfiles ببرید.',
                    id='core.E001',
                ))

    if not settings.DEBUG and set(settings.ALLOWED_HOSTS) <= LOCAL_HOSTS:
        messages.append(Warning(
            'DJANGO_ALLOWED_HOSTS فقط آدرس‌های محلی را دارد؛ سایت با دامنه باز نمی‌شود (خطای 400).',
            hint='در .env بنویسید: DJANGO_ALLOWED_HOSTS=charsoo.ir,www.charsoo.ir',
            id='core.W001',
        ))

    if not settings.DEBUG and not getattr(settings, 'STATIC_MANIFEST', False):
        messages.append(Warning(
            'DJANGO_STATIC_MANIFEST خاموش است؛ بعد از هر تغییر CSS ممکن است مرورگرها نسخه قدیمی را نشان دهند.',
            hint='در .env بنویسید DJANGO_STATIC_MANIFEST=True و collectstatic را اجرا کنید.',
            id='core.W002',
        ))

    return messages
