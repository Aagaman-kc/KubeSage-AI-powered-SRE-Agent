"""Kubernetes API queries for incident evidence."""
import logging
from typing import Any

from kubernetes import client, config
from kubernetes.client.rest import ApiException

logger = logging.getLogger(__name__)


def _load_config() -> None:
    """Try in-cluster config (when deployed), fall back to local kubeconfig."""
    try:
        config.load_incluster_config()
    except config.ConfigException:
        config.load_kube_config()


_load_config()


def get_pod(namespace: str, name: str) -> dict[str, Any]:
    """Pod status, container termination info, and env vars."""
    v1 = client.CoreV1Api()
    pod = v1.read_namespaced_pod(name=name, namespace=namespace)

    containers = []
    for cs in pod.status.container_statuses or []:
        last = cs.last_state.terminated if cs.last_state and cs.last_state.terminated else None
        containers.append({
            "name": cs.name,
            "ready": cs.ready,
            "restart_count": cs.restart_count,
            "last_terminated_reason": last.reason if last else None,
            "last_exit_code": last.exit_code if last else None,
            "last_finished_at": last.finished_at.isoformat() if last and last.finished_at else None,
        })

    # Env vars per container — this is how the agent sees ENABLE_MEMORY_LEAK=true
    env_vars: dict[str, dict[str, str]] = {}
    for c in pod.spec.containers:
        env_vars[c.name] = {e.name: (e.value or "") for e in (c.env or [])}

    return {
        "name": pod.metadata.name,
        "namespace": pod.metadata.namespace,
        "phase": pod.status.phase,
        "node": pod.spec.node_name,
        "containers": containers,
        "env_vars": env_vars,
    }


def get_events(namespace: str, pod_name: str, limit: int = 20) -> list[dict[str, Any]]:
    """Recent Kubernetes events involving this pod."""
    v1 = client.CoreV1Api()
    try:
        events = v1.list_namespaced_event(
            namespace,
            field_selector=f"involvedObject.name={pod_name}",
        )
    except ApiException as e:
        logger.exception("Failed to list events for %s/%s", namespace, pod_name)
        return [{"error": str(e)}]

    items = []
    for e in events.items:
        items.append({
            "type": e.type,
            "reason": e.reason,
            "message": e.message,
            "count": e.count,
            "last_timestamp": e.last_timestamp.isoformat() if e.last_timestamp else None,
        })
    items.sort(key=lambda x: x["last_timestamp"] or "")
    return items[-limit:]