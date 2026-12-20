from django.urls import path

from disputes import views

app_name = 'disputes'

urlpatterns = [
    path('', views.my_disputes, name='list'),
    path('new/<int:seller_order_id>/', views.dispute_create, name='create'),
    path('<int:pk>/', views.dispute_detail, name='detail'),
    path('<int:pk>/message/', views.dispute_message, name='message'),
    path('<int:pk>/withdraw/', views.dispute_withdraw, name='withdraw'),
    path('<int:pk>/resolve/', views.dispute_resolve, name='resolve'),
    path('seller/', views.seller_disputes, name='seller_list'),
    path('manage/', views.manage_disputes, name='manage'),
    path('images/<int:pk>/', views.dispute_image, name='image'),
]
