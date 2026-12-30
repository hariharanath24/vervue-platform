"""Product catalogue access using parameterized SQLite queries."""

from __future__ import annotations

import sqlite3

from app.assessment_projects.quickcart.models import Product


def list_active_products(
    connection: sqlite3.Connection,
    search_term: str = "",
) -> list[Product]:
    query = "SELECT id, name, unit_price_paise, available_quantity, active FROM products WHERE active = 1"
    parameters: tuple[str, ...] = ()
    if search_term.strip():
        query += " AND name LIKE ?"
        parameters = (f"%{search_term.strip()}%",)
    query += " ORDER BY name"
    rows = connection.execute(query, parameters).fetchall()
    return [
        Product(
            id=row["id"],
            name=row["name"],
            unit_price_paise=row["unit_price_paise"],
            available_quantity=row["available_quantity"],
            active=bool(row["active"]),
        )
        for row in rows
    ]


def get_active_product(
    connection: sqlite3.Connection,
    product_id: str,
) -> Product | None:
    row = connection.execute(
        "SELECT id, name, unit_price_paise, available_quantity, active "
        "FROM products WHERE id = ? AND active = 1",
        (product_id,),
    ).fetchone()
    if row is None:
        return None
    return Product(
        id=row["id"],
        name=row["name"],
        unit_price_paise=row["unit_price_paise"],
        available_quantity=row["available_quantity"],
        active=bool(row["active"]),
    )
