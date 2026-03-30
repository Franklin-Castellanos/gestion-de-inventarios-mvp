from __future__ import annotations


def get_unit(client, name):
    units = client.get("/api/units").json()
    return next(unit for unit in units if unit["name"] == name)


def create_family(client, name="Harinas"):
    response = client.post("/api/families", json={"name": name})
    assert response.status_code == 201
    return response.json()


def create_presentation(client, unit_id, name="Bulto 25 Kg", quantity=25):
    response = client.post(
        "/api/presentations",
        json={"name": name, "unit_id": unit_id, "unit_quantity": quantity},
    )
    assert response.status_code == 201
    return response.json()


def create_product(client, family_id, presentation_id, name="Harina Premium", brand="Marca A"):
    response = client.post(
        "/api/products",
        json={
            "name": name,
            "brand": brand,
            "family_id": family_id,
            "presentation_id": presentation_id,
            "quantity": 1,
            "expiration_date": None,
            "unit_cost": 2500,
        },
    )
    assert response.status_code == 201
    return response.json()


def test_inventory_receipt_converts_presentations_to_base_units(client):
    family = create_family(client)
    kilogram = get_unit(client, "Kilogramo")
    product_id = create_product(
        client,
        family_id=family["id"],
        presentation_id=create_presentation(client, kilogram["id"])["id"],
    )["id"]

    response = client.post(
        "/api/inventory/receipts",
        json={"product_id": product_id, "quantity": 3, "unit_cost": 2500, "reason": "Ingreso inicial"},
    )

    assert response.status_code == 201
    stock = client.get("/api/inventory/stock").json()
    assert stock[0]["stock_base_quantity"] == 75000.0
    assert stock[0]["base_unit_symbol"] == "g"
    assert stock[0]["presentation_equivalent"] == 3.0

    movements = client.get("/api/inventory/movements").json()
    assert movements[0]["movement_type"] == "INGRESO"
    assert movements[0]["quantity"] == 3.0
    assert movements[0]["quantity_base"] == 75000.0
    assert movements[0]["total_cost"] == 7500.0


def test_inventory_adjustments_update_stock_and_prevent_negative_balance(client):
    family = create_family(client)
    kilogram = get_unit(client, "Kilogramo")
    gram = get_unit(client, "Gramo")
    product_id = create_product(
        client,
        family_id=family["id"],
        presentation_id=create_presentation(client, kilogram["id"], quantity=1)["id"],
        name="Azúcar",
    )["id"]

    assert client.post(
        "/api/inventory/receipts",
        json={"product_id": product_id, "quantity": 2, "unit_cost": 1800, "reason": "Stock inicial"},
    ).status_code == 201

    positive = client.post(
        "/api/inventory/adjustments",
        json={
            "product_id": product_id,
            "unit_id": gram["id"],
            "quantity": 500,
            "movement_type": "AJUSTE_POSITIVO",
            "reason": "Corrección positiva",
        },
    )
    negative = client.post(
        "/api/inventory/adjustments",
        json={
            "product_id": product_id,
            "unit_id": kilogram["id"],
            "quantity": 1,
            "movement_type": "AJUSTE_NEGATIVO",
            "reason": "Conteo físico",
        },
    )

    assert positive.status_code == 201
    assert negative.status_code == 201

    stock = client.get("/api/inventory/stock").json()
    assert stock[0]["stock_base_quantity"] == 1500.0

    rejected = client.post(
        "/api/inventory/adjustments",
        json={
            "product_id": product_id,
            "unit_id": kilogram["id"],
            "quantity": 5,
            "movement_type": "AJUSTE_NEGATIVO",
            "reason": "Exceso",
        },
    )
    assert rejected.status_code == 409
    assert rejected.json()["detail"] == "No puedes realizar un ajuste negativo mayor al stock disponible."


def test_inventory_movements_filter_by_product(client):
    family = create_family(client)
    kilogram = get_unit(client, "Kilogramo")
    presentation = create_presentation(client, kilogram["id"], quantity=1)
    product_a = create_product(client, family["id"], presentation["id"], name="Producto A")["id"]
    product_b = create_product(client, family["id"], presentation["id"], name="Producto B", brand="Marca B")["id"]

    assert client.post("/api/inventory/receipts", json={"product_id": product_a, "quantity": 1, "unit_cost": 1000, "reason": "A"}).status_code == 201
    assert client.post("/api/inventory/receipts", json={"product_id": product_b, "quantity": 2, "unit_cost": 1200, "reason": "B"}).status_code == 201

    filtered = client.get(f"/api/inventory/movements?product_id={product_a}").json()

    assert len(filtered) == 1
    assert filtered[0]["product_id"] == product_a


def test_cannot_delete_product_with_stock(client):
    family = create_family(client)
    kilogram = get_unit(client, "Kilogramo")
    presentation = create_presentation(client, kilogram["id"], quantity=1)
    product_id = create_product(client, family["id"], presentation["id"])["id"]

    assert client.post(
        "/api/inventory/receipts",
        json={"product_id": product_id, "quantity": 1, "unit_cost": 1100, "reason": "Stock"},
    ).status_code == 201

    response = client.delete(f"/api/products/{product_id}")

    assert response.status_code == 409
    assert response.json()["detail"] == "No puedes eliminar este producto porque aún tiene stock disponible."
