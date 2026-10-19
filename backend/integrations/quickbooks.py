"""QuickBooks Online integration (OAuth2 + Invoice create).

Setup (developer.intuit.com):
  1. Create app -> get Client ID / Client Secret.
  2. Redirect URI: https://<your-domain>/api/integrations/quickbooks/callback
  3. Authorize once -> store refresh_token + realm_id in .env
     (QB_REFRESH_TOKEN, QB_REALM_ID).

This module implements the token-refresh and invoice-push calls.
Without credentials, push_invoice() returns a queued result so nothing breaks.
"""
from __future__ import annotations

import base64
import os

import httpx

from backend import config

_DISCOVERY = {
    "sandbox": "https://sandbox-quickbooks.api.intuit.com",
    "production": "https://quickbooks.api.intuit.com",
}
_TOKEN_URL = "https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer"
_AUTH_URL = "https://appcenter.intuit.com/connect/oauth2"


def configured() -> bool:
    return bool(config.QB_CLIENT_ID and config.QB_CLIENT_SECRET)


def authorization_url(redirect_uri: str, state: str = "qb") -> str:
    from urllib.parse import urlencode
    return _AUTH_URL + "?" + urlencode({
        "client_id": config.QB_CLIENT_ID,
        "response_type": "code",
        "scope": "com.intuit.quickbooks.accounting",
        "redirect_uri": redirect_uri,
        "state": state,
    })


def exchange_code(code: str, redirect_uri: str) -> dict:
    """Exchange OAuth code for tokens. Returns token dict."""
    basic = base64.b64encode(
        f"{config.QB_CLIENT_ID}:{config.QB_CLIENT_SECRET}".encode()).decode()
    r = httpx.post(
        _TOKEN_URL,
        headers={"Authorization": f"Basic {basic}",
                 "Content-Type": "application/x-www-form-urlencoded"},
        data={"grant_type": "authorization_code", "code": code,
              "redirect_uri": redirect_uri},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()


def refresh_access_token(refresh_token: str) -> dict:
    basic = base64.b64encode(
        f"{config.QB_CLIENT_ID}:{config.QB_CLIENT_SECRET}".encode()).decode()
    r = httpx.post(
        _TOKEN_URL,
        headers={"Authorization": f"Basic {basic}",
                 "Content-Type": "application/x-www-form-urlencoded"},
        data={"grant_type": "refresh_token", "refresh_token": refresh_token},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()


def push_invoice(invoice: dict, access_token: str,
                 realm_id: str | None = None) -> dict:
    """Create a QBO SalesReceipt/Invoice from our invoice dict.

    Returns {"status": "pushed", "qb_id": ...} or
            {"status": "pending_credentials", "reason": ...}.
    """
    realm = realm_id or config.QB_REALM_ID
    if not configured() or not access_token or not realm:
        return {"status": "pending_credentials",
                "reason": "QB_CLIENT_ID/SECRET, access token or realm missing"}
    base = _DISCOVERY.get(config.QB_ENV, _DISCOVERY["sandbox"])
    cust = invoice.get("customer") or {}
    lines = [{
        "Amount": it["amount"],
        "DetailType": "SalesItemLineDetail",
        "SalesItemLineDetail": {
            "ItemRef": {"value": "1", "name": "Services"},
            "Qty": it["qty"],
            "UnitPrice": it["unit_price"],
        },
    } for it in invoice.get("items", [])]
    payload = {
        "CustomerRef": {"value": cust.get("qb_id", "1")},
        "DocNumber": invoice["number"],
        "TxnDate": (invoice.get("created_at") or "")[:10],
        "PrivateNote": f"Auto-created from WhatsApp chat ({invoice.get('wa_id','')})",
        "Line": lines,
    }
    r = httpx.post(
        f"{base}/v3/company/{realm}/invoice?minorversion=75",
        headers={"Authorization": f"Bearer {access_token}",
                 "Accept": "application/json",
                 "Content-Type": "application/json"},
        json=payload, timeout=30)
    if r.status_code >= 400:
        return {"status": "failed", "detail": r.text[:500]}
    data = r.json()
    qb_id = data.get("Invoice", {}).get("Id")
    return {"status": "pushed", "qb_id": qb_id}


# Token storage helper: refresh tokens live in env (QB_REFRESH_TOKEN).
def get_refresh_token() -> str:
    return os.environ.get("QB_REFRESH_TOKEN", "")
