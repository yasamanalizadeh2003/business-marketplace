from django.test import TestCase
from django.urls import reverse

from core.testing import default_variant, make_product, make_seller, make_shipping_method
from products.models import (
    AttributeOption,
    CategoryAttribute,
    Inventory,
    ProductAttribute,
    ProductAttributeValue,
    ProductVariant,
    VariantAttributeValue,
)
from products.search import search_terms

MADE_TO_ORDER = {
    'accepts_preorders': True,
    'preorder_pricing_type': 'FIXED',
    'preorder_price': 250000,
    'preparation_days': 2,
    'daily_preorder_capacity': 4,
}


def attribute(category, name, data_type, *, is_variant=False):
    attr = ProductAttribute.objects.create(name=name, data_type=data_type)
    return CategoryAttribute.objects.create(category=category, attribute=attr, is_variant=is_variant)


def titles(response):
    return {product.title for product in response.context['products']}


class ListingBase(TestCase):

    def setUp(self):
        self.seller = make_seller()
        make_shipping_method(self.seller)

        self.bag = make_product(self.seller, 'کیف دوشی', stock_quantity=3)
        self.jam = make_product(self.seller, 'مربای انجیر', stock_quantity=5)
        self.cake = make_product(self.seller, 'کیک ساده', stock_quantity=2)
        category = self.bag.category

        material = attribute(category, 'جنس', ProductAttribute.DataType.OPTION)
        leather = AttributeOption.objects.create(category_attribute=material, value='چرم طبیعی')
        sugar_free = attribute(category, 'بدون شکر', ProductAttribute.DataType.BOOLEAN)
        weight = attribute(category, 'وزن', ProductAttribute.DataType.INTEGER)
        self.color = attribute(category, 'رنگ', ProductAttribute.DataType.TEXT, is_variant=True)

        ProductAttributeValue.objects.create(product=self.bag, category_attribute=material, option=leather)
        ProductAttributeValue.objects.create(product=self.jam, category_attribute=sugar_free, value_boolean=True)
        ProductAttributeValue.objects.create(product=self.jam, category_attribute=weight, value_integer=500)
        ProductAttributeValue.objects.create(product=self.cake, category_attribute=sugar_free, value_boolean=False)

        self.red = ProductVariant.objects.create(
            product=self.bag, title='قرمز', has_stock=True, stock_price=120000, is_default=False,
        )
        Inventory.objects.create(variant=self.red, stock_quantity=1)
        VariantAttributeValue.objects.create(variant=self.red, category_attribute=self.color, value_text='قرمز آلبالویی')

    def search(self, q):
        return self.client.get(reverse('home'), {'q': q, 'by': 'product'})


class SearchTests(ListingBase):

    def test_terms_are_normalized(self):
        self.assertEqual(search_terms('  كيف\u200cچرم ۵۰۰ کیف '), ['کیف', 'چرم', '500'])

    def test_matches_option_and_boolean_attributes(self):
        self.assertEqual(titles(self.search('چرم')), {'کیف دوشی'})
        self.assertEqual(titles(self.search('بدون شکر')), {'مربای انجیر'})

    def test_every_word_must_match_somewhere(self):
        self.assertEqual(titles(self.search('کیف چرم')), {'کیف دوشی'})
        self.assertEqual(titles(self.search('کیف شکر')), set())

    def test_numbers_and_arabic_letters(self):
        self.assertEqual(titles(self.search('۵۰۰')), {'مربای انجیر'})
        self.assertEqual(titles(self.search('كيف')), {'کیف دوشی'})

    def test_matches_active_variants_only(self):
        self.assertEqual(titles(self.search('آلبالویی')), {'کیف دوشی'})

        ProductVariant.objects.filter(pk=self.red.pk).update(is_active=False)
        self.assertEqual(titles(self.search('آلبالویی')), set())

    def test_shop_search_uses_attributes_too(self):
        response = self.client.get(self.seller.get_absolute_url(), {'q': 'چرم'})
        self.assertEqual(titles(response), {'کیف دوشی'})


class AvailabilityTests(ListingBase):

    def test_out_of_stock_products_are_hidden(self):
        Inventory.objects.filter(variant__product=self.cake).update(stock_quantity=0)

        self.assertNotIn('کیک ساده', titles(self.client.get(reverse('home'))))
        self.assertNotIn('کیک ساده', titles(self.client.get(self.seller.get_absolute_url())))
        self.assertEqual(self.client.get(self.cake.get_absolute_url()).status_code, 200)

    def test_seller_not_accepting_or_without_shipping_is_hidden(self):
        self.seller.is_accepting_orders = False
        self.seller.save(update_fields=['is_accepting_orders'])

        self.assertEqual(titles(self.client.get(reverse('home'))), set())
        shop = self.client.get(self.seller.get_absolute_url())
        self.assertContains(shop, 'فعلاً سفارش نمی‌پذیرد')

        self.seller.is_accepting_orders = True
        self.seller.save(update_fields=['is_accepting_orders'])
        self.seller.shipping_methods.update(is_active=False)
        self.assertEqual(titles(self.client.get(reverse('home'))), set())

    def test_made_to_order_products_stay_listed(self):
        make_product(self.seller, 'کیک تولد سفارشی', variant=MADE_TO_ORDER)

        home = self.client.get(reverse('home'))
        self.assertIn('کیک تولد سفارشی', titles(home))
        self.assertContains(home, 'ساخت بعد از سفارش')

    def test_card_offers_another_variant_when_default_is_sold_out(self):
        Inventory.objects.filter(variant=default_variant(self.bag)).update(stock_quantity=0)

        home = self.client.get(reverse('home'))
        card_product = next(p for p in home.context['products'] if p.pk == self.bag.pk)

        self.assertEqual(card_product.card_variant, self.red)
        self.assertContains(home, reverse('cart:add', args=[self.red.pk]))

    def test_product_page_shows_specs_and_other_variants(self):
        page = self.client.get(self.bag.get_absolute_url())

        self.assertContains(page, 'مشخصات')
        self.assertContains(page, 'چرم طبیعی')
        self.assertContains(page, 'قرمز آلبالویی')
        self.assertContains(page, reverse('cart:add', args=[self.red.pk]))

    def test_preorder_shows_todays_capacity(self):
        product = make_product(self.seller, 'شیرینی سفارشی', variant=MADE_TO_ORDER)

        page = self.client.get(product.get_absolute_url())

        self.assertContains(page, 'ظرفیت ساخت روزانه')
        self.assertEqual(page.context['preorder_today']['max'], 4)
