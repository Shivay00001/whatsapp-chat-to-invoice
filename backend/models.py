"""Pydantic request/response models."""
from __future__ import annotations

from pydantic import BaseModel, Field


class LineItemIn(BaseModel):
    description: str = Field(min_length=1, max_length=200)
    qty: float = Field(default=1, gt=0, le=1_000_000)
    unit_price: float = Field(default=0, ge=0, le=1_000_000_000)


class ParseIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    currency: str = "INR"


class ParseOut(BaseModel):
    customer_name: str = ""
    items: list[LineItemIn]
    engine: str  # "groq" | "regex"


class InvoiceCreateIn(BaseModel):
    wa_id: str = Field(min_length=1, max_length=32)
    customer_name: str = Field(default="", max_length=100)
    text: str = Field(default="", max_length=4000)
    items: list[LineItemIn] | None = None
    currency: str = Field(default="INR", min_length=1, max_length=10)
