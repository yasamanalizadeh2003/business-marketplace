"""
تست‌های پنل مدیریت محصول و فرم افزودن محصول فروشنده:
- تأیید محصول از صفحه ویرایش مدیر وقتی محصول ویژگی دارد
- ثبت محصول با «پذیرش سفارش سفارشی» از پنل فروشنده
"""

from html.parser import HTMLParser

from django.test import TestCase
from django.urls import reverse

from core.testing import make_category, make_product, make_seller, make_user
from products.models import (
    AttributeOption,
    CategoryAttribute,
    Product,
    ProductAttribute,
    ProductAttributeValue,
    ProductVariant,
)


class _FormFields(HTMLParser):
    """فیلدهای یک فرم را همان‌طور که مرورگر می‌فرستد جمع می‌کند."""

    def __init__(self, form_id):
        super().__init__()
        self.form_id = form_id
        self.inside = False
        self.data = {}
        self._select = None
        self._textarea = None

    def _add(self, name, value):
        if name:
            self.data.setdefault(name, []).append(value)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)

        if tag == 'form' and attrs.get('id') == self.form_id:
            self.inside = True

        if not self.inside:
            return

        if tag == 'input':
            kind = attrs.get('type', 'text')
            if kind in ('submit', 'button', 'image', 'file', 'reset'):
                return
            if kind in ('checkbox', 'radio'):
                if 'checked' in attrs:
                    self._add(attrs.get('name'), attrs.get('value', 'on'))
            else:
                self._add(attrs.get('name'), attrs.get('value') or '')

        elif tag == 'select':
            self._select = {'name': attrs.get('name'), 'first': None, 'selected': None}

        elif tag == 'option' and self._select is not None:
            value = attrs.get('value') or ''
            if self._select['first'] is None:
                self._select['first'] = value
            if 'selected' in attrs:
                self._select['selected'] = value

        elif tag == 'textarea':
            self._textarea = {'name': attrs.get('name'), 'text': ''}

    def handle_endtag(self, tag):
        if tag == 'form' and self.inside:
            self.inside = False

        elif tag == 'select' and self._select is not None:
            chosen = self._select['selected']
            if chosen is None:
                chosen = self._select['first'] or ''
            self._add(self._select['name'], chosen)
            self._select = None

        elif tag == 'textarea' and self._textarea is not None:
            text = self._textarea['text']
            if text.startswith('\r\n'):
                text = text[2:]
            elif text.startswith('\n'):
                text = text[1:]
            self._add(self._textarea['name'], text)
            self._textarea = None

    def handle_data(self, data):
        if self._textarea is not None:
            self._textarea['text'] += data


def form_data(html, form_id):
    parser = _FormFields(form_id)
    parser.feed(html)
    return parser.data


def add_attribute(product, name, data_type, **value):
    attribute = ProductAttribute.objects.create(name=name, data_type=data_type)
    category_attribute = CategoryAttribute.objects.create(
        category=product.category, attribute=attribute,
    )

    if data_type == ProductAttribute.DataType.OPTION:
        value = {'option': AttributeOption.objects.create(
            category_attribute=category_attribute, value=value.pop('option_value'),
        )}

    return ProductAttributeValue.objects.create(
        product=product, category_attribute=category_attribute, **value,
    )


class AdminApproveWithAttributesTests(TestCase):

    def setUp(self):
        self.admin = make_user('09120000098', is_staff=True, is_superuser=True)
        self.seller = make_seller()
        self.product = make_product(self.seller, 'کیف چرمی', status=Product.Status.PENDING, stock_quantity=3)

        add_attribute(self.product, 'رنگ', ProductAttribute.DataType.OPTION, option_value='قهوه‌ای')
        add_attribute(self.product, 'وزن (گرم)', ProductAttribute.DataType.INTEGER, value_integer=450)
        add_attribute(self.product, 'دست‌دوز', ProductAttribute.DataType.BOOLEAN, value_boolean=True)
        add_attribute(self.product, 'جنس آستر', ProductAttribute.DataType.TEXT, value_text='پارچه کتان')

        self.client.force_login(self.admin)
        self.url = reverse('admin:products_product_change', args=[self.product.pk])

    def test_approve_from_change_page(self):
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 200)

        data = form_data(page.content.decode(), 'product_form')
        data['status'] = [Product.Status.APPROVED]

        response = self.client.post(self.url, data)

        if response.status_code != 302:
            errors = [str(f.errors) for fs in response.context['inline_admin_formsets'] for f in fs.formset.forms if f.errors]
            self.fail(f'ذخیره نشد: {response.context["errors"]} {errors}')

        self.product.refresh_from_db()
        self.assertEqual(self.product.status, Product.Status.APPROVED)

        values = {
            v.category_attribute.attribute.name: v
            for v in ProductAttributeValue.objects.filter(product=self.product)
        }
        self.assertIsNone(values['رنگ'].value_text)
        self.assertEqual(values['رنگ'].option.value, 'قهوه‌ای')
        self.assertEqual(values['وزن (گرم)'].value_integer, 450)
        self.assertIs(values['دست‌دوز'].value_boolean, True)
        self.assertEqual(values['جنس آستر'].value_text, 'پارچه کتان')


class AdminPageLayoutTests(TestCase):

    def test_admin_pages_load_layout_fix(self):
        admin = make_user('09120000097', is_staff=True, is_superuser=True)
        self.client.force_login(admin)

        response = self.client.get(reverse('admin:products_product_add'))
        self.assertContains(response, 'core/admin_fixes.css')
        # قالب پایه‌ی خود جنگو هم هنوز بارگذاری می‌شود (عنوان و منو)
        self.assertContains(response, 'id="site-name"')


class SellerCustomOrderFormTests(TestCase):

    def setUp(self):
        self.seller = make_seller()
        self.category = make_category()
        self.client.force_login(self.seller.user)
        self.url = reverse('seller_product_create')

    def _data(self, **changes):
        data = {
            'title': 'کیک تولد سفارشی',
            'category': self.category.pk,
            'description': '',
            'unit': 'PIECE',
            'accepts_preorders': 'on',
            'preorder_pricing_type': 'NEGOTIABLE',
            'preparation_days': '۳',
            'daily_preorder_capacity': '۲',
        }
        data.update(changes)
        return data

    def test_form_shows_daily_capacity_field(self):
        page = self.client.get(self.url)

        self.assertContains(page, 'name="daily_preorder_capacity"')
        self.assertContains(page, 'data-error="daily_preorder_capacity"')

    def test_custom_order_only_product_is_saved(self):
        response = self.client.post(self.url, self._data())

        self.assertRedirects(response, reverse('seller_products'), fetch_redirect_response=False)
        variant = ProductVariant.objects.get(product__title='کیک تولد سفارشی', is_default=True)
        self.assertTrue(variant.accepts_preorders)
        self.assertFalse(variant.has_stock)
        self.assertEqual((variant.preparation_days, variant.daily_preorder_capacity), (3, 2))

    def test_missing_capacity_error_is_shown_at_its_field(self):
        response = self.client.post(self.url, self._data(daily_preorder_capacity=''))

        self.assertEqual(response.status_code, 200)
        self.assertRegex(
            response.content.decode(),
            r'data-error="daily_preorder_capacity"\s+class="(?![^"]*hidden)[^"]*">'
            r'ظرفیت تولید روزانه را وارد کنید',
        )
        self.assertContains(response, 'id="variant-form-errors"')
        self.assertFalse(Product.objects.filter(title='کیک تولد سفارشی').exists())
