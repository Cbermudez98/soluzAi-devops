from app.models.entities import Intent, Order, OrderStatus
from app.services.agent import SupportAgent

agent = SupportAgent()
ORDER = Order(
    store_id="s", code="123", customer_email="a@b.co", total=1, status=OrderStatus.SHIPPED
)


def find(code):
    return ORDER if code == "123" else None


def test_escalation_has_priority():
    reply = agent.reply("tengo una queja con mi pedido 123", find)
    assert reply.intent == Intent.ESCALATION
    assert reply.escalate is True


def test_order_status():
    reply = agent.reply("estado de la orden 123", find)
    assert reply.intent == Intent.ORDER_STATUS
    assert "enviado" in reply.text


def test_faq_with_accent():
    assert agent.reply("info de envío", find).intent == Intent.FAQ


def test_canned_replies_are_exact():
    assert agent.reply("quiero un asesor", find).text == (
        "Te comunico con una persona de nuestro equipo."
    )
    assert agent.reply("Hola", find).text == "¡Hola! ¿En qué te puedo ayudar hoy?"
    assert agent.reply("xyz", find).text == ("No entendí tu pregunta. ¿Puedes darme más detalles?")
