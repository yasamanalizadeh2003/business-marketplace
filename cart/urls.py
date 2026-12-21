
from django.urls import path

from . import views

app_name = 'cart'

urlpatterns = [
    path('', views.cart_detail, name='detail'),
    path('drawer/', views.cart_drawer, name='drawer'),
    path('add/<int:variant_id>/', views.add_to_cart, name='add'),
    path(
        'update/<int:variant_id>/<str:supply_type>/',
        views.update_cart_item,
        name='update',
    ),
    path(
        'remove/<int:variant_id>/<str:supply_type>/',
        views.remove_cart_item,
        name='remove',
    ),
    path(
        'gift/<int:variant_id>/<str:supply_type>/',
        views.toggle_gift_packaging,
        name='gift',
    ),
]
