
import uuid
from pathlib import Path

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from custom_orders.storage import PrivateStorage


class Order(models.Model):

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'در انتظار بررسی'
        CONFIRMED = 'CONFIRMED', 'تأیید شده'
        PROCESSING = 'PROCESSING', 'در حال آماده‌سازی'
        # همه‌ی بخش‌های سفارش ارسال (یا رد/لغو) شده‌اند؛ مرحله‌ی «تحویل» جداگانه نداریم.
        COMPLETED = 'COMPLETED', 'ارسال شده'
        CANCELLED = 'CANCELLED', 'لغو شده'
        PENDING_PAYMENT = 'PENDING_PAYMENT', 'در انتظار پرداخت'
        EXPIRED = 'EXPIRED', 'منقضی شده'
        PAID = 'PAID', 'پرداخت شده'

    class PaymentStatus(models.TextChoices):
        UNPAID = 'UNPAID', 'پرداخت نشده'
        PAID = 'PAID', 'پرداخت شده'
        REFUNDED = 'REFUNDED', 'بازپرداخت شده'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='orders',
        verbose_name='مشتری',
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING_PAYMENT,
        verbose_name='وضعیت سفارش',
    )

    payment_status = models.CharField(
        max_length=15,
        choices=PaymentStatus.choices,
        default=PaymentStatus.UNPAID,
        verbose_name='وضعیت پرداخت',
    )
    payment_expires_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='مهلت پایان پرداخت',
    )

    paid_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='زمان تأیید پرداخت',
    )
    # Snapshot آدرس
    address_title = models.CharField(max_length=50, verbose_name='عنوان آدرس')
    province_name = models.CharField(max_length=100, verbose_name='استان')
    city_name = models.CharField(max_length=100, verbose_name='شهر')
    address_text = models.TextField(verbose_name='نشانی')
    postal_code = models.CharField(max_length=10, blank=True, verbose_name='کد پستی')
    plaque = models.CharField(max_length=20, blank=True, verbose_name='پلاک')
    unit = models.CharField(max_length=20, blank=True, verbose_name='واحد')

    total_price = models.PositiveBigIntegerField(
        default=0,
        verbose_name='مبلغ کل',
    )

    customer_note = models.TextField(blank=True, verbose_name='توضیحات مشتری')

    # سفارشی که مدیر از پنل مدیریت برای مشتری ثبت کرده است
    created_by_staff = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='orders_created_for_customers',
        verbose_name='ثبت‌شده توسط مدیر',
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='تاریخ ثبت')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='آخرین به‌روزرسانی')

    class Meta:
        verbose_name = 'سفارش'
        verbose_name_plural = 'سفارش‌ها'
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'سفارش #{self.pk} - {self.user}'


