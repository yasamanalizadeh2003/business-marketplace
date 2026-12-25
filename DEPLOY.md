# راه‌اندازی چارسو روی سرور

این راهنما برای یک سرور **Ubuntu 24.04** (یا جدیدتر) نوشته شده است. جنگو ۶ به پایتون ۳.۱۲ یا بالاتر نیاز دارد و Ubuntu 22.04 این نسخه را ندارد.

ساختار نهایی روی سرور:

```text
/srv/charsoo/
├── app/            کد پروژه (همین مخزن؛ manage.py اینجاست) + فایل .env
├── venv/           محیط مجازی پایتون
├── staticfiles/    خروجی collectstatic (وب‌سرور سرو می‌کند)
├── media/          عکس‌های عمومی (محصول، ...)
├── private_media/  عکس‌های خصوصی (پشتیبانی، سفارش اختصاصی) — فقط جنگو بعد از بررسی دسترسی نشان می‌دهد
├── logs/           لاگ کارهای زمان‌بندی‌شده
└── backups/        پشتیبان‌ها
```

درخواست‌ها این‌طور می‌رسند: مرورگر → nginx یا Caddy (پورت 80/443، HTTPS، فایل‌های ثابت) → gunicorn روی `127.0.0.1:8001` → جنگو.

پیش‌نیازها:
- یک دامنه که رکورد A آن به IP سرور اشاره می‌کند (در مثال‌ها `charsoo.ir`)
- برای پرداخت واقعی: شناسه پذیرنده (Merchant ID) زرین‌پال که دامنه‌اش همین دامنه باشد؛ یا شماره کارت، اگر فقط واریز به کارت می‌خواهید (مرحله ۱۲)

---

## ۱. نصب بسته‌ها

```bash
sudo apt update
sudo apt install -y python3-venv postgresql nginx certbot python3-certbot-nginx git
sudo timedatectl set-timezone Asia/Tehran
```

اگر روی سرور از قبل Caddy روی پورت‌های 80/443 کار می‌کند، `nginx certbot python3-certbot-nginx` را نصب نکنید و در مرحله ۸ راه Caddy را بروید.

## ۲. کاربر و پوشه‌ها

```bash
sudo adduser --system --group --home /srv/charsoo charsoo
sudo mkdir -p /srv/charsoo/{media,private_media,staticfiles,logs,backups}
sudo chown -R charsoo:charsoo /srv/charsoo
sudo chmod 755 /srv/charsoo /srv/charsoo/media /srv/charsoo/staticfiles
sudo chmod 700 /srv/charsoo/private_media /srv/charsoo/backups
```

## ۳. کد و کتابخانه‌ها

```bash
sudo -u charsoo git clone https://github.com/yasamanalizadeh2003/business-marketplace.git /srv/charsoo/app
sudo -u charsoo python3 -m venv /srv/charsoo/venv
sudo -u charsoo /srv/charsoo/venv/bin/pip install --upgrade pip
sudo -u charsoo /srv/charsoo/venv/bin/pip install -r /srv/charsoo/app/requirements.txt
```

اگر مخزن خصوصی است، git نام کاربری و یک Personal Access Token از GitHub می‌خواهد (رمز حساب کار نمی‌کند).

## ۴. پایگاه داده

`CHANGE-ME` را با یک رمز قوی عوض کنید (همین رمز را در `.env` می‌نویسید):

```bash
sudo -u postgres psql -c "CREATE USER charsoo WITH PASSWORD 'CHANGE-ME';"
sudo -u postgres psql -c "CREATE DATABASE charsoo OWNER charsoo;"
```

## ۵. فایل .env

```bash
sudo -u charsoo cp /srv/charsoo/app/.env.example /srv/charsoo/app/.env
sudo chmod 600 /srv/charsoo/app/.env
python3 -c "import secrets; print(secrets.token_urlsafe(50))"
sudo -u charsoo nano /srv/charsoo/app/.env
```

خروجی دستور سوم کلید مخفی است. در `nano` همه خط‌های بالای فایل را با این مقدارها جایگزین کنید (دامنه، رمز پایگاه داده و Merchant ID را عوض کنید):

