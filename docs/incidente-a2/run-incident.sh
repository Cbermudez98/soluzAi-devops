#!/usr/bin/env bash
# Incidente simulado de la Actividad 2 (U3): mal despliegue de SoporteIA v1.1.0 en kind.
#
# Fases: línea base (v1.0.1) -> despliegue de v1.1.0 por digest -> pico de carga -> detección
# (alertas pending/firing y correo) -> triage -> rollback (kubectl rollout undo) -> recuperación.
# Anota la hora de Bogotá (con segundos) de cada evento en datos/eventos.log.
#
# Requisitos: ver como-reproducir.md (kind + kube-prometheus-stack + extras, registro local con
# las imágenes 1.0.1 y 1.1.0, port-forward de Prometheus en :9091 y de Mailpit en :8026).
set -uo pipefail   # sin -e: un fallo de curl o jq no debe cortar el experimento

here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../.." && pwd)"
out="$here/datos"
mkdir -p "$out"
events="$out/eventos.log"

NS=soporteia
DEPLOY=deployment/soporteia-api
PROM="${PROM:-http://localhost:9091}"
MAILPIT="${MAILPIT:-http://localhost:8026}"
GOOD_IMAGE="localhost:5001/soporteia-api:1.0.1@${GOOD_DIGEST:?digest de 1.0.1}"
BAD_IMAGE="localhost:5001/soporteia-api:1.1.0@${BAD_DIGEST:?digest de 1.1.0}"
DEPLOY_AT="${DEPLOY_AT:-330}"        # s desde que arranca k6 (5:30)
TRIAGE_SECONDS="${TRIAGE_SECONDS:-240}"
FORCE_ROLLBACK_AT="${FORCE_ROLLBACK_AT:-1260}"   # 21:00: rollback aunque no haya alerta

now() { TZ=America/Bogota date '+%Y-%m-%d %H:%M:%S'; }
log() { echo "$(now) | $*" | tee -a "$events"; }
k() { kubectl --context kind-soporteia "$@"; }
q() { # valor escalar de una consulta instantánea de Prometheus (o "-")
  curl -s --get "$PROM/api/v1/query" --data-urlencode "query=$1" |
    jq -r '[.data.result[] | (.metric | to_entries | map(.value) | join(",")) + "=" + .value[1]] | if length == 0 then "-" else join(" ") end'
}

API='job="soporteia-api",handler=~"/api/v1/.*"'
P95_1M="histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket{$API}[1m])))"

conversations_in_memory() {
  k -n "$NS" exec "$DEPLOY" -- python -c \
    "import json,urllib.request;print(len(json.load(urllib.request.urlopen('http://localhost:8080/api/v1/conversations',timeout=20))))" 2>/dev/null || echo "?"
}

# --- Vigilante: alertas, correos y pods. Corre en segundo plano hasta que termina k6. ----------
state="$out/.vigilante"
has() { grep -qxF "$1" "$state" 2>/dev/null; }
add() { echo "$1" >>"$state"; }
watch_signals() {
  : >"$state"
  local last_pods="" name st id created subject active pods
  while [[ ! -f "$out/.k6-done" ]]; do
    alerts="$(curl -s "$PROM/api/v1/alerts" | jq -r '.data.alerts[] | select(.labels.alertname|test("SoporteIA|Kube")) | select(.labels.namespace == null or .labels.namespace == "soporteia") | "\(.labels.alertname) \(.state)"' 2>/dev/null | sort -u)"
    while read -r name st; do
      [[ -z "$name" ]] && continue
      has "alert $name $st" || { add "alert $name $st"; log "ALERTA $name -> $st"; }
    done <<<"$alerts"
    # alertas vistas antes que ya no están activas: resueltas
    for name in $(grep '^alert ' "$state" | awk '{print $2}' | sort -u); do
      if ! grep -q "^$name " <<<"$alerts"; then
        grep -v "^alert $name " "$state" >"$state.tmp" || true
        mv "$state.tmp" "$state"
        log "ALERTA $name -> resuelta (ya no está activa)"
      fi
    done
    while read -r id created subject; do
      [[ -z "$id" ]] && continue
      has "mail $id" || { add "mail $id"; log "CORREO en Mailpit: $subject (Created $created)"; }
    done < <(curl -s "$MAILPIT/api/v1/messages?limit=50" | jq -r '.messages[]? | "\(.ID) \(.Created) \(.Subject)"' 2>/dev/null)
    pods="$(k -n "$NS" get pods -l app=soporteia-api -o jsonpath='{range .items[*]}{.metadata.name}:{.status.containerStatuses[0].ready}:{.status.containerStatuses[0].restartCount}:{.status.containerStatuses[0].image} {end}' 2>/dev/null | sed 's#localhost:5001/soporteia-api:##g; s#@sha256:\([0-9a-f]\{12\}\)[0-9a-f]*#@\1#g')"
    if [[ "$pods" != "$last_pods" ]]; then
      last_pods="$pods"
      log "PODS (nombre:listo:reinicios:imagen) $pods"
    fi
    sleep 5
  done
}

