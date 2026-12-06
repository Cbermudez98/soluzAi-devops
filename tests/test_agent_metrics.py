"""Métricas de calidad del agente: intención detectada, escalamientos y versión desplegada."""

from prometheus_client import REGISTRY

from app.core.config import settings
from app.core.metrics import record_agent_reply
from app.models.entities import Intent

VERSION = settings.app_version


def intents(intent: str) -> float:
    labels = {"intent": intent, "version": VERSION}
    return REGISTRY.get_sample_value("soporteia_agent_intents_total", labels) or 0.0


def escalations() -> float:
    labels = {"version": VERSION}
    return REGISTRY.get_sample_value("soporteia_agent_escalations_total", labels) or 0.0


def chat(client, message: str, store_id: str = "tienda-demo"):
    response = client.post("/api/v1/chat", json={"store_id": store_id, "message": message})
    assert response.status_code == 200
    return response.json()


def test_build_info_reports_the_running_version(client):
    assert REGISTRY.get_sample_value("soporteia_build_info", {"version": VERSION}) == 1
    assert f'soporteia_build_info{{version="{VERSION}"}} 1.0' in client.get("/metrics").text


def test_every_intent_series_exists_from_startup(client):
    body = client.get("/metrics").text
    for intent in Intent:
        assert f'soporteia_agent_intents_total{{intent="{intent}",version="{VERSION}"}}' in body
    assert f'soporteia_agent_escalations_total{{version="{VERSION}"}}' in body


def test_chat_counts_the_detected_intent_once(client):
    order_before, faq_before = intents("order_status"), intents("faq")

    body = chat(client, "¿Dónde está mi pedido 1001?")

    assert body["intent"] == "order_status"
    assert intents("order_status") == order_before + 1
    assert intents("faq") == faq_before


def test_escalation_is_counted_only_when_the_agent_escalates(client):
    before = escalations()

    chat(client, "Hola")
    assert escalations() == before

    body = chat(client, "Quiero hablar con un asesor")
    assert body["escalated"] is True
    assert intents("escalation") >= 1
    assert escalations() == before + 1


def test_follow_up_in_escalated_conversation_is_not_a_new_escalation(client):
    first = chat(client, "Tengo una queja")
    before = escalations()

    follow_up = client.post(
        "/api/v1/chat",
        json={
            "store_id": "tienda-demo",
            "conversation_id": first["conversation_id"],
            "message": "¿Cuánto tarda el envío?",
        },
    ).json()

    # La conversación sigue escalada, pero esta respuesta del agente no escaló.
    assert follow_up["escalated"] is True
    assert follow_up["intent"] == "faq"
    assert escalations() == before


def test_rejected_messages_are_not_counted(client):
    before = sum(intents(i) for i in Intent)

    missing_store = {"store_id": "no-existe", "message": "hola"}
    assert client.post("/api/v1/chat", json=missing_store).status_code == 404
    empty = {"store_id": "tienda-demo", "message": ""}
    assert client.post("/api/v1/chat", json=empty).status_code == 422

    assert sum(intents(i) for i in Intent) == before


def test_record_agent_reply_uses_the_intent_value_as_label():
    before_unknown, before_escalations = intents("unknown"), escalations()

    record_agent_reply(Intent.UNKNOWN, escalate=False)

    assert intents("unknown") == before_unknown + 1
    assert escalations() == before_escalations
