# Experimentos de caos — 2026-12-05 -05

Contenedor `soporteia-api` bajo carga constante de k6 (PROFILE=steady). Herramienta: Pumba.

| Hora (Bogotá) | Desde el inicio | Evento |
|---|---|---|
| 18:47:45 | +0s | Inicio: 60 s de estado estable (línea base) |
| 18:48:45 | +60s | Observado (60s): sonda máx - s · sonda ok - % · p95 app - s · up mín - · 5xx app - · reinicios - |
| 18:48:45 | +60s | **E1 · Latencia de red (netem delay 300 ms ± 50 ms, 90 s)** — hipótesis: el cliente (k6 y la sonda) ve > 500 ms, pero el p95 que mide la app no cambia y no hay 5xx: la latencia de red solo se ve desde fuera |
| 18:50:29 | +164s | Observado (104s): sonda máx - s · sonda ok - % · p95 app - s · up mín - · 5xx app - · reinicios - |
| 18:50:30 | +165s | Recuperado; 90s de estado estable |
| 18:52:00 | +255s | **E2 · Pérdida de paquetes (netem loss 15 %, 90 s)** — hipótesis: las retransmisiones TCP suben la cola de latencia del cliente (p99) sin 5xx en la app; algunas solicitudes de k6 pueden fallar por tiempo |
| 18:53:42 | +357s | Observado (102s): sonda máx - s · sonda ok - % · p95 app - s · up mín - · 5xx app - · reinicios - |
| 18:53:42 | +357s | Recuperado; 90s de estado estable |
| 18:55:12 | +447s | **E3 · Proceso congelado (pause 30 s)** — hipótesis: Prometheus no puede raspar (up = 0) y la sonda falla; al reanudar, las solicitudes retenidas aparecen con ~30 s de latencia; no se pierde nada; InstanceDown (for: 1m) no llega a disparar |
| 18:55:54 | +489s | Observado (41s): sonda máx - s · sonda ok - % · p95 app - s · up mín - · 5xx app - · reinicios - |
| 18:55:54 | +489s | Recuperado; 90s de estado estable |
| 18:57:24 | +579s | **E4 · Crash del proceso (SIGKILL desde el host)** — hipótesis: la política restart: unless-stopped levanta la API en segundos sin intervención; se pierden los datos en memoria (los pedidos cambian de ID y k6 recibe 404) |
| 18:57:55 | +610s | Observado (30s): sonda máx - s · sonda ok - % · p95 app - s · up mín - · 5xx app - · reinicios - |
| 18:57:55 | +610s | Recuperado; 90s de estado estable |
| 18:59:25 | +700s | **E5 · Saturación de CPU (límite 0,05 CPU, 90 s)** — hipótesis: el p99 de 1 min y el CPU % del límite suben primero; el p95 supera 500 ms y dispara la alerta de latencia (y su correo) sin 5xx |
| 19:01:05 | +800s | Observado (100s): sonda máx - s · sonda ok - % · p95 app - s · up mín - · 5xx app - · reinicios - |
| 19:01:05 | +800s | Recuperado; 90s de estado estable |
| 19:02:35 | +890s | Fin de los experimentos |

## Observado (recalculado desde Prometheus)

En esta corrida las líneas "Observado" salieron en "-": la función `promql` del script tenía un error de sintaxis con Python 3.13 (ya corregido). Los valores se recalcularon después, consultando Prometheus con la misma ventana de cada experimento (de la inyección a la línea siguiente del informe).

| # | Experimento | Inicio | Sonda: latencia máx · éxito | p95 / p99 app | `up` mín | 5xx app | 404 app | Reinicios | CPU máx (núcleos) |
|---|---|---|---|---|---|---|---|---|---|
| E1 | Latencia de red (netem delay 300 ms ± 50 ms, 90 s) | 18:48:45 | 0.697 s · 100 % | 0.00957 s / 0.00997 s | 1 | 0 | 57.2 | 0 | 0.067 |
| E2 | Pérdida de paquetes (netem loss 15 %, 90 s) | 18:52:00 | 1.02 s · 100 % | 0.00962 s / 0.0157 s | 1 | 0 | 79.5 | 0 | 0.08 |
| E3 | Proceso congelado (pause 30 s) | 18:55:12 | 3.01 s · 25 % | 0.01 s / 0.0269 s | 0 | 0 | 10.5 | 0 | 0.085 |
| E4 | Crash del proceso (SIGKILL desde el host) | 18:57:24 | 0.0164 s · 83.3 % | 0.00952 s / 0.00992 s | 1 | 0 | 241 | 0 | 0.09 |
| E5 | Saturación de CPU (límite 0,05 CPU, 90 s) | 18:59:25 | 0.776 s · 100 % | 1.54 s / 2.93 s | 1 | 0 | 364 | 0 | 0.071 |

- E4: Docker registró el reinicio (`RestartCount` 1 → 2, arranque a las 18:57:24); `changes()` da 0 porque la ventana empieza justo en la inyección (el script ahora mira 15 s antes).
- Correos recibidos en Mailpit (hora de Bogotá): FIRING `SoporteIASyntheticAvailabilityBelowSLO` 18:56:38 (E3/E4), FIRING `SoporteIALatencyP95AboveSLO` 19:04 (E5, p95 en 5 min 997 ms), RESOLVED disponibilidad sintética 19:02:38.
- k6: 24 227 solicitudes, `http_req_failed` 5,26 %, p95 344 ms, checks 95,27 %.
