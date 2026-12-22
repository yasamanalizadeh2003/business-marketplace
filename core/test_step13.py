"""تست‌های مرحله ۱۳: منوی کشویی پنل‌ها، حذف کادر زرشکی پنل مدیریت، و آمار سفارش‌ها."""

from datetime import date, datetime, time, timedelta

from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from cart.models import Cart
from core.templatetags.shop_tags import fa_count
from core.testing import (
    add_cart_item,
    default_variant,
    make_address,
    make_platform_setting,
    make_product,
    make_seller,
    make_shipping_method,
    make_user,
    pay_order,
    place_order,
    ship,
)
from custom_orders.models import CustomOrderRequest
from disputes.models import Dispute
from disputes.services import open_request, resolve_dispute
from orders.models import Order, SellerOrder
from orders.services import cancel_unpaid_order, create_order, release_expired_orders
from orders.workflow import SELLER, change_seller_order_status
from sellers.agreement import accept_agreement
from sellers.models import SellerProfile
from staff_panel.order_stats import (
    RANGES,
    STATE_GROUPS,
    STATE_LABELS,
    _axis,
    _buckets,
    _share,
    order_stats,
    range_start,
    with_state,
)

O = Order.Status
P = Order.PaymentStatus
S = SellerOrder.Status

CRIMSON_BOX = 'bg-gradient-to-l from-primary to-primary-dark'


# --------------------------------------------------
# منوی کشویی و سربرگ پنل‌ها
# --------------------------------------------------

class PanelMenuTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.staff = make_user('09129990001', is_staff=True)
        cls.seller = make_seller()
        accept_agreement(cls.seller)
        cls.buyer = make_user('09127770001')

    def open(self, user, url, cookie=None):
        client = Client()
        client.force_login(user)

        if cookie is not None:
            client.cookies['cs_panel_menu'] = cookie

        return client.get(url)

    def panels(self):
        return (
            (self.staff, reverse('staff:dashboard')),
            (self.seller.user, reverse('seller_dashboard')),
            (self.buyer, reverse('users:dashboard')),
        )

    def test_every_panel_has_a_sliding_menu(self):
        for user, url in self.panels():
            with self.subTest(url=url):
                page = self.open(user, url)

                self.assertContains(page, 'id="panel-menu"', count=1)
                self.assertContains(page, 'data-panel-toggle', count=1)
                self.assertContains(page, 'aria-expanded="true"')
                self.assertContains(page, 'core/panel_menu.js')
                self.assertNotContains(page, 'data-menu="closed"')

    def test_closed_menu_stays_closed_on_the_next_page(self):
        for user, url in self.panels():
            with self.subTest(url=url):
                page = self.open(user, url, cookie='closed')
                self.assertContains(page, 'data-menu="closed"', count=1)
                self.assertContains(page, 'aria-expanded="false"')

                for other in ('open', 'x" onclick="1'):
                    self.assertNotContains(self.open(user, url, cookie=other), 'data-menu="closed"')

    def test_dot_on_the_button_when_something_waits(self):
        url = reverse('staff:dashboard')
        self.assertNotContains(self.open(self.staff, url), 'cs-panel-dot')

        make_seller('09120000002', status=SellerProfile.Status.PENDING)
        self.assertContains(self.open(self.staff, url), 'cs-panel-dot')

    def test_staff_pages_have_a_plain_title_instead_of_the_crimson_box(self):
        product = make_product(self.seller)
        order = Order.objects.create(
            user=self.buyer, address_title='خانه', province_name='تهران', city_name='تهران',
            address_text='خیابان آزادی', total_price=1000,
        )
        # «افزودن محصول» همان فرم سه‌قدمی فروشنده است و منوی کناری ندارد
        urls = [reverse(f'staff:{name}') for name in (
            'dashboard', 'sellers', 'seller_create', 'products', 'catalog', 'orders', 'order_stats',
            'order_create', 'disputes', 'refunds', 'bank_accounts', 'payouts', 'reviews', 'users', 'settings',
        )]
        urls += [
            reverse('staff:seller_detail', args=[self.seller.pk]),
            reverse('staff:product_detail', args=[product.pk]),
            reverse('staff:order_detail', args=[order.pk]),
            reverse('staff:user_detail', args=[self.buyer.pk]),
        ]

        for url in urls:
            with self.subTest(url=url):
                page = self.open(self.staff, url)
                self.assertNotContains(page, CRIMSON_BOX)
                self.assertContains(page, '<h1', count=1)
                self.assertContains(page, 'data-panel-toggle', count=1)

    def test_seller_and_buyer_panels_keep_their_box(self):
        for user, url in self.panels()[1:]:
            with self.subTest(url=url):
                self.assertContains(self.open(user, url), CRIMSON_BOX, count=1)


