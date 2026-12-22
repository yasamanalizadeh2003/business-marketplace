"""تست‌های مرحله ۱۲: ویژگی‌ها و تنوع‌ها در پنل مدیریت، و وارد کردن استان‌ها و شهرها."""

import shutil
import tempfile
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from core.testing import (
    make_category,
    make_platform_setting,
    make_product,
    make_seller,
    make_shipping_method,
    make_user,
)
from locations.management.commands.import_iran_locations import load_data
from locations.models import City, Province
from products.models import (
    AttributeOption,
    CategoryAttribute,
    ProductAttribute,
    ProductAttributeValue,
)


class CatalogTests(TestCase):

    def setUp(self):
        self.staff = make_user('09129990001', is_staff=True)
        self.client.force_login(self.staff)
        self.category = make_category()

    def test_only_staff_can_manage_attributes(self):
        self.client.force_login(make_user('09120000009'))

        self.assertEqual(self.client.get(reverse('staff:catalog')).status_code, 403)
        self.assertEqual(self.client.get(reverse('staff:catalog_category', args=[self.category.pk])).status_code, 403)

    def test_define_attach_and_fill_options(self):
        response = self.client.post(
            reverse('staff:catalog_attribute_create'),
            {'name': 'جنس', 'data_type': 'TEXT', 'is_active': 'on'},
        )
        self.assertRedirects(response, reverse('staff:catalog'))
        self.client.post(reverse('staff:catalog_attribute_create'), {'name': '  جنس ', 'data_type': 'TEXT', 'is_active': 'on'})
        self.assertEqual(ProductAttribute.objects.filter(name='جنس').count(), 1)

        attach = reverse('staff:catalog_category_attach', args=[self.category.pk])
        self.client.post(attach, {'new_name': 'رنگ', 'new_type': 'OPTION', 'is_variant': 'on'})
        link = CategoryAttribute.objects.get(category=self.category, attribute__name='رنگ')
        self.assertTrue(link.is_variant)
        self.assertFalse(link.is_required)

        self.client.post(reverse('staff:catalog_option_add', args=[link.pk]), {'values': 'قرمز، آبی\nسبز, قرمز'})
        self.assertEqual(list(link.options.values_list('value', flat=True)), ['قرمز', 'آبی', 'سبز'])

        self.client.post(attach, {'attribute': link.attribute_id})
        self.assertEqual(CategoryAttribute.objects.filter(category=self.category, attribute=link.attribute).count(), 1)

        self.client.post(attach, {'attribute': ProductAttribute.objects.get(name='جنس').pk, 'is_required': 'on'})
        self.assertTrue(CategoryAttribute.objects.get(category=self.category, attribute__name='جنس').is_required)

        page = self.client.get(reverse('staff:catalog_category', args=[self.category.pk]))
        self.assertContains(page, 'سازنده‌ی تنوع')
        self.assertContains(page, 'value="سبز"')

        catalog = self.client.get(reverse('staff:catalog'))
        self.assertContains(catalog, self.category.name)
        self.assertContains(catalog, '۲ ویژگی')

    def test_used_attribute_keeps_its_role_and_type(self):
        attribute = ProductAttribute.objects.create(name='وزن', data_type='INTEGER')
        link = CategoryAttribute.objects.create(category=self.category, attribute=attribute)
        product = make_product(make_seller(), 'مربا')
        ProductAttributeValue.objects.create(product=product, category_attribute=link, value_integer=500)

        self.client.post(reverse('staff:catalog_link_update', args=[link.pk]), {'is_variant': 'on', 'sort_order': '۳'})
        link.refresh_from_db()
        self.assertFalse(link.is_variant)

        self.client.post(reverse('staff:catalog_link_remove', args=[link.pk]))
        self.assertTrue(CategoryAttribute.objects.filter(pk=link.pk).exists())

        self.client.post(
            reverse('staff:catalog_attribute_edit', args=[attribute.pk]),
            {'name': 'وزن خالص', 'data_type': 'TEXT', 'is_active': 'on'},
        )
        attribute.refresh_from_db()
        self.assertEqual(attribute.name, 'وزن خالص')
        self.assertEqual(attribute.data_type, 'INTEGER')

    def test_unused_link_can_change_and_be_removed(self):
        attribute = ProductAttribute.objects.create(name='طعم', data_type='OPTION')
        link = CategoryAttribute.objects.create(category=self.category, attribute=attribute)

        self.client.post(
            reverse('staff:catalog_link_update', args=[link.pk]),
            {'is_variant': 'on', 'is_required': 'on', 'sort_order': '۴'},
        )
        link.refresh_from_db()
        self.assertTrue(link.is_variant)
        self.assertTrue(link.is_required)
        self.assertEqual(link.sort_order, 4)

        self.client.post(reverse('staff:catalog_link_remove', args=[link.pk]))
        self.assertFalse(CategoryAttribute.objects.filter(pk=link.pk).exists())

    def test_used_option_is_turned_off_instead_of_deleted(self):
        attribute = ProductAttribute.objects.create(name='طعم', data_type='OPTION')
        link = CategoryAttribute.objects.create(category=self.category, attribute=attribute)
        option = AttributeOption.objects.create(category_attribute=link, value='شکلاتی')
        ProductAttributeValue.objects.create(product=make_product(make_seller(), 'کیک'), category_attribute=link, option=option)

        self.client.post(reverse('staff:catalog_option_action', args=[option.pk, 'delete']))
        self.assertTrue(AttributeOption.objects.filter(pk=option.pk).exists())

        self.client.post(reverse('staff:catalog_option_action', args=[option.pk, 'toggle']))
        self.client.post(reverse('staff:catalog_option_action', args=[option.pk, 'rename']), {'value': 'شکلاتی تلخ'})
        option.refresh_from_db()
        self.assertFalse(option.is_active)
        self.assertEqual(option.value, 'شکلاتی تلخ')


