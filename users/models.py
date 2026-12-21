
from django.db import models
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.core.validators import RegexValidator
from django.core.exceptions import ValidationError
from django.conf import settings
from django.db import models
from django.db.models import Q


phone_validator = RegexValidator(
    regex=r'^09\d{9}$',
    message='شماره موبایل باید با 09 شروع شود و 11 رقم باشد.'
)


class UserManager(BaseUserManager):
    """
    ساخت کاربر و سوپریوزر با شماره موبایل به‌جای ایمیل.
    """

    use_in_migrations = True

    def _create_user(self, phone_number, password, **extra_fields):
        if not phone_number:
            raise ValueError('شماره موبایل الزامی است.')

        phone_number = str(phone_number).translate(
            str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')
        )

        phone_validator(phone_number)

        extra_fields.pop('username', None)

        user = self.model(
            phone_number=phone_number,
            username=phone_number,
            **extra_fields
        )

        user.set_password(password)
        user.save(using=self._db)

        return user

    def create_user(self, phone_number, password=None, **extra_fields):
        if not password:
            raise ValueError('رمز عبور الزامی است.')
        extra_fields.setdefault('is_staff', False)
        extra_fields.setdefault('is_superuser', False)

        return self._create_user(
            phone_number,
            password,
            **extra_fields
        )

    def create_superuser(self, phone_number, password=None, **extra_fields):
        
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('is_active', True)
        if extra_fields.get('is_active') is not True:
            raise ValueError('سوپریوزر باید is_active=True داشته باشد.')

        if extra_fields.get('is_staff') is not True:
            raise ValueError('سوپریوزر باید is_staff=True داشته باشد.')

        if extra_fields.get('is_superuser') is not True:
            raise ValueError('سوپریوزر باید is_superuser=True داشته باشد.')

        return self._create_user(
            phone_number,
            password,
            **extra_fields
        )


class User(AbstractUser):

    # حذف کامل فیلد ایمیل به ارث رسیده از AbstractUser
    email = None

    phone_number = models.CharField(
        max_length=11,
        unique=True,
        validators=[phone_validator],
        verbose_name='شماره موبایل'
    )

    USERNAME_FIELD = 'phone_number'
    REQUIRED_FIELDS = []

    objects = UserManager()

    class Meta:
        verbose_name = 'کاربر'
        verbose_name_plural = 'کاربران'

    def save(self, *args, **kwargs):
        self.username = self.phone_number
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.first_name} {self.last_name}'.strip() or self.phone_number

    @property
    def is_seller(self):
        profile = getattr(self, 'seller_profile', None)
        return bool(profile and not profile.is_deleted)

    @property
    def is_approved_seller(self):
        profile = getattr(self, 'seller_profile', None)
        return bool(profile and profile.is_approved)


class CustomerProfile(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='customer_profile',
        verbose_name='کاربر'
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
        verbose_name = 'پروفایل مشتری'
        verbose_name_plural = 'پروفایل‌های مشتریان'

    def __str__(self):
        return f'پروفایل {self.user}'


class CustomerAddress(models.Model):
    profile = models.ForeignKey(
        CustomerProfile,
        on_delete=models.CASCADE,
        related_name='addresses',
        verbose_name='پروفایل مشتری'
    )

    title = models.CharField(
        max_length=50,
        verbose_name='عنوان آدرس'
    )

    city = models.ForeignKey(
        'locations.City',
        on_delete=models.PROTECT,
        related_name='customer_addresses',
        verbose_name='شهر'
    )

    address = models.TextField(
        verbose_name='آدرس کامل'
    )

    postal_code = models.CharField(
        max_length=10,
        blank=True,
        verbose_name='کد پستی'
    )

    plaque = models.CharField(
        max_length=20,
        blank=True,
        verbose_name='پلاک'
    )

    unit = models.CharField(
        max_length=20,
        blank=True,
        verbose_name='واحد'
    )

    is_default = models.BooleanField(
        default=False,
        verbose_name='آدرس پیش‌فرض'
    )

    is_active = models.BooleanField(
        default=True,
        verbose_name='فعال'
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='تاریخ ثبت'
    )

    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name='آخرین به‌روزرسانی'
    )

    class Meta:
        verbose_name = 'آدرس مشتری'
        verbose_name_plural = 'آدرس‌های مشتریان'
        ordering = ['-is_default', '-id']

        constraints = [
            models.UniqueConstraint(
                fields=['profile'],
                condition=Q(is_default=True, is_active=True),
                name='unique_active_default_address'
            )
        ]

    def __str__(self):
        return f'{self.title} - {self.profile.user}'

    @staticmethod
    def make_title(address_text, city=None):
        """
        عنوان کوتاه از روی خود آدرس (خریدار دیگر عنوانی مثل «خانه» وارد نمی‌کند).
        مثلاً «خیابان آزادی، کوچه یک» یا اگر آدرس خالی بود نام شهر.
        """

        text = ' '.join((address_text or '').split())

        if not text:
            return (getattr(city, 'name', '') or 'آدرس')[:50]

        return text if len(text) <= 50 else text[:47].rstrip(' ،,') + '…'

    def save(self, *args, **kwargs):
        if not (self.title or '').strip():
            self.title = self.make_title(self.address, self.city if self.city_id else None)

            update_fields = kwargs.get('update_fields')
            if update_fields is not None and 'title' not in update_fields:
                kwargs['update_fields'] = list(update_fields) + ['title']

        super().save(*args, **kwargs)
    
