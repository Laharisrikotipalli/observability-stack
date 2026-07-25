"""
Sample Flask application instrumented for observability.

Exposes:
  GET /hello    - demo business endpoint (also simulates errors/latency on demand)
  GET /metrics  - Prometheus-compatible metrics endpoint
  GET /healthz  - liveness probe endpoint
  GET /readyz   - readiness probe endpoint

Logs structured JSON to stdout so promtail can ship them to Loki.
"""

import datetime
import json
import logging
import os
import random
import time

from flask import Flask, request
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

app = Flask(__name__)

# --------------------------------------------------------------------------
# Structured JSON logging -> stdout (collected by promtail -> Loki)
# --------------------------------------------------------------------------
class JsonFormatter(logging.Formatter):
    def format(self, record):
        log_record = {
            "timestamp": datetime.datetime.utcfromtimestamp(record.created).isoformat() + "Z",
            "level": record.levelname,
            "message": record.getMessage(),
            "logger": record.name,
        }
        if hasattr(record, "extra_data"):
            log_record.update(record.extra_data)
        return json.dumps(log_record)


handler = logging.StreamHandler()
handler.setFormatter(JsonFormatter())
app.logger.handlers = [handler]
app.logger.setLevel(logging.INFO)
app.logger.propagate = False

# --------------------------------------------------------------------------
# Prometheus metrics
# --------------------------------------------------------------------------
REQUEST_COUNT = Counter(
    "flask_app_requests_total",
    "Total number of app requests",
    ["method", "endpoint", "http_status"],
)
REQUEST_LATENCY = Histogram(
    "flask_app_request_latency_seconds",
    "Request latency in seconds",
    ["method", "endpoint"],
)


@app.route("/metrics")
def metrics():
    return generate_latest(), 200, {"Content-Type": CONTENT_TYPE_LATEST}


@app.route("/healthz")
def healthz():
    # Liveness: process is up and able to respond
    return {"status": "alive"}, 200


@app.route("/readyz")
def readyz():
    # Readiness: app is ready to serve traffic
    return {"status": "ready"}, 200


@app.route("/hello")
def hello():
    start_time = time.time()
    endpoint = request.path
    method = request.method

    # Optional query params let you simulate latency/errors for testing alerts:
    #   /hello?delay=0.8       -> simulate slow response
    #   /hello?fail=true       -> simulate a 500 error
    delay = request.args.get("delay", type=float)
    fail = request.args.get("fail", "false").lower() == "true"

    try:
        if delay:
            time.sleep(delay)
        if fail or random.random() < 0.01:  # ~1% baseline error rate
            raise RuntimeError("simulated failure")

        status_code = 200
        response = {"message": "Hello from Flask!"}
        app.logger.info(
            "hello endpoint called",
            extra={
                "extra_data": {
                    "endpoint": endpoint,
                    "remote_addr": request.remote_addr,
                    "user_agent": request.headers.get("User-Agent", "unknown"),
                }
            },
        )
    except Exception as exc:  # noqa: BLE001
        status_code = 500
        response = {"message": "Internal Server Error"}
        app.logger.error(
            f"error processing {endpoint}: {exc}",
            extra={"extra_data": {"endpoint": endpoint, "error": str(exc)}},
        )
    finally:
        REQUEST_COUNT.labels(method, endpoint, status_code).inc()
        REQUEST_LATENCY.labels(method, endpoint).observe(time.time() - start_time)

    return response, status_code


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
