import logging
import os
import requests

logger = logging.getLogger(__name__)


def send_receipt_sms(phone: str, message: str) -> bool:
    username = os.getenv("AT_USERNAME", "sandbox")
    api_key = os.getenv("AT_API_KEY", "")
    sender_id = os.getenv("AT_SENDER_ID", "")

    if not api_key:
        logger.warning("SMS (mock): to=%s | %s", phone, message)
        return True

    payload = {
        "username": username,
        "to": f"+{phone.lstrip('+')}",
        "message": message,
    }
    if sender_id:
        payload["from"] = sender_id

    try:
        resp = requests.post(
            "https://api.africastalking.com/version1/messaging",
            data=payload,
            headers={"apiKey": api_key, "Accept": "application/json"},
            timeout=15,
        )
        resp.raise_for_status()
        return True
    except Exception as exc:
        logger.error("SMS send failed to %s: %s", phone, exc)
        return False