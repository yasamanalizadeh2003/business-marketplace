"""تست‌های مرحله ۱۴: محصولات بر اساس فروشگاه در پنل مدیریت، و جست‌وجو با همان نامی که روی صفحه دیده می‌شود."""

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.testing import (
    default_variant,
    make_category,
    make_platform_setting,
    make_product,
    make_seller,
    make_shipping_method,
    make_user,
    place_order,
)
from orders.models import Order
from products.models import Product
from sellers.models import SellerProfile

W, R = Product.Status.PENDING, Product.Status.REJECTED


def make_shop(phone, name, first='', last='', status=SellerProfile.Status.APPROVED):
    seller = make_seller(phone, status=status)
    seller.shop_name = name
    seller.save()

    if first:
        seller.user.first_name, seller.user.last_name = first, last
        seller.user.save()

    return seller


class StaffBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.staff = make_user('09129990001', is_staff=True)
        cls.cakes = make_shop('09120000001', 'کیک‌های خانگی نیلو', 'نیلوفر', 'احمدی')
        cls.knits = make_shop('09120000002', 'بافتنی‌های مهتاب', 'مهتاب', 'کریمی')

    def setUp(self):
        self.client.force_login(self.staff)

    def shops(self, **params):
        page = self.client.get(reverse('staff:product_shops'), params)
        return [seller.shop_name for seller in page.context['shops']]

    def shop_page(self, seller, **params):
        return self.client.get(reverse('staff:shop_products', args=[seller.pk]), params)

    def titles(self, seller, **params):
        return {product.title for product in self.shop_page(seller, **params).context['products']}


# --------------------------------------------------
# فهرست فروشگاه‌ها
# --------------------------------------------------

class ShopListTests(StaffBase):

    def test_every_shop_shows_its_numbers_and_opens_its_products(self):
        make_product(self.cakes, 'کیک یزدی')
        make_product(self.cakes, 'کیک هویج', status=W)
        gone = make_product(self.cakes, 'کیک قدیمی', status=W)
        gone.is_deleted = True
        gone.save()

        page = self.client.get(reverse('staff:product_shops'))
        cakes, knits = page.context['shops']

        self.assertEqual((cakes.pk, cakes.products_count, cakes.pending_count), (self.cakes.pk, 2, 1))
        self.assertEqual((knits.pk, knits.products_count, knits.pending_count), (self.knits.pk, 0, 0))
        self.assertContains(page, '۲ محصول')
        self.assertContains(page, '۱ در انتظار بررسی')
        self.assertContains(page, 'هنوز محصولی ندارد', count=1)
        self.assertContains(page, 'فروشگاه کیک‌های خانگی نیلو')
        self.assertContains(page, 'نیلوفر احمدی')

        for seller in (self.cakes, self.knits):
            self.assertContains(page, f'href="{reverse("staff:shop_products", args=[seller.pk])}"', count=1)

    def test_shops_with_waiting_products_come_first(self):
        clay = make_shop('09120000003', 'سفال آبی')
        make_product(self.cakes, 'کیک یزدی')
        make_product(self.cakes, 'کیک هویج')
        make_product(self.knits, 'شال')
        make_product(clay, 'گلدان', status=W)

        self.assertEqual(self.shops(), ['سفال آبی', 'کیک‌های خانگی نیلو', 'بافتنی‌های مهتاب'])

    def test_which_shops_are_listed(self):
        Status = SellerProfile.Status
        make_shop('09120000003', 'درخواست تازه', status=Status.PENDING)
        closed = make_shop('09120000004', 'زیورآلات ترمه', status=Status.DEACTIVATED)
        make_product(closed, 'گردنبند')
        deleted = make_shop('09120000005', 'حذف‌شده')
        make_product(deleted, 'چیزی')
        deleted.is_deleted = True
        deleted.save()

        # بی‌محصول‌ها فقط اگر تأییدشده باشند؛ غیرفعال‌ها تا وقتی محصول دارند
        self.assertEqual(set(self.shops()), {'کیک‌های خانگی نیلو', 'بافتنی‌های مهتاب', 'زیورآلات ترمه'})
        self.assertContains(self.client.get(reverse('staff:product_shops')), 'غیرفعال شده')

    def test_search_finds_what_is_written_on_the_card(self):
        for query in (
            'نیلو', 'کیک‌های خانگی نیلو', 'فروشگاه کیک‌های خانگی نیلو', 'كيك هاي خانگي', 'نیلوفر احمدی',
            'احمدی نیلوفر', '09120000001', '۰۹۱۲۰۰۰۰۰۰۱',
        ):
            with self.subTest(q=query):
                self.assertEqual(self.shops(q=query), ['کیک‌های خانگی نیلو'])

        self.assertEqual(self.shops(q='نیلوفر کریمی'), [])
        self.assertEqual(len(self.shops(q='فروشگاه')), 2)
        self.assertContains(self.client.get(reverse('staff:product_shops'), {'q': 'xyz'}), 'فروشگاهی با این مشخصات پیدا نشد.')

    def test_pages_keep_the_search(self):
        for number in range(25):
            make_shop(f'091211{number:05d}', f'صنایع دستی {number}')

        first = self.client.get(reverse('staff:product_shops'), {'q': 'صنایع'})
        self.assertEqual(len(first.context['shops']), 24)
        self.assertIn('q=', first.context['keep_query'])
        self.assertEqual(len(self.shops(q='صنایع', page=2)), 1)

    def test_number_of_queries_does_not_grow_with_shops(self):
        make_product(self.cakes, 'کیک یزدی')
        url = reverse('staff:product_shops')
        self.client.get(url)

        with CaptureQueriesContext(connection) as few:
            self.client.get(url)

        for number in range(6):
            make_product(make_shop(f'091211{number:05d}', f'فروشگاه {number}'), 'محصول', status=W)

        with self.assertNumQueries(len(few)):
            self.client.get(url)