```ini
DJANGO_SECRET_KEY=کلیدی-که-دستور-بالا-ساخت
DEBUG=False
DJANGO_ALLOWED_HOSTS=charsoo.ir,www.charsoo.ir
DJANGO_HTTPS=False
DJANGO_HSTS_SECONDS=3600
DJANGO_STATIC_MANIFEST=True
DJANGO_STATIC_ROOT=/srv/charsoo/staticfiles
DJANGO_MEDIA_ROOT=/srv/charsoo/media
DJANGO_PRIVATE_MEDIA_ROOT=/srv/charsoo/private_media
DJANGO_ADMIN_URL=manage-7f3k9/
DJANGO_LOG_LEVEL=WARNING

DB_NAME=charsoo
DB_USER=charsoo
DB_PASSWORD=CHANGE-ME
DB_HOST=localhost
DB_PORT=5432
DB_CONN_MAX_AGE=60

PAYMENT_GATEWAY=zarinpal
ZARINPAL_MERCHANT_ID=xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
ZARINPAL_SANDBOX=False
```

- `DJANGO_HTTPS` فعلاً `False` است؛ بعد از گرفتن گواهی در مرحله ۹ روشن می‌شود.
- `DJANGO_ADMIN_URL`: پنل مدیریت روی `https://charsoo.ir/manage-7f3k9/` باز می‌شود. یک مسیر دلخواه و غیرقابل‌حدس بگذارید.
- **از `.env` یک نسخه جای امن (بیرون از سرور) نگه دارید.** بدون آن، کلید مخفی و رمزها از دست می‌روند.

## ۶. آماده‌سازی جنگو

```bash
cd /srv/charsoo/app
sudo -u charsoo /srv/charsoo/venv/bin/python manage.py migrate
sudo -u charsoo /srv/charsoo/venv/bin/python manage.py setup_charsoo --commission 10
sudo -u charsoo /srv/charsoo/venv/bin/python manage.py import_iran_locations
sudo -u charsoo /srv/charsoo/venv/bin/python manage.py collectstatic --noinput
sudo -u charsoo /srv/charsoo/venv/bin/python manage.py createsuperuser
```

`setup_charsoo` تنظیمات کمیسیون (اینجا ۱۰٪) و ۳۱ استان با مرکزشان را می‌سازد و `import_iran_locations` همه‌ی شهرهای ایران را اضافه می‌کند. اجرای دوباره‌ی هر دو چیزی را خراب یا تکراری نمی‌کند.

## ۷. اجرای دائمی با gunicorn

```bash
sudo cp /srv/charsoo/app/deploy/charsoo.service /etc/systemd/system/charsoo.service
sudo systemctl daemon-reload
sudo systemctl enable --now charsoo
sudo systemctl status charsoo --no-pager
```

باید `active (running)` ببینید. تعداد `--workers` در فایل سرویس ۳ است؛ برای سرور قوی‌تر (۲ × تعداد هسته + ۱) بگذارید.

## ۸. وب‌سرور

### راه الف: nginx

```bash
sudo cp /srv/charsoo/app/deploy/nginx-charsoo.conf /etc/nginx/sites-available/charsoo
sudo sed -i 's/your-domain.ir/charsoo.ir/g' /etc/nginx/sites-available/charsoo
sudo ln -s /etc/nginx/sites-available/charsoo /etc/nginx/sites-enabled/charsoo
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d charsoo.ir -d www.charsoo.ir
```

certbot گواهی را می‌گیرد، بخش HTTPS را به تنظیمات اضافه می‌کند و تمدید خودکار را هم راه می‌اندازد.

### راه ب: Caddy

محتوای `deploy/Caddyfile.example` را به `/etc/caddy/Caddyfile` اضافه کنید، `your-domain.ir` را عوض کنید و:

```bash
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

Caddy گواهی را خودش می‌گیرد. اگر Caddy داخل Docker است، توضیح بالای همان فایل را ببینید.

## ۹. روشن کردن HTTPS در جنگو

بعد از اینکه `https://charsoo.ir` باز شد:

