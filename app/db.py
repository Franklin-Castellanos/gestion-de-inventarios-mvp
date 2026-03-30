from __future__ import annotations

import sqlite3
import os
from datetime import UTC, datetime
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.getenv("DB_PATH", str(ROOT_DIR / "data.db"))).expanduser()


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def get_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def _table_exists(connection: sqlite3.Connection, table_name: str) -> bool:
    row = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None


def _columns_for_table(connection: sqlite3.Connection, table_name: str) -> set[str]:
    if not _table_exists(connection, table_name):
        return set()
    rows = connection.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {row["name"] for row in rows}


def _seed_categories(connection: sqlite3.Connection) -> dict[str, int]:
    now = utc_now()
    for name in ("mass", "volume", "count"):
        existing = connection.execute(
            "SELECT id FROM unit_categories WHERE name = ?",
            (name,),
        ).fetchone()
        if existing is None:
            connection.execute(
                """
                INSERT INTO unit_categories(name, created_at, updated_at)
                VALUES(?, ?, ?)
                """,
                (name, now, now),
            )

    rows = connection.execute("SELECT id, name FROM unit_categories").fetchall()
    return {row["name"]: row["id"] for row in rows}


def _seed_unit(
    connection: sqlite3.Connection,
    *,
    name: str,
    symbol: str,
    category_id: int,
    is_base: bool,
    factor: float,
    precision: int,
    rounding_type: str,
    aliases: list[str],
) -> int:
    now = utc_now()
    existing = connection.execute(
        """
        SELECT id
        FROM units
        WHERE name = ? AND category_id = ?
        """,
        (name, category_id),
    ).fetchone()

    if existing is None:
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
                name,
                symbol,
                category_id,
                1 if is_base else 0,
                1,
                precision,
                rounding_type,
                factor,
                now,
                now,
            ),
        )
        unit_id = cursor.lastrowid
    else:
        unit_id = existing["id"]
        connection.execute(
            """
            UPDATE units
            SET symbol = ?,
                category_id = ?,
                is_base = ?,
                is_active = 1,
                precision = ?,
                rounding_type = ?,
                factor_conversion_base = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                symbol,
                category_id,
                1 if is_base else 0,
                precision,
                rounding_type,
                factor,
                now,
                unit_id,
            ),
        )

    for alias in aliases:
        found_alias = connection.execute(
            "SELECT id FROM unit_aliases WHERE unit_id = ? AND alias = ?",
            (unit_id, alias),
        ).fetchone()
        if found_alias is None:
            connection.execute(
                "INSERT INTO unit_aliases(unit_id, alias) VALUES(?, ?)",
                (unit_id, alias),
            )

    return unit_id


def _seed_conversion(
    connection: sqlite3.Connection,
    from_unit_id: int,
    to_unit_id: int,
    factor: float,
) -> None:
    now = utc_now()
    existing = connection.execute(
        """
        SELECT id FROM unit_conversions
        WHERE from_unit_id = ? AND to_unit_id = ?
        """,
        (from_unit_id, to_unit_id),
    ).fetchone()
    if existing is None:
        connection.execute(
            """
            INSERT INTO unit_conversions(
                from_unit_id,
                to_unit_id,
                factor,
                created_at,
                updated_at
            ) VALUES(?, ?, ?, ?, ?)
            """,
            (from_unit_id, to_unit_id, factor, now, now),
        )
    else:
        connection.execute(
            """
            UPDATE unit_conversions
            SET factor = ?, updated_at = ?
            WHERE id = ?
            """,
            (factor, now, existing["id"]),
        )


def init_db() -> None:
    with get_connection() as connection:
        now = utc_now()

        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS unit_categories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS units (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                symbol TEXT NOT NULL,
                category_id INTEGER,
                is_base INTEGER NOT NULL DEFAULT 0 CHECK (is_base IN (0, 1)),
                is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
                precision INTEGER NOT NULL DEFAULT 3,
                rounding_type TEXT NOT NULL DEFAULT 'round' CHECK (rounding_type IN ('round', 'ceil', 'floor')),
                factor_conversion_base REAL NOT NULL DEFAULT 1 CHECK (factor_conversion_base > 0),
                created_at TEXT,
                updated_at TEXT,
                FOREIGN KEY (category_id) REFERENCES unit_categories(id) ON DELETE RESTRICT
            );

            CREATE TABLE IF NOT EXISTS unit_aliases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                unit_id INTEGER NOT NULL,
                alias TEXT NOT NULL,
                FOREIGN KEY (unit_id) REFERENCES units(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS unit_conversions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                from_unit_id INTEGER NOT NULL,
                to_unit_id INTEGER NOT NULL,
                factor REAL NOT NULL CHECK (factor > 0),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (from_unit_id) REFERENCES units(id) ON DELETE RESTRICT,
                FOREIGN KEY (to_unit_id) REFERENCES units(id) ON DELETE RESTRICT
            );

            CREATE TABLE IF NOT EXISTS unit_audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                entity_type TEXT NOT NULL,
                entity_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                payload TEXT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS families (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
                created_at TEXT,
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS presentations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                unit_quantity REAL NOT NULL CHECK (unit_quantity > 0),
                unit_id INTEGER NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
                created_at TEXT,
                updated_at TEXT,
                FOREIGN KEY (unit_id) REFERENCES units(id) ON DELETE RESTRICT
            );

            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                brand TEXT NOT NULL,
                family_id INTEGER NOT NULL,
                base_unit_id INTEGER NOT NULL,
                presentation_id INTEGER,
                quantity REAL NOT NULL DEFAULT 0 CHECK (quantity >= 0),
                expiration_date TEXT NULL,
                unit_cost REAL NOT NULL CHECK (unit_cost >= 0),
                is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
                created_at TEXT NOT NULL,
                updated_at TEXT,
                FOREIGN KEY (family_id) REFERENCES families(id) ON DELETE RESTRICT,
                FOREIGN KEY (base_unit_id) REFERENCES units(id) ON DELETE RESTRICT,
                FOREIGN KEY (presentation_id) REFERENCES presentations(id) ON DELETE RESTRICT
            );

            CREATE TABLE IF NOT EXISTS inventory_movements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id INTEGER NOT NULL,
                movement_type TEXT NOT NULL CHECK (movement_type IN ('INGRESO', 'AJUSTE_POSITIVO', 'AJUSTE_NEGATIVO')),
                quantity REAL NOT NULL CHECK (quantity > 0),
                unit_id INTEGER NOT NULL,
                quantity_base REAL NOT NULL,
                presentation_id INTEGER NULL,
                unit_cost REAL NULL CHECK (unit_cost IS NULL OR unit_cost >= 0),
                total_cost REAL NULL CHECK (total_cost IS NULL OR total_cost >= 0),
                reason TEXT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE RESTRICT,
                FOREIGN KEY (unit_id) REFERENCES units(id) ON DELETE RESTRICT,
                FOREIGN KEY (presentation_id) REFERENCES presentations(id) ON DELETE RESTRICT
            );
            """
        )

        unit_columns = _columns_for_table(connection, "units")
        if "symbol" not in unit_columns:
            connection.execute("ALTER TABLE units ADD COLUMN symbol TEXT")
            connection.execute("UPDATE units SET symbol = name WHERE symbol IS NULL")
        if "category_id" not in unit_columns:
            connection.execute(
                "ALTER TABLE units ADD COLUMN category_id INTEGER REFERENCES unit_categories(id) ON DELETE RESTRICT"
            )
        if "is_active" not in unit_columns:
            connection.execute(
                "ALTER TABLE units ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))"
            )
        if "precision" not in unit_columns:
            connection.execute(
                "ALTER TABLE units ADD COLUMN precision INTEGER NOT NULL DEFAULT 3"
            )
        if "rounding_type" not in unit_columns:
            connection.execute(
                "ALTER TABLE units ADD COLUMN rounding_type TEXT NOT NULL DEFAULT 'round'"
            )
        if "factor_conversion_base" not in unit_columns:
            connection.execute(
                "ALTER TABLE units ADD COLUMN factor_conversion_base REAL NOT NULL DEFAULT 1"
            )
        if "created_at" not in unit_columns:
            connection.execute("ALTER TABLE units ADD COLUMN created_at TEXT")
        if "updated_at" not in unit_columns:
            connection.execute("ALTER TABLE units ADD COLUMN updated_at TEXT")

        if "active" in unit_columns:
            connection.execute(
                "UPDATE units SET is_active = COALESCE(active, 1) WHERE is_active IS NULL"
            )

        category_ids = _seed_categories(connection)
        type_to_category = {
            "masa": "mass",
            "mass": "mass",
            "volumen": "volume",
            "volume": "volume",
            "conteo": "count",
            "count": "count",
        }

        if "type" in unit_columns:
            legacy_rows = connection.execute(
                "SELECT id, type FROM units WHERE category_id IS NULL"
            ).fetchall()
            for row in legacy_rows:
                category_name = type_to_category.get((row["type"] or "").lower())
                if category_name:
                    connection.execute(
                        "UPDATE units SET category_id = ? WHERE id = ?",
                        (category_ids[category_name], row["id"]),
                    )

        connection.execute(
            "UPDATE units SET created_at = COALESCE(created_at, ?), updated_at = COALESCE(updated_at, ?) WHERE created_at IS NULL OR updated_at IS NULL",
            (now, now),
        )

        count_category_id = category_ids["count"]
        connection.execute(
            """
            UPDATE units
            SET precision = CASE WHEN category_id = ? THEN 0 ELSE COALESCE(precision, 3) END,
                rounding_type = COALESCE(rounding_type, 'round'),
                is_active = COALESCE(is_active, 1)
            """,
            (count_category_id,),
        )

        connection.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_units_name_category_unique ON units(name, category_id)"
        )
        connection.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_units_symbol_category_unique ON units(symbol, category_id)"
        )
        connection.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_units_single_base_per_category ON units(category_id) WHERE is_base = 1"
        )
        connection.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_unit_aliases_unique ON unit_aliases(unit_id, alias)"
        )
        connection.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_unit_conversions_pair_unique ON unit_conversions(from_unit_id, to_unit_id)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_presentations_unit_id ON presentations(unit_id)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_products_base_unit_id ON products(base_unit_id)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_products_presentation_id ON products(presentation_id)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_inventory_movements_product_id ON inventory_movements(product_id)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_inventory_movements_created_at ON inventory_movements(created_at)"
        )

        family_columns = _columns_for_table(connection, "families")
        if "is_active" not in family_columns:
            connection.execute(
                "ALTER TABLE families ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))"
            )
        if "created_at" not in family_columns:
            connection.execute("ALTER TABLE families ADD COLUMN created_at TEXT")
        if "updated_at" not in family_columns:
            connection.execute("ALTER TABLE families ADD COLUMN updated_at TEXT")

        presentation_columns = _columns_for_table(connection, "presentations")
        if "is_active" not in presentation_columns:
            connection.execute(
                "ALTER TABLE presentations ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))"
            )
        if "created_at" not in presentation_columns:
            connection.execute("ALTER TABLE presentations ADD COLUMN created_at TEXT")
        if "updated_at" not in presentation_columns:
            connection.execute("ALTER TABLE presentations ADD COLUMN updated_at TEXT")

        product_columns = _columns_for_table(connection, "products")
        if "is_active" not in product_columns:
            connection.execute(
                "ALTER TABLE products ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))"
            )
        if "updated_at" not in product_columns:
            connection.execute("ALTER TABLE products ADD COLUMN updated_at TEXT")

        connection.execute(
            "UPDATE families SET created_at = COALESCE(created_at, ?), updated_at = COALESCE(updated_at, ?), is_active = COALESCE(is_active, 1)",
            (now, now),
        )
        connection.execute(
            "UPDATE presentations SET created_at = COALESCE(created_at, ?), updated_at = COALESCE(updated_at, ?), is_active = COALESCE(is_active, 1)",
            (now, now),
        )
        connection.execute(
            "UPDATE products SET updated_at = COALESCE(updated_at, created_at, ?), is_active = COALESCE(is_active, 1)",
            (now,),
        )

        inventory_columns = _columns_for_table(connection, "inventory_movements")
        if "unit_cost" not in inventory_columns:
            connection.execute(
                "ALTER TABLE inventory_movements ADD COLUMN unit_cost REAL NULL CHECK (unit_cost IS NULL OR unit_cost >= 0)"
            )
        if "total_cost" not in inventory_columns:
            connection.execute(
                "ALTER TABLE inventory_movements ADD COLUMN total_cost REAL NULL CHECK (total_cost IS NULL OR total_cost >= 0)"
            )

        gram_id = _seed_unit(
            connection,
            name="Gramo",
            symbol="g",
            category_id=category_ids["mass"],
            is_base=True,
            factor=1,
            precision=3,
            rounding_type="round",
            aliases=["g", "gramo"],
        )
        kg_id = _seed_unit(
            connection,
            name="Kilogramo",
            symbol="Kg",
            category_id=category_ids["mass"],
            is_base=False,
            factor=1000,
            precision=3,
            rounding_type="round",
            aliases=["kg", "kilogramo"],
        )
        lb_id = _seed_unit(
            connection,
            name="Libra comercial",
            symbol="lb",
            category_id=category_ids["mass"],
            is_base=False,
            factor=500,
            precision=3,
            rounding_type="round",
            aliases=["lb", "libra", "libra comercial"],
        )
        ml_id = _seed_unit(
            connection,
            name="Mililitro",
            symbol="mL",
            category_id=category_ids["volume"],
            is_base=True,
            factor=1,
            precision=3,
            rounding_type="round",
            aliases=["ml", "mililitro"],
        )
        liter_id = _seed_unit(
            connection,
            name="Litro",
            symbol="L",
            category_id=category_ids["volume"],
            is_base=False,
            factor=1000,
            precision=3,
            rounding_type="round",
            aliases=["l", "litro"],
        )
        unit_id = _seed_unit(
            connection,
            name="Unidad",
            symbol="und",
            category_id=category_ids["count"],
            is_base=True,
            factor=1,
            precision=0,
            rounding_type="round",
            aliases=["und", "unidad"],
        )
        dozen_id = _seed_unit(
            connection,
            name="Docena",
            symbol="dz",
            category_id=category_ids["count"],
            is_base=False,
            factor=12,
            precision=0,
            rounding_type="round",
            aliases=["dz", "docena"],
        )

        for from_id, to_id, factor in (
            (kg_id, gram_id, 1000),
            (gram_id, kg_id, 0.001),
            (lb_id, gram_id, 500),
            (gram_id, lb_id, 0.002),
            (liter_id, ml_id, 1000),
            (ml_id, liter_id, 0.001),
            (dozen_id, unit_id, 12),
            (unit_id, dozen_id, 1 / 12),
        ):
            _seed_conversion(connection, from_id, to_id, factor)

        connection.execute(
            """
            UPDATE products
            SET base_unit_id = (
                SELECT base_unit.id
                FROM presentations
                JOIN units AS presentation_unit ON presentation_unit.id = presentations.unit_id
                JOIN units AS base_unit
                  ON base_unit.category_id = presentation_unit.category_id
                 AND base_unit.is_base = 1
                WHERE presentations.id = products.presentation_id
            )
            WHERE presentation_id IS NOT NULL
              AND base_unit_id IN (
                SELECT presentation_unit.id
                FROM presentations
                JOIN units AS presentation_unit ON presentation_unit.id = presentations.unit_id
                WHERE presentations.id = products.presentation_id
              )
            """
        )

        connection.commit()
