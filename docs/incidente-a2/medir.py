#!/usr/bin/env python3
# ruff: noqa: E501  (consultas PromQL: partirlas las hace ilegibles)
"""Mide el incidente A2 por fases a partir de datos/eventos.log y de Prometheus (kind).

    python3 docs/incidente-a2/medir.py            # PROM=http://localhost:9091 por defecto

Escribe datos/medicion.json; metricas.md se redacta con esos números.
Los k6_*_rate del remote write son la tasa acumulada desde el inicio de k6, así que la tasa de
una ventana se reconstruye con el contador de solicitudes 200 del mismo tipo:
  tasa_ventana = (r(t2)·n(t2) − r(t1)·n(t1)) / (n(t2) − n(t1)).
"""

import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / "datos"
PROM = os.environ.get("PROM", "http://localhost:9091")
BOGOTA = timezone(timedelta(hours=-5))
API = 'job="soporteia-api",handler=~"/api/v1/.*"'
POD = 'namespace="soporteia",container="api"'
SLO_BUDGET = 0.005
MONTH_S = 30 * 24 * 3600


def query(expr: str, at: float):
    url = f"{PROM}/api/v1/query?" + urllib.parse.urlencode({"query": expr, "time": at})
    with urllib.request.urlopen(url, timeout=60) as response:
        body = json.load(response)
    if body["status"] != "success":
        raise RuntimeError(f"{expr}: {body}")
    return body["data"]["result"]


def scalar(expr: str, at: float) -> float | None:
    result = query(expr, at)
    if not result:
        return None
    value = float(result[0]["value"][1])
    return None if value != value else value  # NaN -> None


def by_label(expr: str, at: float, label: str) -> dict[str, float]:
    return {r["metric"].get(label, ""): float(r["value"][1]) for r in query(expr, at)}


def range_query(expr: str, start: float, end: float, step: int = 15):
    params = {"query": expr, "start": start, "end": end, "step": step}
    url = f"{PROM}/api/v1/query_range?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=60) as response:
        result = json.load(response)["data"]["result"]
    return [(float(t), float(v)) for t, v in result[0]["values"]] if result else []


def parse_events() -> dict[str, float]:
    events: dict[str, float] = {}
    alerts: dict[str, float] = {}
    patterns = {
        "k6_start": r"FASE 0 · k6 arranca",
        "deploy": r"T0 DESPLIEGUE",
        "deploy_done": r"rollout de v1\.1\.0 terminado",
        "peak_start": r"FASE 2 · k6 empieza a subir",
        "peak_full": r"FASE 2 · pico de 150 VU",
        "detected": r"FASE 3 · DETECCIÓN",
        "triage": r"FASE 4 · TRIAGE inicia",
        "decision": r"DECISIÓN DE ROLLBACK",
        "undo": r"rollout undo ejecutado",
        "rollback_done": r"rollback terminado",
        "recovered_logged": r"FASE 6 · RECUPERACIÓN",
        "k6_end": r"FASE 7 · k6 terminó",
    }
    for line in (DATA / "eventos.log").read_text(encoding="utf-8").splitlines():
        stamp, _, text = line.partition(" | ")
        ts = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").replace(tzinfo=BOGOTA).timestamp()
        for key, pattern in patterns.items():
            if key not in events and re.search(pattern, text):
                events[key] = ts
        if key_match := re.search(r"RECUPERACIÓN: .* desde \S+ (\d\d:\d\d:\d\d)", text):
            day = stamp.split()[0]
            events["recovered"] = (
                datetime.strptime(f"{day} {key_match.group(1)}", "%Y-%m-%d %H:%M:%S")
                .replace(tzinfo=BOGOTA)
                .timestamp()
            )
        if alert := re.search(r"ALERTA (\S+) -> (pending|firing)", text):
            alerts.setdefault(f"{alert.group(1)}:{alert.group(2)}", ts)
        if mail := re.search(r"CORREO en Mailpit: \[FIRING[^\]]*\] (\S+)", text):
            alerts.setdefault(f"{mail.group(1)}:correo", ts)
    events["alerts"] = alerts  # type: ignore[assignment]
    return events


def impact_start(after: float, until: float) -> float | None:
    """Primer instante tras el despliegue en que el cliente ve fallas o el p95 de 1 min > 500 ms."""
    p95 = range_query(
        f"histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket{{{API}}}[1m])))",
        after,
        until,
    )
    failed = range_query(
        'sum(increase(k6_failed_requests_total{testid="incidente-a2"}[30s])) or vector(0)',
        after,
        until,
    )
    candidates = [t for t, v in p95 if v > 0.5][:1] + [t for t, v in failed if v > 0][:1]
    return min(candidates) if candidates else None


