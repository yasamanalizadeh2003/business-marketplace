from django.urls import path
from . import views

app_name = 'orders'

urlpatterns = [
    path('', views.order_list, name='order_list'),
    path('<int:order_id>/', views.order_detail, name='order_detail'),
    path('<int:order_id>/pay/', views.payment_start, name='payment_start'),
    path('<int:order_id>/card/', views.card_payment, name='card_payment'),
    path('<int:order_id>/refund-card/', views.refund_card, name='refund_card'),
    path('receipts/<int:payment_id>/image/', views.receipt_image, name='receipt_image'),
    path('payment/callback/', views.payment_callback, name='payment_callback'),
    path('payment/test-gateway/<str:authority>/', views.fake_gateway, name='fake_gateway'),
    path('checkout/', views.checkout, name='checkout'),
    path(
        'success/<int:order_id>/',
        views.checkout_success,
        name='checkout_success',
    ),
]
