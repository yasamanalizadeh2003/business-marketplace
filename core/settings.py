"""
تنظیمات چارسو.

همه چیزهایی که بین سیستم شما و سرور فرق دارد از فایل .env خوانده می‌شود
(نمونه کامل: .env.example). راهنمای راه‌اندازی روی سرور: DEPLOY.md
"""

import sys
from pathlib import Path

from dotenv import load_dotenv

from core.env import env_bool, env_int, env_list, env_path, env_str

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")


# امنیت پایه
# --------------------------------------------------

SECRET_KEY = env_str("DJANGO_SECRET_KEY")

if not SECRET_KEY:
    raise RuntimeError("DJANGO_SECRET_KEY در فایل .env تنظیم نشده است.")

# پیش‌فرض خاموش است؛ روی سیستم خودتان در .env بنویسید DEBUG=True
DEBUG = env_bool("DEBUG", False)

# دامنه‌های سایت، با کاما: charsoo.ir,www.charsoo.ir
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]")

# فقط اگر فرم‌ها از دامنه یا پورت دیگری ارسال می‌شوند لازم است: https://charsoo.ir
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")


# Application definition

INSTALLED_APPS = [
    # پنل مدیریت با تنظیمات چارسو (core/admin_site.py)
    'core.admin_site.CharsooAdminConfig',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'core',
'users',
'locations',
'sellers',
'products',
'cart',
  'orders',
    'custom_orders',
    'reviews',
    'disputes',
    'finance',
    'staff_panel',

    'tailwind',
    'theme',
    'widget_tweaks',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'core.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        # فقط برای بازنویسی چند قالب پنل مدیریت (templates/admin)
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'core.context_processors.notifications',
                'core.context_processors.site',
                'core.context_processors.payment',
                'staff_panel.context_processors.staff_counts',
                'users.context_processors.buyer_panel',
                'cart.context_processors.cart_badge',
            ],
            # نام فروشگاه همه‌جا با «فروشگاه» در ابتدا: {{ seller.shop_name|shop }}
            'builtins': ['core.templatetags.shop_tags'],
        },
    },
]

WSGI_APPLICATION = 'core.wsgi.application'


# Database
# https://docs.djangoproject.com/en/6.1/ref/settings/#databases

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env_str("DB_NAME"),
        "USER": env_str("DB_USER"),
        "PASSWORD": env_str("DB_PASSWORD"),
        "HOST": env_str("DB_HOST"),
        "PORT": env_str("DB_PORT"),
        # نگه داشتن اتصال به پایگاه داده بین درخواست‌ها (ثانیه)؛ روی سرور ۶۰ مناسب است
        "CONN_MAX_AGE": env_int("DB_CONN_MAX_AGE", 0),
        "CONN_HEALTH_CHECKS": True,
    }
}


# Password validation
# https://docs.djangoproject.com/en/6.1/ref/settings/#auth-password-validators

# فقط هنگام «manage.py test»: رمزنگاری سریع برای کاربرهای آزمایشی تا تست‌ها چند برابر
# سریع‌تر اجرا شوند. روی سایت واقعی هیچ اثری ندارد.
if len(sys.argv) > 1 and sys.argv[1] == 'test':
    PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']

# همان قوانین جنگو با پیام‌های فارسی (users/password_validation.py)
AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'users.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'users.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'users.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'users.password_validation.NumericPasswordValidator',
    },
]


# Internationalization
# https://docs.djangoproject.com/en/6.1/topics/i18n/

LANGUAGE_CODE = 'fa-ir'

TIME_ZONE = 'Asia/Tehran'

USE_I18N = True
USE_TZ = True

# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/6.1/howto/static-files/

STATIC_URL = 'static/'

# collectstatic همه فایل‌های ثابت را اینجا جمع می‌کند تا وب‌سرور (nginx/Caddy) سرو کند
STATIC_ROOT = env_path('DJANGO_STATIC_ROOT', BASE_DIR / 'staticfiles')

