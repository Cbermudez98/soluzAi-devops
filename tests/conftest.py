import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models.database import db


@pytest.fixture(autouse=True)
def seeded_db():
    db.reset()
    db.seed()
    yield db
    db.reset()


@pytest.fixture
def client():
    # Una app nueva por prueba: así las pruebas también ejercitan la fábrica create_app().
    with TestClient(create_app()) as test_client:
        yield test_client
