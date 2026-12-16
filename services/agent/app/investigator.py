"""Combine K8s, Prometheus, and Loki evidence into a single bundle."""
from . import k8s, loki, prometheus


def collect_evidence(namespace: str, pod_name: str) -> dict:
    """
    Bundle of *real* data the AI will reason over. No fabricated context.
    """
    return {
        "pod": k8s.get_pod(namespace, pod_name),
        "events": k8s.get_events(namespace, pod_name, limit=20),
        "metrics": {
            "memory_series": prometheus.get_pod_memory_series(pod_name),
            "restart_count": prometheus.get_restart_count(pod_name),
        },
        "logs": {
            "memory_leak_lines": loki.query_logs(
                pod_name, contains="MEMORY_LEAK", minutes_back=30, limit=50
            ),
            "recent_lines": loki.query_logs(pod_name, minutes_back=10, limit=30),
        },
    }