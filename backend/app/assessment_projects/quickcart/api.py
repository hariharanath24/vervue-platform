"""FastAPI application factory for the curated QuickCart project."""

from __future__ import annotations

import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from app.assessment_projects.quickcart.cart import preview_cart
from app.assessment_projects.quickcart.database import connect, initialize_database
from app.assessment_projects.quickcart.products import list_active_products


class CartPreviewRequest(BaseModel):
    items: list[dict[str, int]] = Field(min_length=1, max_length=100)
    coupon_code: str | None = Field(default=None, max_length=40)


def create_app(database_path: Path | str) -> FastAPI:
    resolved_path = Path(database_path)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        resolved_path.parent.mkdir(parents=True, exist_ok=True)
        initialize_database(resolved_path)
        yield

    app = FastAPI(title="QuickCart API", version="1.0.0", lifespan=lifespan)

    def get_connection():
        connection = connect(resolved_path)
        try:
            yield connection
        finally:
            connection.close()

    @app.get("/products")
    def products(
        search: Annotated[str, Query(max_length=100)] = "",
        connection: sqlite3.Connection = Depends(get_connection),
    ):
        return [product.__dict__ for product in list_active_products(connection, search)]

    @app.post("/cart/preview")
    def cart_preview(payload: CartPreviewRequest):
        try:
            return preview_cart(payload.items, payload.coupon_code)
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    return app