# --------------------------------------------------
# محصولات یک فروشگاه
# --------------------------------------------------

class ShopProductsTests(StaffBase):

    def test_only_the_products_of_this_shop(self):
        make_product(self.cakes, 'کیک یزدی')
        make_product(self.cakes, 'کیک هویج', status=W)
        make_product(self.cakes, 'کلوچه', status=R)
        make_product(self.knits, 'شال')
        make_product(self.knits, 'کلاه', status=W)

        page = self.shop_page(self.cakes)
        self.assertEqual(page.context['status'], 'all')
        self.assertEqual({p.title for p in page.context['products']}, {'کیک یزدی', 'کیک هویج', 'کلوچه'})
        self.assertEqual(
            [(tab['key'], tab['count']) for tab in page.context['tabs']],
            [('all', 3), ('PENDING', 1), ('APPROVED', 1), ('REJECTED', 1), ('INACTIVE', 0)],
        )
        self.assertContains(page, 'محصولات فروشگاه کیک‌های خانگی نیلو')
        self.assertContains(page, 'نیلوفر احمدی')
        self.assertNotContains(page, 'فروشگاه بافتنی‌های مهتاب')
        # ستون فروشگاه در فهرست خود فروشگاه لازم نیست
        self.assertNotContains(page, '<th class="px-4 py-3 font-bold">فروشگاه</th>')

    def test_tabs_and_search_stay_inside_the_shop(self):
        make_product(self.cakes, 'کیک یزدی')
        make_product(self.cakes, 'کیک هویج', status=W)
        make_product(self.cakes, 'مربای ۵۰۰ گرمی')
        make_product(self.knits, 'کیک پشمی', status=W)

        self.assertEqual(self.titles(self.cakes, status='PENDING'), {'کیک هویج'})
        self.assertEqual(self.titles(self.cakes, q='کیک'), {'کیک یزدی', 'کیک هویج'})
        self.assertEqual(self.titles(self.cakes, q='کیک', status='PENDING'), {'کیک هویج'})
        self.assertEqual(self.titles(self.cakes, q='500'), {'مربای ۵۰۰ گرمی'})
        # «نیلو» در نام فروشگاه است، نه در نام محصول
        self.assertEqual(self.titles(self.cakes, q='نیلو'), set())
        self.assertContains(self.shop_page(self.cakes, q='نیلو'), 'محصولی در این بخش نیست.')

        page = self.shop_page(self.cakes, q='کیک')
        waiting = next(tab for tab in page.context['tabs'] if tab['key'] == 'PENDING')
        self.assertContains(page, f'href="?{waiting["query"].replace("&", "&amp;")}"')
        self.assertIn('q=', waiting['query'])

    def test_long_lists_have_pages(self):
        for number in range(21):
            make_product(self.cakes, f'کیک {number}')

        self.assertEqual(len(self.titles(self.cakes)), 20)
        self.assertEqual(len(self.titles(self.cakes, page=2)), 1)

    def test_adding_a_product_starts_with_this_shop_and_returns_to_it(self):
        shop_url = reverse('staff:shop_products', args=[self.cakes.pk])
        add_url = f'{reverse("staff:product_create")}?seller={self.cakes.pk}'
        self.assertContains(self.shop_page(self.cakes), f'href="{add_url}"')

        form = self.client.get(add_url)
        self.assertContains(form, f'<option value="{self.cakes.pk}" selected>')
        self.assertEqual(form.context['cancel_url'], shop_url)

        # بدون فروشگاه، یا با شماره‌ی نادرست، مثل قبل به همه‌ی محصولات برمی‌گردد
        for query in ('', '?seller=', '?seller=abc', '?seller=999999', '?seller=²', '?seller=99999999999999999999999'):
            with self.subTest(query=query):
                form = self.client.get(reverse('staff:product_create') + query)
                self.assertEqual(form.context['cancel_url'], reverse('staff:products'))

    def test_shop_without_products(self):
        page = self.shop_page(self.knits)
        self.assertContains(page, 'این فروشگاه هنوز محصولی ندارد.')
        self.assertNotContains(page, 'type="search" name="q" value="" placeholder="نام محصول')
        self.assertContains(page, 'افزودن محصول برای این فروشگاه')

    def test_inactive_shop_is_explained(self):
        closed = make_shop('09120000004', 'زیورآلات ترمه', status=SellerProfile.Status.DEACTIVATED)
        make_product(closed, 'گردنبند')

        page = self.shop_page(closed)
        self.assertContains(page, 'محصولاتش به خریداران نمایش داده نمی‌شوند')
        self.assertContains(page, 'گردنبند')
        self.assertNotContains(page, 'افزودن محصول برای این فروشگاه')
        self.assertNotContains(self.shop_page(self.cakes), 'محصولاتش به خریداران نمایش داده نمی‌شوند')

    def test_unknown_or_deleted_shop_is_404(self):
        self.knits.is_deleted = True
        self.knits.save()

        for pk in (self.knits.pk, 999999):
            self.assertEqual(self.client.get(reverse('staff:shop_products', args=[pk])).status_code, 404)

    def test_only_staff_can_open_the_pages(self):
        urls = [reverse('staff:product_shops'), reverse('staff:shop_products', args=[self.cakes.pk])]

        self.client.force_login(self.cakes.user)
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 403)

        self.client.logout()
        for url in urls:
            self.assertIn(reverse('users:login'), self.client.get(url)['Location'])


