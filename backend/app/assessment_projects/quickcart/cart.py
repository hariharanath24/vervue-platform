"""Cart service coordinating product data and pricing."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from app.assessment_projects.quickcart.pricing import calculate_order_total


def preview_cart(
    lines: Sequence[Mapping[str, int]],
    coupon_code: str | None = None,
) -> dict[str, int]:
    """Build the customer-facing cart preview from normalized line items."""
    total_paise = calculate_order_total(lines, coupon_code)
    return {"total_paise": total_paise, "line_count": len(lines)}
