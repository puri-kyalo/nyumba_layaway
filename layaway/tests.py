import json
import os
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse

from .models import InstallmentPayment, LayawayOrder, Product

# Blank M-Pesa keys so tests never contact Safaricom
ENV = {
    "MPESA_CONSUMER_KEY": "",
    "MPESA_CONSUMER_SECRET": "",
    "MPESA_PASSKEY": "",
    "MPESA_CALLBACK_URL": "",
    "MPESA_CALLBACK_TOKEN": "test-token",
}


@patch.dict(os.environ, ENV)
@patch("layaway.views.send_receipt_sms")
class LayawayTests(TestCase):
    def setUp(self):
        self.pot = Product.objects.create(name="Sufuria", category="Kitchenware", price=Decimal("4500"))
        self.rug = Product.objects.create(name="Carpet", category="Carpets", price=Decimal("10000"))

    def make_order(self):
        return LayawayOrder.objects.create(
            customer_name="Mary", phone="0712345678", village="Matuu",
            product=self.rug, quantity=1, total_amount=Decimal("10000"),
            due_date=date(2027, 3, 1),
        )

    def checkout(self):
        for product in (self.pot, self.rug):
            self.client.post(reverse("add_to_cart", args=[product.id]))
        return self.client.post(reverse("cart"), {
            "customer_name": "Mary", "phone": "0712345678", "village": "Matuu",
            "payment_plan": "layaway", "amount_today": "3000",
        })

    def callback(self, amount, token="test-token"):
        body = {"Body": {"stkCallback": {
            "CheckoutRequestID": "ws_CO_1", "ResultCode": 0,
            "CallbackMetadata": {"Item": [
                {"Name": "Amount", "Value": amount},
                {"Name": "MpesaReceiptNumber", "Value": "ABC123"},
            ]},
        }}}
        return self.client.post(
            f"{reverse('mpesa_callback')}?token={token}",
            json.dumps(body), content_type="application/json",
        )

    def test_partial_phone_shows_nothing(self, sms):
        self.make_order()
        response = self.client.get(reverse("balance"), {"q": "7"})
        self.assertEqual(len(response.context["orders"]), 0)

    def test_full_phone_shows_order(self, sms):
        self.make_order()
        response = self.client.get(reverse("balance"), {"q": "0712345678"})
        self.assertEqual(len(response.context["orders"]), 1)

    @override_settings(DEBUG=True)
    def test_checkout_splits_the_full_payment(self, sms):
        self.checkout()
        paid = [o.amount_paid for o in LayawayOrder.objects.all()]
        self.assertEqual(len(paid), 2)
        self.assertEqual(sum(paid), Decimal("3000"))

    @override_settings(DEBUG=False)
    def test_live_server_without_keys_credits_nothing(self, sms):
        self.checkout()
        self.assertFalse(InstallmentPayment.objects.exists())

    def test_fake_callback_is_rejected(self, sms):
        order = self.make_order()
        InstallmentPayment.objects.create(order=order, amount=Decimal("500"), reference="ws_CO_1")
        self.assertEqual(self.callback(500, token="wrong").status_code, 403)
        order.refresh_from_db()
        self.assertEqual(order.amount_paid, 0)

    def test_callback_credits_only_once(self, sms):
        order = self.make_order()
        InstallmentPayment.objects.create(order=order, amount=Decimal("500"), reference="ws_CO_1")
        self.callback(500)
        self.callback(500)
        order.refresh_from_db()
        self.assertEqual(order.amount_paid, Decimal("500"))

    def test_wrong_amount_is_not_credited(self, sms):
        order = self.make_order()
        InstallmentPayment.objects.create(order=order, amount=Decimal("500"), reference="ws_CO_1")
        self.callback(1)
        order.refresh_from_db()
        self.assertEqual(order.amount_paid, 0)