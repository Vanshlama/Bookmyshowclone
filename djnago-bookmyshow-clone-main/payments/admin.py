from django.contrib import admin
from .models import Payment, WebhookEvent


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ['idempotency_key', 'user', 'theater', 'amount', 'status', 'gateway_order_id', 'created_at']
    list_filter = ['status', 'gateway']
    search_fields = ['idempotency_key', 'gateway_order_id', 'gateway_payment_id', 'user__username']
    readonly_fields = [f.name for f in Payment._meta.fields]


@admin.register(WebhookEvent)
class WebhookEventAdmin(admin.ModelAdmin):
    list_display = ['provider', 'event_type', 'event_id', 'processed', 'received_at']
    list_filter = ['provider', 'event_type']
    readonly_fields = [f.name for f in WebhookEvent._meta.fields]
