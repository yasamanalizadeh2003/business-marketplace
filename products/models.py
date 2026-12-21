from django.conf import settings
from django.db import models
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from core.utils.slug import generate_unique_slug
from core.utils.soft_delete import sync_soft_delete_timestamp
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




class ProductAttribute(models.Model):
    """
    تعریف ویژگی‌های قابل استفاده در دسته‌بندی‌های مختلف.
    مدیر سایت ویژگی‌ها را تعریف می‌کند.
    """

    class DataType(models.TextChoices):
        TEXT = 'TEXT', 'متن'
        INTEGER = 'INTEGER', 'عدد صحیح'
        DECIMAL = 'DECIMAL', 'عدد اعشاری'
        BOOLEAN = 'BOOLEAN', 'بله یا خیر'
        OPTION = 'OPTION', 'انتخاب از گزینه‌ها'

    name = models.CharField(
        max_length=100,
        unique=True,
        verbose_name='نام ویژگی'
    )

    slug = models.SlugField(
        max_length=120,
        unique=True,
        allow_unicode=True,
        blank=True,
        verbose_name='نامک'
    )

    data_type = models.CharField(
        max_length=10,
        choices=DataType.choices,
        verbose_name='نوع داده'
    )

    is_active = models.BooleanField(
        default=True,
        verbose_name='فعال'
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='تاریخ ایجاد'
    )

    class Meta:
        verbose_name = 'ویژگی محصول'
        verbose_name_plural = 'ویژگی‌های محصول'
        ordering = ['name']

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = generate_unique_slug(
                ProductAttribute,
                self.name,
                self
            )
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class CategoryAttribute(models.Model):
    """
    اتصال ویژگی به دسته‌بندی.
    مشخص می‌کند ویژگی توصیفی است یا در ساخت تنوع نقش دارد.
    """

    category = models.ForeignKey(
        Category,
        on_delete=models.CASCADE,
        related_name='category_attributes',
        verbose_name='دسته‌بندی'
    )

    attribute = models.ForeignKey(
        ProductAttribute,
        on_delete=models.PROTECT,
        related_name='category_attributes',
        verbose_name='ویژگی'
    )

    is_variant = models.BooleanField(
        default=False,
        verbose_name='ویژگی سازنده تنوع'
    )

    is_required = models.BooleanField(
        default=False,
        verbose_name='الزامی'
    )

    sort_order = models.PositiveIntegerField(
        default=0,
        verbose_name='ترتیب نمایش'
    )

    class Meta:
        verbose_name = 'ویژگی دسته‌بندی'
        verbose_name_plural = 'ویژگی‌های دسته‌بندی'

        ordering = ['sort_order', 'id']

        constraints = [
            models.UniqueConstraint(
                fields=['category', 'attribute'],
                name='unique_attribute_per_category'
            )
        ]

    def __str__(self):
        return f'{self.category} - {self.attribute}'


class AttributeOption(models.Model):
    """
    گزینه‌های مجاز یک ویژگی در یک دسته‌بندی.
    """

    category_attribute = models.ForeignKey(
        CategoryAttribute,
        on_delete=models.CASCADE,
        related_name='options',
        verbose_name='ویژگی دسته‌بندی'
    )

    value = models.CharField(
        max_length=150,
        verbose_name='مقدار گزینه'
    )

    sort_order = models.PositiveIntegerField(
        default=0,
        verbose_name='ترتیب نمایش'
    )

    is_active = models.BooleanField(
        default=True,
        verbose_name='فعال'
    )

    class Meta:
        verbose_name = 'گزینه ویژگی'
        verbose_name_plural = 'گزینه‌های ویژگی'

        ordering = ['sort_order', 'id']

        constraints = [
            models.UniqueConstraint(
                fields=['category_attribute', 'value'],
                name='unique_option_per_category_attribute'
            )
        ]

    def __str__(self):
        return self.value


