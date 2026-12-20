from django.urls import path

from finance import views

app_name = 'finance'

urlpatterns = [
    path('seller/', views.seller_finance, name='seller_finance'),
    path('seller/accounts/add/', views.bank_account_add, name='bank_account_add'),
    path('seller/accounts/<int:pk>/default/', views.bank_account_default, name='bank_account_default'),
    path('seller/accounts/<int:pk>/remove/', views.bank_account_remove, name='bank_account_remove'),
]
