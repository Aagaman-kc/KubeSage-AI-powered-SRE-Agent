# Day 1 — Foundation

## Overview

Welcome to Day 1. Today is all about getting the ground beneath our feet: a real cluster, a real service, and watching it crash and restart on command. No AI yet, no UI yet — that comes later. But by tonight you'll have a running payment service that you can break and watch Kubernetes handle.

We learn by doing. I'll explain why at each step and give you exact commands and files.

## Day 1 goals (checklist we'll hit)

- [ ] Repo structure + git initialized
- [ ] kind cluster running
- [ ] Payment Service (FastAPI) with a memory-leak mode
- [ ] PostgreSQL deployed
- [ ] Both deployed in a kubesage-app namespace with proper resource limits and probes
- [ ] Service responds to curl from your laptop
- [ ] You can trigger the memory leak, watch the pod get OOMKilled and restart, and see the restart count climb
- [ ] Screenshots taken (this is portfolio gold even without UI)

That's it. No observability stack yet — that's Day 2.

## 1. Repo structure

Create this layout. It looks like overkill on Day 1, but it pays off by Day 3 when the agent arrives.
```text
kubesage/
├── README.md
├── .gitignore
├── Makefile
├── services/
│   └── payment-service/
│       ├── app/
│       │   ├── __init__.py
│       │   └── main.py
│       ├── requirements.txt
│       └── Dockerfile
├── infra/
│   ├── kind/
│   │   └── kind-config.yaml
│   ├── k8s/
│   │   └── app/
│   │       ├── namespace.yaml
│   │       ├── postgres-secret.yaml
│   │       ├── postgres-deployment.yaml
│   │       ├── postgres-service.yaml
│   │       ├── payment-service-deployment.yaml
│   │       └── payment-service-service.yaml
│   └── helm-values/          (empty for now — Day 2)
└── docs/
    └── screenshots/          (we'll save captures here)
```

Naming conventions we're locking in:

| Thing | Convention | Example |
| --- | --- | --- |
| Folders / files | kebab-case | payment-service/ |
| Python files/modules | snake_case | main.py, memory_leak.py |
| K8s resources | kebab-case | payment-service |
| K8s labels (app) | kebab-case | app: payment-service |
| Namespace | kebab-case | kubesage-app |
| Docker image | kubesage/<service>:<version> | kubesage/payment-service:0.1.0 |
| Env vars | SCREAMING_SNAKE_CASE | ENABLE_MEMORY_LEAK |

### `.gitignore`

```gitignore
# Python
__pycache__/
*.pyc
.venv/

# Node
node_modules/

# Local
.env
.DS_Store

# Kind — don't commit generated kubeconfig
kind-config.kubeconfig
```

### Makefile — small, but saves you typing all week

```makefile

.PHONY: cluster-up cluster-down build-payment load-payment deploy-app clean

CLUSTER_NAME ?= kubesage
IMAGE_TAG    ?= 0.1.0
PAYMENT_IMG  ?= kubesage/payment-service:$(IMAGE_TAG)

cluster-up:
	kind create cluster --config infra/kind/kind-config.yaml --name $(CLUSTER_NAME)

cluster-down:
	kind delete cluster --name $(CLUSTER_NAME)

build-payment:
	docker build -t $(PAYMENT_IMG) services/payment-service

load-payment:
	kind load docker-image $(PAYMENT_IMG) --name $(CLUSTER_NAME)

deploy-app:
	kubectl apply -f infra/k8s/app/

clean: cluster-down
```

### kind cluster configuration

```yaml
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
name: kubesage
nodes:
  - role: control-plane
    extraPortMappings:
      - containerPort: 30080   # payment-service NodePort
        hostPort: 30080
        protocol: TCP
      - containerPort: 30081   # frontend NodePort (Day 2+)
        hostPort: 30081
        protocol: TCP
      - containerPort: 30030   # Grafana NodePort (Day 2)
        hostPort: 30030
        protocol: TCP
```

