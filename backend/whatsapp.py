"""WhatsApp Cloud API client: webhook verification + message sending."""
from __future__ import annotations

import httpx

from backend import config

GRAPH = "https://graph.facebook.com/v21.0"


def verify_webhook(mode: str | None, token: str | None,
                   challenge: str | None) -> tuple[bool, str]:
    """Meta GET handshake. Returns (ok, challenge_or_error)."""
    if mode == "subscribe" and token == config.WHATSAPP_VERIFY_TOKEN:
        return True, challenge or ""
    return False, "verification failed"


def configured() -> bool:
    return bool(config.WHATSAPP_TOKEN and config.WHATSAPP_PHONE_NUMBER_ID)


def send_text(to_wa_id: str, body: str) -> dict:
    """Send a plain text WhatsApp message. Raises RuntimeError if unconfigured."""
    if not configured():
        raise RuntimeError("WhatsApp credentials not configured")
    r = httpx.post(
        f"{GRAPH}/{config.WHATSAPP_PHONE_NUMBER_ID}/messages",
        headers={"Authorization": f"Bearer {config.WHATSAPP_TOKEN}"},
        json={"messaging_product": "whatsapp", "to": to_wa_id,
              "type": "text", "text": {"body": body}},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()


def send_document(to_wa_id: str, media_id: str, filename: str,
                  caption: str = "") -> dict:
    """Send a PDF already uploaded to Meta (media_id from /media upload)."""
    if not configured():
        raise RuntimeError("WhatsApp credentials not configured")
    r = httpx.post(
        f"{GRAPH}/{config.WHATSAPP_PHONE_NUMBER_ID}/messages",
        headers={"Authorization": f"Bearer {config.WHATSAPP_TOKEN}"},
        json={"messaging_product": "whatsapp", "to": to_wa_id,
              "type": "document",
              "document": {"id": media_id, "filename": filename,
                           "caption": caption}},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()


def upload_media(pdf_bytes: bytes, filename: str = "invoice.pdf") -> str:
    """Upload a PDF to Meta, return media_id for send_document()."""
    if not configured():
        raise RuntimeError("WhatsApp credentials not configured")
    r = httpx.post(
        f"{GRAPH}/{config.WHATSAPP_PHONE_NUMBER_ID}/media",
        headers={"Authorization": f"Bearer {config.WHATSAPP_TOKEN}"},
        files={"file": (filename, pdf_bytes, "application/pdf")},
        data={"messaging_product": "whatsapp"},
        timeout=60,
    )
    r.raise_for_status()
    return r.json()["id"]


def extract_incoming(payload: dict) -> list[dict]:
    """Pull (wa_id, message_id, text) tuples out of a Meta webhook payload."""
    out = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            messages = value.get("messages", [])
            contacts = value.get("contacts", [])
            profile_name = ""
            if contacts:
                profile_name = contacts[0].get("profile", {}).get("name", "")
            for m in messages:
                if m.get("type") != "text":
                    continue
                out.append({
                    "wa_id": m.get("from", ""),
                    "message_id": m.get("id"),
                    "text": m.get("text", {}).get("body", ""),
                    "profile_name": profile_name,
                })
    return out
