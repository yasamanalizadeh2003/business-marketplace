from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = 'core'
    verbose_name = 'تنظیمات و اعلان‌ها'

    def ready(self):
        from core import checks  # noqa: F401  ثبت بررسی‌های آماده بودن برای سرور
