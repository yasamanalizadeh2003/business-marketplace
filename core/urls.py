
from django.contrib import admin
from django.urls import path, include

from core import views
from django.conf import settings
from django.conf.urls.static import static


urlpatterns = [
    path(settings.ADMIN_URL, admin.site.urls),
    path('', views.home, name='home'),

    path('sellers/', include('sellers.urls')),
    path('accounts/', include('users.urls')),
    path('products/', include('products.urls')),
    path('cart/', include('cart.urls')),
    path('orders/', include('orders.urls')),
    path('notifications/', include('core.notification_urls')),
    path('custom-orders/', include('custom_orders.urls')),
    path('reviews/', include('reviews.urls')),
    path('disputes/', include('disputes.urls')),
    path('finance/', include('finance.urls')),
    path('staff/', include('staff_panel.urls')),
]

if settings.DEBUG:
    urlpatterns += static(
        settings.MEDIA_URL,
        document_root=settings.MEDIA_ROOT,
    )