# --------------------------------------------------
# وضعیت یکتای هر سفارش، در مسیر واقعی خرید
# --------------------------------------------------

@override_settings(DEBUG=True, PAYMENT_GATEWAY='fake')
class OrderStateTests(TestCase):

    def setUp(self):
        make_platform_setting(10)
        self.staff = make_user('09129990001', is_staff=True)
        self.buyer = make_user('09127770001')
        self.seller = make_seller()
        self.variant = default_variant(make_product(self.seller, stock_quantity=20))

    def state(self, order):
        return with_state(Order.objects.filter(pk=order.pk)).get().state

    def move(self, seller_order, status, note=''):
        change_seller_order_status(
            seller_order_id=seller_order.pk, to_status=status, actor=seller_order.seller.user, role=SELLER, note=note,
        )

    def paid(self):
        order = place_order(self.buyer, self.variant)
        pay_order(order)
        return order

    def test_every_stage_until_shipping(self):
        order = place_order(self.buyer, self.variant)
        self.assertEqual(self.state(order), 'awaiting_payment')

        pay_order(order)
        self.assertEqual(self.state(order), 'new')

        for status, state in (
            (S.ACCEPTED, 'accepted'), (S.PROCESSING, 'processing'), (S.READY, 'ready'), (S.SHIPPED, 'shipped'),
        ):
            self.move(order.seller_orders.get(), status)
            self.assertEqual(self.state(order), state)

    def test_closed_orders_keep_their_reason(self):
        rejected = self.paid()
        self.move(rejected.seller_orders.get(), S.REJECTED, 'مواد اولیه تمام شده است')
        self.assertEqual(self.state(rejected), 'rejected')

        cancelled = place_order(self.buyer, self.variant)
        cancel_unpaid_order(order_id=cancelled.pk, user=self.buyer)
        self.assertEqual(self.state(cancelled), 'cancelled')

        expired = place_order(self.buyer, self.variant)
        release_expired_orders(timezone.now() + timedelta(days=2))
        self.assertEqual(self.state(expired), 'expired')

        by_support = self.paid()
        dispute = open_request(
            user=self.buyer, seller_order_id=by_support.seller_orders.get().pk,
            reason=Dispute.Reason.NOT_DELIVERED, description='چند روز است از سفارش خبری نیست.',
        )
        resolve_dispute(dispute_id=dispute.pk, staff=self.staff, resolution='سفارش لغو شد.', cancel_order=True)
        self.assertEqual(self.state(by_support), 'cancelled')

        stats = order_stats('all')
        self.assertEqual(stats['total'], 4)
        self.assertEqual(
            {item['key']: item['count'] for item in stats['states'] if item['count']},
            {'rejected': 1, 'cancelled': 2, 'expired': 1},
        )

    def test_order_from_two_shops_counts_once_at_the_slower_shop(self):
        other = make_seller('09120000002')
        variants = (self.variant, default_variant(make_product(other, 'مربا', stock_quantity=20)))

        def two_shop_order():
            Cart.objects.filter(user=self.buyer).delete()
            for variant in variants:
                add_cart_item(self.buyer, variant)

            address = self.buyer.customer_profile.addresses.first() if hasattr(self.buyer, 'customer_profile') else None
            order = create_order(
                self.buyer,
                (address or make_address(self.buyer)).pk,
                {seller.pk: make_shipping_method(seller).pk for seller in (self.seller, other)},
            )
            pay_order(order)
            return order, order.seller_orders.get(seller=self.seller), order.seller_orders.get(seller=other)

        order, fast, slow = two_shop_order()
        ship(fast)
        self.assertEqual(self.state(order), 'new')
        self.move(slow, S.ACCEPTED)
        self.assertEqual(self.state(order), 'accepted')
        ship(slow)
        self.assertEqual(self.state(order), 'shipped')

        # یکی رد کرده و دیگری فرستاده: چیزی به دست خریدار رسیده، پس «ارسال شده» است
        order, fast, slow = two_shop_order()
        self.move(slow, S.REJECTED, 'موجود نیست')
        self.assertEqual(self.state(order), 'new')
        ship(fast)
        self.assertEqual(self.state(order), 'shipped')

        self.assertEqual(order_stats('all')['total'], 2)


