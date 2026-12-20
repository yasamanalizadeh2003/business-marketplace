from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q


def normalize_iban(value):
    """شبا را یکدست می‌کند: بدون فاصله و خط تیره، با حروف بزرگ و رقم انگلیسی."""

    digits = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')
    text = str(value or '').translate(digits).replace(' ', '').replace('-', '').upper()

    if text and not text.startswith('IR'):
        text = f'IR{text}'

    return text


def validate_iban(value):
    """شبای ایران: IR و ۲۴ رقم، با رقم کنترل استاندارد (mod 97)."""

    iban = normalize_iban(value)

    if len(iban) != 26 or not iban[2:].isdigit():
        raise ValidationError('شماره شبا باید IR و ۲۴ رقم باشد.')

    rearranged = iban[4:] + iban[:4]
    numeric = ''.join(str(int(ch, 36)) for ch in rearranged)

    if int(numeric) % 97 != 1:
        raise ValidationError('شماره شبا معتبر نیست؛ ارقام را دوباره بررسی کنید.')


class SellerBankAccount(models.Model):

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'در انتظار تأیید'
        VERIFIED = 'VERIFIED', 'تأییدشده'
        REJECTED = 'REJECTED', 'ردشده'

    seller = models.ForeignKey(
        'sellers.SellerProfile',
        on_delete=models.PROTECT,
        related_name='bank_accounts',
        verbose_name='فروشنده',
    )

    iban = models.CharField(max_length=26, validators=[validate_iban], verbose_name='شماره شبا')
    owner_name = models.CharField(max_length=150, verbose_name='نام صاحب حساب')
    bank_name = models.CharField(max_length=100, blank=True, verbose_name='نام بانک')

    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.PENDING,
        verbose_name='وضعیت',
    )
    rejection_reason = models.CharField(max_length=300, blank=True, verbose_name='دلیل رد')

    is_default = models.BooleanField(default=False, verbose_name='حساب پیش‌فرض')
    is_active = models.BooleanField(default=True, verbose_name='فعال')

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='زمان ثبت')

    class Meta:
        verbose_name = 'حساب بانکی فروشنده'
        verbose_name_plural = 'حساب‌های بانکی فروشندگان'
        ordering = ['-is_default', '-id']
        constraints = [
            models.UniqueConstraint(
                fields=['seller'],
                condition=Q(is_default=True, is_active=True),
                name='one_default_bank_account_per_seller',
                violation_error_message='فقط یک حساب می‌تواند پیش‌فرض باشد.',
            ),
            models.UniqueConstraint(
                fields=['seller', 'iban'],
                condition=Q(is_active=True),
                name='unique_active_iban_per_seller',
                violation_error_message='این شماره شبا قبلاً ثبت شده است.',
            ),
        ]

    def __str__(self):
        return f'{self.iban} - {self.owner_name}'

    def save(self, *args, **kwargs):
        self.iban = normalize_iban(self.iban)
        super().save(*args, **kwargs)

    @property
    def masked_iban(self):
        return f'{self.iban[:6]}…{self.iban[-4:]}' if self.iban else ''


