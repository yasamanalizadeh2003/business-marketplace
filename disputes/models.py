import uuid
from pathlib import Path

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.urls import reverse

from custom_orders.storage import PrivateStorage


class Dispute(models.Model):
    """اعتراض خریدار به یک سفارش فروشنده؛ مدیر رسیدگی و تصمیم‌گیری می‌کند."""

    class Reason(models.TextChoices):
        NOT_DELIVERED = 'NOT_DELIVERED', 'سفارش به دستم نرسیده یا دیر شده'
        DAMAGED = 'DAMAGED', 'کالا آسیب‌دیده رسیده'
        NOT_AS_DESCRIBED = 'NOT_AS_DESCRIBED', 'کالا با توضیحات یا سفارش من مطابقت ندارد'
        WRONG_ITEM = 'WRONG_ITEM', 'کالای اشتباه یا ناقص ارسال شده'
        OTHER = 'OTHER', 'سایر'

    class Status(models.TextChoices):
        OPEN = 'OPEN', 'در حال رسیدگی'
        RESOLVED_BUYER = 'RESOLVED_BUYER', 'به نفع خریدار بسته شد'
        RESOLVED_SELLER = 'RESOLVED_SELLER', 'به نفع فروشنده بسته شد'
        WITHDRAWN = 'WITHDRAWN', 'خریدار پس گرفت'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='disputes',
        verbose_name='خریدار',
    )

    seller_order = models.ForeignKey(
        'orders.SellerOrder',
        on_delete=models.PROTECT,
        related_name='disputes',
        verbose_name='سفارش فروشنده',
    )

    reason = models.CharField(max_length=20, choices=Reason.choices, verbose_name='دلیل')
    description = models.TextField(verbose_name='شرح اعتراض')
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.OPEN,
        verbose_name='وضعیت',
    )

    resolution = models.TextField(blank=True, verbose_name='نتیجه رسیدگی')

    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='resolved_disputes',
        verbose_name='رسیدگی‌کننده',
    )

    resolved_at = models.DateTimeField(null=True, blank=True, verbose_name='زمان رسیدگی')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='زمان ثبت')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='آخرین تغییر')

    class Meta:
        verbose_name = 'اعتراض'
        verbose_name_plural = 'اعتراض‌ها'
        ordering = ['-created_at', '-id']
        constraints = [
            # هر سفارش فروشنده در هر لحظه فقط یک اعتراض باز دارد
            models.UniqueConstraint(
                fields=['seller_order'],
                condition=Q(status='OPEN'),
                name='one_open_dispute_per_seller_order',
            ),
        ]

    def __str__(self):
        return f'اعتراض #{self.pk} - سفارش #{self.seller_order.order_id}'

    @property
    def is_open(self):
        return self.status == self.Status.OPEN

    def get_absolute_url(self):
        return reverse('disputes:detail', args=[self.pk])


def dispute_file_path(instance, filename):
    suffix = Path(filename).suffix.lower()[:10]
    return f'disputes/{instance.dispute_id}/{uuid.uuid4().hex}{suffix}'


class DisputeMessage(models.Model):
    """گفت‌وگوی خریدار، فروشنده و مدیر درباره اعتراض (با مدرک تصویری اختیاری)."""

    dispute = models.ForeignKey(
        Dispute,
        on_delete=models.PROTECT,
        related_name='messages',
        verbose_name='اعتراض',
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
        verbose_name='تصویر مدرک',
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='زمان')

    class Meta:
        verbose_name = 'پیام اعتراض'
        verbose_name_plural = 'پیام‌های اعتراض'
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'پیام #{self.pk} اعتراض #{self.dispute_id}'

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
        DISPUTE = 'DISPUTE', 'اعتراض پذیرفته‌شده'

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
        verbose_name='اعتراض',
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
