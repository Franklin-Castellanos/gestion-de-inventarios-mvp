from __future__ import annotations

import json
import os
import unicodedata
from datetime import UTC, date, datetime
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError, field_validator

from app.db import DB_PATH, get_connection, init_db, utc_now


ROOT_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT_DIR / "app" / "static"
ROUNDING_MAP = {
    "round": ROUND_HALF_UP,
    "ceil": ROUND_CEILING,
    "floor": ROUND_FLOOR,
}
APP_ENV = os.getenv("APP_ENV", "development").strip().lower()
SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-key")
DEFAULT_ALLOWED_ORIGINS = {
    "development": ["http://127.0.0.1:8000", "http://localhost:8000"],
    "production": [],
}
ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "ALLOWED_ORIGINS",
        ",".join(DEFAULT_ALLOWED_ORIGINS.get(APP_ENV, [])),
    ).split(",")
    if origin.strip()
]

app = FastAPI(title="Ingreso de Productos", version="2.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS or [],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class UnitCreate(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    symbol: str = Field(min_length=1, max_length=20)
    category_id: int
    is_base: bool = False
    is_active: bool = True
    precision: int = Field(ge=0, le=6)
    rounding_type: Literal["round", "ceil", "floor"] = "round"
    factor_conversion_base: float = Field(gt=0)

    @field_validator("name", "symbol")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        return clean_text(value)


class FamilyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        return clean_text(value)


class ProductCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    brand: str = Field(min_length=1, max_length=120)
    family_id: int
    presentation_id: int
    quantity: float = Field(gt=0)
    expiration_date: date | None = None

    @field_validator("name", "brand")
    @classmethod
    def normalize_text(cls, value: str) -> str:
        return clean_text(value)


class PresentationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    unit_id: int
    unit_quantity: float = Field(gt=0)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        return clean_text(value)


class UnitConversionRequest(BaseModel):
    quantity: float = Field(gt=0)
    from_unit_id: int
    to_unit_id: int


class UnitActiveUpdate(BaseModel):
    is_active: bool


class UnitConversionCreate(BaseModel):
    from_unit_id: int
    to_unit_id: int
    factor: float = Field(gt=0)


class InventoryReceiptCreate(BaseModel):
    product_id: int
    quantity: float = Field(gt=0)
    unit_cost: float = Field(ge=0)
    reason: str | None = Field(default=None, max_length=250)

    @field_validator("reason")
    @classmethod
    def normalize_reason(cls, value: str | None) -> str | None:
        return clean_text(value) if value else None


class InventoryAdjustmentCreate(BaseModel):
    product_id: int
    unit_id: int
    quantity: float = Field(gt=0)
    movement_type: Literal["AJUSTE_POSITIVO", "AJUSTE_NEGATIVO"]
    reason: str = Field(min_length=1, max_length=250)

    @field_validator("reason")
    @classmethod
    def normalize_adjustment_reason(cls, value: str) -> str:
        return clean_text(value)


def log_audit(connection, entity_type: str, entity_id: int, action: str, payload: dict | None = None) -> None:
    connection.execute(
        """
        INSERT INTO unit_audit_logs(entity_type, entity_id, action, payload, created_at)
        VALUES(?, ?, ?, ?, ?)
        """,
        (
            entity_type,
            entity_id,
            action,
            json.dumps(payload or {}, ensure_ascii=False),
            utc_now(),
        ),
    )


def clean_text(value: str) -> str:
    normalized = value.strip()
    if any(marker in normalized for marker in ("Ã", "Â", "â")):
        try:
            normalized = normalized.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    normalized = unicodedata.normalize("NFC", normalized)
    if any(token in normalized for token in ("<", ">", "javascript:", "data:")):
        raise ValueError("El texto contiene caracteres no permitidos.")
    return normalized


def sanitize_value(value):
    if isinstance(value, str):
        return clean_text(value)
    if isinstance(value, dict):
        return {key: sanitize_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [sanitize_value(item) for item in value]
    return value


def error_payload(detail: str, code: str, status_code: int) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"detail": sanitize_value(detail), "code": code})


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


@app.exception_handler(HTTPException)
async def http_exception_handler(_: Request, exc: HTTPException):
    default_codes = {
        400: "bad_request",
        404: "not_found",
        409: "conflict",
        422: "validation_error",
    }
    code = default_codes.get(exc.status_code, "http_error")
    return error_payload(str(exc.detail), code, exc.status_code)


@app.exception_handler(ValidationError)
async def validation_exception_handler(_: Request, exc: ValidationError):
    detail = exc.errors()[0]["msg"] if exc.errors() else "Datos inválidos."
    return error_payload(detail, "validation_error", 422)


@app.exception_handler(RequestValidationError)
async def request_validation_exception_handler(_: Request, exc: RequestValidationError):
    detail = exc.errors()[0]["msg"] if exc.errors() else "Datos inválidos."
    return error_payload(detail, "validation_error", 422)


@app.exception_handler(ValueError)
async def value_exception_handler(_: Request, exc: ValueError):
    return error_payload(str(exc), "validation_error", 422)


@app.exception_handler(Exception)
async def generic_exception_handler(_: Request, exc: Exception):
    return error_payload("Ocurrió un error interno.", "internal_error", 500)


