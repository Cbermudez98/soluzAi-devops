# Línea de tiempo del incidente: mal despliegue de SoporteIA v1.1.0

Domingo 6 dic 2026, **hora de Bogotá (UTC−5)**. Plataforma: kind (Kubernetes local) con kube-prometheus-stack, Alertmanager → Mailpit, blackbox y Loki. Carga: k6 dentro del clúster.

- Fuente principal: [`datos/eventos.log`](datos/eventos.log), escrito por `run-incident.sh` mientras corría el experimento.
- Las columnas "qué mostró el monitoreo" vienen de ese log y de Prometheus.
- La columna de roles describe **quién actuaría** en un equipo real: dev, ops, QA, SRE o negocio. El triage de la fase 4 se ejecutó como script, con 4 min fijos, y dejó registrado lo que consultó.

Roles: **IC** = incident commander (SRE de guardia) · **Dev** = desarrollo · **Ops** = operaciones/plataforma · **QA** = calidad · **MLOps** = dueño del modelo/agente · **Negocio** = soporte al cliente/producto.

| Hora | Evento | Qué mostró el monitoreo | Quién actúa |
|---|---|---|---|
| 14:01:01 | **Fase 0.** k6 arranca: carga normal de 20 VU contra v1.0.1 (`@sha256:64ed05f5…`) | Todo en verde | — |
| 14:05:01 | Línea base estable ([captura 01](evidencias/01-dashboard-linea-base-v1.0.1.png)) | p95 **9,6 ms**, ~37 req/s, CPU **14 %** del límite, sonda 1, 0 errores; intenciones: 57 % pedido, 20 % escalamiento, **0 % `unknown`** | SRE: referencia para comparar |
| 14:06:31 | Hay **4 545 conversaciones** en memoria en el pod de v1.0.1 | — | Dev/Ops: se perderán al reemplazar el pod (estado en memoria) |
| **14:06:31** | **Fase 1 · T0. Despliegue de v1.1.0** («nuevo clasificador de intención») por rolling update, imagen `soporteia-api:1.1.0@sha256:6f323054…`, `change-cause` anotado | Anotación morada *Despliegue / rollback* en todos los paneles | Dev libera; Ops ejecuta el despliegue; nadie corrió prueba de carga ni evaluación del modelo antes |
| 14:06:37 | Pod de v1.1.0 listo; el de v1.0.1 se elimina (rollout de 6 s) | **11 `connection refused`** en k6 en el traspaso (el Service aún apuntaba al pod que se iba); 404 por los IDs nuevos | Ops: el rolling update no drena conexiones (sin `preStop`) |
| 14:06:37–14:09:00 | v1.1.0 con carga normal | **SLO en verde**: p95 **278 ms**, 0 fallas, sonda 100 %. Pero la CPU sube a **66–86 %** del límite (throttling 66 %), y en la fila de calidad: **`unknown` 0 → ~14 %**, escalamiento **20 → ~11 %**. k6: **27,5 %** de preguntas de pedido mal clasificadas y **44 %** de escalamientos perdidos ([captura 02](evidencias/02-dashboard-despliegue-v1.1.0-carga-normal.png)) | **Nadie se entera**: ninguna alerta mira la calidad. MLOps/QA lo habrían visto solo mirando la fila "Calidad del agente". Negocio empieza a recibir respuestas equivocadas sin saberlo |
| ≈14:07 | `CPUThrottlingHigh` (regla por defecto de Kubernetes) pasa a *pending* | Señal temprana de saturación; severidad `info` con `for: 15m`, no notifica | Ops: no ve nada (no hay página) |
| **14:09:01** | **Fase 2. Pico de tráfico**: k6 sube de 20 a 150 VU en 30 s | — | — |
| 14:09:31 | **Inicio del impacto** | p95 de 1 min > 500 ms y primeras solicitudes sin respuesta en el cliente | — |
| 14:09:33 | El pod de v1.1.0 deja de estar listo (falla la readiness) | Réplicas disponibles = 0 → el Service rechaza conexiones | — |
| 14:09:43 | **Fase 3.** `SoporteIALatencyP95AboveSLO` y `SoporteIASyntheticAvailabilityBelowSLO` en **pending** | La sonda externa empieza a fallar | — |
| 14:09:48 | **1.er reinicio** del contenedor: la liveness (`/health`, timeout de 1 s) falla por saturación | `KubePodNotReady`, `KubeDeploymentReplicasMismatch` en pending; `up` intermitente | — |
| 14:10:31 | Pico de 150 VU sostenido ([captura 03](evidencias/03-dashboard-pico-saturacion-v1.1.0.png)) | **p95 2,9 s**, in-flight **101**, throttling ~90 %, sonda 0; el RPS útil **cae** a ~12–14 req/s (en la línea base eran 37) | — |
| **14:10:42** | **Primera alerta en FIRING: `SoporteIASyntheticAvailabilityBelowSLO` (critical)**. Correo en Mailpit a las **14:10:44** | MTTD = **4 min 11 s** desde el despliegue (71 s desde el impacto) | **IC (SRE de guardia)** recibe la página y abre el incidente; convoca a Dev y Ops |
| 14:10:42 | **Fase 4. Triage** (4 min). **SRE**: p95 por ruta (2 min): **todas** las rutas en ~2,8 s, no solo `/chat` → saturación general, no una ruta rota | Dashboard: el salto empieza en la anotación del despliegue | **SRE** correlaciona con el despliegue |
| 14:10:42 | **Ops**: CPU 64 % del límite en promedio, pero **throttling 90 %**, 2 reinicios en 15 min, pod `1/1 Running 2` | Fila de saturación e infraestructura | **Ops** descarta un problema del nodo o del clúster |
| 14:10:42 | **Dev**: `soporteia_build_info` = **1.1.0**; el cambio coincide con T0. **SRE**: Loki con 553 *warnings* en 5 min (404 de IDs perdidos y respuestas de ~1 s), ningún error de la app ([captura 11b](evidencias/11b-loki-logs-durante-incidente.png)) | Logs en Loki; muestra en `datos/loki-triage.jsonl` | **Dev** revisa el diff de v1.1.0: el nuevo clasificador hace inferencia en cada mensaje |
| 14:11:05 | `SoporteIAErrorBudgetBurnFast` en pending | Burn rate de la sonda: 5 min > 14,4x y 1 h subiendo | — |
| 14:11:40 | `SoporteIALatencyP95AboveSLO` **firing** (correo 14:11:49) | — | — |
| 14:12:37 | `KubePodCrashLooping` en pending (4 reinicios) | Fallas en k6: **526/min** a las 14:12 | **Negocio**: el chat no responde; soporte al cliente recibe quejas |
| **14:13:08** | **`SoporteIAErrorBudgetBurnFast` FIRING (critical)**, correo 14:13:08: «burn rate en 1 h (probe): 35,44x» ([captura 10](evidencias/10-mailpit-correo-burnrate-rapido-firing.png)) | Burn rate 5 min de la sonda hasta **190x** | IC: el presupuesto mensual se va en < 2 días a este ritmo |
| 14:13:44 | `SoporteIAInstanceDown` **firing** (correo 14:13:44) | 6.º reinicio a las 14:13:49 | — |
| 14:14:42 | Conclusión del triage: «la latencia y la CPU suben desde T0 con v1.1.0; no hay cambio de infraestructura ni de tráfico fuera del pico. Hipótesis: regresión de v1.1.0» | p95 1 min **8,2 s**, p99 9,6 s | Dev confirma; **IC decide** |
| **14:14:42** | **Fase 5. DECISIÓN DE ROLLBACK** (MTTA: 4 min desde la primera página) → `kubectl rollout undo deployment/soporteia-api` | — | **IC** decide; **Ops** ejecuta. No se intenta escalar: con el estado en memoria, otra réplica tendría otros datos |
| 14:14:48 | **Rollback terminado** (6 s): revisión 8 = v1.0.1 `@sha256:64ed05f5…` ([captura 13](evidencias/13-kubectl-rollout-history-y-pods.png)) | `connection refused` en el traspaso; las conversaciones del pod de v1.1.0 se pierden | Ops verifica el digest en `rollout history` |
| 14:14:51 | Pod de v1.0.1 listo | Primer pod sin reinicios desde las 14:09 | — |
| **14:15:08** | **Fase 6. Recuperación**: p95 de 1 min < 500 ms y sonda OK (sostenido 60 s, confirmado a las 14:16:09). **MTTR = 5 min 37 s** | p95 **9,7 ms**, **280 req/s** (la demanda reprimida del pico), CPU 57 %, intenciones vuelven a 0 % `unknown` ([captura 04](evidencias/04-dashboard-rollback-y-recuperacion.png)) | IC declara mitigado; **QA/MLOps** revisan v1.1.0 fuera de producción |
| 14:17:24 | `SoporteIALatencyP95AboveSLO` resuelta (correo 14:17:49) | — | — |
| 14:19:38–14:19:53 | Se resuelven `BurnFast`, `Synthetic` y `CrashLooping` (correos 14:19:44 y 14:20:08) | — | — |
| **14:19:38** | **Recaída** (sin regresión): v1.0.1 bajo el pico **sostenido** de 150 VU llega al **99–100 %** de CPU | p95 de 1 min hasta 2,6 s, **0 fallas**; memoria creciendo hacia **215 MiB de 256** (conversaciones en memoria) | **SRE**: problema de **capacidad** que ya existía y que la regresión tapaba |
| 14:21:25 → 14:23:28 | `SoporteIALatencyP95AboveSLO` pending → **firing** otra vez (correo 14:23:34) | — | IC: no es v1.1.0 (ya no corre); hace falta escalar, y no se puede por el estado en memoria |
| 14:25:36 | `SoporteIAErrorBudgetBurnSlow` **firing** (correo 14:25:43) | Ventanas de 6 h y 30 min: se acumulan los errores del incidente | Ticket (no página) para revisar el presupuesto |
| 14:26:01–14:27:01 | Termina el pico (150 → 20 VU) | La latencia baja al cesar la presión | — |
| 14:27:08 | Fin de la recaída (p95 de 1 min < 500 ms) | — | — |
| 14:27–14:33 | **Fase 7. Post-recuperación** con carga normal ([captura 05](evidencias/05-dashboard-post-recuperacion.png)) | p95 **187 ms** (la línea base era 10 ms: la memoria y el volumen de conversaciones siguen altos), 0 fallas, calidad 100 % ([captura 07](evidencias/07-fila-calidad-del-agente-antes-durante-despues.png)) | — |
| 14:31:09 | Latencia resuelta (correo 14:31:34) | — | — |
| 14:33:30 | `CPUThrottlingHigh` llega a firing (26 min después de su *pending*, severidad `info`) | — | — |
| 14:33:33 | **Fin de k6**: exit 99, thresholds incumplidos ([captura 12](evidencias/12-k6-salida-resumen.png)) | 184 407 solicitudes · `http_req_failed` 2,08 % · checks 97,10 % · `intent_correct` 97,79 % · `escalation_missed` 3,91 % | — |

## Resumen en una línea por fase

| Fase | Desde | Hasta | Duración |
|---|---|---|---|
| 0 · Línea base | 14:01:01 | 14:06:31 | 5 min 30 s |
| 1 · Despliegue y v1.1.0 con carga normal | 14:06:31 | 14:09:01 | 2 min 30 s |
| 2 · Pico e impacto | 14:09:01 (impacto 14:09:31) | — | — |
| 3 · Detección (primera *firing*) | 14:09:43 (pending) | 14:10:42 | — |
| 4 · Triage | 14:10:42 | 14:14:42 | 4 min |
| 5 · Rollback | 14:14:42 | 14:14:48 | 6 s |
| 6 · Recuperación | 14:15:08 | — | MTTR 5 min 37 s |
| 7 · Post-recuperación (incluye la recaída por capacidad, 14:19:38–14:27:08) | 14:15:08 | 14:33:33 | 18 min |
