
from django.conf import settings
from django.db import models
from django.db.models import Q


class Cart(models.Model):
    """
    سبد خرید کاربر ثبت‌نام‌شده.
    سبد مهمان در Session ذخیره می‌شود.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='cart',
        verbose_name='کاربر',
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='تاریخ ایجاد',
    )

    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name='آخرین به‌روزرسانی',
    )

    class Meta:
        verbose_name = 'سبد خرید'
        verbose_name_plural = 'سبدهای خرید'

    def __str__(self):
        return f'سبد خرید {self.user}'

    @property
    def total_items(self):
        return sum(item.quantity for item in self.items.all())

    @property
    def total_price(self):
        return sum(
            item.unit_price * item.quantity
            for item in self.items.all()
        )


class CartItem(models.Model):
    """
    هر ردیف نشان‌دهنده یک تنوع و یک نوع عرضه مشخص است.
    """

    class SupplyType(models.TextChoices):
        STOCK = 'STOCK', 'موجودی آماده'
        PREORDER = 'PREORDER', 'پیش‌سفارش'

    cart = models.ForeignKey(
        Cart,
        on_delete=models.CASCADE,
        related_name='items',
        verbose_name='سبد خرید',
    )

    variant = models.ForeignKey(
        'products.ProductVariant',
        on_delete=models.PROTECT,
        related_name='cart_items',
        verbose_name='تنوع محصول',
    )

    supply_type = models.CharField(
        max_length=10,
        choices=SupplyType.choices,
        verbose_name='نوع عرضه',
    )

    quantity = models.PositiveIntegerField(
        default=1,
        verbose_name='تعداد',
    )

    unit_price = models.PositiveBigIntegerField(
        verbose_name='قیمت واحد هنگام افزودن',
    )

    gift_packaging = models.BooleanField(
        default=False,
        verbose_name='بسته‌بندی هدیه',
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='تاریخ افزودن',
    )

    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name='آخرین به‌روزرسانی',
    )

    class Meta:
        verbose_name = 'قلم سبد خرید'
        verbose_name_plural = 'اقلام سبد خرید'

        constraints = [
            models.UniqueConstraint(
                fields=['cart', 'variant', 'supply_type'],
                name='unique_cart_variant_supply',
            ),
            models.CheckConstraint(
                condition=Q(quantity__gt=0),
                name='cart_item_quantity_positive',
            ),
        ]

    def __str__(self):
        return f'{self.variant} - {self.quantity}'

    @property
    def products_total(self):
        return self.unit_price * self.quantity

    @property
    def gift_packaging_fee(self):
        """هزینه بسته‌بندی هر عدد؛ اگر انتخاب نشده یا محصول پشتیبانی نکند صفر است."""
        product = self.variant.product

        if self.gift_packaging and product.supports_gift_packaging:
            return product.gift_packaging_fee

        return 0

    @property
    def gift_total(self):
        return self.gift_packaging_fee * self.quantity

    @property
    def total_price(self):
        return self.products_total + self.gift_total
