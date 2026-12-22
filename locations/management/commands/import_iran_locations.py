"""
وارد کردن استان‌ها و شهرهای ایران از locations/data/iran_locations.json

    python manage.py import_iran_locations              وارد کردن (چند بار اجرا کردن مشکلی ندارد)
    python manage.py import_iran_locations --dry-run    فقط شمارش، بدون ذخیره
    python manage.py import_iran_locations --sql FILE   ساخت فایل SQL همین داده‌ها برای PostgreSQL

استان یا شهری که از قبل (با همین نام) هست، دست نمی‌خورد و دوباره ساخته نمی‌شود.
"""

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils.text import slugify

from locations.models import City, Province

DATA_FILE = Path(__file__).resolve().parents[2] / 'data' / 'iran_locations.json'

FA_DIGITS = str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹')


def _fa(number):
    return str(number).translate(FA_DIGITS)


def load_data():
    with open(DATA_FILE, encoding='utf-8') as handle:
        data = json.load(handle)

    for province in data['provinces']:
        if len(set(province['cities'])) != len(province['cities']):
            raise CommandError(f'نام تکراری در شهرهای «{province["name"]}»')

    return data


def _text(value):
    return "'" + value.replace("'", "''") + "'"


def _city_slugs(cities):
    """نامک هر شهر؛ در یک استان دو شهر نامک یکسان نمی‌گیرند (قید جدول)."""

    used, result = set(), []

    for name in cities:
        base = slugify(name, allow_unicode=True) or 'city'
        slug, number = base, 2

        while slug in used:
            slug = f'{base}-{number}'
            number += 1

        used.add(slug)
        result.append(slug)

    return result


def build_sql(data):
    """فایل SQL برای PostgreSQL؛ با ON CONFLICT DO NOTHING ردیف‌های موجود را رد می‌کند."""

    provinces = data['provinces']
    city_count = sum(len(item['cities']) for item in provinces)

    province_rows = ',\n'.join(
        f'    ({_text(item["name"])}, {_text(slugify(item["name"], allow_unicode=True))})'
        for item in provinces
    )

    city_rows = ',\n'.join(
        f'    ({_text(item["name"])}, {_text(name)}, {_text(slug)})'
        for item in provinces
        for name, slug in zip(item['cities'], _city_slugs(item['cities']))
    )

    return f"""-- استان‌ها و شهرهای ایران برای چارسو ({len(provinces)} استان، {city_count} شهر)
-- جدول‌ها: locations_province و locations_city
-- منبع: {data['source']}
-- چند بار اجرا کردن مشکلی ندارد: استان یا شهری که از قبل با همین نام هست، دوباره ساخته نمی‌شود.

SET client_encoding = 'UTF8';

BEGIN;

INSERT INTO locations_province (name, slug) VALUES
{province_rows}
ON CONFLICT DO NOTHING;

INSERT INTO locations_city (province_id, name, slug)
SELECT province.id, row.name, row.slug
FROM (VALUES
{city_rows}
) AS row (province_name, name, slug)
JOIN locations_province AS province ON province.name = row.province_name
ON CONFLICT DO NOTHING;

COMMIT;

-- بررسی: تعداد شهرهای هر استان
-- SELECT p.name, COUNT(c.id) FROM locations_province p LEFT JOIN locations_city c ON c.province_id = p.id GROUP BY p.name ORDER BY p.name;
"""


class Command(BaseCommand):
    help = 'وارد کردن ۳۱ استان و شهرهای ایران (بدون تکرار ردیف‌های موجود)'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='فقط شمارش، بدون ذخیره')
        parser.add_argument('--sql', metavar='FILE', help='به‌جای وارد کردن، فایل SQL بساز')

    def handle(self, *args, **options):
        data = load_data()

        if options['sql']:
            Path(options['sql']).write_text(build_sql(data), encoding='utf-8')
            self.stdout.write(self.style.SUCCESS(f'فایل SQL ساخته شد: {options["sql"]}'))
            return

        new_provinces = new_cities = 0

        with transaction.atomic():
            for item in data['provinces']:
                province = Province.objects.filter(name=item['name']).first()

                if province is None:
                    new_provinces += 1
                    existing = set()

                    if not options['dry_run']:
                        province = Province.objects.create(name=item['name'])
                else:
                    existing = set(province.cities.values_list('name', flat=True))

                for name in item['cities']:
                    if name in existing:
                        continue

                    new_cities += 1

                    if not options['dry_run']:
                        City.objects.create(province=province, name=name)

            if options['dry_run']:
                transaction.set_rollback(True)

        city_total = sum(len(item['cities']) for item in data['provinces'])
        verb = 'اضافه می‌شود' if options['dry_run'] else 'اضافه شد'

        self.stdout.write(self.style.SUCCESS(
            f'{_fa(len(data["provinces"]))} استان و {_fa(city_total)} شهر بررسی شد؛ '
            f'{_fa(new_provinces)} استان و {_fa(new_cities)} شهر تازه {verb}.'
        ))
