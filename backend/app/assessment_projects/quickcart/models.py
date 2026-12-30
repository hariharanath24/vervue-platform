"""Core domain records shared by QuickCart services."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Literal


@dataclass
class Product:
    id: str
    name: str
    unit_price_paise: int
    available_quantity: int
    active: bool = True


@dataclass
class CartLine:
    product_id: str
    quantity: int


@dataclass
class Order:
    id: str
    customer_id: str
    lines: list[CartLine]
    status: Literal["pending", "paid", "cancelled"] = "pending"
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
