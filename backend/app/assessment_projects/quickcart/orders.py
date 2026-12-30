"""Order orchestration across pricing, inventory, and payment services."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from app.assessment_projects.quickcart.inventory import reserve_stock
from app.assessment_projects.quickcart.models import Order, Product
from app.assessment_projects.quickcart.payments import PaymentGateway, authorize_payment
from app.assessment_projects.quickcart.pricing import calculate_order_total


def build_order_summary(
    order: Order,
    products_by_id: Mapping[str, Product],
) -> dict[str, object]:
    """Build a stable summary for the order API response."""
    items = [
        {
            "product_id": line.product_id,
            "name": products_by_id[line.product_id].name,
            "quantity": line.quantity,
            "unit_price_paise": products_by_id[line.product_id].unit_price_paise,
        }
        for line in order.lines
    ]
    return {
        "order_id": order.id,
        "status": order.status,
        "items": items,
        "total_paise": calculate_order_total(items),
    }


def confirm_order(
    order: Order,
    products_by_id: Mapping[str, Product],
    gateway: PaymentGateway,
) -> str:
    """Reserve all order lines, charge once, then mark the order paid."""
    if order.status != "pending":
        raise ValueError("Only pending orders can be confirmed.")

    reserved: list[tuple[Product, int]] = []
    payment_ref: str | None = None
    try:
        for line in order.lines:
            product = products_by_id[line.product_id]
            reserve_stock(product, line.quantity)
            reserved.append((product, line.quantity))

        summary = build_order_summary(order, products_by_id)
        payment_ref = authorize_payment(
            gateway,
            customer_id=order.customer_id,
            amount_paise=int(summary["total_paise"]),
            order_id=order.id,
        )
    finally:
        if payment_ref is None:
            for product, quantity in reserved:
                product.available_quantity += quantity

    if payment_ref is None:
        raise RuntimeError("Payment authorization did not return a reference.")
    order.status = "paid"
    return payment_ref


def calculate_lines_total(
    items: Sequence[Mapping[str, int]],
    coupon_code: str | None = None,
) -> int:
    """Adapter used by the checkout endpoint."""
    return calculate_order_total(items, coupon_code)
