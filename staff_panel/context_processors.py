from django.utils.functional import cached_property


class StaffCounts:
    """تعداد کارهای در انتظار برای نشان‌های منوی پنل؛ فقط وقتی قالب بخواهد حساب می‌شود."""

    @cached_property
    def sellers(self):
        from sellers.models import SellerProfile
        return SellerProfile.objects.filter(status=SellerProfile.Status.PENDING, is_deleted=False).count()

    @cached_property
    def products(self):
        from products.models import Product
        return Product.objects.filter(status=Product.Status.PENDING, is_deleted=False).count()

    @cached_property
    def disputes(self):
        # درخواست‌های پشتیبانی باز که منتظر پاسخ مدیر هستند
        from disputes.models import Dispute
        return Dispute.objects.filter(status=Dispute.Status.OPEN, answered=False).count()

    @cached_property
    def receipts(self):
        # رسیدهای واریز به کارت که منتظر بررسی مدیرند
        from orders.models import Payment
        return Payment.objects.filter(status=Payment.Status.REVIEW).count()

    @cached_property
    def show_receipts(self):
        """زبانه‌ی رسیدها فقط در سایتی دیده می‌شود که واریز به کارت دارد یا قبلاً داشته است."""
        from orders.models import CardReceipt
        from orders.payment_services import pays_by_card
        return bool(self.receipts) or pays_by_card() or CardReceipt.objects.exists()

    @cached_property
    def refunds(self):
        from disputes.models import Refund
        return Refund.objects.filter(status=Refund.Status.PENDING).count()

    @cached_property
    def bank_accounts(self):
        from finance.models import SellerBankAccount
        return SellerBankAccount.objects.filter(
            status=SellerBankAccount.Status.PENDING, is_active=True,
        ).count()

    @cached_property
    def payouts(self):
        from finance.models import Payout
        return Payout.objects.filter(status=Payout.Status.PENDING).count()

    @property
    def finance(self):
        return self.receipts + self.refunds + self.bank_accounts + self.payouts


def staff_counts(request):
    user = getattr(request, 'user', None)

    if user is None or not user.is_authenticated or not user.is_staff:
        return {}

    return {'staff_counts': StaffCounts()}
