"""
پاسخ JSON برای فرم‌هایی که با data-ajax-form فرستاده می‌شوند (core/static/core/ajax_form.js).

با فرستادن فرم بدون بارگذاری دوباره‌ی صفحه، عکس‌های انتخاب‌شده در صورت خطای فرم از بین نمی‌روند.
اگر جاوااسکریپت خاموش باشد، همان فرستادن معمولی انجام می‌شود.
"""

from django.http import JsonResponse


def wants_ajax(request):
    return request.headers.get('X-Requested-With') == 'XMLHttpRequest'


def add_service_errors(form, exc):
    """خطای سرویس (ValidationError) را به فیلد مربوط یا خطای کلی فرم وصل می‌کند."""

    if hasattr(exc, 'error_dict'):
        for field_name, errors in exc.message_dict.items():
            form.add_error(field_name if field_name in form.fields else None, errors)
    else:
        form.add_error(None, exc.messages)


def ajax_errors(form, status=400):
    errors = {name: [str(message) for message in messages] for name, messages in form.errors.items() if name != '__all__'}
    return JsonResponse({
        'ok': False,
        'errors': errors,
        'non_field_errors': [str(message) for message in form.non_field_errors()],
    }, status=status)


def ajax_redirect(url):
    return JsonResponse({'ok': True, 'redirect': url})
