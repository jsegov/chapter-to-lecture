# Stage 2b Computed-Truth Lab & Dual-Consumer Data Contract (V5 Phase 2)

Load this reference during **Stage 2 (CP-1 Experiment Planning)**, **Stage 2b (`run_experiments.py` Execution)**, **Stage 4 (`WebScene` `data_ref` Asset Binding)**, and **Stage 5 (Manim `LectureScene.load_experiment()` & `CTL021` Compliance)**. Every CLI flag, Python symbol, JSON field, and linter code below is locked 1:1 to `scripts/run_experiments.py`, `scripts/schemas.py`, `scripts/lecture_kit.py`, `scripts/render_assets.py`, `scripts/render_scene.py`, `scripts/lint_storyboard.py`, `scripts/lint_scene.py`, and `templates/web_scenes/{eval_harness_replay,sim_playground_canvas}.html`.

---

## 1. Stage 2b Pipeline Placement & 5-Gate Demo-vs-Illustration Rubric

Following the simulation-first principle (*never script empirical numbers before executing the code*), Stage 2b inserts strictly **after HITL CP-1 outline approval and before `02_pedagogy/director_storyboard.json` compilation** — adding **zero extra manual HITL stops** during normal execution:

1. **During Stage 2 CP-1 (`lesson_outline.md`):** Score every candidate Tier-1 pillar against the **5-Gate Demo-vs-Illustration Rubric**:
   - **Gate 1 — Counterintuitive / Refutation (Muller Principle):** Does viewer intuition predict `X` while live execution reveals `Y` (e.g., `80%` raw agreement hiding `κ = 0.43`, or `κ = 0.89` collusion hiding `58.3%` precision / `38.5%` FPR)?
   - **Gate 2 — Empirical / Emergent Behavior:** Does the phenomenon only appear at runtime across noise, real inputs, or iterations?
   - **Gate 3 — Skeptical Practitioner Payoff:** Would engineers dismiss a hand-picked textbook table as cherry-picked?
   - **Gate 4 — Parameter Sensitivity (Bret Victor Ladder of Abstraction):** Is the core insight how output responds when a parameter sweeps (`p`, `T`, `η`, `τ`)?
   - **Gate 5 — Tight Local Runtime & Spend Budget:** Executes locally in `<= 30s` (hard cap `180s`), costs `<= $0.15` (hard cap `$0.25`) or `$0.00` pure Python/NumPy, and renders a crisp visual signal readable in `<= 25s` of screen time.
2. **Runtime Mix Budget:** Target **`1–2` anchor empirical demos + `1–2` `$0` parameter-sweep simulations = `20–30%` of total lecture runtime**. Keep conceptual metaphors, formal derivations, and taxonomies in Manim / NB3 / D2. Exceeding **`35.0%`** triggers `lint_storyboard.py` `L16b` (`WARNING`; `ERROR` under `--strict`).
3. **Failure / Unexpected Discovery Rule:** Because Stage 2b runs before TTS or scene rendering, if a sanity assertion fails or an experiment reveals a subtler emergent effect than hypothesized (e.g., zero-persona monoculture collusion `κ = 0.79` with `23–46%` FPR), either refine the experimental protocol, teach the genuine emergent discovery honestly, or fall back to an analytical derivation. **NEVER fabricate or hand-edit frozen `ExperimentArtifact` JSON numbers** (enforced by `artifact_sha256`).

---

## 2. `run_experiments.py` CLI & `ExperimentContext` Authoring API

### 2.1 Canonical Invocation

Author `1–3` self-contained scripts under `<CHAPTER_DIR>/02_pedagogy/experiments/<exp_id>.py` (or `<CHAPTER_DIR>/02_pedagogy/experiments/scripts/<exp_id>.py`; filenames must match `^[a-z0-9][a-z0-9_-]{1,63}$`, skipping `_*.py`), then freeze artifacts:

```bash
UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \
  uv run --project "$PLUGIN_ROOT" python "$SCRIPTS/run_experiments.py" \
    --workspace "<CHAPTER_DIR>" \
    --experiments all \
    --max-cost-usd 0.25 \
    --timeout-s 60 \
    --seed 42 \
    --json
```