snapshot() { # deja constancia de lo que mostraba el monitoreo
  log "  p95 1m=$(q "$P95_1M") s · p99 1m=$(q "histogram_quantile(0.99, sum by (le) (rate(http_request_duration_seconds_bucket{$API}[1m])))") s · RPS=$(q "sum(rate(http_requests_total{$API}[1m]))") · in-flight=$(q 'sum(http_requests_in_progress{job="soporteia-api"})') · CPU % límite=$(q 'sum(rate(container_cpu_usage_seconds_total{namespace="soporteia",container="api"}[1m])) / sum(kube_pod_container_resource_limits{namespace="soporteia",container="api",resource="cpu"}) * 100') · sonda=$(q 'probe_success{job="blackbox"}') · versiones=$(q 'sum by (version) (soporteia_build_info{job="soporteia-api"})')"
}

# --- 0. Preparación ---------------------------------------------------------------------------
rm -f "$out/.k6-done"
: >"$events"
log "INICIO del experimento. Versión en producción: $(k -n "$NS" get "$DEPLOY" -o jsonpath='{.spec.template.spec.containers[0].image}')"
k -n "$NS" rollout history "$DEPLOY" >"$out/rollout-history-antes.txt"

k -n "$NS" delete job k6-incident --ignore-not-found >/dev/null
k -n "$NS" create configmap k6-incident --from-file="$root/k6/incident-a2.js" --dry-run=client -o yaml | k apply -f - >/dev/null
k apply -f - >/dev/null <<'YAML'
apiVersion: batch/v1
kind: Job
metadata: {name: k6-incident, namespace: soporteia}
spec:
  backoffLimit: 0
  template:
    metadata: {labels: {app: k6-incident}}
    spec:
      restartPolicy: Never
      containers:
        - name: k6
          image: grafana/k6:2.4.0
          args: [run, --out, experimental-prometheus-rw, --tag, testid=incidente-a2, /scripts/incident-a2.js]
          env:
            - {name: BASE_URL, value: "http://soporteia-api.soporteia.svc"}
            - {name: K6_PROMETHEUS_RW_SERVER_URL, value: "http://kube-prometheus-stack-prometheus.monitoring.svc:9090/api/v1/write"}
            - {name: K6_PROMETHEUS_RW_TREND_STATS, value: "p(50),p(95),p(99),max"}
            - {name: K6_PROMETHEUS_RW_PUSH_INTERVAL, value: "5s"}
          volumeMounts: [{name: script, mountPath: /scripts}]
      volumes: [{name: script, configMap: {name: k6-incident}}]
