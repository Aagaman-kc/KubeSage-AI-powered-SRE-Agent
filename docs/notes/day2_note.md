📘 Day 2 — Observability Stack: Complete Study Notes

    Purpose of this note: Everything you did today, explained in depth. Every question you had, answered in full. Every command, annotated. Read this when you need to recall why a component exists and how data flows between them.

0. The one-paragraph mental model

    A Kubernetes cluster emits two kinds of signals: numbers (metrics) and text (logs). Prometheus stores the numbers. Loki stores the text. Two small agents — kube-state-metrics and node-exporter — create those numbers. Promtail ships the text. Alertmanager watches for certain numbers crossing thresholds and fires notifications. Grafana draws pictures for humans. The AI agent you build on Day 3 will talk to all four (Prometheus, Loki, Alertmanager, Kubernetes API) to investigate incidents. Today, you're setting up the sensors it will read.

1. Why two separate systems? (metrics vs logs)

Before we touch anything, understand why we install two databases instead of one.
Question you ask	Best answered by	Why not the other
"How much memory is payment-service using right now?"	Prometheus (metrics)	Loki stores text — you'd have to parse "memory=245MB" out of a log line. Slow and unreliable.
"What exception did the pod throw just before it crashed?"	Loki (logs)	Prometheus only stores numbers — it can't hold a stack trace.
"How many times did this pod restart in the last hour?"	Prometheus	This is a counter. Numbers are made for counters.
"Show me the last 50 log lines from the crashing pod"	Loki	Text search.

The technical reason: these are fundamentally different data shapes:

    Metrics = (timestamp, label_set, number) → optimized for aggregation, math, and time-series queries (e.g., "average over 5 minutes").

    Logs = (timestamp, label_set, string) → optimized for search and retrieval ("find all lines containing OOM").

Trying to cram stack traces into a metric database (or vice versa) creates 10× the cost and 10× the pain. Every production observability stack splits them.

Your stack:
text

