# چارسو

بازار آنلاین کسب‌وکارهای خانگی: فروشنده‌های خانگی فروشگاه می‌سازند و محصول آماده یا سفارشی می‌فروشند، خریدارها از چند فروشگاه در یک سبد خرید می‌کنند و چارسو پول را تا تحویل نگه می‌دارد.

## امکانات

**خریدار:** ثبت‌نام با شماره موبایل، آدرس‌ها، سبد خرید چندفروشگاهی، بسته‌بندی هدیه، پرداخت (زرین‌پال)، پیگیری سفارش و کد رهگیری، درخواست سفارش اختصاصی، نظر و امتیاز، اعتراض و بازپرداخت، اعلان‌ها.

**فروشنده:** درخواست فروشندگی، پنل فروشنده (محصولات با موجودی یا ظرفیت تولید، سفارش‌ها و تغییر وضعیت، روش‌های ارسال، سفارش اختصاصی، اعتراض‌ها، نظرات)، صفحه عمومی فروشگاه، درآمد و تسویه (دوره نگهداری، شبا، واریزها).

**مدیر:** تأیید فروشنده و محصول (با ثبت دلیل رد)، کمیسیون، رسیدگی به اعتراض، بازپرداخت، تأیید حساب بانکی و تسویه با فروشنده.

## فناوری

Django 6.1 · Python 3.12+ · PostgreSQL · Tailwind CSS (فایل ساخته‌شده در `theme/static/css/dist`) · Alpine.js · تاریخ شمسی

## راه‌اندازی روی سیستم خودتان (ویندوز)

۱. در PostgreSQL (مثلاً با pgAdmin) یک پایگاه داده به نام `marketplace_db` بسازید.

۲. پروژه را بگیرید و آماده کنید:

```bat
git clone https://github.com/yasamanalizadeh2003/business-marketplace.git core
cd core
python -m venv ..\venv
..\venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

۳. فایل `.env` را باز کنید و دست‌کم `DJANGO_SECRET_KEY` و `DB_PASSWORD` را بنویسید. روی سیستم خودتان `DEBUG=True` بماند.

۴. ساخت جدول‌ها، داده پایه و کاربر مدیر:

```bat
python manage.py migrate
python manage.py setup_charsoo
python manage.py createsuperuser
python manage.py runserver
```

سایت: `http://127.0.0.1:8000` — پنل مدیریت: `http://127.0.0.1:8000/admin/`

`setup_charsoo` تنظیمات کمیسیون (پیش‌فرض ۱۰٪) و ۳۱ استان با مرکزشان را می‌سازد و اجرای دوباره‌اش بی‌خطر است.

### پرداخت در حالت توسعه

با `DEBUG=True` و `PAYMENT_GATEWAY=fake` یک درگاه آزمایشی داخلی باز می‌شود که می‌توانید پرداخت موفق یا ناموفق را انتخاب کنید. برای آزمایش زرین‌پال: `PAYMENT_GATEWAY=zarinpal`، `ZARINPAL_SANDBOX=True` و یک `ZARINPAL_MERCHANT_ID`.

## تست‌ها

```bat
python manage.py test users products sellers cart orders core custom_orders reviews disputes finance
```

## کارهای زمان‌بندی‌شده

| دستور | کار | چند وقت یک بار |
|---|---|---|
| `python manage.py release_expired_orders` | آزاد کردن موجودی سفارش‌های پرداخت‌نشده، منقضی کردن درخواست‌های اختصاصی بی‌پاسخ، تأیید خودکار تحویل ۱۰ روز بعد از ارسال، پایان دوره نگهداری پول | هر ۵ تا ۱۰ دقیقه |
| `python manage.py create_payouts` | ساخت تسویه برای فروشندگانی که مانده کافی و حساب تأییدشده دارند | هفته‌ای یک بار (یا دکمه پنل مدیریت) |

روی ویندوز، `run_expired_orders.bat` را با Task Scheduler زمان‌بندی کنید. روی سرور: `deploy/crontab.example`.

## تنظیمات (.env)

نمونه کامل با توضیح: `.env.example`. مهم‌ترین‌ها:

| متغیر | توضیح |
|---|---|
| `DJANGO_SECRET_KEY` | کلید مخفی؛ اجباری |
| `DEBUG` | روی سیستم خودتان `True`، روی سرور `False` (پیش‌فرض `False`) |
| `DJANGO_ALLOWED_HOSTS` | دامنه‌های سایت با کاما |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | اتصال PostgreSQL |
| `PAYMENT_GATEWAY` | `fake` (فقط توسعه) یا `zarinpal` |
| `ZARINPAL_MERCHANT_ID`, `ZARINPAL_SANDBOX` | تنظیم زرین‌پال |
| `DJANGO_HTTPS`, `DJANGO_STATIC_MANIFEST`, `DJANGO_*_ROOT`, `DJANGO_ADMIN_URL` | فقط روی سرور؛ `DEPLOY.md` |

قانون‌های کسب‌وکار (کمیسیون فقط روی کالا، قابل تسویه شدن سهم فروشنده بلافاصله پس از ارسال، مهلت‌های سفارش اختصاصی و ...) در انتهای `core/settings.py` هستند.

## ساختار پروژه

| اپ | کار |
|---|---|
| `core` | صفحه اصلی، تنظیمات کمیسیون، اعلان‌ها، تاریخ شمسی، صفحه‌های خطا |
| `users` | کاربر با شماره موبایل، حساب کاربری، آدرس‌ها |
| `locations` | استان و شهر |
| `sellers` | فروشنده، پنل فروشنده، صفحه فروشگاه، روش‌های ارسال |
| `products` | محصول، تنوع، موجودی و ظرفیت تولید، بررسی مدیر |
| `cart` | سبد خرید و بسته‌بندی هدیه |
| `orders` | سفارش، پرداخت (درگاه‌ها)، گردش وضعیت سفارش فروشنده |
| `custom_orders` | درخواست سفارش اختصاصی و تبدیل آن به سفارش |
| `reviews` | نظر و امتیاز محصول و فروشنده |
| `disputes` | اعتراض، گفت‌وگو، بازپرداخت |
| `finance` | دفتر حساب فروشنده، دوره نگهداری، حساب بانکی، تسویه |
| `theme` | قالب پایه و فایل‌های Tailwind |

## راه‌اندازی روی سرور

راهنمای قدم‌به‌قدم (Ubuntu، gunicorn، nginx یا Caddy، HTTPS، cron، پشتیبان‌گیری): [DEPLOY.md](DEPLOY.md)
