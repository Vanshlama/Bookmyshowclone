from django.urls import path
from . import views

urlpatterns = [
    path('', views.movie_list, name='movie_list'),
    path('<int:movie_id>/theaters', views.theater_list, name='theater_list'),
    path('theater/<int:theater_id>/seats/book/', views.book_seats, name='book_seats'),
    path('theater/<int:theater_id>/seats/lock/', views.lock_seats, name='lock_seats'),
    path('theater/<int:theater_id>/seats/release/', views.release_seats, name='release_seats'),
]
