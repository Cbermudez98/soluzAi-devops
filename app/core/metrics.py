"""Métricas Prometheus de las cuatro señales doradas (latencia, tráfico, errores, saturación).

El middleware etiqueta cada solicitud con la plantilla de la ruta (no la URL real, para
acotar la cardinalidad), el método y el código de estado, de modo que la latencia de las
solicitudes exitosas y la de las fallidas se puedan consultar por separado.
"""

import time

from prometheus_client import Counter, Gauge, Histogram
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import settings

UNMATCHED = "unmatched"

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


def route_template(scope: Scope) -> str:
    """Plantilla de la ruta que atendió la solicitud, p. ej. `/api/v1/orders/{order_id}`.

    Se calcula después de enrutar: FastAPI deja la ruta elegida en `scope["route"]`, pero su
    `path_format` no incluye el prefijo de `include_router`, así que se recupera de la URL.
    """
    route = scope.get("route")
    if route is None:
        return UNMATCHED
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
        status = "500"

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
        finally:
            handler = route_template(scope)
            LATENCY.labels(handler, method, status).observe(time.perf_counter() - start)
            REQUESTS.labels(handler, method, status).inc()
            in_progress.dec()
