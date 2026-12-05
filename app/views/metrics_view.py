from fastapi import APIRouter, Response
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, generate_latest

from app.core.config import settings

router = APIRouter()


@router.get(settings.metrics_path, include_in_schema=False)
def metrics() -> Response:
    """Expone las métricas en el formato de texto de Prometheus."""
    return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)
