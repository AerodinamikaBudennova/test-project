"""Process-local Prometheus metrics for HintWise."""

from prometheus_client import CollectorRegistry, Counter, Histogram

REGISTRY = CollectorRegistry()

HTTP_REQUESTS = Counter(
    "http_requests_total",
    "HTTP responses excluding metrics scrapes.",
    ("method", "route", "status_code"),
    registry=REGISTRY,
)
PROCESSING_DURATION = Histogram(
    "hint_processing_duration_seconds",
    "Time from submission to final outcome, including queueing and retries.",
    ("outcome",),
    buckets=(0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120),
    registry=REGISTRY,
)
LLM_REQUESTS = Counter(
    "llm_requests_total",
    "Provider attempts including retries.",
    ("model", "outcome"),
    registry=REGISTRY,
)
LLM_RETRIES = Counter(
    "llm_retries_total",
    "Additional provider attempts started after a transient failure.",
    registry=REGISTRY,
)
HINT_RESULTS = Counter(
    "hint_results_total",
    "Validated results persisted by business status and prompt version.",
    ("status", "prompt_version"),
    registry=REGISTRY,
)
LLM_TOKENS = Counter(
    "llm_tokens_total",
    "Tokens reported by the provider.",
    ("model", "type"),
    registry=REGISTRY,
)


def record_usage(model: str, usage: object) -> None:
    if not isinstance(usage, dict):
        return
    for field, kind in (("prompt_tokens", "input"), ("completion_tokens", "output")):
        count = usage.get(field)
        if type(count) is int and 0 <= count < 2**63:
            LLM_TOKENS.labels(model, kind).inc(count)
