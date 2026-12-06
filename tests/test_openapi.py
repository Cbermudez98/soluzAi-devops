from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.openapi import DESCRIPTION
from app.main import create_app


def test_swagger_ui_available(client):
    response = client.get("/docs")
    assert response.status_code == 200
    assert "swagger-ui" in response.text


def test_redoc_available(client):
    assert client.get("/redoc").status_code == 200


def test_openapi_schema(client):
    schema = client.get("/openapi.json").json()
    assert schema["info"]["title"] == "SoporteIA API"
    assert {tag["name"] for tag in schema["tags"]} == {"health", "stores", "orders", "chat"}

    chat = schema["paths"]["/api/v1/chat"]["post"]
    assert chat["summary"] == "Enviar mensaje al agente"
    assert {"200", "400", "404", "422"} <= set(chat["responses"])
    assert "ErrorResponse" in schema["components"]["schemas"]


def test_every_operation_is_documented(client):
    schema = client.get("/openapi.json").json()
    for path, methods in schema["paths"].items():
        for method, operation in methods.items():
            assert operation.get("summary"), f"{method.upper()} {path} sin summary"
            assert operation.get("description"), f"{method.upper()} {path} sin descripción"


def test_openapi_info_describes_the_service(client):
    info = client.get("/openapi.json").json()["info"]
    assert info["summary"] == "Agente de atención al cliente para tiendas en línea."
    assert info["description"] == DESCRIPTION
    assert info["version"] == settings.app_version


def test_swagger_ui_shows_duration_and_try_it_out(client):
    html = client.get("/docs").text
    assert '"displayRequestDuration": true' in html
    assert '"tryItOutEnabled": true' in html


def test_startup_seeds_an_empty_database(seeded_db):
    seeded_db.reset()
    with TestClient(create_app()) as client:
        ids = {store["id"] for store in client.get("/api/v1/stores").json()}
    assert ids == {"tienda-demo", "tienda-moda"}
