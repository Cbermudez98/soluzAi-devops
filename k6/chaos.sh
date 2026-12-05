#!/usr/bin/env bash
# Caos controlado durante la prueba de carga (stack de monitoring/docker-compose.yml).
# No agrega fallos al código: actúa sobre el contenedor de la API.
#
#   1. Caída total: detiene la API DOWN_FOR segundos y la vuelve a arrancar.
#   2. Saturación: durante el pico baja el límite de CPU a THROTTLE_CPUS y luego lo restaura.
#
# Uso, en paralelo con k6 (los tiempos son segundos desde el arranque de este script):
#   k6/chaos.sh & k6 run -e RUN_NAME=caos k6/load-test.js; wait
#
# Equivalente en Kubernetes para la caída: kubectl -n soporteia delete pod -l app=soporteia-api
set -euo pipefail

CONTAINER="${CONTAINER:-soporteia-api}"
HEALTH_URL="${HEALTH_URL:-http://localhost:8080/health}"
STOP_AT="${STOP_AT:-150}"           # 2:30, durante la rampa/carga sostenida
DOWN_FOR="${DOWN_FOR:-60}"
THROTTLE_AT="${THROTTLE_AT:-360}"   # 6:00, en el pico
THROTTLE_FOR="${THROTTLE_FOR:-60}"
THROTTLE_CPUS="${THROTTLE_CPUS:-0.1}"
NORMAL_CPUS="${NORMAL_CPUS:-0.5}"

here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$here/results"
timeline="$here/results/chaos-timeline-$(date '+%Y-%m-%dT%H-%M-%S').md"
start=$(date +%s)

# Si el script se interrumpe (Ctrl-C) o falla, deja la API arriba y con su límite normal;
# si no, la siguiente corrida "limpia" quedaría invalidada en silencio.
restore() {
  docker start "$CONTAINER" >/dev/null 2>&1 || true
  docker update --cpus "$NORMAL_CPUS" "$CONTAINER" >/dev/null 2>&1 || true
}
trap restore EXIT

now() { TZ=America/Bogota date '+%Y-%m-%d %H:%M:%S %Z'; }
log() {
  local line="| $(now) | +$(($(date +%s) - start))s | $1 |"
  echo "$line" | tee -a "$timeline"
}
wait_until() { # espera hasta el segundo $1 desde el arranque
  local remaining=$(($1 - ($(date +%s) - start)))
  if ((remaining > 0)); then sleep "$remaining"; fi
}

{
  echo "# Línea de tiempo del caos — $(now)"
  echo
  echo "Contenedor: \`$CONTAINER\` · caída de ${DOWN_FOR}s en +${STOP_AT}s ·" \
    "CPU a ${THROTTLE_CPUS} durante ${THROTTLE_FOR}s en +${THROTTLE_AT}s"
  echo
  echo "| Hora (Bogotá) | Desde el inicio | Evento |"
  echo "|---|---|---|"
} >"$timeline"

log "Inicio del script de caos (k6 arranca en paralelo)"

wait_until "$STOP_AT"
log "docker stop $CONTAINER — inicio de la caída"
docker stop "$CONTAINER" >/dev/null
log "API detenida"

wait_until $((STOP_AT + DOWN_FOR))
log "docker start $CONTAINER — inicio de la recuperación"
docker start "$CONTAINER" >/dev/null
deadline=$(($(date +%s) + 60))
until curl -fsS --max-time 1 "$HEALTH_URL" >/dev/null 2>&1; do
  if (($(date +%s) > deadline)); then
    log "ERROR: la API no respondió /health en 60 s"
    exit 1
  fi
  sleep 0.5
done
log "API recuperada: /health responde 200"

wait_until "$THROTTLE_AT"
log "docker update --cpus $THROTTLE_CPUS $CONTAINER — saturación de CPU"
docker update --cpus "$THROTTLE_CPUS" "$CONTAINER" >/dev/null

wait_until $((THROTTLE_AT + THROTTLE_FOR))
docker update --cpus "$NORMAL_CPUS" "$CONTAINER" >/dev/null
log "docker update --cpus $NORMAL_CPUS $CONTAINER — límite de CPU restaurado"

log "Fin del script de caos"
echo "Línea de tiempo: $timeline"