class Payment(models.Model):

    class Status(models.TextChoices):
        CREATED = 'CREATED', 'ایجاد شده'
        PENDING = 'PENDING', 'در انتظار پاسخ درگاه'
        # واریز به کارت: خریدار رسید فرستاده و مدیر هنوز حساب بانکی را ندیده است
        REVIEW = 'REVIEW', 'در انتظار تأیید رسید'
        SUCCESS = 'SUCCESS', 'موفق'
        FAILED = 'FAILED', 'ناموفق'
        LATE_SUCCESS = 'LATE_SUCCESS', 'پرداخت موفق پس از انقضا'
        REFUND_REQUIRED = 'REFUND_REQUIRED', 'نیازمند بازپرداخت'
        REFUNDED = 'REFUNDED', 'بازپرداخت شده'

    order = models.ForeignKey(
        Order,
        on_delete=models.PROTECT,
        related_name='payments',
        verbose_name='سفارش',
    )

    amount = models.PositiveBigIntegerField(
        verbose_name='مبلغ پرداخت (تومان)',
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.CREATED,
        verbose_name='وضعیت پرداخت',
    )

    gateway = models.CharField(
        max_length=50,
        verbose_name='درگاه پرداخت',
    )

    gateway_token = models.CharField(
        max_length=255,
        blank=True,
        verbose_name='کد درخواست درگاه',
    )

    gateway_reference = models.CharField(
        max_length=255,
        blank=True,
        verbose_name='کد پیگیری درگاه',
    )

    failure_reason = models.TextField(
        blank=True,
        verbose_name='علت ناموفق بودن پرداخت',
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='زمان ایجاد',
    )

    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name='آخرین به‌روزرسانی',
    )

    verified_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='زمان تأیید درگاه',
    )

    card_pan = models.CharField(
        max_length=32,
        blank=True,
        verbose_name='شماره کارت (ماسک‌شده)',
    )

    # واریز به کارت (orders/card_payments.py)
    CARD_GATEWAY = 'card'

    # پول این‌ها از درگاه نیامده که از همان‌جا برگردد؛ بازپرداختشان به کارت خریدار واریز می‌شود.
    # offline: سفارشی که مدیر با پرداخت بیرون از سایت ثبت کرده است
    RETURNED_BY_CARD = (CARD_GATEWAY, 'offline')

    # پرداخت‌هایی که پول دریافت شده ولی سفارش قابل تحویل نیست
    NEEDS_REFUND_STATUSES = (
        Status.LATE_SUCCESS,
        Status.REFUND_REQUIRED,
    )

    class Meta:
        verbose_name = 'پرداخت'
        verbose_name_plural = 'پرداخت‌ها'
        ordering = ['-created_at', '-id']
        constraints = [
            models.UniqueConstraint(
                fields=['gateway', 'gateway_token'],
                condition=~Q(gateway_token=''),
                name='unique_payment_gateway_token',
            ),
            models.UniqueConstraint(
                fields=['order'],
                condition=Q(status='REVIEW'),
                name='one_card_receipt_in_review_per_order',
            ),
        ]

    def __str__(self):
        return f'پرداخت سفارش #{self.order_id} - {self.amount}'


def card_receipt_path(instance, filename):
    """نام فایل خریدار نگه داشته نمی‌شود؛ فقط پسوندش."""

    return f'card_receipts/{instance.payment.order_id}/{uuid.uuid4().hex}{Path(filename).suffix.lower()[:10]}'


class CardReceipt(models.Model):
    """
    رسید واریز به کارت. خریدار آن را بعد از واریز می‌فرستد و مدیر بعد از دیدن پول
    در حساب بانکی تأیید یا رد می‌کند؛ نتیجه در وضعیت همان پرداخت ثبت می‌شود.
    """

    payment = models.OneToOneField(
        Payment,
        on_delete=models.PROTECT,
        related_name='receipt',
        verbose_name='پرداخت',
    )

    tracking_code = models.CharField(max_length=40, verbose_name='شماره پیگیری واریز')

    payer_last4 = models.CharField(max_length=4, verbose_name='۴ رقم آخر کارت واریزکننده')

    image = models.ImageField(
        upload_to=card_receipt_path,
        storage=PrivateStorage(),
        verbose_name='تصویر رسید',
    )

    note = models.CharField(max_length=300, blank=True, verbose_name='توضیح خریدار')

    # کارتی که آن زمان به خریدار نشان داده شده؛ شاید بعداً در تنظیمات عوض شود
    to_card = models.CharField(max_length=16, blank=True, verbose_name='واریز به کارت')

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='زمان ارسال رسید')

    reviewed_at = models.DateTimeField(null=True, blank=True, verbose_name='زمان بررسی')

    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reviewed_card_receipts',
        verbose_name='بررسی‌کننده',
    )

    class Meta:
        verbose_name = 'رسید واریز به کارت'
        verbose_name_plural = 'رسیدهای واریز به کارت'
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(fields=['tracking_code'], name='card_receipt_tracking_idx'),
        ]

    def __str__(self):
        return f'رسید سفارش #{self.payment.order_id} - {self.tracking_code}'