| CLI Flag | Default | Behavior |
|---|---|---|
| `--workspace <CHAPTER_DIR>` | *(required)* | Chapter workspace containing `02_pedagogy/experiments/`. |
| `--experiments <id1,id2\|all>` | `all` | Comma-separated experiment slugs, workspace-relative `.py` paths, or `all`. |
| `--max-cost-usd` / `--max-budget-usd` | `0.25` | Cumulative USD spend cap across the entire run; hard-aborts (`BudgetedGenaiClient`) if any call would exceed it. |
| `--timeout-s` | `60.0` (max `180.0`) | Per-experiment isolated subprocess wall-time ceiling. |
| `--seed` | `$CTL_EXP_SEED` or `42` | Deterministic RNG seed injected into `ctx.rng` (`np.random.default_rng`) and `ctx.py_rng` (`random.Random`). |
| `--params` | `None` | Optional JSON object string or `.json` file path overriding `ctx.parameters`. |
| `--dry-run` | `false` | AST-validates scripts (`def run_experiment`, zero `scipy`), inspects cache hits, and prints planned cost without executing API calls. |
| `--force` | `false` | Bypasses `script_sha256` cache hits and forces fresh execution. |
| `--json` | `false` | Emits machine-readable JSON summary on stdout (`exit 0` if `ok`, `exit 1` on assertion/execution failure, `exit 2` on config/portability error). |

### 2.2 Script Entrypoint & `ExperimentContext` API

Every workspace experiment script MUST define a top-level `def run_experiment(ctx: ExperimentContext) -> dict:` (plus optional literal `EXPERIMENT_META = {...}` / `ESTIMATED_COST_USD = 0.0` for `--dry-run` cost estimates):

```python
from __future__ import annotations
from typing import Any

EXPERIMENT_META = {"title": "Prevalence Skew Paradox Sweep", "domain": "statistics"}
ESTIMATED_COST_USD = 0.0


def run_experiment(ctx: Any) -> dict[str, Any]:
    """Return deterministic metrics, series, traces, and sanity assertions."""
    prevalences = [0.50, 0.70, 0.85, 0.95, 0.98]
    kappas = []
    for p in prevalences:
        po = 0.90
        pe = p * p + (1.0 - p) ** 2
        kappas.append(round((po - pe) / (1.0 - pe), 4))

    ctx.add_assertion("skew_drops_kappa", kappas[-1] < 0.0, "< 0.0", f"{kappas[-1]:.4f}")

    return {
        "title": "Prevalence Skew Paradox Sweep",
        "hypothesis": "High base-rate skew collapses Cohen's kappa even at fixed 90% raw agreement.",
        "domain": "statistics",
        "source_type": "deterministic_python_sim",
        "parameters": {"raw_agreement": 0.90, **ctx.parameters},
        "metrics": {"kappa_balanced": kappas[0], "kappa_skewed_98": kappas[-1]},
        "series": {"prevalence": prevalences, "kappa": kappas},
        "traces": [],
    }
```

**`ExperimentContext` Surface (`run_experiments.py`):**
- **Deterministic RNGs:** `ctx.seed`, `ctx.rng` (`np.random.default_rng(seed)`), `ctx.py_rng` (`random.Random(seed)`).
- **Assertions & Prompt Hashing:** `ctx.add_assertion(name, passed, expected, actual)` records structured `ExperimentAssertion` checks; `ctx.register_prompt(prompt_text)` contributes to canonical `prompts_sha256`.
- **Budgeted Gemini Client:** `ctx.get_genai_client(timeout_ms=60_000)` returns a `BudgetedGenaiClient` wrapping `.models`, `.interactions`, and `.decisions` — recording real Jan 1 2027 modality-split token spend via `gemini_qa.extract_usage_telemetry()`, enforcing `ctx.remaining_budget_usd` before/after every call, and redacting `$GEMINI_API_KEY` / Bearer tokens from every error and output string. Scripts with custom usage accounting may also call `ctx.check_budget(projected_usd)` and `ctx.record_api_call(...)`.
- **Strict JSON Normalization:** NumPy scalars/arrays and Pydantic models auto-serialize cleanly; `NaN` / `±Inf` floats are rejected at write time.

---

## 3. Frozen `ExperimentArtifact` SHA-256 Cache Invariant & DAG Hashes

Validated via `schemas.py validate experiment_artifact <path>` (`SCHEMA_REGISTRY["experiment_artifact"]`):