def window_rate(metric: str, expected: str, request_name: str, start: float, end: float):
    counter = f'sum(k6_http_reqs_total{{testid="incidente-a2",name="{request_name}",status="200"}})'
    rate = f'k6_{metric}_rate{{testid="incidente-a2"{expected}}}'
    n1, n2 = scalar(counter, start) or 0, scalar(counter, end) or 0
    r1, r2 = scalar(rate, start) or 0, scalar(rate, end) or 0
    if n2 - n1 <= 0:
        return None, 0
    return (r2 * n2 - r1 * n1) / (n2 - n1), round(n2 - n1)


def measure(name: str, start: float, end: float) -> dict:
    d = max(int(end - start), 60)
    w = f"{d}s"
    sub = f"[{w}:15s]"
    cpu = f"sum(rate(container_cpu_usage_seconds_total{{{POD}}}[1m])) / 0.5 * 100"
    k6 = 'testid="incidente-a2"'
    m: dict = {"ventana": name, "desde": fmt(start), "hasta": fmt(end), "duracion_s": d}
    m["app_solicitudes"] = scalar(f"sum(increase(http_requests_total{{{API}}}[{w}]))", end)
    m["app_5xx"] = scalar(
        f'sum(increase(http_requests_total{{{API},status=~"5.."}}[{w}])) or vector(0)', end
    )
    m["app_499"] = scalar(
        f'sum(increase(http_requests_total{{{API},status="499"}}[{w}])) or vector(0)', end
    )
    for q in (0.5, 0.95, 0.99):
        m[f"app_p{int(q * 100)}_s"] = scalar(
            f"histogram_quantile({q}, sum by (le) (increase(http_request_duration_seconds_bucket{{{API}}}[{w}])))",
            end,
        )
    m["app_p95_1m_max_s"] = scalar(
        f"max_over_time((histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket{{{API}}}[1m])))){sub})",
        end,
    )
    m["k6_solicitudes"] = scalar(f"sum(increase(k6_http_reqs_total{{{k6}}}[{w}]))", end)
    m["k6_status"] = by_label(
        f"sum by (status) (increase(k6_http_reqs_total{{{k6}}}[{w}]))", end, "status"
    )
    m["k6_fallas_por_tipo"] = by_label(
        f"sum by (kind) (increase(k6_failed_requests_total{{{k6}}}[{w}]))", end, "kind"
    )
    # Las tendencias de k6 llegan en segundos, una serie por solicitud nombrada.
    m["k6_p95_max_s"] = scalar(f"max(max_over_time(k6_http_req_duration_p95{{{k6}}}{sub}))", end)
    m["k6_max_s"] = scalar(f"max(max_over_time(k6_http_req_duration_max{{{k6}}}{sub}))", end)
    m["cpu_pct_limite_avg"] = scalar(f"avg_over_time(({cpu}){sub})", end)
    m["cpu_pct_limite_max"] = scalar(f"max_over_time(({cpu}){sub})", end)
    m["throttling_max"] = scalar(
        f"max_over_time((sum(rate(container_cpu_cfs_throttled_periods_total{{{POD}}}[1m])) / sum(rate(container_cpu_cfs_periods_total{{{POD}}}[1m]))){sub})",
        end,
    )
    m["inflight_max"] = scalar(
        f'max_over_time(sum(http_requests_in_progress{{job="soporteia-api"}}){sub})', end
    )
    m["reinicios"] = scalar(
        f"sum(increase(kube_pod_container_status_restarts_total{{{POD}}}[{w}])) or vector(0)", end
    )
    m["replicas_disponibles_min"] = scalar(
        f'min_over_time(kube_deployment_status_replicas_available{{namespace="soporteia",deployment="soporteia-api"}}{sub})',
        end,
    )
    m["sonda_exito"] = scalar(f'avg_over_time(probe_success{{job="blackbox"}}[{w}])', end)
    for sli in ("http_5xx", "probe"):
        for win in ("5m", "1h"):
            m[f"burn_{sli}_{win}_max"] = scalar(
                f'max_over_time(slo:error_ratio:rate{win}{{sli="{sli}"}}{sub}) / {SLO_BUDGET}', end
            )
    # Disponibilidad y presupuesto según cada observador
    total, bad5 = m["app_solicitudes"] or 0, m["app_5xx"] or 0
    m["disp_app"] = 1 - bad5 / total if total else None
    k6_total = m["k6_solicitudes"] or 0
    k6_bad = sum(v for s, v in m["k6_status"].items() if s == "0" or s.startswith("5"))
    m["k6_fallidas"] = k6_bad
    m["k6_404"] = m["k6_status"].get("404", 0)
    m["disp_k6"] = 1 - k6_bad / k6_total if k6_total else None
    for label, ratio in (
        ("app", 1 - (m["disp_app"] or 1)),
        ("sonda", 1 - (m["sonda_exito"] or 1)),
        ("k6", 1 - (m["disp_k6"] or 1)),
    ):
        m[f"presupuesto_consumido_pct_{label}"] = ratio / SLO_BUDGET * d / MONTH_S * 100
    # Calidad (ground truth de k6)
    for metric, expected, req in (
        ("intent_correct", ',expected="order_status"', "POST /chat (estado de pedido)"),
        ("intent_correct", ',expected="escalation"', "POST /chat (escalamiento)"),
        ("intent_correct", ',expected="faq"', "POST /chat (FAQ)"),
        ("escalation_missed", "", "POST /chat (escalamiento)"),
    ):
        rate, n = window_rate(metric, expected, req, start, end)
        key = f"{metric}{expected.split('=')[-1].strip(chr(34)) if expected else ''}"
        m[f"calidad_{key}"] = {"tasa": rate, "respuestas_200": n}
    m["intenciones_app"] = {
        f"{r['metric']['version']}/{r['metric']['intent']}": float(r["value"][1])
        for r in query(
            f'sum by (version, intent) (increase(soporteia_agent_intents_total{{job="soporteia-api"}}[{w}]))',
            end,
        )
    }
    m["escalamientos_app"] = by_label(
        f'sum by (version) (increase(soporteia_agent_escalations_total{{job="soporteia-api"}}[{w}]))',
        end,
        "version",
    )
    return m


