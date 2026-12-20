from django.urls import path

from reviews import views

app_name = 'reviews'

urlpatterns = [
    path('order/<int:seller_order_id>/', views.review_order, name='review_order'),
    path('seller/', views.seller_reviews, name='seller_reviews'),
    path('mine/', views.my_reviews, name='my_reviews'),
]
