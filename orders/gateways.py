"""
درگاه‌های پرداخت.

- fake: درگاه آزمایشی داخلی؛ بدون اینترنت کار می‌کند و فقط وقتی DEBUG روشن است مجاز است.
- zarinpal: درگاه زرین‌پال (API نسخه ۴)؛ با ZARINPAL_SANDBOX=True به محیط آزمایشی وصل می‌شود.
- none: سایت درگاه ندارد و خریداران فقط با واریز به کارت پرداخت می‌کنند.

انتخاب درگاه با تنظیم PAYMENT_GATEWAY در فایل .env انجام می‌شود. اینکه خریداران با درگاه
پرداخت کنند یا با واریز به کارت، در پنل مدیریت (تنظیمات) انتخاب می‌شود؛ orders/card_payments.py
"""

import json
import secrets
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.urls import reverse

from orders.models import PaymentGatewayLog


class GatewayError(Exception):
    """خطای ارتباط با درگاه؛ متن آن قابل نمایش به کاربر است."""


@dataclass
class StartResult:
    authority: str
    redirect_url: str


@dataclass
class VerifyResult:
    success: bool
    ref_id: str = ''
    card_pan: str = ''
    message: str = ''


class BaseGateway:
    name = ''

    def start(self, payment, *, callback_url, description, mobile=''):
        raise NotImplementedError

    def verify(self, payment, *, status, authority):
        raise NotImplementedError


class FakeGateway(BaseGateway):
    """
    درگاه آزمایشی داخلی: کاربر به صفحه‌ای در خود سایت می‌رود و
    «پرداخت موفق» یا «پرداخت ناموفق» را انتخاب می‌کند.
    """

    name = 'fake'

    def start(self, payment, *, callback_url, description, mobile=''):
        authority = f'FAKE{secrets.token_hex(16)}'

        return StartResult(
            authority=authority,
            redirect_url=reverse('orders:fake_gateway', args=[authority]),
        )

    def verify(self, payment, *, status, authority):
        if status != 'OK':
            return VerifyResult(
                success=False,
                message='پرداخت در درگاه آزمایشی لغو شد.',
            )

        return VerifyResult(
            success=True,
            ref_id=f'FAKE-{payment.pk}',
            card_pan='6037-99**-****-0000',
        )


class ZarinpalGateway(BaseGateway):
    """
    درگاه زرین‌پال، API نسخه ۴.

    مبلغ در سفارش‌ها به تومان است و زرین‌پال ریال می‌گیرد؛ بنابراین ×۱۰ ارسال می‌شود.
    """

    name = 'zarinpal'

    PRODUCTION_API = 'https://payment.zarinpal.com'
    SANDBOX_API = 'https://sandbox.zarinpal.com'

    SUCCESS_CODES = {100, 101}  # 101 یعنی این تراکنش قبلاً تأیید شده است

    def __init__(self, merchant_id, *, sandbox=False, timeout=15):
        self.merchant_id = merchant_id
        self.sandbox = sandbox
        self.timeout = timeout
        self.base_url = self.SANDBOX_API if sandbox else self.PRODUCTION_API

    @staticmethod
    def to_rial(amount_toman):
        return int(amount_toman) * 10

    def start(self, payment, *, callback_url, description, mobile=''):
        payload = {
            'merchant_id': self.merchant_id,
            'amount': self.to_rial(payment.amount),
            'callback_url': callback_url,
            'description': description,
            'metadata': {'order_id': str(payment.order_id)},
        }

        if mobile:
            payload['metadata']['mobile'] = mobile

        response = self._call(
            payment,
            PaymentGatewayLog.Action.REQUEST,
            '/pg/v4/payment/request.json',
            payload,
        )

        data = response.get('data') or {}

        if data.get('code') != 100 or not data.get('authority'):
            raise GatewayError(
                'درگاه پرداخت درخواست را نپذیرفت. لطفاً دوباره تلاش کنید.'
            )

        authority = data['authority']

        return StartResult(
            authority=authority,
            redirect_url=f'{self.base_url}/pg/StartPay/{authority}',
        )

    def verify(self, payment, *, status, authority):
        # طبق مستندات زرین‌پال، verify فقط وقتی Status=OK است صدا زده می‌شود.
        if status != 'OK':
            return VerifyResult(
                success=False,
                message='پرداخت ناموفق بود یا توسط شما لغو شد.',
            )

        try:
            response = self._call(
                payment,
                PaymentGatewayLog.Action.VERIFY,
                '/pg/v4/payment/verify.json',
                {
                    'merchant_id': self.merchant_id,
                    'amount': self.to_rial(payment.amount),
                    'authority': authority,
                },
            )
        except GatewayError as exc:
            return VerifyResult(success=False, message=str(exc))

        data = response.get('data') or {}

        if data.get('code') in self.SUCCESS_CODES:
            return VerifyResult(
                success=True,
                ref_id=str(data.get('ref_id', '')),
                card_pan=str(data.get('card_pan') or ''),
            )

        return VerifyResult(
            success=False,
            message='درگاه پرداخت این تراکنش را تأیید نکرد.',
        )

    def _call(self, payment, action, path, payload):
        """ارسال درخواست JSON به زرین‌پال و ثبت درخواست و پاسخ در لاگ."""

        url = f'{self.base_url}{path}'
        log = PaymentGatewayLog(
            payment=payment,
            action=action,
            endpoint=url,
            request_data={
                **payload,
                'merchant_id': '***',  # شناسه پذیرنده در لاگ ذخیره نمی‌شود
            },
        )
        started = time.monotonic()

        try:
            response = post_json(url, payload, timeout=self.timeout)
        except GatewayError as exc:
            log.error = str(exc)
            raise
        else:
            log.response_data = response
            errors = response.get('errors')

            if errors:
                log.error = json.dumps(errors, ensure_ascii=False)[:2000]
                raise GatewayError(
                    'درگاه پرداخت خطا برگرداند. لطفاً دوباره تلاش کنید.'
                )

            log.is_success = True
            return response
        finally:
            log.duration_ms = int((time.monotonic() - started) * 1000)
            log.save()