class Product(models.Model):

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
        blank=True,
        verbose_name='توضیحات'
    )

    # قیمت، واحد فروش، موجودی و محدودیت تعداد سفارش روی تنوع محصول
    # (ProductVariant) و موجودی (Inventory) نگهداری می‌شوند.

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
                    Q(rating_avg__gte=0) &
                    Q(rating_avg__lte=5)
                ),
                name='product_rating_between_0_5'
            ),
        ]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = generate_unique_slug(
                Product,
                self.title,
                self
            )

        sync_soft_delete_timestamp(self, kwargs)

        is_new = self._state.adding
        update_fields = kwargs.get('update_fields')
        status_saved = update_fields is None or 'status' in update_fields
        previous_status = '' if is_new else self._previous_status()

        super().save(*args, **kwargs)

        if status_saved and (is_new or previous_status != self.status):
            self._record_status_change(previous_status)
            self._loaded_status = self.status

    @classmethod
    def from_db(cls, db, field_names, values):
        instance = super().from_db(db, field_names, values)

        if 'status' in field_names:
            instance._loaded_status = values[field_names.index('status')]

        return instance

    def _previous_status(self):
        if hasattr(self, '_loaded_status'):
            return self._loaded_status

        return (
            Product.objects
            .filter(pk=self.pk)
            .values_list('status', flat=True)
            .first()
        ) or ''

    def _record_status_change(self, from_status):
        """
        ثبت تاریخچه و اعلان تغییر وضعیت محصول.
        کسی که تغییر را انجام داده با ‎instance._changed_by‎ مشخص می‌شود.
        """
        from core.notifications import SELLER, notify, notify_staff

        changed_by = getattr(self, '_changed_by', None)

        ProductStatusHistory.objects.create(
            product=self,
            from_status=from_status,
            to_status=self.status,
            changed_by=changed_by,
            reason=(
                self.rejection_reason
                if self.status == self.Status.REJECTED
                else getattr(self, '_status_reason', '')
            ),
        )

        seller_user = self.seller.user
        by_owner = changed_by is not None and changed_by.pk == seller_user.pk

        if self.status == self.Status.APPROVED and not by_owner:
            notify(
                seller_user,
                f'محصول «{self.title}» تأیید شد',
                'این محصول حالا در چارسو به خریداران نمایش داده می‌شود.',
                self.get_absolute_url(),
                audience=SELLER,
            )
        elif self.status == self.Status.REJECTED:
            notify(
                seller_user,
                f'محصول «{self.title}» رد شد',
                self.rejection_reason,
                reverse('seller_product_edit', args=[self.pk]),
                audience=SELLER,
            )
        elif self.status == self.Status.INACTIVE and not by_owner:
            reason = getattr(self, '_status_reason', '')
            notify(
                seller_user,
                f'محصول «{self.title}» توسط مدیر غیرفعال شد',
                f'دلیل: {reason}' if reason else 'برای اطلاع از دلیل با پشتیبانی چارسو تماس بگیرید.',
                reverse('seller_products'),
                audience=SELLER,
            )
        elif self.status == self.Status.PENDING:
            notify_staff(
                (
                    f'محصول جدید برای بررسی: «{self.title}»'
                    if not from_status
                    else f'محصول «{self.title}» ویرایش شد و منتظر بررسی دوباره است'
                ),
                f'فروشگاه «{self.seller.shop_name}»',
                reverse('staff:product_detail', args=[self.pk]),
            )

    def deactivated_by_admin(self):
        """آیا آخرین غیرفعال‌سازی را کسی غیر از خود فروشنده انجام داده؟"""

        last = (
            self.status_history
            .filter(to_status=self.Status.INACTIVE)
            .order_by('-created_at', '-id')
            .first()
        )

        return last is not None and last.changed_by_id != self.seller.user_id

    def get_absolute_url(self):
        return reverse(
            'products:product_detail',
            kwargs={'pk': self.pk}
        )