The nodes section defines the virtual machine (a Docker container) that runs your local Kubernetes cluster or kind, and extraPortMappings opens new doors (ports) so your Windows browser or tools can reach services running inside that cluster.
- `protocol`: The network rule used for the traffic—here TCP, which is the standard protocol for HTTP/web traffic(tcp support both http and https).
- `containerPort`: The port inside the kind Docker container (the Kubernetes node) that receives traffic.
- `hostPort`: The port on your computer (localhost) that forwards traffic into that containerPort.

Create it:
```bash
make cluster-up
kubectl config use-context kind-kubesage
kubectl cluster-info
kubectl get nodes
```

What to see: one node named kubesage-control-plane, status Ready


## 2. Payment Service

### Create a Python virtual environment

```bash
cd services/payment-service
```

```bash
python3 -m venv .venv
source .venv/bin/activate
```

```powershell
.venv\Scripts\Activate.ps1
```

Append in `.gitignore`:

```gitignore
.venv/
venv/
__pycache__/
*.pyc
.env
!.env.example
```

### Write `requirements.txt` first

`services/payment-service/requirements.txt` — just three packages, all we need today:

```text
fastapi==0.115.0
uvicorn[standard]==0.32.0
python-dotenv==1.0.1
```

Why each:

    fastapi — the web framework (routing, JSON parsing).

    uvicorn — the server that actually runs the app. [standard] pulls in the fast async bits.

    python-dotenv — lets us read .env files during local dev.

Pinned versions matter: == means "exactly this version." Without pinning, pip install grabs the latest and your build can break tomorrow.

```bash
pip install -r requirements.txt
pip list | grep -E "fastapi|uvicorn|dotenv"
```

### `main.py`
```python
import asyncio
import logging
import os
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI
from pydantic import BaseModel

# Load .env when running locally. In Docker/Kubernetes, no .env exists,
# so this silently does nothing and env vars are read directly.
load_dotenv()

# ---- Logging ---------------------------------------------------------------
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s - %(message)s",
)
logger = logging.getLogger("payment-service")

# ---- Memory leak settings --------------------------------------------------
# Every second we allocate a new 32 MB block and never free it.
# With a 256 Mi container limit, we hit OOM in ~6-8 seconds.
CHUNK_MB = 32
INTERVAL_SECONDS = 1

_leaked_chunks: list[bytearray] = []


async def memory_leak_loop() -> None:
    """Background task that eats memory forever. Only started if flag is on."""
    logger.warning("MEMORY_LEAK mode ENABLED")
    while True:
        chunk = bytearray(CHUNK_MB * 1024 * 1024)
        _leaked_chunks.append(chunk)
        logger.warning(
            "MEMORY_LEAK chunks=%d total_mb=%d",
            len(_leaked_chunks),
            len(_leaked_chunks) * CHUNK_MB,
        )
        await asyncio.sleep(INTERVAL_SECONDS)


# ---- FastAPI app -----------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Runs on startup and shutdown."""
    if os.getenv("ENABLE_MEMORY_LEAK", "false").lower() == "true":
        asyncio.create_task(memory_leak_loop())
    yield


app = FastAPI(title="KubeSage Payment Service", lifespan=lifespan)


class PaymentRequest(BaseModel):
    amount: float
    currency: str = "NPR"


@app.get("/health")
def health():
    """Kubernetes probes hit this."""
    return {"status": "ok"}


@app.post("/pay")
def pay(req: PaymentRequest):
    """Pretend to process a payment."""
    logger.info("Payment processed amount=%s currency=%s", req.amount, req.currency)
    return {"status": "success", "amount": req.amount, "currency": req.currency}


@app.get("/leak-status")
def leak_status():
    """For debugging — shows how much memory the leak has eaten."""
    return {
        "leak_enabled": os.getenv("ENABLE_MEMORY_LEAK", "false").lower() == "true",
        "leaked_chunks": len(_leaked_chunks),
        "leaked_mb": len(_leaked_chunks) * CHUNK_MB,
        "database_url_configured": bool(os.getenv("DATABASE_URL")),
    }
```
### How the memory leak works

