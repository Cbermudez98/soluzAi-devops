# Datos para el RCA (no es el RCA redactado)

Insumos para la sección de causas del post-mortem. Las cifras vienen de [`metricas.md`](metricas.md) y la secuencia de [`timeline.md`](timeline.md).

## Disparador

El despliegue de **SoporteIA v1.1.0** («nuevo clasificador de intención») a producción por rolling update, con la carga normal de 20 VU. Tres minutos después llegó el pico diario de tráfico (150 VU).

| | v1.0.1 (buena) | v1.1.0 (mala) |
|---|---|---|
| Commit | `a8ad7fc` (rama `feat/agent-quality-metrics`, PR #6) | `556ad57` (rama `incident/a2-bad-release`, **nunca se mergea**) |
| Imagen | `localhost:5001/soporteia-api:1.0.1` | `localhost:5001/soporteia-api:1.1.0` |
| Digest del manifiesto | `sha256:64ed05f5b774a241f66d6ee2815699b6e6387521c0df01c0e3de991d7b0d806b` | `sha256:6f3230542a6a72eb10aa6b6fa4fa2e3040e5a2caacb0203b44be06438da8b2e7` |
| ID de la imagen (config) | `sha256:dfb89d1951cb…` | `sha256:2d8b365244e9…` |

Ambas imágenes se construyeron con `git archive <commit> | docker build -` (el contexto es exactamente el commit, no el árbol de trabajo) y llevan las etiquetas OCI `org.opencontainers.image.version` y `org.opencontainers.image.revision`. Se desplegaron por digest.

## Causa raíz técnica

### Regresión 1 · rendimiento (la ven DevOps/SRE)

`SupportAgent.reply` llama en cada mensaje a `embed(text)`, la «inferencia» del nuevo clasificador: n-gramas de caracteres en `INFERENCE_LAYERS = 6000` capas, en Python puro.

- Costo medido fuera del clúster (un núcleo completo): **14–29 ms de CPU por mensaje**, proporcional al largo del mensaje. En v1.0.1 la respuesta completa del agente cuesta microsegundos.
- Python ejecuta ese trabajo con el GIL tomado, así que un solo proceso de uvicorn no aprovecha más de un núcleo. Además, el límite del contenedor es de **500m de CPU**: el CFS lo frena (*throttling*) en cuanto la demanda pasa de 0,5 núcleos.
- Con 20 VU, unos 12 mensajes de chat por segundo, la demanda cabe en el límite. Con 150 VU, unos 90 mensajes por segundo, la demanda supera varias veces el límite: se forma una cola en el threadpool, sube la latencia de **todas** las rutas (no solo `/chat`) y `/health` también se pone lento.

### Regresión 2 · calidad (solo la ve MLOps)

El «nuevo modelo» cambió su vocabulario y su prioridad de reglas, y sigue respondiendo **200 OK**:

| Cambio | Efecto | Ejemplo (frases de k6) | v1.0.1 → v1.1.0 |
|---|---|---|---|
| Se perdió «compra» del vocabulario de pedidos | pregunta de pedido → `unknown` | «¿Cuándo llega mi compra 1003?» | `order_status` → `unknown` |
| Las raíces de FAQ («envi», «enví») se evalúan **antes** que las palabras de pedido | pregunta de pedido → `faq` (responde tiempos de envío) | «¿Ya enviaron mi pedido 1003?» | `order_status` → `faq` |
| Se perdió «persona» del vocabulario de escalamiento | no escala | «Necesito hablar con una persona» | `escalation` → `unknown` |
| Se perdió «reclamo» | no escala, responde el estado del pedido | «Tengo un reclamo con mi pedido 1005» | `escalation` → `order_status` |

Con la mezcla de k6 (55 % / 15 % / 15 % / 15 % de plantillas de pedido; 4 plantillas de escalamiento con 25 % cada una), lo esperado es ~30 % de preguntas de pedido mal clasificadas y ~50 % de escalamientos perdidos. Lo medido: **29,1 %** de preguntas de pedido mal clasificadas y **48,5 %** de escalamientos perdidos en toda la exposición a v1.1.0 (ver `metricas.md`).

**El CI de GitHub Actions pasó en verde con v1.1.0** ([corrida en la rama `incident/a2-bad-release`](https://github.com/Cbermudez98/soluzAi-devops/actions/runs/47688507936): ruff, 92 pruebas, cobertura ≥ 90 %). El pipeline habría aprobado la versión: las pruebas del agente usan 5 frases fijas, ninguna cubre las plantillas que fallan y no hay prueba de rendimiento.

## Factores que contribuyeron

1. **Sin prueba de carga en el pipeline.** El CI corre pruebas unitarias, ruff y cobertura; k6 se corre a mano. Una etapa de rendimiento con el perfil de pico (o un canary con tráfico real) habría mostrado el costo de CPU de `/chat` antes de liberar.
2. **Sin evaluación de calidad del modelo antes de liberar.** No hay un conjunto de evaluación (*golden set*) con frases etiquetadas ni un umbral de exactitud por intención. Las pruebas unitarias del agente son 5 ejemplos.
3. **Límite de CPU de 500m con un solo proceso.** Es correcto para v1.0.x (≈10 % de uso en carga normal), pero no deja margen para un cambio de costo de 1000×.
4. **Una sola réplica y sin HPA.** El Deployment tiene `replicas: 1`; no hay autoescalado.
5. **Estado en memoria.** Las conversaciones viven en el proceso. Por eso no se puede escalar horizontalmente (cada réplica tendría otros datos) y cada pod nuevo, sea por despliegue, rollback o reinicio, **pierde todas las conversaciones**.
6. **Liveness probe con el timeout por defecto (1 s) y sin separar liveness de readiness.** Con saturación, `/health` tardó más de 1 s y el kubelet **reinició el contenedor 6 veces** (14:09:48–14:13:49). Cada reinicio dejó al Service sin endpoints (`connection refused`), perdió las conversaciones y volvió a sembrar la base, con IDs nuevos que causaron 404. Una regresión de *latencia* se convirtió así en una de *disponibilidad*.
7. **El despliegue coincidió con el pico de tráfico** y no hubo despliegue progresivo (canary o *blue/green*): el 100 % del tráfico pasó a v1.1.0 en cuanto el pod nuevo estuvo listo.
8. **Sin SLI de calidad del agente con alerta.** La fila "Calidad del agente" del dashboard muestra el cambio, pero no hay regla que avise. Sin *ground truth* en producción, una alerta tendría que vigilar desvíos de distribución (p. ej. % `unknown` > 2× la línea base).
9. **El SLI de disponibilidad de la app no ve los timeouts ni las conexiones rechazadas.** La app no devolvió **ningún 5xx** (disponibilidad según la app: 100 %). Las 1 803 solicitudes sin respuesta murieron con los reinicios o nunca llegaron. Solo las vieron la sonda (13 % de éxito) y k6 (≈ 10 % fallidas). Sin la sonda, el burn rate habría marcado 0x.
10. **El rolling update no drena conexiones.** Hubo 11 `connection refused` a las 14:06:37, en el traspaso de v1.0.1 a v1.1.0, y otros más en el rollback: el pod viejo termina antes de que el Service deje de enviarle tráfico. Falta un `preStop` (p. ej. `sleep 5`) y `terminationGracePeriodSeconds`.
11. **La señal temprana existía, pero no avisaba.** `CPUThrottlingHigh` (regla por defecto de Kubernetes) pasó a *pending* hacia las 14:07, un minuto después del despliegue y 3 min antes del pico. Tiene `for: 15m` y severidad `info`: disparó a las 14:33:30 y no notifica.
12. **Capacidad justa también para v1.0.1.** Tras el rollback, el pico **sostenido** de 150 VU llevó a v1.0.1 al 99–100 % de CPU y la latencia volvió a pasar el SLO (14:19:38–14:27:08, alerta de latencia de nuevo en firing a las 14:23:28, sin fallas). La memoria llegó a 215 MiB de 256 porque las conversaciones se acumulan sin límite. El rollback mitiga la regresión, pero **no da capacidad**: el sistema no puede escalar horizontalmente por el estado en memoria.

## Controles que sí funcionaron

- **Rolling update con `maxUnavailable: 0`.** El pod viejo siguió atendiendo hasta que el nuevo estuvo listo (con la salvedad del drenado, factor 10). En la preparación también se comprobó que una imagen que no se puede descargar no causa caída: el pod nuevo queda en `ErrImagePull` y el viejo sigue sirviendo.
- **Artefactos inmutables por digest y `change-cause`.** `kubectl rollout history` muestra la revisión 7 (v1.1.0 `@sha256:6f323054…`) y la 8 (v1.0.1 `@sha256:64ed05f5…`). `kubectl rollout undo` volvió al mismo digest de v1.0.1 **en 6 s**, sin reconstruir ni buscar la imagen. El rollback fue la parte más rápida del incidente; lo más lento fue la detección (4 min 11 s) y el triage (4 min).
- **Sonda externa (blackbox) y su SLI de burn rate.** Fue la primera alerta en firing (`SoporteIASyntheticAvailabilityBelowSLO`, 14:10:42, 71 s después del inicio del impacto) y la que hizo disparar `SoporteIAErrorBudgetBurnFast` (14:13:08, 35,44x en 1 h). El SLI de la app, en cambio, marcó 0x.
- **Alertmanager → Mailpit.** El correo critical llegó en ≤ 5 s después de cada *firing*, y también los RESOLVED. Las 11 notificaciones están en la captura 09.
- **Alerta de latencia (p95 > 500 ms).** Disparó a las 14:11:40 y volvió a disparar con la recaída de capacidad: no depende de la versión.
- **Burn rate lento (ticket).** Disparó a las 14:25:36, cuando ya no había que despertar a nadie: el diseño de ventanas múltiples funcionó como se esperaba.
- **La anotación *Despliegue / rollback*** del dashboard pone T0 en la misma línea de tiempo que la latencia, y **`soporteia_build_info{version}`** confirmó que atendía 1.1.0. Con eso el triage descartó la infraestructura.
- **Logs en Loki** con `handler`, `status` y `duration_ms`: 404 que tardaban 1,5–2 s y huecos en los logs en cada reinicio.
- **Checks de contenido de k6 con *ground truth*** (`intent_correct`, `escalation_missed`) y la **fila "Calidad del agente"**: son las únicas señales que vieron la regresión de calidad. Ninguna está conectada a una alerta.
