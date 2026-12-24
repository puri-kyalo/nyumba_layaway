from django.contrib import admin
from .models import InstallmentPayment, LayawayOrder, Product


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "price", "is_available")
    list_filter = ("category", "is_available")
    search_fields = ("name", "description")


class InstallmentInline(admin.TabularInline):
    model = InstallmentPayment
    extra = 0
    readonly_fields = ("paid_at",)


@admin.register(LayawayOrder)
class LayawayOrderAdmin(admin.ModelAdmin):
    list_display = (
        "code",
        "customer_name",
        "phone",
        "village",
        "chama_name",
        "amount_paid",
        "total_amount",
        "status",
    )
    list_filter = ("status", "village", "chama_name")
    search_fields = ("code", "customer_name", "phone", "chama_name")
    inlines = [InstallmentInline]