from django.urls import path

from staff_panel import views

app_name = 'staff'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),

    path('sellers/', views.sellers, name='sellers'),
    path('sellers/<int:pk>/', views.seller_detail, name='seller_detail'),
    path('sellers/<int:pk>/<slug:action>/', views.seller_action, name='seller_action'),

    path('products/', views.products, name='products'),
    path('products/<int:pk>/', views.product_detail, name='product_detail'),
    path('products/<int:pk>/<slug:action>/', views.product_action, name='product_action'),

    path('orders/', views.orders, name='orders'),
    path('orders/<int:pk>/', views.order_detail, name='order_detail'),

    path('disputes/', views.disputes, name='disputes'),

    path('finance/refunds/', views.refunds, name='refunds'),
    path('finance/refunds/<int:pk>/<slug:action>/', views.refund_action, name='refund_action'),
    path('finance/bank-accounts/', views.bank_accounts, name='bank_accounts'),
    path('finance/bank-accounts/<int:pk>/<slug:action>/', views.bank_account_action, name='bank_account_action'),
    path('finance/payouts/', views.payouts, name='payouts'),
    path('finance/payouts/create/', views.payouts_create, name='payouts_create'),
    path('finance/payouts/<int:pk>/<slug:action>/', views.payout_action, name='payout_action'),

    path('reviews/', views.reviews, name='reviews'),
    path('reviews/<slug:kind>/<int:pk>/toggle/', views.review_toggle, name='review_toggle'),

    path('users/', views.users, name='users'),
    path('users/<int:pk>/', views.user_detail, name='user_detail'),
    path('users/<int:pk>/toggle/', views.user_toggle, name='user_toggle'),

    path('settings/', views.settings_page, name='settings'),
]