```bash
sudo -u charsoo sed -i 's/^DJANGO_HTTPS=False/DJANGO_HTTPS=True/' /srv/charsoo/app/.env
sudo systemctl restart charsoo
cd /srv/charsoo/app && sudo -u charsoo /srv/charsoo/venv/bin/python manage.py check --deploy
```

`check --deploy` نباید خطا (`E`) نشان دهد. دو هشدار `security.W005` و `security.W021` عادی‌اند: مربوط به زیردامنه‌ها و فهرست preload مرورگرها هستند و فقط آگاهانه روشن شوند.

وقتی یک هفته بدون مشکل با HTTPS کار کرد، در `.env` مقدار `DJANGO_HSTS_SECONDS=31536000` بگذارید و سرویس را restart کنید. HSTS مرورگرها را مجبور به HTTPS می‌کند؛ قبل از مطمئن شدن از HTTPS عدد بزرگ نگذارید.

## ۱۰. کارهای زمان‌بندی‌شده

```bash
sudo crontab -u charsoo /srv/charsoo/app/deploy/crontab.example
sudo crontab -u charsoo -l
```

- هر ۵ دقیقه `release_expired_orders`: آزاد کردن موجودی سفارش‌های پرداخت‌نشده، منقضی کردن درخواست‌های اختصاصی بی‌پاسخ و پایان دوره نگهداری پول (اگر تعریف شده باشد)
- شنبه‌ها ساعت ۱۰ `create_payouts`: ساخت تسویه‌ها (واریز را مدیر انجام می‌دهد؛ دکمه همین کار در پنل مدیریت > تسویه‌ها هم هست)

نتیجه‌ها در `/srv/charsoo/logs/jobs.log` نوشته می‌شود. برای اینکه این فایل بی‌اندازه بزرگ نشود:

```bash
sudo cp /srv/charsoo/app/deploy/logrotate-charsoo /etc/logrotate.d/charsoo
sudo logrotate --debug /etc/logrotate.d/charsoo
```

## ۱۱. پشتیبان‌گیری روزانه

```bash
sudo crontab -e
```

این خط را اضافه کنید (هر شب ساعت ۳:۳۰):

```text
30 3 * * * /srv/charsoo/app/deploy/backup.sh >> /var/log/charsoo-backup.log 2>&1
```

و یک بار دستی امتحانش کنید:

```bash
sudo /srv/charsoo/app/deploy/backup.sh
ls -lh /srv/charsoo/backups
```

پشتیبان روی همان سرور در برابر خرابی سرور کمکی نمی‌کند؛ هر هفته یک نسخه را به کامپیوتر خودتان یا فضای دیگری منتقل کنید. بازگردانی پایگاه داده:

```bash
sudo systemctl stop charsoo
sudo -u postgres pg_restore --clean --if-exists -d charsoo /srv/charsoo/backups/db-2026-12-20-0330.dump
sudo systemctl start charsoo
```

## ۱۲. پرداخت

یکی از دو روش زیر را انتخاب کنید؛ بعداً هم از پنل مدیریت (تنظیمات ← روش پرداخت خریداران) عوض می‌شود.

### زرین‌پال

1. در پنل زرین‌پال، دامنه درگاه باید همان دامنه سایت باشد؛ وگرنه بازگشت از درگاه رد می‌شود.
2. در `.env`: `PAYMENT_GATEWAY=zarinpal`، `ZARINPAL_MERCHANT_ID=...` و `ZARINPAL_SANDBOX=False`، بعد `sudo systemctl restart charsoo`.
3. یک خرید واقعی کوچک انجام دهید و مطمئن شوید سفارش «پرداخت‌شده» می‌شود. بعد مبلغ را از پنل زرین‌پال برگردانید.

درگاه آزمایشی (`fake`) وقتی `DEBUG=False` است اصلاً کار نمی‌کند و `check --deploy` هم خطا می‌دهد.

### واریز به کارت

