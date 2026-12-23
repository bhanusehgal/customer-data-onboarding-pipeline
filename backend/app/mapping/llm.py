"""Claude-backed mapping proposer.

The model sees the canonical schema, the transform whitelist and a *masked* column
profile (no raw PII), and returns a structured proposal: target field, transform
(by name, from the whitelist), confidence and a rationale. It never sees or produces
data rows, and its output is validated before anyone can approve it.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any

import structlog
from pydantic import BaseModel, Field

from app.catalog import EntityDef
from app.config import get_settings
from app.observability import metrics
from app.transforms.library import catalog as transform_catalog

log = structlog.get_logger(__name__)

PROMPT_VERSION = "2026-12-22.1"
# USD per million tokens, for cost logging only (Claude API list prices).
PRICES = {"claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0), "claude-haiku-5-5": (0.10, 0.50)}

SYSTEM_PROMPT = """You are a data-onboarding analyst at a risk platform. A new enterprise customer has delivered an \
export from one of their systems, with undocumented column names. Your job is to propose how each source column maps \
onto the platform's canonical schema.

How your output is used: a human reviews every proposal before anything runs, and deterministic code applies only \
transforms from the approved library. You cannot change data, and you should not try to fix data quality problems; \
bad values are caught later by validation and sent to an exception queue.

For every source column:
- target_field: the canonical field it carries, or null if it has no canonical home (notes, owner names, decoys). \
Each canonical field can be the target of at most one column. When two columns compete for one field, choose the \
better one, give the other null, and mention the competitor in the rationale.
- transform_name and transform_args_json: a transform from the catalog that suits the target field's type, with \
arguments as a JSON object string that matches its args schema (use "{}" for none). Use null / "{}" when target_field is null.
- confidence: 0 to 1, how sure you are. Use low values honestly: anything below 0.75 is shown to the reviewer as \
uncertain, which is the right outcome when the evidence is thin (e.g. integer amounts that could be cents or whole \
units, ambiguous day/month order, two plausible date columns).
- rationale: one or two sentences citing the evidence (header meaning, including non-English headers, value \
patterns, null rates). Say what would settle any doubt.
- alternatives: other canonical fields that were plausible (may be empty).

