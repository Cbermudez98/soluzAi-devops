"""Log de acceso estructurado: una línea JSON por solicitud en stdout (la recoge Loki).

Solo registra metadatos de la solicitud (ruta como plantilla, método, estado y duración);
nunca cuerpos ni query strings, porque los mensajes del chat pueden traer datos personales.
"""

import json
import logging
import sys
from datetime import UTC, datetime

ACCESS_LOGGER = "soporteia.access"

_RESERVED = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {"message"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        line.update({k: v for k, v in vars(record).items() if k not in _RESERVED})
        if record.exc_info:
            line["exc"] = self.formatException(record.exc_info)
        return json.dumps(line, ensure_ascii=False)  # pragma: no mutate


def _build_logger() -> logging.Logger:
    logger = logging.getLogger(ACCESS_LOGGER)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    return logger


access_logger = _build_logger()


def log_request(handler: str, method: str, status: str, duration: float) -> None:
    code = int(status)
    level = logging.ERROR if code >= 500 else logging.WARNING if code >= 400 else logging.INFO
    fields = {"handler": handler, "method": method, "status": code}
    access_logger.log(level, "request", extra=fields | {"duration_ms": round(duration * 1000, 2)})