There are three important things here.

#### A. `CHUNK_MB = 32`

Every time the program runs its allocation operation, it creates a block of memory approximately 32 MB in size.

#### B. `INTERVAL_SECONDS = 1`

The program waits one second between allocations.

#### C. `_leaked_chunks = []`

This is an empty Python list.

The important part is that the program will keep putting the allocated memory blocks inside this list.
In Python, bytearray(size) creates a block of size bytes initialized to zeros (0x00), not random data—and the memory is actually allocated and committed by the OS when you create it.
#### How It Works in Practice

- Zero-filled, not random: Calling `bytearray(32 * 1024 * 1024)` allocates
  32 MB of bytes set to 0 (`\x00`). There is no randomness unless you
  explicitly fill it.

### 1. Logger (logging)
Python's logging module records events happening inside the application.
```python
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s - %(message)s",
)
logger = logging.getLogger("payment-service")
```

- `basicConfig()` configures how logs are displayed.
- `level` determines which log messages are recorded (INFO, WARNING, ERROR, etc.).
- `format` defines the log structure: timestamp, severity, logger name, and message.
- `getLogger()` creates a named logger called `payment-service`.

Example:
```text
2026-12-14  INFO payment-service - Payment processed amount=500
2026-12-14  WARNING payment-service - MEMORY_LEAK chunks=3 total_mb=96
```
In our code, the logger doesn't permanently store data anywhere by itself. It writes log messages to the output stream.

The application uses:
- `logger.info()` for normal events.
- `logger.warning()` for unusual events, such as memory leak simulation.
These logs can later be collected by Loki for monitoring and investigation.

### 2. Lifespan (`asynccontextmanager`)
Lifespan manages the startup and shutdown lifecycle of a FastAPI application.
```python
@asynccontextmanager
async def lifespan(app: FastAPI):
    if os.getenv("ENABLE_MEMORY_LEAK", "false").lower() == "true":
        asyncio.create_task(memory_leak_loop())
    yield
```

Here's what happens:
1. **Startup:** FastAPI starts and executes the code before `yield`.
2. **Condition check:** It checks whether `ENABLE_MEMORY_LEAK` is set to true.
3. **Background task:** `asyncio.create_task()` starts the memory leak loop without blocking application startup.
4. **Yield:** The application continues running and accepting requests.
5. **Shutdown:** Code after `yield` would execute when FastAPI shuts down.

The lifespan function is registered here:
```python
app = FastAPI(
    title="KubeSage Payment Service",
    lifespan=lifespan,
)
```

Important: `asyncio.create_task()` schedules the background coroutine; it
doesn't wait for the infinite loop to finish.

### Local environment and endpoint checks

```dotenv
ENABLE_MEMORY_LEAK=false
LOG_LEVEL=INFO
DATABASE_URL=postgresql://kubesage:kubesage-dev-password@localhost:5432/kubesage
```

```bash
uvicorn app.main:app --reload --port 8000
# health check
curl -s http://localhost:8000/health
# {"status":"ok"}

# Pay
curl -s -X POST http://localhost:8000/pay \
  -H "Content-Type: application/json" \
  -d '{"amount": 42.50}'
# {"status":"success","amount":42.5,"currency":"USD"}


# Status
curl -s http://localhost:8000/leak-status
# {"leak_enabled":false,"leaked_chunks":0,"leaked_mb":0,"database_url_configured":true}
```

### Enable memory-leak mode locally

Change `.env`:

```dotenv
ENABLE_MEMORY_LEAK=true
LOG_LEVEL=INFO
DATABASE_URL=postgresql://kubesage:kubesage-dev-password@localhost:5432/kubesage
```

