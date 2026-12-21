from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from core.models import Notification


def _audience_filter(request):
    audience = request.GET.get('audience') or request.POST.get('audience') or ''
    return audience if audience in Notification.Audience.values else ''


@login_required
def notification_list(request):
    audience = _audience_filter(request)
    notifications = Notification.objects.filter(user=request.user)

    if audience:
        notifications = notifications.filter(audience=audience)

    page_obj = Paginator(notifications, 20).get_page(request.GET.get('page'))

    # اعلان‌ها فقط از زنگوله‌ی هدر باز می‌شوند؛ صفحه‌ی کامل هم جدا از پنل‌هاست.
    return render(request, 'core/notifications.html', {
        'notifications': page_obj,
        'audience': audience,
        'audiences': Notification.Audience.choices,
        'has_unread': notifications.filter(is_read=False).exists(),
    })


MENU_SIZE = 8


@login_required
def notification_menu(request):
    """منوی کشویی زنگوله‌ی هدر: آخرین اعلان‌ها و تعداد خوانده‌نشده‌ها."""

    notifications = Notification.objects.filter(user=request.user)

    response = render(request, 'core/partials/notification_menu.html', {
        'notifications': list(notifications[:MENU_SIZE]),
        'unread_count': notifications.filter(is_read=False).count(),
    })
    response['Cache-Control'] = 'no-store'
    return response


@login_required
@require_POST
def notification_open(request, pk):
    notification = get_object_or_404(Notification, pk=pk, user=request.user)

    if not notification.is_read:
        notification.is_read = True
        notification.save(update_fields=['is_read'])

    link = notification.link

    if link and url_has_allowed_host_and_scheme(
        link,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(link)

    return redirect('notifications:list')


@login_required
@require_POST
def notification_mark_all_read(request):
    audience = _audience_filter(request)
    notifications = Notification.objects.filter(user=request.user, is_read=False)

    if audience:
        notifications = notifications.filter(audience=audience)

    count = notifications.update(is_read=True)

    # از منوی زنگوله‌ی هدر (بدون بارگذاری صفحه)
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'ok': True, 'updated': count})

    if count:
        messages.success(request, 'همه اعلان‌ها خوانده شدند.')

    url = reverse('notifications:list')
    return redirect(f'{url}?audience={audience}' if audience else url)
