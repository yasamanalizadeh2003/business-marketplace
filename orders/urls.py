from django.urls import path
from . import views

app_name = 'orders'

urlpatterns = [
    path('', views.order_list, name='order_list'),
    path('<int:order_id>/', views.order_detail, name='order_detail'),
    path('<int:order_id>/pay/', views.payment_start, name='payment_start'),
    path('payment/callback/', views.payment_callback, name='payment_callback'),
    path('payment/test-gateway/<str:authority>/', views.fake_gateway, name='fake_gateway'),
    path(
        'seller-orders/<int:seller_order_id>/confirm-delivery/',
        views.confirm_delivery,
        name='confirm_delivery',
    ),
    path('checkout/', views.checkout, name='checkout'),
    path(
        'success/<int:order_id>/',
        views.checkout_success,
        name='checkout_success',
    ),
]
