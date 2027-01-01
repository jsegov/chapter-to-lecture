"""Stage 2b Computed-Truth Lab runner (`run_experiments.py`).

Executes portable workspace experiment scripts inside the locked ``uv`` Python
environment (Python 3.12, NumPy, stdlib ``sqlite3``/``ast``/``dis``, and lazy
``google-genai`` — zero ``scipy`` or host C/C++ compiler assumptions), freezes
immutable SHA-256 ``ExperimentArtifact`` JSON payloads under
``02_pedagogy/experiments/<exp_id>.json``, enforces subprocess timeout and
cumulative USD budget caps, redacts secrets from all logs and artifacts, and
provides ``load_and_verify_experiment()`` for downstream Manim and WebScene
consumers.

CLI usage:
    python run_experiments.py --workspace <CHAPTER_DIR> [--experiments all|id1,id2]
        [--timeout-s 60] [--max-budget-usd 0.25] [--seed 42] [--force] [--dry-run] [--json]
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import inspect
import json
import math
import os
import random
import re
import subprocess
import sys
import tempfile
import time
import traceback
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import BaseModel

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import gemini_qa
import schemas

# ---------------------------------------------------------------------------
# Constants & Exceptions
# ---------------------------------------------------------------------------

DEFAULT_TIMEOUT_S = 60.0
MAX_TIMEOUT_S = 180.0
DEFAULT_MAX_BUDGET_USD = 0.25
DEFAULT_SEED = 42
DEFAULT_SIMULATED_RATER_DISCLOSURE = (
    "Simulated multi-model LLM raters used for empirical demonstration; not human annotators."
)

EXPERIMENTS_REL_DIR = Path("02_pedagogy") / "experiments"
EXPERIMENTS_SCRIPTS_SUBDIR = "scripts"

BANNED_NONPORTABLE_IMPORTS: frozenset[str] = frozenset({"scipy"})

_SLUG_RE = re.compile(schemas.SLUG_PATTERN)
_GOOGLE_API_KEY_RE = re.compile(r"AIza[0-9A-Za-z\-_]{16,}")
_BEARER_TOKEN_RE = re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-]{16,}")
_KEY_ASSIGN_RE = re.compile(
    r"""(?i)\b(GEMINI_API_KEY|GOOGLE_API_KEY|API_KEY)\b(\s*[:=]\s*)(['"]?)([^\s'",;}{]+)\3"""
)
_SK_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b")

_SENSITIVE_ENV_SUFFIXES: tuple[str, ...] = ("_API_KEY", "_TOKEN", "_SECRET")

_WORKER_EXIT_OK = 0
_WORKER_EXIT_ERROR = 1
_WORKER_EXIT_BUDGET = 3


class ExperimentError(RuntimeError):
    """Base runtime error for Stage 2b Computed-Truth Lab execution."""


class ExperimentIntegrityError(ValueError):
    """Raised when a frozen ``ExperimentArtifact`` fails schema or SHA-256 verification."""


class ExperimentBudgetExceededError(ExperimentError):
    """Raised when an experiment would exceed its configured USD spend ceiling."""


class ExperimentTimeoutError(ExperimentError):
    """Raised when an experiment subprocess exceeds its configured wall-time ceiling."""


class ExperimentPortabilityError(ExperimentError):
    """Raised when an experiment script violates portability rules (e.g. ``scipy`` import)."""


# ---------------------------------------------------------------------------
# Secret Redaction Helpers
# ---------------------------------------------------------------------------


def _collect_env_secrets() -> list[str]:
    secrets: list[str] = []
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if len(gemini_key) >= 4:
        secrets.append(gemini_key)
    for key, raw_val in os.environ.items():
        val = raw_val.strip()
        if not val or len(val) < 8:
            continue
        upper = key.upper()
        is_sensitive = upper == "GEMINI_API_KEY" or any(
            upper.endswith(sfx) for sfx in _SENSITIVE_ENV_SUFFIXES
        )
        if is_sensitive and val not in secrets:
            secrets.append(val)
    # Replace longer values first to prevent partial-substring residue.
    secrets.sort(key=len, reverse=True)
    return secrets


def redact_secrets(text: str, *, extra_secrets: Sequence[str] = ()) -> str:
    """Scrub ``GEMINI_API_KEY``, ``AIza...`` keys, Bearer tokens, and env secrets from text."""
    if not text:
        return text
    cleaned = gemini_qa.redact_secrets(text)
    all_secrets = list(_collect_env_secrets())
    for item in extra_secrets:
        stripped = str(item).strip()
        if len(stripped) >= 4 and stripped not in all_secrets:
            all_secrets.append(stripped)
    all_secrets.sort(key=len, reverse=True)
    for secret in all_secrets:
        if secret in cleaned:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    cleaned = _GOOGLE_API_KEY_RE.sub("[REDACTED]", cleaned)
    cleaned = _SK_KEY_RE.sub("[REDACTED]", cleaned)
    cleaned = _BEARER_TOKEN_RE.sub(r"\1[REDACTED]", cleaned)
    cleaned = _KEY_ASSIGN_RE.sub(r"\1\2\3[REDACTED]\3", cleaned)
    return cleaned


def redact_secrets_in_obj(obj: Any, *, extra_secrets: Sequence[str] = ()) -> Any:
    """Recursively redact secret strings across dicts, lists, and tuples."""
    if isinstance(obj, str):
        return redact_secrets(obj, extra_secrets=extra_secrets)
    if isinstance(obj, Mapping):
        return {
            redact_secrets(str(k), extra_secrets=extra_secrets): redact_secrets_in_obj(
                v, extra_secrets=extra_secrets
            )
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [redact_secrets_in_obj(item, extra_secrets=extra_secrets) for item in obj]
    if isinstance(obj, tuple):
        return [redact_secrets_in_obj(item, extra_secrets=extra_secrets) for item in obj]
    return obj


# ---------------------------------------------------------------------------
# JSON Normalization Helpers (NumPy & Strict Finite Float Hygiene)
# ---------------------------------------------------------------------------


def _normalize_json_value(value: Any, *, path: str = "root") -> Any:
    """Convert NumPy scalars/arrays and Pydantic models into strict finite JSON primitives."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            raise ValueError(f"Non-finite float {value!r} at {path} is not allowed in artifacts")
        return value
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        fval = float(value)
        if math.isnan(fval) or math.isinf(fval):
            raise ValueError(f"Non-finite float {fval!r} at {path} is not allowed in artifacts")
        return fval
    if isinstance(value, np.ndarray):
        return _normalize_json_value(value.tolist(), path=path)
    if isinstance(value, BaseModel):
        return _normalize_json_value(value.model_dump(mode="json"), path=path)
    if isinstance(value, Path):
        return value.as_posix()
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(k): _normalize_json_value(v, path=f"{path}.{k}") for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normalize_json_value(item, path=f"{path}[{i}]") for i, item in enumerate(value)]
    raise TypeError(f"Unsupported value type {type(value).__name__} at {path}")


# ---------------------------------------------------------------------------
# Integrity Loader & Bundle Hash (Consumed by lecture_kit.py & render_assets.py)
# ---------------------------------------------------------------------------


def resolve_experiment_artifact_path(workspace: str | Path, exp_ref: str | Path) -> Path:
    """Resolve an ``exp_id`` slug, workspace-relative path, or absolute path to artifact JSON."""
    ref_path = Path(exp_ref)
    if ref_path.is_absolute():
        return ref_path
    ws = Path(workspace)
    direct = ws / ref_path
    if direct.suffix == ".json" or "/" in ref_path.as_posix():
        return direct
    return ws / EXPERIMENTS_REL_DIR / f"{ref_path.name}.json"


def load_and_verify_experiment(
    path: str | Path,
    *,
    require_assertions_passed: bool = False,
) -> schemas.ExperimentArtifact:
    """Load an ``ExperimentArtifact`` JSON file and strictly verify ``artifact_sha256``.

    Raises:
        FileNotFoundError: if ``path`` does not exist.
        ExperimentIntegrityError (``ValueError``): if JSON/schema validation fails,
            ``artifact_sha256`` does not match the canonical content digest, or
            ``require_assertions_passed=True`` and any sanity assertion failed.
    """
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(f"Experiment artifact not found: {target}")

    try:
        raw_text = target.read_text(encoding="utf-8")
        artifact = schemas.ExperimentArtifact.model_validate_json(raw_text)
    except Exception as exc:
        raise ExperimentIntegrityError(
            f"Invalid ExperimentArtifact JSON at {target}: {redact_secrets(str(exc))}"
        ) from exc

    expected_sha = schemas.compute_experiment_artifact_sha256(artifact)
    if artifact.artifact_sha256 != expected_sha:
        raise ExperimentIntegrityError(
            f"ExperimentArtifact SHA-256 tamper/mismatch for {artifact.exp_id!r} at {target}: "
            f"recorded={artifact.artifact_sha256}, computed={expected_sha}"
        )

    if require_assertions_passed:
        failed = [a.name for a in artifact.sanity_assertions if not a.passed]
        if failed:
            raise ExperimentIntegrityError(
                f"ExperimentArtifact {artifact.exp_id!r} has failed sanity assertions: "
                f"{', '.join(failed)}"
            )

    return artifact


def compute_experiments_bundle_sha256(
    artifacts: Mapping[str, schemas.ExperimentArtifact] | Sequence[schemas.ExperimentArtifact],
) -> str:
    """Compute canonical ``sha256:<64hex>`` over a set of verified ``ExperimentArtifact``s."""
    if isinstance(artifacts, Mapping):
        mapping = {str(k): v.artifact_sha256 for k, v in sorted(artifacts.items())}
    else:
        mapping = {
            art.exp_id: art.artifact_sha256 for art in sorted(artifacts, key=lambda a: a.exp_id)
        }
    return schemas.canonical_sha256({"schema": "experiments_bundle_v1", "artifacts": mapping})


# ---------------------------------------------------------------------------
# Budgeted Gemini Client & Experiment Context
# ---------------------------------------------------------------------------


class _BudgetedEndpointProxy:
    """Namespace proxy (``models`` / ``interactions`` / ``decisions``) enforcing budget caps."""

    def __init__(
        self,
        parent: BudgetedGenaiClient,
        namespace: str,
        target: Any,
    ) -> None:
        self._parent = parent
        self._namespace = namespace
        self._target = target

    def generate_content(self, *args: Any, **kwargs: Any) -> Any:
        model_id = str(kwargs.get("model", args[0] if args else "gemini-3.8-flash"))
        return self._parent._invoke(
            lambda: self._target.generate_content(*args, **kwargs),
            model_id=model_id,
            endpoint="generate_content",
        )

    def create(self, *args: Any, **kwargs: Any) -> Any:
        model_id = str(kwargs.get("model", "gemini-3.8-flash"))
        return self._parent._invoke(
            lambda: self._target.create(*args, **kwargs),
            model_id=model_id,
            endpoint="interactions",
        )

    def decide(self, *args: Any, **kwargs: Any) -> Any:
        model_id = str(kwargs.get("model", gemini_qa.GEMINI_DECISION_MODEL))
        return self._parent._invoke(
            lambda: self._target.decide(*args, **kwargs),
            model_id=model_id,
            endpoint="decisions",
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._target, name)


class BudgetedGenaiClient:
    """Wrapper around ``google.genai.Client`` enforcing strict USD caps & 2027 telemetry."""

    def __init__(
        self,
        *,
        max_budget_usd: float,
        client: Any | None = None,
        timeout_ms: int = 60_000,
        on_usage: Any | None = None,
    ) -> None:
        if max_budget_usd < 0.0:
            raise ValueError(f"max_budget_usd must be >= 0.0, got {max_budget_usd}")
        self._max_budget_usd = float(max_budget_usd)
        self._timeout_ms = int(timeout_ms)
        self._client = client
        self._on_usage = on_usage
        self._api_calls = 0
        self._models_used: list[str] = []
        self._input_tokens = 0
        self._output_tokens = 0
        self._thinking_tokens = 0
        self._estimated_usd = 0.0
        self._wall_time_s = 0.0

    def _ensure_client(self) -> Any:
        if self._client is None:
            self._client = gemini_qa.make_v1beta_client(timeout_ms=self._timeout_ms)
        return self._client

    @property
    def estimated_usd(self) -> float:
        return round(self._estimated_usd, 6)

    @property
    def remaining_budget_usd(self) -> float:
        return round(max(0.0, self._max_budget_usd - self._estimated_usd), 6)

    @property
    def cost_ledger(self) -> schemas.ExperimentCostLedger:
        return schemas.ExperimentCostLedger(
            api_calls=self._api_calls,
            models_used=list(self._models_used),
            input_tokens=self._input_tokens,
            output_tokens=self._output_tokens,
            thinking_tokens=self._thinking_tokens,
            estimated_usd=round(self._estimated_usd, 6),
            wall_time_s=round(self._wall_time_s, 4),
        )

    def check_budget(self, projected_additional_usd: float = 0.0) -> None:
        if projected_additional_usd < 0.0:
            raise ValueError("projected_additional_usd must be >= 0.0")
        projected = self._estimated_usd + projected_additional_usd
        if self._max_budget_usd <= 0.0 and (self._api_calls > 0 or projected_additional_usd >= 0.0):
            raise ExperimentBudgetExceededError(
                f"Experiment budget exhausted (cap=${self._max_budget_usd:.4f}, "
                f"spent=${self._estimated_usd:.4f})."
            )
        if projected > self._max_budget_usd + 1e-9 or self._estimated_usd >= self._max_budget_usd:
            raise ExperimentBudgetExceededError(
                f"Experiment budget cap exceeded: spent=${self._estimated_usd:.4f} "
                f"(projected=${projected:.4f}) > cap=${self._max_budget_usd:.4f}."
            )

    def _invoke(
        self,
        call_fn: Any,
        *,
        model_id: str,
        endpoint: gemini_qa.EndpointName,
    ) -> Any:
        self.check_budget(0.0)
        t0 = time.monotonic()
        try:
            response = call_fn()
        except ExperimentBudgetExceededError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ExperimentError(
                f"Gemini API call failed ({model_id}): {redact_secrets(str(exc))}"
            ) from None
        wall_s = max(0.0, time.monotonic() - t0)
        telemetry = gemini_qa.extract_usage_telemetry(
            response,
            model_id=model_id,
            endpoint=endpoint,
            wall_s=wall_s,
        )
        self._api_calls += 1
        if telemetry.model_id not in self._models_used:
            self._models_used.append(telemetry.model_id)
        self._input_tokens += telemetry.input_tokens
        self._output_tokens += telemetry.output_tokens
        self._thinking_tokens += telemetry.thought_tokens
        self._estimated_usd += telemetry.cost_usd
        self._wall_time_s += wall_s
        if self._on_usage is not None:
            self._on_usage(telemetry)
        if self._estimated_usd > self._max_budget_usd + 1e-9:
            raise ExperimentBudgetExceededError(
                f"Experiment budget cap exceeded after call to {telemetry.model_id}: "
                f"spent=${self._estimated_usd:.4f} > cap=${self._max_budget_usd:.4f}."
            )
        return response

    @property
    def models(self) -> _BudgetedEndpointProxy:
        return _BudgetedEndpointProxy(self, "models", self._ensure_client().models)

    @property
    def interactions(self) -> _BudgetedEndpointProxy:
        return _BudgetedEndpointProxy(self, "interactions", self._ensure_client().interactions)

    @property
    def decisions(self) -> _BudgetedEndpointProxy:
        return _BudgetedEndpointProxy(self, "decisions", self._ensure_client().decisions)


class ExperimentContext:
    """Execution context injected into every workspace script's ``run_experiment(ctx)``."""

    def __init__(
        self,
        *,
        exp_id: str,
        workspace: Path,
        seed: int = DEFAULT_SEED,
        parameters: Mapping[str, Any] | None = None,
        max_budget_usd: float = DEFAULT_MAX_BUDGET_USD,
    ) -> None:
        self.exp_id = exp_id
        self.workspace = Path(workspace)
        self.seed = int(seed)
        self.parameters: dict[str, Any] = dict(parameters or {})
        self.max_budget_usd = float(max_budget_usd)
        self.rng: np.random.Generator = np.random.default_rng(self.seed)
        self.py_rng: random.Random = random.Random(self.seed)

        self._api_calls = 0
        self._models_used: list[str] = []
        self._input_tokens = 0
        self._output_tokens = 0
        self._thinking_tokens = 0
        self._estimated_usd = 0.0
        self._prompts: list[str] = []
        self._assertions: list[schemas.ExperimentAssertion] = []
        self._genai_client: BudgetedGenaiClient | None = None
        self._started_at = time.monotonic()

    @property
    def remaining_budget_usd(self) -> float:
        return round(max(0.0, self.max_budget_usd - self._estimated_usd), 6)

    @property
    def prompts_sha256(self) -> str | None:
        if not self._prompts:
            return None
        return schemas.canonical_sha256({"prompts": self._prompts})

    @property
    def cost_ledger(self) -> schemas.ExperimentCostLedger:
        return schemas.ExperimentCostLedger(
            api_calls=self._api_calls,
            models_used=list(self._models_used),
            input_tokens=self._input_tokens,
            output_tokens=self._output_tokens,
            thinking_tokens=self._thinking_tokens,
            estimated_usd=round(self._estimated_usd, 6),
            wall_time_s=round(max(0.0, time.monotonic() - self._started_at), 4),
        )

    def register_prompt(self, prompt_text: str) -> None:
        """Register a prompt template/input for deterministic ``prompts_sha256`` tracking."""
        self._prompts.append(redact_secrets(str(prompt_text)))

    def add_assertion(
        self,
        name: str,
        passed: bool,
        expected: str,
        actual: str,
    ) -> schemas.ExperimentAssertion:
        """Record a structured sanity assertion on this experiment run."""
        entry = schemas.ExperimentAssertion(
            name=name,
            passed=bool(passed),
            expected=redact_secrets(str(expected)),
            actual=redact_secrets(str(actual)),
        )
        self._assertions.append(entry)
        return entry

    def check_budget(self, projected_additional_usd: float = 0.0) -> None:
        """Raise ``ExperimentBudgetExceededError`` if cumulative spend would exceed budget."""
        if projected_additional_usd < 0.0:
            raise ValueError("projected_additional_usd must be >= 0.0")
        projected = self._estimated_usd + projected_additional_usd
        if projected > self.max_budget_usd + 1e-9:
            raise ExperimentBudgetExceededError(
                f"Experiment {self.exp_id!r} exceeded budget cap: "
                f"projected=${projected:.4f} > cap=${self.max_budget_usd:.4f}."
            )

    def record_api_call(
        self,
        *,
        model_id: str,
        estimated_usd: float,
        input_tokens: int = 0,
        output_tokens: int = 0,
        thinking_tokens: int = 0,
    ) -> None:
        """Record API usage and immediately enforce the cumulative USD budget cap."""
        if estimated_usd < 0.0:
            raise ValueError("estimated_usd must be >= 0.0")
        self.check_budget(estimated_usd)
        self._api_calls += 1
        if model_id and model_id not in self._models_used:
            self._models_used.append(model_id)
        self._input_tokens += max(0, int(input_tokens))
        self._output_tokens += max(0, int(output_tokens))
        self._thinking_tokens += max(0, int(thinking_tokens))
        self._estimated_usd += float(estimated_usd)

    def _on_genai_usage(self, telemetry: gemini_qa.CallTelemetry) -> None:
        self._api_calls += 1
        if telemetry.model_id not in self._models_used:
            self._models_used.append(telemetry.model_id)
        self._input_tokens += telemetry.input_tokens
        self._output_tokens += telemetry.output_tokens
        self._thinking_tokens += telemetry.thought_tokens
        self._estimated_usd += telemetry.cost_usd
        if self._estimated_usd > self.max_budget_usd + 1e-9:
            raise ExperimentBudgetExceededError(
                f"Experiment {self.exp_id!r} exceeded cumulative budget cap: "
                f"spent=${self._estimated_usd:.4f} > cap=${self.max_budget_usd:.4f}."
            )

    def get_genai_client(
        self,
        *,
        client: Any | None = None,
        timeout_ms: int = 60_000,
    ) -> BudgetedGenaiClient:
        """Return a budget-enforced ``BudgetedGenaiClient`` bound to this context."""
        if self._genai_client is None or client is not None:
            self._genai_client = BudgetedGenaiClient(
                max_budget_usd=self.remaining_budget_usd,
                client=client,
                timeout_ms=timeout_ms,
                on_usage=self._on_genai_usage,
            )
        return self._genai_client


# ---------------------------------------------------------------------------
# Discovery & Static AST Validation
# ---------------------------------------------------------------------------


def validate_experiment_script(script_path: str | Path) -> dict[str, Any]:
    """AST-validate a workspace experiment script without executing it.

    Checks:
      - Valid Python syntax
      - Top-level ``def run_experiment(...)`` entrypoint
      - Zero banned non-portable imports (``scipy``)
      - Optional literal ``EXPERIMENT_META`` / ``ESTIMATED_COST_USD`` metadata extraction
    """
    path = Path(script_path)
    if not path.is_file():
        raise FileNotFoundError(f"Experiment script not found: {path}")

    source = path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        raise ExperimentError(f"SyntaxError in experiment script {path}: {exc}") from exc

    has_entrypoint = False
    banned_imports: list[str] = []
    meta_literal: dict[str, Any] = {}
    estimated_cost_usd: float = 0.0

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_pkg = alias.name.split(".", 1)[0]
                if root_pkg in BANNED_NONPORTABLE_IMPORTS:
                    banned_imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            root_pkg = node.module.split(".", 1)[0]
            if root_pkg in BANNED_NONPORTABLE_IMPORTS:
                banned_imports.append(node.module)

    for stmt in tree.body:
        if isinstance(stmt, ast.FunctionDef) and stmt.name == "run_experiment":
            has_entrypoint = True
        elif isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                if isinstance(target, ast.Name) and target.id == "EXPERIMENT_META":
                    try:
                        val = ast.literal_eval(stmt.value)
                        if isinstance(val, dict):
                            meta_literal = val
                    except (ValueError, SyntaxError):
                        pass
                elif isinstance(target, ast.Name) and target.id == "ESTIMATED_COST_USD":
                    try:
                        val = ast.literal_eval(stmt.value)
                        if isinstance(val, (int, float)) and val >= 0:
                            estimated_cost_usd = float(val)
                    except (ValueError, SyntaxError):
                        pass

    if banned_imports:
        raise ExperimentPortabilityError(
            f"Experiment script {path.name} imports banned non-portable dependency "
            f"{sorted(set(banned_imports))}; use pure Python / NumPy / stdlib only."
        )
    if not has_entrypoint:
        raise ExperimentError(
            f"Experiment script {path.name} must define top-level `def run_experiment(ctx):`."
        )

    if "estimated_usd" in meta_literal and isinstance(meta_literal["estimated_usd"], (int, float)):
        estimated_cost_usd = max(estimated_cost_usd, float(meta_literal["estimated_usd"]))

    return {
        "script_path": str(path),
        "has_entrypoint": True,
        "estimated_cost_usd": round(estimated_cost_usd, 6),
        "meta": meta_literal,
    }


def _collect_all_workspace_scripts(workspace: Path) -> dict[str, Path]:
    exp_dir = workspace / EXPERIMENTS_REL_DIR
    scripts_dir = exp_dir / EXPERIMENTS_SCRIPTS_SUBDIR
    found: dict[str, Path] = {}

    for directory in (exp_dir, scripts_dir):
        if not directory.is_dir():
            continue
        for candidate in sorted(directory.glob("*.py")):
            if candidate.name.startswith("_"):
                continue
            exp_id = candidate.stem
            if not _SLUG_RE.match(exp_id):
                raise ExperimentError(
                    f"Experiment script filename {candidate.name!r} has invalid exp_id slug "
                    f"{exp_id!r} (must match {schemas.SLUG_PATTERN})"
                )
            if exp_id in found:
                raise ExperimentError(
                    f"Duplicate experiment script for exp_id={exp_id!r}: "
                    f"{found[exp_id]} and {candidate}"
                )
            found[exp_id] = candidate
    return found


def discover_experiment_scripts(
    workspace: str | Path,
    selector: str | Sequence[str] = "all",
) -> list[tuple[str, Path]]:
    """Discover experiment scripts under ``02_pedagogy/experiments/{,scripts/}*.py``."""
    ws = Path(workspace)
    available = _collect_all_workspace_scripts(ws)

    if isinstance(selector, str):
        tokens = [tok.strip() for tok in selector.split(",") if tok.strip()]
    else:
        tokens = []
        for item in selector:
            tokens.extend(tok.strip() for tok in str(item).split(",") if tok.strip())

    if not tokens or tokens == ["all"]:
        return sorted(available.items())

    selected: list[tuple[str, Path]] = []
    seen: set[str] = set()
    for token in tokens:
        if token == "all":
            return sorted(available.items())
        if token in available:
            exp_id = token
            script_path = available[token]
        else:
            cand = Path(token)
            if not cand.is_absolute():
                cand = ws / cand
            if cand.is_file() and cand.suffix == ".py":
                exp_id = cand.stem
                if not _SLUG_RE.match(exp_id):
                    raise ExperimentError(f"Invalid experiment slug {exp_id!r} from {cand}")
                script_path = cand
            else:
                raise FileNotFoundError(
                    f"Experiment script for {token!r} not found under "
                    f"{ws / EXPERIMENTS_REL_DIR} (or {ws / EXPERIMENTS_REL_DIR / EXPERIMENTS_SCRIPTS_SUBDIR})."
                )
        if exp_id not in seen:
            seen.add(exp_id)
            selected.append((exp_id, script_path))
    return selected


# ---------------------------------------------------------------------------
# Isolated Subprocess Worker Mode
# ---------------------------------------------------------------------------


def _load_script_module(exp_id: str, script_path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(f"ctl_exp_{exp_id}", str(script_path))
    if spec is None or spec.loader is None:
        raise ExperimentError(f"Unable to load experiment script module: {script_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _worker_execute_script(
    *,
    exp_id: str,
    script_path: Path,
    workspace: Path,
    seed: int,
    parameters: dict[str, Any],
    max_budget_usd: float,
    out_json_path: Path,
) -> int:
    """Internal subprocess entrypoint executing a single workspace experiment script."""
    ctx = ExperimentContext(
        exp_id=exp_id,
        workspace=workspace,
        seed=seed,
        parameters=parameters,
        max_budget_usd=max_budget_usd,
    )
    t0 = time.monotonic()
    try:
        validate_experiment_script(script_path)
        module = _load_script_module(exp_id, script_path)
        fn = getattr(module, "run_experiment", None)
        if not callable(fn):
            raise ExperimentError(f"{script_path.name} does not expose callable run_experiment")

        sig = inspect.signature(fn)
        if len(sig.parameters) == 0:
            raw_result = fn()
        else:
            raw_result = fn(ctx)

        if not isinstance(raw_result, Mapping):
            raise ExperimentError(
                f"run_experiment() in {script_path.name} must return a dict, "
                f"got {type(raw_result).__name__}"
            )

        wall_s = round(max(0.0, time.monotonic() - t0), 4)
        ledger = ctx.cost_ledger.model_copy(update={"wall_time_s": wall_s})
        meta_attr = getattr(module, "EXPERIMENT_META", None)
        meta = dict(meta_attr) if isinstance(meta_attr, Mapping) else {}

        normalized_result = _normalize_json_value(dict(raw_result), path="result")
        normalized_meta = _normalize_json_value(meta, path="EXPERIMENT_META")
        redacted_result = redact_secrets_in_obj(normalized_result)
        redacted_meta = redact_secrets_in_obj(normalized_meta)

        ctx_assertions = [a.model_dump(mode="json") for a in ctx._assertions]
        payload = {
            "status": "ok",
            "result": redacted_result,
            "meta": redacted_meta,
            "ctx_assertions": ctx_assertions,
            "ctx_prompts_sha256": ctx.prompts_sha256,
            "cost_ledger": ledger.model_dump(mode="json"),
        }
        schemas.save_json_atomic(out_json_path, payload)
        return _WORKER_EXIT_OK
    except ExperimentBudgetExceededError as exc:
        wall_s = round(max(0.0, time.monotonic() - t0), 4)
        ledger = ctx.cost_ledger.model_copy(update={"wall_time_s": wall_s})
        payload = {
            "status": "budget_exceeded",
            "error": redact_secrets(str(exc)),
            "cost_ledger": ledger.model_dump(mode="json"),
        }
        schemas.save_json_atomic(out_json_path, payload)
        return _WORKER_EXIT_BUDGET
    except Exception as exc:  # noqa: BLE001
        wall_s = round(max(0.0, time.monotonic() - t0), 4)
        ledger = ctx.cost_ledger.model_copy(update={"wall_time_s": wall_s})
        tb = redact_secrets(traceback.format_exc())
        payload = {
            "status": "error",
            "error": redact_secrets(f"{type(exc).__name__}: {exc}"),
            "traceback": tb,
            "cost_ledger": ledger.model_dump(mode="json"),
        }
        schemas.save_json_atomic(out_json_path, payload)
        return _WORKER_EXIT_ERROR


# ---------------------------------------------------------------------------
# Artifact Construction, Caching & Subprocess Orchestration
# ---------------------------------------------------------------------------


def _relative_posix(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _check_cache_hit(
    *,
    artifact_path: Path,
    script_sha256: str,
    seed: int,
    params_override: Mapping[str, Any] | None,
) -> schemas.ExperimentArtifact | None:
    if not artifact_path.is_file():
        return None
    try:
        artifact = load_and_verify_experiment(artifact_path, require_assertions_passed=True)
    except (FileNotFoundError, ExperimentIntegrityError, ValueError):
        return None

    if artifact.script_sha256 != script_sha256:
        return None
    if artifact.seed != seed:
        return None
    if params_override is not None:
        norm_override = _normalize_json_value(dict(params_override), path="params_override")
        for key, val in norm_override.items():
            if artifact.parameters.get(key) != val:
                return None
    return artifact


def _assemble_experiment_artifact(
    *,
    exp_id: str,
    script_rel_path: str,
    script_sha256: str,
    seed: int,
    params_override: Mapping[str, Any] | None,
    worker_payload: Mapping[str, Any],
) -> schemas.ExperimentArtifact:
    result = dict(worker_payload.get("result") or {})
    meta = dict(worker_payload.get("meta") or {})

    source_type = str(
        result.get("source_type") or meta.get("source_type") or "deterministic_python_sim"
    )
    title = str(
        result.get("title")
        or meta.get("title")
        or exp_id.replace("_", " ").replace("-", " ").title()
    )
    hypothesis = str(
        result.get("hypothesis") or meta.get("hypothesis") or f"Empirical verification for {title}"
    )
    domain = str(result.get("domain") or meta.get("domain") or "mixed")

    epistemic_required = bool(
        result.get("epistemic_disclosure_required")
        or meta.get("epistemic_disclosure_required")
        or source_type == "llm_simulated_raters"
    )
    raw_disclosure = result.get("disclosure_note") or meta.get("disclosure_note")
    disclosure_note: str | None = (
        redact_secrets(str(raw_disclosure)) if raw_disclosure is not None else None
    )
    if epistemic_required and not (disclosure_note and disclosure_note.strip()):
        disclosure_note = DEFAULT_SIMULATED_RATER_DISCLOSURE

    merged_params: dict[str, Any] = {}
    if isinstance(meta.get("parameters"), Mapping):
        merged_params.update(meta["parameters"])
    if params_override:
        merged_params.update(_normalize_json_value(dict(params_override), path="params"))
    if isinstance(result.get("parameters"), Mapping):
        merged_params.update(result["parameters"])

    raw_assertions: list[dict[str, Any]] = []
    for item in worker_payload.get("ctx_assertions") or []:
        if isinstance(item, Mapping):
            raw_assertions.append(dict(item))
    for item in result.get("sanity_assertions") or []:
        if isinstance(item, Mapping):
            raw_assertions.append(dict(item))

    prompts_sha256 = result.get("prompts_sha256") or worker_payload.get("ctx_prompts_sha256")

    # Combine worker cost_ledger with optional script-reported cost fields
    cost_ledger_data = dict(worker_payload.get("cost_ledger") or {})
    if isinstance(result.get("cost_ledger"), Mapping):
        for key, val in result["cost_ledger"].items():
            if key == "models_used" and isinstance(val, list):
                existing = list(cost_ledger_data.get("models_used") or [])
                for m in val:
                    if m not in existing:
                        existing.append(m)
                cost_ledger_data["models_used"] = existing
            elif key in ("api_calls", "input_tokens", "output_tokens", "thinking_tokens"):
                cost_ledger_data[key] = max(int(cost_ledger_data.get(key, 0)), int(val))
            elif key in ("estimated_usd", "wall_time_s"):
                cost_ledger_data[key] = max(float(cost_ledger_data.get(key, 0.0)), float(val))

    draft_fields: dict[str, Any] = redact_secrets_in_obj(
        {
            "schema_version": "1.0",
            "exp_id": exp_id,
            "title": title,
            "hypothesis": hypothesis,
            "domain": domain,
            "source_type": source_type,
            "epistemic_disclosure_required": epistemic_required,
            "disclosure_note": disclosure_note,
            "script_path": script_rel_path,
            "script_sha256": script_sha256,
            "seed": seed,
            "prompts_sha256": prompts_sha256,
            "parameters": merged_params,
            "metrics": dict(result.get("metrics") or {}),
            "traces": list(result.get("traces") or []),
            "series": dict(result.get("series") or {}),
            "summary_tables": list(result.get("summary_tables") or []),
            "sanity_assertions": raw_assertions,
        }
    )
    artifact_sha256 = schemas.compute_experiment_artifact_sha256(draft_fields)
    full_payload = {
        **draft_fields,
        "cost_ledger": cost_ledger_data,
        "created_at": datetime.now(UTC).isoformat(),
        "artifact_sha256": artifact_sha256,
    }
    return schemas.ExperimentArtifact.model_validate(full_payload)


def run_single_experiment(
    *,
    workspace: str | Path,
    exp_id: str,
    script_path: str | Path,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    max_budget_usd: float = DEFAULT_MAX_BUDGET_USD,
    seed: int = DEFAULT_SEED,
    params_override: Mapping[str, Any] | None = None,
    force: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Execute (or cache-hit / dry-run) one workspace experiment script in isolation."""
    if timeout_s <= 0.0 or timeout_s > MAX_TIMEOUT_S:
        raise ValueError(f"timeout_s must be in (0, {MAX_TIMEOUT_S}], got {timeout_s}")
    if max_budget_usd < 0.0:
        raise ValueError(f"max_budget_usd must be >= 0.0, got {max_budget_usd}")

    ws = Path(workspace).resolve()
    script = Path(script_path).resolve()
    script_rel = _relative_posix(script, ws)
    artifact_path = ws / EXPERIMENTS_REL_DIR / f"{exp_id}.json"
    artifact_rel = _relative_posix(artifact_path, ws)

    # Static AST validation & script SHA before any subprocess execution
    validation_info = validate_experiment_script(script)
    script_sha256 = schemas.file_sha256(script)

    if not force:
        cached = _check_cache_hit(
            artifact_path=artifact_path,
            script_sha256=script_sha256,
            seed=seed,
            params_override=params_override,
        )
        if cached is not None:
            return {
                "exp_id": exp_id,
                "status": "cached",
                "script_path": script_rel,
                "script_sha256": script_sha256,
                "artifact_path": artifact_rel,
                "artifact_sha256": cached.artifact_sha256,
                "source_type": cached.source_type,
                "assertions_passed": all(a.passed for a in cached.sanity_assertions),
                "api_calls": 0,
                "estimated_usd": 0.0,
                "wall_time_s": 0.0,
                "metrics_keys": sorted(cached.metrics.keys()),
            }

    if dry_run:
        return {
            "exp_id": exp_id,
            "status": "dry_run_ok",
            "script_path": script_rel,
            "script_sha256": script_sha256,
            "artifact_path": artifact_rel,
            "artifact_sha256": None,
            "estimated_usd": validation_info["estimated_cost_usd"],
            "api_calls": 0,
            "wall_time_s": 0.0,
        }

    # Execute in an isolated child subprocess with dedicated JSON result file
    with tempfile.TemporaryDirectory(prefix=f"ctl_exp_{exp_id}_") as tmp_dir:
        tmp_out = Path(tmp_dir) / "worker_result.json"
        params_json = json.dumps(
            _normalize_json_value(dict(params_override or {}), path="params"),
            ensure_ascii=False,
        )
        cmd = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--_worker-exec",
            "--_worker-exp-id",
            exp_id,
            "--_worker-script",
            str(script),
            "--_worker-workspace",
            str(ws),
            "--_worker-seed",
            str(seed),
            "--_worker-max-budget-usd",
            f"{max_budget_usd:.6f}",
            "--_worker-params-json",
            params_json,
            "--_worker-out",
            str(tmp_out),
        ]
        child_env = dict(os.environ)
        child_env["CTL_EXP_SEED"] = str(seed)
        child_env["PYTHONHASHSEED"] = str(seed)
        child_env["PYTHONUNBUFFERED"] = "1"

        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(ws),
                env=child_env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            wall_s = round(max(0.0, time.monotonic() - t0), 4)
            stdout_redacted = redact_secrets(
                exc.stdout.decode("utf-8", errors="replace")
                if isinstance(exc.stdout, bytes)
                else (exc.stdout or "")
            )
            stderr_redacted = redact_secrets(
                exc.stderr.decode("utf-8", errors="replace")
                if isinstance(exc.stderr, bytes)
                else (exc.stderr or "")
            )
            return {
                "exp_id": exp_id,
                "status": "timeout",
                "script_path": script_rel,
                "script_sha256": script_sha256,
                "artifact_path": artifact_rel,
                "artifact_sha256": None,
                "error": f"Experiment {exp_id!r} exceeded timeout ({timeout_s:.1f}s)",
                "stdout": stdout_redacted,
                "stderr": stderr_redacted,
                "api_calls": 0,
                "estimated_usd": 0.0,
                "wall_time_s": wall_s,
            }

        wall_s = round(max(0.0, time.monotonic() - t0), 4)
        stdout_redacted = redact_secrets(proc.stdout or "")
        stderr_redacted = redact_secrets(proc.stderr or "")

        if not tmp_out.is_file():
            return {
                "exp_id": exp_id,
                "status": "error",
                "script_path": script_rel,
                "script_sha256": script_sha256,
                "artifact_path": artifact_rel,
                "artifact_sha256": None,
                "error": redact_secrets(
                    f"Experiment worker exited with code {proc.returncode} without producing output"
                ),
                "stdout": stdout_redacted,
                "stderr": stderr_redacted,
                "api_calls": 0,
                "estimated_usd": 0.0,
                "wall_time_s": wall_s,
            }

        worker_payload = json.loads(tmp_out.read_text(encoding="utf-8"))
        worker_status = worker_payload.get("status", "error")
        ledger_raw = worker_payload.get("cost_ledger") or {}
        api_calls = int(ledger_raw.get("api_calls", 0))
        estimated_usd = round(float(ledger_raw.get("estimated_usd", 0.0)), 6)

        if worker_status == "budget_exceeded":
            return {
                "exp_id": exp_id,
                "status": "budget_exceeded",
                "script_path": script_rel,
                "script_sha256": script_sha256,
                "artifact_path": artifact_rel,
                "artifact_sha256": None,
                "error": redact_secrets(str(worker_payload.get("error", "Budget exceeded"))),
                "stdout": stdout_redacted,
                "stderr": stderr_redacted,
                "api_calls": api_calls,
                "estimated_usd": estimated_usd,
                "wall_time_s": wall_s,
            }

        if worker_status != "ok" or proc.returncode != _WORKER_EXIT_OK:
            return {
                "exp_id": exp_id,
                "status": "error",
                "script_path": script_rel,
                "script_sha256": script_sha256,
                "artifact_path": artifact_rel,
                "artifact_sha256": None,
                "error": redact_secrets(str(worker_payload.get("error", "Worker failed"))),
                "traceback": redact_secrets(str(worker_payload.get("traceback", ""))),
                "stdout": stdout_redacted,
                "stderr": stderr_redacted,
                "api_calls": api_calls,
                "estimated_usd": estimated_usd,
                "wall_time_s": wall_s,
            }

        artifact = _assemble_experiment_artifact(
            exp_id=exp_id,
            script_rel_path=script_rel,
            script_sha256=script_sha256,
            seed=seed,
            params_override=params_override,
            worker_payload=worker_payload,
        )
        schemas.save_json_atomic(artifact_path, artifact)

        failed_assertions = [a.name for a in artifact.sanity_assertions if not a.passed]
        status = "assertion_failed" if failed_assertions else "executed"
        record: dict[str, Any] = {
            "exp_id": exp_id,
            "status": status,
            "script_path": script_rel,
            "script_sha256": script_sha256,
            "artifact_path": artifact_rel,
            "artifact_sha256": artifact.artifact_sha256,
            "source_type": artifact.source_type,
            "epistemic_disclosure_required": artifact.epistemic_disclosure_required,
            "assertions_passed": not failed_assertions,
            "failed_assertions": failed_assertions,
            "api_calls": artifact.cost_ledger.api_calls,
            "estimated_usd": artifact.cost_ledger.estimated_usd,
            "wall_time_s": artifact.cost_ledger.wall_time_s,
            "metrics_keys": sorted(artifact.metrics.keys()),
        }
        if stdout_redacted:
            record["stdout"] = stdout_redacted
        if stderr_redacted:
            record["stderr"] = stderr_redacted
        if failed_assertions:
            record["error"] = f"Sanity assertions failed: {', '.join(failed_assertions)}"
        return record


def _update_project_manifest_for_experiments(
    workspace: Path,
    *,
    results: Sequence[Mapping[str, Any]],
    all_ok: bool,
    total_api_calls: int,
    total_estimated_usd: float,
) -> None:
    manifest_path = workspace / "project.json"
    if not manifest_path.is_file():
        return
    manifest = schemas.load_project_manifest(manifest_path)
    script_hashes = {
        str(r["exp_id"]): str(r["script_sha256"]) for r in results if r.get("script_sha256")
    }
    artifact_hashes = {
        str(r["exp_id"]): str(r["artifact_sha256"]) for r in results if r.get("artifact_sha256")
    }
    input_hash = (
        schemas.canonical_sha256({"schema": "experiments_inputs_v1", "scripts": script_hashes})
        if script_hashes
        else None
    )
    output_hash = (
        schemas.canonical_sha256({"schema": "experiments_bundle_v1", "artifacts": artifact_hashes})
        if all_ok and artifact_hashes
        else None
    )
    errors = [
        f"{r['exp_id']}: {r['error']}"
        for r in results
        if r.get("status") not in ("executed", "cached") and r.get("error")
    ]
    now = datetime.now(UTC)
    manifest.stages.experiments = schemas.StageRecord(
        status="done" if all_ok else "failed",
        input_hash=input_hash,
        output_hash=output_hash,
        artifact_path=EXPERIMENTS_REL_DIR.as_posix(),
        updated_at=now,
        error_message="; ".join(errors) if errors else None,
    )
    if total_api_calls > 0:
        manifest.telemetry.experiments_api_calls += total_api_calls
    if total_estimated_usd > 0.0:
        manifest.telemetry.experiments_estimated_usd = round(
            manifest.telemetry.experiments_estimated_usd + total_estimated_usd, 6
        )
        manifest.telemetry.estimated_api_cost_usd = round(
            manifest.telemetry.estimated_api_cost_usd + total_estimated_usd, 6
        )
    manifest.updated_at = now
    schemas.save_project_manifest(manifest, manifest_path)


def run_workspace_experiments(
    *,
    workspace: str | Path,
    experiments: str | Sequence[str] = "all",
    timeout_s: float = DEFAULT_TIMEOUT_S,
    max_budget_usd: float = DEFAULT_MAX_BUDGET_USD,
    seed: int = DEFAULT_SEED,
    params_override: Mapping[str, Any] | None = None,
    force: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Run all selected Stage 2b workspace experiments with cumulative budget tracking."""
    ws = Path(workspace).resolve()
    discovered = discover_experiment_scripts(ws, experiments)
    if not discovered:
        return {
            "ok": True,
            "workspace": str(ws),
            "dry_run": dry_run,
            "experiments": [],
            "total_api_calls": 0,
            "total_estimated_usd": 0.0,
            "experiments_bundle_sha256": None,
        }

    results: list[dict[str, Any]] = []
    cumulative_usd = 0.0
    total_api_calls = 0

    for exp_id, script_path in discovered:
        remaining = max(0.0, max_budget_usd - cumulative_usd)
        res = run_single_experiment(
            workspace=ws,
            exp_id=exp_id,
            script_path=script_path,
            timeout_s=timeout_s,
            max_budget_usd=remaining,
            seed=seed,
            params_override=params_override,
            force=force,
            dry_run=dry_run,
        )
        results.append(res)
        cumulative_usd = round(cumulative_usd + float(res.get("estimated_usd", 0.0)), 6)
        total_api_calls += int(res.get("api_calls", 0))

    ok_statuses = {"dry_run_ok", "cached"} if dry_run else {"executed", "cached"}
    all_ok = all(r["status"] in ok_statuses for r in results)

    bundle_sha: str | None = None
    if not dry_run and all_ok:
        bundle_map = {
            str(r["exp_id"]): str(r["artifact_sha256"]) for r in results if r.get("artifact_sha256")
        }
        if bundle_map:
            bundle_sha = schemas.canonical_sha256(
                {"schema": "experiments_bundle_v1", "artifacts": bundle_map}
            )

    if not dry_run:
        _update_project_manifest_for_experiments(
            ws,
            results=results,
            all_ok=all_ok,
            total_api_calls=total_api_calls,
            total_estimated_usd=cumulative_usd,
        )

    return {
        "ok": all_ok,
        "workspace": str(ws),
        "dry_run": dry_run,
        "experiments": results,
        "total_api_calls": total_api_calls,
        "total_estimated_usd": cumulative_usd,
        "experiments_bundle_sha256": bundle_sha,
    }


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def _parse_params_arg(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    candidate = Path(raw)
    if candidate.is_file():
        loaded = json.loads(candidate.read_text(encoding="utf-8"))
    else:
        loaded = json.loads(raw)
    if not isinstance(loaded, dict):
        raise TypeError("--params must be a JSON object or path to a JSON object file")
    return loaded


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_experiments.py",
        description="Stage 2b Computed-Truth Lab runner (isolated subprocess + SHA-256 artifacts).",
    )
    parser.add_argument(
        "--workspace",
        type=Path,
        help="Path to the chapter workspace directory (containing 02_pedagogy/experiments/).",
    )
    parser.add_argument(
        "--experiments",
        default="all",
        help="Comma-separated experiment IDs or 'all' (default: all).",
    )
    parser.add_argument(
        "--timeout-s",
        type=float,
        default=DEFAULT_TIMEOUT_S,
        help=f"Per-experiment timeout in seconds (default: {DEFAULT_TIMEOUT_S}, max: {MAX_TIMEOUT_S}).",
    )
    parser.add_argument(
        "--max-budget-usd",
        "--max-cost-usd",
        dest="max_budget_usd",
        type=float,
        default=DEFAULT_MAX_BUDGET_USD,
        help=f"Maximum cumulative USD budget across run (default: {DEFAULT_MAX_BUDGET_USD}).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help=f"Deterministic RNG seed (defaults to CTL_EXP_SEED env or {DEFAULT_SEED}).",
    )
    parser.add_argument(
        "--params",
        default=None,
        help="Optional JSON object string or file path overriding experiment parameters.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Bypass script_sha256 cache hits and force re-execution.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="AST-validate scripts and report cache/cost plan without executing.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON summary report on stdout.",
    )

    # Internal subprocess worker flags (not part of user CLI contract)
    parser.add_argument("--_worker-exec", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--_worker-exp-id", default="", help=argparse.SUPPRESS)
    parser.add_argument("--_worker-script", type=Path, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--_worker-workspace", type=Path, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--_worker-seed", type=int, default=DEFAULT_SEED, help=argparse.SUPPRESS)
    parser.add_argument(
        "--_worker-max-budget-usd",
        type=float,
        default=DEFAULT_MAX_BUDGET_USD,
        help=argparse.SUPPRESS,
    )
    parser.add_argument("--_worker-params-json", default="{}", help=argparse.SUPPRESS)
    parser.add_argument("--_worker-out", type=Path, default=None, help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    if args._worker_exec:
        if (
            args._worker_script is None
            or args._worker_workspace is None
            or args._worker_out is None
        ):
            print("Internal worker invocation missing required arguments.", file=sys.stderr)
            return _WORKER_EXIT_ERROR
        params = json.loads(args._worker_params_json or "{}")
        return _worker_execute_script(
            exp_id=args._worker_exp_id,
            script_path=args._worker_script,
            workspace=args._worker_workspace,
            seed=args._worker_seed,
            parameters=params if isinstance(params, dict) else {},
            max_budget_usd=args._worker_max_budget_usd,
            out_json_path=args._worker_out,
        )

    if args.workspace is None:
        parser.error("--workspace is required")

    env_seed = os.environ.get("CTL_EXP_SEED")
    resolved_seed = (
        args.seed
        if args.seed is not None
        else (
            int(env_seed) if env_seed and env_seed.strip().lstrip("-").isdigit() else DEFAULT_SEED
        )
    )

    try:
        params_override = _parse_params_arg(args.params)
        summary = run_workspace_experiments(
            workspace=args.workspace,
            experiments=args.experiments,
            timeout_s=args.timeout_s,
            max_budget_usd=args.max_budget_usd,
            seed=resolved_seed,
            params_override=params_override,
            force=args.force,
            dry_run=args.dry_run,
        )
    except (
        ExperimentError,
        ExperimentIntegrityError,
        OSError,
        ValueError,
        TypeError,
        json.JSONDecodeError,
    ) as exc:
        err_msg = redact_secrets(str(exc))
        if args.as_json:
            print(json.dumps({"ok": False, "error": err_msg}, indent=2, ensure_ascii=False))
        else:
            print(f"ERROR: {err_msg}", file=sys.stderr)
        return 2

    if args.as_json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        for exp in summary["experiments"]:
            sha_short = (
                schemas.short_hash(exp["artifact_sha256"]) if exp.get("artifact_sha256") else "-"
            )
            print(
                f"[{exp['status'].upper():16s}] {exp['exp_id']} "
                f"sha={sha_short} cost=${exp.get('estimated_usd', 0.0):.4f} "
                f"wall={exp.get('wall_time_s', 0.0):.2f}s"
            )
            if exp.get("error"):
                print(f"    error: {exp['error']}", file=sys.stderr)

    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
