import re
from django.db import models
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator,MinValueValidator, MaxValueValidator
from django.utils import timezone
from core.utils.slug import generate_unique_slug
from core.utils.soft_delete import sync_soft_delete_timestamp


def validate_national_code(value):
    """اعتبارسنجی الگوریتم کد ملی ایران"""

    if not re.fullmatch(r'\d{10}', value):
        raise ValidationError('کد ملی باید شامل ۱۰ رقم باشد.')

    if len(set(value)) == 1:
        raise ValidationError('کد ملی معتبر نیست.')

    total = sum(
        int(value[i]) * (10 - i)
        for i in range(9)
    )

    remainder = total % 11
    check_digit = remainder if remainder < 2 else 11 - remainder

    if check_digit != int(value[9]):
        raise ValidationError('کد ملی معتبر نیست.')


phone_validator = RegexValidator(
    regex=r'^09\d{9}$',
    message='شماره تماس باید با 09 شروع شود و ۱۱ رقم باشد.'
)


class SellerProfile(models.Model):

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'در انتظار تأیید'
        APPROVED = 'APPROVED', 'تأیید شده'
        REJECTED = 'REJECTED', 'رد شده'
        DEACTIVATED = 'DEACTIVATED', 'غیرفعال شده'

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='seller_profile',
        verbose_name='کاربر'
    )

    # اطلاعات فروشگاه
    shop_name = models.CharField(max_length=150,verbose_name='نام فروشگاه'
    )

    slug = models.SlugField( max_length=150, unique=True, verbose_name='نامک',allow_unicode=True,
                            blank=True,null=True)

    national_code = models.CharField(max_length=10,unique=True,validators=[validate_national_code],verbose_name='کد ملی'
    )

    description = models.TextField(blank=True,verbose_name='توضیحات فروشگاه'
    )

    city = models.ForeignKey('locations.City',on_delete=models.PROTECT,related_name='seller_profiles',verbose_name='شهر')

    address = models.TextField(blank=True,verbose_name='آدرس')

    contact_phone = models.CharField(max_length=11,unique=True,validators=[phone_validator],verbose_name='شماره تماس فروشگاه')

    sample_photo=models.ImageField(upload_to='seller_samples/',blank=True,null=True,verbose_name='عکس نمونه محصول')
    # وضعیت فروشنده
    status = models.CharField(max_length=12,choices=Status.choices,default=Status.PENDING,verbose_name='وضعیت')

    rejection_reason = models.TextField(blank=True,verbose_name='دلیل رد درخواست'
    )

    approved_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='تاریخ تأیید'
    )

    # تنظیمات فروشگاه
    is_accepting_orders = models.BooleanField(
    default=False,
    verbose_name='پذیرش سفارش'
    )

    accepts_custom_orders = models.BooleanField(
    default=False,
    verbose_name='پذیرش سفارش اختصاصی'
)

    # پذیرش قرارداد همکاری فروشندگان
    agreement_version = models.CharField(
        max_length=20,
        blank=True,
        default='',
        verbose_name='نسخه‌ی قرارداد پذیرفته‌شده',
    )

    agreement_accepted_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='زمان پذیرش قرارداد',
    )

    # امتیاز فروشگاه
    rating_avg = models.DecimalField(max_digits=3,decimal_places=2,default=0,
    validators=[MinValueValidator(0),MaxValueValidator(5)],verbose_name='میانگین امتیاز')

    rating_count = models.PositiveIntegerField(default=0,verbose_name='تعداد نظرات')

    # حذف منطقی
    is_deleted = models.BooleanField(default=False,verbose_name='حذف شده'
    )

    deleted_at = models.DateTimeField(null=True,blank=True,verbose_name='تاریخ حذف'
    )

    class Meta:
        verbose_name = 'فروشنده'
        verbose_name_plural = 'فروشندگان'
        ordering = ['-id']

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = generate_unique_slug(
                SellerProfile,
                self.shop_name,
                self
            )

        # زمان تأیید، هر جا که وضعیت تأیید شود (ادمین یا کد)، ثبت می‌شود
        # و اگر درخواست به «در انتظار» یا «رد شده» برگردد، پاک می‌شود.
        approved_at_changed = False

        if self.status == self.Status.APPROVED:
            if self.approved_at is None:
                self.approved_at = timezone.now()
                approved_at_changed = True

        elif self.status in (self.Status.PENDING, self.Status.REJECTED):
            if self.approved_at is not None:
                self.approved_at = None
                approved_at_changed = True

        update_fields = kwargs.get('update_fields')
        if approved_at_changed and update_fields is not None:
            kwargs['update_fields'] = {*update_fields, 'approved_at'}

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

    @property
    def new_orders_count(self):
        """سفارش‌های پرداخت‌شده‌ای که فروشنده هنوز بررسی نکرده (برای نشان کنار منوی سفارش‌ها)."""

        if not hasattr(self, '_new_orders_count'):
            from orders.models import Order, SellerOrder

            self._new_orders_count = SellerOrder.objects.filter(
                seller=self,
                status=SellerOrder.Status.PENDING,
                order__payment_status=Order.PaymentStatus.PAID,
            ).count()

        return self._new_orders_count

    @property
    def needs_agreement(self):
        """فروشنده هنوز نسخه‌ی فعلی قرارداد همکاری را نپذیرفته است."""

        from sellers.agreement import has_current_agreement

        return not has_current_agreement(self)

    def _previous_status(self):
        if hasattr(self, '_loaded_status'):
            return self._loaded_status

        # نمونه بدون وضعیتِ بارگذاری‌شده ساخته شده (مثلاً با only)؛ از دیتابیس می‌خوانیم.
        return (
            SellerProfile.objects
            .filter(pk=self.pk)
            .values_list('status', flat=True)
            .first()
        ) or ''

    def _record_status_change(self, from_status):
        """
        ثبت تاریخچه و اعلان تغییر وضعیت.
        کسی که تغییر را انجام داده با ‎instance._changed_by‎ مشخص می‌شود (ادمین یا ویو).
        """
        from django.urls import reverse

        from core.notifications import SELLER, notify, notify_staff

        SellerStatusHistory.objects.create(
            seller=self,
            from_status=from_status,
            to_status=self.status,
            changed_by=getattr(self, '_changed_by', None),
            reason=(
                self.rejection_reason
                if self.status == self.Status.REJECTED
                else getattr(self, '_status_reason', '')
            ),
        )

        if self.status == self.Status.APPROVED:
            notify(
                self.user,
                'درخواست فروشندگی شما تأیید شد',
                f'فروشگاه «{self.shop_name}» فعال شد. از پنل فروشندگی محصولاتتان را ثبت کنید.',
                reverse('seller_dashboard'),
                audience=SELLER,
            )
        elif self.status == self.Status.REJECTED:
            notify(
                self.user,
                'درخواست فروشندگی شما رد شد',
                self.rejection_reason,
                reverse('seller_status'),
                audience=SELLER,
            )
        elif self.status == self.Status.DEACTIVATED and not self._changed_by_owner():
            reason = getattr(self, '_status_reason', '')
            notify(
                self.user,
                'حساب فروشندگی شما غیرفعال شد',
                f'دلیل: {reason}' if reason else
                'برای اطلاع از دلیل و فعال‌سازی دوباره با پشتیبانی چارسو تماس بگیرید.',
                reverse('seller_status'),
                audience=SELLER,
            )
        elif self.status == self.Status.PENDING:
            notify_staff(
                'درخواست فروشندگی جدید',
                f'فروشگاه «{self.shop_name}» منتظر بررسی است.',
                reverse('staff:seller_detail', args=[self.pk]),
            )

    def _changed_by_owner(self):
        changed_by = getattr(self, '_changed_by', None)
        return changed_by is not None and changed_by.pk == self.user_id

    def get_absolute_url(self):
        from django.urls import reverse
        return reverse('shop_detail', args=[self.pk])

    @property
    def url(self):
        return self.get_absolute_url()

    def __str__(self):
        return self.shop_name

    @property
    def is_approved(self):
        return self.status == self.Status.APPROVED and not self.is_deleted


