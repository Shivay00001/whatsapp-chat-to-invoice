"""Central configuration. All secrets come from environment variables only."""
from __future__ import annotations

import os


def _get(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


# --- AI ---
GROQ_API_KEY = _get("GROQ_API_KEY")
GROQ_MODEL = _get("GROQ_MODEL", "llama-3.3-70b-versatile")

# --- WhatsApp Cloud API ---
WHATSAPP_TOKEN = _get("WHATSAPP_TOKEN")
WHATSAPP_PHONE_NUMBER_ID = _get("WHATSAPP_PHONE_NUMBER_ID")
WHATSAPP_VERIFY_TOKEN = _get("WHATSAPP_VERIFY_TOKEN", "change-me")

# --- QuickBooks Online ---
QB_CLIENT_ID = _get("QB_CLIENT_ID")
QB_CLIENT_SECRET = _get("QB_CLIENT_SECRET")
QB_REALM_ID = _get("QB_REALM_ID")
QB_ENV = _get("QB_ENV", "sandbox")  # sandbox | production

# --- Xero ---
XERO_CLIENT_ID = _get("XERO_CLIENT_ID")
XERO_CLIENT_SECRET = _get("XERO_CLIENT_SECRET")
XERO_TENANT_ID = _get("XERO_TENANT_ID")

# --- Business profile ---
BUSINESS_NAME = _get("BUSINESS_NAME", "VisionQuantech Pvt Ltd")
BUSINESS_ADDRESS = _get("BUSINESS_ADDRESS", "Noida, Uttar Pradesh, India")
BUSINESS_PHONE = _get("BUSINESS_PHONE", "")
BUSINESS_EMAIL = _get("BUSINESS_EMAIL", "")
CURRENCY = _get("CURRENCY", "INR")

# --- Database ---
DATABASE_URL = _get("DATABASE_URL")


def credential_status() -> dict:
    """Public-safe view: configured / missing, never the values."""
    def s(v: str) -> str:
        return "configured" if v else "missing"
    return {
        "groq": s(GROQ_API_KEY),
        "whatsapp": s(WHATSAPP_TOKEN and WHATSAPP_PHONE_NUMBER_ID),
        "quickbooks": s(QB_CLIENT_ID and QB_CLIENT_SECRET),
        "xero": s(XERO_CLIENT_ID and XERO_CLIENT_SECRET),
        "database": "postgres" if DATABASE_URL else "sqlite",
    }
