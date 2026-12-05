#!/usr/bin/env bash
# Genera los manifiestos derivados a partir de las fuentes únicas del stack de Compose:
#   - dashboard-configmap.yaml  <- monitoring/grafana/dashboards/soporteia-golden-signals.json
#   - prometheusrule.yaml       <- monitoring/prometheus/rules/slo-alerts.yml
# Uso: monitoring/k8s/render-manifests.sh   (no requiere conexión al clúster)
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../.." && pwd)"
dashboard="$root/monitoring/grafana/dashboards/soporteia-golden-signals.json"
rules="$root/monitoring/prometheus/rules/slo-alerts.yml"

{
  echo "# GENERADO por monitoring/k8s/render-manifests.sh; editar el JSON fuente, no este archivo."
  echo "# El sidecar de Grafana de kube-prometheus-stack carga los ConfigMap con grafana_dashboard=1."
  kubectl create configmap soporteia-golden-signals-dashboard \
    --namespace monitoring \
    --from-file=soporteia-golden-signals.json="$dashboard" \
    --dry-run=client -o yaml |
    kubectl label --local -f - grafana_dashboard=1 app=soporteia-api -o yaml
} >"$here/dashboard-configmap.yaml"

{
  echo "# GENERADO por monitoring/k8s/render-manifests.sh; editar slo-alerts.yml, no este archivo."
  cat <<YAML
apiVersion: monitoring.coreos.com/v1
kind: PrometheusRule
metadata:
  name: soporteia-slo
  namespace: soporteia
  labels:
    app: soporteia-api
    release: kube-prometheus-stack
spec:
YAML
  grep -v '^#' "$rules" | sed 's/^/  /'
} >"$here/prometheusrule.yaml"

echo "OK: $here/dashboard-configmap.yaml y $here/prometheusrule.yaml"
