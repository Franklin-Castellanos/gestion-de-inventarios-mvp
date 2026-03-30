from __future__ import annotations


def get_unit(client, name):
    units = client.get("/api/units").json()
    return next(unit for unit in units if unit["name"] == name)


def create_family(client, name="Harinas"):
    return client.post("/api/families", json={"name": name})


def create_presentation(client, unit_id=None, name="Bulto 25 Kg", quantity=25):
    if unit_id is None:
        unit_id = get_unit(client, "Kilogramo")["id"]
    return client.post(
        "/api/presentations",
        json={"name": name, "unit_id": unit_id, "unit_quantity": quantity},
    )


def create_product(client, family_id=1, presentation_id=1):
    return client.post(
        "/api/products",
        json={
            "name": "Harina Premium",
            "brand": "Marca A",
            "family_id": family_id,
            "presentation_id": presentation_id,
            "quantity": 3,
            "expiration_date": None,
            "unit_cost": 2500,
        },
    )


def test_health_and_index(client):
    health = client.get("/health")
    index = client.get("/")

    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert index.status_code == 200
    assert "Inventario / Ingreso de Productos" in index.text
    assert "Convertidor de unidades" in index.text
    assert "Ver historial / relaciones usadas" in index.text
    assert "Categorías base del sistema" in index.text
    assert "Unidad = Unidad (und)" in index.text
    assert "Ã" not in index.text
    assert "Â" not in index.text
    assert index.headers["Content-Security-Policy"]
    assert index.headers["X-Frame-Options"] == "DENY"
    assert index.headers["X-Content-Type-Options"] == "nosniff"
    assert index.headers["Referrer-Policy"] == "no-referrer"
    assert index.headers["Cache-Control"] == "no-store, no-cache, must-revalidate, max-age=0"
    assert index.headers["Pragma"] == "no-cache"
    assert index.headers["Expires"] == "0"


def test_cors_allows_only_configured_origin(client):
    allowed = client.get("/", headers={"Origin": "http://127.0.0.1:8000"})
    blocked = client.get("/", headers={"Origin": "http://evil.example"})

    assert allowed.headers["access-control-allow-origin"] == "http://127.0.0.1:8000"
    assert "access-control-allow-origin" not in blocked.headers


def test_catalog_includes_categories_units_and_conversions(client):
    catalog = client.get("/api/catalog")

    assert catalog.status_code == 200
    payload = catalog.json()
    assert len(payload["categories"]) == 3
    assert len(payload["units"]) >= 7
    assert len(payload["conversions"]) >= 8


def test_create_product_flow_and_catalog(client):
    family = create_family(client)
    presentation = create_presentation(client)
    product = create_product(client, family_id=family.json()["id"], presentation_id=presentation.json()["id"])

    assert family.status_code == 201
    assert presentation.status_code == 201
    assert product.status_code == 201

    catalog = client.get("/api/catalog").json()
    created = catalog["products"][0]
    assert created["family_name"] == "Harinas"
    assert created["presentation_name"] == "Bulto 25 Kg"
    assert created["base_unit_name"] == "Gramo"


def test_reject_family_delete_if_products_are_linked(client):
    family = create_family(client)
    presentation = create_presentation(client)
    create_product(client, family_id=family.json()["id"], presentation_id=presentation.json()["id"])

    response = client.delete(f"/api/families/{family.json()['id']}")

    assert response.status_code == 409
    assert response.json()["detail"] == "No puedes eliminar esta familia porque tiene productos asociados."


def test_reject_presentation_delete_if_products_are_linked(client):
    create_family(client)
    presentation = create_presentation(client)
    create_product(client, presentation_id=presentation.json()["id"])

    response = client.delete(f"/api/presentations/{presentation.json()['id']}")

    assert response.status_code == 409
    assert response.json()["detail"] == "No puedes eliminar esta presentación porque tiene productos asociados."


def test_update_family_success(client):
    family = create_family(client, name="Aceites")

    response = client.patch(f"/api/families/{family.json()['id']}", json={"name": "Aceites vegetales"})

    assert response.status_code == 200
    assert response.json()["name"] == "Aceites vegetales"


def test_reject_create_presentation_with_inactive_unit(client):
    kilogram = get_unit(client, "Kilogramo")
    client.patch(f"/api/units/{kilogram['id']}/active", json={"is_active": False})

    response = create_presentation(client, unit_id=kilogram["id"], name="Bulto inactivo")

    assert response.status_code == 409
    assert response.json()["detail"] == "No puedes usar una unidad inactiva."


def test_delete_product_success(client):
    family = create_family(client)
    presentation = create_presentation(client)
    product = create_product(client, family_id=family.json()["id"], presentation_id=presentation.json()["id"])

    response = client.delete(f"/api/products/{product.json()['id']}")

    assert response.status_code == 204
    catalog = client.get("/api/catalog").json()
    assert catalog["products"] == []
    catalog_with_inactive = client.get("/api/catalog?include_inactive=true").json()
    assert catalog_with_inactive["products"][0]["is_active"] == 0


def test_catalog_hides_inactive_records_by_default(client):
    family = create_family(client)
    presentation = create_presentation(client)
    product = create_product(client, family_id=family.json()["id"], presentation_id=presentation.json()["id"])

    assert client.delete(f"/api/products/{product.json()['id']}").status_code == 204
    assert client.delete(f"/api/presentations/{presentation.json()['id']}").status_code == 204
    assert client.delete(f"/api/families/{family.json()['id']}").status_code == 204

    catalog = client.get("/api/catalog").json()
    assert catalog["products"] == []
    assert catalog["presentations"] == []
    assert catalog["families"] == []

    full_catalog = client.get("/api/catalog?include_inactive=true").json()
    assert full_catalog["products"][0]["is_active"] == 0
    assert full_catalog["presentations"][0]["is_active"] == 0
    assert full_catalog["families"][0]["is_active"] == 0


def test_reject_html_payload_in_family_name(client):
    response = client.post("/api/families", json={"name": "<script>alert(1)</script>"})

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"


def test_reject_create_product_with_inactive_family(client):
    family = create_family(client)
    presentation = create_presentation(client)
    assert client.delete(f"/api/families/{family.json()['id']}").status_code == 204

    response = create_product(client, family_id=family.json()["id"], presentation_id=presentation.json()["id"])

    assert response.status_code == 409
    assert response.json()["detail"] == "No puedes usar una familia inactiva."

