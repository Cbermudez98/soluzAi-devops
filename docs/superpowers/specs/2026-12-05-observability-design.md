# Observabilidad de SoporteIA (U3) — diseño

Fuente: prompt de la tarea (Laboratorio U3, parte de observabilidad) + decisiones de la sesión grill-me del 5 dic 2026.

## Alcance
1. Métricas en la app (`/metrics`), diseñadas alrededor de las cuatro señales doradas (SRE Book, cap. 6).
2. Prometheus + Grafana versionados: Docker Compose (camino principal) y manifiestos k8s listos (ServiceMonitor + ConfigMap del dashboard).
3. Prueba de carga k6 + script de caos con línea de tiempo para el post-mortem.
Fuera de alcance: Jenkinsfile, despliegue, CI (salvo lo mínimo).

## Decisiones (grill-me)
| # | Decisión |
|---|---|
| Q1 | `prometheus_client` directo con middleware propio (no el instrumentador). |
| Q2 | Se instrumenta todo menos `/metrics`; los SLO filtran `handler=~"/api/v1/.*"` en PromQL. |
| Q3 | Nadie tiene alertas: se crea `monitoring/prometheus/rules/slo-alerts.yml` (3 reglas SLO) y se avisa al compañero. |
| Q4 | Caos = detener la API ~60 s + estrangular CPU (`docker update --cpus`) en el pico; blackbox exporter sondea `/health` como disponibilidad sintética. Sin endpoints de fallo. |
| Q5 | Dos corridas k6: limpia (thresholds pasan) y con caos (fallan; incidente del post-mortem). |
| Q6 | k8s: manifiestos listos sin aplicar (namespace `soporteia`, `app: soporteia-api`, puerto `http`). Validación en kind solo si sobran >2 h. |
| Q7 | ConfigMap del dashboard generado por script desde el JSON; ambos versionados. |
| Q8 | Grafana `admin`/`admin` (laboratorio) + anónimo Viewer. |

## Métricas de la app
- `http_requests_total{handler,method,status}` — counter.
- `http_request_duration_seconds{handler,method,status}` — histogram, buckets `0.01, 0.03, 0.1, 0.3, 0.5, 1, 3, 10`.
- `http_requests_in_progress{handler,method}` — gauge.
- `handler` = plantilla de la ruta (`/api/v1/orders/{order_id}`); sin ruta coincidente → `"unmatched"`.
- Métricas de proceso por defecto de `prometheus_client` (CPU/memoria del proceso como apoyo).

## SLO (clase 5)
Disponibilidad ≥ 99,5 % (no-5xx / total, solo `/api/v1`), p95 < 500 ms, 5xx < 0,5 %. El 3 s del documento aplica a la fase con Gemini; este prototipo es determinista.

## Dashboard (filas)
Resumen SLO · Tráfico · Latencia · Errores · Saturación · Infraestructura. Variable `env` (`compose`/`k8s`) que cambia el selector de contenedor (`name=~".*soporteia-api.*"` vs `container="api"`). Paneles de pods sin datos en Compose (documentado).
