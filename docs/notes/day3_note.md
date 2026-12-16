# Day 3 — Complete Study Note

> **Goal:** Understand every Python file, every external service, every data shape, and the complete flow from Alertmanager to Gemini in plain language.

---

## Contents

- [0. What you built](#0-what-you-built)
- [1. Mental model](#1-mental-model)
- [2. Complete request flow](#2-complete-request-flow)
- [3. External services](#3-external-services)
- [4. The evidence bundle](#4-the-evidence-bundle)
- [5. Python concepts used today](#5-python-concepts-used-today)
- [6. File-by-file walkthrough](#6-file-by-file-walkthrough)
- [7. Gemini analysis and fallback](#7-gemini-analysis-and-fallback)
- [8. How to run and test](#8-how-to-run-and-test)
- [9. Your actual incident output](#9-your-actual-incident-output)
- [10. Your Gemini report](#10-your-gemini-report)
- [11. Weaknesses and improvements](#11-weaknesses-and-improvements)
- [12. Debugging guide](#12-debugging-guide)
- [13. Vocabulary](#13-vocabulary)
- [14. Day 3 status](#14-day-3-status)
- [15. Day 4 preview](#15-day-4-preview)

---

# 0. What you built

You built the **brain of KubeSage**.

The program receives an alert, collects real evidence, sends that evidence to Gemini, and receives a structured incident report.

The flow is:

```text
Alertmanager fires an alert
        |
        v
FastAPI receives the alert
        |
        v
Python asks Kubernetes for pod state
        |
        v
Python asks Prometheus for metrics
        |
        v
Python asks Loki for logs
        |
        v
The evidence is assembled into one JSON-like dictionary
        |
        v
Gemini reads the evidence and produces a diagnosis
        |
        v
Pydantic validates the diagnosis
        |
        v
The structured IncidentReport is returned
```

The key word is **structured**.

Gemini is not simply asked:

```text
Tell me what is wrong.
```

It is asked to return a Python-validated incident report containing fields such as:

- Root cause
- Evidence
- Confidence
- Recommended remediation
- Risk
- Whether human approval is required

That structure is important because future code may need to:

- Display it in a UI
- Store it in PostgreSQL
- Submit it to an approval workflow
- Execute a safe remediation
- Search incident history

---

# 1. Mental model

There are two different responsibilities in the system:

| Responsibility | Where it happens | What it does |
|---|---|---|
| Evidence collection | Kubernetes, Prometheus, Loki, Python | Finds facts |
| Incident analysis | Gemini | Interprets facts and recommends an action |

This separation is intentional.

Gemini does **not** inspect the cluster directly. It cannot run `kubectl`, execute PromQL, or open Loki by itself.

Instead:

```text
Python tools inspect the cluster
        |
        v
Python creates an evidence bundle
        |
        v
Gemini receives that evidence
        |
        v
Gemini creates a structured interpretation
```

If the pod is in a bad state, Gemini knows it because the evidence bundle says it is bad.

This design gives you:

- Real evidence
- A testable collection process
- Verifiable AI citations
- A consistent report shape
- The ability to operate even if Gemini is unavailable

The evidence collection should be run with `--skip-ai` during debugging. That lets you verify Kubernetes, Prometheus, and Loki independently of the model.

---

# 2. Complete request flow

## 2.1 End-to-end diagram

```text
Alertmanager fires alert
        |
        v
POST http://localhost:8000/webhook/alert
        |
        | HTTP JSON body
        v
main.py
        |
        | payload.alerts loop
        v
investigator.collect_evidence("kubesage-app", pod)
        |
        +--> k8s.get_pod(...)
        +--> k8s.get_events(...)
        +--> prometheus.get_pod_memory_series(...)
        +--> prometheus.get_restart_count(...)
        +--> loki.query_logs(...)
        |
        v
Evidence dictionary
        |
        v
ai.analyze_incident(evidence)
        |
        | Build prompt
        | Call Gemini
        | Validate JSON
        v
IncidentReport Python object
        |
        v
report.model_dump()
        |
        v
FastAPI returns JSON
```

Every arrow is a normal Python function call or HTTP request. There is no hidden “AI magic” between the files.

## 2.2 Alertmanager webhook

Alertmanager sends JSON similar to:

```json
{
  "receiver": "kubesage",
  "status": "firing",
  "alerts": [
    {
      "status": "firing",
      "labels": {
        "alertname": "PaymentPodOOM",
        "pod": "payment-service-77c54f7ccf-jvhtx"
      },
      "annotations": {},
      "startsAt": "2026-12-16T10:42:43Z"
    }
  ]
}
```

FastAPI parses this JSON using Pydantic models.

## 2.3 Pod extraction

The main handler reads:

```python
pod = alert.labels.get("pod")
```

`dict.get()` is important here.

If `"pod"` exists:

```python
pod = "payment-service-77c54f7ccf-jvhtx"
```

If `"pod"` does not exist:

```python
pod = None
```

The code then skips the alert rather than crashing:

```python
if not pod:
    logger.warning("Alert missing 'pod' label")
    continue
```

## 2.4 Evidence collection

The investigator collects:

```python
{
    "pod": k8s.get_pod(...),
    "events": k8s.get_events(...),
    "metrics": {
        "memory_series": prometheus.get_pod_memory_series(...),
        "restart_count": prometheus.get_restart_count(...),
    },
    "logs": {
        "memory_leak_lines": loki.query_logs(...),
        "recent_lines": loki.query_logs(...),
    },
}
```

Each call is independent:

- Kubernetes tells us state.
- Prometheus tells us numeric history.
- Loki tells us log history.

## 2.5 AI analysis

The evidence is serialized:

```python
json.dumps(evidence, indent=2, default=str)
```

This output is placed inside the prompt.

Gemini returns JSON text. Pydantic validates it:

```python
IncidentReport.model_validate_json(response.text)
```

If the JSON is valid and complete, the function returns an `IncidentReport` object.

## 2.6 Final HTTP response

FastAPI returns:

```json
{
  "investigated": 1,
  "results": [
    {
      "alert": "PaymentPodOOM",
      "pod": "payment-service-...",
      "report": {}
    }
  ]
}
```

The Pydantic report is converted to a plain dictionary using:

```python
report.model_dump()
```

---

# 3. External services

## 3.1 Kubernetes API

The Kubernetes API is the source of truth for cluster state.

The Python Kubernetes client converts HTTP operations into methods:

| Purpose | Python method |
|---|---|
| Read one pod | `v1.read_namespaced_pod(name, namespace)` |
| List pod events | `v1.list_namespaced_event(namespace, field_selector=...)` |
| Read deployment | `apps_v1.read_namespaced_deployment(name, namespace)` |

### Local authentication

When running on your laptop:

```python
config.load_kube_config()
```

This reads:

```text
C:\Users\<you>\.kube\config
```

It is the same kubeconfig used by `kubectl`.

### In-cluster authentication

When running inside Kubernetes:

```python
config.load_incluster_config()
```

This uses the pod's ServiceAccount and Kubernetes credentials.

The agent tries in-cluster mode first, then falls back to local kubeconfig:

```python
try:
    config.load_incluster_config()
except config.ConfigException:
    config.load_kube_config()
```

This dual-mode design lets the same code run locally and inside the cluster.

## 3.2 Prometheus HTTP API

Prometheus stores numeric metrics as time-series data.

Endpoints used by the agent:

| Endpoint | Purpose |
|---|---|
| `/api/v1/query` | Return a value at an instant |
| `/api/v1/query_range` | Return values over a time window |

The agent uses `httpx` to send HTTP requests:

```python
httpx.get(
    "http://localhost:9090/api/v1/query",
    params={"query": promql},
    timeout=10.0,
)
```

`params` is converted into the URL query string.

Example Prometheus response:

```json
{
  "status": "success",
  "data": {
    "result": [
      {
        "metric": {},
        "value": [1702567385, "24"]
      }
    ]
  }
}
```

Notice that `"24"` is a string. The code must convert it to an integer or float if numeric operations are required.

Locally, Prometheus is often reached through port-forward:

```text
http://localhost:9090
```

Inside Kubernetes, a Service URL would normally be used:

```text
http://prometheus.observability.svc:9090
```

## 3.3 Loki HTTP API

Loki stores log lines.

The agent uses:

```text
/loki/api/v1/query_range
```

Example LogQL:

```text
{namespace="kubesage-app", pod="payment-service"} |= "MEMORY_LEAK"
```

This reads:

```text
Find log streams in the kubesage-app namespace
belonging to the payment-service pod
and keep only lines containing MEMORY_LEAK.
```

LogQL operators:

| Operator | Meaning |
|---|---|
| `{namespace="x"}` | Select streams using labels |
| `\|= "text"` | Keep lines containing text |
| `!= "text"` | Remove lines containing text |

Example Loki response:

```json
{
  "status": "success",
  "data": {
    "result": [
      {
        "stream": {
          "namespace": "kubesage-app",
          "pod": "payment-service"
        },
        "values": [
          [
            "1797416191543259511",
            "2026-12-16 10:16:31 MEMORY_LEAK mode ENABLED"
          ]
        ]
      }
    ]
  }
}
```

Each value is:

```text
[nanosecond timestamp, log message]
```

The agent reshapes this into:

```python
{
    "timestamp": "1797416191543259511",
    "message": "2026-12-16 10:16:31 MEMORY_LEAK mode ENABLED",
}
```

## 3.4 Gemini API

Gemini receives text and returns JSON.

The important parts of the call are:

```python
response = client.models.generate_content(
    model=model_name,
    contents=prompt,
    config=types.GenerateContentConfig(
        response_mime_type="application/json",
        response_json_schema=json_schema,
        temperature=0.2,
    ),
)
```

### `response_mime_type`

```python
response_mime_type="application/json"
```

This tells Gemini to return JSON instead of prose.

### `response_json_schema`

```python
response_json_schema=IncidentReport.model_json_schema()
```

This tells Gemini the exact shape of the result.

Gemini is still an AI and can make mistakes. Pydantic validates the JSON after it is returned.

### `temperature`

`temperature=0.2` means the answer should be mostly factual and consistent.

| Temperature | Behavior |
|---|---|
| `0.0` | As deterministic as possible |
| `0.2` | Low creativity, suitable for diagnosis |
| `1.0` | Highly varied and creative |

---

# 4. The evidence bundle

The evidence bundle is the central data structure passed to Gemini.

```python
evidence = {
    "pod": {
        "name": "payment-service-...",
        "namespace": "kubesage-app",
        "phase": "Running",
        "containers": [],
        "env_vars": {},
    },
    "events": [],
    "metrics": {
        "memory_series": {},
        "restart_count": 24,
    },
    "logs": {
        "memory_leak_lines": [],
        "recent_lines": [],
    },
}
```

## 4.1 Why one bundle?

One bundle gives Gemini:

- Pod state
- Kubernetes events
- Restart metrics
- Memory metrics
- Memory-leak logs
- Recent logs
- Environment variable evidence

Gemini can compare multiple sources instead of relying on only one weak signal.

## 4.2 Reading nested evidence

For example:

```python
evidence["pod"]["containers"][0]["restart_count"]
```

means:

1. Open `pod`
2. Open `containers`
3. Select item 0
4. Read `restart_count`

It is useful to include exact paths in report evidence:

```text
pod.containers[0].restart_count = 24
```

This makes the result verifiable.

## 4.3 Stable shapes

Collection functions return predictable shapes.

If no memory data exists:

```python
{"pod": pod_name, "samples_mb": []}
```

If no Loki logs exist:

```python
[]
```

An empty list is usually better than `None` because downstream code can consistently iterate over it.

---

# 5. Python concepts used today

## 5.1 Modules and packages

A module is one `.py` file:

- `k8s.py`
- `prometheus.py`
- `loki.py`
- `investigator.py`
- `ai.py`

A package is a folder containing modules and an `__init__.py`:

```text
app/
├── __init__.py
├── k8s.py
├── prometheus.py
├── loki.py
├── investigator.py
└── ai.py
```

Inside the package:

```python
from . import k8s
```

The dot means “from this package.”

Outside the package:

```python
from app import k8s
```

The code first finds `app`, then finds `k8s.py`.

## 5.2 Dictionaries

A dictionary maps keys to values:

```python
pod = {
    "name": "payment-service",
    "phase": "Running",
    "restart_count": 24,
}
```

Read a value:

```python
pod["name"]
```

Safely read an optional value:

```python
pod.get("name")
```

If the key is missing, `.get()` returns `None`.

## 5.3 Lists

A list is an ordered collection:

```python
events = [
    {"reason": "BackOff"},
    {"reason": "Pulled"},
]
```

Read the first item:

```python
events[0]
```

Loop through it:

```python
for event in events:
    print(event["reason"])
```

## 5.4 Nested dictionaries

```python
evidence = {
    "pod": {
        "containers": [
            {"restart_count": 24}
        ]
    }
}
```

Read it with:

```python
evidence["pod"]["containers"][0]["restart_count"]
```

The brackets drill down one level at a time.

## 5.5 Type hints

Example:

```python
def get_pod(namespace: str, name: str) -> dict[str, Any]:
```

This says:

- `namespace` is a string
- `name` is a string
- The result is a dictionary
- Dictionary keys are strings
- Dictionary values can be any type

Common hints:

| Hint | Meaning |
|---|---|
| `str` | String |
| `int` | Integer |
| `bool` | True or false |
| `dict[str, Any]` | Dictionary with string keys |
| `list[dict]` | List of dictionaries |
| `str \| None` | String or `None` |

Python does not enforce all hints at runtime, but they improve readability and IDE support.

## 5.6 Pydantic

Pydantic turns a Python class into a validated data model.

```python
class Remediation(BaseModel):
    action: Literal[
        "restart_deployment",
        "rollback_deployment",
        "scale_replicas",
        "no_action",
    ]
    target: str
    reason: str
```

This means:

- `action` must be one of four names
- `target` must be a string
- `reason` must be a string

Valid:

```python
Remediation(
    action="rollback_deployment",
    target="payment-service",
    reason="Revert the memory leak configuration",
)
```

Invalid:

```python
Remediation(action="delete_namespace", ...)
```

Pydantic raises a validation error because `delete_namespace` is not allowed.

### Pydantic methods

| Method | Result |
|---|---|
| `model_dump()` | Plain Python dictionary |
| `model_dump_json()` | JSON string |
| `model_json_schema()` | JSON Schema dictionary |
| `model_validate_json(text)` | Parse and validate JSON |

## 5.7 Environment variables

```python
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
```

`os.getenv()` reads an environment variable.

If the variable is missing, `""` is used as the default.

Local `.env` loading:

```python
from dotenv import load_dotenv

load_dotenv()
```

In Kubernetes, environment variables are normally supplied by the Deployment and Secrets.

## 5.8 `try` / `except`

```python
try:
    response = call_external_service()
except Exception as error:
    logger.error(error)
    return []
```

Meaning:

1. Try the code.
2. If an exception occurs, execute the `except` block.
3. Continue safely or raise a final error.

The Gemini fallback uses `except` to try another model.

## 5.9 Fallback loop

```python
for model_name in GEMINI_FALLBACK_MODELS:
    try:
        return call_model(model_name)
    except Exception as error:
        logger.warning(error)
```

The loop attempts model 1, model 2, and later models until one succeeds.

`return` exits the function immediately when analysis succeeds.

## 5.10 Dictionary comprehension

Example:

```python
env_vars = {
    env.name: (env.value or "")
    for env in container.env
}
```

This is a short form of:

```python
env_vars = {}

for env in container.env:
    env_vars[env.name] = env.value or ""
```

Both create a dictionary.

## 5.11 Lambda

```python
lines.sort(key=lambda item: item["timestamp"])
```

A lambda is a small anonymous function.

The lambda means:

```text
Given an item, return item["timestamp"].
```

The sort function uses timestamps as the sort key.

---

# 6. File-by-file walkthrough

## 6.1 `config.py`

This file centralizes environment settings:

```python
APP_NAMESPACE = os.getenv("APP_NAMESPACE", "kubesage-app")
PROMETHEUS_URL = os.getenv("PROMETHEUS_URL", "http://localhost:9090")
LOKI_URL = os.getenv("LOKI_URL", "http://localhost:3100")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
```

Fallback models:

```python
GEMINI_FALLBACK_MODELS = [
    GEMINI_MODEL,
    "gemini-3.7-flash",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
]
```

**Design rule:** Other files import `config.X` and do not call `os.getenv()` themselves.

Changing Prometheus or Loki URLs should require editing only `config.py`.

## 6.2 `k8s.py`

### Module-level configuration

```python
def _load_config() -> None:
    try:
        config.load_incluster_config()
    except config.ConfigException:
        config.load_kube_config()


_load_config()
```

This runs when `app.k8s` is imported.

It tries to use cluster credentials first. This works in Kubernetes.

If that fails, it uses local kubeconfig. This works during development.

### Reading a pod

```python
def get_pod(namespace: str, name: str) -> dict[str, Any]:
    v1 = client.CoreV1Api()
    pod = v1.read_namespaced_pod(name=name, namespace=namespace)
```

`CoreV1Api()` provides core Kubernetes resources such as pods and events.

`read_namespaced_pod()` sends an HTTP GET for:

```text
/api/v1/namespaces/{namespace}/pods/{name}
```

### Container status

```python
for container_status in pod.status.container_statuses or []:
```

Container status can be `None` if a pod is still Pending.

`or []` makes this an empty list in that case so the loop is safe.

The code extracts:

- Container name
- Ready state
- Restart count
- Last termination reason
- Exit code
- Last finish time

### Previous terminated state

```python
last = (
    container_status.last_state.terminated
    if container_status.last_state
    and container_status.last_state.terminated
    else None
)
```

This nested check is needed because `last_state` and `terminated` may be `None`.

If they are available:

```python
last.reason
last.exit_code
last.finished_at
```

provides evidence for the crash.

### Environment variables

```python
env_vars: dict[str, dict[str, str]] = {}

for container in pod.spec.containers:
    env_vars[container.name] = {
        env.name: (env.value or "")
        for env in (container.env or [])
    }
```

The result is:

```json
{
  "payment-service": {
    "ENABLE_MEMORY_LEAK": "true",
    "LOG_LEVEL": "INFO"
  }
}
```

Environment variables in `valueFrom` may need extra resolution. Their direct string value is not always stored in `env.value`.

### Kubernetes events

The event query adds a field selector:

```python
field_selector=f"involvedObject.name={name}"
```

The code extracts only useful event fields:

- Type
- Reason
- Message
- Count
- First timestamp
- Last timestamp

The events are returned as simplified dictionaries.

## 6.3 `prometheus.py`

### Instant query helper

```python
def _query(promql: str) -> list[dict]:
    response = httpx.get(
        f"{config.PROMETHEUS_URL}/api/v1/query",
        params={"query": promql},
        timeout=10.0,
    )

    response.raise_for_status()
    return response.json()["data"]["result"]
```

Line-by-line:

1. Build the URL.
2. Send PromQL as a query parameter.
3. Set a timeout.
4. Raise an exception for HTTP 4xx/5xx.
5. Extract `data.result`.

### Range query helper

Range queries use:

```text
/api/v1/query_range
```

They add:

- `start`
- `end`
- `step`
- `query`

The result is a list of time-series objects.

### Restart count

Example PromQL:

```promql
sum(kube_pod_container_status_restarts_total{
  pod="payment-service",
  namespace="kubesage-app"
})
```

The function converts Prometheus string values to integers.

If no result exists, it returns `0` or an empty structure according to the chosen contract.

### Memory series

Example PromQL:

```promql
container_memory_working_set_bytes{
  pod="payment-service",
  namespace="kubesage-app",
  container!=""
}
```

`container!=""` excludes aggregate POD-level series.

The function converts bytes to MB:

```python
value_mb = float(value_bytes) / (1024 * 1024)
```

The resulting shape is:

```python
{
    "pod": pod_name,
    "samples_mb": [
        {"time": timestamp, "value_mb": value_mb}
    ],
}
```

If no data exists:

```python
{"pod": pod_name, "samples_mb": []}
```

## 6.4 `loki.py`

### Query function

```python
def query_logs(
    pod_name: str,
    contains: str | None = None,
    minutes_back: int = 30,
    limit: int = 100,
) -> list[dict]:
```

`contains: str | None = None` means the text filter is optional.

Build the LogQL:

```python
logql = f'{{namespace="{namespace}", pod="{pod_name}"}}'

if contains:
    logql += f' |= "{contains}"'
```

Optional filter example:

```text
{namespace="kubesage-app",pod="payment-service"} |= "MEMORY_LEAK"
```

### Loki time format

Loki uses nanoseconds:

```python
end_ns = int(time.time() * 1_000_000_000)
start_ns = end_ns - (minutes_back * 60 * 1_000_000_000)
```

Breakdown:

- `time.time()` gives Unix seconds
- Multiply by `1e9` to obtain nanoseconds
- Subtract minutes × 60 × `1e9`

### Defensive response handling

```python
payload = response.json()

if payload.get("status") != "success":
    logger.warning("Loki query failed: %s", payload)
    return []
```

If Loki fails, no exception should crash the whole investigation.

The agent instead receives an empty log list.

### Flatten Loki streams

Loki results are grouped by stream.

The code flattens them:

```python
lines = []

for stream in payload["data"]["result"]:
    for timestamp, message in stream["values"]:
        lines.append({
            "timestamp": timestamp,
            "message": message,
        })

lines.sort(key=lambda item: item["timestamp"])
```

`lambda item: item["timestamp"]` tells `sort()` to sort based on the timestamp.

## 6.5 `investigator.py`

This file combines evidence only:

```python
def collect_evidence(namespace: str, pod_name: str) -> dict:
    return {
        "pod": k8s.get_pod(namespace, pod_name),
        "events": k8s.get_events(namespace, pod_name, limit=20),
        "metrics": {
            "memory_series":
                prometheus.get_pod_memory_series(pod_name),
            "restart_count":
                prometheus.get_restart_count(pod_name),
        },
        "logs": {
            "memory_leak_lines":
                loki.query_logs(
                    pod_name,
                    contains="MEMORY_LEAK",
                    minutes_back=30,
                    limit=50,
                ),
            "recent_lines":
                loki.query_logs(
                    pod_name,
                    minutes_back=10,
                    limit=30,
                ),
        },
    }
```

This function does not call Gemini.

That separation has several advantages:

- The evidence can be tested with `--skip-ai`
- External APIs are easier to debug
- The LLM prompt cannot hide evidence collection bugs
- Evidence collection can be reused by another interface or report format

## 6.6 `ai.py`

### Remediation model

```python
class Remediation(BaseModel):
    action: Literal[
        "restart_deployment",
        "rollback_deployment",
        "scale_replicas",
        "no_action",
    ]
    target: str
    reason: str
```

The `Literal` list is an allowlist.

Gemini cannot safely output an action outside those four names.

### Incident report model

```python
class IncidentReport(BaseModel):
    root_cause: str
    evidence: list[str]
    confidence: Literal["low", "medium", "high"]
    recommended_remediation: Remediation
    risk: Literal["low", "medium", "high"]
    needs_approval: bool
```

This is the top-level schema.

`recommended_remediation: Remediation` is a nested Pydantic model.

Pydantic model methods:

```python
report.model_dump()
report.model_dump_json()
report.model_validate_json(json_text)
IncidentReport.model_json_schema()
```

### Gemini client

```python
def _build_client() -> genai.Client:
    if not config.GEMINI_API_KEY:
        raise ValueError("GEMINI_API_KEY is not set")

    return genai.Client(
        api_key=config.GEMINI_API_KEY,
        http_options=types.HttpOptions(
            retry_options=types.HttpRetryOptions(
                attempts=4,
                initial_delay=2.0,
                max_delay=30.0,
                http_status_codes=[
                    408, 429, 500, 502, 503, 504
                ],
            )
        ),
    )
```

The retry configuration means:

- Retry up to four attempts
- Start at two-second delay
- Never delay more than 30 seconds
- Retry transient HTTP statuses

### Prompt building

```python
prompt = (
    f"{SYSTEM_PROMPT}\n\n"
    f"EVIDENCE BUNDLE:\n```json\n"
    f"{json.dumps(evidence, indent=2, default=str)}\n"
    f"```\n\n"
    f"Produce the incident report."
)
```

The prompt has three parts:

1. System instructions
2. Evidence as JSON
3. A final instruction

`default=str` handles datetime and Kubernetes objects that are not directly JSON serializable.

### Model call

```python
response = client.models.generate_content(
    model=model_name,
    contents=prompt,
    config=types.GenerateContentConfig(
        response_mime_type="application/json",
        response_json_schema=json_schema,
        temperature=0.2,
    ),
)
```

The response is parsed:

```python
return IncidentReport.model_validate_json(response.text)
```

This step both parses JSON and validates fields.

## 6.7 `main.py`

### Alert model

```python
class AlertmanagerAlert(BaseModel):
    status: str
    labels: dict[str, str]
    annotations: dict[str, str]
    startsAt: str
```

### Webhook model

```python
class AlertmanagerWebhook(BaseModel):
    receiver: str
    status: str
    alerts: list[AlertmanagerAlert]
```

FastAPI receives JSON and converts it into these Pydantic objects.

If a required field is missing, FastAPI responds with HTTP 422 and does not call the investigation.

### Webhook handler

```python
@app.post("/webhook/alert")
def receive_alert(payload: AlertmanagerWebhook) -> dict:
```

For each alert:

```python
for alert in payload.alerts:
    pod = alert.labels.get("pod")

    if not pod:
        continue

    try:
        evidence = investigator.collect_evidence(...)
        report = ai.analyze_incident(evidence)
        results.append({
            "alert": alert.labels.get("alertname"),
            "pod": pod,
            "report": report.model_dump(),
        })
    except Exception as error:
        results.append({
            "pod": pod,
            "error": str(error),
        })
```

The per-alert `try/except` prevents one bad alert from crashing the whole webhook.

### Final response

```python
return {
    "investigated": len(results),
    "results": results,
}
```

## 6.8 `scripts/test_investigate.py`

### Import path

```python
sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1]),
)
```

When running a script, Python may search `scripts/` for imports.

The project root is inserted so:

```python
from app import ai, config, investigator
```

works.

### Argument parsing

```python
parser.add_argument("--pod", required=True)
parser.add_argument("--namespace", default="kubesage-app")
parser.add_argument("--skip-ai", action="store_true")
```

- `--pod` is required
- `--namespace` has a default
- `--skip-ai` is a boolean flag

### Evidence output

```python
evidence = investigator.collect_evidence(...)
print(json.dumps(evidence, indent=2, default=str))
```

`--skip-ai` prints evidence only.

This is useful for confirming that Kubernetes, Prometheus, and Loki are working before Gemini is called.

---

# 7. Gemini analysis and fallback

## 7.1 Retry

Retry means:

```text
Try the same model again.
```

The SDK retry configuration handles short failures such as:

- 503 service unavailable
- 429 rate limit
- 502 bad gateway
- Timeout

Backoff delays the next attempt instead of retrying immediately.

## 7.2 Model fallback

Fallback means:

```text
If model A cannot complete the task, try model B.
```

Typical order:

1. `gemini-3.8-flash`
2. `gemini-3.7-flash`
3. `gemini-3.5-flash`
4. `gemini-3.5-flash-lite`

The loop:

```python
for model_name in config.GEMINI_FALLBACK_MODELS:
    try:
        response = client.models.generate_content(...)
        return IncidentReport.model_validate_json(response.text)
    except Exception as error:
        logger.warning(
            "Model %s failed: %s",
            model_name,
            error,
        )
```

The first successful model exits the function.

If all models fail:

```python
raise RuntimeError(
    f"All Gemini models failed. Last error: {last_error}"
) from last_error
```

## 7.3 Your fallback run

Your run showed one visible warning:

```text
Model gemini-3.7-flash failed (ServerError): 503 UNAVAILABLE
```

The likely sequence was:

```text
gemini-3.8-flash -> SDK retries -> 503
gemini-3.7-flash -> SDK retries -> 503
gemini-3.5-flash or 3.5-flash-lite -> success
```

You may not have seen the earlier 3.8 failure because it was not visible in the final output or had been retried and logged earlier.

Success itself is not always logged. It simply returns the report.

---

# 8. How to run and test

## 8.1 Start FastAPI

```bash
cd services/agent
uvicorn app.main:app --reload --port 8000
```

Open API docs:

```text
http://localhost:8000/docs
```

## 8.2 Health endpoint

```bash
curl http://localhost:8000/health
```

## 8.3 Evidence-only test

```bash
python scripts/test_investigate.py \
  --pod payment-service-77c54f7ccf-jvhtx \
  --skip-ai
```

Use this to:

- Verify Kubernetes access
- Verify Prometheus queries
- Verify Loki queries
- Inspect evidence
- Test the pod name

## 8.4 Complete test

```bash
python scripts/test_investigate.py \
  --pod payment-service-77c54f7ccf-jvhtx
```

This runs:

```text
Evidence collection -> Gemini -> Pydantic -> report
```

## 8.5 Send a webhook

```bash
curl -X POST http://localhost:8000/webhook/alert \
  -H "Content-Type: application/json" \
  -d @alert.json
```

---

# 9. Your actual incident output

## 9.1 Pod state

```json
{
  "name": "payment-service-77c54f7ccf-jvhtx",
  "phase": "Running",
  "containers": [
    {
      "ready": false,
      "restart_count": 24,
      "last_terminated_reason": "OOMKilled",
      "last_exit_code": 137,
      "last_finished_at":
        "2026-12-16T10:42:43+00:00"
    }
  ]
}
```

### Key reads

| Field | Meaning |
|---|---|
| `phase: Running` | Pod object is running, but a container may be crashing |
| `ready: false` | Container readiness failed |
| `restart_count: 24` | Container restarted 24 times |
| `OOMKilled` | The process was killed because memory was exceeded |
| `exit_code: 137` | `128 + 9`, indicating SIGKILL |
| `last_finished_at` | Time of the latest container termination |

## 9.2 Memory leak cycle

The logs showed a repeating pattern:

```text
10:16:31 MEMORY_LEAK mode ENABLED
10:16:31 MEMORY_LEAK chunks=1 total_mb=32
10:16:32 MEMORY_LEAK chunks=2 total_mb=64
10:16:33 MEMORY_LEAK chunks=3 total_mb=96
10:16:35 MEMORY_LEAK chunks=4 total_mb=128
10:16:36 MEMORY_LEAK chunks=5 total_mb=160
10:16:37 MEMORY_LEAK chunks=6 total_mb=192
        |
        v
OOMKilled
        |
        v
Container restarted
        |
        v
Cycle repeats
```

It took approximately seven seconds for one cycle to reach 192 MB.

A 192 MB application plus existing memory reached the container limit and was killed.

## 9.3 Smoking gun

The pod environment contained:

```json
"env_vars": {
  "payment-service": {
    "ENABLE_MEMORY_LEAK": "true",
    "LOG_LEVEL": "INFO"
  }
}
```

The strongest direct evidence was:

```text
ENABLE_MEMORY_LEAK=true
```

This matched:

- The repeated memory leak log lines
- Progressive memory growth
- Repeated OOMKilled restarts

## 9.4 Kubernetes events

The pod events showed:

- BackOff
- Count around 76
- Increasing restart delay
- CrashLoopBackOff behavior

The `SandboxChanged` event showed the pod was recreated, but the environment leak flag persisted.

That meant the cause existed in the pod template or Deployment configuration, not only in one process.

## 9.5 Memory metric limitation

Your memory series returned only one sample:

```json
{
  "pod": "payment-service-77c54f7ccf-jvhtx",
  "samples_mb": [
    {
      "time": 1797417766.415,
      "value_mb": 2.7
    }
  ]
}
```

The container memory metric includes a container instance or cgroup label.

Every restart creates a new container ID and potentially a new time series.

The code selected:

```python
result[0]["values"]
```

This selected one series only.

The better query is:

```promql
sum by (pod) (
  container_memory_working_set_bytes{
    pod="payment-service",
    namespace="kubesage-app",
    container!=""
  }
)
```

This aggregates memory across container instances.

The diagnosis was still correct because it had:

- OOMKilled reason
- Exit code 137
- Restart count 24
- Memory leak logs
- Environment variable evidence
- Kubernetes BackOff events

Multiple independent evidence sources were stronger than the one weak memory sample.

---

# 10. Your Gemini report

The report was:

```json
{
  "root_cause":
    "The payment-service container is repeatedly crashing due to OOMKilled caused by ENABLE_MEMORY_LEAK=true.",
  "evidence": [
    "restart_count is 24",
    "last_terminated_reason is OOMKilled",
    "last_exit_code is 137",
    "ENABLE_MEMORY_LEAK is true",
    "Logs show memory growth to 192 MB",
    "Kubernetes reports repeated BackOff events"
  ],
  "confidence": "high",
  "recommended_remediation": {
    "action": "rollback_deployment",
    "target": "payment-service",
    "reason":
      "Roll back to the previous stable deployment configuration."
  },
  "risk": "medium",
  "needs_approval": true
}
```

## 10.1 Field evaluation

| Field | Assessment | Reason |
|---|---|---|
| `root_cause` | Correct | Identifies OOMKilled and the memory leak flag |
| `evidence` | Correct | Every key claim is in the evidence bundle |
| `confidence: high` | Justified | Several independent sources agree |
| `action: rollback_deployment` | Allowed | On Pydantic allowlist |
| `risk: medium` | Reasonable | Rollback changes running state |
| `needs_approval: true` | Correct | State-changing actions require approval |

No major confabulated evidence was present.

## 10.2 Why the report is trustworthy

Each claim can be checked:

```text
restart_count=24
  -> pod.containers[0].restart_count

exit_code=137
  -> pod.containers[0].last_exit_code

ENABLE_MEMORY_LEAK=true
  -> pod.env_vars.payment-service

192 MB memory logs
  -> logs.memory_leak_lines

BackOff count
  -> events
```

This is evidence-grounded output rather than only model opinion.

---

# 11. Weaknesses and improvements

## 11.1 Memory query aggregation

Fix the PromQL to aggregate all container instances:

```promql
sum by (pod) (
  container_memory_working_set_bytes{
    pod="payment-service",
    namespace="kubesage-app",
    container!=""
  }
)
```

## 11.2 Deployment history

Read the Deployment to capture:

- Environment variables
- Container image
- Resource requests and limits
- Replica count
- Deployment generation
- Previous revision

This can explain whether the memory leak flag was recently changed.

## 11.3 Incident persistence

Store reports in PostgreSQL:

- Incident ID
- Pod name
- Alert name
- Evidence JSON
- Report JSON
- Status
- Created time

Example ID:

```text
INC-0042
```

## 11.4 Evidence source failures

If Loki is unavailable, evidence collection should return:

```python
"logs": {
    "error": "Loki unavailable"
}
```

Gemini can then say that log evidence is unavailable instead of the whole investigation crashing.

## 11.5 Prompt size

Limit:

- Log lines
- Log line length
- Event count
- Metric samples
- Total prompt size

Example:

```python
message[:500]
```

This prevents huge pod logs from filling the context window.

## 11.6 Success logging

Add an INFO log for successful model selection:

```python
logger.info("Gemini succeeded with model=%s", model_name)
```

This makes fallback behavior easier to understand.

---

# 12. Debugging guide

## 12.1 Alert reception

Check:

- [ ] Is FastAPI running?
- [ ] Is `/webhook/alert` reachable?
- [ ] Does the alert contain `pod`?
- [ ] Does Pydantic accept the webhook shape?

## 12.2 Kubernetes

Check:

```bash
kubectl get pod <pod> -n kubesage-app
```

Local:

- Is kubeconfig valid?
- Is the correct context selected?

In cluster:

- Is the ServiceAccount configured?
- Does it have pod and event permissions?

## 12.3 Prometheus

Check:

- Is port-forward or Service routing working?
- Is the pod name exact?
- Does PromQL return `data.result`?
- Is the time range valid?

## 12.4 Loki

Check:

- Is Loki reachable?
- Does LogQL return `status: success`?
- Does the pod label exist?
- Is Promtail shipping the logs?
- Is the nanosecond time range valid?

## 12.5 Gemini

Check:

- Is `GEMINI_API_KEY` set?
- Is `GEMINI_MODEL` valid?
- Did retries finish?
- Did fallback try the next model?
- Did Pydantic validation succeed?

## 12.6 Output

Check:

- Is the root cause supported?
- Are evidence strings traceable?
- Is confidence justified?
- Is the action allowed?
- Is `needs_approval=true` for state-changing actions?

---

# 13. Vocabulary

| Term | Meaning |
|---|---|
| Module | A `.py` file |
| Package | A folder of Python modules |
| Pydantic model | A class that validates its fields |
| `model_dump()` | Convert Pydantic object to dict |
| `model_validate_json()` | Parse and validate JSON |
| `model_json_schema()` | Generate JSON Schema |
| `Literal` | Restrict a value to allowed options |
| F-string | String interpolation: `f"{value}"` |
| Dict comprehension | Compact syntax to build dictionaries |
| Lambda | Small anonymous function |
| `try / except` | Catch and handle exceptions |
| `httpx.get()` | Send an HTTP GET request |
| `raise_for_status()` | Raise exception for HTTP 4xx/5xx |
| `os.getenv()` | Read an environment variable |
| `load_dotenv()` | Load `.env` into environment |
| `argparse` | Parse command-line arguments |
| `sys.path.insert()` | Add an import directory |
| FastAPI decorator | Register an HTTP route |
| Structured output | AI response following a fixed schema |
| Evidence bundle | Complete snapshot of incident evidence |
| Retry | Repeat the same model call |
| Fallback | Try another model |

---

# 14. Day 3 status

## Achievements

- [ ] FastAPI agent receives alerts
- [ ] Kubernetes pod state is collected
- [ ] Kubernetes events are collected
- [ ] Prometheus metrics are collected
- [ ] Loki logs are collected
- [ ] One evidence bundle is assembled
- [ ] Gemini creates a structured report
- [ ] Pydantic validates the report
- [ ] Retry and fallback handling work
- [ ] The real OOMKilled incident was investigated
- [ ] The diagnosis matches the actual evidence

## What you can explain now

- Why evidence is collected before Gemini
- Why Pydantic is used
- Why a pod can be Running but not Ready
- Why exit code 137 means SIGKILL
- Why `ENABLE_MEMORY_LEAK=true` is strong evidence
- Why multiple evidence sources increase confidence
- What retry and fallback mean
- Why memory aggregation needs improvement

## CV-style description

> Built an AI SRE investigation agent that receives Alertmanager webhooks, collects evidence from Kubernetes, Prometheus, and Loki, and uses Gemini structured outputs with Pydantic validation to produce evidence-grounded incident reports. Implemented retry handling and model fallback for service availability.

---

# 15. Day 4 preview

Day 4 will move the agent from local testing to a deployed KubeSage system.

## Docker

Containerize the agent.

## Kubernetes deployment

Deploy:

- Deployment
- Service
- Secret
- ServiceAccount
- Role
- RoleBinding

## Alertmanager integration

Alertmanager will POST directly to:

```text
http://kubesage-agent.kubesage-app.svc:8000/webhook/alert
```

## PostgreSQL persistence

Store:

- Incident ID
- Pod
- Alert
- Evidence
- Report
- Status
- Timestamp

## Complete loop

```text
Memory leak
    |
    v
OOMKilled
    |
    v
Prometheus alert
    |
    v
Alertmanager webhook
    |
    v
Agent collects evidence
    |
    v
Gemini diagnoses incident
    |
    v
PostgreSQL stores report
    |
    v
UI displays incident
```
