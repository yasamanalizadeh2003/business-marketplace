
from django.conf import settings
from django.db import models
from django.db.models import F, Q


class Order(models.Model):

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'در انتظار بررسی'
        CONFIRMED = 'CONFIRMED', 'تأیید شده'
        PROCESSING = 'PROCESSING', 'در حال آماده‌سازی'
        COMPLETED = 'COMPLETED', 'تکمیل شده'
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

    class Meta:
        verbose_name = 'پرداخت'
        verbose_name_plural = 'پرداخت‌ها'
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'پرداخت سفارش #{self.order_id} - {self.amount}'


class SellerOrder(models.Model):

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'در انتظار بررسی فروشنده'
        ACCEPTED = 'ACCEPTED', 'پذیرفته شده'
        REJECTED = 'REJECTED', 'رد شده'
        PROCESSING = 'PROCESSING', 'در حال آماده‌سازی'
        READY = 'READY', 'آماده ارسال'
        SHIPPED = 'SHIPPED', 'ارسال شده'
        COMPLETED = 'COMPLETED', 'تحویل شده'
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


class OrderItem(models.Model):

    class SupplyType(models.TextChoices):
        STOCK = 'STOCK', 'موجودی آماده'
        PREORDER = 'PREORDER', 'پیش‌سفارش'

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
        ]

    def __str__(self):
        return f'{self.product_title} - {self.quantity}'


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
    