"""شماره کارت و شبا: یکدست کردن، بررسی و نمایش."""

from django.core.exceptions import ValidationError

DIGITS = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')


def _compact(value):
    return ''.join(str(value or '').translate(DIGITS).replace('-', ' ').split())


# --------------------------------------------------
# شماره کارت
# --------------------------------------------------

def normalize_card(value):
    """با رقم انگلیسی و بدون فاصله و خط تیره‌ای که کاربر بین رقم‌ها نوشته است."""

    return _compact(value)


def validate_card(value):
    """
    کارت بانکی ایران: ۱۶ رقم با رقم کنترل درست (الگوریتم Luhn).
    رقم کنترل جلوی بیشتر اشتباه‌های تایپی را می‌گیرد تا پول به کارت دیگری نرود.
    """

    number = normalize_card(value)

    if len(number) != 16 or not (number.isascii() and number.isdigit()):
        raise ValidationError('شماره کارت باید ۱۶ رقم باشد.')

    total = 0

    for index, digit in enumerate(map(int, number)):
        if index % 2 == 0:
            digit = digit * 2 - 9 if digit > 4 else digit * 2

        total += digit

    if total % 10 or len(set(number)) == 1:
        raise ValidationError('شماره کارت معتبر نیست؛ رقم‌ها را دوباره بررسی کنید.')


def group_card(value):
    """1234567890123452 ← 1234 5678 9012 3452"""

    number = normalize_card(value)
    return ' '.join(number[start:start + 4] for start in range(0, len(number), 4))


def mask_card(value):
    """شماره‌ی کارت بدون شش رقم میانی: 123456******3452"""

    number = normalize_card(value)

    if len(number) != 16:
        return number

    return f'{number[:6]}******{number[-4:]}'


# --------------------------------------------------
# شبا
# --------------------------------------------------

def normalize_iban(value):
    """شبا را یکدست می‌کند: بدون فاصله و خط تیره، با حروف بزرگ و رقم انگلیسی."""

    text = _compact(value).upper()

    if text and not text.startswith('IR'):
        text = f'IR{text}'

    return text


def validate_iban(value):
    """شبای ایران: IR و ۲۴ رقم، با رقم کنترل استاندارد (mod 97)."""

    iban = normalize_iban(value)

    if len(iban) != 26 or not (iban.isascii() and iban[2:].isdigit()):
        raise ValidationError('شماره شبا باید IR و ۲۴ رقم باشد.')

    rearranged = iban[4:] + iban[:4]
    numeric = ''.join(str(int(ch, 36)) for ch in rearranged)

    if int(numeric) % 97 != 1:
        raise ValidationError('شماره شبا معتبر نیست؛ ارقام را دوباره بررسی کنید.')


def group_iban(value):
    """IR062960000000100324200001 ← IR06 2960 0000 0010 0324 2000 01"""

    iban = normalize_iban(value)
    return ' '.join(iban[start:start + 4] for start in range(0, len(iban), 4))