Sample values are masked for privacy: letters become x/X and digits 9, keeping punctuation and shape. Categorical \
values and dates are shown as delivered. Also list any questions worth asking the customer in questions_for_customer."""


class LlmColumnMapping(BaseModel):
    source_column: str
    target_field: str | None
    transform_name: str | None
    transform_args_json: str = Field(description="JSON object with the transform's arguments")
    confidence: float
    rationale: str
    alternatives: list[str]


class LlmMappingProposal(BaseModel):
    mappings: list[LlmColumnMapping]
    questions_for_customer: list[str]


class LlmUnavailable(Exception):
    """The model could not be used (no credentials, network, refusal, bad output)."""


# ------------------------------------------------------------------ masking
def mask_value(v: Any) -> str:
    s = str(v)
    s = re.sub(r"[A-Z]", "X", s)
    s = re.sub(r"[a-zäöüßáéíóúñ]", "x", s)
    return re.sub(r"\d", "9", s)


def masked_profile(profile: dict[str, Any]) -> list[dict[str, Any]]:
    """Column profile with PII removed: shapes, stats and categorical values only."""
    out = []
    for c in profile["columns"]:
        inferred = c["inferred_type"]
        categorical = c["distinct_count"] <= 12 and inferred in ("string", "boolean")
        if categorical:
            samples = [v for v, _ in c.get("top_values", [])]
        elif inferred in ("datetime", "epoch", "decimal"):
            samples = c["samples"][:5]
        else:
            samples = [mask_value(s) for s in c["samples"][:5]]
        out.append({
            "column": c["name"], "inferred_type": inferred, "null_pct": c["null_pct"],
            "distinct_count": c["distinct_count"], "uniqueness": c["patterns"].get("uniqueness"),
            "type_scores": {k: v for k, v in c["type_scores"].items() if v > 0 and k != "string"},
            "date_formats": c.get("date_formats", [])[:3], "numeric": c.get("numeric"),
            "patterns": {k: v for k, v in c["patterns"].items() if v and k != "uniqueness"},
            "samples": samples, "samples_masked": not categorical and inferred not in ("datetime", "epoch", "decimal"),
        })
    return out


def entity_for_prompt(entity: EntityDef) -> dict[str, Any]:
    return {
        "entity": entity.name, "description": entity.description,
        "fields": [
            {"name": f.name, "type": f.type, "required": f.required, "description": f.description,
             **({"allowed_values": f.values} if f.values else {})}
            for f in entity.fields.values()
        ],
    }


def cache_key(source: str, fp_hash: str, entity: EntityDef, model: str) -> str:
    payload = json.dumps([source, fp_hash, entity_for_prompt(entity), model, PROMPT_VERSION], sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def model_id() -> str:
    """The configured model, qualified by provider (part of the cache key and the report)."""
    s = get_settings()
    return f"ollama:{s.ollama_model}" if s.llm_provider == "ollama" else s.llm_model


def user_message(source: str, profile: dict[str, Any], entity: EntityDef) -> str:
    user_payload = {
        "source_system": source,
        "canonical_entity": entity_for_prompt(entity),
        "transform_catalog": [
            {"name": t["name"], "description": t["description"], "for_types": t["target_types"],
             "args_schema": t["args_schema"].get("properties", {})}
            for t in transform_catalog() if t["name"] != "identity"
        ],
        "record_count": profile["record_count"],
        "columns": masked_profile(profile),
    }
    return "Propose the column mapping for this delivery.\n\n" + json.dumps(user_payload, indent=1, default=str)


def _record(source: str, meta: dict[str, Any], cost: float) -> None:
    metrics.LLM_LATENCY.observe(meta["latency_s"])
    metrics.LLM_TOKENS.labels("input").inc(meta["input_tokens"])
    metrics.LLM_TOKENS.labels("output").inc(meta["output_tokens"])
    metrics.LLM_COST.inc(cost)
    log.info("llm_mapping_proposed", source=source, **meta)


# ------------------------------------------------------------------ call
def call_model(source: str, profile: dict[str, Any], entity: EntityDef) -> tuple[LlmMappingProposal, dict[str, Any]]:
    if get_settings().llm_provider == "ollama":
        return call_ollama(source, profile, entity)
    return call_claude(source, profile, entity)


def call_claude(source: str, profile: dict[str, Any], entity: EntityDef) -> tuple[LlmMappingProposal, dict[str, Any]]:
    import anthropic

    settings = get_settings()
    try:
        client = anthropic.Anthropic(timeout=180.0, max_retries=2)
        started = time.perf_counter()
        kwargs: dict[str, Any] = {}
        if settings.llm_refusal_fallback:
            kwargs = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        response = client.beta.messages.parse(
            model=settings.llm_model,
            max_tokens=16000,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user_message(source, profile, entity)}],
            output_format=LlmMappingProposal,
            output_config={"effort": settings.llm_effort},
            **kwargs,
        )
        elapsed = time.perf_counter() - started
    except anthropic.AuthenticationError as exc:
        raise LlmUnavailable("Claude API credentials were rejected") from exc
    except anthropic.RateLimitError as exc:
        raise LlmUnavailable("Claude API rate limit reached") from exc
    except anthropic.APIStatusError as exc:
        raise LlmUnavailable(f"Claude API error {exc.status_code}") from exc
    except anthropic.APIConnectionError as exc:
        raise LlmUnavailable("Could not reach the Claude API") from exc
    except anthropic.AnthropicError as exc:  # e.g. no credentials configured
        raise LlmUnavailable(f"Claude API unavailable: {exc}") from exc

    if response.stop_reason == "refusal":
        raise LlmUnavailable("The model declined this request")
    if response.parsed_output is None:
        raise LlmUnavailable(f"No structured output (stop_reason={response.stop_reason})")

    usage = response.usage
    in_price, out_price = PRICES.get(settings.llm_model, (0.0, 0.0))
    cost = (usage.input_tokens * in_price + usage.output_tokens * out_price) / 1_000_000
    meta = {"model": response.model, "input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
            "latency_s": round(elapsed, 2), "est_cost_usd": round(cost, 4), "prompt_version": PROMPT_VERSION}
    _record(source, meta, cost)
    return response.parsed_output, meta


def call_ollama(source: str, profile: dict[str, Any], entity: EntityDef) -> tuple[LlmMappingProposal, dict[str, Any]]:
    """A local model served by Ollama, constrained to the same JSON schema. Free and offline; quality
    depends heavily on the model, and the same validation and review apply to its output."""
    import httpx

    settings = get_settings()
    body = {
        "model": settings.ollama_model,
        "stream": False,
        "format": LlmMappingProposal.model_json_schema(),
        "options": {"temperature": 0, "num_ctx": settings.ollama_num_ctx},
        "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                     {"role": "user", "content": user_message(source, profile, entity)}],
    }
    started = time.perf_counter()
    try:
        r = httpx.post(f"{settings.ollama_base_url.rstrip('/')}/api/chat", json=body, timeout=settings.ollama_timeout)
        r.raise_for_status()
        data = r.json()
    except httpx.HTTPStatusError as exc:
        raise LlmUnavailable(f"Ollama error {exc.response.status_code}: {exc.response.text[:200]}") from exc
    except httpx.HTTPError as exc:
        raise LlmUnavailable(f"Could not reach Ollama at {settings.ollama_base_url}") from exc
    elapsed = time.perf_counter() - started
    try:
        proposal = LlmMappingProposal.model_validate_json(data["message"]["content"])
    except (KeyError, ValueError) as exc:
        raise LlmUnavailable(f"Ollama returned output that doesn't match the schema: {exc}") from exc
    meta = {"model": f"ollama:{settings.ollama_model}", "input_tokens": data.get("prompt_eval_count", 0),
            "output_tokens": data.get("eval_count", 0), "latency_s": round(elapsed, 2), "est_cost_usd": 0.0,
            "prompt_version": PROMPT_VERSION}
    _record(source, meta, 0.0)
    return proposal, meta
