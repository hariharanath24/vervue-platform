"""Pricing rules used by cart previews and order checkout."""

from __future__ import annotations

from collections.abc import Mapping, Sequence


def calculate_subtotal(
    items: Sequence[Mapping[str, int]],
) -> int:
    """Return the cart subtotal in paise after validating quantities."""
    subtotal = 0
    for item in items:
        quantity = item["quantity"]
        unit_price = item["unit_price_paise"]
        if quantity <= 0 or unit_price < 0:
            raise ValueError("Cart quantities must be positive and prices non-negative.")
        subtotal += quantity * unit_price
    return subtotal


def apply_coupon(subtotal_paise: int, coupon_code: str | None) -> int:
    """Return the discount in paise for a currently supported coupon."""
    if subtotal_paise < 0:
        raise ValueError("Subtotal cannot be negative.")
    if not coupon_code:
        return 0
    normalized_code = coupon_code.strip().upper()
    if normalized_code == "SAVE10":
        return subtotal_paise // 10
    if normalized_code == "WELCOME250" and subtotal_paise >= 2_000_00:
        return 250_00
    return 0


def calculate_order_total(
    items: Sequence[Mapping[str, int]],
    coupon_code: str | None = None,
) -> int:
    """Calculate the payable total in paise before delivery charges."""
    subtotal = calculate_subtotal(items)
    discount = apply_coupon(subtotal, coupon_code)
    return max(0, subtotal - discount)