Observed output:
```text
(.venv) PS C:\projects\kubesage\services\payment-service> uvicorn app.main:app --reload --port 8000
INFO:     Started server process [4388]
INFO:     Waiting for application startup.
2026-12-14 13:20:30,495 WARNING payment-service - MEMORY_LEAK mode ENABLED
2026-12-14 13:20:30,505 WARNING payment-service - MEMORY_LEAK chunks=1 total_mb=32
INFO:     Application startup complete.
2026-12-14 13:20:31,527 WARNING payment-service - MEMORY_LEAK chunks=2 total_mb=64
2026-12-14 13:20:32,549 WARNING payment-service - MEMORY_LEAK chunks=3 total_mb=96
2026-12-14 13:20:33,589 WARNING payment-service - MEMORY_LEAK chunks=4 total_mb=128
2026-12-14 13:20:34,610 WARNING payment-service - MEMORY_LEAK chunks=5 total_mb=160
2026-12-14 13:20:35,644 WARNING payment-service - MEMORY_LEAK chunks=6 total_mb=192
2026-12-14 13:20:36,659 WARNING payment-service - MEMORY_LEAK chunks=7 total_mb=224
2026-12-14 13:20:37,704 WARNING payment-service - MEMORY_LEAK chunks=8 total_mb=256
2026-12-14 13:20:38,750 WARNING payment-service - MEMORY_LEAK chunks=9 total_mb=288
2026-12-14 13:20:39,796 WARNING payment-service - MEMORY_LEAK chunks=10 total_mb=320
2026-12-14 13:20:40,818 WARNING payment-service - MEMORY_LEAK chunks=11 total_mb=352
2026-12-14 13:20:41,847 WARNING payment-service - MEMORY_LEAK chunks=12 total_mb=384
2026-12-14 13:20:42,881 WARNING payment-service - MEMORY_LEAK chunks=13 total_mb=416
2026-12-14 13:20:43,882 WARNING payment-service - MEMORY_LEAK chunks=14 total_mb=448
2026-12-14 13:20:44,897 WARNING payment-service - MEMORY_LEAK chunks=15 total_mb=480
2026-12-14 13:20:45,921 WARNING payment-service - MEMORY_LEAK chunks=16 total_mb=512
2026-12-14 13:20:46,953 WARNING payment-service - MEMORY_LEAK chunks=17 total_mb=544
2026-12-14 13:20:47,966 WARNING payment-service - MEMORY_LEAK chunks=18 total_mb=576


PS C:\projects\kubesage> curl -s http://localhost:8000/leak-status
{"leak_enabled":true,"leaked_chunks":17,"leaked_mb":544,"database_url_configured":true}
```


## 3. Build the payment-service image

### 3.1 Dockerfile

Create services/payment-service/Dockerfile:
```dockerfile
FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

Key points:

- `python:3.12-slim` — small base image (~120 MB).

- `COPY requirements.txt` before `COPY app` — this way, when you edit app code, Docker reuses the cached pip install layer. Big speed win.

- `.env` is not copied — config comes from outside at runtime.

- `--host 0.0.0.0` — inside a container, must bind to all interfaces or k8s can't reach it.


### 3.2 Add a `.dockerignore` next to the Dockerfile

```text

.venv/
__pycache__/
*.pyc
.env
.env.example
```

This makes the build faster and prevents the .venv/ folder (which can be 100+ MB) from being sent to the Docker daemon.
### 3.3 Build

From repo root:
```bash
make build-payment
```

Equivalent to:
```bash
docker build -t kubesage/payment-service:0.1.0 services/payment-service
```

First build takes ~60–90s (downloads base image + pip installs). Subsequent builds ~3s.

Verify:
```bash
docker images | grep payment-service
# kubesage/payment-service   0.1.0   abc123   2 minutes ago   ~150MB
```

### 3.4 Load into kind

```bash
make load-payment
```

Equivalent to:
```bash
kind load docker-image kubesage/payment-service:0.1.0 --name kubesage
```

- Why? kind's nodes are separate Docker containers with their own image cache.
  kind load copies the image in. Without this step you get ImagePullBackOff.

Confirm it loaded:
```bash
docker exec kubesage-control-plane crictl images | grep payment
# docker.io/kubesage/payment-service  0.1.0   ...
```


## 4. Kubernetes manifests

All under infra/k8s/app/. Six small files.
### 4.1 `namespace.yaml`

```yaml
apiVersion: v1
kind: Namespace
metadata:
  name: kubesage-app