# --------------------------------------------------
# صفحه‌ی آمار و فهرست سفارش‌ها
# --------------------------------------------------

STORED = {
    'awaiting_payment': (O.PENDING_PAYMENT, P.UNPAID, S.PENDING_PAYMENT),
    'new': (O.PAID, P.PAID, S.PENDING),
    'accepted': (O.PAID, P.PAID, S.ACCEPTED),
    'processing': (O.PAID, P.PAID, S.PROCESSING),
    'ready': (O.PAID, P.PAID, S.READY),
    'shipped': (O.COMPLETED, P.PAID, S.SHIPPED),
    'cancelled': (O.CANCELLED, P.UNPAID, S.CANCELLED),
    'rejected': (O.CANCELLED, P.REFUNDED, S.REJECTED),
    'expired': (O.EXPIRED, P.UNPAID, S.CANCELLED),
}


class OrderStatsPageTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.staff = make_user('09129990001', is_staff=True)
        cls.buyer = make_user('09127770001')
        cls.seller = make_seller()

    def setUp(self):
        self.client.force_login(self.staff)

    def add(self, state, days_ago=0, moment=None):
        status, payment, seller_status = STORED[state]
        order = Order.objects.create(
            user=self.buyer, status=status, payment_status=payment, address_title='خانه', province_name='تهران',
            city_name='تهران', address_text='خیابان آزادی', total_price=100000,
        )
        SellerOrder.objects.create(
            order=order, seller=self.seller, shop_name=self.seller.shop_name,
            contact_phone=self.seller.contact_phone, status=seller_status, total_price=100000,
        )
        Order.objects.filter(pk=order.pk).update(created_at=moment or timezone.now() - timedelta(days=days_ago))
        return order

    def page(self, **params):
        return self.client.get(reverse('staff:order_stats'), params)

    def listed(self, **params):
        return self.client.get(reverse('staff:orders'), params)

    def fill(self):
        """۲۱ سفارش در همه‌ی وضعیت‌ها؛ ۹ تا امروز، ۹ تا ۲۰ روز پیش و ۳ تا ۲۰۰ روز پیش."""

        for days_ago in (0, 20):
            for state in STORED:
                self.add(state, days_ago)

        for state in ('shipped', 'shipped', 'cancelled'):
            self.add(state, 200)

    def test_all_numbers_add_up(self):
        self.fill()

        for key, total in (('all', 21), ('7', 9), ('30', 18), ('90', 18), ('year', 21)):
            with self.subTest(range=key):
                stats = order_stats(key)
                columns = stats['trend']['columns']

                self.assertEqual(stats['total'], total)
                self.assertEqual(stats['today'], 9)
                self.assertEqual(sum(item['count'] for item in stats['states']), total)
                self.assertEqual(sum(group['count'] for group in stats['groups']), total)
                self.assertEqual(sum(column['total'] for column in columns), total)

                for group in stats['groups']:
                    in_columns = sum(
                        part['count'] for column in columns for part in column['parts'] if part['key'] == group['key']
                    )
                    self.assertEqual(in_columns, group['count'])

    def test_every_number_opens_a_list_of_the_same_size(self):
        self.fill()

        for key in ('all', '30'):
            stats = order_stats(key)
            page = self.page(range=key)

            for item in stats['states']:
                with self.subTest(range=key, state=item['key']):
                    query = f'?state={item["key"]}' + ('' if key == 'all' else f'&amp;range={key}')
                    self.assertContains(page, f'href="{reverse("staff:orders")}{query}"', count=2)

                    listed = self.listed(state=item['key'], **({} if key == 'all' else {'range': key}))
                    self.assertEqual(listed.context['orders'].paginator.count, item['count'])
                    self.assertGreater(item['count'], 0)

                    for order in listed.context['orders']:
                        self.assertEqual(order.state, item['key'])

    def test_page_shows_every_state_and_both_charts(self):
        self.fill()
        page = self.page()

        for label in STATE_LABELS.values():
            self.assertContains(page, label)

        self.assertContains(page, 'data-chart="columns"', count=1)
        self.assertContains(page, 'data-chart="bars"', count=1)
        self.assertContains(page, 'core/chart_tips.js')
        self.assertContains(page, '۲۱')
        # عددها با قالب درست در CSS می‌نشینند، نه با ممیز فارسی
        self.assertNotRegex(page.content.decode(), r'(height|bottom|--size): [^;"%]*[٫,۰-۹]')

    def test_days_start_at_midnight_in_tehran(self):
        today = timezone.localdate()

        def at(day, clock):
            return timezone.make_aware(datetime.combine(day, clock))

        self.add('shipped', moment=at(today - timedelta(days=6), time(0, 0)))
        self.add('shipped', moment=at(today - timedelta(days=7), time(23, 59, 59)))
        self.add('shipped', moment=at(today, time(0, 0)))

        stats = order_stats('7')
        self.assertEqual(stats['total'], 2)
        self.assertEqual(stats['today'], 1)
        self.assertEqual(stats['trend']['columns'][0]['total'], 1)
        self.assertEqual(stats['trend']['columns'][-1]['total'], 1)
        self.assertEqual(order_stats('30')['total'], 3)

    def test_empty_shop_has_no_charts(self):
        page = self.page()
        self.assertContains(page, 'هنوز سفارشی ثبت نشده است.')
        self.assertNotContains(page, 'data-chart')

        self.add('shipped', 60)
        page = self.page(range='7')
        self.assertContains(page, 'در ۷ روز اخیر سفارشی ثبت نشده است.')
        self.assertNotContains(page, 'data-chart')
        self.assertContains(self.page(), 'data-chart="columns"')

    def test_new_shop_chart_has_at_least_a_week(self):
        self.add('new')
        trend = order_stats('all')['trend']
        self.assertEqual(len(trend['columns']), 7)
        self.assertEqual(trend['unit'], 'روز')

    def test_unknown_filters_are_ignored(self):
        self.add('shipped', 60)

        self.assertEqual(self.page(range='x').context['range_key'], 'all')
        listed = self.listed(state='x', range='-1')
        self.assertEqual(listed.context['state'], '')
        self.assertEqual(listed.context['range_key'], 'all')
        self.assertEqual(listed.context['status'], 'PAID')

    def test_list_filters_and_payment_tabs_work_together(self):
        self.fill()

        self.assertEqual(self.listed().context['status'], 'PAID')
        page = self.listed(state='expired', range='30')
        self.assertEqual(page.context['status'], 'all')
        self.assertContains(page, '<option value="expired" selected>')
        self.assertContains(page, '<option value="30" selected>')

        unpaid = next(tab for tab in page.context['tabs'] if tab['key'] == 'UNPAID')
        self.assertEqual(unpaid['count'], 2)
        self.assertIn('state=expired', unpaid['query'])
        self.assertIn('range=30', unpaid['query'])

        self.assertEqual(self.listed(state='expired', status='PAID').context['orders'].paginator.count, 0)
        # جست‌وجو در همه‌ی زبانه‌هاست، پس سفارش پرداخت‌نشده هم پیدا می‌شود
        waiting = Order.objects.filter(status=O.PENDING_PAYMENT).first()
        found = self.listed(q=str(waiting.pk))
        self.assertIn(waiting, list(found.context['orders']))

    def test_pages_of_a_filtered_list_keep_the_filter(self):
        for _ in range(21):
            self.add('expired')

        page = self.listed(state='expired', range='7')
        self.assertContains(page, 'state=expired')
        self.assertIn('range=7', page.context['keep_query'])
        second = self.listed(state='expired', range='7', page=2)
        self.assertEqual(len(second.context['orders']), 1)

    def test_custom_requests_are_counted_apart(self):
        self.add('new')
        self.assertNotContains(self.page(), 'درخواست‌های سفارش اختصاصی:')

        product = make_product(self.seller, 'کیک تولد', variant={
            'accepts_preorders': True, 'preorder_pricing_type': 'NEGOTIABLE', 'preparation_days': 2,
            'daily_preorder_capacity': 3,
        })
        shipping = make_shipping_method(self.seller)

        for status in (CustomOrderRequest.Status.PENDING, CustomOrderRequest.Status.EXPIRED):
            CustomOrderRequest.objects.create(
                buyer=self.buyer, seller=self.seller, product=product, variant=default_variant(product),
                product_title=product.title, quantity=1, unit='PIECE', pricing_type='NEGOTIABLE',
                description='کیک دو طبقه با طرح گل', requested_delivery_date=timezone.localdate() + timedelta(days=5),
                address_title='خانه', province_name='تهران', city_name='تهران', address_text='خیابان آزادی',
                postal_code='1234567890', shipping_method=shipping, shipping_method_name='پیک', shipping_cost=30000,
                status=status, seller_deadline=timezone.now() + timedelta(hours=20),
            )

        stats = order_stats('all')
        self.assertEqual(stats['total'], 1)
        self.assertEqual(stats['custom_requests']['total'], 2)
        self.assertEqual(
            [row['count'] for row in stats['custom_requests']['rows']],
            [1, 0, 0, 0, 0, 1],
        )
        self.assertContains(self.page(), 'درخواست‌های سفارش اختصاصی: ۲')

    def test_only_staff_can_open_it(self):
        url = reverse('staff:order_stats')

        for user in (self.buyer, self.seller.user):
            self.client.force_login(user)
            self.assertEqual(self.client.get(url).status_code, 403)

        self.client.logout()
        self.assertIn(reverse('users:login'), self.client.get(url)['Location'])

    def test_number_of_queries_does_not_grow_with_orders(self):
        self.add('new')
        self.page()

        with self.assertNumQueries(FuzzyInt(1, 14)) as few:
            self.page()

        self.fill()

        with self.assertNumQueries(len(few.captured_queries)):
            self.page()

    def test_menu_and_dashboard_lead_to_the_page(self):
        url = reverse('staff:order_stats')
        self.assertContains(self.client.get(reverse('staff:dashboard')), f'href="{url}"', count=2)

        page = self.page().content.decode()
        active = [part.split('</a>')[0] for part in page.split('<a ') if 'bg-primary text-white shadow-md' in part]
        self.assertTrue(any('آمار سفارش‌ها' in link for link in active))
        self.assertFalse(any(f'href="{reverse("staff:orders")}"' in link for link in active))


