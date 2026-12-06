"""Coherencia de la configuración de monitoreo versionada (dashboard, reglas y manifiestos).

El ConfigMap y la PrometheusRule de Kubernetes se generan con monitoring/k8s/render-manifests.sh
a partir de las fuentes de Docker Compose; si alguien edita una fuente y no regenera, falla aquí.
"""

import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
MONITORING = ROOT / "monitoring"
DASHBOARD = MONITORING / "grafana/dashboards/soporteia-golden-signals.json"
RULES_DIR = MONITORING / "prometheus/rules"
RULE_FILES = sorted(RULES_DIR.glob("*.yml"))


def load_yaml(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def dashboard():
    return json.loads(DASHBOARD.read_text(encoding="utf-8"))


def test_dashboard_uses_the_provisioned_datasources(dashboard):
    variables = {v["name"]: v for v in dashboard["templating"]["list"]}
    by_type = {}
    for name, file in (("datasource", "prometheus.yml"), ("logs", "loki.yml")):
        provisioned = load_yaml(MONITORING / "grafana/provisioning/datasources" / file)
        source = provisioned["datasources"][0]
        assert variables[name]["current"]["value"] == source["uid"]
        assert variables[name]["query"] == source["type"]
        by_type[source["type"]] = "${" + name + "}"
    for panel in dashboard["panels"]:
        if panel["type"] != "row":
            assert panel["datasource"]["uid"] == by_type[panel["datasource"]["type"]], panel[
                "title"
            ]


def test_dashboard_covers_every_golden_signal_row(dashboard):
    rows = [p["title"] for p in dashboard["panels"] if p["type"] == "row"]
    for signal in (
        "Resumen SLO",
        "Tráfico",
        "Latencia",
        "Errores",
        "Saturación",
        "Infra",
        "Logs",
        "Calidad del agente",
    ):
        assert any(r.startswith(signal) for r in rows), signal


def test_dashboard_panels_have_unique_ids_and_queries(dashboard):
    panels = [p for p in dashboard["panels"] if p["type"] != "row"]
    ids = [p["id"] for p in dashboard["panels"]]
    assert len(ids) == len(set(ids))
    for panel in panels:
        assert panel["targets"] and all(t["expr"].strip() for t in panel["targets"]), panel["title"]


def test_configmap_embeds_the_same_dashboard(dashboard):
    configmap = load_yaml(MONITORING / "k8s/dashboard-configmap.yaml")
    assert configmap["metadata"]["labels"]["grafana_dashboard"] == "1"
    assert json.loads(configmap["data"]["soporteia-golden-signals.json"]) == dashboard


def test_prometheusrule_matches_compose_rules():
    rule = load_yaml(MONITORING / "k8s/prometheusrule.yaml")
    groups = [g for path in RULE_FILES for g in load_yaml(path)["groups"]]
    assert rule["spec"]["groups"] == groups


def test_every_alert_is_actionable():
    groups = [g for path in RULE_FILES for g in load_yaml(path)["groups"]]
    for group in groups:
        for rule in group["rules"]:
            if "alert" in rule:
                assert rule["labels"]["severity"] in {"critical", "warning"}, rule["alert"]
                assert rule["annotations"]["summary"], rule["alert"]
                assert rule["annotations"]["description"], rule["alert"]


def test_servicemonitor_targets_the_chart_service():
    monitor = load_yaml(MONITORING / "k8s/servicemonitor.yaml")
    service = load_yaml(ROOT / "k8s/service.yaml")
    assert monitor["spec"]["selector"]["matchLabels"] == service["spec"]["selector"]
    assert monitor["spec"]["endpoints"][0]["port"] == service["spec"]["ports"][0]["name"]


def test_compose_api_mimics_kubernetes_limits():
    api = load_yaml(MONITORING / "docker-compose.yml")["services"]["api"]
    container = load_yaml(ROOT / "k8s/deployment.yaml")["spec"]["template"]["spec"]["containers"][0]
    assert api["cpus"] * 1000 == int(container["resources"]["limits"]["cpu"].removesuffix("m"))
    assert api["mem_limit"] == container["resources"]["limits"]["memory"].removesuffix("Mi") + "m"
