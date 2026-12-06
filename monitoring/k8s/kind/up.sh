#!/usr/bin/env bash
# Valida el monitoreo en Kubernetes local: kind + kube-prometheus-stack + la API + los
# manifiestos de monitoring/k8s/. Requiere docker, kind, kubectl y helm.
#
#   monitoring/k8s/kind/up.sh
#   kubectl -n monitoring port-forward svc/kube-prometheus-stack-grafana 3001:80   # Grafana
#   kubectl -n soporteia port-forward svc/soporteia-api 8090:80                     # API
#
# Usa los manifiestos planos de k8s/ con una imagen local: el chart de CD (k8s/chart) exige
# una imagen de registro con digest sha256, que en kind no existe sin un registro.
set -euo pipefail

CLUSTER="${CLUSTER:-soporteia}"
IMAGE="${IMAGE:-soporteia-api:kind}"
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../../.." && pwd)"

grep -qx "$CLUSTER" <<<"$(kind get clusters 2>/dev/null)" || kind create cluster --name "$CLUSTER"
kubectl config use-context "kind-$CLUSTER" >/dev/null

helm repo add prometheus-community https://prometheus-community.github.io/helm-charts >/dev/null 2>&1 || true
helm repo update prometheus-community >/dev/null
helm upgrade --install kube-prometheus-stack prometheus-community/kube-prometheus-stack \
  --namespace monitoring --create-namespace \
  --values "$here/kube-prometheus-stack-values.yaml" --wait --timeout 10m

# Una sola plataforma y sin attestations: con el image store de containerd de Docker Desktop,
# `kind load docker-image` importa un índice incompleto y el kubelet intenta descargar la imagen.
docker build --provenance=false --sbom=false --platform "linux/$(docker info --format '{{.Architecture}}' | sed 's/x86_64/amd64/;s/aarch64/arm64/')" -t "$IMAGE" "$root"
archive="$(mktemp -t soporteia-image).tar"
docker save "$IMAGE" -o "$archive"
kind load image-archive "$archive" --name "$CLUSTER"
rm -f "$archive"

kubectl create namespace soporteia --dry-run=client -o yaml | kubectl apply -f -
kubectl -n soporteia apply -f "$root/k8s/deployment.yaml" -f "$root/k8s/service.yaml"
kubectl -n soporteia set image deployment/soporteia-api "api=$IMAGE"
kubectl -n soporteia patch deployment soporteia-api --type=json \
  -p='[{"op":"add","path":"/spec/template/spec/containers/0/imagePullPolicy","value":"IfNotPresent"}]'
kubectl -n soporteia rollout status deployment/soporteia-api --timeout 3m

kubectl apply -f "$root/monitoring/k8s/servicemonitor.yaml" \
  -f "$root/monitoring/k8s/prometheusrule.yaml" \
  -f "$root/monitoring/k8s/dashboard-configmap.yaml"

echo "Listo. Grafana: kubectl -n monitoring port-forward svc/kube-prometheus-stack-grafana 3001:80"