class ProductStatusHistory(models.Model):
    """تاریخچه تغییر وضعیت محصول (تأیید، رد، غیرفعال‌سازی، بررسی دوباره)."""

    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name='status_history',
        verbose_name='محصول',
    )

    from_status = models.CharField(
        max_length=10,
        blank=True,
        choices=Product.Status.choices,
        verbose_name='وضعیت قبلی',
    )

    to_status = models.CharField(
        max_length=10,
        choices=Product.Status.choices,
        verbose_name='وضعیت جدید',
    )

    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='product_status_changes',
        verbose_name='تغییردهنده',
    )

    reason = models.TextField(blank=True, verbose_name='دلیل')

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='زمان')

    class Meta:
        verbose_name = 'تاریخچه وضعیت محصول'
        verbose_name_plural = 'تاریخچه وضعیت محصولات'
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'{self.product}: {self.from_status or "—"} → {self.to_status}'





class ProductVariant(models.Model):
    """
    هر تنوع، واحد مستقل فروش و قیمت‌گذاری محصول است.
    """

    class Unit(models.TextChoices):
        GRAM = 'GRAM', 'گرم'
        KILOGRAM = 'KILOGRAM', 'کیلوگرم'
        PACKAGE = 'PACKAGE', 'بسته'
        PAIR = 'PAIR', 'جفت'
        PIECE = 'PIECE', 'عدد'

    class PricingType(models.TextChoices):
        FIXED = 'FIXED', 'قیمت ثابت'
        NEGOTIABLE = 'NEGOTIABLE', 'قیمت توافقی'

    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name='variants',
        verbose_name='محصول'
    )

    title = models.CharField(
        max_length=150,
        blank=True,
        verbose_name='عنوان تنوع'
    )

    sku = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        unique=True,
        verbose_name='شناسه تنوع'
    )

    unit = models.CharField(
        max_length=15,
        choices=Unit.choices,
        default=Unit.PIECE,
        verbose_name='واحد فروش'
    )

    has_stock = models.BooleanField(
        default=False,
        verbose_name='فروش محصول آماده'
    )

    stock_price = models.BigIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        verbose_name='قیمت محصول آماده'
    )

    accepts_preorders = models.BooleanField(
        default=False,
        verbose_name='پذیرش پیش‌سفارش'
    )

    preorder_pricing_type = models.CharField(
        max_length=12,
        choices=PricingType.choices,
        null=True,
        blank=True,
        verbose_name='نوع قیمت پیش‌سفارش'
    )

    preorder_price = models.BigIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        verbose_name='قیمت پیش‌سفارش'
    )

    preparation_days = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        verbose_name='مدت آماده‌سازی (روز)'
    )

    daily_preorder_capacity = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        verbose_name='ظرفیت تولید روزانه'
    )

    preorder_min_qty = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        verbose_name='حداقل تعداد پیش‌سفارش'
    )

    preorder_max_qty = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        verbose_name='حداکثر تعداد پیش‌سفارش'
    )

    is_default = models.BooleanField(
        default=False,
        verbose_name='تنوع پیش‌فرض'
    )

    is_active = models.BooleanField(
        default=True,
        verbose_name='فعال'
    )

    is_deleted = models.BooleanField(
        default=False,
        verbose_name='حذف منطقی'
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='تاریخ ایجاد'
    )

    class Meta:
        verbose_name = 'تنوع محصول'
        verbose_name_plural = 'تنوع‌های محصول'
        ordering = ['id']

        constraints = [
            models.UniqueConstraint(
                fields=['product'],
                condition=Q(is_default=True),
                name='unique_default_variant_per_product'
            ),

            models.CheckConstraint(
                condition=(
                    Q(
                        has_stock=True,
                        stock_price__isnull=False,
                        stock_price__gt=0,
                    )
                    |
                    Q(
                        has_stock=False,
                        stock_price__isnull=True,
                    )
                ),
                name='variant_valid_stock_pricing'
            ),

            models.CheckConstraint(
                condition=(
                    Q(
                        accepts_preorders=False,
                        preorder_pricing_type__isnull=True,
                        preorder_price__isnull=True,
                        preparation_days__isnull=True,
                        daily_preorder_capacity__isnull=True,
                        preorder_min_qty__isnull=True,
                        preorder_max_qty__isnull=True,
                    )
                    |
                    Q(
                        accepts_preorders=True,
                        preorder_pricing_type='FIXED',
                        preorder_price__isnull=False,
                        preorder_price__gt=0,
                        preparation_days__isnull=False,
                        preparation_days__gt=0,
                        daily_preorder_capacity__isnull=False,
                        daily_preorder_capacity__gt=0,
                    )
                    |
                    Q(
                        accepts_preorders=True,
                        preorder_pricing_type='NEGOTIABLE',
                        preorder_price__isnull=True,
                        preparation_days__isnull=False,
                        preparation_days__gt=0,
                        daily_preorder_capacity__isnull=False,
                        daily_preorder_capacity__gt=0,
                    )
                ),
                name='variant_valid_preorder_pricing'
            ),

            models.CheckConstraint(
                condition=(
                    Q(preorder_max_qty__isnull=True)
                    |
                    Q(
                        preorder_min_qty__isnull=False,
                        preorder_min_qty__lte=F('preorder_max_qty')
                    )
                ),
                name='variant_preorder_min_lte_max'
            )
        ]

    def clean(self):
        super().clean()

        if self.has_stock and not self.stock_price:
            raise ValidationError({
                'stock_price': 'برای فروش محصول آماده، قیمت الزامی است.'
            })

        if not self.has_stock and self.stock_price is not None:
            raise ValidationError({
                'stock_price': 'برای محصول بدون موجودی آماده، قیمت آماده ثبت نکنید.'
            })

        if self.accepts_preorders:
            if not self.preparation_days:
                raise ValidationError({
                    'preparation_days': 'مدت آماده‌سازی الزامی است.'
                })

            if not self.daily_preorder_capacity:
                raise ValidationError({
                    'daily_preorder_capacity':
                        'ظرفیت تولید روزانه الزامی است.'
                })

            if not self.preorder_pricing_type:
                raise ValidationError({
                    'preorder_pricing_type':
                        'نوع قیمت پیش‌سفارش را مشخص کنید.'
                })

            if self.preorder_pricing_type == self.PricingType.FIXED:
                if not self.preorder_price:
                    raise ValidationError({
                        'preorder_price':
                            'قیمت ثابت پیش‌سفارش الزامی است.'
                    })

            elif self.preorder_pricing_type == self.PricingType.NEGOTIABLE:
                if self.preorder_price is not None:
                    raise ValidationError({
                        'preorder_price':
                            'برای قیمت توافقی نباید قیمت ثابت ثبت شود.'
                    })

        else:
            if any([
                self.preorder_pricing_type is not None,
                self.preorder_price is not None,
                self.preparation_days is not None,
                self.daily_preorder_capacity is not None,
                self.preorder_min_qty is not None,
                self.preorder_max_qty is not None,
            ]):
                raise ValidationError(
                    'وقتی پیش‌سفارش غیرفعال است، اطلاعات آن باید خالی باشد.'
                )

        if (
            self.preorder_min_qty is not None
            and self.preorder_max_qty is not None
            and self.preorder_min_qty > self.preorder_max_qty
        ):
            raise ValidationError({
                'preorder_max_qty':
                    'حداکثر تعداد باید بزرگ‌تر یا مساوی حداقل تعداد باشد.'
            })

    @property
    def ready_quantity(self):
        """موجودی آماده‌ی قابل فروش؛ برای تنوعی که محصول آماده ندارد صفر است."""

        if not self.has_stock:
            return 0

        try:
            inventory = self.inventory
        except ObjectDoesNotExist:
            return 0

        return max(0, inventory.available_quantity)

    @property
    def fixed_preorder_open(self):
        """
        سفارش ساخت همین محصول با قیمت ثابت فقط وقتی پیشنهاد می‌شود که موجودی آماده
        تمام شده باشد؛ تا وقتی آماده موجود است، خریدار همان را می‌خرد.
        """

        return (
            self.accepts_preorders
            and self.preorder_pricing_type == self.PricingType.FIXED
            and self.ready_quantity <= 0
        )

    def __str__(self):
        return self.title or f'{self.product.title} - تنوع {self.pk}'
