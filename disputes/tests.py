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
    resolve_dispute,
)
from orders.models import Order, Payment, SellerOrder
from orders.workflow import BUYER, SELLER, change_seller_order_status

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

    def _deliver(self):
        self._seller_step(S.ACCEPTED)
        self._seller_step(S.SHIPPED)
        change_seller_order_status(
            seller_order_id=self.seller_order.pk, to_status=S.COMPLETED,
            actor=self.buyer, role=BUYER,
        )
        self.seller_order.refresh_from_db()

    def _open(self, reason=Dispute.Reason.NOT_DELIVERED):
        return open_dispute(
            user=self.buyer,
            seller_order_id=self.seller_order.pk,
            reason=reason,
            description='بیش از یک هفته گذشته و سفارش نرسیده است.',
        )


class EligibilityTests(DisputeBase):

    def test_rules(self):
        # پرداخت‌شده ولی هنوز پذیرفته نشده: باید منتظر فروشنده ماند
        self.assertFalse(dispute_eligibility(self.seller_order, self.buyer)[0])

        self._seller_step(S.ACCEPTED)
        self.assertTrue(dispute_eligibility(self.seller_order, self.buyer)[0])
        self.assertFalse(dispute_eligibility(self.seller_order, make_user('09121212121'))[0])

        self._open()
        allowed, why = dispute_eligibility(self.seller_order, self.buyer)
        self.assertFalse(allowed)
        self.assertIn('اعتراض باز', why)

    def test_window_after_delivery(self):
        self._deliver()
        self.assertTrue(dispute_eligibility(self.seller_order, self.buyer)[0])

        SellerOrder.objects.filter(pk=self.seller_order.pk).update(
            delivered_at=timezone.now() - timedelta(days=8),
        )
        self.seller_order.refresh_from_db()

        self.assertFalse(dispute_eligibility(self.seller_order, self.buyer)[0])


class DisputeFlowTests(DisputeBase):

    def setUp(self):
        super().setUp()
        self._seller_step(S.ACCEPTED)
        self._seller_step(S.SHIPPED, tracking_code='TR-9')

    def test_buyer_opens_dispute_with_image(self):
        self.client.force_login(self.buyer)

        response = self.client.post(reverse('disputes:create', args=[self.seller_order.pk]), {
            'reason': Dispute.Reason.NOT_DELIVERED,
            'description': 'کد رهگیری کار نمی‌کند و مرسوله نرسیده است.',
            'image': png_file(),
        })

        dispute = Dispute.objects.get()
        self.assertRedirects(response, dispute.get_absolute_url(), fetch_redirect_response=False)
        self.assertTrue(Notification.objects.filter(user=self.seller.user, title__contains='اعتراض').exists())
        self.assertTrue(Notification.objects.filter(user=self.staff, title__contains='اعتراض تازه').exists())

        image_url = dispute.messages.get().get_image_url()
        self.assertEqual(self.client.get(image_url).status_code, 200)
        self.client.force_login(self.seller.user)
        self.assertEqual(self.client.get(image_url).status_code, 200)
        self.client.force_login(make_user('09121212121'))
        self.assertEqual(self.client.get(image_url).status_code, 404)
        self.assertEqual(self.client.get(dispute.get_absolute_url()).status_code, 404)

    def test_conversation_notifies_other_parties(self):
        dispute = self._open()
        self.client.force_login(self.seller.user)

        self.client.post(reverse('disputes:message', args=[dispute.pk]), {
            'message': 'مرسوله دیروز تحویل پست شد؛ کد رهگیری درست است.',
        })

        self.assertEqual(dispute.messages.count(), 1)
        self.assertTrue(Notification.objects.filter(user=self.buyer, title__contains='پیام تازه').exists())
        self.assertTrue(Notification.objects.filter(user=self.staff, title__contains='پیام تازه').exists())

    def test_buyer_withdraws(self):
        dispute = self._open()
        self.client.force_login(self.buyer)

        self.client.post(reverse('disputes:withdraw', args=[dispute.pk]))

        dispute.refresh_from_db()
        self.assertEqual(dispute.status, Dispute.Status.WITHDRAWN)

        response = self.client.post(reverse('disputes:message', args=[dispute.pk]), {'message': 'سلام'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(dispute.messages.count(), 0)

    def test_staff_resolves_for_buyer_with_refund_and_cancel(self):
        dispute = self._open()
        self.client.force_login(self.staff)

        response = self.client.post(reverse('disputes:resolve', args=[dispute.pk]), {
            'outcome': 'buyer',
            'resolution': 'فروشنده مدرک ارسال ارائه نکرد.',
            'refund_amount': f'{self.seller_order.total_price:,}',
            'cancel_order': 'on',
        })

        self.assertRedirects(response, dispute.get_absolute_url(), fetch_redirect_response=False)
        dispute.refresh_from_db()
        self.seller_order.refresh_from_db()
        refund = Refund.objects.get()

        self.assertEqual(dispute.status, Dispute.Status.RESOLVED_BUYER)
        self.assertEqual(dispute.resolved_by, self.staff)
        self.assertEqual(self.seller_order.status, S.CANCELLED)
        self.assertEqual((refund.amount, refund.reason, refund.dispute), (
            self.seller_order.total_price, Refund.Reason.DISPUTE, dispute,
        ))
        self.assertEqual(Order.objects.get(pk=self.order.pk).status, Order.Status.CANCELLED)
        self.assertTrue(Notification.objects.filter(user=self.buyer, title__contains='نتیجه اعتراض').exists())

    def test_refund_cannot_exceed_order_amount(self):
        dispute = self._open()

        with self.assertRaises(ValidationError):
            resolve_dispute(
                dispute_id=dispute.pk, staff=self.staff, outcome='buyer',
                resolution='جبران خسارت', refund_amount=self.seller_order.total_price + 1,
            )

        dispute.refresh_from_db()
        self.assertTrue(dispute.is_open)

    def test_resolve_for_seller_and_only_staff(self):
        dispute = self._open()
        self.client.force_login(self.buyer)

        response = self.client.post(reverse('disputes:resolve', args=[dispute.pk]), {
            'outcome': 'buyer', 'resolution': 'x',
        })
        self.assertEqual(response.status_code, 302)
        dispute.refresh_from_db()
        self.assertTrue(dispute.is_open)

        resolve_dispute(dispute_id=dispute.pk, staff=self.staff, outcome='seller', resolution='مرسوله تحویل شده بود.')
        dispute.refresh_from_db()
        self.assertEqual(dispute.status, Dispute.Status.RESOLVED_SELLER)
        self.assertFalse(Refund.objects.exists())

    def test_order_page_shows_dispute_button(self):
        self.client.force_login(self.buyer)

        response = self.client.get(reverse('orders:order_detail', args=[self.order.pk]))

        self.assertContains(response, reverse('disputes:create', args=[self.seller_order.pk]))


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
