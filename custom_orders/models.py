import uuid
from pathlib import Path

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.urls import reverse

from custom_orders.storage import PrivateStorage


class CustomOrderRequest(models.Model):
    """
    درخواست سفارش اختصاصی خریدار برای یک محصول «سفارشی» (پیش‌سفارش).

    جریان (طبق تصمیم پروژه): خریدار درخواست می‌دهد؛ فروشنده رد می‌کند یا می‌پذیرد
    و با پذیرش او سفارش واقعی (در انتظار پرداخت، با مهلت ۲۴ ساعت) ساخته می‌شود؛
    پرداخت خریدار همان تأیید نهایی است و درخواست «تبدیل به سفارش» می‌شود.
    """

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'در انتظار بررسی'
        ACCEPTED = 'ACCEPTED', 'پذیرفته‌شده (منتظر پرداخت)'
        REJECTED = 'REJECTED', 'ردشده'
        CANCELLED = 'CANCELLED', 'لغوشده'
        EXPIRED = 'EXPIRED', 'منقضی‌شده'
        CONVERTED = 'CONVERTED', 'تبدیل به سفارش'

    OPEN_STATUSES = (Status.PENDING, Status.ACCEPTED)
    FINAL_STATUSES = (Status.REJECTED, Status.CANCELLED, Status.EXPIRED, Status.CONVERTED)

    class PricingType(models.TextChoices):
        FIXED = 'FIXED', 'قیمت ثابت'
        NEGOTIABLE = 'NEGOTIABLE', 'قیمت توافقی'

    buyer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='custom_order_requests',
        verbose_name='خریدار',
    )

    seller = models.ForeignKey(
        'sellers.SellerProfile',
        on_delete=models.PROTECT,
        related_name='custom_order_requests',
        verbose_name='فروشنده',
    )

    product = models.ForeignKey(
        'products.Product',
        on_delete=models.PROTECT,
        related_name='custom_order_requests',
        verbose_name='محصول',
    )

    variant = models.ForeignKey(
        'products.ProductVariant',
        on_delete=models.PROTECT,
        related_name='custom_order_requests',
        verbose_name='تنوع محصول',
    )

    product_title = models.CharField(max_length=200, verbose_name='نام محصول')

    quantity = models.PositiveIntegerField(verbose_name='تعداد')

    requested_delivery_date = models.DateField(verbose_name='تاریخ تحویل درخواستی')

    description = models.TextField(verbose_name='توضیحات خریدار')

    pricing_type = models.CharField(
        max_length=10,
        choices=PricingType.choices,
        verbose_name='نوع قیمت‌گذاری',
    )

    # قیمت هر عدد: در قیمت ثابت هنگام ثبت درخواست، در قیمت توافقی هنگام پذیرش فروشنده
    unit_price = models.PositiveBigIntegerField(
        null=True,
        blank=True,
        verbose_name='قیمت هر عدد',
    )

    confirmed_delivery_date = models.DateField(
        null=True,
        blank=True,
        verbose_name='تاریخ تحویل تأییدشده',
    )

    seller_note = models.TextField(blank=True, verbose_name='توضیح فروشنده')

    rejection_reason = models.TextField(blank=True, verbose_name='دلیل رد')

    # آدرس و روش ارسال هنگام ثبت درخواست کپی می‌شوند (مثل سفارش عادی)
    address_title = models.CharField(max_length=50, verbose_name='عنوان آدرس')
    province_name = models.CharField(max_length=100, verbose_name='استان')
    city_name = models.CharField(max_length=100, verbose_name='شهر')
    address_text = models.TextField(verbose_name='نشانی')
    postal_code = models.CharField(max_length=10, blank=True, verbose_name='کد پستی')
    plaque = models.CharField(max_length=20, blank=True, verbose_name='پلاک')
    unit = models.CharField(max_length=20, blank=True, verbose_name='واحد')

    shipping_method = models.ForeignKey(
        'sellers.ShippingMethod',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='custom_order_requests',
        verbose_name='روش ارسال',
    )
    shipping_method_name = models.CharField(max_length=100, verbose_name='نام روش ارسال')
    shipping_cost = models.PositiveBigIntegerField(verbose_name='هزینه ارسال')

    seller_deadline = models.DateTimeField(verbose_name='مهلت پاسخ فروشنده')

    buyer_deadline = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='مهلت پرداخت خریدار',
    )

    order = models.OneToOneField(
        'orders.Order',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='custom_request',
        verbose_name='سفارش ساخته‌شده',
    )

    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.PENDING,
        verbose_name='وضعیت',
    )

    responded_at = models.DateTimeField(null=True, blank=True, verbose_name='زمان پاسخ فروشنده')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='زمان ثبت')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='آخرین تغییر')

    class Meta:
        verbose_name = 'درخواست سفارش اختصاصی'
        verbose_name_plural = 'درخواست‌های سفارش اختصاصی'
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(fields=['seller', 'status'], name='custom_req_seller_status_idx'),
            models.Index(fields=['buyer', 'status'], name='custom_req_buyer_status_idx'),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gt=0),
                name='custom_request_quantity_positive',
            ),
            models.CheckConstraint(
                condition=Q(unit_price__isnull=True) | Q(unit_price__gt=0),
                name='custom_request_unit_price_positive',
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(status__in=['ACCEPTED', 'CONVERTED'])
                    | Q(
                        order__isnull=False,
                        unit_price__isnull=False,
                        confirmed_delivery_date__isnull=False,
                    )
                ),
                name='custom_request_accepted_has_order',
            ),
        ]

    def __str__(self):
        return f'درخواست اختصاصی #{self.pk} - {self.product_title}'

    @property
    def total_price(self):
        if self.unit_price is None:
            return None
        return self.unit_price * self.quantity

    @property
    def is_open(self):
        return self.status in self.OPEN_STATUSES

    def get_absolute_url(self):
        return reverse('custom_orders:detail', args=[self.pk])

    def get_seller_url(self):
        return reverse('custom_orders:seller_detail', args=[self.pk])