class Inventory(models.Model):
    """
    موجودی فیزیکی هر تنوع محصول.

    این مدل فقط برای تنوع‌هایی ساخته می‌شود که has_stock=True دارند.
    """

    variant = models.OneToOneField(
        ProductVariant,
        on_delete=models.PROTECT,
        related_name='inventory',
        verbose_name='تنوع محصول'
    )

    stock_quantity = models.PositiveIntegerField(
        default=0,
        verbose_name='موجودی فیزیکی'
    )

    reserved_quantity = models.PositiveIntegerField(
        default=0,
        verbose_name='موجودی رزروشده'
    )

    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name='آخرین به‌روزرسانی'
    )

    class Meta:
        verbose_name = 'موجودی'
        verbose_name_plural = 'موجودی‌ها'

        constraints = [
            models.CheckConstraint(
                condition=Q(reserved_quantity__lte=F('stock_quantity')),
                name='inventory_reserved_lte_stock'
            ),
        ]

    def clean(self):
        super().clean()

        if self.variant_id and not self.variant.has_stock:
            raise ValidationError(
                'برای تنوعی که فروش از موجودی آماده ندارد، ثبت موجودی مجاز نیست.'
            )

        if self.reserved_quantity > self.stock_quantity:
            raise ValidationError(
                'موجودی رزروشده نمی‌تواند بیشتر از موجودی فیزیکی باشد.'
            )

    @property
    def available_quantity(self):
        return self.stock_quantity - self.reserved_quantity

    def __str__(self):
        return f'{self.variant} - موجودی: {self.stock_quantity}'


