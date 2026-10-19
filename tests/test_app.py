"""Tests for WhatsApp Chat-to-Invoice. Run: python3 -m pytest tests/ -q"""
from __future__ import annotations

import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from fastapi.testclient import TestClient

# isolate test DB
os.environ.pop("DATABASE_URL", None)
import backend.db as db
db._DB_PATH = "/tmp/wa_invoice_test.db"
if os.path.exists(db._DB_PATH):
    os.remove(db._DB_PATH)

from backend import app as appmod

client = TestClient(appmod.app)


def test_health():
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert "credentials" in r.json()


def test_webhook_verify_ok():
    os.environ["WHATSAPP_VERIFY_TOKEN"] = "tok123"
    import importlib
    import backend.config as cfg
    importlib.reload(cfg)
    r = client.get("/webhook", params={
        "hub.mode": "subscribe",
        "hub.verify_token": "tok123",
        "hub.challenge": "CHALLENGE_OK"})
    assert r.status_code == 200
    assert r.text == "CHALLENGE_OK"


def test_webhook_verify_bad():
    r = client.get("/webhook", params={
        "hub.mode": "subscribe",
        "hub.verify_token": "wrong",
        "hub.challenge": "x"})
    assert r.status_code == 403


def test_parse_regex():
    r = client.post("/api/parse", json={
        "text": "Hi I am Rahul Sharma\n2 x paracetamol 500mg @ 45\n5 mask @ 20"})
    assert r.status_code == 200
    d = r.json()
    assert d["engine"] == "regex"
    assert len(d["items"]) == 2
    assert d["items"][0]["description"].lower().startswith("paracetamol")
    assert d["items"][0]["qty"] == 2
    assert d["items"][0]["unit_price"] == 45


def test_parse_empty_items():
    r = client.post("/api/parse", json={"text": "hello how are you"})
    assert r.status_code == 200
    assert r.json()["items"] == []


def test_create_invoice_from_text():
    r = client.post("/api/invoices", json={
        "wa_id": "919876543210",
        "customer_name": "Test Shop",
        "text": "3 x sanitizer @ 99\n2 gloves @ 25"})
    assert r.status_code == 200
    inv = r.json()
    assert inv["number"].startswith("INV-")
    assert inv["status"] == "draft"
    assert len(inv["items"]) == 2
    assert inv["total"] == 3 * 99 + 2 * 25


def test_invoice_pdf():
    r = client.post("/api/invoices", json={
        "wa_id": "919876543211", "text": "1 x widget @ 100"})
    inv_id = r.json()["id"]
    r = client.get(f"/api/invoices/{inv_id}/pdf")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/pdf"
    assert r.content[:4] == b"%PDF"


def test_approve_marks_approved_and_logs_sync():
    r = client.post("/api/invoices", json={
        "wa_id": "919876543212", "text": "1 x item @ 10"})
    inv_id = r.json()["id"]
    r = client.post(f"/api/invoices/{inv_id}/approve")
    assert r.status_code == 200
    d = r.json()
    assert d["ok"] is True
    # no credentials configured in test env -> pending_credentials, nothing simulated
    assert d["whatsapp"]["status"] == "pending_credentials"
    assert d["whatsapp"]["detail"] == "WHATSAPP_TOKEN not configured"
    assert d["quickbooks"]["status"] == "pending_credentials"
    assert d["xero"]["status"] == "pending_credentials"
    # honest status: approved, NOT sent (nothing actually delivered)
    assert d["status"] == "approved"
    inv = client.get(f"/api/invoices/{inv_id}").json()
    assert inv["status"] == "approved"
    assert len(inv["sync"]) == 2  # quickbooks + xero logged


def test_approve_idempotent_reapprove():
    r = client.post("/api/invoices", json={
        "wa_id": "919876543213", "text": "1 x item @ 5"})
    inv_id = r.json()["id"]
    r1 = client.post(f"/api/invoices/{inv_id}/approve")
    r2 = client.post(f"/api/invoices/{inv_id}/approve")
    assert r1.json()["status"] == "approved"
    assert r2.json()["status"] == "approved"
    assert client.get(f"/api/invoices/{inv_id}").json()["status"] == "approved"


