# Observabilidad SoporteIA Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Instrumentar la API con métricas de las cuatro señales doradas, levantar Prometheus + Grafana versionados con un comando, y producir evidencia con k6 + un incidente de caos.

**Architecture:** Middleware ASGI propio con `prometheus_client` expone `/metrics`. `monitoring/docker-compose.yml` levanta API (limitada a 0,5 CPU / 256 MiB), Prometheus, Grafana (provisioning desde archivos), cAdvisor y blackbox exporter. El mismo JSON de dashboard se empaqueta como ConfigMap para kube-prometheus-stack.

**Tech Stack:** FastAPI, prometheus_client, Prometheus, Grafana, cAdvisor, blackbox_exporter, k6, Docker Compose, kubectl.

**Spec:** `docs/superpowers/specs/2026-12-05-observability-design.md`

## Global Constraints
- CI: `ruff check .` + `ruff format --check .` limpios; `pytest --cov=app --cov-fail-under=90`.
- `tests/test_openapi.py`: toda ruta del schema necesita summary y descripción → `/metrics` con `include_in_schema=False`.
- Sin variables de entorno en la app; configuración en `app/core/config.py`.
- Versiones fijadas en `requirements.txt`; `pip-audit -r requirements.txt` debe pasar.
- No tocar Jenkinsfile, `k8s/`, ni `.github/workflows/` (salvo lo mínimo).
- Sin endpoints de fallo en el código de producción.
- Commits pequeños en inglés, con trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Docs en español con tildes.

## Review Focus
- Ruta inexistente (404 de Starlette): `handler="unmatched"`, no la URL cruda (cardinalidad) → test en Task 1.
- IDs distintos en la misma ruta (`/api/v1/orders/a`, `/b`) producen una sola serie con la plantilla → test en Task 1.
- Excepción no manejada en un handler: el middleware registra `status="500"` y decrementa in-flight antes de propagar → test en Task 1.
- Raspar `/metrics` no se cuenta a sí mismo → test en Task 1.
- Dashboard JSON inválido o con datasource uid distinto al provisionado → verificación en Task 2 (Grafana API `/api/search` lo lista y paneles con datos).

---

### Task 1: Métricas en la app

**Files:**
- Create: `app/core/metrics.py`
- Modify: `app/main.py`, `app/core/config.py`, `requirements.txt`
- Test: `tests/test_metrics.py`

**Interfaces:**
- Produces: `PrometheusMiddleware(app: ASGIApp)` (ASGI puro), `metrics_endpoint(request) -> Response` montado en `GET /metrics` (`include_in_schema=False`); series `http_requests_total`, `http_request_duration_seconds` (buckets `settings.latency_buckets = (0.01, 0.03, 0.1, 0.3, 0.5, 1, 3, 10)`), `http_requests_in_progress`; etiquetas `handler`, `method`, `status`.

- [ ] **Step 1: Write failing tests** in `tests/test_metrics.py`:
  - `test_metrics_endpoint_exposes_prometheus_text`: GET `/metrics` → 200, `content-type` empieza con `text/plain`.
  - `test_request_is_counted_with_route_template`: GET `/api/v1/orders/<id real>` y `/api/v1/orders/nope` → body de `/metrics` contiene `handler="/api/v1/orders/{order_id}"` con `status="200"` y `status="404"`, y no contiene el id real.
  - `test_latency_histogram_has_status_and_slo_bucket`: contiene `http_request_duration_seconds_bucket{` con `le="0.5"` y `status="200"`.
  - `test_unmatched_route_label`: GET `/no-existe` → `handler="unmatched"`; `/no-existe` no aparece.
  - `test_metrics_not_self_counted`: dos GET `/metrics` → no aparece `handler="/metrics"`.
  - `test_unhandled_exception_recorded_as_500`: app FastAPI mínima con el middleware y ruta que lanza `RuntimeError`; `TestClient(raise_server_exceptions=False)` → 500; contador con `status="500"` incrementado y gauge in-flight vuelve a 0.
  - Use `prometheus_client.REGISTRY.get_sample_value(...)` deltas (antes/después) where asserting counts, since the registry is global.
