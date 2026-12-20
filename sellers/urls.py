"""
URL configuration for core project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.urls import path
from sellers import views
from django.conf import settings
from django.conf.urls.static import static

urlpatterns = [ 
    path('signup/',views.seller_signup,name='seller_signup'),
    path('status/', views.seller_status, name='seller_status'),
    path('agreement/', views.seller_agreement, name='seller_agreement'),
    path('dashboard/', views.seller_dashboard, name='seller_dashboard'),
    path('panel/products/', views.seller_products, name='seller_products'),
    path('dashboard-section/', views.seller_dashboard, name='dashboard'),
    path(
    'seller/products/category-attributes/',
    views.seller_category_attributes,
    name='seller_category_attributes',
),
    path('seller/products/new/', views.seller_product_create, name='seller_product_create'),
    path('products/<int:pk>/delete/',views.seller_product_delete,name='seller_product_delete'),
    path('products/<int:pk>/edit/',views.seller_product_edit,name='seller_product_edit'),
    path('products/<int:pk>/toggle/', views.seller_product_toggle, name='seller_product_toggle'),

    # صفحه عمومی فروشگاه
    path('shop/<int:pk>/', views.shop_detail, name='shop_detail'),

    # سفارش‌ها
    path('panel/orders/', views.seller_orders, name='seller_orders'),
    path('panel/orders/<int:pk>/', views.seller_order_detail, name='seller_order_detail'),
    path('panel/orders/<int:pk>/status/', views.seller_order_transition, name='seller_order_transition'),

    # اطلاعات فروشگاه و روش‌های ارسال
    path('panel/shop/', views.seller_profile, name='seller_profile'),
    path('panel/shop/info/', views.seller_shop_update, name='seller_shop_update'),
    path('panel/shop/deactivate/', views.seller_deactivate, name='seller_deactivate'),
    path('panel/shop/accepting/', views.seller_toggle_accepting, name='seller_toggle_accepting'),
    path('panel/shop/shipping/add/', views.seller_shipping_create, name='seller_shipping_create'),
    path('panel/shop/shipping/<int:pk>/edit/', views.seller_shipping_update, name='seller_shipping_update'),
    path('panel/shop/shipping/<int:pk>/toggle/', views.seller_shipping_toggle, name='seller_shipping_toggle'),


]
if settings.DEBUG:
    urlpatterns += static(
        settings.MEDIA_URL,
        document_root=settings.MEDIA_ROOT
    )