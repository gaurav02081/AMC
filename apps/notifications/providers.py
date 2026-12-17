"""WhatsApp providers.

Business-initiated WhatsApp messages must use a *template* that Meta has
approved in advance, so the interface sends templates rather than free text.
Swap providers with the WHATSAPP_PROVIDER setting; nothing else changes.
"""

import logging
import re
import uuid
from typing import Protocol

import requests
from django.conf import settings

logger = logging.getLogger(__name__)


class WhatsAppError(Exception):
    pass


class WhatsAppProvider(Protocol):
    def send_template(self, to: str, template: str, params: list[str], language: str) -> str:
        """Send a template message. Returns the provider's message id."""
        ...


def normalize_msisdn(number: str, default_country_code: str = "91") -> str:
    """'98765 43210' / '+91-9876543210' / '09876543210' -> '919876543210'."""
    digits = re.sub(r"\D", "", number or "")
    if digits.startswith("00"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10:
        digits = default_country_code + digits
    if not 11 <= len(digits) <= 15:
        raise WhatsAppError(f"Invalid mobile number: {number!r}")
    return digits


class ConsoleProvider:
    """Logs messages instead of sending. Default for development and tests."""

    sent: list[dict] = []  # handy for tests

    def send_template(self, to, template, params, language):
        message = {"to": to, "template": template, "params": params, "language": language}
        ConsoleProvider.sent.append(message)
        logger.info("[whatsapp:console] %s", message)
        return f"console-{uuid.uuid4().hex[:12]}"


class MetaCloudProvider:
    """WhatsApp Business Cloud API (graph.facebook.com)."""

    def __init__(self, token: str, phone_number_id: str, api_version: str, timeout: float = 15):
        if not token or not phone_number_id:
            raise WhatsAppError("WHATSAPP_META_TOKEN and WHATSAPP_META_PHONE_NUMBER_ID are required.")
        self.url = f"https://graph.facebook.com/{api_version}/{phone_number_id}/messages"
        self.headers = {"Authorization": f"Bearer {token}"}
        self.timeout = timeout

    def send_template(self, to, template, params, language):
        payload = {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "template",
            "template": {
                "name": template,
                "language": {"code": language},
                "components": [{"type": "body", "parameters": [{"type": "text", "text": str(p)} for p in params]}],
            },
        }
        try:
            response = requests.post(self.url, json=payload, headers=self.headers, timeout=self.timeout)
        except requests.RequestException as exc:
            raise WhatsAppError(f"Network error: {exc}") from exc
        if response.status_code >= 400:
            raise WhatsAppError(f"HTTP {response.status_code}: {response.text[:500]}")
        try:
            return response.json()["messages"][0]["id"]
        except (ValueError, KeyError, IndexError) as exc:
            raise WhatsAppError(f"Unexpected response: {response.text[:500]}") from exc


def get_provider() -> WhatsAppProvider:
    name = settings.WHATSAPP_PROVIDER
    if name == "console":
        return ConsoleProvider()
    if name == "meta":
        return MetaCloudProvider(
            token=settings.WHATSAPP_META_TOKEN,
            phone_number_id=settings.WHATSAPP_META_PHONE_NUMBER_ID,
            api_version=settings.WHATSAPP_META_API_VERSION,
        )
    raise WhatsAppError(f"Unknown WHATSAPP_PROVIDER '{name}'.")
