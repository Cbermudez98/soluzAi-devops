"""Datos de demostración: k6, el README y la documentación de la API dependen de ellos."""

from app.core.exceptions import AppError
from app.core.openapi import ErrorResponse, error_responses
from app.models.database import InMemoryDatabase
from app.models.entities import OrderStatus


def test_new_database_is_empty():
    database = InMemoryDatabase()
    assert (database.stores, database.orders, database.conversations) == ({}, {}, {})
    assert database.snapshot(database.stores) == []


def test_seed_creates_the_two_demo_stores():
    database = InMemoryDatabase()
    database.seed()
    stores = {(s.id, s.name, s.domain) for s in database.stores.values()}
    assert stores == {
        ("tienda-demo", "Tienda Demo", "demo.soporteia.co"),
        ("tienda-moda", "Moda Express", "moda.soporteia.co"),
    }


def test_seed_creates_orders_1001_to_1020_alternating_stores():
    database = InMemoryDatabase()
    database.seed()
    orders = {o.code: o for o in database.orders.values()}
    statuses = list(OrderStatus)

    assert sorted(orders) == [str(code) for code in range(1001, 1021)]
    for i in range(1, 21):
        order = orders[str(1000 + i)]
        assert order.store_id == ("tienda-demo" if i % 2 else "tienda-moda")
        assert order.status == statuses[i % len(statuses)]
        assert order.customer_email == f"cliente{i}@correo.com"
    assert orders["1001"].total == 32_500.5
    assert orders["1020"].total == 175_010.0


def test_error_responses_document_each_domain_error():
    assert error_responses(400, 404, 409) == {
        400: {"model": ErrorResponse, "description": "Solicitud inválida para el estado actual"},
        404: {"model": ErrorResponse, "description": "Recurso no encontrado"},
        409: {"model": ErrorResponse, "description": "El recurso ya existe"},
    }


def test_app_error_keeps_its_message():
    assert str(AppError("detalle")) == "detalle"
