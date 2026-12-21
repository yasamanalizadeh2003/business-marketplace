from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = 'core'
    verbose_name = 'تنظیمات و اعلان‌ها'

    def ready(self):
        from core import checks  # noqa: F401  ثبت بررسی‌های آماده بودن برای سرور
        from django.db.models import fields

        # جنگو ۶.۱ گزینه‌ی خالی فهرست‌ها را «- Select an option -» می‌نویسد و هنوز
        # ترجمه‌ی فارسی ندارد؛ این متن برای همه‌ی فرم‌ها و پنل جنگو جایگزین می‌شود.
        fields.BLANK_CHOICE_LABEL = 'یک گزینه را انتخاب کنید'
