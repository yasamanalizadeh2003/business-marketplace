from django.urls import path

from core import notification_views as views

app_name = 'notifications'

urlpatterns = [
    path('', views.notification_list, name='list'),
    path('<int:pk>/open/', views.notification_open, name='open'),
    path('read-all/', views.notification_mark_all_read, name='read_all'),
]