class Payout(models.Model):
    """تسویه با فروشنده: مدیر مبلغ را به شبا واریز و با کد پیگیری ثبت می‌کند."""

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'در انتظار واریز'
        PAID = 'PAID', 'واریز شد'
        CANCELLED = 'CANCELLED', 'لغو شد'

    seller = models.ForeignKey(
        'sellers.SellerProfile',
        on_delete=models.PROTECT,
        related_name='payouts',
        verbose_name='فروشنده',
    )

    bank_account = models.ForeignKey(
        SellerBankAccount,
        on_delete=models.PROTECT,
        related_name='payouts',
        verbose_name='حساب بانکی',
    )

    # کپی اطلاعات حساب هنگام ساخت تسویه
    iban = models.CharField(max_length=26, verbose_name='شماره شبا')
    owner_name = models.CharField(max_length=150, verbose_name='نام صاحب حساب')

    amount = models.PositiveBigIntegerField(verbose_name='مبلغ (تومان)')

    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.PENDING,
        verbose_name='وضعیت',
    )

    reference = models.CharField(max_length=100, blank=True, verbose_name='کد پیگیری واریز')
    note = models.TextField(blank=True, verbose_name='توضیحات')

    seller_orders = models.ManyToManyField(
        'orders.SellerOrder',
        blank=True,
        related_name='payouts',
        verbose_name='سفارش‌های تسویه‌شده',
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_payouts',
        verbose_name='ایجادکننده',
    )

    paid_at = models.DateTimeField(null=True, blank=True, verbose_name='زمان واریز')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='زمان ثبت')

    class Meta:
        verbose_name = 'تسویه'
        verbose_name_plural = 'تسویه‌ها'
        ordering = ['-created_at', '-id']
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name='payout_amount_positive'),
            models.CheckConstraint(
                condition=~Q(status='PAID') | ~Q(reference=''),
                name='payout_paid_has_reference',
            ),
        ]

    def __str__(self):
        return f'تسویه #{self.pk} - {self.amount:,} تومان'


class LedgerEntry(models.Model):
    """
    دفتر حساب فروشنده. بستانکار (credit) یعنی طلب فروشنده بیشتر شد و بدهکار (debit)
    یعنی کم شد. ردیف‌ها هیچ‌وقت ویرایش یا حذف نمی‌شوند؛ اصلاح با ردیف برگشتی است.
    """

    class EntryType(models.TextChoices):
        SALE = 'SALE', 'فروش (طلب فروشنده)'
        COMMISSION = 'COMMISSION', 'کمیسیون چارسو'
        REFUND = 'REFUND', 'بازپرداخت به خریدار'
        COMMISSION_REVERSAL = 'COMMISSION_REVERSAL', 'برگشت کمیسیون'
        PAYOUT = 'PAYOUT', 'تسویه'
        PAYOUT_REVERSAL = 'PAYOUT_REVERSAL', 'برگشت تسویه'

    seller = models.ForeignKey(
        'sellers.SellerProfile',
        on_delete=models.PROTECT,
        related_name='ledger_entries',
        verbose_name='فروشنده',
    )

    seller_order = models.ForeignKey(
        'orders.SellerOrder',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='ledger_entries',
        verbose_name='سفارش فروشنده',
    )

    refund = models.ForeignKey(
        'disputes.Refund',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='ledger_entries',
        verbose_name='بازپرداخت',
    )

    payout = models.ForeignKey(
        Payout,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='ledger_entries',
        verbose_name='تسویه',
    )

    reverses = models.ForeignKey(
        'self',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='reversals',
        verbose_name='برگشت ردیف',
    )

    entry_type = models.CharField(max_length=20, choices=EntryType.choices, verbose_name='نوع')
    debit = models.PositiveBigIntegerField(default=0, verbose_name='بدهکار')
    credit = models.PositiveBigIntegerField(default=0, verbose_name='بستانکار')

    # هر رویداد فقط یک بار ثبت می‌شود (مثلاً «فروش سفارش ۱۲»)
    idempotency_key = models.CharField(max_length=100, unique=True, verbose_name='کلید یکتا')
    description = models.CharField(max_length=300, verbose_name='شرح')

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='ledger_entries',
        verbose_name='ثبت‌کننده',
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='زمان')

    class Meta:
        verbose_name = 'ردیف دفتر حساب'
        verbose_name_plural = 'دفتر حساب فروشندگان'
        ordering = ['-created_at', '-id']
        constraints = [
            models.CheckConstraint(
                condition=(Q(debit=0) & Q(credit__gt=0)) | (Q(credit=0) & Q(debit__gt=0)),
                name='ledger_one_side_positive',
            ),
        ]

    def __str__(self):
        return f'{self.get_entry_type_display()} - {self.credit or -self.debit:,}'

    @property
    def amount(self):
        return self.credit - self.debit
