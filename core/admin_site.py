"""
پنل مدیریت چارسو: همان Django Admin با عنوان فارسی، ترتیب منطقی بخش‌ها،
داشبورد کارهای در انتظار و تاریخ شمسی.

در INSTALLED_APPS به جای 'django.contrib.admin' آمده است
(روش رسمی جنگو برای عوض کردن سایت پیش‌فرض پنل مدیریت).
"""

from django.contrib import admin
from django.contrib.admin.apps import AdminConfig


class CharsooAdminSite(admin.AdminSite):
    site_header = 'پنل مدیریت چارسو'
    site_title = 'مدیریت چارسو'
    index_title = 'داشبورد'

    # ترتیب بخش‌ها در داشبورد و منوی کناری: کارهای روزانه بالا، تنظیمات پایه پایین
    APP_ORDER = (
        'sellers',
        'products',
        'orders',
        'custom_orders',
        'disputes',
        'finance',
        'reviews',
        'users',
        'auth',
        'locations',
        'core',
    )

    def get_app_list(self, request, app_label=None):
        app_list = super().get_app_list(request, app_label)
        position = {label: index for index, label in enumerate(self.APP_ORDER)}
        app_list.sort(key=lambda app: position.get(app['app_label'], len(position)))
        return app_list



class CharsooAdminConfig(AdminConfig):
    default_site = 'core.admin_site.CharsooAdminSite'

    def ready(self):
        super().ready()

        from core.admin_jalali import install

        install()
