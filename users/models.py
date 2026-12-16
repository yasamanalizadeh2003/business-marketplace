from django.db import models
from django.contrib.auth.models import AbstractUser
from django.core.validators import RegexValidator

# Create your models here.

class User(AbstractUser):

    phone_validator = RegexValidator(
        regex=r'^09\d{9}$',
        message='شماره موبایل باید با 09 شروع شود و 11 رقم باشد.'
    )


    phone_number = models.CharField(
        max_length=11,
        unique=True,
        validators=[phone_validator],
        verbose_name='شماره موبایل'
    )
    REQUIRED_FIELDS = ['email', 'phone_number']

    class Meta:
        verbose_name = 'کاربر'
        verbose_name_plural = 'کاربران'

    def save(self, *args, **kwargs):
        # username همیشه با شماره موبایل یکی می‌شود تا خالی و تکراری نباشد
        self.username = self.phone_number
        super().save(*args, **kwargs)     

    def __str__(self):
        return f'{self.first_name} {self.last_name}'
    @property
    def is_seller(self):
        profile = getattr(self, 'seller_profile', None)
        return bool(profile and not profile.is_deleted)

    @property
    def is_approved_seller(self):
        profile = getattr(self, 'seller_profile', None)
        return bool(profile and profile.is_approved)
