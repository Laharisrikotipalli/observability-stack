# Production-Grade Observability Stack on Kubernetes

Prometheus (metrics) + Grafana (dashboards/alerts UI) + Loki (logs) + Alertmanager
(notifications), deployed on Kubernetes and integrated with a small instrumented
Flask sample app.

## 1. Architecture Overview

```
                    ┌─────────────────────┐
                    │   Flask sample app   │  (Deployment, 2 replicas)
                    │  /hello  /metrics    │
                    └─────────┬───────────┘
                     scrape   │  stdout JSON logs
              ┌───────────────┴───────────────┐
              ▼                                ▼
      ┌───────────────┐                ┌───────────────┐
      │   Prometheus   │                │    Promtail    │  (DaemonSet)
      │ (metrics store)│                │ (log shipper)  │
      └───────┬────────┘                └───────┬────────┘
              │ alerts                            │ push
              ▼                                    ▼
      ┌───────────────┐                    ┌───────────────┐
      │ Alertmanager   │                    │      Loki      │
      │ -> webhook     │                    │  (log store)   │
      └───────────────┘                    └───────────────┘
              ▲                                    ▲
              └───────────────┬────────────────────┘
                               │  data sources
                        ┌──────────────┐
                        │    Grafana    │  (dashboards + alerting UI)
                        └──────────────┘
```

- **Prometheus** scrapes `/metrics` from the Flask app (via a `ServiceMonitor`)
  and from cluster components (kube-state-metrics, node-exporter).
- **Loki + Promtail** collect structured JSON logs written to stdout by every
  pod, so they're searchable by label (pod, namespace) and by parsed JSON
  fields (`level`, `endpoint`, `user_agent`).
- **Grafana** is the single UI for both metrics (Prometheus) and logs (Loki),
  and hosts the alert rule evaluation UI as well as the two provisioned
  dashboards.
- **Alertmanager** receives firing alerts from Prometheus and routes them to
  a webhook (a small in-cluster simulator is included so you can verify
  end-to-end delivery without external credentials).

## 2. Prerequisites

