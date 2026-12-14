# KubeSage — Project Plan

## 1. The problem it solves (the on-call story)

Imagine you're the engineer on call at 2 AM. Your phone buzzes: "Payment service is down."

What do you actually do? You don't magically know the answer. You go through a checklist:

- Open Grafana → look at CPU/memory charts.
- Open Prometheus → query error rates.
- Open Loki → grep logs for exceptions.
- Run `kubectl get pods` → see if pods are crashing.
- Run `kubectl describe pod` → see events like `OOMKilled`.
- Run `kubectl rollout history` → see if someone deployed 10 minutes ago.
- Connect the dots: "Ah — a deploy happened, memory usage spiked, pod got OOMKilled, restarted, crashed again."
- Decide the fix: roll back the deploy.
- Do it.
- Watch the metrics for 5 minutes to confirm it recovered.
- Write an incident report.

KubeSage automates steps 1–7 (the investigation) and assists with 8–11 (the fix, approval, verification, report).

> The key sentence from the concept doc: "The interesting part: it must show
> its reasoning through actual infrastructure evidence, not just generate
> plausible explanations."


## 2. Walk through one incident, minute by minute

This is the best way to understand the whole system. follow a single incident through every component.

### Minute 0 — Everything is fine

- A kind cluster is running.

- It has: a frontend (Next.js), a payment service (FastAPI), and PostgreSQL.

- Prometheus is scraping metrics. Loki is collecting logs. Alertmanager is watching alert rules.

- The KubeSage agent is idle, listening on a webhook endpoint.

### Minute 1 — You trigger chaos

You open the KubeSage UI and click "Inject memory leak into payment service."
Behind the scenes, a script patches the payment service Deployment to use a
faulty image tag (or sets an env var like `ENABLE_MEMORY_LEAK=true`). The new
pod starts leaking memory.

You did this on purpose — it's a controlled experiment, not a real outage.

### Minute 2 — The cluster starts dying

- The payment pod's memory climbs: 200MB → 400MB → 500MB (its limit).

- Kubernetes kills it: `OOMKilled`.

- The Deployment restarts it. It leaks again. Killed again.

- Restart count goes up. The frontend starts showing errors because payment is down.

### Minute 3 — Monitoring notices

- Prometheus has a metric:
  `kube_pod_container_status_last_terminated_reason{reason="OOMKilled"}`. It's
  now 1, then 2, then 3.

- An alert rule you wrote fires: "PaymentPodOOMKilling — pod restarted >2 times in 5 min."

- Alertmanager receives the alert and calls a webhook — an HTTP POST to the
  KubeSage agent, with a JSON payload describing the alert.

### Minute 4 — The agent investigates (this is the core of the project)

The agent receives the webhook. It now runs a deterministic investigation script (plain Python, no AI yet):

- Query Kubernetes: which pods are affected? What's their status, restart
  count, last terminated reason, owner Deployment, image tag, resource limits?

- Query Prometheus: what's the memory usage history for that pod? When did it
  start climbing? What's the CPU doing?

- Query Loki: fetch the last 100 log lines from the crashing pod. Look for
  MemoryError, OutOfMemory, allocation failures.

- Query Kubernetes events: `kubectl get events` equivalent — look for
  `OOMKilled`, `BackOff`, `FailedScheduling`.

- Query deployment history: was there a recent rollout? What image changed?
  When?

All of this comes back as a structured JSON evidence bundle — real data, not guesses.

### Minute 5 — The AI reasons over the evidence

The agent now sends this evidence bundle to Gemini with a strict prompt:

> "You are an SRE. Here is real evidence from a Kubernetes incident. Identify
> the probable root cause, cite which evidence supports it, rate your
> confidence, and recommend a remediation from this allowlist:
> [restart_deployment, rollback_deployment, scale_replicas, no_action]. Do not
> invent data. If evidence is insufficient, say so. Return JSON matching this
> schema: …"

