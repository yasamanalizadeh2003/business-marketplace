"""تست‌های آماده بودن برای سرور: تنظیمات از .env، بررسی‌های deploy، صفحه‌های خطا."""

import json
import os
import subprocess
import sys
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.checks import run_checks
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import include, path, reverse

from core.env import env_bool, env_int, env_list, env_path
from core.models import PlatformSetting
from locations.models import City, Province


def crash(request):
    raise RuntimeError('خطای آزمایشی')


def denied(request):
    raise PermissionDenied


urlpatterns = [
    path('test-crash/', crash),
    path('test-denied/', denied),
    path('', include('core.urls')),
]


class EnvHelperTests(SimpleTestCase):

    def test_bool(self):
        for value, expected in [('True', True), ('true', True), ('1', True), ('on', True),
                                ('False', False), ('0', False), ('no', False)]:
            with self.subTest(value=value), mock.patch.dict(os.environ, {'X_FLAG': value}):
                self.assertIs(env_bool('X_FLAG'), expected)

        with mock.patch.dict(os.environ, {'X_FLAG': '  '}):
            self.assertIs(env_bool('X_FLAG', True), True)

        with mock.patch.dict(os.environ, {'X_FLAG': 'maybe'}), self.assertRaises(ValueError):
            env_bool('X_FLAG')

    def test_list_int_path(self):
        with mock.patch.dict(os.environ, {'X_HOSTS': ' a.ir, www.a.ir ,', 'X_NUM': '60', 'X_DIR': '/srv/x'}):
            self.assertEqual(env_list('X_HOSTS'), ['a.ir', 'www.a.ir'])
            self.assertEqual(env_int('X_NUM'), 60)
            self.assertEqual(env_path('X_DIR', '/tmp'), Path('/srv/x'))

        os.environ.pop('X_MISSING', None)
        self.assertEqual(env_list('X_MISSING', 'localhost,127.0.0.1'), ['localhost', '127.0.0.1'])
        self.assertEqual(env_int('X_MISSING', 5), 5)

        with mock.patch.dict(os.environ, {'X_NUM': 'six'}), self.assertRaises(ValueError):
            env_int('X_NUM')


SETTINGS_PROBE = (
    "import json, core.settings as s;"
    "print(json.dumps({"
    "'DEBUG': s.DEBUG, 'ALLOWED_HOSTS': s.ALLOWED_HOSTS,"
    "'SSL_REDIRECT': getattr(s, 'SECURE_SSL_REDIRECT', False),"
    "'SESSION_SECURE': getattr(s, 'SESSION_COOKIE_SECURE', False),"
    "'HSTS': getattr(s, 'SECURE_HSTS_SECONDS', 0),"
    "'PROXY': getattr(s, 'SECURE_PROXY_SSL_HEADER', None),"
    "'ADMIN_URL': s.ADMIN_URL,"
    "'STATIC': s.STORAGES['staticfiles']['BACKEND'],"
    "'MAIL': s.MAILERS['default']['BACKEND'],"
    "'GATEWAY': s.PAYMENT_GATEWAY,"
    "}))"
)

# همه متغیرهای مؤثر صریح داده می‌شوند تا .env سیستم شما روی نتیجه اثر نگذارد
BASE_ENV = {
    'DJANGO_SECRET_KEY': 'probe-key-for-settings-test-only-0123456789-abcdefghijklmnop',
    'DEBUG': '', 'DJANGO_HTTPS': '', 'DJANGO_ALLOWED_HOSTS': '', 'DJANGO_HSTS_SECONDS': '',
    'DJANGO_ADMIN_URL': '', 'DJANGO_STATIC_MANIFEST': '', 'EMAIL_HOST': '', 'PAYMENT_GATEWAY': '',
}


def load_settings(**overrides):
    env = dict(os.environ)
    env.update(BASE_ENV)
    env.update(overrides)
    env['PYTHONPATH'] = os.pathsep.join(p for p in sys.path if p)
    env['PYTHONIOENCODING'] = 'utf-8'

    return subprocess.run(
        [sys.executable, '-c', SETTINGS_PROBE],
        cwd=settings.BASE_DIR, env=env, capture_output=True,
        encoding='utf-8', errors='replace', timeout=120,
    )