class VariantTests(TestCase):

    def setUp(self):
        make_platform_setting()
        self.client.force_login(make_user('09129990001', is_staff=True))
        seller = make_seller()
        make_shipping_method(seller)
        self.product = make_product(seller, 'شال بافتنی', stock_quantity=3)
        size = ProductAttribute.objects.create(name='اندازه', data_type='OPTION')
        self.size = CategoryAttribute.objects.create(
            category=self.product.category,
            attribute=size,
            is_variant=True,
            is_required=True,
        )
        self.small = AttributeOption.objects.create(category_attribute=self.size, value='کوچک')
        self.large = AttributeOption.objects.create(category_attribute=self.size, value='بزرگ')
        self.add_url = reverse('staff:product_variant_create', args=[self.product.pk])

    def post_variant(self, url, option=None, **extra):
        data = {
            'sale-unit': 'PIECE',
            'sale-has_stock': 'on',
            'sale-stock_price': '۲۵۰۰۰۰',
            'sale-stock_quantity': '4',
        }

        if option is not None:
            data[f'attrs-attribute_{self.size.pk}'] = option.pk

        data.update(extra)
        return self.client.post(url, data)

    def action(self, variant, name):
        return reverse('staff:product_variant_action', args=[self.product.pk, variant.pk, name])

    def test_added_variant_is_sold_on_the_product_page(self):
        response = self.post_variant(self.add_url, self.large)
        self.assertRedirects(response, reverse('staff:product_detail', args=[self.product.pk]))

        variant = self.product.variants.get(is_default=False)
        self.assertEqual(variant.title, 'بزرگ')
        self.assertEqual(variant.stock_price, 250000)
        self.assertEqual(variant.inventory.stock_quantity, 4)
        self.assertTrue(variant.inventory.movements.filter(reason__contains='افزودن تنوع').exists())

        page = self.client.get(self.product.get_absolute_url())
        self.assertContains(page, 'تنوع‌های دیگر این محصول')
        self.assertContains(page, 'اندازه: بزرگ')

        detail = self.client.get(reverse('staff:product_detail', args=[self.product.pk]))
        self.assertContains(detail, 'اندازه: بزرگ')
        self.assertContains(detail, 'تنوع اصلی عنوان یا ویژگی ندارد')

    def test_duplicate_or_unlabeled_variants_are_refused(self):
        self.post_variant(self.add_url, self.large)

        response = self.post_variant(self.add_url, self.large)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'تنوعی با همین مشخصات')

        self.size.is_required = False
        self.size.save()
        response = self.post_variant(self.add_url)
        self.assertContains(response, 'عنوان یا ویژگی بنویسید')

        self.assertEqual(self.product.variants.count(), 2)

    def test_default_variant_gets_attributes_and_stock_edits_are_logged(self):
        default = self.product.variants.get(is_default=True)
        edit = reverse('staff:product_variant_edit', args=[self.product.pk, default.pk])

        self.assertContains(self.client.get(edit), 'ویرایش تنوع')
        self.post_variant(edit, self.small, **{'sale-stock_quantity': '9'})

        default.refresh_from_db()
        self.assertEqual(default.title, 'کوچک')
        self.assertEqual(default.attribute_values.get().option, self.small)
        self.assertEqual(default.inventory.stock_quantity, 9)
        self.assertTrue(default.inventory.movements.filter(reason__contains='ویرایش تنوع').exists())

    def test_switching_default_and_turning_variants_off(self):
        self.post_variant(self.add_url, self.large)
        large = self.product.variants.get(is_default=False)
        default = self.product.variants.get(is_default=True)

        self.client.post(self.action(default, 'deactivate'))
        default.refresh_from_db()
        self.assertTrue(default.is_active)

        self.client.post(self.action(large, 'default'))
        large.refresh_from_db()
        default.refresh_from_db()
        self.assertTrue(large.is_default)
        self.assertFalse(default.is_default)

        self.client.post(self.action(default, 'deactivate'))
        default.refresh_from_db()
        self.assertFalse(default.is_active)

        page = self.client.get(self.product.get_absolute_url())
        self.assertNotContains(page, 'تنوع‌های دیگر این محصول')
        self.assertEqual(page.context['variant'], large)