class SellerStatusHistory(models.Model):
    """تاریخچه تغییر وضعیت فروشنده (طبق داکیومنت باید قابل پیگیری باشد)."""

    seller = models.ForeignKey(
        SellerProfile,
        on_delete=models.PROTECT,
        related_name='status_history',
        verbose_name='فروشنده',
    )

    from_status = models.CharField(
        max_length=12,
        blank=True,
        choices=SellerProfile.Status.choices,
        verbose_name='وضعیت قبلی',
    )

    to_status = models.CharField(
        max_length=12,
        choices=SellerProfile.Status.choices,
        verbose_name='وضعیت جدید',
    )

    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='seller_status_changes',
        verbose_name='تغییردهنده',
    )

    reason = models.TextField(blank=True, verbose_name='دلیل')

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='زمان')

    class Meta:
        verbose_name = 'تاریخچه وضعیت فروشنده'
        verbose_name_plural = 'تاریخچه وضعیت فروشندگان'
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'{self.seller}: {self.from_status or "—"} → {self.to_status}'

class ShippingMethod(models.Model):
    seller = models.ForeignKey(
        SellerProfile,
        on_delete=models.PROTECT,
        related_name='shipping_methods',
        verbose_name='فروشنده'
    )

    name = models.CharField(
        max_length=100,
        verbose_name='نام روش ارسال'
    )

    description = models.TextField(
        blank=True,
        verbose_name='توضیحات'
    )

    cost = models.PositiveIntegerField(
        verbose_name='هزینه ارسال (تومان)'
    )

    is_active = models.BooleanField(
        default=True,
        verbose_name='فعال'
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='تاریخ ایجاد'
    )

    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name='آخرین ویرایش'
    )

    class Meta:
        verbose_name = 'روش ارسال'
        verbose_name_plural = 'روش‌های ارسال'
        ordering = ['seller', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['seller', 'name'],
                name='unique_shipping_method_per_seller'
            )
        ]

    def __str__(self):
        return f'{self.seller.shop_name} - {self.name}'
