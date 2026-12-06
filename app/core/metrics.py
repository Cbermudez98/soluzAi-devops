"""Métricas Prometheus de las cuatro señales doradas (latencia, tráfico, errores, saturación).

El middleware etiqueta cada solicitud con la plantilla de la ruta (no la URL real, para
acotar la cardinalidad), el método y el código de estado, de modo que la latencia de las
solicitudes exitosas y la de las fallidas se puedan consultar por separado.
"""

import asyncio
import time

from prometheus_client import Counter, Gauge, Histogram
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.access_log import log_request
from app.core.config import settings
from app.models.entities import Intent

UNMATCHED = "unmatched"
# Convención de nginx: el cliente cerró la conexión antes de recibir respuesta.
CLIENT_CLOSED = "499"

REQUESTS = Counter(
    "http_requests_total",
    "Solicitudes HTTP atendidas.",
    ["handler", "method", "status"],
)
LATENCY = Histogram(
    "http_request_duration_seconds",
    "Duración de las solicitudes HTTP en segundos.",
    ["handler", "method", "status"],
    buckets=settings.latency_buckets,
)
IN_PROGRESS = Gauge(
    "http_requests_in_progress",
    "Solicitudes HTTP en curso (la ruta aún no se conoce antes de enrutar).",
    ["method"],
)

# Calidad del agente: las señales doradas no ven un 200 con la intención equivocada. Estas
# series permiten comparar la distribución de intenciones y el % de escalamiento por versión.
BUILD_INFO = Gauge(
    "soporteia_build_info",
    "Versión desplegada del servicio (siempre 1; la versión va en la etiqueta).",
    ["version"],
)
AGENT_INTENTS = Counter(
    "soporteia_agent_intents_total",
    "Respuestas del agente por intención detectada.",
    ["intent", "version"],
)
AGENT_ESCALATIONS = Counter(
    "soporteia_agent_escalations_total",
    "Respuestas en las que el agente decidió escalar a una persona.",
    ["version"],
)

BUILD_INFO.labels(settings.app_version).set(1)
# Series en 0 desde el arranque: rate() necesita una muestra previa para ver el primer aumento.
for _intent in Intent:
    AGENT_INTENTS.labels(_intent.value, settings.app_version)
AGENT_ESCALATIONS.labels(settings.app_version)


def record_agent_reply(intent: Intent, escalate: bool) -> None:
    """Cuenta la intención de una respuesta del agente y si escaló a una persona."""
    AGENT_INTENTS.labels(intent.value, settings.app_version).inc()
    if escalate:
        AGENT_ESCALATIONS.labels(settings.app_version).inc()


def is_error(status: str) -> bool:
    """4xx y 5xx: no exponen la ruta cruda como etiqueta y siempre se registran en el log."""
    return int(status) >= 400


def route_template(scope: Scope, status: str) -> str:
    """Plantilla de la ruta que atendió la solicitud, p. ej. `/api/v1/orders/{order_id}`.

    Se calcula después de enrutar: FastAPI deja la ruta elegida en `scope["route"]`, pero su
    `path_format` no incluye el prefijo de `include_router`, así que se recupera de la URL.
    Las rutas fijas de la app sin `scope["route"]` (`/docs`, `/openapi.json`) usan su ruta;
    todo lo demás (404, redirecciones de barra final con IDs) se agrupa en `unmatched` para
    que un cliente no pueda crear series nuevas con URLs inventadas.
    """
    route = scope.get("route")
    if route is None:
        path = scope["path"]
        static = {getattr(r, "path", None) for r in getattr(scope.get("app"), "routes", ())}
        return UNMATCHED if is_error(status) or path not in static else path
    path = scope["path"]
    for index, char in enumerate(path):
        if char == "/" and route.path_regex.match(path[index:]):
            return path[:index] + route.path_format
    return route.path_format


class PrometheusMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] == settings.metrics_path:
            await self.app(scope, receive, send)
            return

        method = scope["method"]
        status: str | None = None  # None = todavía no se envió respuesta  # pragma: no mutate

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = str(message["status"])
            await send(message)

        in_progress = IN_PROGRESS.labels(method)
        in_progress.inc()
        start = time.perf_counter()
        try:
            await self.app(scope, receive, send_wrapper)
        except asyncio.CancelledError:
            status = status or CLIENT_CLOSED
            raise
        finally:
            # Una excepción sin respuesta la convierte ServerErrorMiddleware en un 500.
            status = status or "500"
            handler = route_template(scope, status)
            duration = time.perf_counter() - start
            LATENCY.labels(handler, method, status).observe(duration)
            REQUESTS.labels(handler, method, status).inc()
            in_progress.dec()
            if is_error(status) or scope["path"] not in settings.access_log_skip:
                log_request(handler, method, status, duration)