class PaymentGatewayLog(models.Model):
    """
    ثبت هر درخواست به درگاه پرداخت و پاسخ آن، برای پیگیری مشکلات تراکنش.
    """

    class Action(models.TextChoices):
        REQUEST = 'REQUEST', 'درخواست پرداخت'
        VERIFY = 'VERIFY', 'تأیید پرداخت'

    payment = models.ForeignKey(
        Payment,
        on_delete=models.PROTECT,
        related_name='gateway_logs',
        verbose_name='پرداخت',
    )

    action = models.CharField(
        max_length=10,
        choices=Action.choices,
        verbose_name='عملیات',
    )

    endpoint = models.CharField(
        max_length=300,
        blank=True,
        verbose_name='آدرس',
    )

    request_data = models.JSONField(
        default=dict,
        blank=True,
        verbose_name='داده ارسالی',
    )

    response_data = models.JSONField(
        null=True,
        blank=True,
        verbose_name='پاسخ درگاه',
    )

    is_success = models.BooleanField(
        default=False,
        verbose_name='موفق',
    )

    error = models.TextField(
        blank=True,
        verbose_name='خطا',
    )

    duration_ms = models.PositiveIntegerField(
        default=0,
        verbose_name='مدت پاسخ (میلی‌ثانیه)',
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='زمان',
    )

    class Meta:
        verbose_name = 'لاگ درگاه پرداخت'
        verbose_name_plural = 'لاگ‌های درگاه پرداخت'
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'{self.get_action_display()} - پرداخت #{self.payment_id}'


class SellerOrder(models.Model):

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'در انتظار بررسی فروشنده'
        ACCEPTED = 'ACCEPTED', 'پذیرفته شده'
        REJECTED = 'REJECTED', 'رد شده'
        PROCESSING = 'PROCESSING', 'در حال آماده‌سازی'
        READY = 'READY', 'آماده ارسال'
        # ارسال آخرین مرحله است؛ مرحله‌ی «تحویل» از گردش سفارش حذف شده است.
        SHIPPED = 'SHIPPED', 'ارسال شده'
        CANCELLED = 'CANCELLED', 'لغو شده'
        PENDING_PAYMENT = 'PENDING_PAYMENT', 'در انتظار پرداخت'
        

    order = models.ForeignKey(
        Order,
        on_delete=models.PROTECT,
        related_name='seller_orders',
        verbose_name='سفارش اصلی',
    )

    seller = models.ForeignKey(
        'sellers.SellerProfile',
        on_delete=models.PROTECT,
        related_name='seller_orders',
        verbose_name='فروشنده',
    )
    shipping_method = models.ForeignKey(
    'sellers.ShippingMethod',
    on_delete=models.PROTECT,
    null=True,
    blank=True,
    related_name='seller_orders',
    verbose_name='روش ارسال',
)

    shipping_method_name = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='نام روش ارسال (Snapshot)',
    )

    shipping_cost = models.PositiveBigIntegerField(
        default=0,
        verbose_name='هزینه ارسال (تومان)',
    )
    commission_rate = models.DecimalField(
    max_digits=5,
    decimal_places=2,
    default=0,
    verbose_name='درصد کمیسیون در زمان ثبت سفارش',
)

    commission_amount = models.PositiveBigIntegerField(
        default=0,
        verbose_name='مبلغ کمیسیون (تومان)',
    )

    # Snapshot اطلاعات فروشگاه
    shop_name = models.CharField(max_length=150, verbose_name='نام فروشگاه')
    contact_phone = models.CharField(max_length=11, verbose_name='شماره تماس فروشگاه')

    status = models.CharField(
        max_length=15,
        choices=Status.choices,
        default=Status.PENDING_PAYMENT,
        verbose_name='وضعیت سفارش فروشنده',
    )

    total_price = models.PositiveBigIntegerField(
        default=0,
        verbose_name='مبلغ سفارش فروشنده',
    )

    seller_note = models.TextField(blank=True, verbose_name='توضیحات فروشنده')

    rejection_reason = models.TextField(blank=True, verbose_name='دلیل رد سفارش')

    tracking_code = models.CharField(
        max_length=50,
        blank=True,
        verbose_name='کد رهگیری مرسوله',
    )

    shipped_at = models.DateTimeField(null=True, blank=True, verbose_name='زمان ارسال')

    # جمع بازپرداخت‌های انجام‌شده برای این سفارش فروشنده (برای حساب فروشنده)
    refunded_amount = models.PositiveBigIntegerField(default=0, verbose_name='مبلغ بازپرداخت‌شده')

    class SettlementStatus(models.TextChoices):
        NONE = 'NONE', 'هنوز ارسال نشده'
        HOLDING = 'HOLDING', 'در دوره نگهداری'
        SETTLEABLE = 'SETTLEABLE', 'قابل تسویه'
        SETTLED = 'SETTLED', 'تسویه‌شده'

    # پول سفارش تا ثبت ارسال (و پایان دوره‌ی نگهداری، اگر تعریف شده باشد) نزد چارسو می‌ماند
    settlement_status = models.CharField(
        max_length=12,
        choices=SettlementStatus.choices,
        default=SettlementStatus.NONE,
        verbose_name='وضعیت تسویه',
    )
    settlement_available_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='پایان دوره نگهداری',
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='تاریخ ثبت')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='آخرین به‌روزرسانی')

    class Meta:
        verbose_name = 'سفارش فروشنده'
        verbose_name_plural = 'سفارش‌های فروشندگان'
        ordering = ['-created_at', '-id']
        constraints = [
            models.UniqueConstraint(
                fields=['order', 'seller'],
                name='unique_seller_order_per_order',
            ),
        ]

    def __str__(self):
        return f'سفارش فروشنده #{self.pk} - {self.shop_name}'

    # این دو مقدار از اقلام (با prefetch در صورت وجود) محاسبه می‌شوند.
    @property
    def items_subtotal(self):
        return sum(item.total_price for item in self.items.all())

    @property
    def gift_packaging_total(self):
        return sum(item.gift_packaging_total for item in self.items.all())


