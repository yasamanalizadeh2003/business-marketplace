"""تست‌های مرحله ۱۵: پرداخت با واریز به کارت، تأیید رسید در پنل مدیریت و برگشت پول به کارت خریدار."""

import shutil
import tempfile
from datetime import timedelta
from io import BytesIO

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection, transaction
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.banking import group_card, group_iban, mask_card, normalize_card, validate_card
from core.models import Notification, PlatformSetting
from core.testing import (
    default_variant,
    make_address,
    make_platform_setting,
    make_png,
    make_product,
    make_seller,
    make_shipping_method,
    make_user,
    pay_order,
    place_order,
)
from custom_orders.models import CustomOrderRequest
from custom_orders.services import accept_request, submit_request
from disputes.models import Refund
from disputes.services import cancel_refund, complete_refund, set_refund_card
from orders.card_payments import (
    CLOSED,
    LATE,
    OPEN,
    REVIEWING,
    approve_receipt,
    receipt_state,
    reject_receipt,
    submit_receipt,
)
from orders.checks import payment_gateway_settings
from orders.models import CardReceipt, InventoryReservation, Order, Payment, SellerOrder
from orders.payment_services import start_payment
from orders.services import cancel_unpaid_order, release_expired_orders
from orders.workflow import SELLER, change_seller_order_status
from staff_panel.services import set_payment_method

METHOD = PlatformSetting.PaymentMethod
P = Payment.Status
O = Order.Status

# شماره‌های ساختگی: فقط رقم کنترلشان درست است
CARD = '1234567890123452'
BUYER_CARD = '4111111111111111'
IBAN = 'IR062960000000100324200001'


def picture(name='receipt.png', fmt='PNG', size=(6, 6)):
    from PIL import Image

    buffer = BytesIO()
    Image.new('RGB', size, (120, 20, 40)).save(buffer, format=fmt)
    return SimpleUploadedFile(name, buffer.getvalue())


@override_settings(DEBUG=True, PAYMENT_GATEWAY='fake')
class CardBase(TestCase):

    def setUp(self):
        self.private = tempfile.mkdtemp()
        self.override = override_settings(PRIVATE_MEDIA_ROOT=self.private)
        self.override.enable()

        self.staff = make_user('09129990001', is_staff=True, first_name='یاسمن', last_name='مدیر')
        self.buyer = make_user('09127770001', first_name='سارا', last_name='محمدی')
        self.stranger = make_user('09127770002')
        self.seller = make_seller()
        self.product = make_product(self.seller, stock_quantity=5)
        self.variant = default_variant(self.product)

        make_platform_setting()
        self.use_card()

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.private, ignore_errors=True)

    def use_card(self, **extra):
        return set_payment_method(
            by=self.staff, method=METHOD.CARD, card_number=CARD, card_owner='یاسمن علیزاده', **extra,
        )

    def use_gateway(self):
        return set_payment_method(by=self.staff, method=METHOD.GATEWAY)

    def order(self, **extra):
        return place_order(self.buyer, self.variant, **extra)

    def send(self, order, code='728164', **extra):
        data = {'payer_last4': '4410', 'image': make_png(), **extra}
        return submit_receipt(order_id=order.pk, user=order.user, tracking_code=code, **data).payment

    def expire(self, order, *, hours=1):
        Order.objects.filter(pk=order.pk).update(payment_expires_at=timezone.now() - timedelta(hours=hours))
        release_expired_orders()
        order.refresh_from_db()
        return order

    def inventory(self):
        self.variant.inventory.refresh_from_db()
        return self.variant.inventory.stock_quantity, self.variant.inventory.reserved_quantity

    def notices(self, user):
        return list(Notification.objects.filter(user=user).order_by('-id').values_list('title', 'message', 'link'))


# --------------------------------------------------
# شماره کارت
# --------------------------------------------------

class CardNumberTests(SimpleTestCase):

    def test_spaces_dashes_and_persian_digits_are_accepted(self):
        for typed in ('1234 5678 9012 3452', '1234-5678-9012-3452', '۱۲۳۴۵۶۷۸۹۰۱۲۳۴۵۲', ' ۱۲۳۴ ۵۶۷۸ ۹۰۱۲ ۳۴۵۲ '):
            self.assertEqual(normalize_card(typed), CARD)
            validate_card(typed)

    def test_mistyped_numbers_are_refused(self):
        for wrong in ('1234567890123453', '1324567890123452', '123456789012345', '12345678901234520',
                      '0000000000000000', 'abcdefghijklmnop', '', '²234567890123452'):
            with self.assertRaises(ValidationError, msg=wrong):
                validate_card(wrong)

    def test_shown_in_groups_and_masked(self):
        self.assertEqual(group_card(CARD), '1234 5678 9012 3452')
        self.assertEqual(mask_card(CARD), '123456******3452')
        self.assertEqual(mask_card(mask_card(CARD)), '123456******3452')
        self.assertEqual(mask_card(''), '')
        self.assertEqual(group_iban(IBAN), 'IR06 2960 0000 0010 0324 2000 01')


# --------------------------------------------------
# روشن و خاموش کردن از تنظیمات پنل مدیریت
# --------------------------------------------------