def post_json(url, payload, *, timeout=15):
    """
    ارسال POST با بدنه JSON و برگرداندن پاسخ JSON.
    در تست‌ها همین تابع جایگزین می‌شود.
    """

    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode('utf-8'),
        headers={
            'Accept': 'application/json',
            'Content-Type': 'application/json',
        },
        method='POST',
    )

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
    except urllib.error.HTTPError as exc:
        # زرین‌پال برای خطاها هم بدنه JSON برمی‌گرداند.
        body = exc.read()
        if not body:
            raise GatewayError('درگاه پرداخت پاسخ نامعتبر داد.') from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise GatewayError(
            'ارتباط با درگاه پرداخت برقرار نشد. لطفاً دوباره تلاش کنید.'
        ) from exc

    try:
        data = json.loads(body.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GatewayError('درگاه پرداخت پاسخ نامعتبر داد.') from exc

    if not isinstance(data, dict):
        raise GatewayError('درگاه پرداخت پاسخ نامعتبر داد.')

    return data


NO_GATEWAY = 'none'


def gateway_ready():
    """آیا سایت همین حالا یک درگاه قابل استفاده دارد؟"""

    try:
        get_gateway()
    except ImproperlyConfigured:
        return False

    return True


def get_gateway(name=None):
    name = name or settings.PAYMENT_GATEWAY

    if name == NO_GATEWAY:
        raise ImproperlyConfigured(
            'سایت درگاه پرداخت ندارد (PAYMENT_GATEWAY=none در فایل .env).'
        )

    if name == FakeGateway.name:
        if not settings.DEBUG:
            raise ImproperlyConfigured(
                'درگاه آزمایشی (fake) فقط وقتی DEBUG=True است مجاز است.'
            )
        return FakeGateway()

    if name == ZarinpalGateway.name:
        if not settings.ZARINPAL_MERCHANT_ID:
            raise ImproperlyConfigured(
                'برای درگاه زرین‌پال، ZARINPAL_MERCHANT_ID را در .env تنظیم کنید.'
            )
        return ZarinpalGateway(
            settings.ZARINPAL_MERCHANT_ID,
            sandbox=settings.ZARINPAL_SANDBOX,
        )

    raise ImproperlyConfigured(f'درگاه پرداخت ناشناخته: {name}')