class InventoryMovement(models.Model):
    """
    تاریخچه تغییرات موجودی و رزروها.

    این سوابق پس از ثبت نباید ویرایش یا حذف شوند.
    """

    class MovementType(models.TextChoices):
        INCOMING = 'INCOMING', 'ورود موجودی'
        SALE = 'SALE', 'فروش'
        RESERVE = 'RESERVE', 'رزرو موجودی'
        RELEASE = 'RELEASE', 'آزادسازی رزرو'
        RETURN = 'RETURN', 'مرجوعی'
        ADJUSTMENT = 'ADJUSTMENT', 'اصلاح موجودی'

    inventory = models.ForeignKey(
        Inventory,
        on_delete=models.PROTECT,
        related_name='movements',
        verbose_name='موجودی'
    )

    movement_type = models.CharField(
        max_length=20,
        choices=MovementType.choices,
        verbose_name='نوع تغییر'
    )

    # تغییر موجودی فیزیکی؛ مقدار مثبت یا منفی
    stock_delta = models.IntegerField(
        default=0,
        verbose_name='تغییر موجودی فیزیکی'
    )

    # تغییر مقدار رزروشده؛ مقدار مثبت یا منفی
    reserved_delta = models.IntegerField(
        default=0,
        verbose_name='تغییر موجودی رزروشده'
    )

    stock_before = models.PositiveIntegerField(
        verbose_name='موجودی فیزیکی قبل از تغییر'
    )

    stock_after = models.PositiveIntegerField(
        verbose_name='موجودی فیزیکی بعد از تغییر'
    )

    reserved_before = models.PositiveIntegerField(
        verbose_name='موجودی رزروشده قبل از تغییر'
    )

    reserved_after = models.PositiveIntegerField(
        verbose_name='موجودی رزروشده بعد از تغییر'
    )

    reason = models.TextField(
        verbose_name='علت تغییر'
    )

    created_by = models.ForeignKey(
        'users.User',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='inventory_movements',
        verbose_name='ثبت‌کننده'
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='زمان ثبت'
    )

    class Meta:
        verbose_name = 'تغییر موجودی'
        verbose_name_plural = 'تاریخچه تغییرات موجودی'

        ordering = ['-created_at']

        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(stock_delta__gt=0)
                    | Q(stock_delta__lt=0)
                    | Q(reserved_delta__gt=0)
                    | Q(reserved_delta__lt=0)
                ),
                name='movement_has_a_change'
            ),

            models.CheckConstraint(
                condition=Q(
                    stock_after=F('stock_before') + F('stock_delta')
                ),
                name='movement_stock_snapshot_valid'
            ),

            models.CheckConstraint(
                condition=Q(
                    reserved_after=F('reserved_before') + F('reserved_delta')
                ),
                name='movement_reserved_snapshot_valid'
            ),

            models.CheckConstraint(
                condition=Q(reserved_after__lte=F('stock_after')),
                name='movement_reserved_lte_stock'
            ),
        ]

    def clean(self):
        super().clean()

        if self.stock_before + self.stock_delta != self.stock_after:
            raise ValidationError(
                'مقادیر موجودی فیزیکی قبل و بعد با تغییر ثبت‌شده مطابقت ندارند.'
            )

        if self.reserved_before + self.reserved_delta != self.reserved_after:
            raise ValidationError(
                'مقادیر موجودی رزروشده قبل و بعد با تغییر ثبت‌شده مطابقت ندارند.'
            )

        if self.reserved_after > self.stock_after:
            raise ValidationError(
                'موجودی رزروشده نمی‌تواند بیشتر از موجودی فیزیکی باشد.'
            )

        if self.stock_delta == 0 and self.reserved_delta == 0:
            raise ValidationError(
                'حداقل یکی از مقادیر موجودی یا رزرو باید تغییر کند.'
            )

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError(
                'سوابق تغییر موجودی قابل ویرایش نیستند.'
            )

        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(
            'حذف سوابق تغییر موجودی مجاز نیست.'
        )

    def __str__(self):
        return f'{self.get_movement_type_display()} - {self.inventory}'