@override_settings(DEBUG=True, PAYMENT_GATEWAY='fake')
class PaymentMethodSettingTests(TestCase):

    def setUp(self):
        self.staff = make_user('09129990001', is_staff=True, first_name='یاسمن', last_name='مدیر')
        self.colleague = make_user('09129990002', is_staff=True)
        self.client.force_login(self.staff)
        self.url = reverse('staff:settings')
        make_platform_setting(rate=12)

    def save(self, **data):
        return self.client.post(self.url, {'section': 'payment', 'payment_method': 'CARD', **data})

    def setting(self):
        return PlatformSetting.objects.get()

    def test_gateway_is_the_default(self):
        self.assertEqual(self.setting().payment_method, METHOD.GATEWAY)
        self.assertContains(self.client.get(self.url), 'روش پرداخت خریداران')

    def test_turning_card_payment_on(self):
        response = self.save(
            card_number='۱۲۳۴ ۵۶۷۸ ۹۰۱۲ ۳۴۵۲', card_owner='  یاسمن   علیزاده ', card_bank='بانک ملی', card_iban=IBAN[2:],
        )
        self.assertRedirects(response, self.url + '#payment', fetch_redirect_response=False)

        setting = self.setting()
        self.assertEqual(setting.payment_method, METHOD.CARD)
        self.assertEqual(
            (setting.card_number, setting.card_owner, setting.card_bank, setting.card_iban),
            (CARD, 'یاسمن علیزاده', 'بانک ملی', IBAN),
        )
        self.assertEqual(setting.commission_rate, 12)
        self.assertContains(self.client.get(self.url), '1234 5678 9012 3452')

    def test_card_payment_needs_a_valid_card_and_owner(self):
        wrong = [
            ({}, 'شماره کارتی را که خریداران به آن واریز کنند بنویسید.'),
            ({'card_number': CARD}, 'نام صاحب کارت را بنویسید'),
            ({'card_number': '1234567890123453', 'card_owner': 'یاسمن'}, 'شماره کارت معتبر نیست'),
            ({'card_number': CARD, 'card_owner': 'یاسمن', 'card_iban': 'IR001'}, 'شماره شبا باید'),
        ]

        for data, message in wrong:
            with self.subTest(message=message):
                self.assertContains(self.save(**data), message, status_code=400)
                self.assertEqual(self.setting().payment_method, METHOD.GATEWAY)
                self.assertEqual(self.setting().card_number, '')

    def test_going_back_to_the_gateway_keeps_the_card(self):
        self.save(card_number=CARD, card_owner='یاسمن علیزاده')
        # مشخصات کارت در این حالت پنهان است؛ مقدار ناقصش نباید مانع برگشتن شود
        self.assertEqual(self.save(payment_method='GATEWAY', card_number='12').status_code, 302)
        self.assertEqual(self.setting().payment_method, METHOD.GATEWAY)
        self.assertEqual(self.setting().card_number, CARD)

    def test_gateway_cannot_be_chosen_when_the_site_has_none(self):
        self.save(card_number=CARD, card_owner='یاسمن علیزاده')

        for wrong in ({'PAYMENT_GATEWAY': 'none'}, {'PAYMENT_GATEWAY': 'zarinpal', 'ZARINPAL_MERCHANT_ID': ''}):
            with override_settings(**wrong):
                self.assertContains(self.save(payment_method='GATEWAY'), 'سایت هنوز درگاه پرداخت ندارد', status_code=400)
                self.assertContains(self.client.get(self.url), 'هنوز درگاهی در فایل')

        self.assertEqual(self.setting().payment_method, METHOD.CARD)

    def test_every_manager_hears_about_a_new_card(self):
        self.save(card_number=CARD, card_owner='یاسمن علیزاده')
        note = Notification.objects.get(user=self.colleague)
        self.assertIn('شماره کارت یا شبای واریز خریداران عوض شد', note.title)
        self.assertIn('یاسمن مدیر', note.message)
        self.assertIn('123456******3452', note.message)
        self.assertNotIn(CARD, note.message)

        # ذخیره‌ی دوباره‌ی همان کارت خبر تازه‌ای نیست
        self.save(card_number=CARD, card_owner='یاسمن علیزاده')
        self.assertEqual(Notification.objects.filter(user=self.colleague).count(), 1)

        self.save(card_number=BUYER_CARD, card_owner='یاسمن علیزاده')
        self.assertEqual(Notification.objects.filter(user=self.colleague).count(), 2)

    def test_commission_form_does_not_touch_the_payment_method(self):
        self.save(card_number=CARD, card_owner='یاسمن علیزاده')
        self.client.post(self.url, {'commission_rate': '7.5'})
        self.assertEqual(self.setting().payment_method, METHOD.CARD)
        self.assertEqual(float(self.setting().commission_rate), 7.5)

    def test_only_managers_can_change_it(self):
        self.client.force_login(make_user('09127770009'))
        self.assertEqual(self.save(card_number=CARD, card_owner='دزد').status_code, 403)
        self.assertEqual(self.setting().card_number, '')

    def test_without_a_commission_the_reason_is_shown(self):
        PlatformSetting.objects.all().delete()
        self.assertContains(
            self.save(card_number=CARD, card_owner='یاسمن علیزاده'), 'اول درصد کمیسیون را ذخیره کنید.', status_code=400,
        )

    def test_database_refuses_card_payment_without_a_card(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            PlatformSetting.objects.update(payment_method=METHOD.CARD)

    def test_django_admin_shows_but_does_not_change_the_card(self):
        admin = make_user('09129990003', is_staff=True, is_superuser=True)
        self.client.force_login(admin)
        self.save(card_number=CARD, card_owner='یاسمن علیزاده')
        url = reverse('admin:core_platformsetting_change', args=[self.setting().pk])
        self.assertContains(self.client.get(url), CARD)
        self.client.post(url, {'commission_rate': '9', 'card_number': BUYER_CARD, 'payment_method': 'GATEWAY'})
        self.assertEqual(self.setting().commission_rate, 9)
        self.assertEqual((self.setting().card_number, self.setting().payment_method), (CARD, METHOD.CARD))


# --------------------------------------------------
# خریدار: از تکمیل سفارش تا فرستادن رسید
# --------------------------------------------------

class BuyerCardPageTests(CardBase):

    def setUp(self):
        super().setUp()
        self.client.force_login(self.buyer)

    def page(self, order):
        return self.client.get(reverse('orders:card_payment', args=[order.pk]))

    def post(self, order, ajax=False, **data):
        data = {'tracking_code': '728164', 'payer_last4': '4410', 'image': make_png(), **data}
        headers = {'X-Requested-With': 'XMLHttpRequest'} if ajax else None
        return self.client.post(reverse('orders:card_payment', args=[order.pk]), data, headers=headers)

    def test_checkout_leads_to_the_card_page(self):
        from core.testing import add_cart_item

        address = make_address(self.buyer)
        shipping = make_shipping_method(self.seller)
        add_cart_item(self.buyer, self.variant)

        page = self.client.get(reverse('orders:checkout'))
        self.assertContains(page, 'پرداخت با واریز به کارت است')
        self.assertContains(page, 'تا ۶۰ دقیقه برای واریز')
        self.assertNotContains(page, 'درگاه پرداخت می‌روید')

        response = self.client.post(reverse('orders:checkout'), {
            'address_id': address.pk, f'shipping_method_{self.seller.pk}': shipping.pk,
        })
        order = Order.objects.get()
        self.assertRedirects(response, reverse('orders:card_payment', args=[order.pk]))
        self.assertFalse(order.payments.exists())

        minutes = (order.payment_expires_at - order.created_at).total_seconds() / 60
        self.assertAlmostEqual(minutes, 60, delta=1)
        self.assertAlmostEqual(
            (InventoryReservation.objects.get().expires_at - order.payment_expires_at).total_seconds(), 0, delta=1,
        )

    def test_with_the_gateway_nothing_changes(self):
        self.use_gateway()
        order = self.order()
        minutes = (order.payment_expires_at - order.created_at).total_seconds() / 60
        self.assertAlmostEqual(minutes, 15, delta=1)

        response = self.client.post(reverse('orders:payment_start', args=[order.pk]))
        self.assertIn('/orders/payment/test-gateway/', response['Location'])

    def test_page_shows_card_amount_and_deadline(self):
        self.use_card(card_bank='بانک ملی')
        page = self.page(self.order())

        for text in ('1234 5678 9012 3452', 'یاسمن علیزاده', 'بانک ملی', '130,000', '1,300,000', 'data-copy="1300000"',
                     f'data-copy="{CARD}"'):
            self.assertContains(page, text)

        self.assertNotContains(page, 'سقف کارت‌به‌کارت')

    def test_iban_is_offered_for_big_orders(self):
        order = self.order()
        Order.objects.filter(pk=order.pk).update(total_price=15_000_001)
        self.assertContains(self.page(order), 'با چند کارت واریز کنید')

        self.use_card(card_iban=IBAN)
        page = self.page(order)
        self.assertContains(page, 'از برنامه‌ی بانک به این شبا انتقال دهید')
        self.assertContains(page, group_iban(IBAN))

        Order.objects.filter(pk=order.pk).update(total_price=15_000_000)
        self.assertContains(self.page(order), 'سقف کارت‌به‌کارت امروزتان پر شده؟')

    def test_sending_a_receipt(self):
        order = self.order()
        response = self.post(order, tracking_code=' ۷۲۸ ۱۶۴ ', payer_last4='۴۴۱۰', note='با کارت   همسرم')
        self.assertRedirects(response, reverse('orders:order_detail', args=[order.pk]))

        payment = order.payments.get()
        self.assertEqual((payment.status, payment.gateway, payment.amount), (P.REVIEW, 'card', order.total_price))
        self.assertEqual(payment.gateway_reference, '728164')
        receipt = payment.receipt
        self.assertEqual(
            (receipt.tracking_code, receipt.payer_last4, receipt.note, receipt.to_card),
            ('728164', '4410', 'با کارت همسرم', CARD),
        )

        order.refresh_from_db()
        self.assertEqual((order.status, order.payment_status), (O.PENDING_PAYMENT, Order.PaymentStatus.UNPAID))

        title, message, link = self.notices(self.staff)[0]
        self.assertIn(f'رسید واریز سفارش #{order.pk}', title)
        self.assertIn('728164', message)
        self.assertEqual(link, reverse('staff:receipts'))

        page = self.client.get(reverse('orders:order_detail', args=[order.pk]))
        self.assertContains(page, 'رسید واریز شما در حال بررسی است.')
        self.assertContains(page, 'در انتظار تأیید واریز')
        self.assertNotContains(page, reverse('orders:payment_start', args=[order.pk]))

    def test_wrong_fields_are_explained_and_nothing_is_saved(self):
        order = self.order()
        big = SimpleUploadedFile('big.png', make_png().read() + b'0' * (8 * 1024 * 1024))
        wrong = [
            ({'tracking_code': ''}, 'tracking_code', 'شماره پیگیری را از روی رسید بنویسید.'),
            ({'tracking_code': '12'}, 'tracking_code', 'دست‌کم ۴ رقم'),
            ({'tracking_code': '<b>1234</b>'}, 'tracking_code', 'دست‌کم ۴ رقم'),
            ({'payer_last4': '44'}, 'payer_last4', 'فقط ۴ رقم آخر کارت'),
            ({'payer_last4': '44a0'}, 'payer_last4', 'فقط ۴ رقم آخر کارت'),
            ({'image': ''}, 'image', 'تصویر رسید را انتخاب کنید.'),
            ({'image': SimpleUploadedFile('r.png', b'not a picture')}, 'image', 'این فایل تصویر نیست'),
            ({'image': picture('r.gif', 'GIF')}, 'image', 'فرمت JPG یا PNG'),
            ({'image': big}, 'image', 'کمتر از ۸ مگابایت'),
        ]

        for data, field, message in wrong:
            with self.subTest(field=field, message=message):
                answer = self.post(order, ajax=True, **data)
                self.assertEqual(answer.status_code, 400)
                self.assertIn(message, ' '.join(answer.json()['errors'][field]))

        self.assertContains(self.post(order, payer_last4='1'), 'فقط ۴ رقم آخر کارت', status_code=400)
        self.assertFalse(Payment.objects.exists())
        self.assertFalse(CardReceipt.objects.exists())

    def test_ajax_answer_sends_the_buyer_to_the_order(self):
        order = self.order()
        self.assertEqual(
            self.post(order, ajax=True).json(), {'ok': True, 'redirect': reverse('orders:order_detail', args=[order.pk])},
        )

    def test_file_name_comes_from_the_real_format(self):
        order = self.order()
        self.post(order, image=picture('../../page.png', 'JPEG'))
        name = CardReceipt.objects.get().image.name
        self.assertRegex(name, rf'^card_receipts/{order.pk}/[0-9a-f]{{32}}\.jpg$')

    def test_page_is_only_for_the_owner(self):
        order = self.order()
        self.client.force_login(self.stranger)
        self.assertEqual(self.page(order).status_code, 404)
        self.assertEqual(self.post(order).status_code, 404)
        self.client.logout()
        self.assertIn(reverse('users:login'), self.page(order)['Location'])
        self.assertFalse(Payment.objects.exists())

    def test_picture_is_private(self):
        payment = self.send(self.order())
        url = reverse('orders:receipt_image', args=[payment.pk])

        for user, status in ((self.buyer, 200), (self.staff, 200), (self.stranger, 404), (self.seller.user, 404)):
            self.client.force_login(user)
            response = self.client.get(url)
            self.assertEqual(response.status_code, status)

            if status == 200:
                self.assertEqual(response['Content-Type'], 'image/png')
                self.assertEqual(response['X-Content-Type-Options'], 'nosniff')
                self.assertIn('private', response['Cache-Control'])
                self.assertTrue(b''.join(response.streaming_content).startswith(b'\x89PNG'))

        self.client.logout()
        self.assertIn(reverse('users:login'), self.client.get(url)['Location'])

    def test_second_receipt_waits_for_the_first(self):
        order = self.order()
        self.send(order)

        with self.assertRaisesMessage(ValidationError, 'در حال بررسی است'):
            self.send(order, '999999')

        with self.assertRaises(ValidationError):
            start_payment(order_id=order.pk, user=self.buyer, callback_url='http://testserver/')

        self.assertRedirects(self.page(order), reverse('orders:order_detail', args=[order.pk]))
        self.assertEqual(order.payments.count(), 1)

        with self.assertRaises(IntegrityError), transaction.atomic():
            Payment.objects.create(order=order, amount=1, gateway='card', status=P.REVIEW)

    def test_buyer_dashboard_and_lists(self):
        waiting, payable = self.order(), self.order()
        self.send(waiting)
        page = self.client.get(reverse('users:dashboard'))
        self.assertEqual([order.pk for order in page.context['payable']], [payable.pk])
        self.assertEqual(page.context['stats']['payable'], 1)
        self.assertEqual([order.pk for order in page.context['in_review']], [waiting.pk])
        self.assertContains(page, 'رسیدهای در حال بررسی')
        self.assertContains(self.client.get(reverse('orders:order_list')), 'در انتظار تأیید واریز', count=1)

    def test_order_list_queries_do_not_grow(self):
        def count():
            with CaptureQueriesContext(connection) as queries:
                self.client.get(reverse('orders:order_list'))
            return len(queries)

        self.send(self.order())
        count()
        before = count()
        self.send(self.order(), '111111')
        self.order()
        self.assertEqual(count(), before)

    def test_texts_follow_the_method(self):
        about = self.client.get(reverse('about'))
        self.assertContains(about, 'به کارت خود چارسو واریز')
        self.assertNotContains(about, 'از درگاه پرداخت چارسو')
        self.assertContains(self.client.get(reverse('custom_orders:guide')), 'مبلغ را فقط به کارتی واریز کنید که در همین سایت می‌بینید')

        self.use_gateway()
        about = self.client.get(reverse('about'))
        self.assertContains(about, 'از درگاه پرداخت چارسو')
        self.assertNotContains(about, 'کارت خود چارسو')
        self.assertContains(self.client.get(reverse('custom_orders:guide')), 'پرداخت فقط در خود سایت انجام می‌شود')


# --------------------------------------------------
# مدیر: تأیید و رد
# --------------------------------------------------

class ReviewTests(CardBase):

    def setUp(self):
        super().setUp()
        self.client.force_login(self.staff)

    def act(self, payment, action, **data):
        return self.client.post(reverse('staff:receipt_action', args=[payment.pk, action]), data, follow=True)

    def test_approval_finishes_the_order_like_an_online_payment(self):
        order = self.order(quantity=2)
        self.assertEqual(self.inventory(), (5, 2))
        payment = self.send(order)

        page = self.act(payment, 'approve')
        self.assertContains(page, f'سفارش #{order.pk} برای فروشنده فرستاده شد')

        order.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual((order.status, order.payment_status), (O.PAID, Order.PaymentStatus.PAID))
        self.assertIsNotNone(order.paid_at)
        self.assertEqual(payment.status, P.SUCCESS)
        self.assertIsNotNone(payment.verified_at)
        self.assertEqual(payment.receipt.reviewed_by, self.staff)
        self.assertIsNotNone(payment.receipt.reviewed_at)
        self.assertEqual(order.seller_orders.get().status, SellerOrder.Status.PENDING)
        self.assertEqual(self.inventory(), (3, 0))
        self.assertIn('موفق بود', self.notices(self.buyer)[0][0])
        self.assertIn('سفارش جدید', self.notices(self.seller.user)[0][0])

    def test_a_receipt_is_reviewed_only_once(self):
        payment = self.send(self.order())
        approve_receipt(payment_id=payment.pk, by=self.staff)

        self.assertContains(self.act(payment, 'approve'), 'این رسید قبلاً بررسی شده است.')
        self.assertContains(self.act(payment, 'reject', reason='دیر شد'), 'این رسید قبلاً بررسی شده است.')
        payment.refresh_from_db()
        self.assertEqual(payment.status, P.SUCCESS)
        self.assertEqual(self.inventory(), (4, 0))

    def test_rejection_gives_a_day_to_send_the_right_one(self):
        order = self.order()
        payment = self.send(order)
        self.act(payment, 'reject', reason='واریزی با این شماره پیگیری پیدا نشد')

        order.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual(payment.status, P.FAILED)
        self.assertEqual(payment.failure_reason, 'واریزی با این شماره پیگیری پیدا نشد')
        self.assertEqual(order.status, O.PENDING_PAYMENT)
        self.assertAlmostEqual((order.payment_expires_at - timezone.now()).total_seconds() / 3600, 24, delta=0.1)
        self.assertEqual(InventoryReservation.objects.get().expires_at, order.payment_expires_at)
        self.assertEqual(self.inventory(), (5, 1))

        title, message, link = self.notices(self.buyer)[0]
        self.assertIn('تأیید نشد', title)
        self.assertIn('واریزی با این شماره پیگیری پیدا نشد', message)
        self.assertEqual(link, reverse('orders:card_payment', args=[order.pk]))

        self.client.force_login(self.buyer)
        page = self.client.get(link)
        self.assertContains(page, 'رسید قبلی تأیید نشد: واریزی با این شماره پیگیری پیدا نشد')
        self.assertContains(page, 'دوباره واریز نکنید')
        self.assertContains(self.client.get(reverse('orders:order_detail', args=[order.pk])), 'فرستادن رسید درست')

        approve_receipt(payment_id=self.send(order, '728165').pk, by=self.staff)
        order.refresh_from_db()
        self.assertEqual(order.status, O.PAID)

    def test_rejection_never_shortens_a_longer_deadline(self):
        order = self.order()
        later = timezone.now() + timedelta(hours=40)
        Order.objects.filter(pk=order.pk).update(payment_expires_at=later)
        reject_receipt(payment_id=self.send(order).pk, by=self.staff, reason='پیدا نشد')
        order.refresh_from_db()
        self.assertEqual(order.payment_expires_at, later)

    def test_rejection_can_close_the_order_at_once(self):
        order = self.order()
        self.act(self.send(order), 'reject', reason='رسید جعلی است', close_order='on')

        order.refresh_from_db()
        self.assertEqual(order.status, O.EXPIRED)
        self.assertEqual(order.seller_orders.get().status, SellerOrder.Status.CANCELLED)
        self.assertEqual(self.inventory(), (5, 0))
        self.assertIn('سفارش بسته شد', self.notices(self.buyer)[0][1])

        self.client.force_login(self.buyer)
        self.assertContains(
            self.client.get(reverse('orders:order_detail', args=[order.pk])), 'رسید واریز تأیید نشد: رسید جعلی است',
        )

    def test_rejection_needs_a_reason(self):
        payment = self.send(self.order())
        self.assertContains(self.act(payment, 'reject', reason='  '), 'دلیل رد رسید را بنویسید')
        payment.refresh_from_db()
        self.assertEqual(payment.status, P.REVIEW)

    def test_page_lists_receipts_with_their_facts(self):
        order = self.order()
        payment = self.send(order, note='با کارت همسرم')
        page = self.client.get(reverse('staff:receipts'))

        for text in ('728164', '4410', '**** 3452', '130,000', '1,300,000', 'با کارت همسرم', 'سارا محمدی', 'گردش حساب بانکی',
                     reverse('orders:receipt_image', args=[payment.pk])):
            self.assertContains(page, text)

        self.assertContains(page, 'رسیدهای واریز (1)')

        reject_receipt(payment_id=payment.pk, by=self.staff, reason='پیدا نشد')
        self.assertContains(self.client.get(reverse('staff:receipts')), 'رسیدی در این بخش نیست.')
        self.assertContains(self.client.get(reverse('staff:receipts'), {'status': 'FAILED'}), 'دلیل رد: پیدا نشد')

        approve_receipt(payment_id=self.send(order, '900900').pk, by=self.staff)
        done = self.client.get(reverse('staff:receipts'), {'status': 'approved'})
        self.assertContains(done, '900900')
        self.assertNotContains(done, '728164')
        self.assertEqual(len(self.client.get(reverse('staff:receipts'), {'status': 'all'}).context['receipts']), 2)

    def test_repeated_tracking_number_is_flagged(self):
        first, second = self.order(), self.order()
        self.send(first, '551209')
        self.send(second, '551209')
        page = self.client.get(reverse('staff:receipts'))
        self.assertContains(page, 'همین شماره پیگیری برای سفارش', count=2)
        self.assertEqual([p.repeated_in for p in page.context['receipts']], [[second.pk], [first.pk]])

    def test_resending_for_the_same_order_is_not_flagged(self):
        order = self.order()
        reject_receipt(payment_id=self.send(order).pk, by=self.staff, reason='تصویر ناخواناست')
        self.send(order)
        self.assertNotContains(self.client.get(reverse('staff:receipts')), 'همین شماره پیگیری')

    def test_receipt_page_queries_do_not_grow(self):
        def count():
            with CaptureQueriesContext(connection) as queries:
                self.client.get(reverse('staff:receipts'))
            return len(queries)

        self.send(self.order())
        count()
        before = count()

        for number in range(3):
            self.send(self.order(), f'55000{number}')

        self.assertEqual(count(), before)

    def test_only_managers_can_review(self):
        payment = self.send(self.order())

        for user in (self.buyer, self.seller.user):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse('staff:receipts')).status_code, 403)
            self.assertEqual(self.act(payment, 'approve').status_code, 403)

        payment.refresh_from_db()
        self.assertEqual(payment.status, P.REVIEW)

    def test_only_card_payments_can_be_reviewed(self):
        self.use_gateway()
        order = self.order()
        start_payment(order_id=order.pk, user=self.buyer, callback_url='http://testserver/')
        self.assertEqual(self.act(order.payments.get(), 'approve').status_code, 404)
        self.assertEqual(self.act(order.payments.get(), 'delete').status_code, 404)
        order.refresh_from_db()
        self.assertEqual(order.status, O.PENDING_PAYMENT)

    def test_menu_dashboard_and_order_pages_point_to_waiting_receipts(self):
        order = self.order()
        payment = self.send(order)

        dashboard = self.client.get(reverse('staff:dashboard'))
        self.assertEqual(dashboard.context['tasks'][0]['label'], 'رسیدهای واریز منتظر بررسی')
        self.assertEqual(dashboard.context['tasks'][0]['count'], 1)
        self.assertContains(dashboard, reverse('staff:finance'))
        self.assertRedirects(self.client.get(reverse('staff:finance')), reverse('staff:receipts'))
        self.assertContains(self.client.get(reverse('staff:orders'), {'status': 'all'}), 'رسید منتظر بررسی')
        self.assertContains(
            self.client.get(reverse('staff:order_detail', args=[order.pk])),
            f'{reverse("staff:receipts")}#receipt-{payment.pk}',
        )

    def test_gateway_only_sites_do_not_see_receipts(self):
        self.use_gateway()
        self.assertRedirects(self.client.get(reverse('staff:finance')), reverse('staff:refunds'))
        self.assertNotContains(self.client.get(reverse('staff:refunds')), reverse('staff:receipts'))
        self.assertNotIn('رسیدهای واریز', [t['label'] for t in self.client.get(reverse('staff:dashboard')).context['tasks']][0])

    def test_django_admin_cannot_skip_the_review(self):
        admin = make_user('09129990003', is_staff=True, is_superuser=True)
        self.client.force_login(admin)
        payment = self.send(self.order())
        url = reverse('admin:orders_payment_change', args=[payment.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.post(url, {
            'order': payment.order_id, 'amount': payment.amount, 'gateway': 'card', 'status': 'SUCCESS',
            'gateway_logs-TOTAL_FORMS': 0, 'gateway_logs-INITIAL_FORMS': 0,
        })
        payment.refresh_from_db()
        self.assertEqual(payment.status, P.REVIEW)


# --------------------------------------------------
# مهلت‌ها، رسید جامانده و عوض شدن روش پرداخت
# --------------------------------------------------

class DeadlineTests(CardBase):

    def test_waiting_receipt_keeps_the_order_alive(self):
        order = self.order()
        self.send(order)
        self.expire(order, hours=30)
        self.assertEqual(order.status, O.PENDING_PAYMENT)
        self.assertEqual(self.inventory(), (5, 1))

        with self.assertRaisesMessage(ValidationError, 'در حال بررسی است'):
            cancel_unpaid_order(order_id=order.pk, user=self.buyer)

        approve_receipt(payment_id=order.payments.get().pk, by=self.staff)
        order.refresh_from_db()
        self.assertEqual(order.status, O.PAID)

    def test_order_without_a_receipt_still_expires(self):
        order = self.expire(self.order())
        self.assertEqual(order.status, O.EXPIRED)
        self.assertEqual(self.inventory(), (5, 0))
        self.assertIn(f'رسیدش را از صفحه‌ی سفارش #{order.pk} بفرستید', self.notices(self.buyer)[0][1])

        self.use_gateway()
        self.expire(self.order())
        self.assertNotIn('کارت چارسو', self.notices(self.buyer)[0][1])

    def test_forgotten_receipt_is_accepted_and_the_money_goes_back(self):
        order = self.expire(self.order())
        self.client.force_login(self.buyer)
        detail = reverse('orders:order_detail', args=[order.pk])
        card_page = reverse('orders:card_payment', args=[order.pk])

        self.assertContains(self.client.get(detail), card_page)
        page = self.client.get(card_page)
        self.assertContains(page, 'مهلت این سفارش تمام شده است')
        self.assertContains(page, 'پول به شما برگردانده می‌شود')
        self.assertNotContains(page, '1234 5678 9012 3452')

        payment = self.send(order)
        self.assertContains(self.client.get(detail), 'کالاهای آن آزاد شده‌اند')

        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse('staff:receipts')), 'پیش از رسیدن رسید بسته یا پرداخت شده است')
        done = self.client.post(reverse('staff:receipt_action', args=[payment.pk, 'approve']), follow=True)
        self.assertContains(done, 'مبلغ در «بازپرداخت به خریدار» ثبت شد')

        payment.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual((payment.status, order.status), (P.LATE_SUCCESS, O.EXPIRED))
        refund = Refund.objects.get()
        self.assertEqual((refund.amount, refund.status), (order.total_price, Refund.Status.PENDING))
        self.assertEqual(self.inventory(), (5, 0))
        self.assertEqual(receipt_state(order), CLOSED)

    def test_deadline_passed_but_goods_not_released_yet(self):
        order = self.order()
        Order.objects.filter(pk=order.pk).update(payment_expires_at=timezone.now() - timedelta(minutes=2))
        order.refresh_from_db()
        self.assertEqual(receipt_state(order), LATE)

        payment = self.send(order)
        release_expired_orders()
        approve_receipt(payment_id=payment.pk, by=self.staff)
        order.refresh_from_db()
        self.assertEqual(order.status, O.PAID)

    def test_receipts_are_accepted_for_a_week_only(self):
        order = self.expire(self.order(), hours=24 * 7 - 1)
        self.assertEqual(receipt_state(order), LATE)

        Order.objects.filter(pk=order.pk).update(payment_expires_at=timezone.now() - timedelta(days=7, minutes=1))
        order.refresh_from_db()
        self.assertEqual(receipt_state(order), CLOSED)

        with self.assertRaisesMessage(ValidationError, 'برای این سفارش رسید تازه ثبت'):
            self.send(order)

        self.client.force_login(self.buyer)
        detail = reverse('orders:order_detail', args=[order.pk])
        self.assertRedirects(self.client.get(reverse('orders:card_payment', args=[order.pk])), detail)
        self.assertNotContains(self.client.get(detail), reverse('orders:card_payment', args=[order.pk]))

    def test_states_through_the_life_of_an_order(self):
        order = self.order()
        self.assertEqual(receipt_state(order), OPEN)
        payment = self.send(order)
        self.assertEqual(receipt_state(order), REVIEWING)
        approve_receipt(payment_id=payment.pk, by=self.staff)
        order.refresh_from_db()
        self.assertEqual(receipt_state(order), CLOSED)

        cancelled = self.order()
        cancel_unpaid_order(order_id=cancelled.pk, user=self.buyer)
        cancelled.refresh_from_db()
        self.assertEqual(receipt_state(cancelled), LATE)

    def test_late_rejection_does_not_reopen_the_order(self):
        order = self.expire(self.order())
        deadline = order.payment_expires_at
        reject_receipt(payment_id=self.send(order).pk, by=self.staff, reason='پیدا نشد', close_order=True)
        order.refresh_from_db()
        self.assertEqual((order.status, order.payment_expires_at), (O.EXPIRED, deadline))
        self.assertIn('از پشتیبانی پیگیری کنید', self.notices(self.buyer)[0][1])

    def test_receipts_survive_going_back_to_the_gateway(self):
        waiting, rejected, untouched = self.order(), self.order(), self.order()
        payment = self.send(waiting)
        reject_receipt(payment_id=self.send(rejected, '111111').pk, by=self.staff, reason='پیدا نشد')
        self.use_gateway()

        self.client.force_login(self.staff)
        self.assertRedirects(self.client.get(reverse('staff:finance')), reverse('staff:receipts'))
        approve_receipt(payment_id=payment.pk, by=self.staff)
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, O.PAID)

        # خریداری که رسیدش رد شده هنوز می‌تواند رسید درست را بفرستد، ولی شماره کارت دیگر نشان داده نمی‌شود
        self.client.force_login(self.buyer)
        card_page = reverse('orders:card_payment', args=[rejected.pk])
        detail = self.client.get(reverse('orders:order_detail', args=[rejected.pk]))
        self.assertContains(detail, card_page)
        self.assertContains(detail, 'پرداخت 130,000 تومان')
        page = self.client.get(card_page)
        self.assertContains(page, 'پرداخت سایت حالا از درگاه آنلاین است')
        self.assertNotContains(page, '1234 5678 9012 3452')

        self.assertNotContains(
            self.client.get(reverse('orders:order_detail', args=[untouched.pk])),
            reverse('orders:card_payment', args=[untouched.pk]),
        )

    def test_order_paid_online_while_the_receipt_waits(self):
        self.use_gateway()
        order = self.order()
        start_payment(order_id=order.pk, user=self.buyer, callback_url='http://testserver/')
        online = order.payments.get()
        self.use_card()
        receipt = self.send(order)

        from orders.payment_services import process_callback

        process_callback(authority=online.gateway_token, status='OK')
        order.refresh_from_db()
        self.assertEqual(order.status, O.PAID)

        approve_receipt(payment_id=receipt.pk, by=self.staff)
        receipt.refresh_from_db()
        self.assertEqual(receipt.status, P.REFUND_REQUIRED)
        self.assertEqual(Refund.objects.get().payment, receipt)
        self.assertEqual(self.inventory(), (4, 0))