- [ ] **Step 2:** `pytest tests/test_metrics.py -v` → FAIL (módulo no existe).
- [ ] **Step 3:** Implement `app/core/metrics.py`: route template via iterating `app.routes` and `route.matches(scope)` → `Match.FULL` gives `route.path_format` (with prefix); skip `/metrics`; wrap `send` to capture status; `try/finally` for in-flight and observation; exception → status 500 then re-raise. Add `prometheus-client==<latest>` to `requirements.txt`; `latency_buckets` and `metrics_path="/metrics"` to `Settings`. Wire in `create_app()`.
- [ ] **Step 4:** `pytest -q --cov=app --cov-fail-under=90 && ruff check . && ruff format --check .` → all pass.
- [ ] **Step 5:** Commit `Expose Prometheus metrics for the golden signals`.

### Task 2: Stack Compose + dashboard + alertas

**Files:**
- Create: `monitoring/docker-compose.yml`, `monitoring/prometheus/prometheus.yml`, `monitoring/prometheus/rules/slo-alerts.yml`, `monitoring/blackbox/blackbox.yml`, `monitoring/grafana/provisioning/datasources/prometheus.yml`, `monitoring/grafana/provisioning/dashboards/dashboards.yml`, `monitoring/grafana/dashboards/soporteia-golden-signals.json`, `monitoring/grafana/grafana.ini` (o env en compose)

**Interfaces:**
- Consumes: Task 1 series.
- Produces: API en `localhost:8080`, Prometheus `:9090`, Grafana `:3000`, cAdvisor `:8081`, blackbox `:9115`; contenedor API nombrado `soporteia-api`; datasource uid `prometheus`; dashboard uid `soporteia-golden-signals`; job names `soporteia-api`, `cadvisor`, `blackbox`; alertas `SoporteIAAvailabilityBelowSLO`, `SoporteIALatencyP95AboveSLO`, `SoporteIA5xxRateAboveSLO`.

- [ ] **Step 1:** Compose: `api` builds `..` (Dockerfile), `container_name: soporteia-api`, `cpus: 0.5`, `mem_limit: 256m`; Prometheus scrape interval 5 s, `rule_files`; blackbox http_2xx probe on `http://api:8080/health`; Grafana with provisioning mounts, `GF_SECURITY_ADMIN_PASSWORD=admin`, anonymous Viewer.
- [ ] **Step 2:** Rules (`for: 2m`, ventana 5m): availability `< 0.995`, p95 `> 0.5`, 5xx ratio `> 0.005`, all on `handler=~"/api/v1/.*"`. Validate: `docker run --rm -v $PWD/monitoring/prometheus:/p --entrypoint promtool prom/prometheus check config /p/prometheus.yml` → SUCCESS.
- [ ] **Step 3:** Dashboard JSON with rows/panels from spec table; variable `env` (custom: `compose`, `k8s`) mapping to container selector via a hidden custom variable `cont` (`name=~".*soporteia-api.*"` / `container="api",namespace="soporteia"`); CPU % = `rate(container_cpu_usage_seconds_total{$cont}[1m]) / (container_spec_cpu_quota{$cont}/container_spec_cpu_period{$cont})`; mem % = `container_memory_working_set_bytes / container_spec_memory_limit_bytes`; `predict_linear` memoria 15 m; pods: `kube_pod_status_phase{namespace="soporteia"}`, `kube_pod_container_status_restarts_total`; up: `up{job=~"soporteia-api"}` + `probe_success`.
- [ ] **Step 4:** `docker compose -f monitoring/docker-compose.yml up -d --build`; verify `curl -s localhost:9090/api/v1/targets` all `health":"up"`; Grafana `/api/search?query=SoporteIA` (lab admin login) lists the dashboard; panels show data after a few curls.
- [ ] **Step 5:** Commit `Add Prometheus, Grafana and cAdvisor stack with golden signals dashboard` (rules may be a separate commit `Add SLO alert rules`).

### Task 3: Manifiestos Kubernetes

**Files:**
- Create: `monitoring/k8s/servicemonitor.yaml`, `monitoring/k8s/render-configmap.sh`, `monitoring/k8s/dashboard-configmap.yaml` (generado), `monitoring/k8s/prometheusrule.yaml`