def attribute_display_value(value):
    """مقدار یک ویژگی (محصول یا تنوع) به شکل قابل نمایش برای خریدار."""

    if value.option_id:
        return value.option.value

    if value.value_boolean is not None:
        return 'بله' if value.value_boolean else 'خیر'

    if value.value_integer is not None:
        return f'{value.value_integer:,}'

    if value.value_decimal is not None:
        number = value.value_decimal.normalize()
        return f'{number:f}'

    return (value.value_text or '').strip()


class ProductAttributeValue(models.Model):
    """
    ذخیره ویژگی‌های توصیفی مشترک یک محصول.
    این ویژگی‌ها در تنوع‌های مختلف محصول مشترک هستند.
    """

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name='attribute_values',
        verbose_name='محصول'
    )

    category_attribute = models.ForeignKey(
        CategoryAttribute,
        on_delete=models.PROTECT,
        related_name='product_values',
        verbose_name='ویژگی دسته‌بندی'
    )

    value_text = models.TextField(
        null=True,
        blank=True,
        verbose_name='مقدار متنی'
    )

    value_integer = models.BigIntegerField(
        null=True,
        blank=True,
        verbose_name='مقدار عدد صحیح'
    )

    value_decimal = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        null=True,
        blank=True,
        verbose_name='مقدار اعشاری'
    )

    value_boolean = models.BooleanField(
        null=True,
        blank=True,
        verbose_name='مقدار بله یا خیر'
    )

    option = models.ForeignKey(
        AttributeOption,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='product_values',
        verbose_name='گزینه انتخاب‌شده'
    )

    class Meta:
        verbose_name = 'مقدار ویژگی محصول'
        verbose_name_plural = 'مقادیر ویژگی محصول'

        constraints = [
            models.UniqueConstraint(
                fields=['product', 'category_attribute'],
                name='unique_product_attribute_value'
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        value_text__isnull=False,
                        value_integer__isnull=True,
                        value_decimal__isnull=True,
                        value_boolean__isnull=True,
                        option__isnull=True
                    ) |
                    Q(
                        value_text__isnull=True,
                        value_integer__isnull=False,
                        value_decimal__isnull=True,
                        value_boolean__isnull=True,
                        option__isnull=True
                    ) |
                    Q(
                        value_text__isnull=True,
                        value_integer__isnull=True,
                        value_decimal__isnull=False,
                        value_boolean__isnull=True,
                        option__isnull=True
                    ) |
                    Q(
                        value_text__isnull=True,
                        value_integer__isnull=True,
                        value_decimal__isnull=True,
                        value_boolean__isnull=False,
                        option__isnull=True
                    ) |
                    Q(
                        value_text__isnull=True,
                        value_integer__isnull=True,
                        value_decimal__isnull=True,
                        value_boolean__isnull=True,
                        option__isnull=False
                    )
                ),
                name='product_attribute_exactly_one_value'
            )
        ]

    def _normalize_blank_text(self):
        # فرم پنل مدیریت برای کادر متنِ خالی رشته خالی می‌فرستد، نه None؛
        # بدون این، ویژگی‌های عددی/گزینه‌ای «دو مقدار» حساب می‌شدند.
        if self.value_text is not None and not str(self.value_text).strip():
            self.value_text = None

    def save(self, *args, **kwargs):
        self._normalize_blank_text()
        super().save(*args, **kwargs)

    def clean(self):
        self._normalize_blank_text()
        super().clean()

        if not self.product_id or not self.category_attribute_id:
            return

        category_attribute = self.category_attribute

        if category_attribute.category_id != self.product.category_id:
            raise ValidationError(
                'این ویژگی متعلق به دسته‌بندی محصول نیست.'
            )

        if category_attribute.is_variant:
            raise ValidationError(
                'این ویژگی برای ساخت تنوع است و باید روی تنوع محصول ثبت شود.'
            )

        self._validate_value_type(category_attribute)

    def _validate_value_type(self, category_attribute):
        data_type = category_attribute.attribute.data_type

        values = {
            'TEXT': self.value_text,
            'INTEGER': self.value_integer,
            'DECIMAL': self.value_decimal,
            'BOOLEAN': self.value_boolean,
            'OPTION': self.option_id,
        }

        selected_values = [
            value for value in values.values()
            if value is not None
        ]

        if len(selected_values) != 1:
            raise ValidationError(
                'دقیقاً یک مقدار برای ویژگی باید ثبت شود.'
            )

        if values.get(data_type) is None:
            raise ValidationError(
                'نوع مقدار با نوع تعریف‌شده برای ویژگی مطابقت ندارد.'
            )

        if data_type == 'OPTION':
            if self.option.category_attribute_id != category_attribute.id:
                raise ValidationError(
                    'گزینه انتخاب‌شده متعلق به این ویژگی نیست.'
                )

    @property
    def display_value(self):
        return attribute_display_value(self)

    def __str__(self):
        return f'{self.product.title} - {self.category_attribute.attribute.name}'


