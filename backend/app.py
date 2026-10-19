"""WhatsApp Chat-to-Invoice API.

Run:  cd ~/workspace/whatsapp-invoice/backend && python3 -m uvicorn app:app --port 8742
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from backend import config, db, invoice_pdf, parser, whatsapp
from backend.integrations import quickbooks as qb
from backend.integrations import xero
from backend.models import InvoiceCreateIn, ParseIn, ParseOut

db.init_db()

app = FastAPI(title="WhatsApp Chat-to-Invoice", version="1.0.0",
              description="WhatsApp orders -> AI-parsed invoices -> QuickBooks/Xero.")

FRONTEND = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "frontend")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(os.path.join(FRONTEND, "index.html"))


@app.get("/api/health")
def health():
    return {"ok": True, "service": "whatsapp-chat-to-invoice",
            "credentials": config.credential_status()}


# ---------------- WhatsApp webhook ----------------

@app.get("/webhook")
def webhook_verify(hub_mode: str | None = Query(None, alias="hub.mode"),
                   hub_verify_token: str | None = Query(None, alias="hub.verify_token"),
                   hub_challenge: str | None = Query(None, alias="hub.challenge")):
    ok, out = whatsapp.verify_webhook(hub_mode, hub_verify_token, hub_challenge)
    if not ok:
        raise HTTPException(403, out)
    return Response(content=out, media_type="text/plain")


@app.post("/webhook")
async def webhook_receive(request: Request):
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(400, "invalid JSON payload")
    if not isinstance(payload, dict):
        raise HTTPException(400, "payload must be a JSON object")
    results = []
    for msg in whatsapp.extract_incoming(payload):
        if msg["message_id"] and db.message_seen(msg["message_id"]):
            continue  # idempotent: ignore duplicate deliveries
        db.log_message(msg["message_id"], msg["wa_id"], "in", msg["text"])
        inv = process_order_message(msg["wa_id"], msg["text"],
                                    customer_name=msg.get("profile_name", ""))
        results.append({"wa_id": msg["wa_id"], "invoice_id": inv["id"],
                        "number": inv["number"], "status": inv["status"],
                        "items": len(inv["items"])})
    return {"processed": results}


def process_order_message(wa_id: str, text: str, customer_name: str = "") -> dict:
    """Parse an order chat -> customer -> draft invoice. Returns invoice dict."""
    parsed = parser.parse_order(text)
    name = parsed.get("customer_name") or customer_name
    customer = db.get_or_create_customer(wa_id, name=name)
    items = parsed["items"] or [{"description": text[:120], "qty": 1, "unit_price": 0}]
    return db.create_invoice(customer["id"], wa_id, items,
                             currency=config.CURRENCY, raw_text=text)


# ---------------- parsing ----------------

@app.post("/api/parse", response_model=ParseOut)
def api_parse(body: ParseIn):
    p = parser.parse_order(body.text)
    return ParseOut(customer_name=p["customer_name"], items=p["items"],
                    engine=p["engine"])


# ---------------- invoices ----------------

@app.post("/api/invoices")
def api_create_invoice(body: InvoiceCreateIn):
    customer = db.get_or_create_customer(body.wa_id, name=body.customer_name)
    if body.items:
        items = [i.model_dump() for i in body.items]
    else:
        p = parser.parse_order(body.text or "")
        items = p["items"] or [{"description": body.text[:120] or "Order",
                                "qty": 1, "unit_price": 0}]
    inv = db.create_invoice(customer["id"], body.wa_id, items,
                            currency=body.currency, raw_text=body.text)
    return inv


@app.get("/api/invoices")
def api_list_invoices(status: str | None = None):
    return db.list_invoices(status=status)


@app.get("/api/invoices/{inv_id}")
def api_get_invoice(inv_id: int):
    inv = db.get_invoice(inv_id)
    if not inv:
        raise HTTPException(404, "invoice not found")
    inv["sync"] = db.get_sync_log(inv_id)
    return inv


@app.get("/api/invoices/{inv_id}/pdf")
def api_invoice_pdf(inv_id: int):
    inv = db.get_invoice(inv_id)
    if not inv:
        raise HTTPException(404, "invoice not found")
    pdf = invoice_pdf.render_invoice_pdf(inv)
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition":
                             f'attachment; filename="{inv["number"]}.pdf"'})


@app.post("/api/invoices/{inv_id}/approve")
def api_approve_invoice(inv_id: int):
    """Approve: send PDF via WhatsApp, push to QuickBooks/Xero.

    Honest status: "sent" only when the PDF actually reached the customer
    via WhatsApp; otherwise "approved" (owner-approved, delivery pending
    because WhatsApp is unconfigured or the send failed). Integrations that
    lack credentials report "pending_credentials" — never simulated.
    """
    inv = db.get_invoice(inv_id)
    if not inv:
        raise HTTPException(404, "invoice not found")
    if inv["status"] == "sent":
        return {"ok": True, "already_sent": True, "invoice_id": inv_id}

    pdf = invoice_pdf.render_invoice_pdf(inv)
    wa_result: dict = {"status": "skipped"}
    qb_result: dict = {"status": "skipped"}
    xero_result: dict = {"status": "skipped"}

    # 1. WhatsApp send
    if whatsapp.configured():
        try:
            media_id = whatsapp.upload_media(pdf, f'{inv["number"]}.pdf')
            resp = whatsapp.send_document(
                inv["wa_id"], media_id, f'{inv["number"]}.pdf',
                caption=(f"Hi {inv['customer']['name'] or 'there'}! "
                         f"Here is your invoice {inv['number']} for "
                         f"{inv['currency']} {inv['total']:,.2f}. Thank you!"))
            wa_result = {"status": "sent", "message_id":
                         (resp.get("messages") or [{}])[0].get("id")}
            db.log_message(None, inv["wa_id"], "out",
                           f"invoice {inv['number']} sent")
        except Exception as e:  # never break approval on a send failure
            wa_result = {"status": "failed", "detail": str(e)[:200]}
    else:
        wa_result = {"status": "pending_credentials",
                     "detail": "WHATSAPP_TOKEN not configured"}

    # 2. QuickBooks push
    try:
        token = qb.get_refresh_token()
        if token:
            tokens = qb.refresh_access_token(token)
            qb_result = qb.push_invoice(inv, tokens["access_token"])
        else:
            qb_result = qb.push_invoice(inv, "")
    except Exception as e:
        qb_result = {"status": "failed", "detail": str(e)[:200]}
    db.log_sync(inv_id, "quickbooks", qb_result["status"],
                qb_result.get("qb_id") or qb_result.get("detail")
                or qb_result.get("reason", ""))

    # 3. Xero push
    try:
        token = xero.get_refresh_token()
        if token:
            tokens = xero.refresh_access_token(token)
            xero_result = xero.push_invoice(inv, tokens["access_token"])
        else:
            xero_result = xero.push_invoice(inv, "")
    except Exception as e:
        xero_result = {"status": "failed", "detail": str(e)[:200]}
    db.log_sync(inv_id, "xero", xero_result["status"],
                xero_result.get("xero_id") or xero_result.get("detail")
                or xero_result.get("reason", ""))

    final_status = "sent" if wa_result.get("status") == "sent" else "approved"
    db.set_invoice_status(inv_id, final_status)
    return {"ok": True, "invoice_id": inv_id, "number": inv["number"],
            "status": final_status,
            "whatsapp": wa_result, "quickbooks": qb_result, "xero": xero_result}


# ---------------- customers / dashboard / settings ----------------

@app.get("/api/customers")
def api_customers():
    return db.list_customers()


@app.get("/api/dashboard/stats")
def api_stats():
    return db.dashboard_stats()


@app.get("/api/settings")
def api_settings():
    return config.credential_status()


# ---------------- OAuth callbacks (user completes once per accounting app) ----------------

@app.get("/api/integrations/quickbooks/authorize")
def qb_authorize():
    if not qb.configured():
        raise HTTPException(400, "QB_CLIENT_ID/SECRET not configured")
    base = os.environ.get("PUBLIC_BASE_URL", "http://localhost:8742")
    return {"authorize_url": qb.authorization_url(f"{base}/api/integrations/quickbooks/callback")}


@app.get("/api/integrations/quickbooks/callback")
def qb_callback(code: str = "", realmId: str = "", state: str = ""):
    base = os.environ.get("PUBLIC_BASE_URL", "http://localhost:8742")
    try:
        tokens = qb.exchange_code(code, f"{base}/api/integrations/quickbooks/callback")
    except Exception as e:
        raise HTTPException(400, f"token exchange failed: {e}")
    return JSONResponse({
        "ok": True,
        "message": "QuickBooks connected. SAVE THESE in your .env (they are shown once):",
        "QB_REFRESH_TOKEN": tokens.get("refresh_token"),
        "QB_REALM_ID": realmId,
    })


@app.get("/api/integrations/xero/authorize")
def xero_authorize():
    if not xero.configured():
        raise HTTPException(400, "XERO_CLIENT_ID/SECRET not configured")
    base = os.environ.get("PUBLIC_BASE_URL", "http://localhost:8742")
    return {"authorize_url": xero.authorization_url(f"{base}/api/integrations/xero/callback")}


@app.get("/api/integrations/xero/callback")
def xero_callback(code: str = "", state: str = ""):
    base = os.environ.get("PUBLIC_BASE_URL", "http://localhost:8742")
    try:
        tokens = xero.exchange_code(code, f"{base}/api/integrations/xero/callback")
        tenant = xero.get_tenant_id(tokens["access_token"])
    except Exception as e:
        raise HTTPException(400, f"token exchange failed: {e}")
    return JSONResponse({
        "ok": True,
        "message": "Xero connected. SAVE THESE in your .env (they are shown once):",
        "XERO_REFRESH_TOKEN": tokens.get("refresh_token"),
        "XERO_TENANT_ID": tenant,
    })
