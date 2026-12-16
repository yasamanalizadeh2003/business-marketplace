from django.db import models
from django.core.exceptions import ValidationError
from core.utils.slug import generate_unique_slug
from django.db.models import Q, F
from django.core.validators import MinValueValidator, MaxValueValidator
from django.urls import reverse


class Category(models.Model):

    name = models.CharField(
        max_length=100,
        verbose_name='نام دسته‌بندی'
    )

    slug = models.SlugField(
        max_length=150,
        unique=True,
        allow_unicode=True,
        blank=True,
        verbose_name='نامک',
        null=True
    )

    parent = models.ForeignKey(
        'self',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='children',
        verbose_name='دسته والد'
    )

    sort_order = models.PositiveIntegerField(
        default=0,
        verbose_name='ترتیب نمایش'
    )

    is_active = models.BooleanField(
        default=True,
        verbose_name='فعال'
    )

    # حذف منطقی
    is_deleted = models.BooleanField(
        default=False,
        verbose_name='حذف شده'
    )

    deleted_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='تاریخ حذف'
    )

    class Meta:
        verbose_name = 'دسته‌بندی'
        verbose_name_plural = 'دسته‌بندی‌ها'
        ordering = ['sort_order', 'name']

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        if not self.parent_id:
            return    

        if self.pk and self.parent_id == self.pk:
            raise ValidationError({
                'parent': 'یک دسته‌بندی نمی‌تواند والد خودش باشد.'
            })
        parent = self.parent

        while parent:
            if self.pk and parent.pk == self.pk:
                raise ValidationError({
                    'parent': 'ایجاد چرخه در ساختار دسته‌بندی مجاز نیست.'
                })

            parent = parent.parent

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = generate_unique_slug(
                Category,
                self.name,
                self
            )

        super().save(*args, **kwargs)