```

### 4.2 `postgres-secret.yaml`

```yaml
apiVersion: v1
kind: Secret
metadata:
  name: postgres-credentials
  namespace: kubesage-app
type: Opaque
stringData:
  POSTGRES_USER: kubesage
  POSTGRES_PASSWORD: kubesage-dev-password
  POSTGRES_DB: kubesage
```

- Dev-only credentials. In a real project, use a secrets manager. Add a README
  note saying that — shows you know the difference.

### 4.3 `postgres-deployment.yaml`

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: postgres
  namespace: kubesage-app
  labels:
    app: postgres
spec:
  replicas: 1
  selector:
    matchLabels:
      app: postgres
  template:
    metadata:
      labels:
        app: postgres
    spec:
      containers:
        - name: postgres
          image: postgres:16-alpine
          ports:
            - containerPort: 5432
          envFrom:
            - secretRef:
                name: postgres-credentials
          resources:
            requests:
              memory: "128Mi"
              cpu: "100m"
            limits:
              memory: "256Mi"
              cpu: "500m"
          readinessProbe:
            exec:
              command: ["pg_isready", "-U", "kubesage"]
            initialDelaySeconds: 5
            periodSeconds: 5
```

- No volume here — data won't persist across pod restarts. Fine for our demo;
  we don't rely on historical data in Postgres yet.

### 4.4 `postgres-service.yaml`

```yaml
apiVersion: v1
kind: Service
metadata:
  name: postgres
  namespace: kubesage-app
spec:
  selector:
    app: postgres
  ports:
    - port: 5432
      targetPort: 5432
```

### 4.5 `payment-service-deployment.yaml`

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: payment-service
  namespace: kubesage-app
  labels:
    app: payment-service
spec:
  replicas: 1
  selector:
    matchLabels:
      app: payment-service
  template:
    metadata:
      labels:
        app: payment-service
    spec:
      containers:
        - name: payment-service
          image: kubesage/payment-service:0.1.0
          imagePullPolicy: IfNotPresent
          ports:
            - containerPort: 8000
          env:
            - name: ENABLE_MEMORY_LEAK
              value: "false"
            - name: LOG_LEVEL
              value: "INFO"
            - name: DATABASE_URL
              value: "postgresql://kubesage:kubesage-dev-password@postgres:5432/kubesage"
          resources:
            requests:
              memory: "64Mi"
              cpu: "100m"
            limits:
              memory: "256Mi"
              cpu: "500m"
          readinessProbe:
            httpGet:
              path: /health
              port: 8000
            initialDelaySeconds: 3
            periodSeconds: 5
          livenessProbe:
            httpGet:
              path: /health
              port: 8000
            initialDelaySeconds: 10
            periodSeconds: 10
```

Three details to understand:

- `limits.memory: 256Mi` — this is what causes OOMKilled. Remove it, no OOM,
  no incident.
- `env` block — this is the Kubernetes version of `.env`. Same variables,
  same values, delivered differently.
- Probes — Kubernetes restarts the pod if `/health` fails. In our leak
  scenario, the pod dies before the probes can catch it, but they're required
  for a real deployment.

### 4.6 `payment-service-service.yaml`

```yaml
apiVersion: v1
kind: Service
metadata:
  name: payment-service
  namespace: kubesage-app