class IranLocationsTests(TestCase):

    def test_import_adds_every_province_and_city_once(self):
        tehran = Province.objects.create(name='تهران')
        City.objects.create(province=tehran, name='تهران')

        call_command('import_iran_locations', stdout=StringIO())
        self.assertEqual(Province.objects.count(), 31)
        self.assertEqual(City.objects.count(), 1260)
        self.assertEqual(City.objects.filter(province=tehran, name='تهران').count(), 1)
        self.assertTrue(City.objects.filter(province__name='فارس', name='شیراز').exists())

        output = StringIO()
        call_command('import_iran_locations', stdout=output)
        self.assertIn('۰ استان و ۰ شهر تازه', output.getvalue())
        self.assertEqual(City.objects.count(), 1260)

    def test_dry_run_saves_nothing_and_sql_has_every_row(self):
        call_command('import_iran_locations', '--dry-run', stdout=StringIO())
        self.assertFalse(Province.objects.exists())

        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        path = Path(folder) / 'iran.sql'
        call_command('import_iran_locations', '--sql', str(path), stdout=StringIO())

        sql = path.read_text(encoding='utf-8')
        self.assertIn("SET client_encoding = 'UTF8';", sql)
        self.assertEqual(sql.count('ON CONFLICT DO NOTHING'), 2)
        self.assertEqual(sql.count("\n    ('"), 31 + 1260)

    def test_names_are_clean_persian(self):
        data = load_data()
        self.assertEqual(len(data['provinces']), 31)

        for province in data['provinces']:
            for name in province['cities']:
                self.assertNotRegex(name, '[يكىڈ]')
                self.assertEqual(name, ' '.join(name.split()))
                self.assertLessEqual(len(name), 100)
