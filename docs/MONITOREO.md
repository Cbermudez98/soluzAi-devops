# U3 · Monitoreo de SoporteIA con Prometheus y Grafana

El monitoreo se diseñó alrededor de las **cuatro señales doradas** del libro de SRE de Google ([cap. 6, *Monitoring Distributed Systems*](https://sre.google/sre-book/monitoring-distributed-systems/)): latencia, tráfico, errores y saturación. La fila principal del dashboard muestra **síntomas**, es decir, qué se rompió frente a los SLO. Las filas de saturación e infraestructura sirven de apoyo para buscar la **causa**.

## SLO del curso (clase 5)

| SLO | Objetivo | Cómo se mide |
|---|---|---|
| Disponibilidad | ≥ 99,5 % | solicitudes **no-5xx** / total, solo tráfico de negocio (`/api/v1`). Los 4xx son errores del cliente y no cuentan como falla. |
| Latencia | p95 < 500 ms | percentil 95 del histograma `http_request_duration_seconds` |
| Errores | 5xx < 0,5 % | solicitudes 5xx / total (`/api/v1`) |

El documento del grupo fija p95 < 3 s para la fase con Gemini. Este prototipo usa un agente determinista sin llamadas externas, así que se mide contra 500 ms.

## Levantar el stack (un comando)

Requisitos: Docker con Compose v2. Desde la raíz del repositorio:

```bash
docker compose -f monitoring/docker-compose.yml up -d --build
```

Los puertos se publican solo en `127.0.0.1`: Grafana usa credenciales de laboratorio y cAdvisor corre privilegiado.

| Servicio | URL | Para qué |
|---|---|---|
| API | http://localhost:8080 (`/metrics`) | la aplicación, limitada a **0,5 CPU / 256 MiB** como el Deployment de Kubernetes |
| Grafana | http://localhost:3000 | dashboard **SoporteIA · Señales doradas** (página de inicio). Usuario `admin` / `admin`, credenciales **solo de laboratorio**. Para solo mirar, el acceso anónimo tiene rol Viewer. |
| Prometheus | http://localhost:9090 | consultas, targets (`/targets`) y alertas (`/alerts`) |
| cAdvisor | http://localhost:8081 | CPU y memoria del contenedor de la API |
| blackbox exporter | http://localhost:9115 | sonda externa a `/health` |

Para apagarlo: `docker compose -f monitoring/docker-compose.yml down`. Agregar `-v` borra también los datos de Prometheus y Grafana.

Todo está versionado. El datasource y el dashboard se cargan por *provisioning* desde `monitoring/grafana/`, así que otra persona que clone el repo ve exactamente el mismo dashboard.

```
monitoring/
├── docker-compose.yml
├── prometheus/prometheus.yml           # jobs: soporteia-api, cadvisor, blackbox
├── prometheus/rules/slo-alerts.yml     # alertas de los SLO
├── blackbox/blackbox.yml
├── grafana/provisioning/{datasources,dashboards}/
├── grafana/dashboards/soporteia-golden-signals.json   # fuente única del dashboard
└── k8s/                                # ServiceMonitor, PrometheusRule y ConfigMap del dashboard
```

> **Nota sobre cAdvisor en Docker Desktop (macOS/Windows):** con cgroup v2 y el *image store* de containerd hace falta cAdvisor ≥ 0.55, `cgroup: host` y montar `docker.sock` y `containerd.sock`. Ya viene así en el Compose.

## Métricas que expone la API

`GET /metrics` está fuera del schema OpenAPI y no se cuenta a sí mismo. Lo implementa `app/core/metrics.py`, un middleware ASGI con `prometheus_client`.

| Métrica | Tipo | Etiquetas | Señal |
|---|---|---|---|
| `http_requests_total` | counter | `handler`, `method`, `status` | tráfico y errores |
| `http_request_duration_seconds` | histogram (buckets 0,01 · 0,03 · 0,1 · 0,3 · **0,5** · 1 · 3 · 10 s) | `handler`, `method`, `status` | latencia; el bucket `le="0.5"` da el % de solicitudes lentas |
| `http_requests_in_progress` | gauge | `method` | saturación |
| `process_*` | (por defecto) | — | apoyo |

- `handler` es la **plantilla** de la ruta (`/api/v1/orders/{order_id}`), nunca el ID real, para acotar la cardinalidad.
  - Las rutas inexistentes se agrupan como `unmatched`.
  - Las páginas de documentación (`/docs`, `/openapi.json`) usan su ruta literal.
- Un cliente que cierra la conexión antes de la respuesta se registra con `status="499"`, no como 5xx.
- La etiqueta `status` en el histograma permite separar la latencia de las solicitudes exitosas de la de las fallidas.
- `/metrics` no tiene autenticación. Solo publica plantillas de ruta y contadores, sin datos de clientes, y en Kubernetes el Service es interno (ClusterIP). Si la API se publica con un ingress, hay que bloquear `/metrics` allí.

## Dashboard: panel → consulta → señal

`API` abrevia `job="soporteia-api",handler=~"/api/v1/.*"` (tráfico de negocio; `/health` queda fuera de los SLO).

| Fila | Panel | PromQL (resumida) | Señal / SLO |
|---|---|---|---|
| Resumen SLO | Disponibilidad | `sum(increase(http_requests_total{API,status!~"5.."}[$__range])) / sum(increase(http_requests_total{API}[$__range]))` | errores · ≥ 99,5 % |
| Resumen SLO | Disponibilidad sintética | `avg_over_time(probe_success{job="blackbox"}[$__range])` | errores · ve las caídas totales |
| Resumen SLO | Latencia p95 | `histogram_quantile(0.95, sum by (le)(rate(http_request_duration_seconds_bucket{API}[$__range])))` | latencia · < 500 ms |
| Resumen SLO | Errores 5xx | `sum(increase(...{API,status=~"5.."}[$__range])) / sum(increase(...{API}[$__range]))` | errores · < 0,5 % |
| Resumen SLO | Error budget restante (rango) | `1 - (tasa_5xx / 0.005)` en el rango seleccionado, no en 28/30 días | errores |
| Resumen SLO | Instancias arriba | `sum(up{job="soporteia-api"})` | disponibilidad |
| Tráfico | RPS negocio vs. /health | `sum(rate(http_requests_total{API}[$__rate_interval]))` y lo mismo con `handler="/health"` | tráfico |
| Tráfico | RPS por ruta y método | `sum by (method, handler)(rate(http_requests_total{API}[...]))` | tráfico |
| Latencia | p50 / p95 / p99 | `histogram_quantile(0.5 / 0.95 / 0.99, ...)` | latencia |
| Latencia | p95 exitosas vs. fallidas | lo mismo con `status=~"[23].."`, `"4.."` y `"5.."` | latencia de errores aparte |
| Latencia | Heatmap | `sum by (le)(increase(http_request_duration_seconds_bucket{API}[...]))` | latencia |
| Errores | 5xx (%) vs. 0,5 % | `sum(rate(...{status=~"5.."})) / sum(rate(...))` | errores explícitos |
| Errores | 5xx/s por ruta | `sum by (method, handler)(rate(...{status=~"5.."}[...]))` | errores |
| Errores | 4xx por código | `sum by (status)(rate(...{status=~"4.."}[...]))` | errores del cliente (no afectan el SLO) |
| Errores | Solicitudes > 500 ms | `1 - sum(rate(..._bucket{API,le="0.5"})) / sum(rate(..._count{API}))` | errores por política |
| Saturación | CPU % del límite | `rate(container_cpu_usage_seconds_total) / (container_spec_cpu_quota / container_spec_cpu_period)` | saturación |
| Saturación | Memoria % del límite (+ predicción) | `container_memory_working_set_bytes / container_spec_memory_limit_bytes`; `predict_linear(...[15m], 3600)` | saturación |
| Saturación | In-flight | `sum(http_requests_in_progress{job="soporteia-api"})` | saturación |
| Saturación | p99 en 1 min | `histogram_quantile(0.99, ...[1m])` | señal temprana de saturación |
| Infraestructura | Instancias y sonda | `up`, `probe_success` | disponibilidad |
| Infraestructura | Estado de los pods | `kube_pod_status_phase`, `kube_deployment_status_replicas_available` | solo Kubernetes |
| Infraestructura | Reinicios | `increase(kube_pod_container_status_restarts_total[1h])` | solo Kubernetes |

Las consultas de contenedor tienen la forma `(…{name="soporteia-api"}) or (… by (pod){namespace="soporteia",container="api"})`. La primera mitad responde en Compose (cAdvisor) y la segunda en Kubernetes (kubelet), así que el mismo JSON sirve en los dos entornos. **En Compose, los paneles de pods muestran "solo en Kubernetes"**, porque esas series vienen de kube-state-metrics.

**Errores implícitos** (un 200 con contenido incorrecto): Prometheus no puede verlos. Los cubren los `checks` de k6, que validan el cuerpo de cada respuesta.

## Alertas

`monitoring/prometheus/rules/slo-alerts.yml` se carga en el Prometheus de Compose. Las reglas del SLO se evalúan sobre ventanas de 5 min:

| Alerta | Condición | Espera |
|---|---|---|
| `SoporteIAAvailabilityBelowSLO` | disponibilidad (no-5xx / total) < 99,5 % | 2 min |
| `SoporteIALatencyP95AboveSLO` | p95 > 500 ms | 2 min |
| `SoporteIA5xxRateAboveSLO` | 5xx > 0,5 % | 2 min |
| `SoporteIASyntheticAvailabilityBelowSLO` | sondas exitosas del blackbox en 5 min < 99,5 % | 1 min |
| `SoporteIAInstanceDown` | ninguna instancia raspable: `(sum(up) or vector(0)) == 0` | 1 min |

Las dos últimas cubren la caída total. Una app detenida no expone métricas, así que las tres primeras no se pueden evaluar. En la primera corrida de caos, `InstanceDown` (que entonces era `up == 0`) solo llegó a *pending* durante una caída de 62 s. Por eso se agregó la regla sobre la sonda externa, y `or vector(0)` cubre Kubernetes sin pods, donde el target desaparece en lugar de quedar en 0.

**Pruebas de las reglas** (`promtool test rules`): `monitoring/prometheus/tests/slo-alerts.test.yml` reproduce con series sintéticas la caída de 75 s, el target que desaparece, el tráfico sano y un 2 % de 5xx con p95 lento.

```bash
docker run --rm -v "$PWD/monitoring/prometheus:/p" -w /p/tests --entrypoint promtool \
  prom/prometheus:v3.5.0 test rules slo-alerts.test.yml
```

`tests/test_monitoring_config.py`, que corre en el CI con pytest, comprueba que el ConfigMap y la PrometheusRule coinciden con sus fuentes, que el dashboard usa el datasource provisionado y que el Compose imita los límites del Deployment.

## Kubernetes (kube-prometheus-stack)

Los manifiestos de `monitoring/k8s/` coinciden con el chart `k8s/chart`: namespace `soporteia`, etiqueta `app: soporteia-api`, puerto `http`.

```bash
monitoring/k8s/render-manifests.sh     # regenera ConfigMap y PrometheusRule desde las fuentes de Compose
kubectl apply -f monitoring/k8s/
```

- `servicemonitor.yaml` raspa `/metrics` cada 15 s. El job resultante se llama `soporteia-api`, igual que en Compose.
- `prometheusrule.yaml` contiene las mismas reglas que `slo-alerts.yml`.
- `dashboard-configmap.yaml` está en el namespace `monitoring` con la etiqueta `grafana_dashboard: "1"`, que es la que busca el sidecar de Grafana.
- Suponen un release de Helm llamado `kube-prometheus-stack` (etiqueta `release`). Si el release tiene otro nombre, hay que ajustar la etiqueta.
- **Pendiente**: aplicarlos en el clúster de staging cuando se instale kube-prometheus-stack.

## Prueba de carga con k6

```bash
k6 run k6/load-test.js                                   # ~8,5 min contra http://localhost:8080
k6 run -e BASE_URL=http://otro-host:8080 k6/load-test.js
k6 run -e SMOKE=1 k6/load-test.js                        # humo de 30 s
```

- **Mezcla**:
  - listar tiendas;
  - ver pedidos `1001`–`1020` de `tienda-demo` y `tienda-moda`;
  - `POST /api/v1/chat` con estado de pedido, FAQ (envío) y escalamiento;
  - continuar la conversación y leer su historial;
  - listar conversaciones;
  - `/health`;
  - **4xx intencionales**: pedido inexistente (404) y payload inválido (422), con la etiqueta `expected=4xx` y fuera de `http_req_failed`.
- **Checks de contenido**: código del pedido en la respuesta, intención detectada, conversación escalada, número de mensajes del historial, etc.
- **Etapas**: smoke 30 s → rampa 1 min a 20 VU → carga sostenida 4 min → pico 30 s + 1 min a 150 VU → bajada 1 min 30 s.
- **Thresholds (SLO)**: `http_req_failed < 0.5 %`, `p(95) < 500 ms`, `checks > 99 %`.
- **Resultados**: se guardan en `k6/results/summary-<corrida>-<fecha>.{json,txt}`, o en `RESULTS_DIR` si se define. El resumen en texto usa la librería `k6-summary` de jslib.k6.io, así que la primera corrida necesita red.

### Caos controlado (incidente del post-mortem)

La app no tiene ningún camino que devuelva 5xx, y a propósito no se agregó un endpoint de fallo. `k6/chaos.sh` actúa sobre el contenedor y anota la hora de cada paso en `k6/results/chaos-timeline-*.md`:

1. `docker stop soporteia-api` en +150 s; `docker start` 60 s después.
2. `docker update --cpus 0.1` en +360 s, durante el pico, para saturar la CPU. A los 60 s se restaura `0.5`.

```bash
k6/chaos.sh & k6 run -e RUN_NAME=caos k6/load-test.js; wait
```

En Kubernetes, el equivalente de la caída es `kubectl -n soporteia delete pod -l app=soporteia-api`.

## Resultados del 5 de diciembre de 2026

Las dos corridas usaron el stack de Compose en una Mac con Docker Desktop. La API tenía el límite de 0,5 CPU / 256 MiB.

### Corrida limpia (17:43–17:52) — SLO cumplido

| Indicador | Resultado | SLO |
|---|---|---|
| Solicitudes | 45 041 (88 req/s de promedio, ~280 req/s en el pico de 150 VU) | — |
| `http_req_failed` | **0,00 %** (3 de 45 041) | < 0,5 % ✓ |
| p95 (k6 / Prometheus) | **26 ms / 19 ms** | < 500 ms ✓ |
| Checks de contenido | **99,99 %** | > 99 % ✓ |
| CPU en el pico | ~70 % del límite | — |

Resumen: [`k6/results/summary-limpia-*.txt`](../k6/results/) · Captura: [03](evidencias/03-dashboard-carga-limpia.png) · [13](evidencias/13-k6-limpia.png)

**Hallazgos** (los encontró el monitoreo y no se corrigieron en esta entrega):

1. **5xx reales por una condición de carrera** (*corregido después*, ver abajo). Las 3 fallas son `500` en `GET /api/v1/conversations` con `RuntimeError: dictionary changed size during iteration`. Los endpoints síncronos corren en un *threadpool*, y `ConversationRepository.list` (`app/models/repositories.py`) recorre `conversations.values()` mientras `POST /chat` inserta en el mismo diccionario desde otro hilo. Aparecen en el panel *Errores 5xx por segundo por ruta*. Siguen dentro del SLO, pero crecen con la concurrencia: en la corrida con caos fueron 12. **Corrección**: las lecturas copian los valores bajo el mismo lock que usan las escrituras (`InMemoryDatabase.snapshot`). `tests/test_repositories.py` reproduce la carrera de forma determinista.
2. **La memoria crece sin límite.** Las conversaciones se guardan en memoria. El working set pasó de 17 % a 30 % del límite en 9 min, y la predicción a 1 h (`predict_linear`) cruza el 100 %, es decir, terminaría en un OOM kill. Es el típico caso de saturación que se ve venir antes de que ocurra.

### Corrida con caos (17:53–18:02) — incidente simulado

| Hora (Bogotá) | Evento | Qué mostró el monitoreo |
|---|---|---|
| 17:53:18 | Arranca k6 (20 VU sostenidos) y `chaos.sh` | todo en verde |
| **17:55:48** | `docker stop soporteia-api`: **inicio de la caída** | `up` y `probe_success` caen a 0; el tráfico de la app desaparece (hueco en las gráficas); k6 recibe *connection refused* |
| 17:56:03 | `SoporteIAInstanceDown` pasa a **pending** | [captura 12](evidencias/12-prometheus-alerta-caida.png) |
| **17:56:48** | `docker start soporteia-api` | — |
| **17:56:50** | **API recuperada** (`/health` = 200), unos 62 s de caída | la alerta vuelve a inactiva sin llegar a *firing* (`for: 1m`) |
| 17:56:50 → | Estado perdido: la base en memoria se volvió a sembrar con otros UUID | los **404 suben** (k6 usa los ID que leyó al inicio); los checks de pedido caen al 10 % |
| **17:59:18** | `docker update --cpus 0.1`, durante el pico de 150 VU: **saturación** | CPU > 100 % del nuevo límite, in-flight ~140, **p95 2–3 s, p99 hasta ~9 s**, ~100 % de solicitudes > 500 ms, 12 errores 500 por la carrera |
| **18:00:18** | `docker update --cpus 0.5`: límite restaurado | la latencia vuelve a ms en menos de 1 min |
| 18:01:49 | Termina k6: **thresholds incumplidos** (esperado) | — |

| Indicador (rango 17:52:45–18:02:30) | Resultado |
|---|---|
| `http_req_failed` (k6) | **23,09 %**: caída + 404 por pérdida de estado + timeouts |
| p95 (k6) | **2,09 s** |
| Checks de contenido | **78,88 %** |
| Disponibilidad según métricas de la app | 99,96 % |
| Disponibilidad sintética (blackbox) | **89,19 %** |
| 5xx | 0,036 % (error budget restante 92,9 %) |

**Lección para el post-mortem.** La disponibilidad calculada con las métricas de la propia app (99,96 %) **no vio la caída**: una app detenida no reporta nada. La caída solo aparece en `up`, en la sonda externa (89,19 %) y en k6. Por eso el dashboard incluye la disponibilidad sintética y la regla `SoporteIAInstanceDown`. Además, un 404 "de cliente" puede ser en realidad un síntoma del servidor (pérdida de estado al reiniciar), y por eso se muestran aparte.

Archivos: [`k6/results/chaos-timeline-2026-12-05T17-53-18.md`](../k6/results/chaos-timeline-2026-12-05T17-53-18.md) · `k6/results/summary-caos-*.{txt,json}`

## Evidencias

| # | Evidencia |
|---|---|
| [03](evidencias/03-dashboard-carga-limpia.png) | Dashboard completo bajo la carga limpia |
| [04](evidencias/04-dashboard-caos.png) | Dashboard completo durante el incidente |
| [05](evidencias/05-fila-resumen-slo-caos.png) | Fila Resumen SLO (disponibilidad de la app vs. sintética, p95 en rojo) |
| [06](evidencias/06-fila-trafico-caos.png) | Fila Tráfico (hueco de la caída) |
| [07](evidencias/07-fila-latencia-caos.png) | Fila Latencia (p50/p95/p99, exitosas vs. fallidas, heatmap) |
| [08](evidencias/08-fila-errores-caos.png) | Fila Errores (5xx de la carrera, 404 tras el reinicio, % > 500 ms) |
| [09](evidencias/09-fila-saturacion-caos.png) | Fila Saturación (CPU, memoria y predicción, in-flight, p99 1 m) |
| [10](evidencias/10-fila-infraestructura-caos.png) | Fila Infraestructura (`up` y sonda en 0 durante la caída) |
| [11](evidencias/11-prometheus-targets.png) | Targets de Prometheus en UP |
| [12](evidencias/12-prometheus-alerta-caida.png) | Alerta `SoporteIAInstanceDown` en *pending* durante la caída |
| [13](evidencias/13-k6-limpia.png) | Salida de k6, corrida limpia (thresholds ✓) |
| [14](evidencias/14-k6-caos.png) | Salida de k6, corrida con caos (thresholds ✗) |
