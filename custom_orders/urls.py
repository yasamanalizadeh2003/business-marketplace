from django.urls import path

from custom_orders import views

app_name = 'custom_orders'

urlpatterns = [
    # راهنمای عمومی
    path('guide/', views.guide, name='guide'),

    # خریدار
    path('', views.my_requests, name='list'),
    path('new/<int:product_id>/', views.request_create, name='create'),
    path('<int:pk>/', views.request_detail, name='detail'),
    path('<int:pk>/cancel/', views.request_cancel, name='cancel'),

    # فروشنده
    path('seller/', views.seller_requests, name='seller_list'),
    path('seller/<int:pk>/', views.seller_request_detail, name='seller_detail'),
    path('seller/<int:pk>/accept/', views.seller_request_accept, name='seller_accept'),
    path('seller/<int:pk>/reject/', views.seller_request_reject, name='seller_reject'),

    # تصویرهای خصوصی درخواست
    path('images/<int:pk>/', views.request_image, name='image'),
]
