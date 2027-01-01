"""Shared 2027 Gemini QA, Decisions triage, and modality-split telemetry client (Seam C).

Consumed by:
  - Phase 1 Gate B.5 (`genmedia_assets.py`) & Book Visual Bible (`visual_bible.py`)
  - Phase 2 Stage 3.5 Ear Check, Stage 4.5 Critic Loop (`critic_audit.py`), and Omni video QA
  - Phase 3 Dynamic Thumbnail Math-Consistency Gate (`thumbnails.py`) and Shorts hook ranking

All API calls pin `v1beta` (`google-genai>=3.0`, tested on `3.12.0`), use zero hardcoded
`GEMINI_API_KEY` echoes in logs/errors, and report real post-call modality-split token billing
at Jan 1, 2027 rates (`MODEL_RATES_2027_USD_PER_1M`) with clean estimate fallbacks for offline
mocks.
"""

from __future__ import annotations

import base64
import logging
import os
import random
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any, Literal, TypeVar

from pydantic import BaseModel

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants & Jan 1, 2027 Pricing Table
# ---------------------------------------------------------------------------

GEMINI_DECISION_MODEL = "gemini-decision-2"  # $0.10/1M in, $0.00 out (0 output tokens)
GEMINI_CRITIC_MODEL = (
    "gemini-helium"  # $1.50/1M in, $0.075/1M cached (95% off), $7.50/1M out+thoughts
)
GEMINI_NB3_MODEL = "gemini-nano-banana-3"
DEFAULT_TIMEOUT_MS = 300_000

MODEL_RATES_2027_USD_PER_1M: dict[str, dict[str, float]] = {
    "gemini-decision-2": {"in": 0.10, "cached": 0.10, "out": 0.00, "image_out": 0.00},
    "gemini-helium": {"in": 1.50, "cached": 0.075, "out": 7.50, "image_out": 0.00},
    "gemini-3.8-flash": {"in": 1.50, "cached": 0.15, "out": 7.50, "image_out": 0.00},
    "gemini-nano-banana-3": {"in": 1.50, "cached": 1.50, "out": 7.50, "image_out": 30.00},
    "gemini-omni-1.2-flash": {"in": 1.50, "cached": 1.50, "out": 9.00, "video_out": 12.00},
    "gemini-3.8-flash-tts": {"in": 1.00, "cached": 1.00, "out": 18.00},
    "gemini-3.8-flash-lite-tts": {"in": 1.00, "cached": 1.00, "out": 12.00},
}

NB3_IMAGE_COST_USD: dict[str, float] = {
    "512": 0.0168,
    "1K": 0.0336,
    "2K": 0.0504,
    "4K": 0.1134,
    "8K": 0.3402,
}

# Verified 2027 NB3 image output token counts ($30/1M image tokens -> exact tier price)
NB3_TOKENS_PER_IMAGE: dict[str, int] = {
    "512": 560,
    "1K": 1120,
    "2K": 1680,
    "4K": 3780,
    "8K": 11340,
}

NB3_THINKING_ESTIMATE_USD: dict[str, float] = {
    "minimal": 0.004,
    "medium": 0.018,
    "high": 0.045,
}

DECISION_FALLBACK_COST_USD = 0.0003
CRITIC_FALLBACK_COST_USD = 0.002

_CUSTOM_SIZE_RE = re.compile(r"^\d+x\d+$", re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)
_RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, 500, 503, 504})

EndpointName = Literal["interactions", "generate_content", "decisions", "batch_generate_content"]
CostSource = Literal["usage_metadata", "estimate"]

T = TypeVar("T")
TModel = TypeVar("TModel", bound=BaseModel)


# ---------------------------------------------------------------------------
# Exceptions & Telemetry Data Structures
# ---------------------------------------------------------------------------


class GeminiQAError(RuntimeError):
    """Base error for shared Gemini QA, Decisions triage, and telemetry helpers."""


class GeminiQAConfigError(GeminiQAError):
    """Raised on missing ``GEMINI_API_KEY`` or invalid client configuration."""


@dataclass(frozen=True)
class CallTelemetry:
    """Immutable per-call token and USD telemetry record across all Gemini endpoints."""

    model_id: str
    endpoint: EndpointName
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    thought_tokens: int
    media_output_tokens: int
    cost_usd: float
    cost_source: CostSource
    wall_s: float = 0.0