| Field | Type / Constraint | Purpose |
|---|---|---|
| `schema_version` | `"1.0"` | Locked artifact schema version. |
| `exp_id` | `SlugStr` | Unique slug matching `<exp_id>.py` and `<exp_id>.json`. |
| `title`, `hypothesis`, `domain` | `str` | Human-readable experiment framing. |
| `source_type` | `"deterministic_python_sim"` \| `"local_system_benchmark"` \| `"llm_as_system_under_test"` \| `"llm_simulated_raters"` | Governs epistemic honesty rules (`L16a`). |
| `epistemic_disclosure_required`, `disclosure_note` | `bool`, `str \| None` | Auto-set `True` when `source_type == "llm_simulated_raters"`. |
| `script_path`, `script_sha256`, `seed`, `prompts_sha256` | `str`, `Sha256Str`, `int \| None`, `Sha256Str \| None` | Provenance & cache key inputs. |
| `parameters`, `metrics`, `series`, `traces` | `dict` / `list[dict]` | Frozen deterministic payloads consumed by Manim and `WebScene`. |
| `sanity_assertions` | `list[ExperimentAssertion]` | `{name, passed, expected, actual}` — all MUST pass for `L16a` & cache hit. |
| `cost_ledger` | `ExperimentCostLedger` | `{api_calls, models_used, input_tokens, output_tokens, thinking_tokens, estimated_usd, wall_time_s}`. |
| `artifact_sha256` | `Sha256Str` | `schemas.compute_experiment_artifact_sha256(artifact)` over canonical content fields. |

**Cache Hit & DAG Invalidation Invariants:**
- **Zero-Cost Cache Hit:** If `02_pedagogy/experiments/<exp_id>.json` already exists, passes `ExperimentArtifact` + `artifact_sha256` validation, matches `script_sha256` + `parameters` + `seed`, and has all `sanity_assertions` passing, `run_experiments.py` skips execution at **`$0.00`** (use `--force` to rerun).
- **Manifest & Telemetry Updates:** `run_experiments.py` updates `project.json.stages.experiments` and `project.json.telemetry.{experiments_api_calls, experiments_estimated_usd}` atomically.
- **Additive Legacy-Safe DAG Hashing (`schemas.py`):**
  - Stage 2: `compute_storyboard_input_hash(..., experiments_bundle_sha256=...)`
  - Stage 4: `compute_asset_spec_hash(..., data_ref_sha256=...)` (composing alongside `tokens_sha256` and `vendor_sha256`)
  - Stage 5: `compute_render_input_hash(..., experiment_refs_sha256=...)` (via per-scene `experiment_refs.json`)
  - Every new hash key is omitted when `None`, preserving 100% bit-identical V1–V4 and Phase 1 digests for chapters without Stage 2b experiments.

---

## 4. Portable 9-Domain Local Pattern Catalog (Zero `scipy`, Zero Host `gcc`)

Every Stage 2b experiment MUST run strictly inside the locked **12-dependency `uv` venv** (`Python 3.12`, `numpy`, stdlib `sqlite3`/`ast`/`dis`/`math`/`statistics`/`json`/`hashlib`, `pydantic`, `google-genai`, `matplotlib`, `pillow`) across Ubuntu, macOS, and Windows:
- **Hard Portability Ban:** **NEVER import `scipy`** (`validate_experiment_script()` rejects it with `ExperimentPortabilityError`) and **NEVER assume host `gcc`/`clang`/`rust`/`latex`** exist (probe optional host tools via `shutil.which` ONLY with a pure-Python fallback).

