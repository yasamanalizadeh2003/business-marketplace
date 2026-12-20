"""
خواندن تنظیمات از متغیرهای محیطی (فایل .env).

مقدار خالی مثل «تنظیم‌نشده» حساب می‌شود تا یک خط خالی در .env مقدار پیش‌فرض را خراب نکند.
"""

import os
from pathlib import Path

TRUE_VALUES = {'1', 'true', 'yes', 'on'}
FALSE_VALUES = {'0', 'false', 'no', 'off'}


def _raw(name):
    value = os.getenv(name)

    if value is None:
        return None

    value = value.strip()
    return value or None


def env_str(name, default=''):
    value = _raw(name)
    return default if value is None else value


def env_bool(name, default=False):
    value = _raw(name)

    if value is None:
        return default

    lowered = value.lower()

    if lowered in TRUE_VALUES:
        return True

    if lowered in FALSE_VALUES:
        return False

    raise ValueError(f'{name} باید True یا False باشد، نه «{value}».')


def env_int(name, default=0):
    value = _raw(name)

    if value is None:
        return default

    try:
        return int(value)
    except ValueError:
        raise ValueError(f'{name} باید عدد صحیح باشد، نه «{value}».') from None


def env_list(name, default=''):
    value = _raw(name)
    source = default if value is None else value
    return [item.strip() for item in source.split(',') if item.strip()]


def env_path(name, default):
    value = _raw(name)
    return Path(value) if value else Path(default)