class UsageLedger:
    """Lightweight accumulator of ``CallTelemetry`` entries with per-model/endpoint summary."""

    def __init__(self, entries: Sequence[CallTelemetry] = ()) -> None:
        self.entries: list[CallTelemetry] = list(entries)

    def record(self, telemetry: CallTelemetry) -> CallTelemetry:
        """Append one ``CallTelemetry`` entry and return it for chaining."""
        self.entries.append(telemetry)
        return telemetry

    def extend(self, items: Sequence[CallTelemetry]) -> None:
        """Append multiple ``CallTelemetry`` entries."""
        self.entries.extend(items)

    @property
    def total_cost_usd(self) -> float:
        return round(sum(e.cost_usd for e in self.entries), 6)

    @property
    def total_input_tokens(self) -> int:
        return sum(e.input_tokens for e in self.entries)

    @property
    def total_cached_input_tokens(self) -> int:
        return sum(e.cached_input_tokens for e in self.entries)

    @property
    def total_output_tokens(self) -> int:
        return sum(e.output_tokens for e in self.entries)

    @property
    def total_thought_tokens(self) -> int:
        return sum(e.thought_tokens for e in self.entries)

    @property
    def total_media_output_tokens(self) -> int:
        return sum(e.media_output_tokens for e in self.entries)

    @property
    def total_wall_s(self) -> float:
        return round(sum(e.wall_s for e in self.entries), 4)

    def summary(self, *, include_entries: bool = False) -> dict[str, Any]:
        """Return a JSON-serializable summary dict grouped by model and endpoint."""
        by_model: dict[str, dict[str, Any]] = {}
        by_endpoint: dict[str, dict[str, Any]] = {}
        cost_sources: dict[str, int] = {"usage_metadata": 0, "estimate": 0}

        for entry in self.entries:
            cost_sources[entry.cost_source] = cost_sources.get(entry.cost_source, 0) + 1

            m_bucket = by_model.setdefault(
                entry.model_id,
                {
                    "calls": 0,
                    "cost_usd": 0.0,
                    "input_tokens": 0,
                    "cached_input_tokens": 0,
                    "output_tokens": 0,
                    "thought_tokens": 0,
                    "media_output_tokens": 0,
                },
            )
            m_bucket["calls"] += 1
            m_bucket["cost_usd"] = round(m_bucket["cost_usd"] + entry.cost_usd, 6)
            m_bucket["input_tokens"] += entry.input_tokens
            m_bucket["cached_input_tokens"] += entry.cached_input_tokens
            m_bucket["output_tokens"] += entry.output_tokens
            m_bucket["thought_tokens"] += entry.thought_tokens
            m_bucket["media_output_tokens"] += entry.media_output_tokens

            e_bucket = by_endpoint.setdefault(entry.endpoint, {"calls": 0, "cost_usd": 0.0})
            e_bucket["calls"] += 1
            e_bucket["cost_usd"] = round(e_bucket["cost_usd"] + entry.cost_usd, 6)

        out: dict[str, Any] = {
            "calls": len(self.entries),
            "total_cost_usd": self.total_cost_usd,
            "total_input_tokens": self.total_input_tokens,
            "total_cached_input_tokens": self.total_cached_input_tokens,
            "total_output_tokens": self.total_output_tokens,
            "total_thought_tokens": self.total_thought_tokens,
            "total_media_output_tokens": self.total_media_output_tokens,
            "total_wall_s": self.total_wall_s,
            "cost_sources": cost_sources,
            "by_model": by_model,
            "by_endpoint": by_endpoint,
        }
        if include_entries:
            out["entries"] = [asdict(e) for e in self.entries]
        return out


# ---------------------------------------------------------------------------
# Secret Redaction, Retry/Backoff & Client Factory
# ---------------------------------------------------------------------------


