from django.apps import AppConfig


class OrdersConfig(AppConfig):
    name = 'orders'
    verbose_name = 'سفارش‌ها و پرداخت‌ها'

    def ready(self):
        from orders import checks  # noqa: F401  ثبت بررسی‌های تنظیمات درگاه
