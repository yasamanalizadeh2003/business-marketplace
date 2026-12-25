from django.urls import path

from staff_panel import views

app_name = 'staff'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),

    path('sellers/', views.sellers, name='sellers'),
    path('sellers/new/', views.seller_create, name='seller_create'),
    path('sellers/<int:pk>/', views.seller_detail, name='seller_detail'),
    path('sellers/<int:pk>/<slug:action>/', views.seller_action, name='seller_action'),

    path('products/', views.products, name='products'),
    path('products/shops/', views.product_shops, name='product_shops'),
    path('products/shops/<int:pk>/', views.shop_products, name='shop_products'),
    path('products/new/', views.product_create, name='product_create'),
    path('products/category-attributes/', views.product_category_attributes, name='product_category_attributes'),
    path('products/<int:pk>/', views.product_detail, name='product_detail'),
    path('products/<int:pk>/variants/new/', views.product_variant_create, name='product_variant_create'),
    path('products/<int:pk>/variants/<int:variant_id>/', views.product_variant_edit, name='product_variant_edit'),
    path(
        'products/<int:pk>/variants/<int:variant_id>/<slug:action>/',
        views.product_variant_action,
        name='product_variant_action',
    ),
    path('products/<int:pk>/<slug:action>/', views.product_action, name='product_action'),

    path('catalog/', views.catalog, name='catalog'),
    path('catalog/attributes/new/', views.catalog_attribute_create, name='catalog_attribute_create'),
    path('catalog/attributes/<int:pk>/', views.catalog_attribute_edit, name='catalog_attribute_edit'),
    path('catalog/categories/<int:pk>/', views.catalog_category, name='catalog_category'),
    path('catalog/categories/<int:pk>/attach/', views.catalog_category_attach, name='catalog_category_attach'),
    path('catalog/links/<int:pk>/', views.catalog_link_update, name='catalog_link_update'),
    path('catalog/links/<int:pk>/remove/', views.catalog_link_remove, name='catalog_link_remove'),
    path('catalog/links/<int:pk>/options/', views.catalog_option_add, name='catalog_option_add'),
    path('catalog/options/<int:pk>/<slug:action>/', views.catalog_option_action, name='catalog_option_action'),

    path('orders/', views.orders, name='orders'),
    path('orders/stats/', views.order_statistics, name='order_stats'),
    path('orders/new/', views.order_create, name='order_create'),
    path('orders/<int:pk>/', views.order_detail, name='order_detail'),

    path('disputes/', views.disputes, name='disputes'),

    path('finance/', views.finance, name='finance'),
    path('finance/receipts/', views.receipts, name='receipts'),
    path('finance/receipts/<int:pk>/<slug:action>/', views.receipt_action, name='receipt_action'),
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
