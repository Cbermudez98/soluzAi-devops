"""Log de acceso estructurado (JSON a stdout) que recoge Loki."""

import json
import logging
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.access_log import ACCESS_LOGGER, JsonFormatter
from app.core.metrics import PrometheusMiddleware


class ListHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@pytest.fixture
def access_log():
    handler = ListHandler()
    logger = logging.getLogger(ACCESS_LOGGER)
    logger.addHandler(handler)
    yield handler.records
    logger.removeHandler(handler)


def fields(record: logging.LogRecord) -> dict:
    return json.loads(JsonFormatter().format(record))


def test_request_is_logged_as_json_with_route_template(client, access_log):
    order_id = client.get("/api/v1/stores/tienda-demo/orders").json()[0]["id"]
    access_log.clear()

    client.get(f"/api/v1/orders/{order_id}")

    [record] = access_log
    line = fields(record)
    assert line["level"] == "info"
    assert line["msg"] == "request"
    assert line["handler"] == "/api/v1/orders/{order_id}"
    assert line["method"] == "GET"
    assert line["status"] == 200
    assert line["duration_ms"] >= 0
    assert line["logger"] == ACCESS_LOGGER
    assert "ts" in line


def test_client_errors_are_warnings_and_unknown_paths_are_bounded(client, access_log):
    client.get("/api/v1/orders/no-existe")
    client.get("/no/existe/123")

    levels = [(fields(r)["level"], fields(r)["status"], fields(r)["handler"]) for r in access_log]
    assert levels == [
        ("warning", 404, "/api/v1/orders/{order_id}"),
        ("warning", 404, "unmatched"),
    ]


def test_server_errors_are_logged_as_errors(access_log):
    app = FastAPI()
    app.add_middleware(PrometheusMiddleware)

    @app.get("/boom")
    def boom():
        raise RuntimeError("boom")

    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.get("/boom").status_code == 500

    [record] = access_log
    assert fields(record)["level"] == "error"
    assert fields(record)["status"] == 500
    assert fields(record)["handler"] == "/boom"


def test_message_bodies_and_query_strings_are_not_logged(client, access_log):
    personal_data = "mi-cedula-123456"
    client.post("/api/v1/chat", json={"store_id": "tienda-demo", "message": personal_data})
    client.get(f"/api/v1/conversations?store_id=tienda-demo&q={personal_data}")

    assert len(access_log) == 2
    assert all(personal_data not in JsonFormatter().format(r) for r in access_log)


def test_successful_health_checks_are_not_logged(client, access_log):
    client.get("/health")
    assert access_log == []


def test_formatter_keeps_exception_text():
    try:
        raise ValueError("detalle")
    except ValueError:
        record = logging.LogRecord("x", logging.ERROR, __file__, 1, "falló", None, sys.exc_info())
    line = json.loads(JsonFormatter().format(record))
    assert line["msg"] == "falló"
    assert "ValueError: detalle" in line["exc"]
