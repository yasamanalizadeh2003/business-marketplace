from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

RATING_VALIDATORS = [MinValueValidator(1), MaxValueValidator(5)]


class ProductReview(models.Model):
    """نظر و امتیاز خریدار به یک قلم سفارشِ تحویل‌شده (هر قلم یک نظر)."""

    order_item = models.OneToOneField(
        'orders.OrderItem',
        on_delete=models.PROTECT,
        related_name='review',
        verbose_name='قلم سفارش',
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='product_reviews',
        verbose_name='خریدار',
    )

    product = models.ForeignKey(
        'products.Product',
        on_delete=models.PROTECT,
        related_name='reviews',
        verbose_name='محصول',
    )

    rating = models.PositiveSmallIntegerField(validators=RATING_VALIDATORS, verbose_name='امتیاز')
    comment = models.TextField(blank=True, max_length=1000, verbose_name='نظر')

    # مدیر می‌تواند نظر نامناسب را پنهان کند؛ نظر پنهان در میانگین حساب نمی‌شود.
    is_visible = models.BooleanField(default=True, verbose_name='نمایش داده شود')

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='زمان ثبت')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='آخرین ویرایش')

    class Meta:
        verbose_name = 'نظر محصول'
        verbose_name_plural = 'نظرات محصولات'
        ordering = ['-created_at', '-id']
        constraints = [
            models.CheckConstraint(
                condition=Q(rating__gte=1, rating__lte=5),
                name='product_review_rating_1_5',
            ),
        ]

    def __str__(self):
        return f'{self.product} - {self.rating}'


class SellerReview(models.Model):
    """امتیاز خریدار به فروشنده برای یک سفارش فروشنده‌ی تحویل‌شده."""

    seller_order = models.OneToOneField(
        'orders.SellerOrder',
        on_delete=models.PROTECT,
        related_name='review',
        verbose_name='سفارش فروشنده',
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='seller_reviews',
        verbose_name='خریدار',
    )

    seller = models.ForeignKey(
        'sellers.SellerProfile',
        on_delete=models.PROTECT,
        related_name='reviews',
        verbose_name='فروشنده',
    )

    rating = models.PositiveSmallIntegerField(validators=RATING_VALIDATORS, verbose_name='امتیاز')
    comment = models.TextField(blank=True, max_length=1000, verbose_name='نظر')
    is_visible = models.BooleanField(default=True, verbose_name='نمایش داده شود')

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='زمان ثبت')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='آخرین ویرایش')

    class Meta:
        verbose_name = 'نظر فروشنده'
        verbose_name_plural = 'نظرات فروشندگان'
        ordering = ['-created_at', '-id']
        constraints = [
            models.CheckConstraint(
                condition=Q(rating__gte=1, rating__lte=5),
                name='seller_review_rating_1_5',
            ),
        ]

    def __str__(self):
        return f'{self.seller} - {self.rating}'
