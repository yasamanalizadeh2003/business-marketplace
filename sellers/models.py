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
        super().save(*args, **kwargs)

    def __str__(self):
        return self.shop_name
    @property
    def is_approved(self):
        return self.status == self.Status.APPROVED and not self.is_deleted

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