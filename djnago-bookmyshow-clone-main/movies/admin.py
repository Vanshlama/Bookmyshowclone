from django.contrib import admin
from .models import Movie, Theater, Seat, SeatLock, Booking, Genre


@admin.register(Genre)
class GenreAdmin(admin.ModelAdmin):
    list_display = ['name', 'slug']
    prepopulated_fields = {'slug': ('name',)}


@admin.register(Movie)
class MovieAdmin(admin.ModelAdmin):
    list_display = ['name', 'rating', 'language', 'has_trailer']
    list_filter = ['language', 'genres']
    search_fields = ['name', 'cast']
    filter_horizontal = ['genres']

    def has_trailer(self, obj):
        return bool(obj.trailer_url)
    has_trailer.boolean = True


@admin.register(Theater)
class TheaterAdmin(admin.ModelAdmin):
    list_display = ['name', 'movie', 'time']
    list_filter = ['movie']


@admin.register(Seat)
class SeatAdmin(admin.ModelAdmin):
    list_display = ['theater', 'seat_number', 'is_booked', 'price']
    list_filter = ['is_booked']


@admin.register(SeatLock)
class SeatLockAdmin(admin.ModelAdmin):
    list_display = ['seat', 'user', 'created_at', 'expires_at']
    readonly_fields = [f.name for f in SeatLock._meta.fields]


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = ['booking_ref', 'user', 'seat', 'movie', 'theater', 'status', 'amount', 'booked_at']
    list_filter = ['status']
    search_fields = ['user__username', 'booking_ref']
    readonly_fields = ['booking_ref', 'booked_at']