# وضعیت‌هایی که سفارش فروشنده هنوز بسته نشده است
# (تحویل، لغو یا رد نشده). مثلاً حذف محصول در این حالت مجاز نیست.
OPEN_SELLER_ORDER_STATUSES = (
    SellerOrder.Status.PENDING_PAYMENT,
    SellerOrder.Status.PENDING,
    SellerOrder.Status.ACCEPTED,
    SellerOrder.Status.PROCESSING,
    SellerOrder.Status.READY,
    SellerOrder.Status.SHIPPED,
)


class SellerOrderStatusHistory(models.Model):
    """
    تاریخچه تغییر وضعیت سفارش فروشنده (چه کسی، چه زمانی، از چه وضعیتی به چه وضعیتی).
    """

    seller_order = models.ForeignKey(
        SellerOrder,
        on_delete=models.PROTECT,
        related_name='status_history',
        verbose_name='سفارش فروشنده',
    )

    from_status = models.CharField(
        max_length=15,
        choices=SellerOrder.Status.choices,
        verbose_name='وضعیت قبلی',
    )

    to_status = models.CharField(
        max_length=15,
        choices=SellerOrder.Status.choices,
        verbose_name='وضعیت جدید',
    )

    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='seller_order_status_changes',
        verbose_name='تغییردهنده',
    )

    note = models.TextField(blank=True, verbose_name='توضیح')

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='زمان')

    class Meta:
        verbose_name = 'تاریخچه وضعیت سفارش فروشنده'
        verbose_name_plural = 'تاریخچه وضعیت سفارش‌های فروشندگان'
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'{self.seller_order_id}: {self.from_status} → {self.to_status}'


class OrderItem(models.Model):

    class SupplyType(models.TextChoices):
        STOCK = 'STOCK', 'موجودی آماده'
        PREORDER = 'PREORDER', 'پیش‌سفارش'
        CUSTOM = 'CUSTOM', 'سفارش اختصاصی'

    seller_order = models.ForeignKey(
        SellerOrder,
        on_delete=models.PROTECT,
        related_name='items',
        verbose_name='سفارش فروشنده',
    )

    variant = models.ForeignKey(
        'products.ProductVariant',
        on_delete=models.PROTECT,
        related_name='order_items',
        verbose_name='تنوع محصول',
    )

    # Snapshot اطلاعات محصول
    product_title = models.CharField(max_length=200, verbose_name='نام محصول')
    variant_title = models.CharField(max_length=150, blank=True, verbose_name='عنوان تنوع')
    unit = models.CharField(max_length=15, verbose_name='واحد فروش')

    supply_type = models.CharField(
        max_length=10,
        choices=SupplyType.choices,
        verbose_name='نوع عرضه',
    )

    quantity = models.PositiveIntegerField(verbose_name='تعداد')

    unit_price = models.PositiveBigIntegerField(verbose_name='قیمت واحد')
    total_price = models.PositiveBigIntegerField(verbose_name='مبلغ کل')

    # بسته‌بندی هدیه (سوغاتی): هزینه هر عدد هنگام ثبت سفارش کپی می‌شود.
    gift_packaging = models.BooleanField(default=False, verbose_name='بسته‌بندی هدیه')
    gift_packaging_fee = models.PositiveBigIntegerField(
        default=0,
        verbose_name='هزینه بسته‌بندی هر عدد',
    )
    gift_packaging_total = models.PositiveBigIntegerField(
        default=0,
        verbose_name='هزینه کل بسته‌بندی',
    )

    preparation_days = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        verbose_name='مدت آماده‌سازی (روز)',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='تاریخ ثبت')

    class Meta:
        verbose_name = 'قلم سفارش'
        verbose_name_plural = 'اقلام سفارش'
        ordering = ['id']
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gt=0),
                name='order_item_quantity_positive',
            ),
            models.CheckConstraint(
                condition=Q(unit_price__gt=0),
                name='order_item_unit_price_positive',
            ),
            models.CheckConstraint(
                condition=Q(total_price=F('quantity') * F('unit_price')),
                name='order_item_total_matches_quantity_price',
            ),
            models.CheckConstraint(
                condition=Q(gift_packaging_total=F('quantity') * F('gift_packaging_fee')),
                name='order_item_gift_total_matches_fee',
            ),
        ]

    def __str__(self):
        return f'{self.product_title} - {self.quantity}'

    @property
    def line_total(self):
        """مبلغ این قلم همراه با هزینه بسته‌بندی هدیه."""
        return self.total_price + self.gift_packaging_total