class FuzzyInt(int):
    """عددی که با هر مقدار بین دو حد برابر است (برای assertNumQueries)."""

    def __new__(cls, low, high):
        value = super().__new__(cls, high)
        value.low = low
        value.high = high
        return value

    def __eq__(self, other):
        return self.low <= other <= self.high

    __hash__ = int.__hash__


# --------------------------------------------------
# محاسبه‌های نمودار
# --------------------------------------------------

class ChartMathTests(SimpleTestCase):

    TODAY = date(2026, 12, 22)  # سه‌شنبه ۱ دی ۱۴۰۵

    def test_ranges(self):
        self.assertIsNone(range_start('all', self.TODAY))
        self.assertEqual(range_start('7', self.TODAY), date(2026, 12, 16))
        self.assertEqual(range_start('30', self.TODAY), date(2026, 11, 23))
        # ۱۲ ماه شمسی با ماه جاری: از ۱ بهمن ۱۴۰۴
        self.assertEqual(range_start('year', self.TODAY), date(2026, 1, 21))

    def test_columns_cover_the_range_without_gaps(self):
        for key, _ in RANGES[1:]:
            first = range_start(key, self.TODAY)
            _, columns = _buckets(first, self.TODAY)

            with self.subTest(range=key):
                self.assertEqual(columns[0]['first'], first)
                self.assertEqual(columns[-1]['last'], self.TODAY)

                for before, after in zip(columns, columns[1:]):
                    self.assertEqual(after['first'], before['last'] + timedelta(days=1))

    def test_column_size_follows_the_range(self):
        unit, days = _buckets(range_start('30', self.TODAY), self.TODAY)
        self.assertEqual((unit, len(days)), ('day', 30))
        self.assertEqual(days[-1]['names'], ('امروز', 'سه‌شنبه ۱ دی ۱۴۰۵'))

        unit, weeks = _buckets(range_start('90', self.TODAY), self.TODAY)
        self.assertEqual(unit, 'week')
        self.assertTrue(all(week['first'].weekday() == 5 for week in weeks[1:]))  # شنبه
        self.assertEqual(weeks[-1]['names'], ('۲۸ آذر', '۲۸ آذر تا ۱ دی ۱۴۰۵'))
        self.assertEqual(weeks[-2]['names'], ('۲۱ آذر', '۲۱ تا ۲۷ آذر ۱۴۰۵'))

        unit, months = _buckets(range_start('year', self.TODAY), self.TODAY)
        self.assertEqual((unit, len(months)), ('month', 12))
        self.assertEqual(months[0]['names'], ('بهمن', 'بهمن ۱۴۰۴'))
        self.assertEqual(months[-1]['names'], ('دی', 'دی ۱۴۰۵ (تا امروز)'))

        unit, years = _buckets(date(2023, 5, 1), self.TODAY)
        self.assertEqual(unit, 'year')
        self.assertEqual([year['names'][0] for year in years], ['۱۴۰۲', '۱۴۰۳', '۱۴۰۴', '۱۴۰۵'])
        self.assertEqual(years[1]['first'], date(2024, 3, 20))  # نوروز ۱۴۰۳

    def test_axis_has_few_round_lines_above_the_highest_column(self):
        for highest in (0, 1, 2, 3, 4, 5, 9, 21, 27, 87, 100, 101, 999, 12345):
            lines = _axis(highest)

            with self.subTest(highest=highest):
                self.assertEqual(lines[0], 0)
                self.assertGreaterEqual(lines[-1], max(highest, 1))
                self.assertLessEqual(len(lines), 5)
                step = lines[1]
                self.assertEqual(lines, [step * index for index in range(len(lines))])
                self.assertIn(str(step).rstrip('0'), ('1', '2', '5'))

    def test_shares_and_counts_are_readable(self):
        self.assertEqual(_share(0, 0), '۰٪')
        self.assertEqual(_share(2, 3), '۶۷٪')
        self.assertEqual(_share(1, 900), 'کمتر از ۱٪')
        self.assertEqual(fa_count(1284), '۱٬۲۸۴')
        self.assertEqual(fa_count(None), '۰')

    def test_every_state_has_a_group(self):
        self.assertEqual(set(STATE_LABELS), set(STORED))
        self.assertEqual(set(STATE_GROUPS.values()), {'shipped', 'active', 'closed'})