# روی سرور True: نام فایل‌ها هش می‌گیرد و مرورگر نسخه قدیمی CSS را نگه نمی‌دارد.
# (بعد از روشن کردن، collectstatic لازم است.)
STATIC_MANIFEST = env_bool('DJANGO_STATIC_MANIFEST', False)

STORAGES = {
    'default': {
        'BACKEND': 'django.core.files.storage.FileSystemStorage',
    },
    'staticfiles': {
        'BACKEND': (
            'django.contrib.staticfiles.storage.ManifestStaticFilesStorage'
            if STATIC_MANIFEST
            else 'django.contrib.staticfiles.storage.StaticFilesStorage'
        ),
    },
}


# Email
# https://docs.djangoproject.com/en/6.1/topics/email/#topic-email-configuration

# چارسو فعلاً ایمیلی نمی‌فرستد. برای ارسال واقعی (مثلاً بعداً بازیابی رمز با ایمیل)
# EMAIL_HOST و بقیه را در .env بگذارید. در حالت توسعه ایمیل‌ها فقط در ترمینال چاپ می‌شوند.
if DEBUG and not env_str('EMAIL_HOST'):
    MAILERS = {
        'default': {
            'BACKEND': 'django.core.mail.backends.console.EmailBackend',
        },
    }
else:
    MAILERS = {
        'default': {
            'BACKEND': 'django.core.mail.backends.smtp.EmailBackend',
            'OPTIONS': {
                'host': env_str('EMAIL_HOST', 'localhost'),
                'port': env_int('EMAIL_PORT', 25),
                'username': env_str('EMAIL_HOST_USER') or None,
                'password': env_str('EMAIL_HOST_PASSWORD') or None,
                'use_tls': env_bool('EMAIL_USE_TLS', False),
            },
        },
    }

DEFAULT_FROM_EMAIL = env_str('DEFAULT_FROM_EMAIL', 'no-reply@localhost')

TAILWIND_APP_NAME = 'theme'

AUTH_USER_MODEL = 'users.User'
AUTHENTICATION_BACKENDS = [
    'users.backends.PhoneNumberBackend',
    'django.contrib.auth.backends.ModelBackend',
]
LOGIN_URL = 'users:login'
LOGIN_REDIRECT_URL = 'home'
LOGOUT_REDIRECT_URL = 'home'

MEDIA_URL = '/media/'
MEDIA_ROOT = env_path('DJANGO_MEDIA_ROOT', BASE_DIR / 'media')

# فایل‌های خصوصی (مثل عکس‌های درخواست سفارش اختصاصی) آدرس عمومی ندارند
# و فقط بعد از بررسی دسترسی نمایش داده می‌شوند. نباید داخل MEDIA_ROOT باشد.
PRIVATE_MEDIA_ROOT = env_path('DJANGO_PRIVATE_MEDIA_ROOT', BASE_DIR / 'private_media')

# پرداخت
# PAYMENT_GATEWAY: fake (درگاه آزمایشی داخلی، فقط با DEBUG=True)، zarinpal، یا none (بدون درگاه؛ فقط واریز به کارت)
PAYMENT_GATEWAY = env_str('PAYMENT_GATEWAY', 'fake' if DEBUG else 'zarinpal')
ZARINPAL_MERCHANT_ID = env_str('ZARINPAL_MERCHANT_ID')
# پیش‌فرض: در حالت توسعه sandbox و در حالت واقعی درگاه اصلی
ZARINPAL_SANDBOX = env_bool('ZARINPAL_SANDBOX', DEBUG)

# واریز به کارت: روش پرداخت و شماره کارت در پنل مدیریت (تنظیمات) انتخاب می‌شود
CARD_PAYMENT_MINUTES = 60          # مهلت واریز و ثبت رسید بعد از ثبت سفارش
CARD_RETRY_HOURS = 24              # فرصت دوباره‌ی خریدار وقتی مدیر رسید را تأیید نمی‌کند
CARD_LATE_RECEIPT_DAYS = 7         # تا چند روز بعد از منقضی شدن سفارش می‌شود رسیدِ جامانده را فرستاد
CARD_DAILY_LIMIT = 15_000_000      # سقف روزانه‌ی کارت‌به‌کارت از هر کارت (تومان)؛ فقط برای راهنمایی خریدار، سال ۱۴۰۵

