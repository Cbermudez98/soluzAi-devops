# Métricas medidas del incidente (6 dic 2026, kind)

Todas las cifras son **medidas**, no estimadas: salen de Prometheus (kube-prometheus-stack en kind), del resumen de k6 y de `datos/eventos.log`. Las horas son de Bogotá (UTC−5). El cálculo es reproducible con `python3 docs/incidente-a2/medir.py`, que deja todo en [`datos/medicion.json`](datos/medicion.json).

**Notas sobre la precisión**
- Los conteos de Prometheus usan `increase()`, que extrapola un poco al borde de la ventana; por eso algunas cifras no son enteras. Se redondean.
- Para las solicitudes fallidas se usa el conteo exacto de los logs de k6 (una línea por falla).
- Las percentiles de k6 que llegan por remote write son acumuladas desde el inicio de la prueba, así que **por fase se usa el histograma de la app** y para el total, el resumen final de k6.

## 1. Tiempos

| Hito | Hora | Fuente |
|---|---|---|
| Despliegue de v1.1.0 (T0, `kubectl set image` por digest) | **14:06:31** | eventos.log |
| Pod de v1.1.0 listo, rollout terminado | 14:06:37 | eventos.log |
| k6 sube al pico (20 → 150 VU) | 14:09:01 | eventos.log |
| **Inicio del impacto** (primer p95 de 1 min > 500 ms con fallas en el cliente) | **14:09:31** | Prometheus (`medir.py`) |
| Primeras alertas de SoporteIA en *pending* (latencia y sonda) | 14:09:43 | Prometheus `/api/v1/alerts` |
| **Primera alerta en *firing*** (`SoporteIASyntheticAvailabilityBelowSLO`, critical) | **14:10:42** | eventos.log |
| Primer correo en Mailpit (FIRING, critical) | 14:10:44 | Mailpit (`Created`) |
| Decisión de rollback | **14:14:42** | eventos.log |
| `kubectl rollout undo` → rollout terminado | 14:14:42 → **14:14:48** | eventos.log |
| **Recuperación** (p95 de 1 min < 500 ms y sonda OK, sostenido 60 s) | **14:15:08** | eventos.log |
| Recaída por capacidad de v1.0.1 bajo el pico (p95 de 1 min > 500 ms) | 14:19:38 → 14:27:08 | Prometheus |
| Fin de k6 | 14:33:33 | pod de k6 |

| Indicador | Definición | Valor |
|---|---|---|
| **Duración del incidente (impacto)** | inicio del impacto → recuperación | **5 min 37 s** (14:09:31 → 14:15:08) |
| Exposición a v1.1.0 (impacto de calidad) | v1.1.0 lista → rollback terminado | **8 min 11 s** (14:06:37 → 14:14:48) |
| **MTTD** | despliegue → primera alerta *firing* | **4 min 11 s** |
| MTTD desde el impacto | inicio del impacto → primera *firing* | 1 min 11 s (12 s hasta la primera *pending*) |
| **MTTA / tiempo a la decisión** | primera *firing* → decisión de rollback (triage) | **4 min 00 s** |
| Despliegue → decisión de rollback | | 8 min 11 s |
| Duración del rollback | `rollout undo` → rollout terminado | **6 s** (pod de v1.0.1 listo a los 9 s) |
| **MTTR** | inicio del impacto → recuperación | **5 min 37 s** |
| MTTR desde la alerta | primera *firing* → recuperación | 4 min 26 s |

## 2. Solicitudes y fallas

| | Línea base v1.0.1 | v1.1.0, carga normal | **Incidente** (14:09:31–14:15:08) | Toda la corrida k6 |
|---|---|---|---|---|
| Solicitudes (k6) | 10 741 | 4 888 | **≈ 17 200** | **184 407** |
| Solicitudes atendidas por la app (`/api/v1`) | 10 095 | 4 526 | ≈ 12 245 | ≈ 170 090 |
| **Fallidas sin respuesta** (k6, estado 0) | 0 | 11 (`connection refused` en el rolling update, 14:06:37) | **1 792** | **1 803** |
| · timeout del cliente (10 s) | 0 | 0 | | **1 529** |
| · conexión rechazada (sin endpoints listos) | 0 | 11 | | **247** |
| · conexión reiniciada | 0 | 0 | | **27** |
| 404 por pérdida de estado (pod nuevo, IDs nuevos) | 0 | ≈ 225 | ≈ 1 650 | **2 041** |
| 5xx de la app | 0 | 0 | **0** | **0** |
| % fallidas (solo estado 0) | 0 % | 0,2 % | **≈ 10,4 %** | 0,98 % |
| % fallidas (estado 0 + 404 por pérdida de estado) | 0 % | ≈ 4,8 % | **≈ 20 %** | **2,08 %** (`http_req_failed` de k6) |