# --------------------------------------------------
# سفارش اختصاصی
# --------------------------------------------------

class CustomOrderCardTests(CardBase):

    def setUp(self):
        super().setUp()
        product = make_product(self.seller, 'کیک تولد سفارشی', variant={
            'accepts_preorders': True, 'preorder_pricing_type': 'NEGOTIABLE',
            'preparation_days': 2, 'daily_preorder_capacity': 3,
        })
        day = timezone.localdate() + timedelta(days=3)
        self.request = submit_request(
            buyer=self.buyer, product_id=product.pk, quantity=1, requested_delivery_date=day,
            description='کیک دو طبقه با تم گل‌های بهاری و نوشته تولدت مبارک',
            address_id=make_address(self.buyer).pk, shipping_method_id=make_shipping_method(self.seller).pk,
        )
        accept_request(
            request_id=self.request.pk, seller=self.seller, actor=self.seller.user,
            confirmed_delivery_date=day, unit_price=250000,
        )
        self.request.refresh_from_db()
        self.client.force_login(self.buyer)

    def page(self):
        return self.client.get(self.request.get_absolute_url())

    def test_paying_a_custom_order_by_card(self):
        order = self.request.order
        self.assertAlmostEqual((order.payment_expires_at - order.created_at).total_seconds() / 3600, 24, delta=0.1)
        self.assertContains(self.page(), reverse('orders:payment_start', args=[order.pk]))
        self.assertRedirects(
            self.client.post(reverse('orders:payment_start', args=[order.pk])), reverse('orders:card_payment', args=[order.pk]),
        )

        payment = self.send(order)
        page = self.page()
        self.assertContains(page, 'رسید واریز شما ثبت شده و در حال بررسی است')
        self.assertNotContains(page, reverse('orders:payment_start', args=[order.pk]))
        self.assertNotContains(page, reverse('custom_orders:cancel', args=[self.request.pk]))
        self.assertContains(self.client.get(reverse('custom_orders:list')), 'رسید واریز شما در حال بررسی است')

        self.client.force_login(self.seller.user)
        seller_page = self.client.get(reverse('custom_orders:seller_detail', args=[self.request.pk]))
        self.assertContains(seller_page, 'چارسو در حال بررسی آن است')
        self.assertNotContains(seller_page, 'منتظر پرداخت خریدار تا')
        self.assertContains(
            self.client.get(reverse('custom_orders:seller_list'), {'filter': 'accepted'}), 'واریز در حال بررسی',
        )

        approve_receipt(payment_id=payment.pk, by=self.staff)
        self.request.refresh_from_db()
        self.assertEqual(self.request.status, CustomOrderRequest.Status.CONVERTED)
        self.assertEqual(order.seller_orders.get().status, SellerOrder.Status.ACCEPTED)

    def test_rejection_moves_the_deadline_shown_to_both_sides(self):
        order = self.request.order
        Order.objects.filter(pk=order.pk).update(payment_expires_at=timezone.now() + timedelta(hours=1))
        reject_receipt(payment_id=self.send(order).pk, by=self.staff, reason='پیدا نشد')
        order.refresh_from_db()
        self.request.refresh_from_db()
        self.assertEqual(self.request.buyer_deadline, order.payment_expires_at)
        self.assertEqual(self.request.status, CustomOrderRequest.Status.ACCEPTED)

    def test_closing_on_rejection_expires_the_request(self):
        order = self.request.order
        reject_receipt(payment_id=self.send(order).pk, by=self.staff, reason='پیدا نشد', close_order=True)
        self.request.refresh_from_db()
        self.assertEqual(self.request.status, CustomOrderRequest.Status.EXPIRED)

    def test_expired_request_tells_how_to_send_a_forgotten_receipt(self):
        self.expire(self.request.order)
        self.assertIn(f'رسیدش را از صفحه‌ی سفارش #{self.request.order_id} بفرستید', self.notices(self.buyer)[0][1])