| # | Domain | `source_type` | Portable Local Pattern (Locked 12-Dep Stack) | Typical Spend / Time |
|---|---|---|---|---|
| 1 | **AI / LLM Evals** | `llm_as_system_under_test` or `llm_simulated_raters` | Multi-model / persona rubric grading via `ctx.get_genai_client()` -> exact confusion matrix, Cohen's `κ`, precision/FPR, and disagreement quotes (`traces[]`). | `$0.05–$0.18` / `10–30s` |
| 2 | **Deep Learning** | `deterministic_python_sim` | Tiny pure-NumPy 2-layer MLP / logistic regression / attention weights with explicit analytical gradients & loss-landscape trajectories across learning rates `η`. | `$0.00` / `< 2s` |
| 3 | **Algorithms** | `deterministic_python_sim` | Dijkstra / A* frontier expansion, Bloom filter false-positive sweeps vs hash count `k`, or DP table step traces serialized into `traces[]` & `series`. | `$0.00` / `< 1s` |
| 4 | **Databases** | `local_system_benchmark` | 100k-row in-memory stdlib `sqlite3` table comparing `EXPLAIN QUERY PLAN` and median `time.perf_counter()` ms before vs after B-tree composite index. | `$0.00` / `1–3s` |
| 5 | **Systems / Compilers** | `local_system_benchmark` | Stdlib `ast.parse()` + `dis.get_instructions()` bytecode inspection alongside NumPy row-major (`C`) vs column-major (`F`) cache-stride latency ratios. | `$0.00` / `< 2s` |
| 6 | **Security** | `local_system_benchmark` | Safe local in-memory `sqlite3` query comparison showing naive string-concatenated SQLi leakage vs `?` parameterized query isolation (zero live targets). | `$0.00` / `< 1s` |
| 7 | **Statistics** | `deterministic_python_sim` | 10k-trial `ctx.rng` NumPy Monte Carlo simulations: p-hacking optional-stopping inflation, bootstrap confidence intervals, or Skew Paradox `κ(p)` sweeps. | `$0.00` / `< 2s` |
| 8 | **Networking** | `deterministic_python_sim` | Pure-Python discrete-event simulator for TCP AIMD congestion window sawtooth (`cwnd`, `ssthresh`) or Raft leader-election split-brain partitions. | `$0.00` / `< 2s` |
| 9 | **Physics / Finance** | `deterministic_python_sim` | Vectorized NumPy RK4 integration (Lorenz attractor sensitivity / double pendulum) or 5,000-path Geometric Brownian Motion option payoff distributions. | `$0.00` / `< 2s` |

---

## 5. Dual-Channel Consumers (ManimCE + `WebScene`)

Frozen Stage 2b JSONs drive **both** rendering engines at **`$0.00`** on every visual re-render:

### 5.1 ManimCE Consumer — `LectureScene.load_experiment(exp_id)`

```python
exp = self.load_experiment("ch4_kappa_sweep")
prevalences = exp["series"]["prevalence"]
kappas = exp["series"]["kappa"]
```

- Implemented on `LectureScene` in `scripts/lecture_kit.py`: resolves `<workspace>/02_pedagogy/experiments/<exp_id>.json`, validates `ExperimentArtifact` schema & `artifact_sha256` via `run_experiments.load_and_verify_experiment()` (raising `ValueError` / `ExperimentIntegrityError` on missing or tampered files), and records `(exp_id, artifact_sha256)` in `self._loaded_experiments`.
- On `tear_down()`, writes `04_scenes/<scene_id>/experiment_refs.json` (`ExperimentRefsManifest`), which `render_scene.py` unlinks before each render and hashes into Node `N4` (`experiment_refs_sha256`). Re-running an experiment automatically invalidates ONLY the scenes that consumed it!

### 5.2 `WebScene` / `html_motion` Consumer — `data_ref` -> `window.__ctlData` & `window.__ctlAnchors`

- Declare `"data_ref": "02_pedagogy/experiments/<exp_id>.json"` (or shorthand `"<exp_id>"`) and optional `"anchor_map": {"event_key": "beat_id:anchor_id"}` on `scene.web_scene_spec` or `AssetSpec.spec`.
- `render_assets.py` validates `artifact_sha256`, hashes the payload into `data_ref_sha256`, resolves `anchor_map` against Stage 3 `03_audio/<scene_id>_audio_manifest.json` into clip-relative seconds, and injects frozen `window.__ctlData` and `window.__ctlAnchors` via Seam B — keeping `director_storyboard.json` lean instead of embedding 100 KB trace arrays.
- **Data-Bound Display Rule:** Templates MUST format every displayed metric directly from `window.__ctlData` (`toFixed` / round-half-to-even) and read operational gauge bands from `spec.scale_bands` (e.g., `0.50` Draft / `0.60` Judge Floor / `0.70+` High Stakes / `0.80` Alpha Bar) — **never** hardcoded domain constants!

### 5.3 Phase 2 Replay Archetypes & Dual-Mode `window.__ctlWidget` Contract

Both Phase 2 data templates extend `_base_web_scene.html`, run offline over `https://ctl.local/**`, obey DOM Gate C (`<= 925px` caption safe, `>= 24px`/`17px` typography, `p99.9 diff <= 2`), support `[data-aspect="portrait"]` responsive reflow, and export the **Seam B Dual-Mode Widget Contract** (`window.__ctlWidget`):