- `kubectl` (configured to talk to your cluster)
- `helm` v3+
- A Kubernetes cluster: [Minikube](https://minikube.sigs.k8s.io/) or
  [Kind](https://kind.sigs.k8s.io/) for local use, or a managed service
  (EKS/AKS/GKE) for cloud use
- Docker (for building the sample app image) + a container registry account
  (e.g. Docker Hub)

## 3. Repository Layout

```
my-observability-stack/
├── app/                        # Sample Flask application
│   ├── Dockerfile
│   ├── app.py
│   ├── requirements.txt
│   └── docker-compose.yml
├── kubernetes/
│   ├── namespace.yaml
│   ├── prometheus/values.yaml          # kube-prometheus-stack Helm values
│   ├── grafana/
│   │   ├── values.yaml                 # grafana/grafana Helm values
│   │   └── dashboards/*.json           # exported dashboards
│   ├── loki/
│   │   ├── values.yaml                 # grafana/loki Helm values
│   │   └── promtail-values.yaml        # grafana/promtail Helm values
│   ├── alertmanager/webhook-simulator.yaml
│   ├── sample-app/
│   │   ├── deployment.yaml
│   │   ├── service.yaml
│   │   └── servicemonitor.yaml
│   └── networkpolicies/         # optional, see "Security" section
│       ├── 00-default-deny.yaml
│       ├── 10-flask-app.yaml
│       ├── 20-prometheus.yaml
│       ├── 30-alertmanager.yaml
│       └── 40-loki.yaml
├── alerts/app-alerts.yaml       # PrometheusRule: alert definitions
├── README.md
└── .env.example
```

## 4. Run the Sample App Locally (no Kubernetes needed)

```bash
cd app
cp ../.env.example ../.env   # optional, for reference
docker compose up --build
```

- App: http://localhost:5000/hello
- Metrics: http://localhost:5000/metrics
- Health: http://localhost:5000/healthz , http://localhost:5000/readyz

Stop with `docker compose down`.

## 5. Deploy Everything to Kubernetes

### 5.1 Create the cluster and namespace

```bash
# Local option:
minikube start --cpus=4 --memory=8192
# or: kind create cluster

kubectl apply -f kubernetes/namespace.yaml
```

### 5.2 Add Helm repos

```bash
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm repo add grafana https://grafana.github.io/helm-charts
helm repo update
```

### 5.3 Deploy Prometheus + Alertmanager (kube-prometheus-stack)

Edit `kubernetes/prometheus/values.yaml` and set your real Alertmanager webhook
URL (or leave it pointed at the included `webhook-simulator`, deployed in the
next section).

```bash
helm install prometheus prometheus-community/kube-prometheus-stack \
  -n observability -f kubernetes/prometheus/values.yaml
```

This also installs the `ServiceMonitor` / `PrometheusRule` CRDs used below.

### 5.4 Deploy Loki + Promtail

```bash
helm install loki grafana/loki -n observability -f kubernetes/loki/values.yaml
helm install promtail grafana/promtail -n observability -f kubernetes/loki/promtail-values.yaml
```

### 5.5 Create the Grafana admin Secret and dashboard ConfigMap, then deploy Grafana

```bash
kubectl create secret generic grafana-admin-credentials \
  -n observability \
  --from-literal=admin-user=admin \
  --from-literal=admin-password='<CHOOSE_A_STRONG_PASSWORD>'

kubectl create configmap grafana-dashboards \
  -n observability \
  --from-file=kubernetes/grafana/dashboards/

helm install grafana grafana/grafana \
  -n observability -f kubernetes/grafana/values.yaml
```

### 5.6 Build and deploy the sample app

`kubernetes/sample-app/deployment.yaml` defaults to `image: flask-app:1.0.0` with
`imagePullPolicy: Never`, i.e. it expects the image to already exist inside the
cluster's own image store. Pick **one** of the two options below.

**Option A - local cluster, no registry (default, matches the manifest as-is):**

```bash
cd app
docker build -t flask-app:1.0.0 .
cd ..

# kind:
kind load docker-image flask-app:1.0.0

# Minikube (build directly into Minikube's Docker daemon instead):
eval $(minikube docker-env)
docker build -t flask-app:1.0.0 app/

kubectl apply -f kubernetes/sample-app/deployment.yaml
kubectl apply -f kubernetes/sample-app/service.yaml
kubectl apply -f kubernetes/sample-app/servicemonitor.yaml
```

**Option B - push to a registry (needed for cloud clusters like EKS/AKS/GKE):**

```bash
cd app
docker build -t <YOUR_REGISTRY>/flask-app:1.0.0 .
docker push <YOUR_REGISTRY>/flask-app:1.0.0
cd ..
```

Then in `kubernetes/sample-app/deployment.yaml`, change:
```yaml
image: flask-app:1.0.0
imagePullPolicy: Never
```
to:
```yaml
image: <YOUR_REGISTRY>/flask-app:1.0.0
imagePullPolicy: IfNotPresent
```
then apply the same three manifests as in Option A.

### 5.7 Deploy the alert rules and webhook simulator

```bash
kubectl apply -f alerts/app-alerts.yaml
kubectl apply -f kubernetes/alertmanager/webhook-simulator.yaml
```

### 5.8 (Optional) Apply NetworkPolicies

```bash
kubectl apply -f kubernetes/networkpolicies/
```

See [Security](#12-security) for what these restrict and the CNI caveat —
apply this last, after confirming the stack works end-to-end, so it's easy
to tell whether anything broke because of it.

## 6. Accessing the UIs

```bash
# Grafana (http://localhost:3000, login with the Secret credentials above)
kubectl port-forward -n observability svc/grafana 3000:80

# Prometheus (http://localhost:9090)
kubectl port-forward -n observability svc/prometheus-kube-prometheus-prometheus 9090:9090

# Alertmanager (http://localhost:9093)
kubectl port-forward -n observability svc/prometheus-kube-prometheus-alertmanager 9093:9093

# Loki API directly, if needed (http://localhost:3100)
kubectl port-forward -n observability svc/loki 3100:3100
```

Grafana is pre-provisioned with **Prometheus**, **Loki**, and **Alertmanager**
data sources, and both dashboards (`Flask App - Metrics`, `Flask App - Logs`)
load automatically from the `grafana-dashboards` ConfigMap. Because
Alertmanager is wired up as a data source, the firing/pending state of
`HighLatencyAlert` and `HighErrorRateAlert` (defined in `alerts/app-alerts.yaml`
and evaluated by Prometheus) is also visible natively in Grafana's own
**Alerting -> Alert rules** page, not just in the Prometheus/Alertmanager UIs.

## 7. Verifying Metrics

In Prometheus (http://localhost:9090/graph), run:

```promql
flask_app_requests_total
flask_app_request_latency_seconds_bucket
sum(rate(flask_app_requests_total[5m])) by (endpoint)
```

Generate some traffic first:

```bash
kubectl port-forward -n observability svc/flask-app 8080:80
for i in $(seq 1 50); do curl -s http://localhost:8080/hello > /dev/null; done
```

## 8. Verifying Logs

In Grafana's **Explore** view (or the Logs dashboard), select the **Loki**
data source and run:

```logql
{namespace="observability", app="flask-app"}
{namespace="observability", app="flask-app"} | json | level="ERROR"
{namespace="observability", app="flask-app"} | json | endpoint="/hello"
```

Or with `logcli`:

```bash
logcli query '{namespace="observability", app="flask-app"}' --addr=http://localhost:3100
```

## 9. Verifying Alerts

Two alert rules are defined in `alerts/app-alerts.yaml`:

- **HighLatencyAlert** — fires if median `/hello` latency exceeds `0.5s` for
  more than 1 minute.
- **HighErrorRateAlert** — fires if more than 5% of `/hello` responses are
  HTTP 500 over a 5-minute window.

To trigger `HighLatencyAlert`, simulate slow requests:

```bash
kubectl port-forward -n observability svc/flask-app 8080:80
for i in $(seq 1 30); do curl -s "http://localhost:8080/hello?delay=0.8" > /dev/null; done
```

To trigger `HighErrorRateAlert`, simulate failures:

```bash
for i in $(seq 1 30); do curl -s "http://localhost:8080/hello?fail=true" > /dev/null; done
```

Watch the alert transition `pending -> firing` in Prometheus
(http://localhost:9090/alerts) or Grafana's Alerting page, then confirm
delivery by tailing the webhook simulator's logs:

```bash
kubectl logs -n observability deploy/webhook-simulator -f
```

You should see a JSON payload logged for each firing/resolved alert.

## 10. Screenshots (verified working end-to-end)

**Application Metrics Dashboard** — request rate, 5xx ratio, avg/P99 latency,
total requests, and per-pod CPU/memory, all populated from live traffic:

![Metrics dashboard](docs/screenshots/metrics-dashboard.png)

**Application Logs Dashboard** — log volume by level plus a live, filterable
stream of structured JSON logs shipped through Promtail → Loki:

![Logs dashboard](docs/screenshots/logs-dashboard.png)

**`HighLatencyAlert` firing in Prometheus** — median `/hello` latency of
`0.88s` breached the `0.5s` threshold for over a minute:

![Alert firing](docs/screenshots/alert-firing.png)

**Alertmanager delivery confirmed** — the in-cluster webhook simulator
received the full alert lifecycle for both `HighLatencyAlert` and
`HighErrorRateAlert` (`firing` → `resolved`), proving Prometheus → Alertmanager
→ webhook works end-to-end:

![Webhook delivery](docs/screenshots/webhook-delivery.png)

## 11. Cleanup

```bash
helm uninstall grafana prometheus loki promtail -n observability
kubectl delete -f kubernetes/sample-app/
kubectl delete -f alerts/app-alerts.yaml
kubectl delete -f kubernetes/alertmanager/webhook-simulator.yaml
kubectl delete -f kubernetes/networkpolicies/   # if applied
kubectl delete -f kubernetes/namespace.yaml   # removes any remaining PVCs/secrets in the namespace

# If using a local cluster you no longer need:
minikube delete
# or: kind delete cluster
```

## 12. Security

**Implemented:**
- Grafana admin credentials come from a Kubernetes `Secret`
  (`grafana-admin-credentials`), never hardcoded in `values.yaml`.
- Nothing is exposed publicly by default — Grafana, Prometheus, and
  Alertmanager are all `ClusterIP` and reached via `kubectl port-forward`.
- The sample app runs as a non-root container user.
- `kubernetes/networkpolicies/` contains a default-deny-ingress policy for
  the `observability` namespace plus explicit allow rules so only the
  expected callers can reach each component (e.g. only Prometheus can hit
  the app's `/metrics` port; only Grafana can query Prometheus/Loki/
  Alertmanager). Apply them with:
  ```bash
  kubectl apply -f kubernetes/networkpolicies/
  ```
  **Caveat:** `NetworkPolicy` objects are only enforced if your cluster's
  CNI implements them. Minikube's default driver (and Kind's default
  `kindnet`) do **not** enforce `NetworkPolicy` — the policies apply
  cleanly but silently do nothing. To actually test enforcement locally,
  start Minikube with `--cni=calico` (or use Kind with a Calico/Cilium
  overlay). Also note that `kubectl port-forward` and kubelet
  liveness/readiness probes originate from the node rather than from a
  pod, so depending on the CNI they can behave differently under a
  default-deny policy than pod-to-pod traffic — verify probes and
  port-forward access still work after applying these policies before
  relying on them.

**Not implemented / next steps:**
- TLS anywhere (port-forward traffic is unencrypted).
- RBAC beyond a single Grafana admin account — no read-only or per-team
  roles.
- Prometheus's `/metrics` endpoint is unauthenticated, which is normal for
  scrape targets but means anything with pod-network access (or that
  bypasses the `NetworkPolicy` above) can read it.
- The Alertmanager webhook URL is currently in `values.yaml` in plaintext;
  in a real deployment it should come from a `Secret` instead.
- Putting Grafana behind an Ingress with OAuth2/SSO instead of a shared
  admin password, for anything beyond local evaluation.

## 13. Design Notes & Trade-offs

- **Filesystem storage for Loki** keeps this demo simple (no object storage
  dependency); for real production use, swap to S3/GCS-backed storage.
- **Resource requests/limits** are deliberately modest so the whole stack fits
  on a local Minikube/Kind cluster; scale them up for real workloads.
- **Alertmanager routes everything to one webhook** for demonstration. In
  practice you'd add multiple receivers/routes (e.g. `critical` -> PagerDuty,
  `warning` -> Slack channel) and inhibition rules to reduce alert fatigue.
- **Grafana access** here uses `kubectl port-forward` plus a Secret-based
  admin password, which is sufficient for this evaluation. For an externally
  reachable environment, put Grafana behind an Ingress with TLS and either
  basic auth or SSO (e.g. OAuth2 proxy).
- **The sample app is served with `gunicorn`** (2 worker processes) rather
  than Flask's built-in dev server, which isn't meant for concurrent/
  production traffic. `python app.py` still works for quick local debugging
  outside Docker.
- **Promtail's pipeline stage is `cri: {}`**, matching the log format used by
  containerd-based clusters (kind, current Minikube, and most managed cloud
  K8s node images). If your cluster's container runtime is Docker instead,
  switch this to `docker: {}` in `kubernetes/loki/promtail-values.yaml`.
- **Grafana datasources use fixed `uid`s** (`Prometheus`, `Loki`,
  `Alertmanager`) so the pre-built dashboard JSON — which references those
  uids directly — resolves correctly on first provision instead of needing
  manual re-linking in the UI.