class Product(models.Model):

    class Unit(models.TextChoices):
        GRAM = 'GRAM', 'گرم'
        KILOGRAM = 'KILOGRAM', 'کیلوگرم'
        PACKAGE = 'PACKAGE', 'بسته'
        PAIR = 'PAIR', 'جفت'
        PIECE = 'PIECE', 'عدد'

    class PricingType(models.TextChoices):
        FIXED = 'FIXED', 'قیمت ثابت'
        NEGOTIABLE = 'NEGOTIABLE', 'قیمت توافقی'

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'در انتظار تأیید'
        APPROVED = 'APPROVED', 'تأیید شده'
        REJECTED = 'REJECTED', 'رد شده'
        INACTIVE = 'INACTIVE', 'غیرفعال'

    # ارتباط‌ها
    seller = models.ForeignKey(
        'sellers.SellerProfile',
        on_delete=models.PROTECT,
        related_name='products',
        verbose_name='فروشنده'
    )

    category = models.ForeignKey(
        'products.Category',
        on_delete=models.PROTECT,
        related_name='products',
        verbose_name='دسته‌بندی'
    )

    # اطلاعات اصلی
    title = models.CharField(
        max_length=200,
        verbose_name='عنوان محصول'
    )

    slug = models.SlugField(
        max_length=200,
        unique=True,
        allow_unicode=True,
        blank=True,
        verbose_name='نامک'
    )

    description = models.TextField(
        verbose_name='توضیحات'
    )

    # قیمت‌گذاری
    pricing_type = models.CharField(
        max_length=12,
        choices=PricingType.choices,
        default=PricingType.FIXED,
        verbose_name='نوع قیمت‌گذاری'
    )

    price = models.BigIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        verbose_name='قیمت'
    )

    unit = models.CharField(
        max_length=15,
        choices=Unit.choices,
        default=Unit.PIECE,
        verbose_name='واحد'
    )

    # تولید و سفارش اختصاصی
    made_to_order = models.BooleanField(
        default=False,
        verbose_name='پذیرش سفارش اختصاصی'
    )

    preparation_days = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        verbose_name='مدت آماده‌سازی (روز)'
    )

    daily_capacity = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name='ظرفیت تولید روزانه'
    )

    # موجودی محصول آماده
    stock = models.PositiveIntegerField(
        default=0,
        verbose_name='موجودی'
    )

    reserved_quantity = models.PositiveIntegerField(
        default=0,
        verbose_name='موجودی رزروشده'
    )

    # محدودیت تعداد سفارش
    min_order_qty = models.PositiveIntegerField(
        default=1,
        validators=[MinValueValidator(1)],
        verbose_name='حداقل تعداد سفارش'
    )

    max_order_qty = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name='حداکثر تعداد سفارش'
    )

    # بسته‌بندی سوغاتی
    supports_gift_packaging = models.BooleanField(
        default=False,
        verbose_name='امکان بسته‌بندی سوغاتی'
    )

    gift_packaging_fee = models.BigIntegerField(
        default=0,
        validators=[MinValueValidator(0)],
        verbose_name='هزینه بسته‌بندی سوغاتی'
    )

    # وضعیت محصول
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.PENDING,
        verbose_name='وضعیت'
    )

    rejection_reason = models.TextField(
        blank=True,
        verbose_name='دلیل رد'
    )

    # امتیازدهی
    rating_avg = models.DecimalField(
        max_digits=3,
        decimal_places=2,
        default=0,
        validators=[
            MinValueValidator(0),
            MaxValueValidator(5)
        ],
        verbose_name='میانگین امتیاز'
    )

    rating_count = models.PositiveIntegerField(
        default=0,
        verbose_name='تعداد نظرات'
    )

    # حذف منطقی
    is_deleted = models.BooleanField(
        default=False,
        verbose_name='حذف شده'
    )

    deleted_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='تاریخ حذف'
    )

    class Meta:
        verbose_name = 'محصول'
        verbose_name_plural = 'محصولات'
        ordering = ['-id']

        indexes = [
            models.Index(
                fields=['status', 'category'],
                name='product_status_category_idx'
            ),
            models.Index(
                fields=['seller', 'status'],
                name='product_seller_status_idx'
            ),
        ]

        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(max_order_qty__isnull=True) |
                    Q(min_order_qty__lte=F('max_order_qty'))
                ),
                name='product_min_qty_lte_max_qty'
            ),
            models.CheckConstraint(
                condition=Q(reserved_quantity__lte=F('stock')),
                name='product_reserved_lte_stock'
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        pricing_type='FIXED',
                        price__gt=0
                    ) |
                    Q(
                        pricing_type='NEGOTIABLE',
                        price__isnull=True
                    )
                ),
                name='product_valid_pricing'
            ),
            models.CheckConstraint(
                condition=(
                    Q(rating_avg__gte=0) &
                    Q(rating_avg__lte=5)
                ),
                name='product_rating_between_0_5'
            ),
        ]

    # موجودی قابل سفارش
    @property
    def available_stock(self):
        return self.stock - self.reserved_quantity

    # آیا محصول موجودی آماده دارد؟
    @property
    def ready(self):
        return self.available_stock > 0

    def __str__(self):
        return self.title

    def clean(self):
        super().clean()

        if self.made_to_order and not self.preparation_days:
            raise ValidationError({
                'preparation_days':
                    'برای محصول سفارشی، مدت آماده‌سازی الزامی است.'
            })

        if self.pricing_type == self.PricingType.FIXED and not self.price:
            raise ValidationError({
                'price': 'برای قیمت ثابت، وارد کردن قیمت الزامی است.'
            })

        if self.pricing_type == self.PricingType.NEGOTIABLE and self.price is not None:
            raise ValidationError({
                'price': 'برای قیمت توافقی نباید قیمت ثابتی ثبت شود.'
            })

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = generate_unique_slug(
                Product,
                self.title,
                self
            )

        super().save(*args, **kwargs)
     

    def get_absolute_url(self):
        return reverse(
            'products:product_detail',
            kwargs={'pk': self.pk}
        )   


class ProductImage(models.Model):

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name='images',
        verbose_name='محصول'
    )

    image = models.ImageField(
        upload_to='product_images/%Y/%m/',
        verbose_name='تصویر'
    )

    alt_text = models.CharField(
        max_length=200,
        blank=True,
        verbose_name='متن جایگزین تصویر'
    )

    is_primary = models.BooleanField(
        default=False,
        verbose_name='تصویر اصلی'
    )

    sort_order = models.PositiveIntegerField(
        default=0,
        verbose_name='ترتیب نمایش'
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='تاریخ ثبت'
    )

    class Meta:
        verbose_name = 'تصویر محصول'
        verbose_name_plural = 'تصاویر محصولات'

        ordering = ['sort_order', 'id']

        constraints = [
            models.UniqueConstraint(
                fields=['product'],
                condition=models.Q(is_primary=True),
                name='unique_primary_image_per_product'
            )
        ]

    def __str__(self):
        return f'تصویر {self.product.title}'