Gemini returns:
```json
{
  "root_cause": "Memory exhaustion in payment-service caused repeated OOMKilled restarts, likely introduced by the deployment at 02:14 (image tag changed from v1.2 to v1.3-faulty).",
  "evidence": [
    "Prometheus: container_memory_working_set_bytes reached 512Mi limit at 02:16",
    "K8s events: OOMKilled x4 between 02:16 and 02:18",
    "Loki: logs show 'MemoryError: unable to allocate 64MiB'",
    "Deployment: image changed at 02:14, 2 min before first OOM"
  ],
  "confidence": "high",
  "recommended_remediation": {
    "action": "rollback_deployment",
    "target": "payment-service",
    "to_revision": "previous",
    "why": "The OOMs began right after the v1.3 deploy and the logs indicate an application-level memory leak, so rolling back is the correct fix rather than raising limits."
  },
  "risk": "low",
  "needs_approval": true
}
```

This is the "hybrid" approach: the evidence collection is deterministic Python (reliable), the reasoning and writing is the LLM (flexible), and the action is again deterministic (safe).

### Minute 6 — The agent asks you for approval

The agent stores the incident + report in PostgreSQL, sets status to AWAITING_APPROVAL, and the UI shows:

- Incident #0042 — Payment service OOMKilled
- Root cause: memory leak introduced by deploy v1.3
- Recommended fix: roll back to previous revision
- Risk: low
- [Approve] [Reject] [Show evidence]

You read the evidence, nod, and click Approve.

### Minute 7 — The agent executes

The agent (via the Kubernetes Python client) performs
`kubectl rollout undo deployment/payment-service` equivalent. It's on an
allowlist — it can only do this action, and it logs exactly what it did (audit
trail).

### Minute 8–11 — The agent verifies

The agent polls for a few minutes:

- Are pods running and Ready?
- Is restart count stable?
- Is `container_memory_working_set_bytes` back below the limit?
- Is the error rate back to zero?

It compares before vs. after metrics and writes the result to the incident record:

> Verification: PASSED. Restart count stable at 0, memory 180Mi, error rate
> 0.0%, recovered in 3 min.


### Minute 12 — Incident memory

The incident is stored in Postgres with full evidence + outcome. Next time a similar OOM happens on a different service, the agent can say:

> "I've seen a similar memory-exhaustion incident before (incident #0042). It
> was caused by a deploy and resolved by rollback."

That's the "incident memory" feature — just a query to Postgres for similar incidents (same reason, similar evidence), no vector DB needed.

## 3. The agent's brain — how the LLM fits (the "hybrid" idea)

This is the part people often get confused about. The agent is not an autonomous LLM that calls tools in a loop. It's a pipeline:
```text
Alert webhook
   ↓
[Python] Collect evidence from K8s API + Prometheus + Loki + events
   ↓
[Python] Build a structured evidence bundle (JSON)
   ↓
[Gemini] Reason over the bundle → structured incident report (JSON)
   ↓
[Python] Validate the report, check the action is allowlisted
   ↓
[Human] Approve in UI
   ↓
[Python] Execute the action via Kubernetes API
   ↓
[Python] Poll metrics/pods to verify recovery
   ↓
[Python] Save incident + outcome to Postgres
```

Why not let the LLM drive the whole thing?

- **Reliability:** deterministic code always fetches the same evidence the same way.
- **Speed:** one Gemini call instead of 6 round-trips.
- **Safety:** the LLM can recommend an action but can't execute anything — execution is a separate allowlisted function.
- **Debuggability:** if the report is wrong, you can see exactly what evidence was fed in.

This is a genuinely good engineering story for a CV: "I separated evidence collection, LLM reasoning, and execution into distinct layers for reliability and safety."
## 4. Gemini specifics

- Use the `google-genai` Python SDK (current Gemini SDK).