1. اگر درگاه ندارید، در `.env` بنویسید `PAYMENT_GATEWAY=none` (دو خط `ZARINPAL_` لازم نیستند)، بعد `sudo systemctl restart charsoo`.
2. در پنل مدیریت سایت: تنظیمات ← روش پرداخت خریداران ← «واریز به کارت»، شماره کارت و نام صاحبش، ذخیره.
3. یک خرید کوچک انجام دهید، رسیدش را بفرستید و در «مالی و تسویه ← رسیدهای واریز» تأیید کنید.

قبل از هر تأیید، پول را در گردش حساب بانکی ببینید؛ تصویر رسید را می‌شود جعل کرد. عکس رسیدها در `private_media` است و `deploy/backup.sh` از آن هم پشتیبان می‌گیرد. `PAYMENT_GATEWAY=none` بدون روشن کردن واریز به کارت یعنی هیچ‌کس نمی‌تواند پرداخت کند.

## ۱۳. Alpine.js بدون وابستگی به CDN (پیشنهادی)

منوها و دکمه‌های تعاملی سایت با Alpine.js کار می‌کنند که از `cdn.jsdelivr.net` بارگیری می‌شود. اگر این آدرس برای کاربران کند یا در دسترس نباشد، آن بخش‌ها کار نمی‌کنند. برای سرو از سرور خودتان:

```bash
sudo -u charsoo mkdir -p /srv/charsoo/app/theme/static/vendor/alpinejs
sudo -u charsoo curl -fL -o /srv/charsoo/app/theme/static/vendor/alpinejs/alpine.min.js https://cdn.jsdelivr.net/npm/alpinejs@3.14.1/dist/cdn.min.js
echo "ALPINE_JS_LOCAL=True" | sudo -u charsoo tee -a /srv/charsoo/app/.env
cd /srv/charsoo/app && sudo -u charsoo /srv/charsoo/venv/bin/python manage.py collectstatic --noinput
sudo systemctl restart charsoo
```

اگر سرور به آن آدرس دسترسی ندارد، فایل را روی کامپیوتر خودتان بگیرید و با `scp` به همان مسیر بفرستید. تا فایل سر جایش نباشد `ALPINE_JS_LOCAL=True` نگذارید.

## ۱۴. به‌روزرسانی سایت

همیشه اول پشتیبان:

```bash
sudo /srv/charsoo/app/deploy/backup.sh
cd /srv/charsoo/app
sudo -u charsoo git pull
sudo -u charsoo /srv/charsoo/venv/bin/pip install -r requirements.txt
sudo -u charsoo /srv/charsoo/venv/bin/python manage.py migrate
sudo -u charsoo /srv/charsoo/venv/bin/python manage.py collectstatic --noinput
sudo systemctl restart charsoo
```

## ۱۵. وقتی چیزی کار نمی‌کند

| نشانه | علت معمول | بررسی |
|---|---|---|
| `Bad Request (400)` | دامنه در `DJANGO_ALLOWED_HOSTS` نیست | `.env` و restart |
| `502 Bad Gateway` | gunicorn اجرا نیست | `sudo journalctl -u charsoo -n 50 --no-pager` |
| صفحه بدون ظاهر (CSS نیست) | collectstatic اجرا نشده یا مسیر static اشتباه است | `ls /srv/charsoo/staticfiles/css/dist` |
| عکس محصول باز نمی‌شود | مسیر media در nginx یا دسترسی پوشه | `ls -ld /srv/charsoo/media` |
| ورود یا فرم‌ها خطای 403 می‌دهند | `DJANGO_HTTPS=True` است ولی سایت با http باز شده یا وب‌سرور `X-Forwarded-Proto` نمی‌فرستد | تنظیم nginx (مرحله ۸) |
| حلقه انتقال بی‌پایان به https | وب‌سرور `X-Forwarded-Proto` نمی‌فرستد | همان |
| خطای ۵۰۰ | جزئیات در لاگ | `sudo journalctl -u charsoo -n 100 --no-pager` |
| سفارش‌های پرداخت‌نشده آزاد نمی‌شوند | cron اجرا نمی‌شود | `tail /srv/charsoo/logs/jobs.log` |

لاگ زنده: `sudo journalctl -u charsoo -f`