def custom_order_image_path(instance, filename):
    suffix = Path(filename).suffix.lower()[:10]
    return f'custom_orders/{instance.request_id}/{uuid.uuid4().hex}{suffix}'


class CustomOrderImage(models.Model):
    request = models.ForeignKey(
        CustomOrderRequest,
        on_delete=models.CASCADE,
        related_name='images',
        verbose_name='درخواست',
    )

    image = models.ImageField(
        upload_to=custom_order_image_path,
        storage=PrivateStorage(),
        verbose_name='تصویر',
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='زمان بارگذاری')

    class Meta:
        verbose_name = 'تصویر درخواست اختصاصی'
        verbose_name_plural = 'تصاویر درخواست اختصاصی'
        ordering = ['id']

    def __str__(self):
        return f'تصویر درخواست #{self.request_id}'

    def get_absolute_url(self):
        return reverse('custom_orders:image', args=[self.pk])


class CustomOrderStatusHistory(models.Model):
    request = models.ForeignKey(
        CustomOrderRequest,
        on_delete=models.PROTECT,
        related_name='status_history',
        verbose_name='درخواست',
    )

    from_status = models.CharField(
        max_length=10,
        blank=True,
        choices=CustomOrderRequest.Status.choices,
        verbose_name='وضعیت قبلی',
    )

    to_status = models.CharField(
        max_length=10,
        choices=CustomOrderRequest.Status.choices,
        verbose_name='وضعیت جدید',
    )

    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='custom_order_status_changes',
        verbose_name='تغییردهنده',
    )

    note = models.TextField(blank=True, verbose_name='توضیح')

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='زمان')

    class Meta:
        verbose_name = 'تاریخچه وضعیت درخواست اختصاصی'
        verbose_name_plural = 'تاریخچه وضعیت درخواست‌های اختصاصی'
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'#{self.request_id}: {self.from_status or "—"} → {self.to_status}'