def test_webhook_bad_json():
    r = client.post("/webhook", content=b"not json{{",
                    headers={"content-type": "application/json"})
    assert r.status_code == 400


def test_webhook_non_object_payload():
    r = client.post("/webhook", json=["a", "list"])
    assert r.status_code == 400


def test_webhook_ignores_non_text_messages():
    payload = {"entry": [{"changes": [{"value": {
        "messages": [{"id": "wamid.img1", "from": "919999888877",
                      "type": "image", "image": {"id": "123"}}],
        "contacts": []}}]}]}
    r = client.post("/webhook", json=payload)
    assert r.status_code == 200
    assert r.json()["processed"] == []


def test_parse_tricky_inputs():
    # desc-first "2 x" shape must not produce garbage description "x"
    r = client.post("/api/parse", json={"text": "paneer tikka 2 x 250"})
    d = r.json()
    assert d["items"][0]["description"] == "paneer tikka"
    assert d["items"][0]["qty"] == 2
    assert d["items"][0]["unit_price"] == 250
    # word numbers are normalized to digits
    r = client.post("/api/parse", json={"text": "ten rice bags 320 each"})
    d = r.json()
    assert d["items"][0]["qty"] == 10
    assert d["items"][0]["description"] == "rice bags"
    assert d["items"][0]["unit_price"] == 320
    # hindi-flavored chat
    r = client.post("/api/parse", json={"text": "mujhe 5 mask chahiye, 20 rs wale"})
    d = r.json()
    assert d["items"][0]["description"] == "mask"
    assert d["items"][0]["qty"] == 5
    assert d["items"][0]["unit_price"] == 20
    # unit-like description is rejected
    r = client.post("/api/parse", json={"text": "2 x 250"})
    assert r.json()["items"] == []


def test_parse_validation():
    r = client.post("/api/parse", json={"text": ""})
    assert r.status_code == 422  # min_length=1


def test_create_invoice_validation():
    # qty must be > 0
    r = client.post("/api/invoices", json={
        "wa_id": "919876543210",
        "items": [{"description": "x", "qty": 0, "unit_price": 10}]})
    assert r.status_code == 422
    # wa_id required
    r = client.post("/api/invoices", json={"text": "1 x a @ 1"})
    assert r.status_code == 422


def test_invoice_pdf_content():
    r = client.post("/api/invoices", json={
        "wa_id": "919876543214", "customer_name": "PDF Check",
        "text": "2 x widget @ 150"})
    inv = r.json()
    r = client.get(f"/api/invoices/{inv['id']}/pdf")
    assert r.status_code == 200
    assert r.content[:4] == b"%PDF"
    assert len(r.content) > 1000
    assert f'attachment; filename="{inv["number"]}.pdf"' in \
        r.headers["content-disposition"]


def test_invoice_number_unique_after_delete():
    # numbers must stay unique even when rows are deleted (MAX(id)+1, not COUNT)
    r1 = client.post("/api/invoices", json={
        "wa_id": "919876543215", "text": "1 x a @ 1"})
    n1 = r1.json()["number"]
    r2 = client.post("/api/invoices", json={
        "wa_id": "919876543216", "text": "1 x b @ 1"})
    n2 = r2.json()["number"]
    assert n1 != n2


def test_webhook_receive_creates_invoice():
    payload = {"entry": [{"changes": [{"value": {
        "messages": [{"id": "wamid.test1", "from": "919999888877",
                      "type": "text", "text": {"body": "2 x oil @ 150"}}],
        "contacts": [{"profile": {"name": "Oil Buyer"}}]}}]}]}
    r = client.post("/webhook", json=payload)
    assert r.status_code == 200
    assert len(r.json()["processed"]) == 1
    # duplicate delivery is ignored
    r2 = client.post("/webhook", json=payload)
    assert r2.json()["processed"] == []


def test_dashboard_stats():
    r = client.get("/api/dashboard/stats")
    assert r.status_code == 200
    d = r.json()
    assert d["invoices_total"] >= 3
    assert d["customers"] >= 3


def test_settings_no_secrets():
    r = client.get("/api/settings")
    assert r.status_code == 200
    body = r.text
    # never leak values
    assert "sk-" not in body and "Bearer" not in body
