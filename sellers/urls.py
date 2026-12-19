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


]
if settings.DEBUG:
    urlpatterns += static(
        settings.MEDIA_URL,
        document_root=settings.MEDIA_ROOT
    )