def redact_secrets(message: str) -> str:
    """Scrub ``GEMINI_API_KEY`` from error strings, logs, and persisted telemetry."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if api_key and api_key in message:
        return message.replace(api_key, "[REDACTED]")
    return message


def status_code_from_exc(exc: BaseException) -> int | None:
    """Extract an integer HTTP status code from SDK or httpx exceptions when present."""
    for attr in ("status_code", "code"):
        val = getattr(exc, attr, None)
        if isinstance(val, int):
            return val
    resp = getattr(exc, "response", None)
    if resp is not None:
        sc = getattr(resp, "status_code", None)
        if isinstance(sc, int):
            return sc
    return None


def retry_after_from_exc(exc: BaseException) -> float | None:
    """Extract bounded ``Retry-After`` seconds from an HTTP exception response when present."""
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None) if resp is not None else None
    if headers is None:
        return None
    raw = headers.get("retry-after") or headers.get("Retry-After")
    if raw is None:
        return None
    try:
        return max(0.0, min(60.0, float(raw)))
    except (TypeError, ValueError):
        return None


def is_timeout_or_connection_error(exc: BaseException) -> bool:
    """Return ``True`` for transient network/timeout transport failures."""
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return True
    name = type(exc).__name__.lower()
    return any(tok in name for tok in ("timeout", "connect", "network", "transport", "readerror"))


def call_with_transport_retry(
    fn: Callable[[], T],
    *,
    max_retries: int = 5,
    sleep_fn: Callable[[float], Any] = time.sleep,
    retryable_codes: frozenset[int] = _RETRYABLE_STATUS_CODES,
) -> T:
    """Execute ``fn()`` with exponential backoff + jitter on transient HTTP/network failures.

    HTTP 400 errors fail fast immediately without retrying.
    """
    attempt = 0
    while True:
        try:
            return fn()
        except Exception as exc:
            code = status_code_from_exc(exc)
            if code == 400:
                raise
            is_retryable = is_timeout_or_connection_error(exc) or (code in retryable_codes)
            if not is_retryable or attempt >= max_retries:
                raise
            retry_after = retry_after_from_exc(exc)
            delay = (
                retry_after
                if retry_after is not None
                else min(60.0, float(2**attempt)) * random.uniform(0.5, 1.0)
            )
            logger.warning(
                "Transient Gemini API error (%s); retrying attempt %d/%d in %.2fs.",
                code or type(exc).__name__,
                attempt + 1,
                max_retries,
                delay,
            )
            sleep_fn(delay)
            attempt += 1


def make_v1beta_client(*, timeout_ms: int = DEFAULT_TIMEOUT_MS) -> Any:
    """Construct a ``google.genai.Client`` pinned to ``v1beta`` with explicit timeout."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise GeminiQAConfigError(
            "GEMINI_API_KEY is unset. Export a Paid-tier Gemini API key to call v1beta endpoints."
        )
    from google import genai

    return genai.Client(
        api_key=api_key,
        http_options={"api_version": "v1beta", "timeout": timeout_ms},
    )


# ---------------------------------------------------------------------------
# Internal Field / Pricing Extraction Helpers
# ---------------------------------------------------------------------------


def _get_field(obj: Any, *names: str, default: Any = None) -> Any:
    """Read the first non-None attribute or mapping key among ``names``."""
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        for name in names:
            if name in obj and obj[name] is not None:
                return obj[name]
        return default
    for name in names:
        val = getattr(obj, name, None)
        if val is not None:
            return val
    return default


