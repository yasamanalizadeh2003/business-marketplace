import uuid
from pathlib import Path

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.urls import reverse

from custom_orders.storage import PrivateStorage


class Dispute(models.Model):
    """
    درخواست پشتیبانی.

    خریدار درباره‌ی یکی از سفارش‌هایش یا موضوعی کلی، و فروشنده درباره‌ی فروشگاهش
    با پشتیبانی چارسو گفتگو می‌کند. در درخواستِ مربوط به سفارش، فروشنده‌ی همان
    سفارش هم گفتگو را می‌بیند و پاسخ می‌دهد و مدیر می‌تواند بازپرداخت ثبت کند یا
    سفارش را لغو کند. (نام مدل و جدول از نسخه‌ی قبلی، «اعتراض»، مانده است.)
    """

    class Reason(models.TextChoices):
        # مشکل یک سفارش (درخواست خریدار درباره‌ی سفارشش)
        NOT_DELIVERED = 'NOT_DELIVERED', 'سفارش نرسیده یا دیر شده'
        DAMAGED = 'DAMAGED', 'کالا آسیب‌دیده رسیده'
        NOT_AS_DESCRIBED = 'NOT_AS_DESCRIBED', 'کالا با توضیحات یا سفارش من مطابقت ندارد'
        WRONG_ITEM = 'WRONG_ITEM', 'کالای اشتباه یا ناقص ارسال شده'
        ORDER_CHANGE = 'ORDER_CHANGE', 'تغییر یا لغو سفارش'
        # موضوع‌های کلی
        PAYMENT = 'PAYMENT', 'پرداخت و بازپرداخت'
        PAYOUT = 'PAYOUT', 'درآمد و تسویه'
        SHOP = 'SHOP', 'فروشگاه و محصولات'
        ACCOUNT = 'ACCOUNT', 'حساب کاربری'
        SUGGESTION = 'SUGGESTION', 'پیشنهاد یا انتقاد'
        OTHER = 'OTHER', 'سایر'

    class Status(models.TextChoices):
        OPEN = 'OPEN', 'در حال پیگیری'
        CLOSED = 'CLOSED', 'بسته شد'
        WITHDRAWN = 'WITHDRAWN', 'بسته‌شده توسط کاربر'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='disputes',
        verbose_name='کاربر',
    )

    from_seller = models.BooleanField(
        default=False,
        verbose_name='از طرف فروشنده',
        help_text='درخواستی که فروشنده از پنل فروشندگی فرستاده است.',
    )

    seller_order = models.ForeignKey(
        'orders.SellerOrder',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='disputes',
        verbose_name='سفارش',
    )

    subject = models.CharField(max_length=150, blank=True, verbose_name='موضوع')
    reason = models.CharField(max_length=20, choices=Reason.choices, verbose_name='دسته')
    description = models.TextField(verbose_name='شرح درخواست')
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.OPEN,
        verbose_name='وضعیت',
    )

    # آخرین پیام از طرف پشتیبانی بوده و منتظر پاسخ کاربر است
    answered = models.BooleanField(default=False, verbose_name='پاسخ پشتیبانی داده شده')

    resolution = models.TextField(blank=True, verbose_name='پاسخ پایانی')

    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='resolved_disputes',
        verbose_name='بسته‌شده توسط',
    )

    resolved_at = models.DateTimeField(null=True, blank=True, verbose_name='زمان بستن')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='زمان ثبت')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='آخرین تغییر')

    class Meta:
        verbose_name = 'درخواست پشتیبانی'
        verbose_name_plural = 'درخواست‌های پشتیبانی'
        ordering = ['-updated_at', '-id']
        constraints = [
            # هر سفارش فروشنده در هر لحظه فقط یک درخواست پشتیبانی باز دارد
            models.UniqueConstraint(
                fields=['seller_order'],
                condition=Q(status='OPEN'),
                name='one_open_dispute_per_seller_order',
            ),
        ]

    def __str__(self):
        return f'درخواست پشتیبانی #{self.pk}'

    @property
    def is_open(self):
        return self.status == self.Status.OPEN

    @property
    def is_order_request(self):
        return self.seller_order_id is not None

    @property
    def title(self):
        if self.subject:
            return self.subject

        if self.seller_order_id:
            return f'سفارش #{self.seller_order.order_id} — {self.get_reason_display()}'

        return self.get_reason_display()

    def get_absolute_url(self):
        return reverse('disputes:detail', args=[self.pk])