spec:
  type: NodePort
  selector:
    app: payment-service
  ports:
    - port: 8000
      targetPort: 8000
      nodePort: 30080
```

`nodePort: 30080` matches the `extraPortMappings` in `kind-config.yaml` — so
http://localhost:30080 on your laptop reaches the pod. Without that port map,
this NodePort is unreachable.
## 5. Deploy

From repo root:
```bash
make deploy-app
```

Or explicitly:
```bash
kubectl apply -f infra/k8s/app/
```

Watch pods come up:
```bash
kubectl get pods -n kubesage-app -w
```

Within ~30s both should be Running / 1/1 READY.

Verify from your laptop:
```bash
curl -s http://localhost:30080/health
# {"status":"ok"}

curl -s -X POST http://localhost:30080/pay \
  -H "Content-Type: application/json" -d '{"amount": 100}'
# {"status":"success","amount":100.0,"currency":"USD"}
```




### Observed deployment

```text
PS C:\projects\kubesage> kubectl get pods -n kubesage-app -w            
NAME                               READY   STATUS              RESTARTS   AGE
payment-service-6b467bcdc6-lp2qk   1/1     Running             0          11s
postgres-56f9fb5bc-gc9bk           0/1     ContainerCreating   0          11s
postgres-56f9fb5bc-gc9bk           0/1     Running             0          17s
postgres-56f9fb5bc-gc9bk           1/1     Running             0          22s
postgres-56f9fb5bc-gc9bk           1/1     Running             0          22s
PS C:\projects\kubesage> kubectl set env deployment/payment-service -n kubesage-app ENABLE_MEMORY_LEAK=true                                                                                  
deployment.apps/payment-service env updated
PS C:\projects\kubesage> kubectl describe pod -n kubesage-app -l app=payment-service | tail -25 
tail: The term 'tail' is not recognized as a name of a cmdlet, function, script file, or executable program.
Check the spelling of the name, or if a path was included, verify that the path is correct and try again.
PS C:\projects\kubesage> kubectl describe pod -n kubesage-app -l app=payment-service
Name:             payment-service-77c54f7ccf-5l7x9
Namespace:        kubesage-app
Priority:         0
Service Account:  default
Node:             kubesage-control-plane/172.18.0.2
Start Time:       Mon, 14 Dec 2026 13:42:57 +0545
Labels:           app=payment-service
                  pod-template-hash=77c54f7ccf
Annotations:      <none>
Status:           Running
IP:               10.244.0.7
IPs:
  IP:           10.244.0.7
Controlled By:  ReplicaSet/payment-service-77c54f7ccf
Containers:
  payment-service:
    Container ID:   containerd://4401631c26c6fe87c98b1994cf4f231b9606d0bdba389e50cff61b6a3fbe1e11
    Image:          kubesage/payment-service:0.1.0
    Image ID:       docker.io/library/import-2026-12-14@sha256:ff747b835b8aa524851c2d98f49af28b24875ade55f50179244e67fb9d548c4c
    Port:           8000/TCP
    Host Port:      0/TCP
    State:          Terminated
      Reason:       OOMKilled
      Exit Code:    137
      Started:      Mon, 14 Dec 2026 13:43:06 +0545
      Finished:     Mon, 14 Dec 2026 13:43:13 +0545
    Last State:     Terminated
      Reason:       OOMKilled
      Exit Code:    137
      Started:      Mon, 14 Dec 2026 13:42:58 +0545
      Finished:     Mon, 14 Dec 2026 13:43:05 +0545
    Ready:          False
    Restart Count:  1
    Limits:
      cpu:     500m
      memory:  256Mi
    Requests:
      cpu:      100m
      memory:   64Mi
    Liveness:   http-get http://:8000/health delay=10s timeout=1s period=10s #success=1 #failure=3
    Readiness:  http-get http://:8000/health delay=3s timeout=1s period=5s #success=1 #failure=3
    Environment:
      ENABLE_MEMORY_LEAK:  true
      LOG_LEVEL:           INFO
      DATABASE_URL:        postgresql://kubesage:kubesage-dev-password@postgres:5432/kubesage
    Mounts:
      /var/run/secrets/kubernetes.io/serviceaccount from kube-api-access-tvjnl (ro)