| Template (`templates/web_scenes/`) | Purpose & `window.__ctlData` Fields | `window.__ctlWidget` Dual-Mode Export |
|---|---|---|
| `eval_harness_replay.html` | Rolling 3-row trace log (guaranteed above `925px` caption safe), live incrementing 2×2 confusion matrix, data-bound `scale_bands` operational gauge, and quote-clash spotlight panel (`traces[]`, `metrics`, `scale_bands`, `hypothesis`). | `ctl.registerWidget({ id, renderState(containerEl, state, tokens), setTime(t, data, anchors), mountInteractive(containerEl, opts) })` with interactive trace scrubber & status filter buttons when `window.__ctlMode === "interactive"`. |
| `sim_playground_canvas.html` | Bret Victor Ladder-of-Abstraction deterministic `<canvas>`/`SVG` sweep simulator (`series`, `metrics`, `parameters`, KaTeX formula card) showing real-time parameter-to-metric dynamics. | Same `window.__ctlWidget` contract with interactive parameter range slider so Phase 3 `export_explorable.py` & `compile_shorts.py` mount the exact widget at `$0`. |

---

## 6. Epistemic Honesty & Determinism Guardrails (`L16a–d` & `CTL021`)

### 6.1 Storyboard Linter Rule `L16` (`lint_storyboard.py`)

| Sub-Rule | Severity | Exact Enforcement in `lint_storyboard.py` |
|---|---|---|
| **`L16a`** | `ERROR` | (1) Every `experiment_ref` / `data_ref` MUST resolve to an existing valid `ExperimentArtifact` with matching `artifact_sha256` and 100% passing `sanity_assertions`. (2) Whenever `source_type == "llm_simulated_raters"` or `epistemic_disclosure_required == True`, scene narration MUST contain transparent disclosure tokens (`simulated`, `synthetic`, `models`, `multi-model`, `LLM raters`, etc.) and MUST NOT contain deceptive human-annotator claims (`three human engineers graded`, `scored by real humans`, etc.). *Best practice:* explicitly mention real-world human fatigue (`~0.80–0.90` ceiling vs synthetic `1.00`) and same-family monoculture collusion (`κ = 0.79`, `FPR 23–46%`) whenever simulated raters hit `1.00`. |
| **`L16b`** | `WARNING` (`ERROR` w/ `--strict`) | Total duration of Computed-Truth demo beats MUST NOT exceed **`35.0%`** of total planned lecture runtime (keep empirical demos in the **`20–30%`** sweet spot). |
| **`L16c`** | `ERROR` | No orphaned `scene.experiment_ref`: every declared scene-level `experiment_ref` MUST be bound by at least one beat `visual_track.experiment_ref`, scene asset `data_ref`, or `WebScene` template/spec. |
| **`L16d`** | `ERROR` | Any `omni_video` asset declaring `strip_audio: false` MUST have **`0.0s` overlap** with spoken narration (allowed ONLY on silent cold-open/stinger beats or pure silent `speech_end` holds; also enforced at runtime by `LectureScene.mount_video_slot()` and `assemble.py`). |

### 6.2 Scene AST Read-Only Determinism Guard `CTL021` (`lint_scene.py`)

Executed automatically by the 100%-stdlib `PostToolUse` hook on every edit to `04_scenes/<scene_id>/scene.py`:
- **Bans live network/API execution in `scene.py`:** Blocks `google.genai`, `requests`, `httpx`, `urllib`, `socket`, `aiohttp`, `subprocess.*`, and file writes (`write_text`, `write_bytes`, `open(..., "w"/"a")`). Move live compute into Stage 2b (`run_experiments.py`).
- **Bans raw reads of `experiments/*.json`:** Forces `self.load_experiment(exp_id)` instead of raw `open()` / `Path.read_text()` so `artifact_sha256` verification and `experiment_refs.json` DAG tracking are never bypassed.
- **Bans unseeded RNG:** Rejects `random.*`, `np.random.rand*`, and bare `np.random.default_rng()` without a constant integer seed (pass `np.random.default_rng(42)` or freeze stochastic data in Stage 2b).
- **Enforces isometric depth warp ceiling:** Flags any `depth_parallax_px` assignment or kwarg with **`abs(depth_parallax_px) > 6`** (see [`story_world_and_genmedia.md`](./story_world_and_genmedia.md) §6).
