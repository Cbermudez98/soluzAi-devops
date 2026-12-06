# Cómo reproducir el incidente simulado (Actividad 2 · U3)

El experimento corre en **kind** con kube-prometheus-stack y dura unos **33 min**. Todo es local; no sale nada a Internet salvo la descarga de imágenes y de la librería `k6-summary`.

Requisitos: Docker Desktop (≥ 6 GB para la VM), `kind`, `kubectl`, `helm`, `jq`, `git` y Google Chrome solo para las capturas.

## 1. Clúster y monitoreo

```bash
# Clúster kind + kube-prometheus-stack + API + ServiceMonitor, PrometheusRule y dashboard
monitoring/k8s/kind/up.sh

# Lo que faltaba en kind para este incidente: Mailpit, blackbox, Loki y Alloy
kubectl -n monitoring create configmap blackbox-config --from-file=monitoring/blackbox/blackbox.yml
kubectl -n monitoring create configmap loki-config --from-file=monitoring/loki/loki.yml
kubectl apply -f monitoring/k8s/kind/incident-a2/extras.yaml

# Alertmanager -> Mailpit, scrape de la sonda, datasource Loki y remote write para k6
helm upgrade kube-prometheus-stack prometheus-community/kube-prometheus-stack -n monitoring \
  --version 94.5.0 \
  -f monitoring/k8s/kind/kube-prometheus-stack-values.yaml \
  -f monitoring/k8s/kind/incident-a2/values-incident.yaml --wait

# Dashboard con la fila "Calidad del agente" (PR #6)
kubectl apply -f monitoring/k8s/dashboard-configmap.yaml
```

## 2. Registro local y artefactos inmutables

`kind load` no permite desplegar por digest: el kubelet no tiene de dónde resolver `@sha256` y el pod queda en `ErrImagePull` (lo comprobamos). Por eso se usa un registro local conectado a la red de kind:

```bash
docker run -d --restart=always -p 127.0.0.1:5001:5000 --name kind-registry registry:2
docker network connect kind kind-registry
docker exec soporteia-control-plane sh -c 'mkdir -p /etc/containerd/certs.d/localhost:5001 &&
  printf "[host.\"http://kind-registry:5000\"]\n" > /etc/containerd/certs.d/localhost:5001/hosts.toml'

# Cada imagen se construye desde el commit exacto (git archive), no desde el árbol de trabajo
arch=$(docker info --format '{{.Architecture}}' | sed 's/x86_64/amd64/;s/aarch64/arm64/')
for pair in 1.0.1:feat/agent-quality-metrics 1.1.0:incident/a2-bad-release; do
  v=${pair%%:*}; ref=${pair#*:}
  git archive "$ref" | docker build --provenance=false --sbom=false --platform "linux/$arch" \
    --label org.opencontainers.image.version="$v" \
    --label org.opencontainers.image.revision="$(git rev-parse "$ref")" \
    -t "localhost:5001/soporteia-api:$v" -
  docker push "localhost:5001/soporteia-api:$v"
done
# Digest de cada versión (lo que se despliega)
for v in 1.0.1 1.1.0; do
  curl -sI -H 'Accept: application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json' \
    "http://localhost:5001/v2/soporteia-api/manifests/$v" | grep -i docker-content-digest
done
```

> Si `feat/agent-quality-metrics` ya se mergeó, se construye 1.0.1 desde `main`. La rama `incident/a2-bad-release` **nunca** se mergea.

## 3. Versión buena en producción (por digest)

```bash
GOOD_DIGEST=sha256:64ed05f5b774a241f66d6ee2815699b6e6387521c0df01c0e3de991d7b0d806b
BAD_DIGEST=sha256:6f3230542a6a72eb10aa6b6fa4fa2e3040e5a2caacb0203b44be06438da8b2e7
kubectl -n soporteia set image deployment/soporteia-api api=localhost:5001/soporteia-api:1.0.1@$GOOD_DIGEST
kubectl -n soporteia annotate deployment/soporteia-api kubernetes.io/change-cause="v1.0.1 @$GOOD_DIGEST" --overwrite
kubectl -n soporteia rollout status deployment/soporteia-api
```

Los digests cambian si se reconstruyen las imágenes en otra máquina: usar los que imprime el paso 2.

## 4. Port-forwards (en otra terminal)

```bash
kubectl -n monitoring port-forward svc/kube-prometheus-stack-grafana 3001:80 &        # Grafana
kubectl -n monitoring port-forward svc/kube-prometheus-stack-prometheus 9091:9090 &   # Prometheus
kubectl -n monitoring port-forward svc/kube-prometheus-stack-alertmanager 9094:9093 & # Alertmanager
kubectl -n monitoring port-forward svc/mailpit 8026:8025 &                            # Mailpit
kubectl -n monitoring port-forward svc/loki 3101:3100 &                               # Loki
```

## 5. Correr el experimento

```bash
curl -X DELETE localhost:8026/api/v1/messages        # buzón vacío
GOOD_DIGEST=... BAD_DIGEST=... docs/incidente-a2/run-incident.sh
```

`run-incident.sh`:

1. lanza k6 (`k6/incident-a2.js`) como Job dentro del clúster, con remote write a Prometheus. Un port-forward se cortaría al reemplazar el pod;
2. a los +5:30 despliega v1.1.0 por digest (rolling update) y anota el `change-cause`;
3. a los +8:00 k6 sube a 150 VU;
4. espera la primera alerta `SoporteIA*` en *firing* (si no llega antes de +21:00, decide igual), simula 4 min de triage (p95 por ruta, CPU, throttling, pods, Loki, versión) y hace `kubectl rollout undo`;
5. declara la recuperación cuando el p95 de 1 min < 500 ms y la sonda está OK durante 60 s seguidos;
6. espera a que k6 termine (+32:30; el Job queda `Failed` porque k6 sale con 99 al incumplir los thresholds, y es lo esperado) y guarda los logs.

Variables: `DEPLOY_AT` (330 s), `TRIAGE_SECONDS` (240 s), `FORCE_ROLLBACK_AT` (1260 s).

Salidas en `docs/incidente-a2/datos/`: `eventos.log` (hora de Bogotá con segundos), `k6-output-raw.txt`, `rollout-history-*.txt`, `loki-triage.jsonl` y `pods-final.txt`. Las métricas por fase de `metricas.md` se calculan con `python3 docs/incidente-a2/medir.py` (con el port-forward de Prometheus en :9091).

## 6. Limpieza

```bash
kubectl -n soporteia rollout status deployment/soporteia-api   # debe quedar v1.0.1
kind delete cluster --name soporteia && docker rm -f kind-registry   # opcional
```
