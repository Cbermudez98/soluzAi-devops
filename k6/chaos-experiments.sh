#!/usr/bin/env bash
# Experimentos de chaos engineering con Pumba sobre el stack de monitoring/docker-compose.yml.
# Cada experimento sigue el método de la clase: estado estable -> hipótesis -> inyección ->
# observación (consultas a Prometheus) -> recuperación. No toca el código de la app.
#
# Uso, en paralelo con la carga constante de k6 (~13 min):
#   k6/chaos-experiments.sh & k6 run -e PROFILE=steady -e RUN_NAME=experimentos k6/load-test.js; wait
#
# Resultado: k6/results/chaos-experiments-<fecha>.md (hipótesis, horas y lo observado) y
# anotaciones en el dashboard de Grafana para cada experimento.
set -euo pipefail

CONTAINER="${CONTAINER:-soporteia-api}"
PROMETHEUS="${PROMETHEUS:-http://localhost:9090}"
GRAFANA="${GRAFANA:-http://localhost:3000}"
GRAFANA_AUTH="${GRAFANA_AUTH:-admin:admin}" # credencial de laboratorio (docs/MONITOREO.md)
HEALTH_URL="${HEALTH_URL:-http://localhost:8080/health}"
PUMBA_IMAGE="${PUMBA_IMAGE:-gaiaadm/pumba:0.11.6}"
TC_IMAGE="${TC_IMAGE:-ghcr.io/alexei-led/pumba-alpine-nettools:latest}"
NORMAL_CPUS="${NORMAL_CPUS:-0.5}"
RECOVERY="${RECOVERY:-90}" # segundos de estado estable entre experimentos

here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$here/results"
report="$here/results/chaos-experiments-$(date '+%Y-%m-%dT%H-%M-%S').md"
start=$(date +%s)

restore() {
  docker ps -q --filter "ancestor=$PUMBA_IMAGE" | xargs -r docker rm -f >/dev/null 2>&1 || true
  docker unpause "$CONTAINER" >/dev/null 2>&1 || true
  docker start "$CONTAINER" >/dev/null 2>&1 || true
  docker update --cpus "$NORMAL_CPUS" "$CONTAINER" >/dev/null 2>&1 || true
}
trap restore EXIT

now() { TZ=America/Bogota date '+%H:%M:%S'; }
elapsed() { echo $(($(date +%s) - start)); }
log() { echo "| $(now) | +$(elapsed)s | $1 |" | tee -a "$report"; }
pumba() { docker run --rm -v /var/run/docker.sock:/var/run/docker.sock "$PUMBA_IMAGE" "$@"; }

# Valor escalar de una consulta PromQL (o "-" si no hay datos).
promql() {
  curl -fsS --max-time 5 -G "$PROMETHEUS/api/v1/query" --data-urlencode "query=$1" 2>/dev/null |
    python3 -c 'import json,sys
r = json.load(sys.stdin)["data"]["result"]
print("%.3g" % float(r[0]["value"][1]) if r else "-")' 2>/dev/null || echo "-"
}

annotate() { # annotate <texto> <inicio_epoch> : región en el dashboard
  local body
  body=$(printf '{"dashboardUID":"soporteia-golden-signals","time":%s000,"timeEnd":%s000,"tags":["caos"],"text":"%s"}' \
    "$2" "$(date +%s)" "$1")
  curl -fsS --max-time 5 -u "$GRAFANA_AUTH" -H 'Content-Type: application/json' \
    -X POST "$GRAFANA/api/annotations" -d "$body" >/dev/null 2>&1 || true
}