def quantize_value(value: Decimal, precision: int, rounding_type: str) -> Decimal:
    if precision == 0:
        quantizer = Decimal("1")
    else:
        quantizer = Decimal("1").scaleb(-precision)
    return value.quantize(quantizer, rounding=ROUNDING_MAP[rounding_type])


def get_category_or_404(connection, category_id: int):
    category = connection.execute(
        "SELECT id, name FROM unit_categories WHERE id = ?",
        (category_id,),
    ).fetchone()
    if category is None:
        raise HTTPException(status_code=404, detail="Categoría no encontrada.")
    return category


def get_unit_or_404(connection, unit_id: int):
    unit = connection.execute(
        """
        SELECT
            units.id,
            units.name,
            units.symbol,
            units.category_id,
            unit_categories.name AS category_name,
            units.is_base,
            units.is_active,
            units.precision,
            units.rounding_type,
            units.factor_conversion_base,
            units.created_at,
            units.updated_at
        FROM units
        JOIN unit_categories ON unit_categories.id = units.category_id
        WHERE units.id = ?
        """,
        (unit_id,),
    ).fetchone()
    if unit is None:
        raise HTTPException(status_code=404, detail="Unidad no encontrada.")
    return unit


def get_base_unit(connection, category_id: int):
    unit = connection.execute(
        """
        SELECT
            units.id,
            units.name,
            units.symbol,
            units.category_id,
            unit_categories.name AS category_name,
            units.is_base,
            units.is_active,
            units.precision,
            units.rounding_type,
            units.factor_conversion_base,
            units.created_at,
            units.updated_at
        FROM units
        JOIN unit_categories ON unit_categories.id = units.category_id
        WHERE units.category_id = ? AND units.is_base = 1
        """,
        (category_id,),
    ).fetchone()
    if unit is None:
        raise HTTPException(status_code=409, detail="La categoría no tiene unidad base configurada.")
    return unit