class LinksTests(StaffBase):

    def test_other_staff_pages_lead_to_the_shop_products(self):
        product = make_product(self.cakes, 'کیک یزدی')
        link = f'href="{reverse("staff:shop_products", args=[self.cakes.pk])}"'

        for url in (
            reverse('staff:products') + '?status=all',
            reverse('staff:sellers') + '?status=all',
            reverse('staff:seller_detail', args=[self.cakes.pk]),
            reverse('staff:product_detail', args=[product.pk]),
        ):
            with self.subTest(url=url):
                self.assertContains(self.client.get(url), link, count=1)

        self.assertContains(
            self.client.get(reverse('staff:product_detail', args=[product.pk])), f'href="{reverse("staff:products")}"',
        )

    def test_both_views_link_to_each_other_and_keep_the_menu(self):
        for name, args in (('products', []), ('product_shops', []), ('shop_products', [self.cakes.pk])):
            with self.subTest(page=name):
                html = self.client.get(reverse(f'staff:{name}', args=args)).content.decode()
                menu = html[html.index('id="panel-menu"'):html.index('</aside>')]
                active = [part for part in menu.split('<a ')[1:] if 'bg-primary text-white shadow-md' in part.split('>')[0]]
                self.assertEqual(len(active), 1)
                self.assertIn('محصولات', active[0])
                self.assertIn(f'href="{reverse("staff:product_shops")}"', html)
                # منوی بالای سایت در پنل مدیریت روی «محصولات» نمی‌ماند
                self.assertNotIn('border-primary text-primary"', html[:html.index('id="panel-menu"')])


# --------------------------------------------------
# جست‌وجو با چیزی که روی صفحه نوشته شده
# --------------------------------------------------

