"""Xero integration (OAuth2 + Invoice create).

Setup (developer.xero.com):
  1. Create app -> get Client ID / Client Secret.
  2. Redirect URI: https://<your-domain>/api/integrations/xero/callback
  3. Authorize once -> store refresh_token + tenant_id in .env
     (XERO_REFRESH_TOKEN, XERO_TENANT_ID).

Without credentials, push_invoice() returns a queued result.
"""
from __future__ import annotations

import base64
import os

import httpx

from backend import config

_TOKEN_URL = "https://identity.xero.com/connect/token"
_AUTH_URL = "https://login.xero.com/identity/connect/authorize"
_API = "https://api.xero.com/api.xro/2.0"


def configured() -> bool:
    return bool(config.XERO_CLIENT_ID and config.XERO_CLIENT_SECRET)


def authorization_url(redirect_uri: str, state: str = "xero") -> str:
    from urllib.parse import urlencode
    return _AUTH_URL + "?" + urlencode({
        "response_type": "code",
        "client_id": config.XERO_CLIENT_ID,
        "redirect_uri": redirect_uri,
        "scope": "offline_access accounting.transactions",
        "state": state,
    })


def exchange_code(code: str, redirect_uri: str) -> dict:
    basic = base64.b64encode(
        f"{config.XERO_CLIENT_ID}:{config.XERO_CLIENT_SECRET}".encode()).decode()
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
        f"{config.XERO_CLIENT_ID}:{config.XERO_CLIENT_SECRET}".encode()).decode()
    r = httpx.post(
        _TOKEN_URL,
        headers={"Authorization": f"Basic {basic}",
                 "Content-Type": "application/x-www-form-urlencoded"},
        data={"grant_type": "refresh_token", "refresh_token": refresh_token},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()


def get_tenant_id(access_token: str) -> str | None:
    r = httpx.get("https://api.xero.com/connections",
                  headers={"Authorization": f"Bearer {access_token}"},
                  timeout=30)
    r.raise_for_status()
    conns = r.json()
    return conns[0]["tenantId"] if conns else None


def push_invoice(invoice: dict, access_token: str,
                 tenant_id: str | None = None) -> dict:
    """Create a Xero ACCREC invoice from our invoice dict."""
    tenant = tenant_id or config.XERO_TENANT_ID
    if not configured() or not access_token or not tenant:
        return {"status": "pending_credentials",
                "reason": "XERO_CLIENT_ID/SECRET, access token or tenant missing"}
    cust = invoice.get("customer") or {}
    line_items = [{
        "Description": it["description"],
        "Quantity": it["qty"],
        "UnitAmount": it["unit_price"],
        "AccountCode": "200",
    } for it in invoice.get("items", [])]
    payload = {
        "Invoices": [{
            "Type": "ACCREC",
            "Contact": {"Name": cust.get("name") or invoice.get("wa_id", "WhatsApp customer"),
                        "Phones": [{"PhoneNumber": invoice.get("wa_id", "")}]},
            "InvoiceNumber": invoice["number"],
            "Date": (invoice.get("created_at") or "")[:10],
            "DueDate": (invoice.get("created_at") or "")[:10],
            "LineAmountTypes": "Exclusive",
            "LineItems": line_items,
            "Reference": f"WhatsApp order {invoice.get('wa_id','')}",
        }]
    }
    r = httpx.post(
        f"{_API}/Invoices",
        headers={"Authorization": f"Bearer {access_token}",
                 "Xero-Tenant-Id": tenant,
                 "Accept": "application/json",
                 "Content-Type": "application/json"},
        json=payload, timeout=30)
    if r.status_code >= 400:
        return {"status": "failed", "detail": r.text[:500]}
    data = r.json()
    invs = data.get("Invoices", [])
    xero_id = invs[0].get("InvoiceID") if invs else None
    return {"status": "pushed", "xero_id": xero_id}


def get_refresh_token() -> str:
    return os.environ.get("XERO_REFRESH_TOKEN", "")