class VariantAttributeValue(models.Model):
    """
    ذخیره مقادیر ویژگی‌های سازنده تنوع.
    هر تنوع می‌تواند مقادیر مستقل خود را داشته باشد.
    """

    variant = models.ForeignKey(
        ProductVariant,
        on_delete=models.CASCADE,
        related_name='attribute_values',
        verbose_name='تنوع محصول'
    )

    category_attribute = models.ForeignKey(
        CategoryAttribute,
        on_delete=models.PROTECT,
        related_name='variant_values',
        verbose_name='ویژگی دسته‌بندی'
    )

    value_text = models.TextField(
        null=True,
        blank=True,
        verbose_name='مقدار متنی'
    )

    value_integer = models.BigIntegerField(
        null=True,
        blank=True,
        verbose_name='مقدار عدد صحیح'
    )

    value_decimal = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        null=True,
        blank=True,
        verbose_name='مقدار اعشاری'
    )

    value_boolean = models.BooleanField(
        null=True,
        blank=True,
        verbose_name='مقدار بله یا خیر'
    )

    option = models.ForeignKey(
        AttributeOption,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='variant_values',
        verbose_name='گزینه انتخاب‌شده'
    )

    class Meta:
        verbose_name = 'مقدار ویژگی تنوع'
        verbose_name_plural = 'مقادیر ویژگی تنوع'

        constraints = [
            models.UniqueConstraint(
                fields=['variant', 'category_attribute'],
                name='unique_variant_attribute_value'
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        value_text__isnull=False,
                        value_integer__isnull=True,
                        value_decimal__isnull=True,
                        value_boolean__isnull=True,
                        option__isnull=True
                    ) |
                    Q(
                        value_text__isnull=True,
                        value_integer__isnull=False,
                        value_decimal__isnull=True,
                        value_boolean__isnull=True,
                        option__isnull=True
                    ) |
                    Q(
                        value_text__isnull=True,
                        value_integer__isnull=True,
                        value_decimal__isnull=False,
                        value_boolean__isnull=True,
                        option__isnull=True
                    ) |
                    Q(
                        value_text__isnull=True,
                        value_integer__isnull=True,
                        value_decimal__isnull=True,
                        value_boolean__isnull=False,
                        option__isnull=True
                    ) |
                    Q(
                        value_text__isnull=True,
                        value_integer__isnull=True,
                        value_decimal__isnull=True,
                        value_boolean__isnull=True,
                        option__isnull=False
                    )
                ),
                name='variant_attribute_exactly_one_value'
            )
        ]

    def _normalize_blank_text(self):
        # مثل ProductAttributeValue: کادر متن خالی یعنی «بدون مقدار متنی»
        if self.value_text is not None and not str(self.value_text).strip():
            self.value_text = None

    def save(self, *args, **kwargs):
        self._normalize_blank_text()
        super().save(*args, **kwargs)

    def clean(self):
        self._normalize_blank_text()
        super().clean()

        if not self.variant_id or not self.category_attribute_id:
            return

        category_attribute = self.category_attribute

        if category_attribute.category_id != self.variant.product.category_id:
            raise ValidationError(
                'این ویژگی متعلق به دسته‌بندی محصول نیست.'
            )

        if not category_attribute.is_variant:
            raise ValidationError(
                'این ویژگی توصیفی است و باید روی خود محصول ثبت شود.'
            )

        data_type = category_attribute.attribute.data_type

        values = {
            'TEXT': self.value_text,
            'INTEGER': self.value_integer,
            'DECIMAL': self.value_decimal,
            'BOOLEAN': self.value_boolean,
            'OPTION': self.option_id,
        }

        selected_values = [
            value for value in values.values()
            if value is not None
        ]

        if len(selected_values) != 1:
            raise ValidationError(
                'دقیقاً یک مقدار برای ویژگی باید ثبت شود.'
            )

        if values.get(data_type) is None:
            raise ValidationError(
                'نوع مقدار با نوع تعریف‌شده برای ویژگی مطابقت ندارد.'
            )

        if (
            data_type == 'OPTION'
            and self.option.category_attribute_id != category_attribute.id
        ):
            raise ValidationError(
                'گزینه انتخاب‌شده متعلق به این ویژگی نیست.'
            )

    @property
    def display_value(self):
        return attribute_display_value(self)

    def __str__(self):
        return (
            f'{self.variant} - '
            f'{self.category_attribute.attribute.name}'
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

class ProductionCapacity(models.Model):
    """
    ظرفیت رزروشده تولید هر تنوع محصول در یک روز مشخص.
    """

    variant = models.ForeignKey(
    ProductVariant,
    on_delete=models.PROTECT,
    related_name='production_capacities',
    verbose_name='تنوع محصول',
)

    date = models.DateField(
        verbose_name='تاریخ ارسال'
    )

    reserved_quantity = models.PositiveIntegerField(
        default=0,
        verbose_name='تعداد رزروشده'
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='تاریخ ایجاد'
    )

    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name='آخرین به‌روزرسانی'
    )

    class Meta:
        verbose_name = 'ظرفیت تولید'
        verbose_name_plural = 'ظرفیت‌های تولید'
        ordering = ['date', 'variant']

        constraints = [
            models.UniqueConstraint(
                fields=['variant', 'date'],
                name='unique_variant_production_date'
            )
        ]

    def clean(self):
        super().clean()

        if not self.variant_id:
            return

        capacity = self.variant.daily_preorder_capacity

        if not self.variant.accepts_preorders or capacity is None:
            raise ValidationError({
                'variant':
                    'برای این تنوع، ظرفیت پیش‌سفارش تعریف نشده است.'
            })

        if self.reserved_quantity > capacity:
            raise ValidationError({
                'reserved_quantity':
                    'تعداد رزروشده نمی‌تواند از ظرفیت روزانه بیشتر باشد.'
            })

    @property
    def available_quantity(self):
        capacity = self.variant.daily_preorder_capacity

        if capacity is None:
            return None

        return max(
            0,
            capacity - self.reserved_quantity
        )

    def __str__(self):
        return f'{self.variant} - {self.date}'