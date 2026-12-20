"""
آماده‌سازی پایگاه داده تازه (مثلاً روی سرور): تنظیمات کمیسیون و استان‌ها با مرکزشان.
چند بار اجرا کردنش بی‌خطر است و چیزی را که وجود دارد تغییر نمی‌دهد.
"""

from decimal import Decimal, InvalidOperation

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.models import PlatformSetting
from locations.models import City, Province

# ۳۱ استان و مرکز هر استان؛ شهرهای دیگر را از پنل مدیریت اضافه کنید.
PROVINCES = [
    ('آذربایجان شرقی', 'تبریز'),
    ('آذربایجان غربی', 'ارومیه'),
    ('اردبیل', 'اردبیل'),
    ('اصفهان', 'اصفهان'),
    ('البرز', 'کرج'),
    ('ایلام', 'ایلام'),
    ('بوشهر', 'بوشهر'),
    ('تهران', 'تهران'),
    ('چهارمحال و بختیاری', 'شهرکرد'),
    ('خراسان جنوبی', 'بیرجند'),
    ('خراسان رضوی', 'مشهد'),
    ('خراسان شمالی', 'بجنورد'),
    ('خوزستان', 'اهواز'),
    ('زنجان', 'زنجان'),
    ('سمنان', 'سمنان'),
    ('سیستان و بلوچستان', 'زاهدان'),
    ('فارس', 'شیراز'),
    ('قزوین', 'قزوین'),
    ('قم', 'قم'),
    ('کردستان', 'سنندج'),
    ('کرمان', 'کرمان'),
    ('کرمانشاه', 'کرمانشاه'),
    ('کهگیلویه و بویراحمد', 'یاسوج'),
    ('گلستان', 'گرگان'),
    ('گیلان', 'رشت'),
    ('لرستان', 'خرم‌آباد'),
    ('مازندران', 'ساری'),
    ('مرکزی', 'اراک'),
    ('هرمزگان', 'بندرعباس'),
    ('همدان', 'همدان'),
    ('یزد', 'یزد'),
]


class Command(BaseCommand):
    help = 'ساخت تنظیمات کمیسیون و استان‌ها/مراکز استان در پایگاه داده تازه'

    def add_arguments(self, parser):
        parser.add_argument(
            '--commission',
            default='10',
            help='درصد کمیسیون، اگر تنظیمات هنوز ساخته نشده باشد (پیش‌فرض ۱۰)',
        )
        parser.add_argument(
            '--no-locations',
            action='store_true',
            help='استان‌ها و شهرها ساخته نشوند',
        )

    @transaction.atomic
    def handle(self, *args, **options):
        try:
            rate = Decimal(str(options['commission']))
        except InvalidOperation:
            raise CommandError('درصد کمیسیون باید عدد باشد.') from None

        if not Decimal('0') <= rate <= Decimal('100'):
            raise CommandError('درصد کمیسیون باید بین ۰ و ۱۰۰ باشد.')

        setting, created = PlatformSetting.objects.get_or_create(
            singleton_key=1,
            defaults={'commission_rate': rate},
        )

        if created:
            self.stdout.write(self.style.SUCCESS(f'تنظیمات چارسو ساخته شد: کمیسیون {rate}٪'))
        else:
            self.stdout.write(f'تنظیمات چارسو از قبل بود (کمیسیون {setting.commission_rate}٪)؛ تغییری نکرد.')

        if options['no_locations']:
            return

        new_provinces = new_cities = 0

        for province_name, city_name in PROVINCES:
            province, created = Province.objects.get_or_create(name=province_name)
            new_provinces += created
            _, created = City.objects.get_or_create(province=province, name=city_name)
            new_cities += created

        self.stdout.write(self.style.SUCCESS(
            f'{new_provinces} استان و {new_cities} شهر تازه ساخته شد '
            f'(در کل {Province.objects.count()} استان و {City.objects.count()} شهر).'
        ))