class InventoryReservation(models.Model):

    class Status(models.TextChoices):
        ACTIVE = 'ACTIVE', 'فعال'
        CONSUMED = 'CONSUMED', 'مصرف‌شده'
        RELEASED = 'RELEASED', 'آزادشده'

    order_item = models.OneToOneField(
        OrderItem,
        on_delete=models.PROTECT,
        related_name='inventory_reservation',
        verbose_name='قلم سفارش',
    )

    inventory = models.ForeignKey(
        'products.Inventory',
        on_delete=models.PROTECT,
        related_name='reservations',
        verbose_name='موجودی',
    )

    quantity = models.PositiveIntegerField(
        verbose_name='تعداد رزروشده',
    )

    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.ACTIVE,
        verbose_name='وضعیت رزرو',
    )

    expires_at = models.DateTimeField(
        verbose_name='زمان انقضای رزرو',
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='زمان ایجاد',
    )

    consumed_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='زمان مصرف رزرو',
    )

    released_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='زمان آزادسازی رزرو',
    )

    class Meta:
        verbose_name = 'رزرو موجودی'
        verbose_name_plural = 'رزروهای موجودی'
        ordering = ['-created_at']
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gt=0),
                name='inventory_reservation_quantity_positive',
            ),
        ]

    def __str__(self):
        return f'رزرو موجودی قلم سفارش #{self.order_item_id}'


class ProductionReservation(models.Model):

    class Status(models.TextChoices):
        ACTIVE = 'ACTIVE', 'فعال'
        CONSUMED = 'CONSUMED', 'مصرف‌شده'
        RELEASED = 'RELEASED', 'آزادشده'

    order_item = models.OneToOneField(
        OrderItem,
        on_delete=models.PROTECT,
        related_name='production_reservation',
        verbose_name='قلم سفارش',
    )

    production_capacity = models.ForeignKey(
        'products.ProductionCapacity',
        on_delete=models.PROTECT,
        related_name='reservations',
        verbose_name='ظرفیت تولید',
    )

    quantity = models.PositiveIntegerField(
        verbose_name='تعداد رزروشده',
    )

    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.ACTIVE,
        verbose_name='وضعیت رزرو',
    )

    expires_at = models.DateTimeField(
        verbose_name='زمان انقضای رزرو',
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='زمان ایجاد',
    )

    consumed_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='زمان مصرف رزرو',
    )

    released_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='زمان آزادسازی رزرو',
    )

    class Meta:
        verbose_name = 'رزرو ظرفیت پیش‌سفارش'
        verbose_name_plural = 'رزروهای ظرفیت پیش‌سفارش'
        ordering = ['-created_at']
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gt=0),
                name='production_reservation_quantity_positive',
            ),
        ]

    def __str__(self):
        return f'رزرو ظرفیت قلم سفارش #{self.order_item_id}'
    
