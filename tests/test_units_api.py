from __future__ import annotations


def get_category_id(client, name):
    categories = client.get("/api/unit-categories").json()
    return next(category["id"] for category in categories if category["name"] == name)


def get_unit(client, name):
    units = client.get("/api/units").json()
    return next(unit for unit in units if unit["name"] == name)


def create_unit(client, **overrides):
    payload = {
        "name": "Taza",
        "symbol": "tz",
        "category_id": get_category_id(client, "volume"),
        "is_base": False,
        "is_active": True,
        "precision": 2,
        "rounding_type": "round",
        "factor_conversion_base": 300,
    }
    payload.update(overrides)
    return client.post("/api/units", json=payload)


def test_seed_categories_and_units_are_available(client):
    categories = client.get("/api/unit-categories")
    units = client.get("/api/units")

    assert categories.status_code == 200
    assert units.status_code == 200
    category_names = {item["name"] for item in categories.json()}
    unit_names = {item["name"] for item in units.json()}

    assert category_names == {"mass", "volume", "count"}
    assert {"Gramo", "Kilogramo", "Libra comercial", "Mililitro", "Litro", "Unidad", "Docena"} <= unit_names


def test_create_custom_unit_success(client):
    response = create_unit(client)

    assert response.status_code == 201
    assert response.json()["id"] > 0

    created = get_unit(client, "Taza")
    assert created["symbol"] == "tz"
    assert created["factor_conversion_base"] == 300
    assert created["precision"] == 2


def test_create_unit_normalizes_mojibake_text(client):
    response = create_unit(client, name="Kilogramo opciÃ³n", symbol="sÃ­")

    assert response.status_code == 201
    created = get_unit(client, "Kilogramo opción")
    assert created["symbol"] == "sí"


def test_reject_duplicate_unit_name_within_same_category(client):
    first = create_unit(client, name="Taza", symbol="tz")
    second = create_unit(client, name="Taza", symbol="tz2")

    assert first.status_code == 201
    assert second.status_code == 409
    assert second.json()["detail"] == "Ya existe una unidad con ese nombre en esta categoría."


def test_reject_duplicate_unit_symbol_within_same_category(client):
    first = create_unit(client, name="Taza", symbol="tz")
    second = create_unit(client, name="TazÃ³n", symbol="tz")

    assert first.status_code == 201
    assert second.status_code == 409
    assert second.json()["detail"] == "Ya existe una unidad con ese símbolo en esta categoría."