# --------------------------------------------------
# برگشت پول به کارت خریدار
# --------------------------------------------------

class RefundCardTests(CardBase):

    def setUp(self):
        super().setUp()
        self.sold = self.order()
        approve_receipt(payment_id=self.send(self.sold).pk, by=self.staff)
        self.client.force_login(self.buyer)
        self.detail = reverse('orders:order_detail', args=[self.sold.pk])

    def seller_rejects(self, order=None):
        change_seller_order_status(
            seller_order_id=(order or self.sold).seller_orders.get().pk,
            to_status=SellerOrder.Status.REJECTED,
            actor=self.seller.user,
            role=SELLER,
            note='مواد اولیه تمام شد',
        )
        return Refund.objects.latest('id')

    def save(self, **data):
        return self.client.post(
            reverse('orders:refund_card', args=[self.sold.pk]),
            {'card_number': '4111 1111 1111 1111', 'card_owner': 'سارا محمدی', **data},
            follow=True,
        )

    def test_buyer_is_asked_for_a_card_and_the_manager_sees_it(self):
        self.assertNotContains(self.client.get(self.detail), 'به شما برگردانده می‌شود</h2>')
        refund = self.seller_rejects()
        self.assertTrue(refund.needs_card)

        note = next(n for n in self.notices(self.buyer) if 'شماره کارت خود را بنویسید' in n[0])
        self.assertEqual(note[2], self.detail + '#refund-card')
        self.assertContains(self.client.get(self.detail), 'شماره کارتی را بنویسید که پول باید به آن واریز شود.')

        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse('staff:refunds')), 'خریدار هنوز شماره کارتش را ننوشته است')

        self.client.force_login(self.buyer)
        page = self.save()
        self.assertContains(page, 'شماره کارت ثبت شد.')
        self.assertContains(page, '4111 1111 1111 1111')
        refund.refresh_from_db()
        self.assertEqual((refund.card_number, refund.card_owner), (BUYER_CARD, 'سارا محمدی'))
        title, message, _ = self.notices(self.staff)[0]
        self.assertIn(f'سفارش #{self.sold.pk}', title)
        self.assertNotIn(BUYER_CARD, message)

        self.client.force_login(self.staff)
        page = self.client.get(reverse('staff:refunds'))
        self.assertContains(page, '4111 1111 1111 1111')
        self.assertContains(page, f'data-copy="{BUYER_CARD}"')

        complete_refund(refund_id=refund.pk, by=self.staff, reference='998877')
        refund.refresh_from_db()
        self.assertEqual(refund.card_number, '411111******1111')
        self.assertFalse(refund.needs_card)

    def test_wrong_card_is_refused(self):
        refund = self.seller_rejects()
        self.assertContains(self.save(card_number='4111111111111112'), 'شماره کارت معتبر نیست')
        self.assertContains(self.save(card_owner=''), 'نام صاحب کارت را بنویسید.')
        self.assertContains(self.save(card_owner='س'), 'نام صاحب کارت را بنویسید.')
        refund.refresh_from_db()
        self.assertEqual(refund.card_number, '')

    def test_only_the_buyer_and_only_when_money_is_due(self):
        self.assertContains(self.save(), 'بازپرداختی ندارد که منتظر شماره کارت باشد')

        refund = self.seller_rejects()
        self.client.force_login(self.stranger)
        self.assertEqual(self.save().status_code, 404)
        refund.refresh_from_db()
        self.assertEqual(refund.card_number, '')

        cancel_refund(refund_id=refund.pk, by=self.staff)

        with self.assertRaises(ValidationError):
            set_refund_card(order=self.sold, card_number=BUYER_CARD, card_owner='سارا محمدی')

    def test_card_is_reused_for_the_next_refund_of_the_order(self):
        from disputes.services import create_refund

        payment = self.sold.payments.get()

        with transaction.atomic():
            first = create_refund(payment=payment, amount=1000, reason=Refund.Reason.DISPUTE)

        set_refund_card(order=self.sold, card_number=BUYER_CARD, card_owner='سارا محمدی')
        asked = len([n for n in self.notices(self.buyer) if 'شماره کارت خود را بنویسید' in n[0]])

        with transaction.atomic():
            second = create_refund(payment=payment, amount=2000, reason=Refund.Reason.DISPUTE)

        first.refresh_from_db()
        self.assertEqual((first.card_number, second.card_number), (BUYER_CARD, BUYER_CARD))
        self.assertEqual(len([n for n in self.notices(self.buyer) if 'شماره کارت خود را بنویسید' in n[0]]), asked)
        self.assertContains(self.client.get(self.detail), '3,000 تومان به شما برگردانده می‌شود')

    def test_online_payments_go_back_through_the_gateway(self):
        self.use_gateway()
        order = self.order()
        pay_order(order)
        refund = self.seller_rejects(order)
        self.assertFalse(refund.needs_card)
        self.assertNotContains(self.client.get(reverse('orders:order_detail', args=[order.pk])), 'refund-card')
        self.client.force_login(self.staff)
        self.assertNotContains(self.client.get(reverse('staff:refunds')), 'شماره کارتش را ننوشته')


