"""Agente simulado de SoporteIA.

Reemplaza a Gemini con reglas simples para que la API sea liviana y
determinista durante las pruebas de carga con k6.

v1.1.0 — «nuevo clasificador de intención».
!! RAMA DE INCIDENTE SIMULADO (Actividad 2, U3). NUNCA SE MERGEA A main. !!
Trae dos regresiones a propósito:
  1. Rendimiento: cada mensaje pasa por una «inferencia» de n-gramas de caracteres en
     INFERENCE_LAYERS capas, trabajo de CPU real y proporcional al largo del mensaje.
  2. Calidad (silenciosa, responde 200): el vocabulario del nuevo modelo perdió «compra»,
     «persona» y «reclamo», y las raíces de FAQ (p. ej. «envi») se evalúan antes que las
     palabras de pedido, así que «¿Ya enviaron mi pedido 1003?» sale como FAQ.
"""

import math
import re
from collections.abc import Callable
from dataclasses import dataclass

from app.models.entities import Intent, Order

FAQ = {
    "horario": "Atendemos de lunes a sábado, de 8:00 a 18:00.",
    "envio": "Los envíos tardan entre 2 y 5 días hábiles.",
    "envío": "Los envíos tardan entre 2 y 5 días hábiles.",
    "devolucion": "Tienes 30 días para devolver un producto sin uso.",
    "devolución": "Tienes 30 días para devolver un producto sin uso.",
    "pago": "Aceptamos tarjeta de crédito, débito y transferencia.",
}

GREETINGS = ("hola", "buenos días", "buenas tardes", "buenas noches")
# Vocabulario del nuevo modelo (v1.1.0): faltan «persona», «reclamo» y «compra».
ESCALATION_WORDS = ("humano", "asesor", "queja")
ORDER_WORDS = ("pedido", "orden")
ORDER_CODE = re.compile(r"\b(\d{3,})\b")
# Raíces de FAQ del nuevo modelo; se evalúan antes que las palabras de pedido.
FAQ_STEMS = {
    "envi": FAQ["envío"],
    "enví": FAQ["envío"],
    "horario": FAQ["horario"],
    "devoluci": FAQ["devolución"],
    "pago": FAQ["pago"],
}

INFERENCE_LAYERS = 6000
EMBEDDING_DIM = 64


def embed(text: str, layers: int = INFERENCE_LAYERS) -> list[float]:
    """Simula la inferencia del nuevo clasificador: n-gramas de caracteres en varias capas.

    Costo O(layers * len(text)) en Python puro: ocupa la CPU (y el GIL) como un modelo real.
    """
    data = text.encode()
    vector = [0.0] * EMBEDDING_DIM
    for layer in range(layers):
        for i in range(len(data) - 2):
            slot = (data[i] * 31 + data[i + 1] * 17 + data[i + 2] + layer) % EMBEDDING_DIM
            vector[slot] = math.tanh(vector[slot] + 0.1)
    return vector


@dataclass(frozen=True)
class AgentReply:
    text: str
    intent: Intent
    escalate: bool = False


class SupportAgent:
    def reply(self, message: str, find_order: Callable[[str], Order | None]) -> AgentReply:
        text = message.lower()
        embed(text)

        if any(word in text for word in ESCALATION_WORDS):
            return AgentReply(
                "Te comunico con una persona de nuestro equipo.", Intent.ESCALATION, True
            )

        for stem, answer in FAQ_STEMS.items():
            if stem in text:
                return AgentReply(answer, Intent.FAQ)

        if any(word in text for word in ORDER_WORDS):
            return self._order_reply(text, find_order)

        if any(text.startswith(greeting) for greeting in GREETINGS):
            return AgentReply("¡Hola! ¿En qué te puedo ayudar hoy?", Intent.GREETING)

        return AgentReply("No entendí tu pregunta. ¿Puedes darme más detalles?", Intent.UNKNOWN)

    @staticmethod
    def _order_reply(text: str, find_order: Callable[[str], Order | None]) -> AgentReply:
        match = ORDER_CODE.search(text)
        if match is None:
            return AgentReply("¿Cuál es el número de tu pedido?", Intent.ORDER_STATUS)

        code = match.group(1)
        order = find_order(code)
        if order is None:
            return AgentReply(
                f"No encontré el pedido {code}. Verifica el número, por favor.",
                Intent.ORDER_STATUS,
            )
        return AgentReply(f"Tu pedido {code} está {order.status}.", Intent.ORDER_STATUS)


agent = SupportAgent()