Fallas por minuto (estado 0, logs de k6): 14:06 → 11 · 14:09 → 127 · 14:10 → 182 · 14:11 → 173 · 14:12 → 526 · 14:13 → 459 · 14:14 → 325. Después del rollback (14:14:48): **0**.

## 3. Latencia y saturación por fase (histograma de la app)

| Fase | p50 | p95 | p99 | p95 de 1 min máx. | CPU % del límite (prom. / máx.) | Throttling máx. | In-flight máx. | Reinicios | Réplicas disp. mín. |
|---|---|---|---|---|---|---|---|---|---|
| Línea base v1.0.1 (20 VU) | 5 ms | **10 ms** | 17 ms | 10 ms | 17 % / 20 % | 0 % | 0 | 0 | 1 |
| v1.1.0, carga normal (20 VU) | 38 ms | **278 ms** | 414 ms | 283 ms | 66 % / 86 % | 66 % | 4 | 0 | 1 |
| **Incidente** v1.1.0 + pico (150 VU) | 647 ms | **6,38 s** | **9,28 s** | **9,53 s** | 62 % / 97 % ¹ | **99 %** | **136** | **6** | **0** |
| v1.0.1 tras el rollback, pico (14:15:08–14:19:38) | 8 ms | 290 ms | 499 ms | 488 ms | 70 % / 96 % | — | 46 | 0 | 1 |
| Recaída v1.0.1, pico (14:19:38–14:27:08) | 435 ms | **1,53 s** | 2,71 s | 2,56 s | **99 % / 100 %** | 100 % | 115 | 0 | 1 |
| Post-recuperación, carga normal (14:27–14:33) | 7 ms | 187 ms | 292 ms | 790 ms ² | 48 % / 80 % | 68 % | 10 | 0 | 1 |

¹ El promedio baja porque el pod pasó parte del tiempo reiniciándose (sin CPU que medir).
² Es la cola de la recaída al principio de la ventana.

- k6 en toda la corrida: p50 59 ms · p95 **1,54 s** · p99 3,11 s · máx. 10 s (el timeout). Las solicitudes exitosas solas: p95 1,38 s.
- **Memoria**: 54 MiB en la línea base. Después, el pod de v1.0.1 llegó a **215 MiB de 256 MiB (84 %)** a las 14:33, porque las conversaciones se acumulan en memoria. Con un pico más largo habría terminado en OOM kill.
- **Reinicios**: 6, todos en el pod de v1.1.0 (`soporteia-api-66ddf99bc6-qb8cc`), entre 14:09:48 y 14:13:49. La liveness probe (`/health`, timeout de 1 s por defecto) fallaba por la saturación y el kubelet mataba el contenedor; cada reinicio dejaba al Service **sin endpoints listos** (réplicas disponibles = 0) y volvía a sembrar la base en memoria.

## 4. Error budget, burn rate y disponibilidad

SLO: 99,5 % de disponibilidad en 30 días, es decir, un presupuesto del 0,5 % de las solicitudes o del tiempo.

| Observador | Disponibilidad en el incidente | Disponibilidad en toda la corrida (32,5 min) | Burn rate máx. 5 min | Burn rate máx. 1 h | **Presupuesto mensual consumido** |
|---|---|---|---|---|---|
| **App** (`http_5xx`: no-5xx / total) | **100 %** | 100 % | **0x** | **0x** | **0 %** |
| **Sonda externa** (blackbox a `/health` por el Service) | **13,0 %** | 84,6 % (dashboard: 85,29 %) | **190x** | **46x** | **2,26 %** en el incidente (2,37 % en toda la exposición a v1.1.0) |
| **k6** (cliente; estado 0) | **89,6 %** | 99,02 % | ≈ 21x de prom. en el incidente | — | **0,28 %** por tiempo · **0,37 %** por solicitudes (1 803 de un presupuesto mensual de ≈ 484 600) |
| k6 contando los 404 por pérdida de estado | ≈ 80 % | 97,92 % | | | ≈ 0,79 % por solicitudes |

Cálculos:
- **Presupuesto por tiempo** = (tasa de error / 0,005) × (duración / 30 días).
- **Presupuesto por solicitudes**: el tráfico mensual se extrapola de la línea base (37,4 req/s × 30 días ≈ 96,9 M solicitudes; 0,5 % ≈ 484 600 solicitudes malas permitidas).
- **Lectura**: en 5,6 min se gastó **≈ 2,3 % del presupuesto mensual según la sonda**, el equivalente a ~16 h de presupuesto a ritmo normal (1x). La alerta rápida (`ErrorBudgetBurnFast`, 14,4x en 1 h y en 5 min) disparó por el SLI de la sonda, con un burn rate en 1 h de 35,44x según el correo. **El SLI de la app nunca se movió**: la app no devolvió ningún 5xx; las solicitudes que no alcanzó a atender desaparecieron con los reinicios.

## 5. Regresión de calidad (MLOps)

