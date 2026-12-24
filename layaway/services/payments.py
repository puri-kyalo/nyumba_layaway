import base64
import logging
import os
import uuid
from datetime import datetime

import requests
from django.conf import settings

logger = logging.getLogger(__name__)


class MpesaService:
    def __init__(self):
        self.env = os.getenv("MPESA_ENV", "sandbox").lower()
        self.shortcode = os.getenv("MPESA_SHORTCODE", "174379")
        self.passkey = os.getenv("MPESA_PASSKEY", "")
        self.consumer_key = os.getenv("MPESA_CONSUMER_KEY", "")
        self.consumer_secret = os.getenv("MPESA_CONSUMER_SECRET", "")
        self.callback_url = os.getenv("MPESA_CALLBACK_URL", "")

    @property
    def base_url(self) -> str:
        if self.env == "production":
            return "https://api.safaricom.co.ke"
        return "https://sandbox.safaricom.co.ke"

    @property
    def is_configured(self) -> bool:
        return bool(self.consumer_key and self.consumer_secret and self.passkey and self.callback_url)

    def get_access_token(self) -> str:
        resp = requests.get(
            f"{self.base_url}/oauth/v1/generate?grant_type=client_credentials",
            auth=(self.consumer_key, self.consumer_secret),
            timeout=15,
        )
        resp.raise_for_status()
        return resp.json()["access_token"]

    def trigger_stk_push(self, phone: str, amount: int, account_ref: str, description: str) -> dict:
        failed = {"ok": False, "mock": False, "reference": "",
                  "message": "M-Pesa is unavailable. Please try again."}
        # Never simulate payments on a live server
        if not self.is_configured and not settings.DEBUG:
            logger.error("M-Pesa is not configured")
            return failed
        try:
            return self._send_stk_push(phone, amount, account_ref, description)
        except (requests.RequestException, KeyError, ValueError):
            logger.exception("STK push failed")
            return failed

    def _send_stk_push(self, phone, amount, account_ref, description) -> dict:
        reference = f"STK-{uuid.uuid4().hex[:10].upper()}"
        if not self.is_configured:
            logger.info("M-Pesa mock STK push: amount=%s ref=%s", amount, reference)
            return {"ok": True, "mock": True, "reference": reference,
                    "message": "Simulated payment (development only)."}

        token = self.get_access_token()
        timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
        password = base64.b64encode(f"{self.shortcode}{self.passkey}{timestamp}".encode()).decode()
        payload = {
            "BusinessShortCode": self.shortcode,
            "Password": password,
            "Timestamp": timestamp,
            "TransactionType": "CustomerPayBillOnline",
            "Amount": int(amount),
            "PartyA": phone,
            "PartyB": self.shortcode,
            "PhoneNumber": phone,
            "CallBackURL": self.callback_url,
            "AccountReference": account_ref[:12],
            "TransactionDesc": description[:13],
        }
        resp = requests.post(
            f"{self.base_url}/mpesa/stkpush/v1/processrequest",
            json=payload,
            headers={"Authorization": f"Bearer {token}"},
            timeout=20,
        )
        resp.raise_for_status()
        data = resp.json()
        ok = data.get("ResponseCode") == "0" and bool(data.get("CheckoutRequestID"))
        return {
            "ok": ok,
            "mock": False,
            "reference": data.get("CheckoutRequestID", ""),
            "message": data.get("CustomerMessage") or data.get("errorMessage") or "M-Pesa request failed.",
        }