# --------------------------------------------------
# سایتی که درگاه ندارد
# --------------------------------------------------

class NoGatewayTests(CardBase):

    @override_settings(DEBUG=False, PAYMENT_GATEWAY='none')
    def test_card_only_site_works_and_passes_the_deploy_check(self):
        self.assertEqual(payment_gateway_settings(None), [])
        order = self.order()
        url = start_payment(order_id=order.pk, user=self.buyer, callback_url='http://testserver/')
        self.assertEqual(url, reverse('orders:card_payment', args=[order.pk]))

    def test_buyer_gets_a_message_when_nothing_is_set_up(self):
        self.use_gateway()
        order = self.order()
        self.client.force_login(self.buyer)

        with override_settings(PAYMENT_GATEWAY='none'), self.assertLogs('orders.payment_services', 'ERROR'):
            page = self.client.post(reverse('orders:payment_start', args=[order.pk]), follow=True)

        self.assertContains(page, 'پرداخت سایت هنوز راه‌اندازی نشده است')
        self.assertFalse(order.payments.exists())

    def test_payment_method_costs_a_query_only_where_it_is_shown(self):
        from core.context_processors import payment

        with self.assertNumQueries(0):
            info = payment(RequestFactory().get('/'))['payment_info']

        with self.assertNumQueries(1):
            self.assertTrue(info.by_card)
            self.assertTrue(info.by_card)