YAML
k -n "$NS" wait --for=condition=Ready pod -l app=k6-incident --timeout=120s >/dev/null
start=$(date +%s)
log "FASE 0 · k6 arranca (20 VU, carga normal). Pico programado en +8:00, despliegue en +$((DEPLOY_AT / 60)):$(printf %02d $((DEPLOY_AT % 60)))"
watch_signals &
watcher=$!
elapsed() { echo $(($(date +%s) - start)); }

sleep 240
log "FASE 0 · línea base estable (captura del dashboard)"
snapshot

# --- 1. Despliegue de v1.1.0 ------------------------------------------------------------------
while (($(elapsed) < DEPLOY_AT)); do sleep 1; done
log "FASE 1 · conversaciones en memoria antes del despliegue: $(conversations_in_memory) (se pierden al reemplazar el pod)"
k -n "$NS" set image "$DEPLOY" "api=$BAD_IMAGE" >/dev/null
k -n "$NS" annotate "$DEPLOY" kubernetes.io/change-cause="v1.1.0 nuevo clasificador (commit $(git -C "$root" rev-parse --short incident/a2-bad-release)) @${BAD_DIGEST}" --overwrite >/dev/null
log "FASE 1 · T0 DESPLIEGUE v1.1.0 (rolling update) imagen $BAD_IMAGE"
k -n "$NS" rollout status "$DEPLOY" --timeout=5m >/dev/null
log "FASE 1 · rollout de v1.1.0 terminado (pod nuevo listo, el viejo eliminado)"
snapshot

# --- 2. Pico de carga --------------------------------------------------------------------------
while (($(elapsed) < 480)); do sleep 1; done
log "FASE 2 · k6 empieza a subir al pico (20 -> 150 VU en 30 s)"
sleep 90
log "FASE 2 · pico de 150 VU sostenido (captura)"
snapshot

# --- 3. Detección: esperar la primera alerta firing de SoporteIA --------------------------------
until curl -s "$PROM/api/v1/alerts" | jq -e '.data.alerts[] | select(.labels.alertname|test("SoporteIA")) | select(.state=="firing")' >/dev/null; do
  if (($(elapsed) >= FORCE_ROLLBACK_AT)); then
    log "FASE 3 · ninguna alerta de SoporteIA llegó a firing antes de +$((FORCE_ROLLBACK_AT / 60)) min: se decide el rollback por los síntomas"
    break
  fi
  sleep 5
done
log "FASE 3 · DETECCIÓN: primera alerta de SoporteIA en firing (página al de guardia)"
snapshot

# --- 4. Triage simulado ------------------------------------------------------------------------
log "FASE 4 · TRIAGE inicia (SRE de guardia + dev). Se revisa: dashboard, p95 por ruta, CPU, logs en Loki, versiones"
log "  [SRE] p95 por ruta (2m): $(q "histogram_quantile(0.95, sum by (le, handler) (rate(http_request_duration_seconds_bucket{$API}[2m])))")"
log "  [Ops] CPU % del límite=$(q 'sum(rate(container_cpu_usage_seconds_total{namespace="soporteia",container="api"}[2m])) / sum(kube_pod_container_resource_limits{namespace="soporteia",container="api",resource="cpu"}) * 100') · throttling=$(q 'sum(rate(container_cpu_cfs_throttled_periods_total{namespace="soporteia",container="api"}[2m])) / sum(rate(container_cpu_cfs_periods_total{namespace="soporteia",container="api"}[2m]))') · reinicios 15m=$(q 'sum(increase(kube_pod_container_status_restarts_total{namespace="soporteia",container="api"}[15m]))')"
log "  [Ops] pods: $(k -n "$NS" get pods -l app=soporteia-api --no-headers 2>/dev/null | awk '{printf "%s %s %s %s; ", $1, $2, $3, $4}')"
log "  [Dev] versión servida: $(q 'sum by (version) (soporteia_build_info{job="soporteia-api"})') · cambió con el despliegue de T0"
loki="$(curl -s --get http://localhost:3101/loki/api/v1/query --data-urlencode 'query=sum by (level) (count_over_time({job="soporteia-api"}[5m]))' | jq -r '[.data.result[] | "\(.metric.level)=\(.value[1])"] | join(" ")' 2>/dev/null || echo '-')"
log "  [SRE] Loki, líneas por nivel en 5 min: ${loki:-sin datos}"
curl -s --get http://localhost:3101/loki/api/v1/query_range --data-urlencode 'query={job="soporteia-api", level=~"warning|error"} | json' \
  --data-urlencode "start=$(($(date +%s) - 300))000000000" --data-urlencode limit=20 |
  jq -r '.data.result[].values[][1]' >"$out/loki-triage.jsonl" 2>/dev/null || true
