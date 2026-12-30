"""Payment boundary used by the order service."""

from __future__ import annotations

from typing import Protocol


class PaymentGateway(Protocol):
    def charge(self, *, customer_id: str, amount_paise: int, idempotency_key: str) -> str:
        """Charge a customer and return the provider's payment reference."""


def authorize_payment(
    gateway: PaymentGateway,
    *,
    customer_id: str,
    amount_paise: int,
    order_id: str,
) -> str:
    if amount_paise <= 0:
        raise ValueError("Payment amount must be positive.")
    reference = gateway.charge(
        customer_id=customer_id,
        amount_paise=amount_paise,
        idempotency_key=f"quickcart-order-{order_id}",
    )
    if not reference or not reference.strip():
        raise RuntimeError("Payment provider returned an empty reference.")
    return reference
