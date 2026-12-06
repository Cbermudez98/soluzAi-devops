from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    app_name: str = "SoporteIA API"
    app_version: str = "1.1.0"
    environment: str = "production"
    api_prefix: str = "/api/v1"
    seed_data: bool = True
    metrics_path: str = "/metrics"
    # Sondas frecuentes (blackbox, kubelet) que solo se registran si fallan.
    access_log_skip: tuple[str, ...] = ("/health",)
    # Buckets ~exponenciales (factor ~3) que incluyen el umbral del SLO de latencia (0,5 s).
    latency_buckets: tuple[float, ...] = (0.01, 0.03, 0.1, 0.3, 0.5, 1, 3, 10)


settings = Settings()