def dispute_file_path(instance, filename):
    suffix = Path(filename).suffix.lower()[:10]
    return f'disputes/{instance.dispute_id}/{uuid.uuid4().hex}{suffix}'


class DisputeMessage(models.Model):
    """گفتگوی کاربر، فروشنده‌ی سفارش (اگر باشد) و پشتیبانی، با تصویر اختیاری."""

    dispute = models.ForeignKey(
        Dispute,
        on_delete=models.PROTECT,
        related_name='messages',
        verbose_name='درخواست پشتیبانی',
    )

    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='dispute_messages',
        verbose_name='فرستنده',
    )

    message = models.TextField(verbose_name='پیام')

    image = models.ImageField(
        upload_to=dispute_file_path,
        storage=PrivateStorage(),
        blank=True,
        verbose_name='تصویر پیوست',
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='زمان')

    class Meta:
        verbose_name = 'پیام پشتیبانی'
        verbose_name_plural = 'پیام‌های پشتیبانی'
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'پیام #{self.pk} درخواست پشتیبانی #{self.dispute_id}'

    def get_image_url(self):
        return reverse('disputes:image', args=[self.pk])


class Refund(models.Model):
    """
    بازپرداخت به خریدار. فعلاً دستی انجام می‌شود: مدیر مبلغ را از پنل درگاه یا
    بانک برمی‌گرداند و با ثبت کد پیگیری، بازپرداخت را «انجام شد» می‌کند.
    """

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'در انتظار انجام'
        DONE = 'DONE', 'انجام شد'
        CANCELLED = 'CANCELLED', 'لغو شد'

    class Reason(models.TextChoices):
        SELLER_REJECTED = 'SELLER_REJECTED', 'رد سفارش توسط فروشنده'
        LATE_PAYMENT = 'LATE_PAYMENT', 'پرداخت پس از بسته‌شدن سفارش'
        DISPUTE = 'DISPUTE', 'بازپرداخت از طرف پشتیبانی'

    payment = models.ForeignKey(
        'orders.Payment',
        on_delete=models.PROTECT,
        related_name='refunds',
        verbose_name='پرداخت',
    )

    seller_order = models.ForeignKey(
        'orders.SellerOrder',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='refunds',
        verbose_name='سفارش فروشنده',
    )

    dispute = models.ForeignKey(
        Dispute,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='refunds',
        verbose_name='درخواست پشتیبانی',
    )

    amount = models.PositiveBigIntegerField(verbose_name='مبلغ (تومان)')
    reason = models.CharField(max_length=20, choices=Reason.choices, verbose_name='دلیل')
    description = models.TextField(blank=True, verbose_name='توضیحات')

    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.PENDING,
        verbose_name='وضعیت',
    )

    reference = models.CharField(max_length=100, blank=True, verbose_name='کد پیگیری واریز')

    # برای پولی که به کارت چارسو واریز شده بود؛ خریدار در صفحه‌ی سفارش می‌نویسد.
    # بعد از انجام بازپرداخت فقط رقم‌های اول و آخر کارت نگه داشته می‌شود.
    card_number = models.CharField(max_length=16, blank=True, verbose_name='کارت خریدار')
    card_owner = models.CharField(max_length=100, blank=True, verbose_name='نام صاحب کارت')

    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='requested_refunds',
        verbose_name='درخواست‌کننده',
    )

    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='completed_refunds',
        verbose_name='انجام‌دهنده',
    )

    completed_at = models.DateTimeField(null=True, blank=True, verbose_name='زمان انجام')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='زمان ثبت')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='آخرین تغییر')

    class Meta:
        verbose_name = 'بازپرداخت'
        verbose_name_plural = 'بازپرداخت‌ها'
        ordering = ['-created_at', '-id']
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name='refund_amount_positive'),
            models.CheckConstraint(
                condition=~Q(status='DONE') | ~Q(reference=''),
                name='refund_done_has_reference',
            ),
        ]

    def __str__(self):
        return f'بازپرداخت #{self.pk} - {self.amount:,} تومان'

    @property
    def needs_card(self):
        """پول باید کارت‌به‌کارت برگردد (نه از پنل درگاه) و خریدار هنوز شماره کارتش را ننوشته است."""

        return (
            self.status == self.Status.PENDING
            and self.payment.gateway in self.payment.RETURNED_BY_CARD
            and not self.card_number
        )
