# U3 · Observabilidad de SoporteIA: métricas, logs, alertas y caos

El monitoreo se diseñó alrededor de las **cuatro señales doradas** del libro de SRE de Google ([cap. 6, *Monitoring Distributed Systems*](https://sre.google/sre-book/monitoring-distributed-systems/)): latencia, tráfico, errores y saturación. La fila principal del dashboard muestra **síntomas**, es decir, qué se rompió frente a los SLO. Las filas de saturación, infraestructura y logs sirven de apoyo para buscar la **causa**.

Cubre dos de los tres pilares de la observabilidad (métricas con Prometheus y logs con Loki; las trazas quedan fuera del alcance), las alertas de los SLO con *burn rate* multiventana y notificación por correo, la prueba de carga con k6 y experimentos de chaos engineering con Pumba.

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
| Alertmanager | http://localhost:9093 | agrupa las alertas y las envía por correo |
| Mailpit | http://localhost:8025 | buzón SMTP local: aquí llegan los correos de las alertas (no sale nada a Internet) |
| Loki | http://localhost:3100 | almacena los logs de la API (72 h) |
| Grafana Alloy | http://localhost:12345 | recolector (sucesor de Promtail): lee los logs del contenedor y los envía a Loki |

Para apagarlo: `docker compose -f monitoring/docker-compose.yml down`. Agregar `-v` borra también los datos de Prometheus y Grafana.

Todo está versionado. El datasource y el dashboard se cargan por *provisioning* desde `monitoring/grafana/`, así que otra persona que clone el repo ve exactamente el mismo dashboard.

```
monitoring/
├── docker-compose.yml
├── prometheus/prometheus.yml           # jobs: soporteia-api, cadvisor, blackbox, alertmanager
├── prometheus/rules/slo-alerts.yml     # alertas de los SLO
├── prometheus/rules/slo-burn-rate.yml  # recording rules y alertas de burn rate
├── prometheus/tests/                   # pruebas unitarias de las reglas (promtool)
├── alertmanager/alertmanager.yml       # ruta de correo hacia Mailpit
├── loki/loki.yml · alloy/config.alloy  # logs
├── blackbox/blackbox.yml
├── grafana/provisioning/{datasources,dashboards}/   # Prometheus y Loki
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
| `soporteia_build_info` | gauge (siempre 1) | `version` | versión desplegada por pod (despliegue y rollback) |
| `soporteia_agent_intents_total` | counter | `intent`, `version` | calidad del agente: distribución de intenciones |
| `soporteia_agent_escalations_total` | counter | `version` | calidad del agente: respuestas que escalaron a una persona |

- `handler` es la **plantilla** de la ruta (`/api/v1/orders/{order_id}`), nunca el ID real, para acotar la cardinalidad.
  - Las rutas inexistentes se agrupan como `unmatched`.
  - Las páginas de documentación (`/docs`, `/openapi.json`) usan su ruta literal.
- Un cliente que cierra la conexión antes de la respuesta se registra con `status="499"`, no como 5xx.
- La etiqueta `status` en el histograma permite separar la latencia de las solicitudes exitosas de la de las fallidas.
- Cada solicitud también deja una **línea de log JSON** en stdout (`app/core/access_log.py`) con `handler`, `method`, `status`, `duration_ms` y `level` (`error` para 5xx, `warning` para 4xx). No se registran cuerpos ni query strings (los mensajes del chat pueden traer datos personales), y los `/health` exitosos se omiten para no llenar el log de sondas.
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
| Resumen SLO | Instancias arriba | `sum(up{job="soporteia-api"}) or vector(0)` | disponibilidad |
| Error budget | Burn rate rápido (1 h y 5 min) | `slo:error_ratio:rate1h / 0.005`, `slo:error_ratio:rate5m / 0.005` | errores · página si ambas > 14,4x |
| Error budget | Burn rate lento (6 h y 30 min) | `slo:error_ratio:rate6h / 0.005`, `slo:error_ratio:rate30m / 0.005` | errores · ticket si ambas > 6x |
| Error budget | Alertas (firing / pending) | `ALERTS{alertstate=~"firing\|pending"}` | qué está avisando ahora |
| Tráfico | RPS negocio vs. /health | `sum(rate(http_requests_total{API}[$__rate_interval]))` y lo mismo con `handler="/health"` | tráfico |
| Tráfico | RPS por ruta y método | `sum by (method, handler)(rate(http_requests_total{API}[...]))` | tráfico |
| Latencia | p50 / p95 / p99 + sonda externa | `histogram_quantile(0.5 / 0.95 / 0.99, ...)`; `max(probe_duration_seconds{job="blackbox"})` | latencia (la sonda incluye la red) |
| Latencia | p95 exitosas vs. fallidas | lo mismo con `status=~"[23].."`, `"4.."` y `"5.."` | latencia de errores aparte |
| Latencia | Heatmap | `sum by (le)(increase(http_request_duration_seconds_bucket{API}[...]))` | latencia |
| Errores | 5xx (%) vs. 0,5 % | `sum(rate(...{status=~"5.."})) / sum(rate(...))` | errores explícitos |
| Errores | 5xx/s por ruta | `sum by (method, handler)(rate(...{status=~"5.."}[...]))` | errores |
| Errores | 4xx por código | `sum by (status)(rate(...{status=~"4.."}[...]))` | errores del cliente (no afectan el SLO) |
| Errores | Solicitudes > 500 ms | `1 - sum(rate(..._bucket{API,le="0.5"})) / sum(rate(..._count{API}))` | errores por política |
| Saturación | CPU % del límite | `rate(container_cpu_usage_seconds_total) / límite`; límite = `container_spec_cpu_quota / container_spec_cpu_period` (Compose) o `kube_pod_container_resource_limits{resource="cpu"}` (Kubernetes) | saturación |
| Saturación | Memoria % del límite (+ predicción) | `container_memory_working_set_bytes / límite` (mismo criterio); `clamp(predict_linear(...[15m], 3600), 0, 2)` | saturación |
| Saturación | In-flight | `sum(http_requests_in_progress{job="soporteia-api"})` | saturación |
| Saturación | p99 en 1 min | `histogram_quantile(0.99, ...[1m])` | señal temprana de saturación |
| Infraestructura | Instancias y sonda | `up`, `probe_success` | disponibilidad |
| Infraestructura | Estado de los pods | `kube_pod_status_phase`, `kube_deployment_status_replicas_available` | solo Kubernetes |
| Infraestructura | Reinicios | `increase(kube_pod_container_status_restarts_total[1h])` | solo Kubernetes |
| Logs | Líneas por nivel | LogQL `sum by (level)(count_over_time({job="soporteia-api"}[$__auto]))` | causa (apoyo) |
| Logs | Últimos errores y advertencias | LogQL `{job="soporteia-api", level=~"warning\|error"} \| json` | causa (apoyo) |
| Calidad del agente | Versión desplegada | `sum by (version)(soporteia_build_info)` | qué versión atiende (pods por versión) |
| Calidad del agente | Distribución de intenciones (%) | `sum by (version, intent)(rate(soporteia_agent_intents_total[...])) / ignoring(intent) group_left sum by (version)(rate(...))` | calidad · un cambio tras un despliegue es una regresión aunque todo sea 200 |
| Calidad del agente | `unknown` (%) por versión | `rate(...{intent="unknown"}) / rate(...)` por versión | calidad · mensajes que el agente no entendió |
| Calidad del agente | Escalamientos (%) por versión | `rate(soporteia_agent_escalations_total) / rate(soporteia_agent_intents_total)` | calidad · escalamientos perdidos |

Las consultas de contenedor tienen la forma `(…{name="soporteia-api"}) or (… by (pod){namespace="soporteia",container="api"})`. La primera mitad responde en Compose (cAdvisor) y la segunda en Kubernetes (kubelet), así que el mismo JSON sirve en los dos entornos. En Kubernetes el límite viene de kube-state-metrics, porque kube-prometheus-stack descarta `container_spec_*` del kubelet (se descubrió al validar en kind). **En Compose, los paneles de pods muestran "solo en Kubernetes"**, porque esas series vienen de kube-state-metrics.

**Errores implícitos** (un 200 con contenido incorrecto): las señales doradas no pueden verlos. Los cubren los `checks` de k6, que validan el cuerpo de cada respuesta, y la fila **Calidad del agente**, que compara por versión la distribución de intenciones, el % de `unknown` y el % de escalamiento. Esa fila no tiene alertas: sin la respuesta correcta (*ground truth*) en producción, solo muestra cambios de distribución que una persona debe interpretar. La anotación *Despliegue / rollback* (solo en Kubernetes) marca en todos los paneles cuándo cambió el Deployment.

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

### Burn rate multiventana del error budget

Con un SLO de 99,5 % el presupuesto de error es 0,5 %. Una alerta por umbral fijo (“5xx > 0,5 % en 5 min”) despierta a alguien por un pico de un minuto, y una ventana larga avisa tarde. Por eso `slo-burn-rate.yml` sigue el [SRE Workbook, cap. 5](https://sre.google/workbook/alerting-on-slos/): mide **qué tan rápido se gasta el presupuesto** (burn rate: 1x lo agota justo en 30 días) y exige que una ventana larga y una corta lo confirmen a la vez.

| Alerta | Condición | Severidad | Significa |
|---|---|---|---|
| `SoporteIAErrorBudgetBurnFast` | burn rate > 14,4x en 1 h **y** en 5 min (2 min) | critical (página) | se va el 2 % del presupuesto mensual en 1 h |
| `SoporteIAErrorBudgetBurnSlow` | burn rate > 6x en 6 h **y** en 30 min (15 min) | warning (ticket) | se va el 5 % en 6 h |

- Hay dos SLI de error, precalculados con *recording rules* (`slo:error_ratio:rate{5m,30m,1h,6h}`): los **5xx de la app** (`sli="http_5xx"`) y las **sondas fallidas del blackbox** (`sli="probe"`), que sí ven las caídas totales.
- La ventana corta hace que la alerta se apague apenas paran los errores, aunque la ventana larga siga alta.

### Notificación por correo (Alertmanager + Mailpit)

Prometheus envía las alertas a Alertmanager, que las agrupa por nombre y las manda por correo a `sre@soporteia.local`, igual que el canal de notificación de Cloud Monitoring de la clase 5. El correo llega a **Mailpit** (http://localhost:8025), un buzón SMTP local sin credenciales ni salida a Internet. Las `critical` esperan solo 5 s antes del primer aviso, se envía también el correo de *resolved*, y `SoporteIAInstanceDown` inhibe las `warning` (si no hay instancia, sobran los avisos de latencia).

### Pruebas de las reglas

`promtool test rules` prueba las reglas con series sintéticas:

- `slo-alerts.test.yml`: caída de 75 s, target que desaparece, tráfico sano, 2 % de 5xx con p95 lento.
- `burn-rate.test.yml`: 10 % de 5xx durante 1 h (rápido), 4 % durante 7 h (solo lento), caída de 10 min vista por la sonda, y la alerta que se apaga cuando paran los errores.

```bash
for t in slo-alerts burn-rate; do
  docker run --rm -v "$PWD/monitoring/prometheus:/p" -w /p/tests --entrypoint promtool \
    prom/prometheus:v3.5.0 test rules $t.test.yml
done
```

`tests/test_monitoring_config.py`, que corre en el CI con pytest, comprueba que el ConfigMap y la PrometheusRule coinciden con sus fuentes, que el dashboard usa los datasources provisionados (Prometheus y Loki), que toda alerta tiene severidad y descripción, y que el Compose imita los límites del Deployment.

## Logs (Loki + Grafana Alloy)

Los logs son el segundo pilar: las métricas dicen *qué* se rompió y cuándo; el log dice *cuál* solicitud. Alloy lee el stdout del contenedor `soporteia-api` por el socket de Docker, convierte solo `level` en etiqueta (pocos valores, para no disparar la cardinalidad de Loki) y deja `handler`, `status` y `duration_ms` dentro de la línea, filtrables con `| json`. Ejemplos en Grafana → Explore → Loki:

```logql
{job="soporteia-api", level="error"} | json
{job="soporteia-api"} | json | status >= 400 | line_format "{{.status}} {{.handler}} {{.duration_ms}} ms"
sum by (handler) (count_over_time({job="soporteia-api"} | json | status = 404 [5m]))
```

En Kubernetes los paneles de logs quedan "sin datos" mientras no se instale Loki (por ejemplo, el chart `grafana/loki` con Alloy).

## Kubernetes (kube-prometheus-stack)

Los manifiestos de `monitoring/k8s/` coinciden con el chart `k8s/chart`: namespace `soporteia`, etiqueta `app: soporteia-api`, puerto `http`.

```bash
monitoring/k8s/render-manifests.sh     # regenera ConfigMap y PrometheusRule desde las fuentes de Compose
kubectl apply -f monitoring/k8s/
```

- `servicemonitor.yaml` raspa `/metrics` cada 15 s. El job resultante se llama `soporteia-api`, igual que en Compose.
- `prometheusrule.yaml` contiene las mismas reglas que `monitoring/prometheus/rules/*.yml` (SLO y burn rate).
- `dashboard-configmap.yaml` está en el namespace `monitoring` con la etiqueta `grafana_dashboard: "1"`, que es la que busca el sidecar de Grafana.
- Suponen un release de Helm llamado `kube-prometheus-stack` (etiqueta `release`). Si el release tiene otro nombre, hay que ajustar la etiqueta.
- **Pendiente en staging (DigitalOcean)**: aplicarlos cuando se instale kube-prometheus-stack en ese clúster.

### Validación local en kind

`monitoring/k8s/kind/up.sh` reproduce todo en un clúster kind desechable (`soporteia`):

1. instala kube-prometheus-stack con `monitoring/k8s/kind/kube-prometheus-stack-values.yaml` (Grafana `admin`/`admin` de laboratorio, sin Alertmanager ni componentes del plano de control que kind no expone);
2. construye la imagen, la carga en kind y despliega `k8s/deployment.yaml` + `k8s/service.yaml` en el namespace `soporteia`;
3. aplica el ServiceMonitor, la PrometheusRule y el ConfigMap del dashboard.

```bash
monitoring/k8s/kind/up.sh
kubectl -n monitoring port-forward svc/kube-prometheus-stack-grafana 3001:80   # http://localhost:3001
kubectl -n soporteia port-forward svc/soporteia-api 8090:80                     # API para k6
kind delete cluster --name soporteia                                            # al terminar
```

k6 puede correr dentro del clúster contra el Service con `monitoring/k8s/kind/k6-job.yaml` (un port-forward se corta cuando muere el pod).

**Resultado (19:14–19:21)** ([detalle](../k6/results/k8s-chaos-2026-12-05T19-14-57.md)):

- El ServiceMonitor descubre la API como `job="soporteia-api"`, con `namespace` y `pod` (captura [28](evidencias/28-k8s-prometheus-target-servicemonitor.png)).
- Las 15 reglas de la PrometheusRule están cargadas ([29](evidencias/29-k8s-prometheusrule-cargada.png)).
- El sidecar de Grafana carga el dashboard desde el ConfigMap, y ahora sí hay datos en los paneles de **estado de los pods** y réplicas ([26](evidencias/26-k8s-dashboard-kind.png), [27](evidencias/27-k8s-saturacion-y-pods.png)).
- Caos de Kubernetes:
  - `kubectl delete pod` a las 19:16:27: el ReplicaSet crea otro pod en segundos (self-healing). En la serie de CPU por pod se ve el recambio de pods.
  - `kubectl scale --replicas=0` durante 75 s (19:17:27–19:18:42): `up` baja a 0 gracias a `or vector(0)`, aunque el target desaparece; el estado de los pods y las réplicas caen a 0, y `SoporteIAInstanceDown` pasa a *pending*.
- k6 (Job dentro del clúster): 4 422 solicitudes, p95 4,5 ms, 0 respuestas 5xx; `http_req_failed` 16,66 %, por la caída y los 404 de un pod nuevo sin el estado anterior.
- En kind quedan "sin datos" la disponibilidad sintética (no hay blackbox) y los logs (no hay Loki).

Usa los manifiestos planos de `k8s/` y no el chart de CD (`k8s/chart`), porque el chart exige una imagen de registro con digest `sha256` (buena práctica en staging) que no existe en kind sin un registro local. Las etiquetas, el nombre del contenedor (`api`) y el puerto (`http`) son los mismos.

## Prueba de carga con k6

```bash
k6 run k6/load-test.js                                   # ~8,5 min contra http://localhost:8080
k6 run -e BASE_URL=http://otro-host:8080 k6/load-test.js
k6 run -e SMOKE=1 k6/load-test.js                        # humo de 30 s
k6 run -e PROFILE=steady k6/load-test.js                 # carga constante de 20 VU durante 13 min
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

### Experimentos de chaos engineering con Pumba

`k6/chaos-experiments.sh` aplica el método de la clase (estado estable → hipótesis → inyección → observación → recuperación) con [Pumba](https://github.com/alexei-led/pumba) mientras k6 mantiene una carga constante. Para cada experimento escribe la hipótesis y la hora en `k6/results/chaos-experiments-*.md`, consulta Prometheus para registrar lo observado y marca la ventana en el dashboard como anotación `caos`. Entre experimentos deja 90 s de estado estable.

```bash
k6/chaos-experiments.sh & k6 run -e PROFILE=steady -e RUN_NAME=experimentos k6/load-test.js; wait
```

| # | Falla inyectada | Hipótesis |
|---|---|---|
| E1 | `pumba netem delay` 300 ms ± 50 ms, 90 s | el cliente (k6 y la sonda) ve > 500 ms, pero el p95 de la app no cambia y no hay 5xx: la latencia de red solo se ve desde fuera |
| E2 | `pumba netem loss` 15 %, 90 s | las retransmisiones TCP suben la cola de latencia del cliente sin 5xx en la app |
| E3 | `pumba pause` 30 s | Prometheus no puede raspar y la sonda falla; al reanudar, las solicitudes retenidas aparecen con ~30 s de latencia; `InstanceDown` (`for: 1m`) no dispara |
| E4 | crash del proceso (SIGKILL) | `restart: unless-stopped` levanta la API en segundos; se pierde el estado en memoria |
| E5 | límite de CPU a 0,05, 90 s | el p99 de 1 min y la CPU % del límite suben primero; el p95 supera 500 ms y dispara la alerta de latencia sin 5xx |

> **Hallazgo al preparar E4.** `pumba kill` y `docker kill` cuentan como una detención *manual*, y Docker **no** aplica la política de reinicio: la API se queda abajo. Un crash real (por ejemplo, el OOM killer) sí la activa. Por eso E4 mata el proceso desde el espacio de PID del host de la VM de Docker, como lo haría el kernel. En Kubernetes, el kubelet reinicia el contenedor en ambos casos.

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

**Hallazgos** que encontró el monitoreo:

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

### Experimentos de caos con Pumba (18:47–19:03) — después de la corrección de la carrera

Carga constante de 20 VU durante 13 min (`PROFILE=steady`) con los cinco experimentos. Valores medidos en Prometheus en la ventana de cada experimento ([informe](../k6/results/chaos-experiments-2026-12-05T18-47-45.md)):

| # | Inicio | Sonda: latencia máx · éxito | p95 / p99 de la app | `up` mín | 5xx | ¿Hipótesis? |
|---|---|---|---|---|---|---|
| E1 retardo de red | 18:48:45 | **0,70 s** · 100 % | **10 ms / 10 ms** | 1 | 0 | ✓ el cliente ve > 500 ms y la app no se entera |
| E2 pérdida de paquetes | 18:52:00 | **1,02 s** · 100 % | 10 ms / 16 ms | 1 | 0 | ✓ sube la cola del cliente, sin 5xx |
| E3 pause 30 s | 18:55:12 | 3,01 s · **25 %** | 10 ms / 27 ms | **0** | 0 | ✓ en parte: `up` = 0 y la sonda falla; las solicitudes retenidas tardan hasta **30,07 s** en k6 (máximo), pero son pocas y apenas mueven el p99 de la app |
| E4 crash | 18:57:24 | 0,02 s · 83 % | 10 ms / 10 ms | 1 | 0 | ✓ Docker la reinició sola (`RestartCount` 1 → 2) en ~2 s; después los **404 suben** (estado en memoria perdido) |
| E5 CPU 0,05 | 18:59:25 | 0,78 s · 100 % | **1,54 s / 2,93 s** | 1 | 0 | ✓ CPU al 125 % del nuevo límite, p99 de 1 min hasta ~4 s, 36 % de solicitudes > 500 ms; la alerta de latencia disparó a las **19:04** (p95 en 5 min: 997 ms) |

**Alertas y correos** (Mailpit, [captura 23](evidencias/23-mailpit-correos-alertas.png)):

- `SoporteIASyntheticAvailabilityBelowSLO` disparó a las 18:56:38, con E3 y E4, y se resolvió a las 19:02:38.
- `SoporteIALatencyP95AboveSLO` disparó a las 19:04 por E5.
- `SoporteIAInstanceDown` quedó en *pending*: ninguna caída duró 1 min.
- El burn rate de la sonda en 5 min llegó a **23x** (> 14,4x), pero en 1 h no pasó de ~5x, así que **no hubo página**. Es justo el comportamiento buscado: un evento corto gasta presupuesto, pero no amerita despertar a nadie.

**k6**: 24 227 solicitudes, `http_req_failed` 5,26 %, p95 344 ms, checks 95,27 % ([captura 25](evidencias/25-k6-experimentos.png)). **Ningún 5xx** en toda la corrida: la carrera de `GET /conversations` ya no aparece (en la corrida con caos anterior hubo 12).

**Lecciones**

1. **Medir también desde fuera.** La latencia de red (E1, E2) es invisible para el histograma de la app: solo la ven la sonda y k6. El panel de latencia muestra las dos.
2. **Un 404 puede ser un síntoma del servidor.** Después del crash (E4), los pedidos cambian de ID al volver a sembrar la base en memoria, y los "errores del cliente" suben. Hace falta persistencia (fuera del alcance del prototipo).
3. **La saturación se ve antes en el p99 de 1 min y en la CPU % del límite** que en el p95 de 5 min. La alerta llegó unos 3 min después de empezar el experimento.
4. **`pumba kill` no prueba el auto-reinicio de Docker** (ver el hallazgo de E4).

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
| [15](evidencias/15-dashboard-experimentos-caos.png) | Dashboard completo durante los 5 experimentos con Pumba (franjas `caos` anotadas) |
| [16](evidencias/16-fila-resumen-y-burn-rate-experimentos.png) | Resumen SLO, burn rate rápido y lento, y línea de tiempo de las alertas |
| [17](evidencias/17-fila-trafico-experimentos.png) | Tráfico (huecos de E3 y E4) |
| [18](evidencias/18-fila-latencia-experimentos.png) | Latencia: la sonda externa sube con E1, E2 y E3; los percentiles de la app solo con E5 |
| [19](evidencias/19-fila-errores-experimentos.png) | Errores: 0 5xx, 404 tras el crash, % > 500 ms con E5 |
| [20](evidencias/20-fila-saturacion-experimentos.png) | Saturación con E5 (CPU, in-flight, p99 1 m) |
| [21](evidencias/21-fila-infraestructura-experimentos.png) | `up` y sonda en 0 con E3 y E4 |
| [22](evidencias/22-fila-logs-experimentos.png) | Logs en Loki: salto de warnings (404) después del crash |
| [23](evidencias/23-mailpit-correos-alertas.png) | Correos de las alertas en Mailpit |
| [24](evidencias/24-mailpit-correo-alerta-firing.png) | Correo de la alerta de latencia (FIRING) |
| [25](evidencias/25-k6-experimentos.png) | Salida de k6 durante los experimentos |
| [26](evidencias/26-k8s-dashboard-kind.png) | El mismo dashboard en kind con kube-prometheus-stack (borrado de pod y escalado a 0) |
| [27](evidencias/27-k8s-saturacion-y-pods.png) | CPU y memoria por pod y estado de los pods en Kubernetes |
| [28](evidencias/28-k8s-prometheus-target-servicemonitor.png) | Target del ServiceMonitor en UP |
| [29](evidencias/29-k8s-prometheusrule-cargada.png) | Reglas de SLO y burn rate cargadas desde la PrometheusRule |