class SettingsFromEnvTests(SimpleTestCase):

    def _values(self, **overrides):
        result = load_settings(**overrides)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout.strip().splitlines()[-1])

    def test_production(self):
        values = self._values(
            DEBUG='False', DJANGO_HTTPS='True', DJANGO_ALLOWED_HOSTS='charsoo.ir,www.charsoo.ir',
            DJANGO_ADMIN_URL='/panel-x', DJANGO_STATIC_MANIFEST='True',
        )

        self.assertFalse(values['DEBUG'])
        self.assertEqual(values['ALLOWED_HOSTS'], ['charsoo.ir', 'www.charsoo.ir'])
        self.assertTrue(values['SSL_REDIRECT'])
        self.assertTrue(values['SESSION_SECURE'])
        self.assertEqual(values['HSTS'], 3600)
        self.assertEqual(values['PROXY'], ['HTTP_X_FORWARDED_PROTO', 'https'])
        self.assertEqual(values['ADMIN_URL'], 'panel-x/')
        self.assertTrue(values['STATIC'].endswith('ManifestStaticFilesStorage'))
        self.assertTrue(values['MAIL'].endswith('smtp.EmailBackend'))
        self.assertEqual(values['GATEWAY'], 'zarinpal')

    def test_development_defaults(self):
        values = self._values(DEBUG='True')

        self.assertTrue(values['DEBUG'])
        self.assertFalse(values['SSL_REDIRECT'])
        self.assertEqual(values['ADMIN_URL'], 'admin/')
        self.assertTrue(values['STATIC'].endswith('.StaticFilesStorage'))
        self.assertTrue(values['MAIL'].endswith('console.EmailBackend'))
        self.assertEqual(values['GATEWAY'], 'fake')

    def test_debug_is_off_unless_set(self):
        self.assertFalse(self._values()['DEBUG'])

    def test_secret_key_is_required(self):
        result = load_settings(DJANGO_SECRET_KEY='')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('DJANGO_SECRET_KEY', result.stderr)


class DeployCheckTests(SimpleTestCase):

    def _core_ids(self):
        return {m.id for m in run_checks(include_deployment_checks=True) if m.id.startswith('core.')}

    def test_bad_settings_are_reported(self):
        base = Path(tempfile.gettempdir()) / 'charsoo-check'

        with override_settings(
            DEBUG=False, ALLOWED_HOSTS=['localhost'], STATIC_MANIFEST=False,
            MEDIA_ROOT=base / 'media', PRIVATE_MEDIA_ROOT=base / 'media' / 'private',
        ):
            self.assertEqual(self._core_ids(), {'core.E001', 'core.W001', 'core.W002'})

    def test_good_settings_pass(self):
        base = Path(tempfile.gettempdir()) / 'charsoo-check'

        with override_settings(
            DEBUG=False, ALLOWED_HOSTS=['charsoo.ir'], STATIC_MANIFEST=True,
            MEDIA_ROOT=base / 'media', PRIVATE_MEDIA_ROOT=base / 'private_media',
            STATIC_ROOT=base / 'staticfiles',
        ):
            self.assertEqual(self._core_ids(), set())


class ErrorPageTests(TestCase):

    def test_not_found(self):
        response = self.client.get('/no-such-page/')
        self.assertContains(response, 'این صفحه پیدا نشد', status_code=404)

    @override_settings(ROOT_URLCONF='core.test_production')
    def test_server_error_and_forbidden(self):
        client = Client(raise_request_exception=False)

        with self.assertLogs('django.request', 'ERROR'):
            response = client.get('/test-crash/')

        self.assertContains(response, 'مشکلی پیش آمد', status_code=500)

        response = client.get('/test-denied/')
        self.assertContains(response, 'به این صفحه دسترسی ندارید', status_code=403)

    def test_csrf_failure(self):
        client = Client(enforce_csrf_checks=True)

        with self.assertLogs('django.security.csrf', 'WARNING'):
            response = client.post(reverse('users:login'), {})

        self.assertContains(response, 'این فرم دیگر معتبر نیست', status_code=403)


class SiteContextTests(TestCase):

    def test_alpine_source(self):
        self.assertContains(self.client.get('/'), settings.ALPINE_JS_CDN)

        with override_settings(ALPINE_JS_LOCAL=True):
            self.assertContains(self.client.get('/'), '/static/vendor/alpinejs/alpine.min.js')

            # فایل در manifest نیست: سایت با CDN کار می‌کند
            with mock.patch('django.templatetags.static.static', side_effect=ValueError('missing')), \
                    self.assertLogs('core.context_processors', 'WARNING'):
                self.assertContains(self.client.get('/'), settings.ALPINE_JS_CDN)

    def test_admin_url_setting(self):
        self.assertEqual(reverse('admin:index'), '/' + settings.ADMIN_URL)


class SetupCommandTests(TestCase):

    def test_setup_is_idempotent(self):
        out = StringIO()
        call_command('setup_charsoo', '--commission', '12.5', stdout=out)

        self.assertEqual(PlatformSetting.objects.get().commission_rate, 12.5)
        self.assertEqual(Province.objects.count(), 31)
        self.assertEqual(City.objects.count(), 31)
        self.assertTrue(City.objects.filter(province__name='خراسان رضوی', name='مشهد').exists())

        call_command('setup_charsoo', '--commission', '5', stdout=StringIO())
        self.assertEqual(PlatformSetting.objects.get().commission_rate, 12.5)
        self.assertEqual(Province.objects.count(), 31)

    def test_invalid_commission(self):
        for value in ('abc', '150', '-1'):
            with self.subTest(value=value), self.assertRaises(CommandError):
                call_command('setup_charsoo', '--commission', value, stdout=StringIO())

    def test_without_locations(self):
        call_command('setup_charsoo', '--no-locations', stdout=StringIO())
        self.assertEqual(PlatformSetting.objects.get().commission_rate, 10)
        self.assertFalse(Province.objects.exists())
