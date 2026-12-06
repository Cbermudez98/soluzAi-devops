def send(client, message, store_id="tienda-demo", conversation_id=None):
    payload = {"store_id": store_id, "message": message, "conversation_id": conversation_id}
    return client.post("/api/v1/chat", json=payload)


def test_chat_faq(client):
    body = send(client, "¿Cuál es el horario?").json()
    assert body["intent"] == "faq"
    assert body["escalated"] is False
    assert body["conversation_id"]


def test_chat_greeting(client):
    assert send(client, "Hola").json()["intent"] == "greeting"


def test_chat_order_found(client, seeded_db):
    order = next(o for o in seeded_db.orders.values() if o.store_id == "tienda-demo")
    body = send(client, f"¿Dónde está mi pedido {order.code}?").json()
    assert body["intent"] == "order_status"
    assert order.status in body["reply"]


def test_chat_order_from_other_store_not_found(client, seeded_db):
    order = next(o for o in seeded_db.orders.values() if o.store_id == "tienda-moda")
    body = send(client, f"pedido {order.code}", store_id="tienda-demo").json()
    assert "No encontré" in body["reply"]


def test_chat_order_without_code(client):
    body = send(client, "quiero saber de mi pedido").json()
    assert body["reply"] == "¿Cuál es el número de tu pedido?"


def test_chat_unknown(client):
    assert send(client, "xyz").json()["intent"] == "unknown"


def test_conversation_history_and_escalation(client):
    first = send(client, "Hola").json()
    conversation_id = first["conversation_id"]

    second = send(client, "quiero hablar con un asesor", conversation_id=conversation_id).json()
    assert second["conversation_id"] == conversation_id
    assert second["escalated"] is True

    history = client.get(f"/api/v1/conversations/{conversation_id}").json()
    assert len(history["messages"]) == 4
    assert history["escalated"] is True

    escalated = client.get("/api/v1/conversations", params={"escalated": True}).json()
    assert [c["id"] for c in escalated] == [conversation_id]


def test_chat_conversation_of_other_store(client):
    conversation_id = send(client, "Hola").json()["conversation_id"]
    response = send(client, "Hola", store_id="tienda-moda", conversation_id=conversation_id)
    assert response.status_code == 400


def test_chat_missing_store(client):
    assert send(client, "Hola", store_id="no-existe").status_code == 404


def test_chat_missing_conversation(client):
    assert send(client, "Hola", conversation_id="no-existe").status_code == 404


def test_chat_validation_error(client):
    assert send(client, "").status_code == 422


def test_conversation_filters_combine_store_and_escalation(client):
    demo_escalated = send(client, "quiero hablar con un asesor").json()["conversation_id"]
    demo_open = send(client, "Hola").json()["conversation_id"]
    moda_escalated = send(client, "quiero un asesor", store_id="tienda-moda").json()

    def ids(**params):
        return {c["id"] for c in client.get("/api/v1/conversations", params=params).json()}

    assert ids(store_id="tienda-demo", escalated=True) == {demo_escalated}
    assert ids(store_id="tienda-demo") == {demo_escalated, demo_open}
    assert ids(escalated=False) == {demo_open}
    assert ids(store_id="tienda-moda") == {moda_escalated["conversation_id"]}


def test_history_keeps_each_agent_intent_and_utc_timestamps(client):
    conversation_id = send(client, "Hola").json()["conversation_id"]
    send(client, "quiero hablar con un asesor", conversation_id=conversation_id)

    history = client.get(f"/api/v1/conversations/{conversation_id}").json()
    roles_and_intents = [(m["role"], m["intent"]) for m in history["messages"]]
    assert roles_and_intents == [
        ("user", None),
        ("agent", "greeting"),
        ("user", None),
        ("agent", "escalation"),
    ]
    assert history["created_at"].endswith(("Z", "+00:00"))


def test_chat_reports_agent_latency_in_milliseconds(seeded_db, monkeypatch):
    from app.controllers.chat_controller import ChatController
    from app.schemas.chat import ChatRequest

    clock = iter([10.0, 10.0123456])
    monkeypatch.setattr("app.controllers.chat_controller.time.perf_counter", lambda: next(clock))

    response = ChatController().chat(ChatRequest(store_id="tienda-demo", message="Hola"))

    assert response.latency_ms == 12.346


def test_domain_errors_explain_what_failed(client):
    conversation_id = send(client, "Hola").json()["conversation_id"]
    other_store = send(client, "Hola", store_id="tienda-moda", conversation_id=conversation_id)
    assert other_store.json()["detail"] == "La conversación no pertenece a esta tienda"

    missing = send(client, "Hola", conversation_id="no-existe")
    assert missing.json()["detail"] == "Conversación 'no-existe' no encontrada"