def fmt(ts: float) -> str:
    return datetime.fromtimestamp(ts, BOGOTA).strftime("%H:%M:%S")


def main() -> int:
    ev = parse_events()
    alerts = ev.pop("alerts")
    impact = impact_start(ev["deploy"], ev["rollback_done"])
    ev["impact_start"] = impact
    recovered = ev.get("recovered", ev.get("recovered_logged"))
    relapse = [
        t
        for t, v in range_query(
            f"histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket{{{API}}}[1m])))",
            recovered + 60,
            ev["k6_end"],
        )
        if v > 0.5
    ]
    if relapse:
        ev["relapse_start"], ev["relapse_end"] = relapse[0], relapse[-1]
    windows = {
        "linea_base_v1.0.1": (ev["k6_start"] + 60, ev["deploy"]),
        "v1.1.0_carga_normal": (ev["deploy_done"], ev["peak_start"]),
        "incidente_impacto": (impact, recovered),
        "exposicion_v1.1.0": (ev["deploy_done"], ev["rollback_done"]),
        "post_recuperacion_pico": (recovered, ev["k6_start"] + 25 * 60),
        "recaida_capacidad_v1.0.1": (
            ev.get("relapse_start", recovered),
            ev.get("relapse_end", recovered + 60),
        ),
        "estable_v1.0.1_pico": (recovered, ev.get("relapse_start", ev["k6_start"] + 25 * 60)),
        "post_recuperacion_normal": (ev["k6_start"] + 26 * 60, ev["k6_end"] - 30),
        "k6_completo": (ev["k6_start"], ev["k6_end"]),
    }
    result = {
        "eventos": {k: fmt(v) for k, v in ev.items() if v},
        "alertas": {k: fmt(v) for k, v in sorted(alerts.items(), key=lambda kv: kv[1])},
        "tiempos_s": {
            "MTTD_despliegue_a_firing": ev["detected"] - ev["deploy"],
            "MTTD_inicio_impacto_a_firing": ev["detected"] - impact,
            "MTTA_firing_a_decision_rollback": ev["decision"] - ev["detected"],
            "despliegue_a_decision_rollback": ev["decision"] - ev["deploy"],
            "rollback_duracion": ev["rollback_done"] - ev["undo"],
            "MTTR_inicio_impacto_a_recuperacion": recovered - impact,
            "MTTR_firing_a_recuperacion": recovered - ev["detected"],
            "exposicion_v1.1.0": ev["rollback_done"] - ev["deploy_done"],
        },
        "ventanas": {name: measure(name, s, e) for name, (s, e) in windows.items()},
    }
    (DATA / "medicion.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    print(
        json.dumps(
            {k: result[k] for k in ("eventos", "alertas", "tiempos_s")},
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
