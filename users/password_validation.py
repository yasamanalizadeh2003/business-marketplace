"""
قوانین رمز عبور با پیام‌های فارسی و یکدست.

جنگو ۶.۱ برای بعضی از پیام‌های رمز عبور (مثلاً «رمز کوتاه است») هنوز ترجمه‌ی
فارسی ندارد و پیام انگلیسی کنار پیام فارسی نمایش داده می‌شد. این کلاس‌ها همان
قوانین جنگو هستند، فقط پیامشان فارسی است.
"""

from django.contrib.auth import password_validation as base

MIN_LENGTH = 8
FA_DIGITS = str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹')


def _fa(number):
    return str(number).translate(FA_DIGITS)


# قوانینی که به کاربر نشان داده می‌شود؛ هم‌خوان با AUTH_PASSWORD_VALIDATORS در settings.
PASSWORD_RULES = (
    f'دست‌کم {_fa(MIN_LENGTH)} نویسه داشته باشد (حرف، عدد یا نشانه).',
    'فقط عدد نباشد.',
    'از رمزهای رایج و ساده نباشد؛ مثل 12345678 یا password.',
    'شبیه نام، نام خانوادگی یا شماره موبایل شما نباشد.',
)

PASSWORD_HINT = f'دست‌کم {_fa(MIN_LENGTH)} نویسه، ترکیبی از حرف و عدد.'


class UserAttributeSimilarityValidator(base.UserAttributeSimilarityValidator):
    def __init__(self, user_attributes=('phone_number', 'first_name', 'last_name'), max_similarity=0.7):
        super().__init__(user_attributes=user_attributes, max_similarity=max_similarity)

    def get_error_message(self):
        return 'رمز عبور خیلی شبیه %(verbose_name)s شماست.'

    def get_help_text(self):
        return PASSWORD_RULES[3]


class MinimumLengthValidator(base.MinimumLengthValidator):
    def __init__(self, min_length=MIN_LENGTH):
        super().__init__(min_length=min_length)

    def get_error_message(self):
        return f'رمز عبور کوتاه است؛ باید دست‌کم {_fa(self.min_length)} نویسه داشته باشد.'

    def get_help_text(self):
        return f'دست‌کم {_fa(self.min_length)} نویسه داشته باشد (حرف، عدد یا نشانه).'


class CommonPasswordValidator(base.CommonPasswordValidator):
    def get_error_message(self):
        return 'این رمز عبور خیلی رایج است و راحت حدس زده می‌شود.'

    def get_help_text(self):
        return PASSWORD_RULES[2]


class NumericPasswordValidator(base.NumericPasswordValidator):
    def get_error_message(self):
        return 'رمز عبور نباید فقط عدد باشد.'

    def get_help_text(self):
        return PASSWORD_RULES[1]