# سفارش اختصاصی
CUSTOM_ORDER_SELLER_RESPONSE_HOURS = 24   # مهلت پاسخ فروشنده به درخواست
CUSTOM_ORDER_PAYMENT_HOURS = 24           # مهلت پرداخت خریدار بعد از پذیرش فروشنده
CUSTOM_ORDER_MAX_LEAD_DAYS = 60           # دورترین تاریخ تحویلی که خریدار می‌تواند انتخاب کند
CUSTOM_ORDER_MAX_OPEN_PER_SELLER = 3      # سقف درخواست باز هر خریدار از یک فروشگاه

# پشتیبانی: تا چند روز بعد از ارسال، خریدار می‌تواند برای مشکل سفارش درخواست بدهد
DISPUTE_WINDOW_DAYS = 14    # تا چند روز بعد از ارسال، خریدار می‌تواند برای مشکل سفارش درخواست پشتیبانی بدهد

# حساب فروشندگان و تسویه
FINANCE_HOLDING_DAYS = 0           # سهم فروشنده تا چند روز بعد از ارسال نگه داشته می‌شود (۰ = بلافاصله قابل تسویه)
FINANCE_PAYOUT_MIN_AMOUNT = 100000 # حداقل مبلغ تسویه (تومان)


# آدرس پنل مدیریت؛ روی سرور یک مسیر غیرقابل‌حدس بگذارید تا ربات‌ها کمتر سراغش بروند
ADMIN_URL = env_str('DJANGO_ADMIN_URL', 'admin/').strip('/') + '/'

# Alpine.js: پیش‌فرض از CDN. اگر فایل را در theme/static/vendor/alpinejs/alpine.min.js
# گذاشته‌اید (راهنما در DEPLOY.md)، ALPINE_JS_LOCAL=True تا به CDN وابسته نباشید.
ALPINE_JS_LOCAL = env_bool('ALPINE_JS_LOCAL', False)
ALPINE_JS_CDN = 'https://cdn.jsdelivr.net/npm/alpinejs@3.14.1/dist/cdn.min.js'


# HTTPS و پشت پروکسی (nginx یا Caddy)
# --------------------------------------------------
# روی سرور، بعد از گرفتن گواهی HTTPS، در .env بنویسید DJANGO_HTTPS=True
# (python manage.py check --deploy اگر خاموش باشد هشدار می‌دهد.)
HTTPS = env_bool('DJANGO_HTTPS', False)

if HTTPS:
    # وب‌سرور جلویی باید X-Forwarded-Proto را بفرستد (Caddy خودش می‌فرستد؛ nginx: DEPLOY.md)
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    # اول با یک ساعت شروع کنید؛ وقتی از HTTPS مطمئن شدید، 31536000 (یک سال)
    SECURE_HSTS_SECONDS = env_int('DJANGO_HSTS_SECONDS', 3600)
    SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool('DJANGO_HSTS_INCLUDE_SUBDOMAINS', False)
    SECURE_HSTS_PRELOAD = False


# لاگ‌ها (روی سرور در journalctl دیده می‌شوند)
# --------------------------------------------------

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'simple': {
            'format': '{asctime} {levelname} {name}: {message}',
            'style': '{',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'simple',
        },
        'null': {
            'class': 'logging.NullHandler',
        },
    },
    'root': {
        'handlers': ['console'],
        'level': env_str('DJANGO_LOG_LEVEL', 'WARNING'),
    },
    'loggers': {
        # خطاهای ۵۰۰ با جزئیات کامل
        'django.request': {
            'handlers': ['console'],
            'level': 'ERROR',
            'propagate': False,
        },
        # درخواست ربات‌ها با دامنه اشتباه؛ فقط شلوغی لاگ است
        'django.security.DisallowedHost': {
            'handlers': ['null'],
            'propagate': False,
        },
    },
}
