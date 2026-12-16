"""Loki HTTP API queries."""
import logging
import time

import httpx

from . import config

logger = logging.getLogger(__name__)


def query_logs(
    pod_name: str,
    contains: str | None = None,
    minutes_back: int = 30,
    limit: int = 100,
) -> list[dict]:
    """Query recent log lines for a pod. Optional substring filter."""
    ns = config.APP_NAMESPACE
    logql = f'{{namespace="{ns}", pod="{pod_name}"}}'
    if contains:
        logql += f' |= "{contains}"'

    end_ns = int(time.time() * 1_000_000_000)
    start_ns = end_ns - (minutes_back * 60 * 1_000_000_000)

    r = httpx.get(
        f"{config.LOKI_URL}/loki/api/v1/query_range",
        params={
            "query": logql,
            "start": start_ns,
            "end": end_ns,
            "limit": limit,
            "direction": "backward",
        },
        timeout=10.0,
    )
    r.raise_for_status()
    payload = r.json()
    if payload.get("status") != "success":
        logger.warning("Loki query failed: %s", payload)
        return []

    lines = []
    for stream in payload["data"]["result"]:
        for ts, msg in stream["values"]:
            lines.append({"timestamp": ts, "message": msg})
    lines.sort(key=lambda x: x["timestamp"])
    return lines