- Use `gemini-2.0-flash` or `gemini-1.5-flash` — fast and cheap, good enough
  for structured reasoning over JSON. (Not Pro for this — overkill and slower.)

- Use structured output: pass a Pydantic-derived schema so Gemini returns
  exact JSON. This avoids parsing problems entirely.

- Get a free API key at aistudio.google.com. Free tier is enough for
  development.

- Keep the prompt strict: "Only cite evidence present in the bundle. If you
  cannot determine a root cause, return confidence: low and recommend
  no_action."

- You can optionally use Gemini's function calling later for a more "agentic"
  version, but for this week, one-shot structured output is the right call.

## 5. The UI — what you actually see

Four screens (this is all you need):

- **Cluster Health** — pods, nodes, restarts, CPU/mem. (Mostly an embedded
  Grafana iframe — don't rebuild Grafana.)
- **Incidents** — list of incidents: status (INVESTIGATING, AWAITING_APPROVAL,
  EXECUTING, RESOLVED), severity, service, root cause summary. Click into one.
- **Incident Detail** — timeline of evidence, the LLM's report, the recommended
  action, Approve/Reject buttons, verification result. This is the money screen
  for the demo.
- **Chaos Lab** — buttons: inject memory leak, simulate high CPU, kill a pod.
  Each is a small backend endpoint that patches a Deployment or deletes a Pod.

The demo video: you click "inject memory leak," then watch the incident appear, the evidence build up, the report appear, you click Approve, and the verification turns green. That 90-second video is the whole project in a nutshell.
## 6. Realistic scope for one week (full-time)

With full-time work and your K8s/Python/FastAPI experience, this is very achievable — if you stick to one incident type first.

### Must have (the closed loop)

- kind cluster + payment app + Postgres

- Prometheus + Loki + Alertmanager via Helm

- One alert rule (OOMKilled)

- Agent: evidence collection + Gemini report + approval + rollback + verification

- Minimal UI: incident list, detail, approve button, chaos button

### Nice to have (add if you have time)

- Second chaos scenario (high CPU)

- Incident history / similarity lookup

- Embedded Grafana iframes

- Audit log view

- A second remediation action (scale replicas)

### Cut without guilt

- Multi-cluster support

- Vector search for incident memory (Postgres query is fine)

- Anything resembling "commercial-grade"

- Fancy frontend polish — shadcn/ui + Tailwind and move on

> **Important — build order:** Get the end-to-end loop working with a hardcoded alert first
> (just POST the webhook manually), before wiring Alertmanager. Then wire
> Alertmanager. Then build the UI. Don't build UI first.
## 7. One practical warning: 16 GB RAM

kind + full kube-prometheus-stack (Prometheus, Alertmanager, Grafana, node-exporter, kube-state-metrics) + Loki + Promtail + your app + Postgres + agent + Next.js dev server will use 10–13 GB. It fits, but tight. Tips:

- Give kind's node ~10 GB and limit observability components' resource requests
  in `values.yaml`.

- Loki: use the single-binary (loki chart in SingleBinary mode) with filesystem
  storage — much lighter than the distributed chart.

- Don't run Grafana continuously during development — enable it when you demo.

- Prometheus retention: set `retention: 2d` and lower scrape intervals if
  needed.

- Close Chrome tabs during the demo. Seriously.

If it gets painful, k3d is lighter than kind. But try kind first since it's what the plan says.
## 8. What you'll be able to say at the end

> "I built KubeSage, an AI SRE agent. It watches a Kubernetes cluster via
> Prometheus, Loki, and Alertmanager, and when an incident fires it collects
> real evidence — metrics, logs, events, deploy history — and uses Gemini to
> produce an evidence-grounded root-cause report. Remediation is allowlisted
> and human-approved through a UI, then executed via the Kubernetes API and
> verified against pre/post metrics. I built and tested it against
> chaos-injected OOM and CPU incidents on a local kind cluster."