Conditions:
  Type                        Status
  PodReadyToStartContainers   True 
  Initialized                 True 
  Ready                       False 
  ContainersReady             False 
  PodScheduled                True 
Volumes:
  kube-api-access-tvjnl:
    Type:                    Projected (a volume that contains injected data from multiple sources)
    TokenExpirationSeconds:  3607
    ConfigMapName:           kube-root-ca.crt
    Optional:                false
    DownwardAPI:             true
QoS Class:                   Burstable
Node-Selectors:              <none>
Tolerations:                 node.kubernetes.io/not-ready:NoExecute op=Exists for 300s
                             node.kubernetes.io/unreachable:NoExecute op=Exists for 300s
Events:
  Type     Reason     Age                From               Message
  ----     ------     ----               ----               -------
  Normal   Scheduled  19s                default-scheduler  Successfully assigned kubesage-app/payment-service-77c54f7ccf-5l7x9 to kubesage-control-plane
  Normal   Pulled     11s (x2 over 18s)  kubelet            Container image "kubesage/payment-service:0.1.0" already present on machine and can be accessed by the pod
  Normal   Created    11s (x2 over 18s)  kubelet            Container created
  Normal   Started    10s (x2 over 18s)  kubelet            Container started
  Warning  BackOff    3s                 kubelet            Back-off restarting failed container payment-service in pod payment-service-77c54f7ccf-5l7x9_kubesage-app(215bf843-819a-45cb-bd59-6c156df5c522)
```

### Read the pod details

Look at what your kubectl describe just showed. This is exactly the incident we're building toward:

```text
State:          Terminated
  Reason:       OOMKilled
  Exit Code:    137
Last State:     Terminated
  Reason:       OOMKilled
  Exit Code:    137
Restart Count:  1
Ready:          False
Events:
  Warning  BackOff  ... Back-off restarting failed container
```

Decode it:

| Line | What it means |
| --- | --- |
| `Reason: OOMKilled` | The Linux kernel killed the container because it exceeded `limits.memory: 256Mi`. Not Kubernetes — the kernel's OOM killer. |
| `Exit Code: 137` | 128 + 9. Signal 9 = SIGKILL. Confirms kernel kill (not graceful shutdown). |
| `Last State: Terminated` | It already died once and got restarted. Restart Count: 1. |
| `Ready: False` | The readiness probe `/health` can't pass because the app is dead/restarting. |
| `BackOff` event | kubelet is now slowing restarts (10s → 20s → 40s → …) to avoid a tight crash loop. |
| `ENABLE_MEMORY_LEAK: true` | The fault we injected. Visible in the pod spec — this is the evidence the AI agent will read on Day 3. |

Restart Count: 1 now — leave it running for a minute and it will climb to 2, 3, 4… This is the incident we want the AI to catch, explain, and fix.





### Roll back and confirm recovery

```text
PS C:\projects\kubesage> kubectl rollout undo deployment/payment-service -n kubesage-app
deployment.apps/payment-service rolled back
PS C:\projects\kubesage> kubectl get pods -n kubesage-app
NAME                               READY   STATUS    RESTARTS   AGE
payment-service-6b467bcdc6-cd2bf   1/1     Running   0          9s
postgres-56f9fb5bc-gc9bk           1/1     Running   0          4m9s
PS C:\projects\kubesage> kubectl get pods -n kubesage-app
NAME                               READY   STATUS    RESTARTS   AGE
payment-service-6b467bcdc6-cd2bf   1/1     Running   0          18s
postgres-56f9fb5bc-gc9bk           1/1     Running   0          4m18s
PS C:\projects\kubesage> 
```



