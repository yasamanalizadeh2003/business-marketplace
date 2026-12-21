import shutil
import tempfile
from datetime import timedelta
from io import BytesIO

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import Notification
from core.testing import default_variant, make_product, make_seller, make_user, pay_order, place_order
from disputes.models import Dispute, Refund
from disputes.services import (
    cancel_refund,
    complete_refund,
    dispute_eligibility,
    open_dispute,
    open_request,
    resolve_dispute,
)
from orders.models import Order, Payment, SellerOrder
from orders.workflow import SELLER, change_seller_order_status

S = SellerOrder.Status


def png_file():
    from PIL import Image

    buffer = BytesIO()
    Image.new('RGB', (3, 3), (10, 120, 40)).save(buffer, format='PNG')
    return SimpleUploadedFile('proof.png', buffer.getvalue(), content_type='image/png')


@override_settings(DEBUG=True, PAYMENT_GATEWAY='fake')
class DisputeBase(TestCase):

    def setUp(self):
        self.private = tempfile.mkdtemp()
        self.override = override_settings(PRIVATE_MEDIA_ROOT=self.private)
        self.override.enable()

        self.seller = make_seller()
        self.buyer = make_user('09127777777')
        self.staff = make_user('09120000099', is_staff=True)
        product = make_product(self.seller, 'کیف چرمی', stock_quantity=5)
        self.order = place_order(self.buyer, default_variant(product), quantity=2)
        pay_order(self.order)
        self.order.refresh_from_db()
        self.seller_order = self.order.seller_orders.get()

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.private, ignore_errors=True)

    def _seller_step(self, status, **extra):
        change_seller_order_status(
            seller_order_id=self.seller_order.pk, to_status=status,
            actor=self.seller.user, role=SELLER, **extra,
        )
        self.seller_order.refresh_from_db()

    def _ship(self, **extra):
        for status in (S.ACCEPTED, S.PROCESSING, S.READY):
            self._seller_step(status)
        self._seller_step(S.SHIPPED, **extra)

    def _open(self, reason=Dispute.Reason.NOT_DELIVERED):
        return open_dispute(
            user=self.buyer,
            seller_order_id=self.seller_order.pk,
            reason=reason,
            description='بیش از یک هفته گذشته و سفارش نرسیده است.',
        )


class EligibilityTests(DisputeBase):

    def test_rules(self):
        # پرداخت‌شده و هنوز ارسال‌نشده: خریدار می‌تواند درباره‌ی سفارش بپرسد
        self.assertTrue(dispute_eligibility(self.seller_order, self.buyer)[0])
        self.assertFalse(dispute_eligibility(self.seller_order, make_user('09121212121'))[0])

        self._seller_step(S.ACCEPTED)
        self._open(reason=Dispute.Reason.ORDER_CHANGE)
        allowed, why = dispute_eligibility(self.seller_order, self.buyer)
        self.assertFalse(allowed)
        self.assertIn('درخواست پشتیبانی باز', why)

    def test_window_after_shipping(self):
        self._ship()
        self.assertTrue(dispute_eligibility(self.seller_order, self.buyer)[0])

        SellerOrder.objects.filter(pk=self.seller_order.pk).update(
            shipped_at=timezone.now() - timedelta(days=15),
        )
        self.seller_order.refresh_from_db()

        allowed, why = dispute_eligibility(self.seller_order, self.buyer)
        self.assertFalse(allowed)
        self.assertIn('۱۴', why.replace('14', '۱۴'))

    def test_rejected_orders_use_general_support(self):
        self._seller_step(S.REJECTED, note='مواد اولیه تمام شد')
        allowed, why = dispute_eligibility(self.seller_order, self.buyer)
        self.assertFalse(allowed)
        self.assertIn('درخواست کلی', why)


