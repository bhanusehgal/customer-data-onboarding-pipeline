"""Prometheus metrics, exposed at GET /metrics."""
from prometheus_client import Counter, Histogram

RECORDS = Counter("onboarding_records_total", "Records processed by outcome", ["source", "outcome"])
EXCEPTIONS = Counter("onboarding_exceptions_total", "Exceptions raised by rule", ["source", "rule_id", "severity"])
STAGE_SECONDS = Histogram("onboarding_stage_seconds", "Pipeline stage duration", ["stage"],
                          buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120))
RUNS = Counter("onboarding_runs_total", "Runs by final status", ["source", "status"])
DRIFT = Counter("onboarding_drift_detected_total", "Schema drift detections", ["source", "blocking"])
HTTP_RETRIES = Counter("onboarding_connector_retries_total", "Connector HTTP retries", ["source"])
IDEMPOTENT_REPLAYS = Counter("onboarding_idempotent_replays_total", "Requests answered from the idempotency store")
LLM_LATENCY = Histogram("onboarding_llm_latency_seconds", "Model call latency", buckets=(1, 2, 5, 10, 20, 40, 80, 160))
LLM_TOKENS = Counter("onboarding_llm_tokens_total", "Model tokens", ["direction"])
LLM_COST = Counter("onboarding_llm_cost_usd_total", "Estimated model cost (USD)")
ALERTS = Counter("onboarding_alerts_total", "Alerts fired", ["kind", "severity"])