class SearchAsDisplayedTests(StaffBase):

    def count(self, name, key, **params):
        page = self.client.get(reverse(f'staff:{name}'), {'status': 'all', **params})
        return page.context[key].paginator.count

    def test_site_search_by_shop_accepts_the_displayed_name(self):
        make_shipping_method(self.cakes)
        make_product(self.cakes, 'کیک یزدی', stock_quantity=3)

        for query in ('کیک‌های خانگی نیلو', 'فروشگاه کیک‌های خانگی نیلو', 'نیلو'):
            with self.subTest(q=query):
                page = self.client.get(reverse('home'), {'by': 'seller', 'q': query})
                self.assertContains(page, 'کیک یزدی')

        page = self.client.get(reverse('home'), {'by': 'seller', 'q': 'فروشگاه مهتاب'})
        self.assertNotContains(page, 'کیک یزدی')

    def test_site_search_finds_persian_and_latin_digits(self):
        make_shipping_method(self.cakes)
        make_product(self.cakes, 'کیک ۲ طبقه', stock_quantity=3)
        make_product(self.cakes, 'شمع 12 تایی', stock_quantity=3)

        for query, title in (
            ('کیک ۲ طبقه', 'کیک ۲ طبقه'), ('کیک 2 طبقه', 'کیک ۲ طبقه'),
            ('شمع ۱۲ تایی', 'شمع 12 تایی'), ('شمع 12', 'شمع 12 تایی'),
        ):
            with self.subTest(q=query):
                products = self.client.get(reverse('home'), {'q': query}).context['products']
                self.assertEqual([product.title for product in products], [title])

    def test_staff_lists(self):
        make_product(self.cakes, 'کیک یزدی', status=W)
        make_product(self.knits, 'شال')

        self.assertEqual(self.count('products', 'products', q='فروشگاه کیک‌های خانگی نیلو'), 1)
        self.assertEqual(self.count('products', 'products', q='کیک یزدی نیلو'), 1)
        self.assertEqual(self.count('products', 'products', q='شال نیلو'), 0)
        self.assertEqual(self.count('sellers', 'sellers', q='نیلوفر احمدی'), 1)
        self.assertEqual(self.count('sellers', 'sellers', q=self.cakes.national_code), 1)
        self.assertEqual(self.count('users', 'users', q='مهتاب کریمی'), 1)
        self.assertEqual(self.count('users', 'users', q='۰۹۱۲۰۰۰۰۰۰۲'), 1)
        self.assertEqual(self.count('users', 'users', q='فروشگاه'), 0)

    def test_order_search(self):
        make_platform_setting(10)
        buyer = make_user('09127770001', first_name='سارا', last_name='محمدی')
        first = place_order(buyer, default_variant(make_product(self.cakes, 'کیک یزدی', stock_quantity=5)))
        second = place_order(
            make_user('09127770002', first_name='سارا', last_name='رضایی'),
            default_variant(make_product(self.knits, 'شال', stock_quantity=5)),
        )

        def found(query):
            page = self.client.get(reverse('staff:orders'), {'q': query})
            return [order.pk for order in page.context['orders']]

        self.assertEqual(found('سارا محمدی'), [first.pk])
        self.assertEqual(found('فروشگاه بافتنی‌های مهتاب'), [second.pk])
        self.assertEqual(set(found('سارا')), {first.pk, second.pk})
        self.assertEqual(found('99999999999999999999999'), [])

        # شماره‌ای که در هیچ موبایلی نیست، تا فقط با شماره‌ی خود سفارش پیدا شود
        numbered = Order.objects.create(
            pk=845613, user=buyer, address_title='خانه', province_name='تهران', city_name='تهران',
            address_text='خیابان آزادی', total_price=1000,
        )
        for query in ('#845613', '845613', '۸۴۵۶۱۳'):
            self.assertEqual(found(query), [numbered.pk])

        self.assertEqual(found('سارا مهتاب'), [second.pk])

        page = self.client.get(reverse('staff:orders'), {'q': 'سارا مهتاب'})
        self.assertEqual(page.context['orders'][0].sellers_count, 1)

    def test_category_is_searched_too(self):
        product = make_product(self.cakes, 'کیک یزدی')
        product.category = make_category('سوغات')
        product.save()
        self.assertEqual(self.titles(self.cakes, q='سوغات'), {'کیک یزدی'})