class DisputeFlowTests(DisputeBase):

    def setUp(self):
        super().setUp()
        self._ship(tracking_code='TR-9')

    def test_buyer_opens_dispute_with_image(self):
        self.client.force_login(self.buyer)

        response = self.client.post(reverse('disputes:create', args=[self.seller_order.pk]), {
            'reason': Dispute.Reason.NOT_DELIVERED,
            'description': 'کد رهگیری کار نمی‌کند و مرسوله نرسیده است.',
            'image': png_file(),
        })

        dispute = Dispute.objects.get()
        self.assertRedirects(response, dispute.get_absolute_url(), fetch_redirect_response=False)
        self.assertEqual(dispute.title, f'سفارش #{self.order.pk} — سفارش نرسیده یا دیر شده')
        self.assertTrue(Notification.objects.filter(user=self.seller.user, title__contains='درخواست پشتیبانی خریدار').exists())
        self.assertTrue(Notification.objects.filter(user=self.staff, title__contains='درخواست پشتیبانی تازه').exists())

        image_url = dispute.messages.get().get_image_url()
        self.assertEqual(self.client.get(image_url).status_code, 200)
        self.client.force_login(self.seller.user)
        self.assertEqual(self.client.get(image_url).status_code, 200)
        self.client.force_login(make_user('09121212121'))
        self.assertEqual(self.client.get(image_url).status_code, 404)
        self.assertEqual(self.client.get(dispute.get_absolute_url()).status_code, 404)

    def test_second_request_for_same_order_goes_to_the_open_one(self):
        dispute = self._open()
        self.client.force_login(self.buyer)

        response = self.client.get(reverse('disputes:create', args=[self.seller_order.pk]))

        self.assertRedirects(response, dispute.get_absolute_url(), fetch_redirect_response=False)

    def test_conversation_tracks_whose_turn_it_is(self):
        dispute = self._open()
        self.client.force_login(self.seller.user)

        self.client.post(reverse('disputes:message', args=[dispute.pk]), {
            'message': 'مرسوله دیروز تحویل پست شد؛ کد رهگیری درست است.',
        })

        self.assertEqual(dispute.messages.count(), 1)
        self.assertTrue(Notification.objects.filter(user=self.buyer, title__contains='پیام تازه').exists())
        self.assertTrue(Notification.objects.filter(user=self.staff, title__contains='پیام تازه').exists())
        dispute.refresh_from_db()
        self.assertFalse(dispute.answered)

        self.client.force_login(self.staff)
        self.client.post(reverse('disputes:message', args=[dispute.pk]), {'message': 'پیگیری می‌کنیم.'})
        dispute.refresh_from_db()
        self.assertTrue(dispute.answered)
        self.assertTrue(Notification.objects.filter(user=self.buyer, title__contains='پاسخ پشتیبانی').exists())

        self.client.force_login(self.buyer)
        page = self.client.get(reverse('disputes:list'))
        self.assertContains(page, 'پاسخ داده شد')

    def test_buyer_closes_request(self):
        dispute = self._open()
        self.client.force_login(self.buyer)

        self.client.post(reverse('disputes:withdraw', args=[dispute.pk]))

        dispute.refresh_from_db()
        self.assertEqual(dispute.status, Dispute.Status.WITHDRAWN)

        response = self.client.post(reverse('disputes:message', args=[dispute.pk]), {'message': 'سلام'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(dispute.messages.count(), 0)

    def test_staff_closes_with_refund(self):
        dispute = self._open()
        self.client.force_login(self.staff)

        response = self.client.post(reverse('disputes:resolve', args=[dispute.pk]), {
            'resolution': 'فروشنده مدرک ارسال ارائه نکرد.',
            'refund_amount': f'{self.seller_order.total_price:,}',
        })

        self.assertRedirects(response, dispute.get_absolute_url(), fetch_redirect_response=False)
        dispute.refresh_from_db()
        refund = Refund.objects.get()

        self.assertEqual(dispute.status, Dispute.Status.CLOSED)
        self.assertEqual(dispute.resolved_by, self.staff)
        self.assertEqual((refund.amount, refund.reason, refund.dispute), (
            self.seller_order.total_price, Refund.Reason.DISPUTE, dispute,
        ))
        self.assertTrue(Notification.objects.filter(user=self.buyer, title__contains='بسته شد').exists())
        self.assertTrue(Notification.objects.filter(user=self.seller.user, title__contains='بسته شد').exists())

    def test_refund_cannot_exceed_order_amount(self):
        dispute = self._open()

        with self.assertRaises(ValidationError):
            resolve_dispute(
                dispute_id=dispute.pk, staff=self.staff,
                resolution='جبران خسارت', refund_amount=self.seller_order.total_price + 1,
            )

        dispute.refresh_from_db()
        self.assertTrue(dispute.is_open)

    def test_only_staff_can_close_with_an_answer(self):
        dispute = self._open()
        self.client.force_login(self.buyer)

        response = self.client.post(reverse('disputes:resolve', args=[dispute.pk]), {'resolution': 'x'})
        self.assertEqual(response.status_code, 302)
        dispute.refresh_from_db()
        self.assertTrue(dispute.is_open)

        resolve_dispute(dispute_id=dispute.pk, staff=self.staff, resolution='مرسوله تحویل شده بود.')
        dispute.refresh_from_db()
        self.assertEqual(dispute.status, Dispute.Status.CLOSED)
        self.assertFalse(Refund.objects.exists())

    def test_order_page_shows_support_button(self):
        self.client.force_login(self.buyer)

        response = self.client.get(reverse('orders:order_detail', args=[self.order.pk]))

        self.assertContains(response, reverse('disputes:create', args=[self.seller_order.pk]))
        self.assertContains(response, 'درخواست پشتیبانی')
        self.assertNotContains(response, 'اعتراض')


class CancelUnshippedOrderTests(DisputeBase):

    def test_staff_cancels_an_unshipped_order(self):
        self._seller_step(S.ACCEPTED)
        dispute = self._open(reason=Dispute.Reason.ORDER_CHANGE)

        resolve_dispute(
            dispute_id=dispute.pk, staff=self.staff,
            resolution='به درخواست خریدار لغو شد.',
            refund_amount=self.seller_order.total_price, cancel_order=True,
        )

        self.seller_order.refresh_from_db()
        self.assertEqual(self.seller_order.status, S.CANCELLED)
        self.assertEqual(Order.objects.get(pk=self.order.pk).status, Order.Status.CANCELLED)


class GeneralSupportTests(DisputeBase):

    def test_buyer_sends_a_general_request(self):
        self.client.force_login(self.buyer)
        page = self.client.get(reverse('disputes:new'))
        self.assertContains(page, 'مشکل در یک سفارش؟')
        self.assertContains(page, reverse('disputes:create', args=[self.seller_order.pk]))

        response = self.client.post(reverse('disputes:new'), {'reason': Dispute.Reason.PAYMENT, 'description': 'کوتاه'})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Dispute.objects.exists())

        response = self.client.post(reverse('disputes:new'), {
            'reason': Dispute.Reason.PAYMENT,
            'subject': 'پول کم شد ولی سفارش ثبت نشد',
            'description': 'دیروز پرداخت کردم و مبلغ از حسابم کم شد.',
        })
        dispute = Dispute.objects.get()
        self.assertRedirects(response, dispute.get_absolute_url(), fetch_redirect_response=False)
        self.assertIsNone(dispute.seller_order)
        self.assertEqual(dispute.title, 'پول کم شد ولی سفارش ثبت نشد')
        self.assertFalse(Notification.objects.filter(user=self.seller.user, title__contains='پشتیبانی').exists())
        self.assertTrue(Notification.objects.filter(user=self.staff, title__contains='درخواست پشتیبانی تازه').exists())

        # موضوع مخصوص فروشنده برای خریدار پذیرفته نمی‌شود
        with self.assertRaises(ValidationError):
            open_request(user=self.buyer, reason=Dispute.Reason.PAYOUT, subject='تسویه', description='تسویه‌ی من کی انجام می‌شود؟')

        # بازپرداخت فقط برای درخواستِ مربوط به سفارش است
        with self.assertRaises(ValidationError):
            resolve_dispute(dispute_id=dispute.pk, staff=self.staff, resolution='بررسی شد', refund_amount=1000)

    def test_seller_sends_a_request_from_the_panel(self):
        self.client.force_login(self.seller.user)

        page = self.client.get(reverse('disputes:seller_list'))
        self.assertTemplateUsed(page, 'sellers/panel_base.html')

        response = self.client.post(reverse('disputes:seller_new'), {
            'reason': Dispute.Reason.PAYOUT,
            'subject': 'تسویه‌ی این هفته',
            'description': 'مبلغ قابل تسویه‌ی من هنوز واریز نشده است.',
        })
        dispute = Dispute.objects.get()
        self.assertRedirects(response, dispute.get_absolute_url(), fetch_redirect_response=False)
        self.assertTrue(dispute.from_seller)

        detail = self.client.get(dispute.get_absolute_url())
        self.assertTemplateUsed(detail, 'disputes/detail.html')
        self.assertContains(detail, 'مشکل حل شد؟')

        # در فهرست درخواست‌های خریدارِ همان کاربر نمی‌آید
        self.assertNotContains(self.client.get(reverse('disputes:list')), 'تسویه‌ی این هفته')

        self.client.force_login(self.staff)
        self.client.post(reverse('disputes:message', args=[dispute.pk]), {'message': 'تا فردا واریز می‌شود.'})
        note = Notification.objects.filter(user=self.seller.user, title__contains='پاسخ پشتیبانی').get()
        self.assertEqual(note.audience, Notification.Audience.SELLER)

    def test_old_dispute_links_redirect_to_support(self):
        response = self.client.get('/disputes/5/')
        self.assertRedirects(response, '/support/5/', status_code=301, fetch_redirect_response=False)


class RefundTests(DisputeBase):

    def test_seller_rejection_creates_refund(self):
        self._seller_step(S.REJECTED, note='مواد اولیه تمام شده')

        refund = Refund.objects.get()
        self.assertEqual(refund.reason, Refund.Reason.SELLER_REJECTED)
        self.assertEqual(refund.amount, self.seller_order.total_price)
        self.assertEqual(refund.status, Refund.Status.PENDING)
        self.assertTrue(Notification.objects.filter(user=self.staff, title__contains='بازپرداخت').exists())

    def test_completing_full_refund_marks_payment_refunded(self):
        self._seller_step(S.REJECTED, note='مواد اولیه تمام شده')
        refund = Refund.objects.get()

        with self.assertRaises(ValidationError):
            complete_refund(refund_id=refund.pk, by=self.staff, reference='')

        complete_refund(refund_id=refund.pk, by=self.staff, reference='BANK-12345')

        refund.refresh_from_db()
        self.seller_order.refresh_from_db()
        payment = self.order.payments.get(status__in=[Payment.Status.SUCCESS, Payment.Status.REFUNDED])

        self.assertEqual(refund.status, Refund.Status.DONE)
        self.assertEqual(self.seller_order.refunded_amount, refund.amount)
        self.assertEqual(payment.status, Payment.Status.REFUNDED)
        self.assertEqual(Order.objects.get(pk=self.order.pk).payment_status, Order.PaymentStatus.REFUNDED)
        self.assertTrue(Notification.objects.filter(user=self.buyer, title__contains='بازگردانده شد').exists())

    def test_cancelled_refund_frees_amount(self):
        self._seller_step(S.REJECTED, note='مواد اولیه تمام شده')
        refund = Refund.objects.get()

        cancel_refund(refund_id=refund.pk, by=self.staff, description='ثبت اشتباه')

        refund.refresh_from_db()
        self.assertEqual(refund.status, Refund.Status.CANCELLED)

    def test_admin_marks_refund_done(self):
        self._seller_step(S.REJECTED, note='مواد اولیه تمام شده')
        refund = Refund.objects.get()
        admin = make_user('09120000098', is_staff=True, is_superuser=True)
        self.client.force_login(admin)
        url = reverse('admin:disputes_refund_change', args=[refund.pk])

        response = self.client.post(url, {'status': 'DONE', 'reference': '', 'description': ''})
        self.assertEqual(response.status_code, 200)

        self.client.post(url, {'status': 'DONE', 'reference': 'ZP-777', 'description': 'واریز شد'})

        refund.refresh_from_db()
        self.assertEqual((refund.status, refund.reference, refund.completed_by), ('DONE', 'ZP-777', admin))
