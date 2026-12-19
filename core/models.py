
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import models


class PlatformSetting(models.Model):
    commission_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        validators=[
            MinValueValidator(0),
            MaxValueValidator(100),
        ],
        verbose_name='درصد کمیسیون سراسری',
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
        ]

    def __str__(self):
        return f'تنظیمات چارسو - کمیسیون {self.commission_rate}%'