log "  [SRE] muestra de logs guardada en datos/loki-triage.jsonl ($(wc -l <"$out/loki-triage.jsonl" | tr -d ' ') líneas)"
sleep "$TRIAGE_SECONDS"
log "FASE 4 · CONCLUSIÓN del triage: la latencia de POST /chat y la CPU suben desde T0 con v1.1.0; no hay cambio de infraestructura ni de tráfico fuera del pico. Hipótesis: regresión de v1.1.0."
snapshot

# --- 5. Mitigación: rollback ------------------------------------------------------------------
log "FASE 5 · DECISIÓN DE ROLLBACK (incident commander): volver a v1.0.1 por digest"
log "FASE 5 · conversaciones en memoria antes del rollback: $(conversations_in_memory)"
k -n "$NS" rollout undo "$DEPLOY" >/dev/null
log "FASE 5 · kubectl rollout undo ejecutado"
k -n "$NS" rollout status "$DEPLOY" --timeout=5m >/dev/null || log "FASE 5 · rollout status no terminó en 5 min"
log "FASE 5 · rollback terminado: $(k -n "$NS" get "$DEPLOY" -o jsonpath='{.spec.template.spec.containers[0].image}')"
k -n "$NS" rollout history "$DEPLOY" >"$out/rollout-history-despues.txt"
snapshot

# --- 6. Recuperación: p95 de 1 min < 500 ms y sonda OK durante 60 s seguidos -------------------
ok_since=""
ok_epoch=0
while true; do
  p95="$(q "$P95_1M")"
  probe="$(q 'min(probe_success{job="blackbox"})')"
  if [[ "$p95" != "-" ]] && awk -v p="${p95#*=}" 'BEGIN{exit !(p < 0.5)}' && [[ "${probe#*=}" == "1" ]]; then
    if [[ -z "$ok_since" ]]; then ok_since="$(now)"; ok_epoch=$(date +%s); fi
    if (($(date +%s) - ok_epoch >= 60)); then
      log "FASE 6 · RECUPERACIÓN: p95 de 1 min < 500 ms y sonda OK desde $ok_since (sostenido 60 s)"
      break
    fi
  else
    ok_since=""
  fi
  sleep 5
done
snapshot

# --- 7. Post-recuperación hasta que termine k6 -------------------------------------------------
# k6 sale con código 99 si incumple los thresholds (lo esperado aquí): el Job queda Failed.
until [[ -n "$(k -n "$NS" get job/k6-incident -o jsonpath='{.status.succeeded}{.status.failed}' 2>/dev/null)" ]]; do sleep 5; done
log "FASE 7 · k6 terminó a las $(TZ=America/Bogota date -j -f '%Y-%m-%dT%H:%M:%SZ' "$(k -n "$NS" get pod -l app=k6-incident -o jsonpath='{.items[0].status.containerStatuses[0].state.terminated.finishedAt}')" '+%H:%M:%S' 2>/dev/null || echo '?') (hora del pod)"
k -n "$NS" logs job/k6-incident >"$out/k6-output-raw.txt" 2>&1 || true
touch "$out/.k6-done"
wait "$watcher" 2>/dev/null || true
snapshot
k -n "$NS" get pods -o wide >"$out/pods-final.txt"
log "FIN del experimento"