*Ground truth* de k6: cada mensaje lleva la intención correcta. Las tasas de una ventana se calculan con el gauge acumulado de k6 y el contador de respuestas 200.

| | v1.0.1 (línea base) | **v1.1.0 (toda la exposición)** | v1.1.0 solo con carga normal | v1.0.1 después del rollback |
|---|---|---|---|---|
| Preguntas de pedido bien clasificadas | **100 %** (2 861) | **70,9 %** (4 127) → **29,1 % mal** | 72,5 % (1 351) | 100 % (33 950) |
| Escalamientos perdidos | **0 %** (1 012) | **48,5 %** (1 355) | 44,2 % (412) | 0 % (11 914) |
| FAQ bien clasificadas | 100 % | 100 % (1 523) | 100 % | 100 % |

Distribución de intenciones según la app (`soporteia_agent_intents_total`, todo lo que atendió cada versión):

| Intención | v1.0.1 (línea base) | v1.1.0 |
|---|---|---|
| `order_status` | 57,1 % | 45,2 % |
| `faq` | 22,8 % | 29,6 % |
| `escalation` (= % de escalamiento) | **20,2 %** | **10,9 %** |
| `unknown` | **0 %** | **14,3 %** |

- Resumen final de k6: `intent_correct` **97,79 %** (1 857 respuestas 200 con intención equivocada en toda la corrida) y `escalation_missed` **3,91 %** (657 escalamientos perdidos), todos de v1.1.0.
- **¿Alguna alerta la detectó?** **No.** Ninguna regla de Prometheus mira la calidad, y las 6 alertas de SoporteIA que dispararon lo hicieron por latencia y disponibilidad. Si v1.1.0 hubiera sido rápida, la regresión habría seguido en producción: con carga normal (14:06:37–14:09:01) todos los SLO estaban en verde (p95 278 ms, 0 fallas, sonda 100 %) **mientras el 27,5 % de las preguntas de pedido y el 44 % de los escalamientos salían mal**. Solo la mostraron los checks de k6 y la fila "Calidad del agente" del dashboard, que no tiene alertas.

## 6. Usuarios y conversaciones afectados (aproximado)

| Efecto | Cantidad |
|---|---|
| Usuarios concurrentes en el pico | 150 (VU de k6) |
| Mensajes que atendió v1.1.0 | 5 765 |
| Respuestas 200 con intención equivocada (pedido → `unknown`/`faq`) | **≈ 1 200** |
| Escalamientos a una persona perdidos | **657** |
| Mensajes al agente que fallaron (sin respuesta o error) | 799 (530 de pedido + 164 de escalamiento + 105 de FAQ) |
| Solicitudes sin respuesta (todas las rutas) | 1 803 |
| Conversaciones en memoria perdidas al desplegar v1.1.0 | **4 545** (contadas a las 14:06:31) |
| Conversaciones perdidas en los 6 reinicios y en el rollback | sin dato: el conteo previo al rollback falló porque el pod no respondía |
| **Conversaciones con mala experiencia** (equivocadas + escalamiento perdido + fallidas) | **≈ 2 650**, más las 4 545 perdidas al desplegar |

## 7. Alertas: qué disparó y cuándo

| Alerta | Pending | Firing | Correo FIRING | Resuelta |
|---|---|---|---|---|
| `SoporteIASyntheticAvailabilityBelowSLO` (critical) | 14:09:43 | **14:10:42** | 14:10:44 | 14:19:43 (correo 14:19:44) |
| `SoporteIALatencyP95AboveSLO` (warning) | 14:09:43 | 14:11:40 | 14:11:49 | 14:17:24 (correo 14:17:49) |
| `SoporteIAErrorBudgetBurnFast` (critical, SLI `probe`) | 14:11:05 | 14:13:08 | 14:13:08 | 14:19:38 (correo 14:20:08) |
| `SoporteIAInstanceDown` (critical) | 14:09:58 (intermitente) | 14:13:44 | 14:13:44 | 14:14:56 (correo 14:14:44) |
| `SoporteIAErrorBudgetBurnSlow` (warning) | 14:10:34 | **14:25:36** (tarde, por diseño: ventanas de 6 h y 30 min) | 14:25:43 | seguía activa al terminar |
| `SoporteIALatencyP95AboveSLO`, 2.ª vez (recaída v1.0.1) | 14:21:25 | 14:23:28 | 14:23:34 | 14:31:09 (correo 14:31:34) |
| `SoporteIAAvailabilityBelowSLO` / `SoporteIA5xxRateAboveSLO` | — | **nunca** (no hubo 5xx) | — | — |
| `KubePodCrashLooping` (k8s) | 14:12:37 | no llegó (resuelta 14:19:53) | — | — |
| `CPUThrottlingHigh` (k8s, `info`, `for: 15m`) | **≈ 14:07** | 14:33:30 | (no notifica: `info`) | — |