def _as_int_or_none(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _normalize_model_key(model_id: str) -> str:
    return model_id.strip().removeprefix("models/")


def resolve_nb3_image_size_tier(image_size: str) -> str:
    """Map standard NB3 preset or custom ``WIDTHxHEIGHT`` string to billing tier key."""
    cleaned = image_size.strip().upper()
    if cleaned in NB3_IMAGE_COST_USD:
        return cleaned
    if _CUSTOM_SIZE_RE.match(image_size.strip()):
        w_s, h_s = image_size.strip().lower().split("x", 1)
        max_dim = max(int(w_s), int(h_s))
        if max_dim <= 512:
            return "512"
        if max_dim <= 1024:
            return "1K"
        if max_dim <= 2048:
            return "2K"
        if max_dim <= 4096:
            return "4K"
        return "8K"
    return "2K"


def _normalize_modality_name(raw_modality: Any) -> str:
    if raw_modality is None:
        return ""
    val = getattr(raw_modality, "value", raw_modality)
    text = str(val).strip()
    if "." in text:
        text = text.split(".")[-1]
    return text.lower()


def _sum_modality_output_tokens(entries: Any) -> tuple[int, int]:
    """Return ``(image_output_tokens, video_output_tokens)`` from modality detail lists."""
    image_tokens = 0
    video_tokens = 0
    if not isinstance(entries, Sequence) or isinstance(entries, (str, bytes)):
        return 0, 0
    for item in entries:
        mod = _normalize_modality_name(_get_field(item, "modality"))
        tok = _as_int_or_none(_get_field(item, "tokens", "token_count", "tokenCount")) or 0
        if tok <= 0:
            continue
        if mod == "image":
            image_tokens += tok
        elif mod == "video":
            video_tokens += tok
    return image_tokens, video_tokens


def _extract_usage_container(response: Any) -> tuple[Any, str | None]:
    """Locate ``usage`` (Interactions/Decisions) or ``usage_metadata`` (generateContent)."""
    if response is None:
        return None, None
    usage = _get_field(response, "usage")
    if usage is not None:
        return usage, "interactions"
    usage_meta = _get_field(response, "usage_metadata", "usageMetadata")
    if usage_meta is not None:
        return usage_meta, "generate_content"
    # Allow passing a bare Usage or UsageMetadata object directly
    if (
        _get_field(
            response,
            "total_input_tokens",
            "totalInputTokens",
            "initial_input_tokens",
            "total_thought_tokens",
            "total_output_tokens",
            "output_tokens_by_modality",
        )
        is not None
    ):
        return response, "interactions"
    if (
        _get_field(
            response,
            "prompt_token_count",
            "promptTokenCount",
            "candidates_token_count",
            "candidatesTokenCount",
            "thoughts_token_count",
            "thoughtsTokenCount",
        )
        is not None
    ):
        return response, "generate_content"
    return None, None


# ---------------------------------------------------------------------------
# Public Modality-Split Telemetry Extractor
# ---------------------------------------------------------------------------


def extract_usage_telemetry(
    response: Any,
    *,
    model_id: str,
    endpoint: EndpointName,
    is_batch: bool = False,
    fallback_image_count: int = 0,
    fallback_image_size: str = "2K",
    fallback_thinking_level: str = "medium",
    wall_s: float = 0.0,
) -> CallTelemetry:
    """Extract modality-split token counts and exact 2027 USD cost from any Gemini response.

    Supports:
      - Interactions API & Decisions API (`response.usage` with `total_input_tokens`,
        `total_cached_tokens`, `total_output_tokens`, `total_thought_tokens`,
        `output_tokens_by_modality`).
      - `generateContent` & JSONL Batch API (`response.usage_metadata` / `usageMetadata` with
        `prompt_token_count`, `cached_content_token_count`, `candidates_token_count`,
        `thoughts_token_count`, `candidates_tokens_details`).
      - Clean estimate fallback (`cost_source="estimate"`) strictly when a mock or legacy
        response carries no usage metadata.
    """
    norm_model = _normalize_model_key(model_id)
    rates = MODEL_RATES_2027_USD_PER_1M.get(
        norm_model,
        {"in": 1.50, "cached": 1.50, "out": 7.50, "image_out": 0.00},
    )
    discount = 0.5 if (is_batch or endpoint == "batch_generate_content") else 1.0

    usage_obj, usage_kind = _extract_usage_container(response)

    if usage_obj is not None and usage_kind is not None:
        if usage_kind == "interactions":
            raw_in = _as_int_or_none(
                _get_field(
                    usage_obj,
                    "total_input_tokens",
                    "totalInputTokens",
                    "initial_input_tokens",
                    "initialInputTokens",
                )
            )
            raw_cached = _as_int_or_none(
                _get_field(usage_obj, "total_cached_tokens", "totalCachedTokens")
            )
            raw_out = _as_int_or_none(
                _get_field(usage_obj, "total_output_tokens", "totalOutputTokens")
            )
            raw_thought = _as_int_or_none(
                _get_field(usage_obj, "total_thought_tokens", "totalThoughtTokens")
            )
            modality_list = _get_field(
                usage_obj, "output_tokens_by_modality", "outputTokensByModality"
            )
        else:
            raw_in = _as_int_or_none(
                _get_field(usage_obj, "prompt_token_count", "promptTokenCount")
            )
            raw_cached = _as_int_or_none(
                _get_field(usage_obj, "cached_content_token_count", "cachedContentTokenCount")
            )
            raw_out = _as_int_or_none(
                _get_field(usage_obj, "candidates_token_count", "candidatesTokenCount")
            )
            raw_thought = _as_int_or_none(
                _get_field(usage_obj, "thoughts_token_count", "thoughtsTokenCount")
            )
            modality_list = _get_field(
                usage_obj, "candidates_tokens_details", "candidatesTokensDetails"
            )

        has_any_token_field = any(
            v is not None for v in (raw_in, raw_cached, raw_out, raw_thought)
        ) or bool(modality_list)

        if has_any_token_field:
            input_tokens = max(0, raw_in or 0)
            cached_input_tokens = min(input_tokens, max(0, raw_cached or 0))
            uncached_input_tokens = max(0, input_tokens - cached_input_tokens)
            thought_tokens = max(0, raw_thought or 0)
            total_out = max(0, raw_out or 0)

            image_out_tokens, video_out_tokens = _sum_modality_output_tokens(modality_list)

            # When NB3 generateContent omits candidates_tokens_details, infer image output split
            if (
                image_out_tokens == 0
                and video_out_tokens == 0
                and rates.get("image_out", 0.0) > 0.0
            ):
                if fallback_image_count > 0:
                    tier = resolve_nb3_image_size_tier(fallback_image_size)
                    expected_img_tokens = fallback_image_count * NB3_TOKENS_PER_IMAGE[tier]
                    if total_out >= expected_img_tokens:
                        image_out_tokens = expected_img_tokens
                    elif total_out > 0:
                        image_out_tokens = total_out
                    else:
                        image_out_tokens = expected_img_tokens
                elif total_out > 0:
                    image_out_tokens = total_out

            media_output_tokens = image_out_tokens + video_out_tokens
            if endpoint == "decisions" or norm_model == GEMINI_DECISION_MODEL:
                # Decisions API generates zero text/output tokens.
                text_output_tokens = 0
                thought_tokens = 0
                media_output_tokens = 0
                image_out_tokens = 0
                video_out_tokens = 0
            else:
                text_output_tokens = max(0, total_out - media_output_tokens)

            raw_cost = (
                uncached_input_tokens * rates["in"]
                + cached_input_tokens * rates.get("cached", rates["in"])
                + (text_output_tokens + thought_tokens) * rates.get("out", 0.0)
                + image_out_tokens * rates.get("image_out", rates.get("out", 0.0))
                + video_out_tokens * rates.get("video_out", rates.get("out", 0.0))
            ) / 1_000_000.0

            return CallTelemetry(
                model_id=norm_model,
                endpoint=endpoint,
                input_tokens=input_tokens,
                cached_input_tokens=cached_input_tokens,
                output_tokens=text_output_tokens,
                thought_tokens=thought_tokens,
                media_output_tokens=media_output_tokens,
                cost_usd=round(raw_cost * discount, 6),
                cost_source="usage_metadata",
                wall_s=round(max(0.0, float(wall_s)), 4),
            )

    # Fallback estimate path (strictly when usage/usage_metadata is absent)
    est_cost = 0.0
    if rates.get("image_out", 0.0) > 0.0:
        tier = resolve_nb3_image_size_tier(fallback_image_size)
        norm_think = str(fallback_thinking_level or "medium").strip().lower()
        think_est = NB3_THINKING_ESTIMATE_USD.get(norm_think, NB3_THINKING_ESTIMATE_USD["medium"])
        count = max(0, int(fallback_image_count))
        if count > 0:
            est_cost = discount * (count * NB3_IMAGE_COST_USD[tier] + think_est)
    elif endpoint == "decisions" or norm_model == GEMINI_DECISION_MODEL:
        est_cost = DECISION_FALLBACK_COST_USD
    elif norm_model in (GEMINI_CRITIC_MODEL, "gemini-3.8-flash"):
        est_cost = CRITIC_FALLBACK_COST_USD * discount

    return CallTelemetry(
        model_id=norm_model,
        endpoint=endpoint,
        input_tokens=0,
        cached_input_tokens=0,
        output_tokens=0,
        thought_tokens=0,
        media_output_tokens=0,
        cost_usd=round(est_cost, 6),
        cost_source="estimate",
        wall_s=round(max(0.0, float(wall_s)), 4),
    )


# ---------------------------------------------------------------------------
# Decisions API Typed Triage (`gemini-decision-2`)
# ---------------------------------------------------------------------------


def _normalize_decision_answer(ans: Any) -> dict[str, Any]:
    """Convert a ``NoulAnswer`` / ``ScoreAnswer`` / ``ChoiceAnswer`` / dict to a plain dict."""
    if isinstance(ans, Mapping):
        raw: dict[str, Any] = dict(ans)
    elif hasattr(ans, "model_dump"):
        raw = dict(ans.model_dump(mode="python"))
    else:
        raw = {}
        for key in ("type", "noul", "confidence", "score", "probabilities", "legend", "choice"):
            val = getattr(ans, key, None)
            if val is not None:
                raw[key] = val

    out: dict[str, Any] = {}
    if "type" in raw and raw["type"] is not None:
        out["type"] = str(raw["type"])
    if "confidence" in raw and raw["confidence"] is not None:
        out["confidence"] = float(raw["confidence"])
    if "noul" in raw and raw["noul"] is not None:
        out["noul"] = float(raw["noul"])
    if "score" in raw and raw["score"] is not None:
        out["score"] = float(raw["score"])
    if "choice" in raw and raw["choice"] is not None:
        out["choice"] = str(raw["choice"])
    if isinstance(raw.get("probabilities"), Mapping):
        out["probabilities"] = {str(k): float(v) for k, v in raw["probabilities"].items()}
    if isinstance(raw.get("legend"), Mapping):
        out["legend"] = {str(k): str(v) for k, v in raw["legend"].items()}
    return out


def run_decision_triage(
    client: Any,
    shared_input: Any,
    questions: Mapping[str, Mapping[str, Any]],
    *,
    model_id: str = GEMINI_DECISION_MODEL,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> tuple[dict[str, dict[str, Any]], CallTelemetry]:
    """Evaluate parallel typed questions via ``client.decisions.create()`` (0 output tokens)."""
    if not questions:
        raise ValueError("run_decision_triage requires at least one question.")

    decisions_api = getattr(client, "decisions", None)
    if decisions_api is None or not callable(getattr(decisions_api, "create", None)):
        raise GeminiQAError("Client does not expose decisions.create() for gemini-decision-2.")

    payload_questions = {str(k): dict(v) for k, v in questions.items()}

    t0 = time.monotonic()
    response = call_with_transport_retry(
        lambda: decisions_api.create(
            model=model_id,
            input=shared_input,
            questions=payload_questions,
        ),
        sleep_fn=sleep_fn,
    )
    wall_s = time.monotonic() - t0

    raw_answers = _get_field(response, "answers")
    if not isinstance(raw_answers, Mapping):
        raise GeminiQAError("Decisions API response contained no answers mapping.")

    normalized = {str(k): _normalize_decision_answer(v) for k, v in raw_answers.items()}
    telemetry = extract_usage_telemetry(
        response,
        model_id=model_id,
        endpoint="decisions",
        wall_s=wall_s,
    )
    return normalized, telemetry


# ---------------------------------------------------------------------------
# Structured Helium Audit (`gemini-helium`)
# ---------------------------------------------------------------------------


def _normalize_media_resolution(media_resolution: str) -> str:
    cleaned = media_resolution.strip().upper()
    if cleaned.startswith("MEDIA_RESOLUTION_"):
        return cleaned
    if cleaned in {"LOW", "MEDIUM", "HIGH", "UNSPECIFIED"}:
        return f"MEDIA_RESOLUTION_{cleaned}"
    return cleaned


def _prepare_helium_contents(
    contents: Sequence[Any],
    *,
    media_processing: Literal["STATIC", "AGENTIC"] | None = None,
    content_layers: Sequence[str] | None = None,
    start_offset: str | None = None,
    end_offset: str | None = None,
    fps: float | None = None,
) -> list[Any]:
    """Attach optional ``media_processing`` / ``VideoMetadata`` kwargs to media parts cleanly."""
    has_video_meta_overrides = any(
        v is not None for v in (content_layers, start_offset, end_offset, fps)
    )
    if media_processing is None and not has_video_meta_overrides:
        return list(contents)

    try:
        from google.genai import types
    except Exception:  # noqa: BLE001
        types = None  # type: ignore[assignment]

    def _part_allows_video_metadata(mime_raw: Any) -> bool:
        if not mime_raw:
            return True
        return str(mime_raw).strip().lower().startswith("video/")

    prepared: list[Any] = []
    for item in contents:
        if types is not None and isinstance(item, types.Part):
            is_media = (item.file_data is not None) or (item.inline_data is not None)
            if not is_media:
                prepared.append(item)
                continue
            part_mime = (
                getattr(item.file_data, "mime_type", None)
                if item.file_data is not None
                else getattr(item.inline_data, "mime_type", None)
            )
            updates: dict[str, Any] = {}
            if media_processing is not None and item.media_processing is None:
                updates["media_processing"] = media_processing
            if has_video_meta_overrides and _part_allows_video_metadata(part_mime):
                existing_vm = item.video_metadata
                vm_kwargs: dict[str, Any] = {}
                if existing_vm is not None:
                    if existing_vm.start_offset is not None:
                        vm_kwargs["start_offset"] = existing_vm.start_offset
                    if existing_vm.end_offset is not None:
                        vm_kwargs["end_offset"] = existing_vm.end_offset
                    if existing_vm.fps is not None:
                        vm_kwargs["fps"] = existing_vm.fps
                    if existing_vm.content_layers is not None:
                        vm_kwargs["content_layers"] = list(existing_vm.content_layers)
                if content_layers is not None and "content_layers" not in vm_kwargs:
                    vm_kwargs["content_layers"] = [str(layer).upper() for layer in content_layers]
                if start_offset is not None and "start_offset" not in vm_kwargs:
                    vm_kwargs["start_offset"] = start_offset
                if end_offset is not None and "end_offset" not in vm_kwargs:
                    vm_kwargs["end_offset"] = end_offset
                if fps is not None and "fps" not in vm_kwargs:
                    vm_kwargs["fps"] = float(fps)
                updates["video_metadata"] = types.VideoMetadata(**vm_kwargs)
            prepared.append(item.model_copy(update=updates) if updates else item)
        elif isinstance(item, Mapping) and any(
            k in item for k in ("file_data", "fileData", "inline_data", "inlineData")
        ):
            copied = dict(item)
            media_obj = (
                copied.get("file_data")
                or copied.get("fileData")
                or copied.get("inline_data")
                or copied.get("inlineData")
            )
            dict_mime = (
                media_obj.get("mime_type") or media_obj.get("mimeType")
                if isinstance(media_obj, Mapping)
                else None
            )
            if (
                media_processing is not None
                and "media_processing" not in copied
                and "mediaProcessing" not in copied
            ):
                copied["media_processing"] = media_processing
            if has_video_meta_overrides and _part_allows_video_metadata(dict_mime):
                existing = copied.get("video_metadata") or copied.get("videoMetadata")
                vm_dict = dict(existing) if isinstance(existing, Mapping) else {}
                if content_layers is not None and "content_layers" not in vm_dict:
                    vm_dict["content_layers"] = [str(layer).upper() for layer in content_layers]
                if start_offset is not None and "start_offset" not in vm_dict:
                    vm_dict["start_offset"] = start_offset
                if end_offset is not None and "end_offset" not in vm_dict:
                    vm_dict["end_offset"] = end_offset
                if fps is not None and "fps" not in vm_dict:
                    vm_dict["fps"] = float(fps)
                copied["video_metadata"] = vm_dict
            prepared.append(copied)
        else:
            prepared.append(item)
    return prepared


def _convert_contents_to_interaction_input(contents: Sequence[Any]) -> list[dict[str, Any]]:
    """Convert ``generateContent``-style ``contents`` into Interactions API content blocks."""
    blocks: list[dict[str, Any]] = []
    for item in contents:
        if isinstance(item, str):
            blocks.append({"type": "text", "text": item})
            continue
        if isinstance(item, Mapping):
            if "type" in item:
                blocks.append(dict(item))
                continue
            if "text" in item:
                blocks.append({"type": "text", "text": str(item["text"])})
                continue
            inline = item.get("inline_data") or item.get("inlineData")
            if isinstance(inline, Mapping):
                mime = str(inline.get("mime_type") or inline.get("mimeType") or "image/png")
                raw_data = inline.get("data", "")
                b64 = (
                    base64.b64encode(raw_data).decode("ascii")
                    if isinstance(raw_data, (bytes, bytearray))
                    else str(raw_data)
                )
                block_type = (
                    "video"
                    if mime.startswith("video/")
                    else ("audio" if mime.startswith("audio/") else "image")
                )
                blocks.append({"type": block_type, "mime_type": mime, "data": b64})
                continue
            file_data = item.get("file_data") or item.get("fileData")
            if isinstance(file_data, Mapping):
                mime = str(file_data.get("mime_type") or file_data.get("mimeType") or "video/mp4")
                uri = str(file_data.get("file_uri") or file_data.get("fileUri") or "")
                block_type = (
                    "video"
                    if mime.startswith("video/")
                    else ("audio" if mime.startswith("audio/") else "image")
                )
                blocks.append({"type": block_type, "mime_type": mime, "uri": uri})
                continue
        text_val = getattr(item, "text", None)
        if isinstance(text_val, str):
            blocks.append({"type": "text", "text": text_val})
            continue
        inline_obj = getattr(item, "inline_data", None)
        if inline_obj is not None:
            mime = str(getattr(inline_obj, "mime_type", None) or "image/png")
            raw_data = getattr(inline_obj, "data", b"")
            b64 = (
                base64.b64encode(raw_data).decode("ascii")
                if isinstance(raw_data, (bytes, bytearray))
                else str(raw_data)
            )
            block_type = (
                "video"
                if mime.startswith("video/")
                else ("audio" if mime.startswith("audio/") else "image")
            )
            blocks.append({"type": block_type, "mime_type": mime, "data": b64})
            continue
        file_obj = getattr(item, "file_data", None)
        if file_obj is not None:
            mime = str(getattr(file_obj, "mime_type", None) or "video/mp4")
            uri = str(getattr(file_obj, "file_uri", None) or "")
            block_type = (
                "video"
                if mime.startswith("video/")
                else ("audio" if mime.startswith("audio/") else "image")
            )
            blocks.append({"type": block_type, "mime_type": mime, "uri": uri})
            continue
        blocks.append({"type": "text", "text": str(item)})
    return blocks


def _parse_structured_response(response: Any, response_schema: type[TModel]) -> TModel:
    """Parse a structured Pydantic response from ``generateContent`` or ``interactions``."""
    parsed = _get_field(response, "parsed")
    if parsed is not None:
        if isinstance(parsed, response_schema):
            return parsed
        if isinstance(parsed, Mapping):
            return response_schema.model_validate(parsed)

    text_candidates: list[str] = []
    direct_text = _get_field(response, "text")
    if isinstance(direct_text, str) and direct_text.strip():
        text_candidates.append(direct_text.strip())

    # Interactions API outputs/steps text fallback
    for item in _get_field(response, "outputs") or []:
        if _get_field(item, "type") == "text":
            t = _get_field(item, "text")
            if isinstance(t, str) and t.strip():
                text_candidates.append(t.strip())
    for step in _get_field(response, "steps") or []:
        for item in _get_field(step, "content") or []:
            if _get_field(item, "type") == "text":
                t = _get_field(item, "text")
                if isinstance(t, str) and t.strip():
                    text_candidates.append(t.strip())

    for raw_text in text_candidates:
        cleaned = raw_text.strip()
        fence_match = _CODE_FENCE_RE.match(cleaned)
        if fence_match:
            cleaned = fence_match.group(1).strip()
        return response_schema.model_validate_json(cleaned)

    raise GeminiQAError(
        f"Structured audit response could not be parsed as {response_schema.__name__}."
    )


def run_helium_structured_audit(
    client: Any,
    contents: Sequence[Any],
    response_schema: type[TModel],
    *,
    model_id: str = GEMINI_CRITIC_MODEL,
    thinking_level: Literal["minimal", "low", "medium", "high"] = "low",
    temperature: float = 0.0,
    system_instruction: str | None = None,
    media_processing: Literal["STATIC", "AGENTIC"] | None = None,
    media_resolution: str | None = None,
    content_layers: Sequence[str] | None = None,
    previous_interaction_id: str | None = None,
    start_offset: str | None = None,
    end_offset: str | None = None,
    fps: float | None = None,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> tuple[TModel, CallTelemetry]:
    """Run a schema-enforced structured audit on ``gemini-helium`` with 2027 telemetry.

    Supports both stateless ``models.generate_content`` (with ``system_instruction``,
    ``media_processing``, ``media_resolution``, and ``VideoMetadata`` ``content_layers`` /
    ``start_offset`` / ``end_offset`` / ``fps`` for Spec 2) and stateful
    ``interactions.create`` when ``previous_interaction_id`` is provided.
    """
    norm_thinking = str(thinking_level).strip().lower()
    if norm_thinking not in {"minimal", "low", "medium", "high"}:
        raise ValueError(
            f"Invalid thinking_level {thinking_level!r}; expected minimal, low, medium, or high."
        )

    if previous_interaction_id is not None:
        ix_kwargs: dict[str, Any] = {
            "model": model_id,
            "input": _convert_contents_to_interaction_input(contents),
            "previous_interaction_id": previous_interaction_id,
            "response_mime_type": "application/json",
            "response_format": response_schema.model_json_schema(),
            "generation_config": {
                "temperature": float(temperature),
                "thinking_level": norm_thinking,
            },
        }
        if system_instruction is not None:
            ix_kwargs["system_instruction"] = system_instruction

        t0 = time.monotonic()
        response = call_with_transport_retry(
            lambda: client.interactions.create(**ix_kwargs),
            sleep_fn=sleep_fn,
        )
        wall_s = time.monotonic() - t0
        parsed = _parse_structured_response(response, response_schema)
        telemetry = extract_usage_telemetry(
            response,
            model_id=model_id,
            endpoint="interactions",
            wall_s=wall_s,
        )
        return parsed, telemetry

    prepared_contents = _prepare_helium_contents(
        contents,
        media_processing=media_processing,
        content_layers=content_layers,
        start_offset=start_offset,
        end_offset=end_offset,
        fps=fps,
    )

    config: Any
    try:
        from google.genai import types

        cfg_kwargs: dict[str, Any] = {
            "temperature": float(temperature),
            "response_mime_type": "application/json",
            "response_schema": response_schema,
            "thinking_config": types.ThinkingConfig(thinking_level=norm_thinking.upper()),
        }
        if system_instruction is not None:
            cfg_kwargs["system_instruction"] = system_instruction
        if media_resolution is not None:
            cfg_kwargs["media_resolution"] = _normalize_media_resolution(media_resolution)
        config = types.GenerateContentConfig(**cfg_kwargs)
    except Exception:  # noqa: BLE001
        config = {
            "temperature": float(temperature),
            "response_mime_type": "application/json",
            "response_schema": response_schema,
            "thinking_config": {"thinking_level": norm_thinking.upper()},
        }
        if system_instruction is not None:
            config["system_instruction"] = system_instruction
        if media_resolution is not None:
            config["media_resolution"] = _normalize_media_resolution(media_resolution)

    t0 = time.monotonic()
    response = call_with_transport_retry(
        lambda: client.models.generate_content(
            model=model_id,
            contents=prepared_contents,
            config=config,
        ),
        sleep_fn=sleep_fn,
    )
    wall_s = time.monotonic() - t0
    parsed = _parse_structured_response(response, response_schema)
    telemetry = extract_usage_telemetry(
        response,
        model_id=model_id,
        endpoint="generate_content",
        wall_s=wall_s,
    )
    return parsed, telemetry