**Interfaces:**
- Consumes: Service `soporteia-api` (ns `soporteia`, label `app: soporteia-api`, port `http`); dashboard JSON from Task 2.
- Produces: ServiceMonitor (label `release: kube-prometheus-stack`), ConfigMap con label `grafana_dashboard: "1"`, PrometheusRule con las mismas 3 reglas.

- [ ] **Step 1:** Write manifests; script uses `kubectl create configmap ... --from-file --dry-run=client -o yaml` + label.
- [ ] **Step 2:** `kubectl apply --dry-run=client -f monitoring/k8s/` (ServiceMonitor/PrometheusRule CRDs may be unknown → validate YAML with `kubectl create --dry-run=client --validate=false`); rerun script and `git diff --exit-code` on the generated file.
- [ ] **Step 3:** Commit `Add Kubernetes ServiceMonitor, rules and dashboard ConfigMap`.

### Task 4: k6 + caos

**Files:**
- Create: `k6/load-test.js`, `k6/chaos.sh`, `k6/results/.gitkeep`

**Interfaces:**
- Consumes: API at `BASE_URL` (default `http://localhost:8080`); container `soporteia-api`.
- Produces: `k6/results/summary-<run>.json` via `handleSummary`; `k6/results/chaos-timeline-<ts>.log` with ISO timestamps (America/Bogota) per step.

- [ ] **Step 1:** `load-test.js`: `setup()` lists `/api/v1/stores/{store}/orders` for both stores to map code→id; scenario stages smoke 30 s/2 VU → ramp 1 m to 20 → sustain 4 m at 20 → spike 1 m to 80 → hold 1 m → down 1 m (~9 min). Mix: list stores, get order by id, chat (order status `¿Dónde está mi pedido 10XX?` with matching store, FAQ `envío`, escalation `quiero hablar con un humano`), conversations list/detail; tag `expected:4xx` for nonexistent order (`/api/v1/orders/no-existe`) and invalid chat payload (`message: ""` → 422). `http_req_failed` treats expected 4xx as success via `http.setResponseCallback(http.expectedStatuses({min:200,max:399}, 404, 422))` only on those tagged requests (pass `responseCallback` per request). Checks validate body (`reply` contains order code / FAQ text, `intent`, `escalated:true`). Thresholds: `http_req_failed: ['rate<0.005']`, `http_req_duration{expected:ok}: ['p(95)<500']`, `checks: ['rate>0.99']`.
- [ ] **Step 2:** `chaos.sh`: waits `T0` offset; logs each step with `date '+%Y-%m-%d %H:%M:%S %Z'`: (1) `docker update --cpus 0.1 soporteia-api` during spike, (2) restore `--cpus 0.5`, (3) `docker stop soporteia-api`, sleep 60, `docker start`, wait for `/health`. Writes the timeline file.
- [ ] **Step 3:** Smoke-validate: `k6 run -e SMOKE=1 k6/load-test.js` (SMOKE short-circuits to 30 s) → checks 100 %, thresholds pass.
- [ ] **Step 4:** Commit `Add k6 load test and chaos script`.

### Task 5: Corridas, evidencia y documentación

**Files:**
- Create: `docs/MONITOREO.md`, `docs/evidencias/03-*.png …`, `k6/results/*`
- Modify: `README.md` (enlace a MONITOREO.md)

- [ ] **Step 1:** Clean run: `k6 run k6/load-test.js` → thresholds pass; save summary.
- [ ] **Step 2:** Chaos run: `k6 run ... & k6/chaos.sh` → thresholds fail as expected; save summary + timeline.
- [ ] **Step 3:** Screenshots (Grafana `/render` not available by default → headless Chrome / playwright or `screencapture`): `03-dashboard-completo.png`, `04-resumen-slo.png`, `05-trafico.png`, `06-latencia.png`, `07-errores.png`, `08-saturacion.png`, `09-infraestructura.png`, `10-prometheus-targets.png`, `11-k6-limpia.png`, `12-k6-caos.png`.
- [ ] **Step 4:** Write `docs/MONITOREO.md`: cómo levantar, tabla panel → PromQL → señal/SLO, k6, línea de tiempo del caos, limitaciones (pods sin datos en Compose, k8s sin aplicar). Link from README.
- [ ] **Step 5:** Commit, push `feat/observability`, `gh pr create` to `main`. No merge.
