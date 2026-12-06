# Incidente simulado · Actividad 2 (U3): mal despliegue de SoporteIA v1.1.0

Datos y evidencia para el informe post-mortem. **El informe lo redacta el equipo**; aquí están los insumos medidos.

- **Qué se simuló.** El equipo libera v1.1.0 con un «nuevo clasificador de intención» que trae dos regresiones a la vez: (1) mucho más costo de CPU por mensaje, que satura el servicio en el pico, y (2) errores de clasificación silenciosos, con respuestas 200.
- **Cuándo.** Domingo 6 dic 2026, 14:01–14:34 (Bogotá).
- **Dónde.** Kubernetes local (kind) con kube-prometheus-stack, Alertmanager → Mailpit, sonda blackbox y Loki + Alloy. k6 corrió dentro del clúster y escribió sus métricas en Prometheus.
- La regresión vive solo en la rama `incident/a2-bad-release` (commit `556ad57`), que **nunca se mergea**.

| Archivo | Contenido |
|---|---|
| [`timeline.md`](timeline.md) | Línea de tiempo minuto a minuto (hora con segundos, evento, monitoreo, roles) |
| [`metricas.md`](metricas.md) | MTTD, MTTA, MTTR, fallas, p50/p95/p99 por fase, CPU, reinicios, error budget, burn rate, disponibilidad por observador, regresión de calidad, afectados |
| [`causas.md`](causas.md) | Datos para el RCA: disparador, causa raíz de cada regresión, factores contribuyentes y controles que funcionaron |
| [`como-reproducir.md`](como-reproducir.md) | Comandos para repetir el experimento |
| [`run-incident.sh`](run-incident.sh) · [`medir.py`](medir.py) · [`../../k6/incident-a2.js`](../../k6/incident-a2.js) | Orquestador, medición y carga |
| [`../../monitoring/k8s/kind/incident-a2/`](../../monitoring/k8s/kind/incident-a2/) | Lo que se agregó a kind: Mailpit, blackbox, Loki, Alloy, Alertmanager y remote write |
| `datos/` | `eventos.log` (crudo), `medicion.json`, `k6-resumen.txt`, `k6-summary.json`, `k6-output-raw.txt`, `rollout-history-*.txt`, `pods-final.txt`, `loki-triage.jsonl` |

## Resultado en cifras

| | |
|---|---|
| Despliegue de v1.1.0 → primera alerta *firing* (**MTTD**) | **4 min 11 s** (14:06:31 → 14:10:42) |
| Primera *firing* → decisión de rollback (**MTTA**) | **4 min** |
| `kubectl rollout undo` | **6 s** |
| Inicio del impacto → recuperación (**MTTR**) | **5 min 37 s** (14:09:31 → 14:15:08) |
| Solicitudes sin respuesta (timeouts, conexión rechazada o reiniciada) | **1 803** de 184 407 (≈ 10,4 % durante el incidente) |
| p95 de la app: línea base → incidente → después del rollback | 10 ms → **6,38 s** → 290 ms |
| Reinicios del pod de v1.1.0 (liveness) | **6** |
| Presupuesto mensual consumido (sonda / k6 / app) | **2,26 %** / 0,37 % / **0 %** |
| Burn rate máx. de la sonda (5 min / 1 h) | **190x / 46x** |
| Preguntas de pedido mal clasificadas, v1.1.0 vs v1.0.1 | **29,1 %** vs 0 % |
| Escalamientos perdidos, v1.1.0 vs v1.0.1 | **48,5 %** vs 0 % |
| Alertas que detectaron la regresión de calidad | **ninguna** |

## Evidencias

