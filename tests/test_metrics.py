import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from app.core.metrics import PrometheusMiddleware

ORDER_ROUTE = "/api/v1/orders/{order_id}"


def requests_total(handler: str, method: str, status: str) -> float:
    labels = {"handler": handler, "method": method, "status": status}
    return REGISTRY.get_sample_value("http_requests_total", labels) or 0.0


def test_metrics_endpoint_exposes_prometheus_text(client):
    response = client.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "http_requests_total" in response.text


def test_request_is_counted_with_route_template(client, seeded_db):
    order_id = next(iter(seeded_db.orders))
    ok_before = requests_total(ORDER_ROUTE, "GET", "200")
    missing_before = requests_total(ORDER_ROUTE, "GET", "404")

    client.get(f"/api/v1/orders/{order_id}")
    client.get("/api/v1/orders/nope")

    assert requests_total(ORDER_ROUTE, "GET", "200") == ok_before + 1
    assert requests_total(ORDER_ROUTE, "GET", "404") == missing_before + 1
    body = client.get("/metrics").text
    assert order_id not in body
    assert "/api/v1/orders/nope" not in body


def test_latency_histogram_has_status_and_slo_bucket(client):
    client.get("/health")
    labels = {"handler": "/health", "method": "GET", "status": "200", "le": "0.5"}
    assert REGISTRY.get_sample_value("http_request_duration_seconds_bucket", labels) >= 1


def test_unmatched_route_label(client):
    before = requests_total("unmatched", "GET", "404")
    client.get("/no-existe")
    assert requests_total("unmatched", "GET", "404") == before + 1
    assert "/no-existe" not in client.get("/metrics").text


def test_metrics_not_self_counted(client):
    client.get("/metrics")
    body = client.get("/metrics").text
    assert 'handler="/metrics"' not in body


def test_metrics_hidden_from_openapi(client):
    assert "/metrics" not in client.get("/openapi.json").json()["paths"]


def test_unhandled_exception_recorded_as_500():
    app = FastAPI()
    app.add_middleware(PrometheusMiddleware)

    @app.get("/boom")
    def boom():
        raise RuntimeError("boom")

    before = requests_total("/boom", "GET", "500")
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.get("/boom").status_code == 500

    assert requests_total("/boom", "GET", "500") == before + 1
    assert REGISTRY.get_sample_value("http_requests_in_progress", {"method": "GET"}) == 0


def test_docs_pages_labelled_with_their_path(client):
    before = requests_total("/docs", "GET", "200")
    client.get("/docs")
    assert requests_total("/docs", "GET", "200") == before + 1


def test_cancelled_request_is_not_counted_as_server_error():
    async def cancelled_app(scope, receive, send):
        raise asyncio.CancelledError

    middleware = PrometheusMiddleware(cancelled_app)
    scope = {"type": "http", "path": "/api/v1/chat", "method": "POST"}
    before_500 = requests_total("unmatched", "POST", "500")
    before_499 = requests_total("unmatched", "POST", "499")

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(middleware(scope, None, None))

    assert requests_total("unmatched", "POST", "499") == before_499 + 1
    assert requests_total("unmatched", "POST", "500") == before_500


def test_redirected_unknown_paths_do_not_create_series(client):
    # /orders/<id>/ responde 307 sin scope["route"]: con la ruta literal, cada ID sería una serie.
    response = client.get("/api/v1/orders/abc123/", follow_redirects=False)
    assert response.status_code == 307
    assert "abc123" not in client.get("/metrics").text