METRICS PATH                              LOGS PATH
─────────────                              ─────────
kube-state-metrics ─┐                     Promtail (DaemonSet)
node-exporter ──────┤                          │ reads /var/log/pods/*
other apps ─────────┤                          │
                    ▼                          ▼
              Prometheus ────┐             Loki
                             │                │
                             ▼                ▼
                        Grafana (graphs)   Grafana (log viewer)
                             │
                             ▼
                        Alertmanager
                             │
                             ▼
                        Agent webhook (Day 3)

2. Every component, explained
2.1 kube-state-metrics — the source of OOMKilled metric

What it is: A tiny HTTP server that watches the Kubernetes API server and converts Kubernetes object states into Prometheus metrics.

What it does, concretely:

    Watches the API server for Pod, Deployment, Service, ReplicaSet, etc. (via Kubernetes list/watch)

    Every time a pod's status changes (e.g., from Running to OOMKilled), it updates a metric value

    Exposes all those metrics on its /metrics endpoint

The specific metric we care about:
text

kube_pod_container_status_last_terminated_reason{namespace="kubesage-app", pod="payment-service-...", container="payment-service", reason="OOMKilled"} 1

This is the metric our alert rule matches. Let's decode:
Part	Meaning
kube_pod_container_status_last_terminated_reason	The metric name. It reports the reason the container was last terminated (if it was terminated)
namespace="kubesage-app"	Label: which namespace the pod lives in
pod="payment-service-..."	Label: which pod
container="payment-service"	Label: which container in the pod
reason="OOMKilled"	Label: the actual reason code from Kubernetes
1	The value. 1 = this reason is present. If the last termination was NOT OOMKilled, this series won't exist (or reason would be different)

Why this matters for the agent: This metric is the evidence the AI will cite. When the agent says "the container was OOMKilled," it read this exact metric.

How it got access to kubesage-app namespace: When the Helm chart installed it, it created a ClusterRole + ClusterRoleBinding — cluster-wide permission to read pods. A Role would be namespace-scoped only. This is why Prometheus (in namespace observability) can scrape metrics about pods in kubesage-app — namespaces are logical groupings, not network/permission walls. Permissions are controlled by RBAC, not namespaces.
2.2 node-exporter — the source of node-level metrics

What it is: A tiny agent running on every node (DaemonSet) that reports hardware-level metrics for that node.

What it reports:

    node_cpu_seconds_total — cumulative CPU time (from /proc/stat)

    node_memory_MemAvailable_bytes — free RAM

    node_filesystem_avail_bytes — free disk

    node_network_receive_bytes_total — network traffic

Why we need it: When the pod gets OOMKilled, it's the node's kernel doing the killing. Without node-exporter, you can see "this pod used 256Mi" but not "the node was under memory pressure." Useful context for the AI's root-cause analysis.

Your footprint: 32Mi memory request, 64Mi limit — tiny, one pod per node.
2.3 Prometheus — the database and scraper

What it is: A time-series database (TSDB) that pulls (scrapes) /metrics endpoints every 15–30 seconds.

How it works:

    It has a config file (auto-generated by the Helm chart) with a list of scrape_configs

    Every 15–30 seconds, it sends HTTP GET to each configured URL (e.g., http://kube-state-metrics:8080/metrics)

    It parses the response (Prometheus text format) into (metric_name, labels, value, timestamp) rows

    It stores those rows in its on-disk TSDB

    It also evaluates PrometheusRule objects — this is the part that creates alerts

Your Prometheus's scrape targets (a partial view):
text

http://kube-state-metrics:8080/metrics        ← pods, deployments, etc.
http://node-exporter:9100/metrics             ← node CPU/mem
http://prometheus-operator:8080/metrics       ← Prometheus's own internal metrics
...15+ more

This is why kube_pod_status_phase{namespace="kubesage-app"} returned data — Prometheus scraped kube-state-metrics, which knows about all pods in all namespaces.

Storage:

    Your values set retention: 1d — Prometheus deletes data older than 1 day

    Data lives on the pod's disk (a PVC or emptyDir — in your setup, emptyDir means it's wiped if the pod restarts)

Resource cost: With our values, Prometheus uses ~256–512Mi. Default Helm values would use ~2 GB.
2.4 Alertmanager — the notification router

What it is: A separate service that receives alerts from Prometheus, deduplicates, groups, and routes them to notification receivers.

It does NOT evaluate alert rules. That's Prometheus's job. Alertmanager only receives fired alerts.

The relationship:
text

Prometheus detects threshold crossed
       │
       │ sends HTTP POST to Alertmanager
       │ (payload = {alert name, labels, annotations, ...})
       ▼
Alertmanager
       │
       │ groups, deduplicates, applies silence/inhibit rules
       │
       ▼
routes to receiver(s)  →  Slack / email / webhook (your agent, Day 3)

Where does Prometheus get Alertmanager's URL? The Helm chart configures it: Prometheus's alerting.alertmanagers config points to obs-kube-prometheus-stack-alertmanager.observability.svc:9093. This is set automatically.

Default routes in your setup:

    The Helm chart installs a null receiver (alerts go nowhere — they just show up in the Alertmanager UI)

    On Day 3, we add a webhook receiver that POSTs to the agent's /webhook/alert endpoint

Resource cost: 64–128Mi with our values. Tiny.
2.5 Grafana — the visual dashboard

What it is: A web UI that connects to data sources (Prometheus, Loki) and draws dashboards.

It doesn't store data. It queries Prometheus/Loki on each page refresh.

Your access:

    NodePort 30030 → http://localhost:30030

    Login: admin / kubesage-demo

    Pre-installed dashboards from the Helm chart (Kubernetes Compute Resources, Node Exporter, etc.)

Why we use NodePort instead of port-forward: Grafana dashboards are read-heavy and long-lived; port-forward is fine for short terminal sessions but breaks when your terminal closes. NodePort survives.

Why Prometheus/Alertmanager use port-forward instead: We don't need to leave them exposed permanently; port-forward is simpler for occasional UI visits.
2.6 Promtail — the log shipper

What it is: A DaemonSet (one pod per node) that tails container log files on the node and pushes them to Loki.

How it gets logs, concretely:

Every container's stdout/stderr is written by the container runtime (containerd) to a file on the node's filesystem:
text

/var/log/pods/<namespace>_<pod_name>_<pod_uid>/<container_name>/0.log

For example:
text

/var/log/pods/kubesage-app_payment-service-77c54f7ccf-5l7x9_<uid>/payment-service/0.log

Promtail:

    Runs as root (or with permissions to read those files) — that's why a DaemonSet is used, not a normal pod

    Watches those file paths

    For each new line, it adds labels based on Kubernetes metadata: namespace=kubesage-app, pod=payment-service-..., container=payment-service

    It pushes batches of log lines to Loki's HTTP API: POST http://loki:3100/loki/api/v1/push

Why Promtail and not just read files yourself: Promtail handles log rotation (files get renamed by containerd), multi-line JSON logs, and label injection. It's the standard.
2.7 Loki — the log database

What it is: A log store, "Prometheus but for logs."

How it differs from Elasticsearch:

    Elasticsearch indexes every word → fast full-text search, but heavy RAM/disk

    Loki indexes only labels (namespace, pod, container) → searches are scoped by labels, then scanned linearly within that scope. Much lighter.

How you query it:
text

GET /loki/api/v1/query_range?query={namespace="kubesage-app"}&limit=5

This means: "give me log lines where namespace=kubesage-app, last 5."

What it stores: the raw text line + the timestamp + the label set.

Why the agent will love it: On Day 3, when investigating OOMKilled, it'll send:
text

query={namespace="kubesage-app", pod=~"payment-service-.*"} |= "MEMORY_LEAK"

→ "find log lines from payment-service that contain MEMORY_LEAK". That finds the exact moment the leak started.
3. Your question answered: "What's the point of logger in Python?"

You asked specifically about this. Let me explain properly.
3.1 The code in question
python

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s - %(message)s",
)
logger = logging.getLogger("payment-service")

and then in the leak loop:
python

logger.warning("MEMORY_LEAK chunks=%d total_mb=%d", len(_leaked_chunks), ...)

3.2 What logger actually does

A logger object has one job: write structured text lines to a stream.

By default, that stream is stderr (or stdout). Inside a container, the container runtime (containerd) captures stdout/stderr and writes it to /var/log/pods/.../0.log. That's the exact file Promtail reads.

So the chain is:
text

Python logger.warning("...") 
    → writes to stdout/stderr
    → container runtime captures it
    → writes to /var/log/pods/<ns>_<pod>_<uid>/<container>/0.log
    → Promtail tails that file
    → pushes to Loki
    → agent queries Loki
    → AI reads "MEMORY_LEAK chunks=3 total_mb=96"
    → AI reports: "logs show memory allocation at 13:43:05"

Without the logger, there would be no log line in Loki. The AI would have no log evidence. That's the whole point.
3.3 Why logger instead of print()

You could use print("MEMORY_LEAK") and it would end up in the same log file. But logger gives you:
Feature	print()	logger
Timestamp on every line	❌ You must format it yourself	✅ Automatic
Log level (INFO/WARN/ERROR)	❌	✅ Filterable
Logger name (which module logged)	❌	✅ %(name)s
Format control	❌	✅ format=
Can silence noisy libraries	❌	✅ logging.getLogger("uvicorn").setLevel("WARNING")
Future: JSON output	❌	✅ Swap the formatter once, all logs become JSON
3.4 What each format field means
python

format="%(asctime)s %(levelname)s %(name)s - %(message)s"

This produces:
text

2026-12-14 13:43:05,123 WARNING payment-service - MEMORY_LEAK chunks=3 total_mb=96

Field	Value
%(asctime)s	2026-12-14 13:43:05,123 — when the line was logged
%(levelname)s	WARNING — severity
%(name)s	payment-service — which logger emitted this
%(message)s	MEMORY_LEAK chunks=3 total_mb=96 — what we printed

Why does the agent care about this format? Because later, when it reads Loki, it can say:

    "At 13:43:05, payment-service logged WARNING: MEMORY_LEAK chunks=3 total_mb=96 — memory was already at 96 MB, consistent with the Prometheus metric showing 96 MiB at that timestamp."

The agent cites both the log line and the metric as evidence. If your log had no timestamp, correlating them would be hard. If it had no level, the agent couldn't distinguish "info message" from "warning about leak."
3.5 Why LOG_LEVEL env var
python

level=os.getenv("LOG_LEVEL", "INFO")

Default INFO — shows INFO, WARNING, ERROR, CRITICAL. If you set LOG_LEVEL=DEBUG in the deployment YAML, uvicorn's verbose logs appear too. Useful when debugging a startup problem.

The agent can read a pod's env vars (via Kubernetes API). So when a pod is crashing, the agent can say: "the pod has LOG_LEVEL=INFO, ENABLE_MEMORY_LEAK=true — the leak flag was set." That's another evidence source.
4. Your question answered: "Once OOM hits, what happens and how do Prometheus and Alertmanager connect?"

Let's trace a single OOM event through every component, with timestamps.
4.1 The trigger
powershell

kubectl set env deployment/payment-service -n kubesage-app ENABLE_MEMORY_LEAK=true

This patches the Deployment. Kubernetes creates a new ReplicaSet (because the pod template changed). A new pod starts.

Time T=0s: New pod payment-service-77c54f7ccf-5l7x9 starts. Leak loop runs.
4.2 Memory climbs (T=0s → T=7s)

The Python process allocates 32 MB per second:

    T=1s: 32 MB (chunks=1)

    T=2s: 64 MB

    ...

    T=6s: 192 MB

    T=7s: 224 MB

Meanwhile, the kubelet on the node is monitoring the pod's memory via the cgroup. Kubernetes has a cgroup memory limit of 256 MiB enforced by the kernel.
4.3 The kernel kills the container (T=8s)

At the moment a malloc() would push usage above 256 MiB:

    The Linux kernel's OOM killer triggers

    It sends SIGKILL (signal 9) to the container's main process

    Process dies immediately, exit code 137 (128 + 9)

    containerd records the termination reason from the kernel's memory.events → OOMKilled

    containerd writes this to the container state

4.4 Kubelet notices (T=8s, +1s)

Kubelet's container runtime interface (CRI) reports:
text

Container status: terminated
Reason: OOMKilled
ExitCode: 137

Kubelet updates the Pod status in the Kubernetes API server (Status.ContainerStatuses[].LastTerminationState.Terminated.Reason = "OOMKilled", ExitCode = 137).

This is the moment the Kubernetes API has "OOMKilled" stamped on the pod.
4.5 kube-state-metrics notices (T=8s, +1s → +15s)

kube-state-metrics is watching the Kubernetes API server (via a watch stream — it gets pushed notifications, not polled). The moment the Pod status updates:

    kube-state-metrics receives the new Pod object

    It updates its internal metric:
    text

    kube_pod_container_status_last_terminated_reason{
      namespace="kubesage-app",
      pod="payment-service-77c54f7ccf-5l7x9",
      container="payment-service",
      reason="OOMKilled"
    } = 1

    This metric is exposed on its /metrics endpoint

Note the timing: this happens within 1 second of the kernel kill, because kube-state-metrics is event-driven.
4.6 Prometheus scrapes the metric (T=8s → T=38s)

Prometheus scrapes kube-state-metrics:8080/metrics every 30 seconds (default in your Helm chart).

So the next scrape picks up the new value. This is the propagation delay.

    If kube-state-metrics updated at T=9s

    Prometheus's next scrape is at T=15s (say)

    Prometheus stores the metric at T=15s

So Prometheus knows about the OOMKilled 15 seconds after it happened.
4.7 Prometheus evaluates the alert rule (T=15s → T=45s)

Prometheus evaluates all PrometheusRule expressions every ~15 seconds.

At T=15s, the expression evaluates:
promql

kube_pod_container_status_last_terminated_reason{namespace="kubesage-app",reason="OOMKilled"} == 1

Result: 1 — the metric exists and equals 1.

Alert state machine:
text

inactive → pending → firing

    T=15s: expression matches → alert enters pending state

    for: 30s → alert must stay pending for 30 seconds

    T=45s: still matching after 30s → alert transitions to firing

Why the for: 30s? Without it, every transient spike (pod restarts normally every now and then, e.g., during deployment) would fire an alert. The for clause says: "only alert if the condition is true continuously for 30 seconds."
4.8 Prometheus sends to Alertmanager (T=45s)

Prometheus sends an HTTP POST to its configured Alertmanager:
text

POST http://obs-kube-prometheus-stack-alertmanager.observability.svc:9093/api/v2/alerts
Content-Type: application/json

[
  {
    "labels": {
      "alertname": "PaymentServiceOOMKilling",
      "severity": "critical",
      "service": "payment-service",
      "namespace": "kubesage-app",
      "pod": "payment-service-77c54f7ccf-5l7x9",
      "container": "payment-service",
      "reason": "OOMKilled"
    },
    "annotations": {
      "summary": "Payment service container OOMKilled",
      "description": "Pod payment-service-77c54f7ccf-5l7x9 (container payment-service) was OOMKilled in namespace kubesage-app."
    },
    "startsAt": "2026-12-14T13:43:15Z",
    "endsAt": "..."
  }
]

Note: The labels from your metric automatically become labels on the alert. That's why pod, container, reason appear — they came from the metric's label set. That's why the agent on Day 3 will be able to immediately say "pod payment-service-77c54f7ccf-5l7x9 crashed" — the info is right there in the alert payload.
4.9 Alertmanager does its thing (T=45s)

Alertmanager:

    Deduplicates — if the same alert comes in again (same label set), it merges into one

    Groups — by default groups alerts with same alertname + namespace + service into one notification

    Applies silences (if you have any active — none yet)

    Applies inhibition rules — e.g., a critical alert suppresses warning alerts for the same pod

    Routes — based on route: config, sends to the matching receiver

Your current receiver: the Helm chart installs a null receiver by default. So alerts appear in the Alertmanager UI, but no notification is sent anywhere.

On Day 3: We'll add a webhook receiver that POSTs to http://agent.kubesage-app.svc:8000/webhook/alert. That's how the agent gets woken up.
4.10 What if the condition clears? (T=60s, after kubectl rollout undo)

You roll back the deployment:
powershell

kubectl rollout undo deployment/payment-service -n kubesage-app

New pod starts with ENABLE_MEMORY_LEAK=false. It stops leaking.

But here's a subtlety: the last_terminated_reason metric doesn't immediately vanish. For the new pod:

    kube_pod_container_status_last_terminated_reason{..., reason="OOMKilled"} 1 — still 1 for the old container (it was OOMKilled)

    But the new container has no termination yet

The metric kube_pod_container_status_last_terminated_reason is per (pod, container). As long as the pod exists with that history, the value stays 1.

When does it go back to 0 / disappear? When the pod is deleted (replaced by a new pod). In our case:

    Old pod (with OOMKilled history) stays around (it's still the current pod, still has the leak flag? No — wait, rollout undo creates a new ReplicaSet and a new pod)

    New pod doesn't have OOMKilled history, so its series doesn't exist

    Old pod eventually terminates

So the alert clears once the old pod is gone from Prometheus's scrape.

In the alert lifecycle: once Prometheus sees the metric is no longer 1 for the target series, the alert transitions to resolved.

Alertmanager receives a "resolved" notification — with endsAt set. In the Alertmanager UI, it slides down to the "resolved" section (visible for 5 min by default).

Why "resolved" matters for the AI on Day 5: The agent needs to verify that its remediation actually worked. It will watch for the alert to become resolved (or for the metric to stop) as part of its verification step.
5. Your question answered: "How does the Loki stack get data?"

You saw curl.exe ... /loki/api/v1/query_range?query={namespace="kubesage-app"} return data. Let's trace how those log lines got there.
5.1 Where logs originate

Every container writes to stdout/stderr. Python's logger writes to stderr by default (yes, stderr — that's why it shows up in kubectl logs).

The container runtime (containerd) captures stdout/stderr and appends to:
text

/var/log/pods/<namespace>_<pod_name>_<pod_uid>/<container_name>/0.log

The 0.log is the current file. When it reaches a size limit (~10MB by default), containerd rotates:
text

0.log → 0.log.20261214-133000  (archived)
new 0.log

5.2 Promtail — the DaemonSet

Promtail runs as a DaemonSet — meaning one Promtail pod per node. With kind (1 node), you have 1 Promtail pod.

Its pod spec includes volume mounts:
yaml

volumes:
  - name: varlog
    hostPath:
      path: /var/log  # the node's /var/log, mounted into the Promtail pod

So Promtail can read /var/log/pods/*/*/*.log — the same path containerd writes to.
5.3 Promtail's pipeline

For each log file it finds, Promtail's pipeline:

    Discover files matching /var/log/pods/*/*/*.log (with the kubernetes_sd_configs target)

    Parse the filename to extract namespace, pod, container — using regex matching the path

    Look up the pod in the Kubernetes API to add more labels (app=payment-service, service_account=...)

    Tail the file — read new lines as they're appended

    Batch lines (default: every ~1s or 10 lines, whichever first)

    POST to Loki: http://loki.observability.svc:3100/loki/api/v1/push with body:
    json

    {
      "streams": [
        {
          "stream": {"namespace": "kubesage-app", "pod": "payment-service-...", "container": "payment-service"},
          "values": [
            ["1702567385123456789", "2026-12-14 13:43:05,123 WARNING payment-service - MEMORY_LEAK chunks=3 total_mb=96"],
            ...
          ]
        }
      ]
    }

5.4 Loki's storage

Loki:

    Receives the push

    Indexes only the label set (namespace, pod, container) — a small index

    Compresses the raw log lines into chunks on disk (filesystem, since persistence.enabled: false)

    Doesn't index the text — that's why searches are fast for "give me all logs from pod X" but slower for "find all log lines containing 'timeout' across all pods"

5.5 How your query returned data
text

GET /loki/api/v1/query_range?query={namespace="kubesage-app"}&limit=5

Breakdown:

    query={namespace="kubesage-app"} — Loki uses the index to find all chunks with that label

    It then scans those chunks (much less data than "all logs")

    Returns the last 5 lines within the default time range (last 6h)

    Response format:
    json

    {
      "status": "success",
      "data": {
        "resultType": "streams",
        "result": [
          {
            "stream": {"namespace": "kubesage-app", "pod": "payment-service-...", "container": "payment-service"},
            "values": [
              ["1702567385123456789", "2026-12-14 13:43:05,123 WARNING payment-service - MEMORY_LEAK ..."],
              ...
            ]
          }
        ]
      }
    }

5.6 Why logs work even though your pod is in a different namespace than Loki

Same answer as before: namespaces are not network walls. The loki Service is in observability namespace but its DNS name loki.observability.svc is resolvable from any pod in the cluster (because of CoreDNS's cluster-wide Service DNS). Promtail talks to loki.observability.svc directly.
6. The wiring diagram — full picture
text

┌────────────────────────────────────────────────────────────────────┐
│                     NODE: kubesage-control-plane                    │
│                                                                     │
│  ┌──────────────────────────┐                                       │
│  │ payment-service pod      │                                       │
│  │ namespace: kubesage-app  │                                       │
│  │ container: payment-svc   │                                       │
│  │                          │                                       │
│  │  Python: logger.warning ─┼──► stderr                             │
│  │  (MEMORY_LEAK...)        │       │                              │
│  └──────────────────────────┘       │                              │
│                                     ▼                              │
│                        /var/log/pods/kubesage-app_...              │
│                                     │                              │
│                                     ▼                              │
│  ┌────────────────────────────┐  (Promtail mounts /var/log)         │
│  │ Promtail (DaemonSet)       │◄── tails file                      │
│  │ labels: ns/pod/container   │                                     │
│  └────────────┬───────────────┘                                    │
│               │ HTTP POST /loki/api/v1/push                        │
│               ▼                                                    │
│  ┌────────────────────────────┐                                    │
│  │ Loki (Deployment)          │◄────── queries from Grafana/agent  │
│  │ ns: observability          │                                    │
│  └────────────────────────────┘                                    │
│                                                                     │
│  ─────────────────── SEPARATE PATH ───────────────────             │
│                                                                     │
│  ┌─────────────────────────────┐                                   │
│  │ Kubernetes API Server       │◄── kubelet updates pod status     │
│  │ pod.Status: OOMKilled       │                                   │
│  └──────────┬──────────────────┘                                   │
│             │ watch stream (event-driven)                          │
│             ▼                                                       │
│  ┌─────────────────────────────┐                                   │
│  │ kube-state-metrics          │                                   │
│  │ exposes /metrics:           │                                   │
│  │  kube_pod_container_..._    │                                   │
│  │   last_terminated_reason=1  │                                   │
│  └──────────┬──────────────────┘                                   │
│             │ /metrics (Prometheus scrapes every 30s)              │
│             ▼                                                       │
│  ┌─────────────────────────────┐                                   │
│  │ Prometheus                  │  evaluates PrometheusRule every 15s│
│  │ (TSDB + alert rules)        │                                    │
│  └──────────┬──────────────────┘                                   │
│             │ POST /api/v2/alerts when rule fires                  │
│             ▼                                                       │
│  ┌─────────────────────────────┐                                   │
│  │ Alertmanager                │                                    │
│  │ groups, silences, routes    │                                    │
│  └──────────┬──────────────────┘                                   │
│             │                                                       │
│             ▼                                                       │
│  [null receiver today]  →  [webhook to agent tomorrow]             │
│                                                                     │
│  ────────────────────────────────────────────────────────          │
│                                                                     │
│  ┌─────────────────────────────┐                                   │
│  │ Grafana                     │  queries Prometheus + Loki         │
│  │ (NodePort 30030)            │  renders dashboards                │
│  └─────────────────────────────┘                                   │
└────────────────────────────────────────────────────────────────────┘

The two paths are parallel: metrics flow through Prometheus, logs through Loki. The only cross-connection is:

    Grafana queries both (users can see correlated views)

    The AI agent (Day 3) queries both (uses both as evidence)

Alertmanager only gets alerts from Prometheus — never from Loki. Loki doesn't do alerting (well, Loki has its own Ruler, but that's not what you're using).
7. The Helm install — what actually happened

You ran:
powershell

helm install obs prometheus-community/kube-prometheus-stack -n observability --create-namespace

7.1 What helm install did step by step

    Fetched the chart from the prometheus-community repo (like pip install for Kubernetes apps)

    Rendered templates: the chart has ~50 YAML files with Go-template variables; Helm rendered them with default values (or your values file)

    Created ~60 Kubernetes objects:

        5 Deployments (prometheus-operator, grafana, kube-state-metrics, alertmanager, prometheus)

        2 StatefulSets (prometheus, alertmanager) — actually the Operator creates these, not Helm directly

        10+ Services

        5+ ServiceAccounts, ClusterRoles, ClusterRoleBindings

        20+ ConfigMaps (dashboard JSONs, config files, etc.)

        1 Prometheus CR (kind: Prometheus) — the operator watches this and reconciles

        1 Alertmanager CR

        CRDs for PrometheusRule, ServiceMonitor, PodMonitor, etc.

    Waited for pods to be Ready (with --wait)

    Recorded a Helm release in a Secret sh.helm.release.v1.obs.v1 in the observability namespace

If you run helm list -n observability you'll see:
text

NAME   NAMESPACE      REVISION  STATUS    CHART
obs    observability  1         deployed  kube-prometheus-stack-XX.X.X

7.2 The Prometheus Operator — the "operator pattern"

The chart installs a Prometheus Operator — a Kubernetes controller that manages Prometheus/Alertmanager instances from CRs (Custom Resources).

What it does:

    Watches for kind: Prometheus resources

    Creates/configures the actual Prometheus StatefulSet, Service, ConfigMap based on the CR's fields

    Watches for PrometheusRule resources → regenerates Prometheus's rules config → reloads Prometheus automatically

    Watches for ServiceMonitor resources → regenerates Prometheus's scrape_configs

Why this matters for you: When you applied oom-alert.yaml (kind: PrometheusRule), nobody manually reloaded Prometheus. The operator saw the new PrometheusRule, updated the ConfigMap, triggered a Prometheus reload. Within ~30s the rule appeared in Prometheus → Alerts. That's the operator pattern.

If you skip the operator and hand-install Prometheus, you'd have to:

    Manually edit prometheus.yml inside the container

    kubectl exec and send SIGHUP

    Repeat every time you add an alert or a scrape target

The operator is why this is manageable.
7.3 What if you don't use a values file?

You can run:
powershell

helm install obs prometheus-community/kube-prometheus-stack -n observability

Default values work — but:

    Grafana uses ClusterIP (needs port-forward to access)

    Grafana password is random (you'd kubectl get secret -n observability ... grafana -o jsonpath='{.data.admin-password}' | base64 -d)

    Prometheus uses ~2 GB RAM (bad on 16 GB)

    Retention is 10 days (uses more disk)

    Alertmanager routes to a null receiver (no notification)

We used a values file to make it demo-friendly: fixed password, NodePort, low memory, 1-day retention.
8. The alert rule — every field explained
yaml

apiVersion: monitoring.coreos.com/v1
kind: PrometheusRule
metadata:
  name: kubesage-alerts
  namespace: observability
spec:
  groups:
    - name: kubesage.rules
      interval: 30s
      rules:
        - alert: PaymentServiceOOMKilling
          expr: kube_pod_container_status_last_terminated_reason{namespace="kubesage-app",reason="OOMKilled"} == 1
          for: 30s
          labels:
            severity: critical
            service: payment-service
          annotations:
            summary: "Payment service container OOMKilled"
            description: >-
              Pod {{ $labels.pod }} (container {{ $labels.container }})
              was OOMKilled in namespace {{ $labels.namespace }}.

8.1 Field-by-field
Field	Value	Explanation
apiVersion: monitoring.coreos.com/v1	—	This is a custom resource (CRD) installed by the Operator, not a built-in Kubernetes kind
kind: PrometheusRule	—	The Operator's CRD — it knows what a PrometheusRule is
metadata.name: kubesage-alerts	—	Just an identifier
metadata.namespace: observability	—	Must be in the same namespace as the Prometheus instance (Prometheus only looks at PrometheusRules in its namespace — unless configured otherwise with ruleNamespaceSelector)
spec.groups	list	Multiple rule groups; each has an interval (evaluation frequency)
group.interval: 30s	—	Prometheus evaluates this group's expressions every 30s
group.rules[0].alert: PaymentServiceOOMKilling	—	The alert name. This becomes the alertname label on the alert. Must be a valid identifier (alphanumeric + underscore)
expr	PromQL	The condition to evaluate every 30s. Must return at least 1 series for the alert to fire. == 1 restricts to exact match
for: 30s	—	The condition must remain true continuously for 30s before the alert transitions from pending to firing
labels	—	Custom labels added to the alert. severity and service are for routing/grouping
annotations	—	Human-readable text. {{ $labels.pod }} is Go templating — it substitutes the pod label value from the matched series
summary	—	Short. Shown in the alert list
description	—	Longer. Contains the specific pod/container/namespace
8.2 The PromQL expression explained
promql

kube_pod_container_status_last_terminated_reason{namespace="kubesage-app",reason="OOMKilled"} == 1

Reading it right-to-left:

    kube_pod_container_status_last_terminated_reason — the metric name (a gauge from kube-state-metrics)

    {namespace="kubesage-app", reason="OOMKilled"} — label filter (matches only series with those labels)

    == 1 — the series' value must equal 1

Result: the expression returns all series with:

    That metric name

    namespace=kubesage-app label

    reason=OOMKilled label

    value 1

If at least one series matches → the alert condition is true.

Why == 1 and not just the metric name? Because the metric could be 0 (if the reason label matched but somehow the value is 0 — unlikely but defensively correct). == 1 makes intent explicit.

Is == 1 really necessary? The metric only appears when the reason label is present (kube-state-metrics only emits a last_terminated_reason series for reason sets that exist). But explicit is better — you're documenting intent.
9. What the agent will do with all this on Day 3

Preview so the connection is clear:

Alertmanager will POST to agent.kubesage-app.svc/webhook/alert with the alert JSON (as shown in §4.8).

The agent receives, say:
json

{
  "alerts": [{
    "labels": {
      "alertname": "PaymentServiceOOMKilling",
      "severity": "critical",
      "service": "payment-service",
      "namespace": "kubesage-app",
      "pod": "payment-service-77c54f7ccf-5l7x9",
      "container": "payment-service",
      "reason": "OOMKilled"
    },
    "annotations": {
      "summary": "Payment service container OOMKilled",
      "description": "Pod ... was OOMKilled..."
    },
    "startsAt": "2026-12-14T13:43:15Z"
  }]
}

The agent then uses the labels to:

    Query Kubernetes API: GET /api/v1/namespaces/kubesage-app/pods/payment-service-77c54f7ccf-5l7x9 → get full pod spec, container status, env vars (ENABLE_MEMORY_LEAK=true ← the smoking gun)

    Query Kubernetes events: kubectl get events --field-selector involvedObject.name=payment-service-... → see OOMKilled, BackOff

    Query Prometheus:
    promql

    container_memory_working_set_bytes{namespace="kubesage-app", pod="payment-service-...", container="payment-service"}

    → get the memory curve leading up to the OOM

    Query Loki:
    text

    {namespace="kubesage-app", pod="payment-service-...", container="payment-service"} |= "MEMORY_LEAK"

    → get the exact log lines showing the leak started

    Query deployment history: GET /apis/apps/v1/namespaces/kubesage-app/deployments/payment-service → see the ENABLE_MEMORY_LEAK env var was recently added

Then send all that to Gemini:

    "Here's what happened. Evidence:

        kube_pod_container_status_last_terminated_reason{...OOMKilled} = 1 at 13:43

        Pod memory grew from 60Mi → 256Mi in 7 seconds

        Logs: 'MEMORY_LEAK chunks=7 total_mb=224' at 13:43:07

        Deploy change: ENABLE_MEMORY_LEAK added 10s before first OOM

        Container exit code 137

    What's the root cause and what's the fix?"

Gemini responds (structured JSON):
json

{
  "root_cause": "Memory leak introduced by ENABLE_MEMORY_LEAK=true on payment-service deployment 10 seconds before OOMKilled",
  "evidence": [
    "K8s: OOMKilled x1, exit code 137",
    "Prometheus: container_memory_working_set_bytes rose from 60Mi to 256Mi in ~7s",
    "Loki: 'MEMORY_LEAK' log lines at 13:43:05-13:43:07",
    "Deployment: env var ENABLE_MEMORY_LEAK added at 13:43:02"
  ],
  "confidence": "high",
  "recommended_remediation": {
    "action": "rollback_deployment",
    "target": "payment-service",
    "reason": "Revert the recent env var change to restore previous behavior"
  },
  "risk": "low",
  "needs_approval": true
}

You click Approve → agent runs kubectl rollout undo deployment/payment-service -n kubesage-app → verifies via Prometheus that last_terminated_reason no longer shows OOMKilled → records incident in Postgres → done.

Everything you built today is what makes this possible. The alert is the trigger, the metrics are evidence #1 and #2, the logs are evidence #3, the events are evidence #4, the deployment change is evidence #5.
10. Day 2 checklist recap

    ☑

    helm installed
    ☑

    observability namespace
    ☑

    kube-prometheus-stack installed with values
    ☑

    Prometheus UI, Alertmanager UI via port-forward
    ☑

    Grafana UI at localhost:30030 (admin/kubesage-demo)
    ☑

    Loki + Promtail installed, Loki returning logs
    ☑

    PaymentServiceOOMKilling PrometheusRule applied
    ☑

    Alert visible in Prometheus → Alerts
    ☑

    Leak triggered → alert went pending → firing → appeared in Alertmanager → rollback → resolved
    ☑

    Screenshots saved

Day 2 end-to-end achievement: You have a cluster that notices when it's broken, and writes down evidence in three separate stores (metrics, logs, alerts). Day 3 turns that into an AI SRE.
11. Quick-recall Q&A (for yourself when you forget)

Q: Why can't Prometheus read logs?
Because it's a metrics database — numeric time series only. Text logs require a different storage/query model. That's what Loki is for.

Q: Why does the alert take 30+ seconds to fire after OOM?
Timeline: kube-state-metrics updates (<1s) → Prometheus scrapes (up to 30s) → rule evaluation every 15s → for: 30s → fires. Worst case ~75s, typical ~45s.

Q: What is kube_pod_container_status_last_terminated_reason?
A metric from kube-state-metrics. It exists for a container if it has a LastTerminationState. The value is 1 and the reason label tells you why it last terminated (OOMKilled, Error, Completed, ContainerCannotRun, etc.).

Q: Does Alertmanager read Prometheus's database?
No. Prometheus pushes alerts to Alertmanager via HTTP POST. Alertmanager doesn't query Prometheus.

Q: Why is the alert rule in the observability namespace, not kubesage-app?
Prometheus's ruleNamespaceSelector is set to look in its own namespace (observability) by default. The PrometheusRule resource must live where Prometheus looks for rules. This is Helm-chart behavior; you can change it in values if needed.

Q: Can kube-state-metrics read pods from kubesage-app while running in observability?
Yes — because it has a ClusterRole (cluster-wide). Namespaces don't block API reads; RBAC does. KSM's ClusterRoleBinding grants access to all namespaces.

Q: What does Promtail actually do?
It tails container log files on the node and pushes them to Loki with labels attached. That's it.

Q: What happens if Loki goes down?
Promtail buffers locally for a while (limited) then drops. New lines will be lost during the outage. On Day 3, if your agent's Loki query fails, it'll note "log evidence unavailable."

Q: What's the difference between labels and annotations in a PrometheusRule?

    labels = structured, machine-readable, used for routing and grouping (severity, service)

    annotations = human-readable text, shown in the Alertmanager UI (summary, description)

Q: Why does instance not appear in my alert labels?
Because instance isn't on the metric. kube_pod_container_status_last_terminated_reason has labels namespace, pod, container, reason, uid. If you want to add instance or other labels, do it in the rule's labels: block.

Q: What's the "operator" pattern?
A pattern where a controller (like Prometheus Operator) watches CRs (like PrometheusRule) and reconciles the desired state (writes the actual config files into Prometheus, triggers reload). It removes manual steps.

Q: I saw prometheus-operator-... pod. Do I need to worry about it?
No, don't touch it. It does the reconciliation for Prometheus/Alertmanager. If it's crashing, Prometheus config won't update — but that's rare in the Helm install.

Q: Why did Prometheus create a StatefulSet, not a Deployment?
Because Prometheus has persistent storage (the TSDB) that must survive pod restarts. StatefulSets guarantee stable pod names + persistent volume attachment. Alertmanager too (silences, gossip state).

Q: kubectl describe pod ... | tail -25 didn't work on Windows — why?
PowerShell doesn't have tail. Use Select-Object -Last 25. Or install Git Bash for a Unix-like shell.
12. What's coming Day 3 (preview)

Three things:

    A FastAPI agent (kubesage-agent service):

        POST /webhook/alert — receives Alertmanager payload

        POST /incidents/{id}/approve — approves a pending remediation

    Alertmanager webhook receiver — patch the Alertmanager config so alerts POST to http://agent.kubesage-app.svc:8000/webhook/alert

    The evidence collection pipeline — Python code that, on receiving the alert, calls K8s API + Prometheus + Loki and produces a structured evidence bundle