| # | Archivo | Qué muestra |
|---|---|---|
| 01 | [01-dashboard-linea-base-v1.0.1.png](evidencias/01-dashboard-linea-base-v1.0.1.png) | Dashboard completo en la línea base (14:01–14:06:30) |
| 02 | [02-dashboard-despliegue-v1.1.0-carga-normal.png](evidencias/02-dashboard-despliegue-v1.1.0-carga-normal.png) | Despliegue de v1.1.0 con carga normal: SLO en verde, CPU y `unknown` subiendo |
| 03 | [03-dashboard-pico-saturacion-v1.1.0.png](evidencias/03-dashboard-pico-saturacion-v1.1.0.png) | Pico con v1.1.0: saturación, reinicios, sonda en 0, burn rate |
| 04 | [04-dashboard-rollback-y-recuperacion.png](evidencias/04-dashboard-rollback-y-recuperacion.png) · [04b](evidencias/04b-resumen-burn-rate-trafico-latencia-rollback.png) | Rollback y recuperación (14:08–14:20); 04b: recorte de resumen, burn rate, tráfico y latencia |
| 05 | [05-dashboard-post-recuperacion.png](evidencias/05-dashboard-post-recuperacion.png) | Después del rollback, incluida la recaída por capacidad (14:14–14:34) |
| 06 | [06-dashboard-experimento-completo.png](evidencias/06-dashboard-experimento-completo.png) | Todo el experimento (14:00–14:34) |
| 07 | [07-fila-calidad-del-agente-antes-durante-despues.png](evidencias/07-fila-calidad-del-agente-antes-durante-despues.png) | **Fila "Calidad del agente"**: versión por pod, distribución de intenciones, `unknown` %, escalamiento %, antes, durante y después |
| 07b | [07b-filas-burn-rate-y-alertas.png](evidencias/07b-filas-burn-rate-y-alertas.png) | Burn rate rápido y lento, y línea de tiempo de alertas |
| 07c | [07c-fila-saturacion-cpu-memoria-inflight.png](evidencias/07c-fila-saturacion-cpu-memoria-inflight.png) | CPU % del límite, memoria (215 MiB / 256), in-flight, p99 de 1 min |
| 07d | [07d-fila-infraestructura-pods-reinicios.png](evidencias/07d-fila-infraestructura-pods-reinicios.png) | `up` y sonda, estado de los pods, **6 reinicios** |
| 08 | [08-alertas-prometheus-pending-firing-linea-de-tiempo.png](evidencias/08-alertas-prometheus-pending-firing-linea-de-tiempo.png) | Alertas de Prometheus (`ALERTS`): pending (naranja) y firing (rojo), 14:05–14:33 |
| 08b | [08b-prometheus-alertas-post-rollback.png](evidencias/08b-prometheus-alertas-post-rollback.png) | Página `/alerts` de Prometheus a las 14:33 (`BurnSlow` en firing) |
| 09 | [09-mailpit-correos-alertas.png](evidencias/09-mailpit-correos-alertas.png) | Buzón de Mailpit: los 11 correos FIRING/RESOLVED |
| 10 | [10-mailpit-correo-burnrate-rapido-firing.png](evidencias/10-mailpit-correo-burnrate-rapido-firing.png) | Correo `[FIRING] SoporteIAErrorBudgetBurnFast` (35,44x en 1 h) |
| 11 | [11-loki-logs-en-dashboard.png](evidencias/11-loki-logs-en-dashboard.png) · [11b](evidencias/11b-loki-logs-durante-incidente.png) | Logs en Loki: líneas por nivel y 404 de 1,5–2 s durante el incidente (11b), con huecos por los reinicios |
| 12 | [12-k6-salida-resumen.png](evidencias/12-k6-salida-resumen.png) | Salida de k6: checks, `intent_correct`, `escalation_missed`, thresholds incumplidos |
| 13 | [13-kubectl-rollout-history-y-pods.png](evidencias/13-kubectl-rollout-history-y-pods.png) | `kubectl rollout history` antes y después (revisiones 7 → 8 con digest) y `get pods` |
| 14 | [14-pods-reinicios-durante-incidente.png](evidencias/14-pods-reinicios-durante-incidente.png) | Estado de los pods (listo, reinicios, imagen) en cada cambio |

> En `rollout history`, la revisión 4 tiene un `change-cause` «por digest» que no corresponde a un despliegue exitoso. Fue el primer intento de desplegar por digest con una imagen cargada con `kind load`: quedó en `ErrImagePull` y se deshizo (revisión 5), y luego se montó el registro local (revisión 6). El pod viejo atendió todo el tiempo.
