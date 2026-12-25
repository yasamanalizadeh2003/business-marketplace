
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import models

from core.banking import validate_card, validate_iban


class PlatformSetting(models.Model):

    class PaymentMethod(models.TextChoices):
        GATEWAY = 'GATEWAY', 'درگاه پرداخت آنلاین'
        CARD = 'CARD', 'واریز به کارت'

    commission_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        validators=[
            MinValueValidator(0),
            MaxValueValidator(100),
        ],
        verbose_name='درصد کمیسیون سراسری',
    )

    # پرداخت خریداران: درگاه آنلاین، یا واریز به کارت چارسو با تأیید مدیر
    payment_method = models.CharField(
        max_length=10,
        choices=PaymentMethod.choices,
        default=PaymentMethod.GATEWAY,
        verbose_name='روش پرداخت خریداران',
    )

    card_number = models.CharField(
        max_length=16,
        blank=True,
        validators=[validate_card],
        verbose_name='شماره کارت چارسو',
    )

    card_owner = models.CharField(max_length=100, blank=True, verbose_name='نام صاحب کارت')

    card_bank = models.CharField(max_length=50, blank=True, verbose_name='نام بانک')

    # کارت‌به‌کارت سقف روزانه دارد؛ مبلغ بیشتر را خریدار به این شبا انتقال می‌دهد
    card_iban = models.CharField(
        max_length=26,
        blank=True,
        validators=[validate_iban],
        verbose_name='شبای چارسو',
    )

    singleton_key = models.PositiveSmallIntegerField(
        default=1,
        unique=True,
        editable=False,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name='آخرین به‌روزرسانی',
    )

    class Meta:
        verbose_name = 'تنظیمات چارسو'
        verbose_name_plural = 'تنظیمات چارسو'
        constraints = [
            models.CheckConstraint(
                condition=models.Q(singleton_key=1),
                name='platform_setting_singleton_key_one',
            ),
            models.CheckConstraint(
                condition=(
                    ~models.Q(payment_method='CARD')
                    | (~models.Q(card_number='') & ~models.Q(card_owner=''))
                ),
                name='card_payment_needs_a_card',
                violation_error_message='برای واریز به کارت، شماره کارت و نام صاحب کارت لازم است.',
            ),
        ]

    def __str__(self):
        return f'تنظیمات چارسو - کمیسیون {self.commission_rate}%'


class Notification(models.Model):
    """اعلان داخل سایت برای کاربر (فروشنده، خریدار یا مدیر)."""

    class Audience(models.TextChoices):
        BUYER = 'BUYER', 'خریدار'
        SELLER = 'SELLER', 'فروشنده'
        ADMIN = 'ADMIN', 'مدیر'

    user = models.ForeignKey(
        'users.User',
        on_delete=models.CASCADE,
        related_name='notifications',
        verbose_name='کاربر',
    )

    audience = models.CharField(
        max_length=10,
        choices=Audience.choices,
        default=Audience.BUYER,
        verbose_name='مخاطب',
    )

    title = models.CharField(max_length=200, verbose_name='عنوان')

    message = models.TextField(blank=True, verbose_name='متن')

    link = models.CharField(max_length=300, blank=True, verbose_name='لینک')

    is_read = models.BooleanField(default=False, verbose_name='خوانده شده')

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='زمان')

    class Meta:
        verbose_name = 'اعلان'
        verbose_name_plural = 'اعلان‌ها'
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(fields=['user', 'is_read'], name='notification_user_read_idx'),
        ]

    def __str__(self):
        return f'{self.title} - {self.user}'
