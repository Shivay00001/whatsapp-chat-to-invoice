"""Order-text parsing: Groq LLM first, deterministic regex fallback.

The regex engine handles the most common order-chat shapes:
  "2 x paracetamol 500mg @ 45"
  "3 paracetamol - Rs 45 each"
  "mujhe 5 mask chahiye, 20 rs wale"
"""
from __future__ import annotations

import json
import re

from backend import config

_CURRENCY_SYMBOLS = r"(?:Rs\.?|₹|\$|INR|Rs)"

# Words that are units/separators, never a real item description.
_UNIT_WORDS = {"x", "pc", "pcs", "qty", "rs", "inr", "$"}

_WORD_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20,
}

# Filler tokens customers type in chat that carry no order meaning.
_FILLER_WORDS = r"\b(?:mujhe|mujhko|chahiye|please|kripya|kindly)\b"


def _normalize(text: str) -> str:
    """Lowercase-safe cleanup: word-numbers -> digits, drop filler words."""
    t = re.sub(_FILLER_WORDS, " ", text, flags=re.IGNORECASE)
    t = re.sub(r"[^\S\n]+", " ", t)  # collapse spaces/tabs, keep newlines
    for word, num in _WORD_NUMBERS.items():
        t = re.sub(rf"\b{word}\b", str(num), t, flags=re.IGNORECASE)
    return t.strip()


def _valid_item(desc: str, qty: float, price: float) -> bool:
    d = desc.strip().lower()
    return (bool(d) and d not in _UNIT_WORDS
            and re.search(r"[A-Za-z]", d) is not None
            and 0 < qty <= 100000 and 0 <= price <= 10000000)


def parse_with_regex(text: str) -> dict:
    items: list[dict] = []
    customer_name = ""

    # name hints, one line at a time: "I am X", "name: X", "this is X".
    # Prefix matching is case-insensitive; the captured name itself must be
    # capitalized words (case-sensitive) so trailing chat words like "ten"
    # are never swallowed into the name.
    for _line in text.splitlines():
        m = re.search(
            r"(?i:\bi am\b|\bi'm\b|\bthis is\b|\bmy name is\b|name\s*[:\-])"
            r"\s*([A-Z][a-z]+(?:[ \t]+[A-Z][a-z.'\-]+){0,2})",
            _line)
        if m and not re.search(r"order|invoice|bill|here|ready|done|cancel",
                               m.group(1), re.IGNORECASE):
            customer_name = m.group(1).strip(" .'-")
            break

    lines = re.split(r"[\n;]+", _normalize(text))
    for line in lines:
        line = line.strip(" -•\t")
        if not line:
            continue
        # pattern 1: qty-first, anchored: "2x paracetamol 500mg @ 45"
        m = re.search(
            rf"^\s*(?P<qty>\d+(?:\.\d+)?)\s*(?:x|pcs|pc|qty)?(?![A-Za-z])\s*"
            rf"(?P<desc>[A-Za-z][\w\s\-\.\(\)\/]*?)\s*"
            rf"(?:@|at|[-–]|for)?\s*"
            rf"{_CURRENCY_SYMBOLS}?\s*(?P<price>\d+(?:\.\d+)?)\s*"
            rf"(?:{_CURRENCY_SYMBOLS})?\s*(?:each|per|/pc)?\s*$",
            line, re.IGNORECASE)
        if m:
            qty = float(m.group("qty"))
            desc = m.group("desc").strip(" -")
            price = float(m.group("price"))
            if _valid_item(desc, qty, price):
                items.append({"description": desc, "qty": qty, "unit_price": price})
                continue
        # pattern 2: "paneer tikka 2 x 250" (desc, qty, price)
        m = re.search(
            rf"^(?P<desc>[A-Za-z][\w\s\-\.]*?)\s+(?P<qty>\d+(?:\.\d+)?)\s*[x×]\s*"
            rf"{_CURRENCY_SYMBOLS}?\s*(?P<price>\d+(?:\.\d+)?)\s*$",
            line, re.IGNORECASE)
        if m:
            qty = float(m.group("qty"))
            desc = m.group("desc").strip(" -")
            price = float(m.group("price"))
            if _valid_item(desc, qty, price):
                items.append({"description": desc, "qty": qty, "unit_price": price})
                continue
        # pattern 3: qty-first with loose separators: "5 mask, 20 rs wale"
        m = re.search(
            rf"^\s*(?P<qty>\d+(?:\.\d+)?)\s+"
            rf"(?P<desc>[A-Za-z][\w\s\-\.\(\)]*?)\s*,?\s*"
            rf"(?:{_CURRENCY_SYMBOLS}\s*)?(?P<price>\d+(?:\.\d+)?)\s*"
            rf"(?:{_CURRENCY_SYMBOLS})?\s*(?:each|wale|wali)?\s*$",
            line, re.IGNORECASE)
        if m:
            qty = float(m.group("qty"))
            desc = m.group("desc").strip(" -,")
            price = float(m.group("price"))
            if _valid_item(desc, qty, price):
                items.append({"description": desc, "qty": qty, "unit_price": price})
                continue
        # pattern 4: desc-first, qty implied 1: "naan: 60" | "paneer tikka - 250"
        m = re.search(
            rf"^(?P<desc>[A-Za-z][\w\s\-\.\(\)]*?)\s*[:–—@\-]\s*"
            rf"(?:{_CURRENCY_SYMBOLS}\s*)?(?P<price>\d+(?:\.\d+)?)\s*$",
            line, re.IGNORECASE)
        if m and not re.match(r"^(total|subtotal|grand|tax|gst|delivery)\b",
                              m.group("desc").strip(), re.IGNORECASE):
            desc = m.group("desc").strip(" -")
            price = float(m.group("price"))
            if _valid_item(desc, 1, price):
                items.append({"description": desc, "qty": 1.0, "unit_price": price})
                continue
    return {"customer_name": customer_name, "items": items, "engine": "regex"}


def parse_with_groq(text: str) -> dict | None:
    """Returns parsed dict or None on any failure (caller falls back)."""
    if not config.GROQ_API_KEY:
        return None
    import httpx
    system = (
        "You extract order line items from WhatsApp chat messages. "
        "Reply with ONLY valid JSON: "
        '{"customer_name": "...", "items": [{"description": "...", "qty": number, "unit_price": number}]}. '
        "qty defaults to 1, unit_price to 0 if unclear. No markdown, no commentary."
    )
    try:
        r = httpx.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {config.GROQ_API_KEY}"},
            json={
                "model": config.GROQ_MODEL,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": text[:2000]},
                ],
                "temperature": 0,
            },
            timeout=30,
        )
        r.raise_for_status()
        content = r.json()["choices"][0]["message"]["content"].strip()
        # strip accidental code fences
        content = re.sub(r"^```(?:json)?|```$", "", content).strip()
        data = json.loads(content)
        items = []
        for it in data.get("items", []):
            try:
                items.append({
                    "description": str(it["description"])[:200],
                    "qty": float(it.get("qty", 1) or 1),
                    "unit_price": float(it.get("unit_price", 0) or 0),
                })
            except (KeyError, TypeError, ValueError):
                continue
        return {"customer_name": str(data.get("customer_name", ""))[:100],
                "items": items, "engine": "groq"}
    except Exception:
        return None


def parse_order(text: str) -> dict:
    """Groq first, regex fallback. Always returns a dict."""
    groq = parse_with_groq(text)
    if groq and groq["items"]:
        return groq
    return parse_with_regex(text)
