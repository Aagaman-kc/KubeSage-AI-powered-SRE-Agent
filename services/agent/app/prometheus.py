"""Prometheus HTTP API queries."""
import logging
import time

import httpx

from . import config

logger = logging.getLogger(__name__)


def _query(promql: str) -> list[dict]:
    """Instant query at 'now'."""
    r = httpx.get(
        f"{config.PROMETHEUS_URL}/api/v1/query",
        params={"query": promql},
        timeout=10.0,
    )
    r.raise_for_status()
    return r.json()["data"]["result"]


def _query_range(promql: str, minutes_back: int = 15) -> list[dict]:
    """Range query over the last N minutes."""
    end = time.time()
    start = end - (minutes_back * 60)
    r = httpx.get(
        f"{config.PROMETHEUS_URL}/api/v1/query_range",
        params={"query": promql, "start": start, "end": end, "step": "15s"},
        timeout=10.0,
    )
    r.raise_for_status()
    return r.json()["data"]["result"]


def get_pod_memory_series(pod_name: str, minutes_back: int = 15) -> dict:
    """Memory usage over time — the 'smoking gun' curve."""
    promql = (
        f'container_memory_working_set_bytes'
        f'{{pod="{pod_name}",namespace="{config.APP_NAMESPACE}",container!=""}}'
    )
    result = _query_range(promql, minutes_back=minutes_back)
    if not result:
        return {"pod": pod_name, "samples_mb": []}

    samples = [
        {"time": v[0], "value_mb": round(int(float(v[1])) / 1024 / 1024, 1)}
        for v in result[0]["values"]
    ]
    return {"pod": pod_name, "samples_mb": samples}


def get_restart_count(pod_name: str) -> int:
    """Total container restarts reported by kube-state-metrics."""
    promql = (
        f'kube_pod_container_status_restarts_total'
        f'{{pod="{pod_name}",namespace="{config.APP_NAMESPACE}"}}'
    )
    result = _query(promql)
    if not result:
        return 0
    return int(float(result[0]["value"][1]))