# Lo observado en la ventana del experimento: latencia vista desde fuera y desde la app,
# disponibilidad de la sonda, si Prometheus pudo raspar y cuántos 5xx registró la app.
observe() {
  local w="${1}s"
  local api='job="soporteia-api",handler=~"/api/v1/.*"'
  log "Observado (${w}): sonda máx $(promql "max_over_time(probe_duration_seconds{job=\"blackbox\"}[$w])") s · \
sonda ok $(promql "avg_over_time(probe_success{job=\"blackbox\"}[$w]) * 100") % · \
p95 app $(promql "histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket{$api}[$w])))") s · \
up mín $(promql "min_over_time(up{job=\"soporteia-api\"}[$w])") · \
5xx app $(promql "sum(increase(http_requests_total{$api,status=~\"5..\"}[$w])) or vector(0)") · \
reinicios $(promql "changes(process_start_time_seconds{job=\"soporteia-api\"}[$w])")"
}

wait_healthy() {
  local deadline=$(($(date +%s) + 60))
  until curl -fsS --max-time 1 "$HEALTH_URL" >/dev/null 2>&1; do
    if (($(date +%s) > deadline)); then
      log "ERROR: la API no respondió /health en 60 s"
      exit 1
    fi
    sleep 0.5
  done
}

experiment() { # experiment <id> <nombre> <hipótesis> <comando...>
  local id="$1" name="$2" hypothesis="$3"
  shift 3
  log "**$id · $name** — hipótesis: $hypothesis"
  local t0
  t0=$(date +%s)
  "$@"
  local dur=$(($(date +%s) - t0))
  sleep 10 # que Prometheus raspe el final del experimento
  # La ventana empieza 15 s antes de la inyección para ver el estado previo (p. ej. un reinicio).
  observe $((dur + 25))
  annotate "$id · $name" "$t0"
  wait_healthy
  log "Recuperado; ${RECOVERY}s de estado estable"
  sleep "$RECOVERY"
}

cpu_throttle() {
  docker update --cpus 0.05 "$CONTAINER" >/dev/null
  sleep 90
  docker update --cpus "$NORMAL_CPUS" "$CONTAINER" >/dev/null
}

# `pumba kill` / `docker kill` cuentan como detención manual y Docker NO aplica la política de
# reinicio. Para simular un crash real (como el del OOM killer) se mata el proceso desde el
# espacio de PID del host (la VM de Docker Desktop); así Docker sí lo reinicia solo.
crash_process() {
  local pid
  pid=$(docker inspect -f '{{.State.Pid}}' "$CONTAINER")
  docker run --rm --pid=host --privileged alpine:3.22 kill -9 "$pid"
  sleep 20
}

{
  echo "# Experimentos de caos — $(TZ=America/Bogota date '+%Y-%m-%d %Z')"
  echo
  echo "Contenedor \`$CONTAINER\` bajo carga constante de k6 (PROFILE=steady). Herramienta: Pumba."
  echo
  echo "| Hora (Bogotá) | Desde el inicio | Evento |"
  echo "|---|---|---|"
} >"$report"

log "Inicio: 60 s de estado estable (línea base)"
sleep 60
observe 60

experiment E1 "Latencia de red (netem delay 300 ms ± 50 ms, 90 s)" \
  "el cliente (k6 y la sonda) ve > 500 ms, pero el p95 que mide la app no cambia y no hay 5xx: la latencia de red solo se ve desde fuera" \
  pumba netem --duration 90s --tc-image "$TC_IMAGE" delay --time 300 --jitter 50 "$CONTAINER"

experiment E2 "Pérdida de paquetes (netem loss 15 %, 90 s)" \
  "las retransmisiones TCP suben la cola de latencia del cliente (p99) sin 5xx en la app; algunas solicitudes de k6 pueden fallar por tiempo" \
  pumba netem --duration 90s --tc-image "$TC_IMAGE" loss --percent 15 "$CONTAINER"

experiment E3 "Proceso congelado (pause 30 s)" \
  "Prometheus no puede raspar (up = 0) y la sonda falla; al reanudar, las solicitudes retenidas aparecen con ~30 s de latencia; no se pierde nada; InstanceDown (for: 1m) no llega a disparar" \
  pumba pause --duration 30s "$CONTAINER"

experiment E4 "Crash del proceso (SIGKILL desde el host)" \
  "la política restart: unless-stopped levanta la API en segundos sin intervención; se pierden los datos en memoria (los pedidos cambian de ID y k6 recibe 404)" \
  crash_process

experiment E5 "Saturación de CPU (límite 0,05 CPU, 90 s)" \
  "el p99 de 1 min y el CPU % del límite suben primero; el p95 supera 500 ms y dispara la alerta de latencia (y su correo) sin 5xx" \
  cpu_throttle

log "Fin de los experimentos"
echo "Informe: $report"
