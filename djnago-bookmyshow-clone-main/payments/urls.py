from django.urls import path
from . import views

urlpatterns = [
    path('theater/<int:theater_id>/checkout/', views.checkout_page, name='checkout_page'),
    path('theater/<int:theater_id>/create-order/', views.create_order, name='create_order'),
    path('callback/', views.checkout_callback, name='checkout_callback'),
    path('webhook/razorpay/', views.razorpay_webhook, name='razorpay_webhook'),
]
