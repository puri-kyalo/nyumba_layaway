from django.urls import path
from . import views

urlpatterns = [
    path("", views.shop_view, name="shop"),
    path("cart/", views.cart_view, name="cart"),
    path("cart/add/<int:product_id>/", views.add_to_cart, name="add_to_cart"),
    path("cart/update/<int:product_id>/", views.update_cart, name="update_cart"),
    path("balance/", views.balance_view, name="balance"),
    path("order/<str:code>/pay/", views.pay_installment_view, name="pay_installment"),
    path("tracker/", views.admin_tracker_view, name="admin_tracker"),
    path("tracker/order/<str:code>/deliver/", views.mark_delivered_view, name="mark_delivered"),
    path("tracker/order/<str:code>/manual-pay/", views.manual_payment_view, name="manual_payment"),
    path("api/mpesa/callback/", views.mpesa_callback_view, name="mpesa_callback"),
]