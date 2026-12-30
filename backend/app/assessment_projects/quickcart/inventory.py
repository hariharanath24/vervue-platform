"""Inventory operations shared by checkout and the warehouse workflow."""

from __future__ import annotations

from collections.abc import Iterable

from app.assessment_projects.quickcart.models import Product


def reserve_stock(product: Product, quantity: int) -> None:
    """Reserve requested units, raising when the product cannot fulfill them."""
    if quantity <= 0:
        raise ValueError("Quantity must be positive.")
    if not product.active:
        raise ValueError("Product is not available for sale.")
    if quantity > product.available_quantity:
        raise ValueError("Insufficient inventory.")
    product.available_quantity -= quantity


def low_stock_products(
    products: Iterable[Product],
    threshold: int,
) -> list[Product]:
    """Return active products at or below the stock threshold."""
    return [
        product
        for product in products
        if product.active and product.available_quantity <= threshold
    ]