def is_truthy(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def list_units_payload(connection, *, include_inactive: bool) -> list[dict]:
    query = """
        SELECT
            units.id,
            units.name,
            units.symbol,
            units.category_id,
            unit_categories.name AS category_name,
            units.is_base,
            units.is_active,
            units.precision,
            units.rounding_type,
            units.factor_conversion_base,
            units.created_at,
            units.updated_at
        FROM units
        JOIN unit_categories ON unit_categories.id = units.category_id
    """
    params: tuple = ()
    if not include_inactive:
        query += " WHERE units.is_active = 1"
    query += " ORDER BY unit_categories.name, units.is_base DESC, units.factor_conversion_base, units.name"
    return [dict(row) for row in connection.execute(query, params).fetchall()]


def list_families_payload(connection, *, include_inactive: bool) -> list[dict]:
    query = "SELECT id, name, is_active, created_at, updated_at FROM families"
    if not include_inactive:
        query += " WHERE is_active = 1"
    query += " ORDER BY name"
    return [dict(row) for row in connection.execute(query).fetchall()]


def list_presentations_payload(connection, *, include_inactive: bool) -> list[dict]:
    query = """
        SELECT
            presentations.id,
            presentations.name,
            presentations.unit_quantity,
            presentations.unit_id,
            presentations.is_active,
            presentations.created_at,
            presentations.updated_at,
            units.name AS unit_name,
            units.symbol AS unit_symbol,
            unit_categories.name AS category_name
        FROM presentations
        JOIN units ON units.id = presentations.unit_id
        JOIN unit_categories ON unit_categories.id = units.category_id
    """
    if not include_inactive:
        query += " WHERE presentations.is_active = 1"
    query += " ORDER BY presentations.name"
    return [dict(row) for row in connection.execute(query).fetchall()]


def list_products_payload(connection, *, include_inactive: bool) -> list[dict]:
    query = """
        SELECT
            products.id,
            products.name,
            products.brand,
            products.family_id,
            families.name AS family_name,
            products.base_unit_id,
            units.name AS base_unit_name,
            units.symbol AS base_unit_symbol,
            unit_categories.name AS category_name,
            products.presentation_id,
            presentations.name AS presentation_name,
            presentations.unit_quantity AS presentation_unit_quantity,
            presentations.unit_id AS presentation_unit_id,
            presentation_units.symbol AS presentation_unit_symbol,
            products.quantity,
            products.expiration_date,
            products.is_active,
            products.created_at,
            products.updated_at
        FROM products
        JOIN families ON families.id = products.family_id
        JOIN units ON units.id = products.base_unit_id
        JOIN unit_categories ON unit_categories.id = units.category_id
        LEFT JOIN presentations ON presentations.id = products.presentation_id
        LEFT JOIN units AS presentation_units ON presentation_units.id = presentations.unit_id
    """
    if not include_inactive:
        query += " WHERE products.is_active = 1"
    query += " ORDER BY products.name, products.brand"
    return [dict(row) for row in connection.execute(query).fetchall()]


def get_family_or_404(connection, family_id: int):
    family = connection.execute(
        "SELECT id, name, is_active, created_at, updated_at FROM families WHERE id = ?",
        (family_id,),
    ).fetchone()
    if family is None:
        raise HTTPException(status_code=404, detail="Familia no encontrada.")
    return family


def get_presentation_or_404(connection, presentation_id: int):
    presentation = connection.execute(
        """
        SELECT
            presentations.id,
            presentations.name,
            presentations.unit_quantity,
            presentations.unit_id,
            presentations.is_active,
            presentations.created_at,
            presentations.updated_at,
            units.category_id,
            units.name AS unit_name,
            units.symbol AS unit_symbol
        FROM presentations
        JOIN units ON units.id = presentations.unit_id
        WHERE presentations.id = ?
        """,
        (presentation_id,),
    ).fetchone()
    if presentation is None:
        raise HTTPException(status_code=404, detail="Presentación no encontrada.")
    return presentation


def get_product_or_404(connection, product_id: int):
    product = connection.execute(
        """
        SELECT
            products.id,
            products.name,
            products.brand,
            products.family_id,
            products.base_unit_id,
            products.presentation_id,
            products.quantity,
            products.expiration_date,
            products.unit_cost,
            products.is_active,
            products.created_at,
            products.updated_at,
            families.name AS family_name,
            units.category_id,
            units.name AS base_unit_name,
            units.symbol AS base_unit_symbol,
            presentations.name AS presentation_name,
            presentations.unit_quantity AS presentation_unit_quantity,
            presentations.unit_id AS presentation_unit_id,
            presentation_units.symbol AS presentation_unit_symbol
        FROM products
        JOIN families ON families.id = products.family_id
        JOIN units ON units.id = products.base_unit_id
        LEFT JOIN presentations ON presentations.id = products.presentation_id
        LEFT JOIN units AS presentation_units ON presentation_units.id = presentations.unit_id
        WHERE products.id = ?
        """,
        (product_id,),
    ).fetchone()
    if product is None:
        raise HTTPException(status_code=404, detail="Producto no encontrado.")
    return product


def get_product_stock_base(connection, product_id: int) -> Decimal:
    row = connection.execute(
        """
        SELECT COALESCE(SUM(quantity_base), 0) AS stock
        FROM inventory_movements
        WHERE product_id = ?
        """,
        (product_id,),
    ).fetchone()
    return Decimal(str(row["stock"] or 0))


def ensure_active_family(family) -> None:
    if not family["is_active"]:
        raise HTTPException(status_code=409, detail="No puedes usar una familia inactiva.")


def ensure_active_presentation(presentation) -> None:
    if not presentation["is_active"]:
        raise HTTPException(status_code=409, detail="No puedes usar una presentación inactiva.")


def record_inventory_movement(
    connection,
    *,
    product_id: int,
    movement_type: str,
    quantity: Decimal,
    unit_id: int,
    quantity_base: Decimal,
    presentation_id: int | None,
    unit_cost: Decimal | None,
    total_cost: Decimal | None,
    reason: str | None,
) -> int:
    cursor = connection.execute(
        """
        INSERT INTO inventory_movements(
            product_id,
            movement_type,
            quantity,
            unit_id,
            quantity_base,
            presentation_id,
            unit_cost,
            total_cost,
            reason,
            created_at
        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            product_id,
            movement_type,
            float(quantity),
            unit_id,
            float(quantity_base),
            presentation_id,
            float(unit_cost) if unit_cost is not None else None,
            float(total_cost) if total_cost is not None else None,
            reason,
            utc_now(),
        ),
    )
    log_audit(
        connection,
        "inventory_movement",
        cursor.lastrowid,
        "created",
        {
            "product_id": product_id,
            "movement_type": movement_type,
            "quantity": float(quantity),
            "unit_id": unit_id,
            "quantity_base": float(quantity_base),
            "presentation_id": presentation_id,
            "unit_cost": float(unit_cost) if unit_cost is not None else None,
            "total_cost": float(total_cost) if total_cost is not None else None,
            "reason": reason,
        },
    )
    return cursor.lastrowid


def list_inventory_movements_payload(
    connection,
    *,
    product_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> list[dict]:
    query = """
        SELECT
            inventory_movements.id,
            inventory_movements.product_id,
            products.name AS product_name,
            products.brand AS product_brand,
            inventory_movements.movement_type,
            inventory_movements.quantity,
            inventory_movements.quantity_base,
            inventory_movements.unit_cost,
            inventory_movements.total_cost,
            inventory_movements.reason,
            inventory_movements.created_at,
            units.symbol AS unit_symbol,
            base_units.symbol AS base_unit_symbol,
            presentations.name AS presentation_name
        FROM inventory_movements
        JOIN products ON products.id = inventory_movements.product_id
        JOIN units ON units.id = inventory_movements.unit_id
        JOIN units AS base_units ON base_units.id = products.base_unit_id
        LEFT JOIN presentations ON presentations.id = inventory_movements.presentation_id
        WHERE 1 = 1
    """
    params: list = []
    if product_id is not None:
        query += " AND inventory_movements.product_id = ?"
        params.append(product_id)
    if date_from is not None:
        query += " AND date(inventory_movements.created_at) >= date(?)"
        params.append(date_from.isoformat())
    if date_to is not None:
        query += " AND date(inventory_movements.created_at) <= date(?)"
        params.append(date_to.isoformat())
    query += " ORDER BY inventory_movements.created_at DESC, inventory_movements.id DESC"
    return [dict(row) for row in connection.execute(query, tuple(params)).fetchall()]


def list_inventory_stock_payload(connection, *, include_inactive: bool = False) -> list[dict]:
    query = """
        SELECT
            products.id AS product_id,
            products.name AS product_name,
            products.brand AS product_brand,
            products.is_active,
            families.name AS family_name,
            products.base_unit_id,
            products.presentation_id,
            presentations.name AS presentation_name,
            presentations.unit_quantity AS presentation_unit_quantity,
            presentations.unit_id AS presentation_unit_id,
            presentation_units.symbol AS presentation_unit_symbol,
            base_units.name AS base_unit_name,
            base_units.symbol AS base_unit_symbol,
            COALESCE(SUM(inventory_movements.quantity_base), 0) AS stock_base_quantity
        FROM products
        JOIN families ON families.id = products.family_id
        JOIN units AS base_units ON base_units.id = products.base_unit_id
        LEFT JOIN presentations ON presentations.id = products.presentation_id
        LEFT JOIN units AS presentation_units ON presentation_units.id = presentations.unit_id
        LEFT JOIN inventory_movements ON inventory_movements.product_id = products.id
    """
    if not include_inactive:
        query += " WHERE products.is_active = 1"
    query += """
        GROUP BY
            products.id,
            products.name,
            products.brand,
            products.is_active,
            families.name,
            products.base_unit_id,
            products.presentation_id,
            presentations.name,
            presentations.unit_quantity,
            presentations.unit_id,
            presentation_units.symbol,
            base_units.name,
            base_units.symbol
        ORDER BY products.name, products.brand
    """
    payload = []
    for row in connection.execute(query).fetchall():
        item = dict(row)
        stock_base = Decimal(str(item["stock_base_quantity"] or 0))
        item["stock_base_quantity"] = float(stock_base)
        if item["presentation_name"] and item["presentation_unit_quantity"] and item["presentation_unit_id"]:
            presentation_conversion = convert_quantity(
                connection,
                float(item["presentation_unit_quantity"]),
                int(item["presentation_unit_id"]),
                int(item["base_unit_id"]),
            )
            presentation_size = Decimal(str(presentation_conversion["quantity_base"]))
            if presentation_size > 0:
                item["presentation_equivalent"] = float((stock_base / presentation_size).quantize(Decimal("0.001")))
            else:
                item["presentation_equivalent"] = None
        else:
            item["presentation_equivalent"] = None
        payload.append(item)
    return payload


def find_direct_factor(connection, from_unit_id: int, to_unit_id: int) -> Decimal | None:
    direct = connection.execute(
        """
        SELECT factor
        FROM unit_conversions
        WHERE from_unit_id = ? AND to_unit_id = ?
        """,
        (from_unit_id, to_unit_id),
    ).fetchone()
    if direct is not None:
        return Decimal(str(direct["factor"]))

    reverse = connection.execute(
        """
        SELECT factor
        FROM unit_conversions
        WHERE from_unit_id = ? AND to_unit_id = ?
        """,
        (to_unit_id, from_unit_id),
    ).fetchone()
    if reverse is not None:
        return Decimal("1") / Decimal(str(reverse["factor"]))

    return None


def factor_to_base(connection, unit) -> Decimal:
    if unit["is_base"]:
        return Decimal("1")
    base_unit = get_base_unit(connection, unit["category_id"])
    direct_factor = find_direct_factor(connection, unit["id"], base_unit["id"])
    if direct_factor is not None:
        return direct_factor
    return Decimal(str(unit["factor_conversion_base"]))


def convert_quantity(connection, quantity: float, from_unit_id: int, to_unit_id: int) -> dict:
    from_unit = get_unit_or_404(connection, from_unit_id)
    to_unit = get_unit_or_404(connection, to_unit_id)

    if from_unit["category_id"] != to_unit["category_id"]:
        raise HTTPException(
            status_code=409,
            detail="Solo puedes convertir entre unidades de la misma categoría.",
        )

    original_quantity = Decimal(str(quantity))
    if from_unit["id"] == to_unit["id"]:
        converted = quantize_value(original_quantity, to_unit["precision"], to_unit["rounding_type"])
        return {
            "quantity": float(original_quantity),
            "quantity_base": float(original_quantity * factor_to_base(connection, from_unit)),
            "converted_quantity": float(converted),
            "from_unit": dict(from_unit),
            "to_unit": dict(to_unit),
        }

    direct_factor = find_direct_factor(connection, from_unit["id"], to_unit["id"])
    if direct_factor is not None:
        converted_value = original_quantity * direct_factor
    else:
        quantity_base = original_quantity * factor_to_base(connection, from_unit)
        if to_unit["is_base"]:
            converted_value = quantity_base
        else:
            converted_value = quantity_base / factor_to_base(connection, to_unit)

    converted_quantity = quantize_value(
        converted_value,
        to_unit["precision"],
        to_unit["rounding_type"],
    )
    quantity_base = original_quantity * factor_to_base(connection, from_unit)
    return {
        "quantity": float(original_quantity),
        "quantity_base": float(quantity_base),
        "converted_quantity": float(converted_quantity),
        "from_unit": dict(from_unit),
        "to_unit": dict(to_unit),
    }


@app.on_event("startup")
def startup_event() -> None:
    init_db()


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "environment": APP_ENV}


@app.get("/api/catalog")
def get_catalog(include_inactive: bool = Query(default=False)) -> dict[str, list[dict]]:
    with get_connection() as connection:
        categories = [
            dict(row)
            for row in connection.execute(
                "SELECT id, name, created_at, updated_at FROM unit_categories ORDER BY name"
            ).fetchall()
        ]
        units = list_units_payload(connection, include_inactive=include_inactive)
        conversions = [
            dict(row)
            for row in connection.execute(
                """
                SELECT
                    unit_conversions.id,
                    unit_conversions.from_unit_id,
                    from_unit.name AS from_unit_name,
                    from_unit.symbol AS from_unit_symbol,
                    unit_conversions.to_unit_id,
                    to_unit.name AS to_unit_name,
                    to_unit.symbol AS to_unit_symbol,
                    unit_conversions.factor
                FROM unit_conversions
                JOIN units AS from_unit ON from_unit.id = unit_conversions.from_unit_id
                JOIN units AS to_unit ON to_unit.id = unit_conversions.to_unit_id
                ORDER BY from_unit.category_id, from_unit.name, to_unit.name
                """
            ).fetchall()
        ]
        families = list_families_payload(connection, include_inactive=include_inactive)
        presentations = list_presentations_payload(connection, include_inactive=include_inactive)
        products = list_products_payload(connection, include_inactive=include_inactive)

    return sanitize_value({
        "categories": categories,
        "units": units,
        "conversions": conversions,
        "families": families,
        "presentations": presentations,
        "products": products,
    })


@app.get("/api/unit-categories")
def list_unit_categories() -> list[dict]:
    return get_catalog(include_inactive=True)["categories"]


@app.get("/api/units")
def list_units(include_inactive: bool = Query(default=False)) -> list[dict]:
    return get_catalog(include_inactive=include_inactive)["units"]


@app.post("/api/units", status_code=201)
def create_unit(payload: UnitCreate) -> dict:
    with get_connection() as connection:
        get_category_or_404(connection, payload.category_id)

        if payload.is_base and payload.factor_conversion_base != 1:
            raise HTTPException(
                status_code=409,
                detail="La unidad base debe tener factor de conversión igual a 1.",
            )

        duplicate_name = connection.execute(
            "SELECT id FROM units WHERE name = ? AND category_id = ?",
            (payload.name, payload.category_id),
        ).fetchone()
        if duplicate_name is not None:
            raise HTTPException(
                status_code=409,
                detail="Ya existe una unidad con ese nombre en esta categoría.",
            )

        duplicate_symbol = connection.execute(
            "SELECT id FROM units WHERE symbol = ? AND category_id = ?",
            (payload.symbol, payload.category_id),
        ).fetchone()
        if duplicate_symbol is not None:
            raise HTTPException(
                status_code=409,
                detail="Ya existe una unidad con ese símbolo en esta categoría.",
            )

        if payload.is_base:
            existing_base = connection.execute(
                "SELECT id FROM units WHERE category_id = ? AND is_base = 1",
                (payload.category_id,),
            ).fetchone()
            if existing_base is not None:
                raise HTTPException(
                    status_code=409,
                    detail="Ya existe una unidad base para esta categoría.",
                )

        now = utc_now()
        cursor = connection.execute(
            """
            INSERT INTO units(
                name,
                symbol,
                category_id,
                is_base,
                is_active,
                precision,
                rounding_type,
                factor_conversion_base,
                created_at,
                updated_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload.name,
                payload.symbol,
                payload.category_id,
                1 if payload.is_base else 0,
                1 if payload.is_active else 0,
                payload.precision,
                payload.rounding_type,
                1 if payload.is_base else payload.factor_conversion_base,
                now,
                now,
            ),
        )
        unit_id = cursor.lastrowid
        log_audit(connection, "unit", unit_id, "created", payload.model_dump())
        connection.commit()
        return {"id": unit_id}


@app.patch("/api/units/{unit_id}/active")
def update_unit_active(unit_id: int, payload: UnitActiveUpdate) -> dict:
    with get_connection() as connection:
        unit = get_unit_or_404(connection, unit_id)
        if unit["is_base"] and not payload.is_active:
            raise HTTPException(
                status_code=409,
                detail="No puedes desactivar una unidad base.",
            )
        if not payload.is_active:
            linked_presentations = connection.execute(
                "SELECT COUNT(*) FROM presentations WHERE unit_id = ? AND is_active = 1",
                (unit_id,),
            ).fetchone()[0]
            linked_products = connection.execute(
                "SELECT COUNT(*) FROM products WHERE base_unit_id = ? AND is_active = 1",
                (unit_id,),
            ).fetchone()[0]
            movement_usage = connection.execute(
                "SELECT COUNT(*) FROM inventory_movements WHERE unit_id = ?",
                (unit_id,),
            ).fetchone()[0]
            if linked_presentations or linked_products or movement_usage:
                raise HTTPException(
                    status_code=409,
                    detail="No puedes desactivar esta unidad porque tiene registros activos o movimientos asociados.",
                )

        connection.execute(
            "UPDATE units SET is_active = ?, updated_at = ? WHERE id = ?",
            (1 if payload.is_active else 0, utc_now(), unit_id),
        )
        log_audit(connection, "unit", unit_id, "active_changed", {"is_active": payload.is_active})
        connection.commit()
        return {"id": unit_id, "is_active": payload.is_active}


@app.delete("/api/units/{unit_id}", status_code=204, response_class=Response)
def delete_unit(unit_id: int) -> Response:
    with get_connection() as connection:
        unit = get_unit_or_404(connection, unit_id)
        if unit["is_base"]:
            raise HTTPException(status_code=409, detail="No puedes eliminar una unidad base.")
        linked_presentations = connection.execute(
            "SELECT COUNT(*) FROM presentations WHERE unit_id = ? AND is_active = 1",
            (unit_id,),
        ).fetchone()[0]
        linked_products = connection.execute(
            "SELECT COUNT(*) FROM products WHERE base_unit_id = ? AND is_active = 1",
            (unit_id,),
        ).fetchone()[0]
        movement_usage = connection.execute(
            "SELECT COUNT(*) FROM inventory_movements WHERE unit_id = ?",
            (unit_id,),
        ).fetchone()[0]
        if linked_presentations or linked_products or movement_usage:
            raise HTTPException(
                status_code=409,
                detail="No puedes eliminar esta unidad porque tiene registros activos o movimientos asociados.",
            )

        connection.execute(
            "UPDATE units SET is_active = 0, updated_at = ? WHERE id = ?",
            (utc_now(), unit_id),
        )
        log_audit(connection, "unit", unit_id, "soft_deleted", {})
        connection.commit()
    return Response(status_code=204)


@app.get("/api/unit-conversions")
def list_unit_conversions() -> list[dict]:
    return get_catalog(include_inactive=True)["conversions"]


@app.post("/api/unit-conversions", status_code=201)
def create_unit_conversion(payload: UnitConversionCreate) -> dict:
    with get_connection() as connection:
        if payload.from_unit_id == payload.to_unit_id:
            raise HTTPException(status_code=409, detail="La conversión debe usar unidades diferentes.")

        from_unit = get_unit_or_404(connection, payload.from_unit_id)
        to_unit = get_unit_or_404(connection, payload.to_unit_id)
        if from_unit["category_id"] != to_unit["category_id"]:
            raise HTTPException(
                status_code=409,
                detail="Solo puedes relacionar unidades de la misma categoría.",
            )

        duplicate = connection.execute(
            """
            SELECT id
            FROM unit_conversions
            WHERE (from_unit_id = ? AND to_unit_id = ?)
               OR (from_unit_id = ? AND to_unit_id = ?)
            """,
            (payload.from_unit_id, payload.to_unit_id, payload.to_unit_id, payload.from_unit_id),
        ).fetchone()
        if duplicate is not None:
            raise HTTPException(
                status_code=409,
                detail="Ya existe una relación de conversión entre estas unidades.",
            )

        now = utc_now()
        direct = connection.execute(
            """
            INSERT INTO unit_conversions(from_unit_id, to_unit_id, factor, created_at, updated_at)
            VALUES(?, ?, ?, ?, ?)
            """,
            (payload.from_unit_id, payload.to_unit_id, payload.factor, now, now),
        )
        connection.execute(
            """
            INSERT INTO unit_conversions(from_unit_id, to_unit_id, factor, created_at, updated_at)
            VALUES(?, ?, ?, ?, ?)
            """,
            (
                payload.to_unit_id,
                payload.from_unit_id,
                1 / payload.factor,
                now,
                now,
            ),
        )
        log_audit(connection, "unit_conversion", direct.lastrowid, "created", payload.model_dump())
        connection.commit()
        return {"id": direct.lastrowid}


@app.delete("/api/unit-conversions/{conversion_id}", status_code=204, response_class=Response)
def delete_unit_conversion(conversion_id: int) -> Response:
    with get_connection() as connection:
        conversion = connection.execute(
            """
            SELECT id, from_unit_id, to_unit_id
            FROM unit_conversions
            WHERE id = ?
            """,
            (conversion_id,),
        ).fetchone()
        if conversion is None:
            raise HTTPException(status_code=404, detail="Conversión no encontrada.")

        connection.execute(
            """
            DELETE FROM unit_conversions
            WHERE (from_unit_id = ? AND to_unit_id = ?)
               OR (from_unit_id = ? AND to_unit_id = ?)
            """,
            (
                conversion["from_unit_id"],
                conversion["to_unit_id"],
                conversion["to_unit_id"],
                conversion["from_unit_id"],
            ),
        )
        log_audit(connection, "unit_conversion", conversion_id, "deleted", {})
        connection.commit()
    return Response(status_code=204)


@app.post("/api/units/convert")
def convert_units(payload: UnitConversionRequest) -> dict:
    with get_connection() as connection:
        return convert_quantity(connection, payload.quantity, payload.from_unit_id, payload.to_unit_id)


@app.get("/api/families")
def list_families(include_inactive: bool = Query(default=False)) -> list[dict]:
    return get_catalog(include_inactive=include_inactive)["families"]


@app.post("/api/families", status_code=201)
def create_family(payload: FamilyCreate) -> dict:
    with get_connection() as connection:
        try:
            now = utc_now()
            cursor = connection.execute(
                "INSERT INTO families(name, is_active, created_at, updated_at) VALUES(?, 1, ?, ?)",
                (payload.name, now, now),
            )
            log_audit(connection, "family", cursor.lastrowid, "created", payload.model_dump())
            connection.commit()
        except Exception as error:
            if "UNIQUE constraint failed" in str(error):
                raise HTTPException(status_code=409, detail="La familia ya existe.")
            raise HTTPException(status_code=400, detail="No se pudo crear la familia.")
        return {"id": cursor.lastrowid, "name": payload.name}


@app.patch("/api/families/{family_id}")
def update_family(family_id: int, payload: FamilyCreate) -> dict:
    with get_connection() as connection:
        get_family_or_404(connection, family_id)
        try:
            connection.execute(
                "UPDATE families SET name = ?, updated_at = ? WHERE id = ?",
                (payload.name, utc_now(), family_id),
            )
            log_audit(connection, "family", family_id, "updated", payload.model_dump())
            connection.commit()
        except Exception as error:
            if "UNIQUE constraint failed" in str(error):
                raise HTTPException(status_code=409, detail="La familia ya existe.")
            raise HTTPException(status_code=400, detail="No se pudo editar la familia.")
    return {"id": family_id, "name": payload.name}


@app.delete("/api/families/{family_id}", status_code=204, response_class=Response)
def delete_family(family_id: int) -> Response:
    with get_connection() as connection:
        get_family_or_404(connection, family_id)
        used_by_products = connection.execute(
            "SELECT COUNT(*) FROM products WHERE family_id = ? AND is_active = 1",
            (family_id,),
        ).fetchone()[0]
        if used_by_products:
            raise HTTPException(
                status_code=409,
                detail="No puedes eliminar esta familia porque tiene productos asociados.",
            )
        connection.execute(
            "UPDATE families SET is_active = 0, updated_at = ? WHERE id = ?",
            (utc_now(), family_id),
        )
        log_audit(connection, "family", family_id, "soft_deleted", {})
        connection.commit()
    return Response(status_code=204)


@app.get("/api/presentations")
def list_presentations(include_inactive: bool = Query(default=False)) -> list[dict]:
    return get_catalog(include_inactive=include_inactive)["presentations"]


@app.post("/api/presentations", status_code=201)
def create_presentation(payload: PresentationCreate) -> dict:
    with get_connection() as connection:
        unit = get_unit_or_404(connection, payload.unit_id)
        if not unit["is_active"]:
            raise HTTPException(status_code=409, detail="No puedes usar una unidad inactiva.")
        try:
            now = utc_now()
            cursor = connection.execute(
                """
                INSERT INTO presentations(name, unit_quantity, unit_id, is_active, created_at, updated_at)
                VALUES(?, ?, ?, 1, ?, ?)
                """,
                (payload.name, payload.unit_quantity, payload.unit_id, now, now),
            )
            log_audit(connection, "presentation", cursor.lastrowid, "created", payload.model_dump())
            connection.commit()
        except Exception as error:
            if "UNIQUE constraint failed" in str(error):
                raise HTTPException(status_code=409, detail="La presentación ya existe.")
            raise HTTPException(status_code=400, detail="No se pudo crear la presentación.")
        return {"id": cursor.lastrowid}


@app.delete("/api/presentations/{presentation_id}", status_code=204, response_class=Response)
def delete_presentation(presentation_id: int) -> Response:
    with get_connection() as connection:
        get_presentation_or_404(connection, presentation_id)
        used_by_products = connection.execute(
            "SELECT COUNT(*) FROM products WHERE presentation_id = ? AND is_active = 1",
            (presentation_id,),
        ).fetchone()[0]
        if used_by_products:
            raise HTTPException(
                status_code=409,
                detail="No puedes eliminar esta presentación porque tiene productos asociados.",
            )
        connection.execute(
            "UPDATE presentations SET is_active = 0, updated_at = ? WHERE id = ?",
            (utc_now(), presentation_id),
        )
        log_audit(connection, "presentation", presentation_id, "soft_deleted", {})
        connection.commit()
    return Response(status_code=204)


@app.get("/api/products")
def list_products(include_inactive: bool = Query(default=False)) -> list[dict]:
    return get_catalog(include_inactive=include_inactive)["products"]


@app.post("/api/products", status_code=201)
def create_product(payload: ProductCreate) -> dict:
    with get_connection() as connection:
        family = get_family_or_404(connection, payload.family_id)
        ensure_active_family(family)
        presentation = get_presentation_or_404(connection, payload.presentation_id)
        ensure_active_presentation(presentation)

        unit = get_unit_or_404(connection, presentation["unit_id"])
        if not unit["is_active"]:
            raise HTTPException(status_code=409, detail="La presentación usa una unidad inactiva.")

        base_unit = get_base_unit(connection, unit["category_id"])
        now = utc_now()

        cursor = connection.execute(
            """
            INSERT INTO products(
                name,
                brand,
                family_id,
                base_unit_id,
                presentation_id,
                quantity,
                expiration_date,
                unit_cost,
                is_active,
                created_at,
                updated_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                payload.name,
                payload.brand,
                payload.family_id,
                base_unit["id"],
                payload.presentation_id,
                payload.quantity,
                payload.expiration_date.isoformat() if payload.expiration_date else None,
                0,
                now,
                now,
            ),
        )
        log_audit(connection, "product", cursor.lastrowid, "created", payload.model_dump())
        connection.commit()
    return {"id": cursor.lastrowid}


@app.delete("/api/products/{product_id}", status_code=204, response_class=Response)
def delete_product(product_id: int) -> Response:
    with get_connection() as connection:
        get_product_or_404(connection, product_id)
        current_stock = get_product_stock_base(connection, product_id)
        if current_stock > 0:
            raise HTTPException(
                status_code=409,
                detail="No puedes eliminar este producto porque aún tiene stock disponible.",
            )
        connection.execute(
            "UPDATE products SET is_active = 0, updated_at = ? WHERE id = ?",
            (utc_now(), product_id),
        )
        log_audit(connection, "product", product_id, "soft_deleted", {})
        connection.commit()
    return Response(status_code=204)


@app.get("/api/inventory/stock")
def get_inventory_stock(include_inactive: bool = Query(default=False)) -> list[dict]:
    with get_connection() as connection:
        return sanitize_value(list_inventory_stock_payload(connection, include_inactive=include_inactive))


@app.get("/api/inventory/movements")
def get_inventory_movements(
    product_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> list[dict]:
    with get_connection() as connection:
        if product_id is not None:
            get_product_or_404(connection, product_id)
        return sanitize_value(
            list_inventory_movements_payload(
                connection,
                product_id=product_id,
                date_from=date_from,
                date_to=date_to,
            )
        )


@app.post("/api/inventory/receipts", status_code=201)
def create_inventory_receipt(payload: InventoryReceiptCreate) -> dict:
    with get_connection() as connection:
        product = get_product_or_404(connection, payload.product_id)
        if not product["is_active"]:
            raise HTTPException(status_code=409, detail="No puedes registrar ingresos sobre un producto inactivo.")
        if not product["presentation_id"]:
            raise HTTPException(status_code=409, detail="El producto no tiene una presentación configurada.")

        presentation = get_presentation_or_404(connection, product["presentation_id"])
        ensure_active_presentation(presentation)
        unit = get_unit_or_404(connection, presentation["unit_id"])
        if not unit["is_active"]:
            raise HTTPException(status_code=409, detail="La presentación usa una unidad inactiva.")

        quantity_presentations = Decimal(str(payload.quantity))
        unit_cost = Decimal(str(payload.unit_cost))
        total_cost = quantity_presentations * unit_cost
        quantity_units = quantity_presentations * Decimal(str(presentation["unit_quantity"]))
        converted = convert_quantity(connection, float(quantity_units), presentation["unit_id"], product["base_unit_id"])
        movement_id = record_inventory_movement(
            connection,
            product_id=payload.product_id,
            movement_type="INGRESO",
            quantity=quantity_presentations,
            unit_id=presentation["unit_id"],
            quantity_base=Decimal(str(converted["quantity_base"])),
            presentation_id=presentation["id"],
            unit_cost=unit_cost,
            total_cost=total_cost,
            reason=payload.reason,
        )
        connection.commit()
        return {"id": movement_id}


@app.post("/api/inventory/adjustments", status_code=201)
def create_inventory_adjustment(payload: InventoryAdjustmentCreate) -> dict:
    with get_connection() as connection:
        product = get_product_or_404(connection, payload.product_id)
        if not product["is_active"]:
            raise HTTPException(status_code=409, detail="No puedes ajustar un producto inactivo.")
        unit = get_unit_or_404(connection, payload.unit_id)
        if not unit["is_active"]:
            raise HTTPException(status_code=409, detail="No puedes usar una unidad inactiva.")
        if unit["category_id"] != product["category_id"]:
            raise HTTPException(status_code=409, detail="La unidad del ajuste debe pertenecer a la misma categoría del producto.")

        converted = convert_quantity(connection, payload.quantity, payload.unit_id, product["base_unit_id"])
        quantity_base = Decimal(str(converted["quantity_base"]))
        signed_quantity_base = quantity_base if payload.movement_type == "AJUSTE_POSITIVO" else quantity_base * Decimal("-1")
        current_stock = get_product_stock_base(connection, payload.product_id)
        if payload.movement_type == "AJUSTE_NEGATIVO" and current_stock < quantity_base:
            raise HTTPException(status_code=409, detail="No puedes realizar un ajuste negativo mayor al stock disponible.")

        movement_id = record_inventory_movement(
            connection,
            product_id=payload.product_id,
            movement_type=payload.movement_type,
            quantity=Decimal(str(payload.quantity)),
            unit_id=payload.unit_id,
            quantity_base=signed_quantity_base,
            presentation_id=None,
            unit_cost=None,
            total_cost=None,
            reason=payload.reason,
        )
        connection.commit()
        return {"id": movement_id}