def test_reject_second_base_unit_per_category(client):
    response = create_unit(
        client,
        name="Base alterna masa",
        symbol="bam",
        category_id=get_category_id(client, "mass"),
        is_base=True,
        factor_conversion_base=1,
        precision=3,
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Ya existe una unidad base para esta categoría."


def test_reject_base_unit_with_invalid_factor(client):
    response = create_unit(
        client,
        name="Base mala",
        symbol="bm",
        is_base=True,
        factor_conversion_base=10,
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "La unidad base debe tener factor de conversión igual a 1."


def test_convert_same_unit_applies_target_precision(client):
    dozen = get_unit(client, "Docena")
    response = client.post(
        "/api/units/convert",
        json={"quantity": 2, "from_unit_id": dozen["id"], "to_unit_id": dozen["id"]},
    )

    assert response.status_code == 200
    assert response.json()["converted_quantity"] == 2


def test_convert_direct_or_inverse_path(client):
    kg = get_unit(client, "Kilogramo")
    gram = get_unit(client, "Gramo")
    response = client.post(
        "/api/units/convert",
        json={"quantity": 2, "from_unit_id": kg["id"], "to_unit_id": gram["id"]},
    )

    assert response.status_code == 200
    assert response.json()["quantity_base"] == 2000
    assert response.json()["converted_quantity"] == 2000


def test_convert_uses_base_fallback_and_rounding(client):
    cup = create_unit(
        client,
        name="Taza harina",
        symbol="th",
        category_id=get_category_id(client, "mass"),
        factor_conversion_base=60,
        precision=0,
        rounding_type="ceil",
    )
    assert cup.status_code == 201

    cup_unit = get_unit(client, "Taza harina")
    libra = get_unit(client, "Libra comercial")
    response = client.post(
        "/api/units/convert",
        json={"quantity": 1, "from_unit_id": cup_unit["id"], "to_unit_id": libra["id"]},
    )

    assert response.status_code == 200
    assert response.json()["converted_quantity"] == 0.12


def test_reject_conversion_between_different_categories(client):
    kg = get_unit(client, "Kilogramo")
    ml = get_unit(client, "Mililitro")
    response = client.post(
        "/api/units/convert",
        json={"quantity": 1, "from_unit_id": kg["id"], "to_unit_id": ml["id"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Solo puedes convertir entre unidades de la misma categoría."


def test_create_direct_conversion_success(client):
    cup = create_unit(client)
    tablespoon = create_unit(
        client,
        name="Cucharada",
        symbol="cda",
        factor_conversion_base=15,
    )
    response = client.post(
        "/api/unit-conversions",
        json={
            "from_unit_id": cup.json()["id"],
            "to_unit_id": tablespoon.json()["id"],
            "factor": 20,
        },
    )

    assert response.status_code == 201
    conversions = client.get("/api/unit-conversions").json()
    assert any(
      item["from_unit_id"] == cup.json()["id"] and item["to_unit_id"] == tablespoon.json()["id"]
      for item in conversions
    )
    assert any(
      item["from_unit_id"] == tablespoon.json()["id"] and item["to_unit_id"] == cup.json()["id"]
      for item in conversions
    )


def test_reject_duplicate_conversion_pair(client):
    cup = create_unit(client)
    tablespoon = create_unit(
        client,
        name="Cucharada",
        symbol="cda",
        factor_conversion_base=15,
    )
    first = client.post(
        "/api/unit-conversions",
        json={
            "from_unit_id": cup.json()["id"],
            "to_unit_id": tablespoon.json()["id"],
            "factor": 20,
        },
    )
    second = client.post(
        "/api/unit-conversions",
        json={
            "from_unit_id": tablespoon.json()["id"],
            "to_unit_id": cup.json()["id"],
            "factor": 0.05,
        },
    )

    assert first.status_code == 201
    assert second.status_code == 409
    assert second.json()["detail"] == "Ya existe una relación de conversión entre estas unidades."


def test_toggle_unit_active_success(client):
    unit_response = create_unit(client)
    unit_id = unit_response.json()["id"]

    response = client.patch(f"/api/units/{unit_id}/active", json={"is_active": False})

    assert response.status_code == 200
    assert response.json() == {"id": unit_id, "is_active": False}
    updated = next(unit for unit in client.get("/api/units?include_inactive=true").json() if unit["id"] == unit_id)
    assert updated["is_active"] == 0


def test_reject_deactivating_base_unit(client):
    base_unit = get_unit(client, "Unidad")

    response = client.patch(f"/api/units/{base_unit['id']}/active", json={"is_active": False})

    assert response.status_code == 409
    assert response.json()["detail"] == "No puedes desactivar una unidad base."


def test_delete_unit_is_soft_delete(client):
    unit_response = create_unit(client)
    unit_id = unit_response.json()["id"]

    response = client.delete(f"/api/units/{unit_id}")

    assert response.status_code == 204
    updated = next(unit for unit in client.get("/api/units?include_inactive=true").json() if unit["id"] == unit_id)
    assert updated["is_active"] == 0


def test_reject_delete_unit_when_inventory_movements_exist(client):
    family = client.post("/api/families", json={"name": "Secos"})
    kilogram = get_unit(client, "Kilogramo")
    presentation = client.post(
        "/api/presentations",
        json={"name": "Bolsa 1 Kg", "unit_id": kilogram["id"], "unit_quantity": 1},
    )
    product = client.post(
        "/api/products",
        json={
            "name": "Arroz",
            "brand": "Marca X",
            "family_id": family.json()["id"],
            "presentation_id": presentation.json()["id"],
            "quantity": 1,
            "expiration_date": None,
            "unit_cost": 1000,
        },
    )
    receipt = client.post(
        "/api/inventory/receipts",
        json={"product_id": product.json()["id"], "quantity": 2, "unit_cost": 1000, "reason": "Apertura"},
    )

    assert receipt.status_code == 201

    response = client.delete(f"/api/units/{kilogram['id']}")

    assert response.status_code == 409
    assert response.json()["detail"] == "No puedes eliminar esta unidad porque tiene registros activos o movimientos asociados."


def test_reject_delete_base_unit(client):
    base_unit = get_unit(client, "Unidad")

    response = client.delete(f"/api/units/{base_unit['id']}")

    assert response.status_code == 409
    assert response.json()["detail"] == "No puedes eliminar una unidad base."

