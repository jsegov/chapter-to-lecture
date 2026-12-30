"""100% stdlib AST linter for ManimCE v0.22.1 scenes (`CTL001`–`CTL012`).

Dual-mode tool with zero third-party dependencies (runs via ``uv run --no-project``):
  1. Antigravity ``PostToolUse`` hook mode (``--hook``):
     Reads camelCase protojson from stdin, triggers ONLY on
     ``(^|/)04_scenes/[^/]+/scene\\.py$`` resolved against stdin ``cwd``,
     emits ``{}`` when ``error_count == 0`` (warnings never overwrite tool results),
     and emits single-key ``{"overwriteResult": "..."}`` when ``error_count >= 1``
     (always failing open with exit code ``0``).
  2. Standalone CLI mode:
     ``python lint_scene.py <scene.py> [--audio-manifest <manifest.json>]
     [--math-engine typst|latex] [--json]``
     Exit codes: ``0`` (no errors), ``1`` (>=1 error), ``2`` (SyntaxError / unreadable).
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import os
import re
import sys
import tokenize
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Rule Tables & Constants
# ---------------------------------------------------------------------------

SCENE_PATH_RE = re.compile(r"(^|/)04_scenes/([^/]+)/scene\.py$")

BANNED_IMPORTS_CTL001 = frozenset(
    {
        "manimlib",
        "manim_voiceover",
        "manim_ml",
        "manim_physics",
        "manim_dsa",
    }
)

BANNED_NAMES_CTL001 = frozenset(
    {
        "ShowCreation",
        "TexMobject",
        "TextMobject",
        "TexText",
        "OldTex",
        "GraphScene",
        "FadeInFrom",
        "FadeInFromDown",
        "FadeInFromLarge",
        "FadeInFromPoint",
        "FadeInFromEdge",
        "FadeOutAndShift",
        "TransformMatchingParts",
        "TransformMatchingStrings",
        "TeacherStudentsScene",
        "PiCreature",
        "Mortimer",
        "Randolph",
        "FRAME_WIDTH",
        "FRAME_HEIGHT",
    }
)

# 10 hidden TeX categories (CTL002)
TEX_DIRECT_CLASSES = frozenset({"MathTex", "Tex", "SingleStringMathTex", "SingleStringTex"})
TEX_DECIMAL_CLASSES = frozenset({"DecimalNumber", "Integer"})
TEX_NUMBERLINE_CLASSES = frozenset({"NumberLine"})
TEX_AXES_CLASSES = frozenset({"Axes", "ThreeDAxes", "NumberPlane", "ComplexPlane", "PolarPlane"})
TEX_VARIABLE_CLASSES = frozenset({"Variable"})
TEX_MATRIX_CLASSES = frozenset({"Matrix", "DecimalMatrix", "IntegerMatrix", "MobjectMatrix"})
TEX_BRACE_CLASSES = frozenset({"BraceLabel", "BraceText"})
BRACE_BASE_CLASSES = frozenset({"Brace", "BraceBetweenPoints", "ArcBrace"})
TEX_PROB_TABLE_CLASSES = frozenset({"BarChart", "SampleSpace", "DecimalTable", "IntegerTable"})
TEX_MISC_CLASSES = frozenset(
    {"Title", "BulletedList", "Label", "LabeledDot", "LabeledLine", "LabeledArrow"}
)
TEX_GRAPH_CLASSES = frozenset({"Graph", "DiGraph"})
TEX_MORPH_CLASSES = frozenset({"TransformMatchingTex"})

SAFE_TEXT_CONSTRUCTORS = frozenset({"Text", "ProseText", "MonoText", "_CMUText"})

MATH_STRING_FUNCS = frozenset(
    {"Formula", "MathTypst", "MathTex", "Tex", "SingleStringMathTex", "SingleStringTex"}
)
TYPST_INK_FUNCS = frozenset({"Typst", "SafeTypstProse", "Formula", "MathTypst"})
IMAGE_CONSTRUCTORS = frozenset({"ImageMobject", "AnchorOverlayCard", "ImageMobjectFromCamera"})

BANNED_UNSAFE_IMPORTS = frozenset(
    {
        "subprocess",
        "urllib",
        "urllib3",
        "requests",
        "httpx",
        "aiohttp",
        "http",
        "socket",
        "ftplib",
        "shutil",
        "ctypes",
        "pty",
        "webbrowser",
        "pickle",
        "marshal",
    }
)

BANNED_OS_CALLS = frozenset(
    {
        "system",
        "popen",
        "remove",
        "unlink",
        "rmdir",
        "execl",
        "execle",
        "execlp",
        "execlpe",
        "execv",
        "execve",
        "execvp",
        "execvpe",
        "spawnl",
        "spawnle",
        "spawnlp",
        "spawnlpe",
        "spawnv",
        "spawnve",
        "spawnvp",
        "spawnvpe",
    }
)

BANNED_BUILTIN_CALLS = frozenset({"eval", "exec", "__import__"})
BANNED_PATH_MUTATION_METHODS = frozenset({"write_text", "write_bytes", "unlink", "rmdir"})

PURE_BLACK_RE = re.compile(
    r"""(fill\s*:\s*black\b|rgb\(\s*["']#000(?:000)?["']\s*\))""",
    re.IGNORECASE,
)
PURE_BLACK_STRINGS = frozenset({"#000000", "#000", "black"})
PURE_BLACK_NAMES = frozenset({"BLACK", "CANVAS_BG"})
CONTROL_CHARS = frozenset({"\t", "\f", "\b", "\a", "\r"})

FRAGILE_PRIMITIVES = frozenset({"MarkupText", "Code", "Table"})
RAW_SCENE_BASES = frozenset({"Scene", "MovingCameraScene", "ZoomedScene"})

CUE_SINGLE_METHODS = frozenset({"wait_until", "remaining_until"})
BEAT_METHODS = frozenset({"begin_beat", "finish_beat"})
ANCHOR_METHODS = frozenset({"anchor_rect", "spotlight", "arrow_to", "camera_zoom_to"})

HOOK_PATH_KEYS = ("TargetFile", "Path", "file_path", "path")


# ---------------------------------------------------------------------------
# Diagnostic Data Structures
# ---------------------------------------------------------------------------


@dataclass
class LintDiagnostic:
    rule_id: str
    severity: str  # "ERROR" | "WARNING"
    line: int
    col: int
    message: str
    hint: str

    def format_line(self) -> str:
        return f"- L{self.line} [{self.rule_id}] {self.message} -> {self.hint}"


@dataclass
class LintReport:
    path: str
    math_engine: str
    diagnostics: list[LintDiagnostic] = field(default_factory=list)
    syntax_error: str | None = None

    @property
    def error_count(self) -> int:
        return sum(1 for d in self.diagnostics if d.severity == "ERROR") + (
            1 if self.syntax_error else 0
        )

    @property
    def warning_count(self) -> int:
        return sum(1 for d in self.diagnostics if d.severity == "WARNING")

    @property
    def passed(self) -> bool:
        return self.error_count == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "math_engine": self.math_engine,
            "passed": self.passed,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "syntax_error": self.syntax_error,
            "diagnostics": [asdict(d) for d in self.diagnostics],
        }


# ---------------------------------------------------------------------------
# AST & Token Inspection Helpers
# ---------------------------------------------------------------------------


def _dotted_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _dotted_name(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    return None


def _short_call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _get_kwarg(call: ast.Call, name: str) -> ast.AST | None:
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    return None


def _is_safe_text_ctor(node: ast.AST | None) -> bool:
    if node is None:
        return False
    name = _short_call_name(node)
    return name in SAFE_TEXT_CONSTRUCTORS


def _dict_has_safe_label_ctor(node: ast.AST | None) -> bool:
    if not isinstance(node, ast.Dict):
        return False
    for k, v in zip(node.keys, node.values, strict=False):
        if isinstance(k, ast.Constant) and k.value == "label_constructor":
            return _is_safe_text_ctor(v)
    return False


def _dict_has_key(node: ast.AST | None, key: str) -> bool:
    if not isinstance(node, ast.Dict):
        return False
    return any(isinstance(k, ast.Constant) and k.value == key for k in node.keys)


def _is_pure_black_expr(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value.strip().lower() in PURE_BLACK_STRINGS
    if isinstance(node, ast.Name):
        return node.id in PURE_BLACK_NAMES
    if isinstance(node, ast.Attribute):
        return node.attr in PURE_BLACK_NAMES
    if isinstance(node, ast.Subscript):
        sl = node.slice
        if isinstance(sl, ast.Constant) and isinstance(sl.value, str):
            return sl.value.upper() == "BLACK"
    return False


def _is_lanczos_expr(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        if isinstance(node.value, str) and node.value.strip().lower() in ("lanczos", "antialias"):
            return True
        if isinstance(node.value, int) and not isinstance(node.value, bool) and node.value == 1:
            return True
    if isinstance(node, ast.Name):
        return node.id.upper() in ("LANCZOS", "ANTIALIAS")
    if isinstance(node, ast.Attribute):
        return node.attr.upper() in ("LANCZOS", "ANTIALIAS")
    if isinstance(node, ast.Subscript):
        sl = node.slice
        if isinstance(sl, ast.Constant) and isinstance(sl.value, str):
            return sl.value.strip().lower() in ("lanczos", "antialias")
    return False


def _extract_string_tokens(source: str) -> list[tokenize.TokenInfo]:
    tokens: list[tokenize.TokenInfo] = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type == tokenize.STRING:
                tokens.append(tok)
    except tokenize.TokenError:
        pass
    return tokens


def _tokens_for_node(
    node: ast.AST,
    string_tokens: list[tokenize.TokenInfo],
) -> list[tokenize.TokenInfo]:
    start = (getattr(node, "lineno", 0), getattr(node, "col_offset", 0))
    end = (getattr(node, "end_lineno", start[0]), getattr(node, "end_col_offset", start[1]))
    matched: list[tokenize.TokenInfo] = []
    for tok in string_tokens:
        if tok.start >= start and tok.end <= end:
            matched.append(tok)
    return matched


def _token_is_raw(token_text: str) -> bool:
    idx = 0
    while idx < len(token_text) and token_text[idx] not in ("'", '"'):
        idx += 1
    prefix = token_text[:idx].lower()
    return "r" in prefix


def _check_non_raw_latex_node(
    node: ast.AST,
    string_tokens: list[tokenize.TokenInfo],
) -> tuple[bool, str]:
    """Return ``(is_violation, detail)`` for CTL003."""
    if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
        return False, ""
    val = node.value
    toks = _tokens_for_node(node, string_tokens)
    for tok in toks:
        is_raw = _token_is_raw(tok.string)
        if not is_raw:
            if any(ch in val for ch in CONTROL_CHARS):
                return True, "contains decoded control character from unescaped backslash"
            if "\\" in tok.string:
                return True, "contains backslash in non-raw string literal"
            if "\n" in val and "\\n" in tok.string:
                return True, "contains unescaped \\n sequence in non-raw math string"
    if not toks and any(ch in val for ch in CONTROL_CHARS):
        return True, "contains decoded control character in math string"
    return False, ""


def _resolve_scene_context(
    scene_path: Path | None,
    audio_manifest_path: Path | None,
) -> tuple[dict[str, Any] | None, dict[str, dict[str, set[str]]] | None]:
    """Load optional audio manifest (CTL009) and asset index + anchors (CTL012)."""
    manifest_data: dict[str, Any] | None = None
    assets_data: dict[str, dict[str, set[str]]] | None = None

    resolved_manifest = audio_manifest_path
    if resolved_manifest is None and scene_path is not None:
        norm = scene_path.as_posix()
        match = SCENE_PATH_RE.search(norm)
        if match:
            scene_id = match.group(2)
            candidate = (
                scene_path.resolve().parents[2] / "03_audio" / f"{scene_id}_audio_manifest.json"
            )
            if candidate.is_file():
                resolved_manifest = candidate

    if resolved_manifest is not None and resolved_manifest.is_file():
        try:
            manifest_data = json.loads(resolved_manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            manifest_data = None

    if scene_path is not None:
        assets_dir = scene_path.resolve().parent / "assets"
        index_path = assets_dir / "asset_index.json"
        if index_path.is_file():
            try:
                raw_index = json.loads(index_path.read_text(encoding="utf-8"))
                assets_data = _load_assets_from_index(assets_dir, raw_index)
            except (OSError, json.JSONDecodeError):
                assets_data = None

    return manifest_data, assets_data


def _load_assets_from_index(
    assets_dir: Path,
    raw_index: dict[str, Any],
) -> dict[str, dict[str, set[str]]]:
    """Parse ``asset_index.json`` and each referenced ``*.anchors.json``."""
    result: dict[str, dict[str, set[str]]] = {}
    entries = raw_index.get("assets", {})
    items: list[tuple[str, dict[str, Any]]] = []
    if isinstance(entries, dict):
        items = [(k, v) for k, v in entries.items() if isinstance(v, dict)]
    elif isinstance(entries, list):
        for entry in entries:
            if isinstance(entry, dict) and isinstance(entry.get("asset_id"), str):
                items.append((entry["asset_id"], entry))

    for asset_id, meta in items:
        anchors_keys: set[str] = set()
        routes_keys: set[str] = set()
        candidates: list[Path] = []
        raw_anchors_path = meta.get("anchors_path")
        if isinstance(raw_anchors_path, str):
            p = Path(raw_anchors_path)
            if p.is_absolute():
                candidates.append(p)
            else:
                candidates.append(assets_dir / p.name)
                candidates.append(assets_dir.parents[2] / p)
        candidates.append(assets_dir / f"{asset_id}.anchors.json")
        for cand in candidates:
            if cand.is_file():
                try:
                    adata = json.loads(cand.read_text(encoding="utf-8"))
                    if isinstance(adata.get("anchors"), dict):
                        anchors_keys = set(adata["anchors"].keys())
                    if isinstance(adata.get("routes"), dict):
                        routes_keys = set(adata["routes"].keys())
                except (OSError, json.JSONDecodeError):
                    pass
                break
        result[asset_id] = {"anchors": anchors_keys, "routes": routes_keys}
    return result


# ---------------------------------------------------------------------------
# AST Linter Visitor
# ---------------------------------------------------------------------------


class _SceneLinter(ast.NodeVisitor):
    def __init__(
        self,
        source: str,
        *,
        math_engine: str,
        manifest_data: dict[str, Any] | None,
        assets_data: dict[str, dict[str, set[str]]] | None,
    ) -> None:
        self.source = source
        self.math_engine = math_engine
        self.string_tokens = _extract_string_tokens(source)
        self.diagnostics: list[LintDiagnostic] = []

        # Tracked bindings per scope (flat best-effort for scene choreography)
        self.image_vars: set[str] = set()
        self.vgroup_vars: set[str] = set()
        self.brace_vars: set[str] = set()
        self.card_asset_map: dict[str, str] = {}

        # Audio manifest context (CTL009)
        self.manifest_beats: set[str] | None = None
        self.manifest_cues: set[str] | None = None
        self.referenced_cues: set[str] = set()
        if isinstance(manifest_data, dict) and isinstance(manifest_data.get("beats"), list):
            self.manifest_beats = set()
            self.manifest_cues = set()
            for beat in manifest_data["beats"]:
                if isinstance(beat, dict):
                    bid = beat.get("beat_id")
                    if isinstance(bid, str):
                        self.manifest_beats.add(bid)
                    cues = beat.get("cues")
                    if isinstance(cues, dict):
                        self.manifest_cues.update(k for k in cues if isinstance(k, str))

        # Asset index context (CTL012)
        self.assets_data = assets_data

    def _add(
        self,
        rule_id: str,
        severity: str,
        node: ast.AST,
        message: str,
        hint: str,
    ) -> None:
        self.diagnostics.append(
            LintDiagnostic(
                rule_id=rule_id,
                severity=severity,
                line=getattr(node, "lineno", 1),
                col=getattr(node, "col_offset", 0),
                message=message,
                hint=hint,
            )
        )

    def _binding_key(self, node: ast.AST) -> str | None:
        if isinstance(node, ast.Name):
            return node.id
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "self"
        ):
            return f"self.{node.attr}"
        return None

    def _is_image_expr(self, node: ast.AST) -> bool:
        if isinstance(node, ast.Starred):
            return self._is_image_expr(node.value)
        key = self._binding_key(node)
        if key is not None and key in self.image_vars:
            return True
        if isinstance(node, ast.Call):
            fname = _short_call_name(node.func)
            if fname in IMAGE_CONSTRUCTORS or fname == "load_card":
                return True
        return False

    def _is_brace_expr(self, node: ast.AST) -> bool:
        key = self._binding_key(node)
        if key is not None and key in self.brace_vars:
            return True
        if isinstance(node, ast.Call):
            return _short_call_name(node.func) in BRACE_BASE_CLASSES
        return False

    def _resolve_card_asset_id(self, node: ast.AST) -> str | None:
        key = self._binding_key(node)
        if key is not None and key in self.card_asset_map:
            return self.card_asset_map[key]
        if isinstance(node, ast.Call) and _short_call_name(node.func) == "load_card":
            arg0 = node.args[0] if node.args else _get_kwarg(node, "asset_id")
            if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                return arg0.value
        return None

    # ---- Imports (CTL001, CTL007, CTL008) ---------------------------------

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            mod = alias.name
            top = mod.split(".")[0]
            if top in BANNED_IMPORTS_CTL001:
                self._add(
                    "CTL001",
                    "ERROR",
                    node,
                    f"Banned ManimGL/plugin import `{mod}`",
                    "Use ManimCE v0.22.1 (`from manim import ...`) and `lecture_kit` helpers.",
                )
            if mod == "manim.camera" or mod.startswith("manim.camera."):
                self._add(
                    "CTL007",
                    "ERROR",
                    node,
                    f"Internal camera import `{mod}` breaks v0.30.0 forward compatibility",
                    "Use `LectureScene` (`MovingCameraScene`) and `self.camera.frame`.",
                )
            if top in BANNED_UNSAFE_IMPORTS:
                self._add(
                    "CTL008",
                    "ERROR",
                    node,
                    f"Unsafe import `{mod}` forbidden inside scene scripts",
                    "Keep `scene.py` pure visual choreography; external I/O belongs in plugin scripts.",
                )
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        mod = node.module or ""
        top = mod.split(".")[0]
        if top in BANNED_IMPORTS_CTL001:
            self._add(
                "CTL001",
                "ERROR",
                node,
                f"Banned ManimGL/plugin import from `{mod}`",
                "Use ManimCE v0.22.1 (`from manim import ...`) and `lecture_kit` helpers.",
            )
        if mod == "manim.camera" or mod.startswith("manim.camera."):
            self._add(
                "CTL007",
                "ERROR",
                node,
                f"Internal camera import from `{mod}` breaks v0.30.0 forward compatibility",
                "Use `LectureScene` (`MovingCameraScene`) and `self.camera.frame`.",
            )
        if top in BANNED_UNSAFE_IMPORTS:
            self._add(
                "CTL008",
                "ERROR",
                node,
                f"Unsafe import from `{mod}` forbidden inside scene scripts",
                "Keep `scene.py` pure visual choreography; external I/O belongs in plugin scripts.",
            )
        for alias in node.names:
            if alias.name in BANNED_NAMES_CTL001:
                self._add(
                    "CTL001",
                    "ERROR",
                    node,
                    f"Banned ManimGL/Pi-creature symbol `{alias.name}`",
                    "Replace with ManimCE v0.22.1 + `lecture_kit` equivalents.",
                )
            if top == "os" and alias.name in BANNED_OS_CALLS:
                self._add(
                    "CTL008",
                    "ERROR",
                    node,
                    f"Unsafe OS import `from os import {alias.name}` forbidden inside scene scripts",
                    "Scene scripts must not execute shell commands or delete files.",
                )
        self.generic_visit(node)

    # ---- Classes (CTL001 CONFIG, CTL011 Scene base) -----------------------

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for base in node.bases:
            bname = _short_call_name(base)
            if bname in BANNED_NAMES_CTL001:
                self._add(
                    "CTL001",
                    "ERROR",
                    base,
                    f"Banned ManimGL/Pi-creature base class `{bname}`",
                    "Subclass `LectureScene` from `lecture_kit`.",
                )
            elif bname == "ThreeDScene":
                self._add(
                    "CTL011",
                    "WARNING",
                    base,
                    "Cairo `ThreeDScene` renders slowly (0.5-3 fps)",
                    "Prefer 2D `LectureScene` or pre-rendered Matplotlib/HTML cards.",
                )
            elif bname in RAW_SCENE_BASES:
                self._add(
                    "CTL011",
                    "WARNING",
                    base,
                    f"Scene `{node.name}` inherits raw `{bname}` instead of `LectureScene`",
                    "Inherit `LectureScene` from `lecture_kit` for AudioTimeline & geometry QA.",
                )

        for stmt in node.body:
            if isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    if isinstance(target, ast.Name) and target.id == "CONFIG":
                        self._add(
                            "CTL001",
                            "ERROR",
                            stmt,
                            "ManimGL class-level `CONFIG = {...}` dict is ignored in ManimCE",
                            "Set attributes in `setup()` / `__init__()` or via `lecture_kit`.",
                        )
        self.generic_visit(node)

    # ---- Names & Attributes (CTL001 bare symbols) -------------------------

    def visit_Name(self, node: ast.Name) -> None:
        if node.id in BANNED_NAMES_CTL001 and isinstance(node.ctx, ast.Load):
            self._add(
                "CTL001",
                "ERROR",
                node,
                f"Banned ManimGL/Pi-creature symbol `{node.id}`",
                "Replace with ManimCE v0.22.1 + `lecture_kit` equivalents (`Create`, `Formula`, `ProseText`, `config.frame_width`).",
            )
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr in BANNED_NAMES_CTL001 and isinstance(node.ctx, ast.Load):
            self._add(
                "CTL001",
                "ERROR",
                node,
                f"Banned ManimGL/Pi-creature symbol `{node.attr}`",
                "Replace with ManimCE v0.22.1 + `lecture_kit` equivalents.",
            )
        self.generic_visit(node)

    # ---- Assignments & Mutations (CTL005 tracking, CTL007 .points) --------

    def _record_binding(self, target: ast.AST, value: ast.AST | None) -> None:
        key = self._binding_key(target)
        if key is None or value is None:
            return
        if self._is_image_expr(value):
            self.image_vars.add(key)
            asset_id = self._resolve_card_asset_id(value)
            if asset_id is not None:
                self.card_asset_map[key] = asset_id
        else:
            self.image_vars.discard(key)
            self.card_asset_map.pop(key, None)

        if isinstance(value, ast.Call) and _short_call_name(value.func) == "VGroup":
            self.vgroup_vars.add(key)
        else:
            self.vgroup_vars.discard(key)

        if self._is_brace_expr(value):
            self.brace_vars.add(key)
        else:
            self.brace_vars.discard(key)

    def _check_points_subscript(self, target: ast.AST, stmt: ast.AST) -> None:
        if (
            isinstance(target, ast.Subscript)
            and isinstance(target.value, ast.Attribute)
            and target.value.attr == "points"
        ):
            self._add(
                "CTL007",
                "ERROR",
                stmt,
                "In-place subscript mutation on `.points[...]` breaks v0.30.0 forward compatibility",
                "Use `.shift()`, `.scale()`, `.apply_function()`, or reassign `mob.points = ...`.",
            )

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            self._check_points_subscript(target, node)
            self._record_binding(target, node.value)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._check_points_subscript(node.target, node)
        self._record_binding(node.target, node.value)
        self.generic_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        tgt = node.target
        is_points = (isinstance(tgt, ast.Attribute) and tgt.attr == "points") or (
            isinstance(tgt, ast.Subscript)
            and isinstance(tgt.value, ast.Attribute)
            and tgt.value.attr == "points"
        )
        if is_points:
            self._add(
                "CTL007",
                "ERROR",
                node,
                "In-place augmented mutation `mob.points += ...` breaks v0.30.0 forward compatibility",
                "Use `.shift()`, `.scale()`, `.apply_function()`, or `mob.points = mob.points + ...`.",
            )
        self.generic_visit(node)

    # ---- Calls (CTL001..CTL012) -------------------------------------------

    def visit_Call(self, node: ast.Call) -> None:
        short = _short_call_name(node.func)
        dotted = _dotted_name(node.func) or ""

        self._check_ctl001_call(node, short)
        if self.math_engine == "typst":
            self._check_ctl002_call(node, short)
        self._check_ctl003_call(node, short)
        self._check_ctl004_call(node, short)
        self._check_ctl005_call(node, short)
        self._check_ctl006_call(node, short)
        self._check_ctl008_call(node, short, dotted)
        self._check_ctl009_call(node, short)
        self._check_ctl010_call(node, short)
        self._check_ctl011_call(node, short)
        self._check_ctl012_call(node, short)

        self.generic_visit(node)

    def _check_ctl001_call(self, node: ast.Call, short: str | None) -> None:
        if isinstance(node.func, ast.Attribute) and node.func.attr == "get_graph":
            self._add(
                "CTL001",
                "ERROR",
                node,
                "ManimGL `.get_graph(...)` removed in ManimCE v0.22.1",
                "Use `SafeAxes.plot(...)` instead.",
            )
        if short == "Code" and _get_kwarg(node, "code") is not None:
            self._add(
                "CTL001",
                "ERROR",
                node,
                "`Code(code=...)` kwarg is deprecated/removed in ManimCE v0.22.1",
                "Render code via `render_assets.py` `code_card` template + `AnchorOverlayCard`.",
            )

    def _check_ctl002_call(self, node: ast.Call, short: str | None) -> None:
        if short in TEX_DIRECT_CLASSES:
            self._add(
                "CTL002",
                "ERROR",
                node,
                f"Hidden TeX call `{short}(...)` forbidden in typst mode",
                "Use `Formula(...)` or `SafeTypstProse(...)` from `lecture_kit`.",
            )
            return
        if short in TEX_DECIMAL_CLASSES:
            mob_cls = _get_kwarg(node, "mob_class")
            unit_kw = _get_kwarg(node, "unit")
            has_unit = unit_kw is not None and not (
                isinstance(unit_kw, ast.Constant) and unit_kw.value is None
            )
            if not _is_safe_text_ctor(mob_cls) or has_unit:
                self._add(
                    "CTL002",
                    "ERROR",
                    node,
                    f"Hidden TeX call `{short}(...)` shells out to `latex` (default `mob_class=MathTex` or `unit=`)",
                    "Use `SafeDecimal(...)` or `SafeInteger(...)` from `lecture_kit`.",
                )
            return
        if short in TEX_NUMBERLINE_CLASSES:
            if not _is_safe_text_ctor(_get_kwarg(node, "label_constructor")):
                self._add(
                    "CTL002",
                    "ERROR",
                    node,
                    "Hidden TeX call `NumberLine(...)` defaults to `label_constructor=MathTex`",
                    "Use `SafeNumberLine(...)` from `lecture_kit`.",
                )
            return
        if short in TEX_AXES_CLASSES:
            axis_ok = _dict_has_safe_label_ctor(_get_kwarg(node, "axis_config"))
            xy_ok = _dict_has_safe_label_ctor(
                _get_kwarg(node, "x_axis_config")
            ) and _dict_has_safe_label_ctor(_get_kwarg(node, "y_axis_config"))
            if not (axis_ok or xy_ok):
                self._add(
                    "CTL002",
                    "ERROR",
                    node,
                    f"Hidden TeX call `{short}(...)` invokes `MathTex` for axis numbers/labels",
                    "Use `SafeAxes(...)` from `lecture_kit`.",
                )
            return
        if short in TEX_VARIABLE_CLASSES:
            self._add(
                "CTL002",
                "ERROR",
                node,
                "Hidden TeX call `Variable(...)` hardcodes `MathTex` for label and `=`",
                "Use `SafeVariable(...)` from `lecture_kit`.",
            )
            return
        if short in TEX_MATRIX_CLASSES:
            self._add(
                "CTL002",
                "ERROR",
                node,
                f"Hidden TeX call `{short}(...)` hardcodes `MathTex` brackets",
                "Use `SafeMatrix(...)` or `Formula(r'\\begin{bmatrix}...\\end{bmatrix}')`.",
            )
            return
        if short in TEX_BRACE_CLASSES:
            self._add(
                "CTL002",
                "ERROR",
                node,
                f"Hidden TeX call `{short}(...)` invokes `Tex`/`MathTex`",
                "Use `SafeBraceLabel(...)` from `lecture_kit`.",
            )
            return
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr in ("get_text", "get_tex")
            and self._is_brace_expr(node.func.value)
        ):
            self._add(
                "CTL002",
                "ERROR",
                node,
                f"Hidden TeX call `Brace.{node.func.attr}(...)` shells out to `Tex`/`MathTex`",
                "Use `SafeBraceLabel(...)` from `lecture_kit`.",
            )
            return
        if short in TEX_PROB_TABLE_CLASSES:
            repl = (
                "SafeBarChart"
                if short == "BarChart"
                else "SafeSampleSpace"
                if short == "SampleSpace"
                else "`comparison_card` template + `AnchorOverlayCard`"
            )
            self._add(
                "CTL002",
                "ERROR",
                node,
                f"Hidden TeX call `{short}(...)` invokes `Tex`/`MathTex` internally",
                f"Use `{repl}` from `lecture_kit`.",
            )
            return
        if short in TEX_MISC_CLASSES:
            repl_map = {
                "Title": "SafeTitle",
                "BulletedList": "SafeBullets",
                "LabeledDot": "SafeLabeledDot",
                "Label": "SafeLabeledDot / ProseText",
                "LabeledLine": "Line + ProseText",
                "LabeledArrow": "Arrow + ProseText",
            }
            self._add(
                "CTL002",
                "ERROR",
                node,
                f"Hidden TeX call `{short}(...)` invokes `Tex`/`MathTex` internally",
                f"Use `{repl_map[short]}` from `lecture_kit`.",
            )
            return
        if short in TEX_GRAPH_CLASSES:
            labels_kw = _get_kwarg(node, "labels")
            if isinstance(labels_kw, ast.Constant) and labels_kw.value is True:
                self._add(
                    "CTL002",
                    "ERROR",
                    node,
                    f"Hidden TeX call `{short}(..., labels=True)` renders vertex labels via `MathTex`",
                    "Use `SafeGraph(...)` from `lecture_kit` or pass `labels={v: ProseText(str(v))}`.",
                )
            return
        if short in TEX_MORPH_CLASSES:
            self._add(
                "CTL002",
                "ERROR",
                node,
                "Hidden TeX call `TransformMatchingTex(...)` requires `MathTex` parts",
                "Use `morph_formula(eq1, eq2, ...)` from `lecture_kit`.",
            )

    def _check_ctl003_call(self, node: ast.Call, short: str | None) -> None:
        if short not in MATH_STRING_FUNCS:
            return
        candidate_nodes: list[ast.AST] = list(node.args)
        for kw in node.keywords:
            if kw.arg in ("expr", "math_expression", "tex_strings"):
                candidate_nodes.append(kw.value)
        for arg in candidate_nodes:
            items = list(arg.elts) if isinstance(arg, (ast.List, ast.Tuple)) else [arg]
            for item in items:
                if isinstance(item, ast.JoinedStr):
                    for part in item.values:
                        if (
                            isinstance(part, ast.Constant)
                            and isinstance(part.value, str)
                            and any(ch in part.value for ch in CONTROL_CHARS)
                        ):
                            self._add(
                                "CTL003",
                                "ERROR",
                                item,
                                f"Non-raw LaTeX f-string in `{short}(...)` (contains decoded control character)",
                                'Prefix math f-strings with raw literal `rf"..."`.',
                            )
                            break
                    continue
                violated, detail = _check_non_raw_latex_node(item, self.string_tokens)
                if violated:
                    self._add(
                        "CTL003",
                        "ERROR",
                        item,
                        f"Non-raw LaTeX string in `{short}(...)` ({detail})",
                        'Prefix math strings with raw literal `r"..."`.',
                    )

    def _check_ctl004_call(self, node: ast.Call, short: str | None) -> None:
        if short == "set_resampling_algorithm":
            arg = node.args[0] if node.args else _get_kwarg(node, "resampling_algorithm")
            if arg is not None and _is_lanczos_expr(arg):
                self._add(
                    "CTL004",
                    "ERROR",
                    node,
                    "`LANCZOS`/`ANTIALIAS` resampling crashes Pillow `PERSPECTIVE` transform in ManimCE",
                    "Keep default `BICUBIC` resampling.",
                )
        resamp_kw = _get_kwarg(node, "resampling_algorithm")
        if resamp_kw is not None and _is_lanczos_expr(resamp_kw):
            self._add(
                "CTL004",
                "ERROR",
                node,
                "`LANCZOS`/`ANTIALIAS` resampling crashes Pillow `PERSPECTIVE` transform in ManimCE",
                "Keep default `BICUBIC` resampling.",
            )

    def _check_ctl005_call(self, node: ast.Call, short: str | None) -> None:
        if short == "VGroup":
            for arg in node.args:
                if self._is_image_expr(arg):
                    self._add(
                        "CTL005",
                        "ERROR",
                        node,
                        "`VGroup(...)` cannot wrap `AnchorOverlayCard` / `ImageMobject` (`TypeError`)",
                        "Use `Group(...)` or `card_group(...)` from `lecture_kit`.",
                    )
                    break
        elif isinstance(node.func, ast.Attribute) and node.func.attr == "add":
            vkey = self._binding_key(node.func.value)
            if vkey is not None and vkey in self.vgroup_vars:
                for arg in node.args:
                    if self._is_image_expr(arg):
                        self._add(
                            "CTL005",
                            "ERROR",
                            node,
                            f"`{vkey}.add(...)` cannot add `AnchorOverlayCard` / `ImageMobject` to a `VGroup`",
                            "Use `Group(...)` or `card_group(...)` from `lecture_kit`.",
                        )
                        break
        elif short in ("Transform", "ReplacementTransform"):
            all_args = list(node.args) + [kw.value for kw in node.keywords]
            for arg in all_args:
                if self._is_image_expr(arg):
                    self._add(
                        "CTL005",
                        "ERROR",
                        node,
                        f"`{short}(...)` fails pixel-array shape assertion on `AnchorOverlayCard` / `ImageMobject`",
                        "Use `FadeTransform(...)` or `swap_cards(...)` from `lecture_kit`.",
                    )
                    break

    def _check_ctl006_call(self, node: ast.Call, short: str | None) -> None:
        if short == "SVGMobject":
            self._add(
                "CTL006",
                "ERROR",
                node,
                "Direct `SVGMobject(...)` silently drops `<text>`, `<foreignObject>`, gradients, and arrowheads",
                "Compile assets via `render_assets.py` to 3x RGBA PNG + `anchors.json` and load via `AnchorOverlayCard`.",
            )

    def _check_ctl008_call(self, node: ast.Call, short: str | None, dotted: str) -> None:
        if short in BANNED_BUILTIN_CALLS and isinstance(node.func, ast.Name):
            self._add(
                "CTL008",
                "ERROR",
                node,
                f"Unsafe dynamic call `{short}(...)` forbidden inside scene scripts",
                "Keep `scene.py` static and declarative.",
            )
            return
        if dotted.startswith("os.") and short in BANNED_OS_CALLS:
            self._add(
                "CTL008",
                "ERROR",
                node,
                f"Unsafe OS call `{dotted}(...)` forbidden inside scene scripts",
                "Scene scripts must not execute shell commands or delete files.",
            )
            return
        if dotted == "shutil.rmtree":
            self._add(
                "CTL008",
                "ERROR",
                node,
                "Destructive call `shutil.rmtree(...)` forbidden inside scene scripts",
                "Scene scripts must not modify or delete filesystem trees.",
            )
            return
        if isinstance(node.func, ast.Attribute) and node.func.attr in BANNED_PATH_MUTATION_METHODS:
            self._add(
                "CTL008",
                "ERROR",
                node,
                f"Filesystem mutation `.{node.func.attr}(...)` forbidden inside scene scripts",
                "Scene scripts must be read-only visual choreography.",
            )
            return
        if short == "open" and isinstance(node.func, ast.Name):
            mode_node = node.args[1] if len(node.args) >= 2 else _get_kwarg(node, "mode")
            if (
                isinstance(mode_node, ast.Constant)
                and isinstance(mode_node.value, str)
                and any(ch in mode_node.value for ch in ("w", "a", "x", "+"))
            ):
                self._add(
                    "CTL008",
                    "ERROR",
                    node,
                    f"Writable `open(..., {mode_node.value!r})` forbidden inside scene scripts",
                    "Scene scripts must not write arbitrary files.",
                )

    def _check_ctl009_call(self, node: ast.Call, short: str | None) -> None:
        if self.manifest_beats is None or self.manifest_cues is None:
            return
        if short in BEAT_METHODS:
            arg0 = node.args[0] if node.args else _get_kwarg(node, "beat_id")
            if (
                isinstance(arg0, ast.Constant)
                and isinstance(arg0.value, str)
                and arg0.value not in self.manifest_beats
            ):
                avail = ", ".join(sorted(self.manifest_beats))
                self._add(
                    "CTL009",
                    "ERROR",
                    arg0,
                    f"Unknown beat ID `{arg0.value}` in `{short}(...)` (available: {avail})",
                    "Align beat IDs with `03_audio/<scene_id>_audio_manifest.json`.",
                )
        elif short in CUE_SINGLE_METHODS:
            arg0 = node.args[0] if node.args else _get_kwarg(node, "cue_id")
            if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                self.referenced_cues.add(arg0.value)
                if arg0.value not in self.manifest_cues:
                    avail = ", ".join(sorted(self.manifest_cues))
                    self._add(
                        "CTL009",
                        "ERROR",
                        arg0,
                        f"Unknown audio cue ID `{arg0.value}` in `{short}(...)` (available: {avail})",
                        "Align cue IDs with `03_audio/<scene_id>_audio_manifest.json`.",
                    )
        elif short == "span":
            cue_nodes: list[ast.AST] = []
            if len(node.args) >= 1:
                cue_nodes.append(node.args[0])
            elif (kw := _get_kwarg(node, "start_cue")) is not None:
                cue_nodes.append(kw)
            if len(node.args) >= 2:
                cue_nodes.append(node.args[1])
            elif (kw := _get_kwarg(node, "end_cue")) is not None:
                cue_nodes.append(kw)
            for cnode in cue_nodes:
                if isinstance(cnode, ast.Constant) and isinstance(cnode.value, str):
                    self.referenced_cues.add(cnode.value)
                    if cnode.value not in self.manifest_cues:
                        avail = ", ".join(sorted(self.manifest_cues))
                        self._add(
                            "CTL009",
                            "ERROR",
                            cnode,
                            f"Unknown audio cue ID `{cnode.value}` in `span(...)` (available: {avail})",
                            "Align cue IDs with `03_audio/<scene_id>_audio_manifest.json`.",
                        )

    def _check_ctl010_call(self, node: ast.Call, short: str | None) -> None:
        if short not in TYPST_INK_FUNCS:
            return
        for arg in node.args:
            if (
                isinstance(arg, ast.Constant)
                and isinstance(arg.value, str)
                and PURE_BLACK_RE.search(arg.value)
            ):
                self._add(
                    "CTL010",
                    "ERROR",
                    arg,
                    f"Pure-black Typst ink (`#000000`/`black`) in `{short}(...)` gets flipped to WHITE by `Typst.init_colors()`",
                    'Use `DARK_INK` (`"#010101"`) instead of `#000000`/`black`.',
                )
        color_kw = _get_kwarg(node, "color")
        if color_kw is not None and _is_pure_black_expr(color_kw):
            self._add(
                "CTL010",
                "ERROR",
                color_kw,
                f"Pure-black `color=` in `{short}(...)` gets flipped to WHITE by `Typst.init_colors()`",
                'Use `DARK_INK` (`"#010101"`) instead of `#000000`/`BLACK`.',
            )
        cmap_kw = _get_kwarg(node, "color_map")
        if isinstance(cmap_kw, ast.Dict):
            for val in cmap_kw.values:
                if _is_pure_black_expr(val):
                    self._add(
                        "CTL010",
                        "ERROR",
                        val,
                        f"Pure-black `color_map` entry in `{short}(...)` gets flipped to WHITE by `Typst.init_colors()`",
                        'Use `DARK_INK` (`"#010101"`) instead of `#000000`/`BLACK`.',
                    )

    def _check_ctl011_call(self, node: ast.Call, short: str | None) -> None:
        if short in FRAGILE_PRIMITIVES:
            self._add(
                "CTL011",
                "WARNING",
                node,
                f"Fragile native primitive `{short}(...)` has known Cairo/Pango layout limitations",
                "Prefer `ProseText`/`SafeTypstProse` or build-time `AnchorOverlayCard` templates.",
            )
        elif short == "DiGraph":
            edge_cfg = _get_kwarg(node, "edge_config")
            if _dict_has_key(edge_cfg, "path_arc"):
                self._add(
                    "CTL011",
                    "WARNING",
                    node,
                    "`DiGraph(..., edge_config={'path_arc': ...})` triggers a v0.22.1 reset bug",
                    "Use `d2_diagram` via `render_assets.py` or explicit `CurvedArrow`.",
                )

    def _check_ctl012_call(self, node: ast.Call, short: str | None) -> None:
        if self.assets_data is None:
            return
        if short == "load_card":
            arg0 = node.args[0] if node.args else _get_kwarg(node, "asset_id")
            if (
                isinstance(arg0, ast.Constant)
                and isinstance(arg0.value, str)
                and arg0.value not in self.assets_data
            ):
                avail = ", ".join(sorted(self.assets_data)) or "<none>"
                self._add(
                    "CTL012",
                    "ERROR",
                    arg0,
                    f"Unknown asset_id `{arg0.value}` in `load_card(...)` (available: {avail})",
                    "Run `render_assets.py` or match `asset_id` in `assets/asset_index.json`.",
                )
            return

        if not isinstance(node.func, ast.Attribute):
            return
        method = node.func.attr
        if method not in ANCHOR_METHODS and method != "route_mobject":
            return
        asset_id = self._resolve_card_asset_id(node.func.value)
        if asset_id is None or asset_id not in self.assets_data:
            return

        if method in ANCHOR_METHODS:
            known_anchors = self.assets_data[asset_id]["anchors"]
            arg0 = (
                node.args[0]
                if node.args
                else _get_kwarg(node, "name") or _get_kwarg(node, "anchor_name")
            )
            if arg0 is None:
                return
            items = list(arg0.elts) if isinstance(arg0, (ast.List, ast.Tuple)) else [arg0]
            for item in items:
                if (
                    isinstance(item, ast.Constant)
                    and isinstance(item.value, str)
                    and item.value not in known_anchors
                ):
                    avail = ", ".join(sorted(known_anchors)) or "<none>"
                    self._add(
                        "CTL012",
                        "ERROR",
                        item,
                        f"Unknown anchor `{item.value}` on asset `{asset_id}` in `.{method}(...)` (available: {avail})",
                        "Use an anchor key present in `<asset_id>.anchors.json`.",
                    )
        elif method == "route_mobject":
            known_routes = self.assets_data[asset_id]["routes"]
            arg0 = node.args[0] if node.args else _get_kwarg(node, "edge_id")
            if (
                isinstance(arg0, ast.Constant)
                and isinstance(arg0.value, str)
                and arg0.value not in known_routes
            ):
                avail = ", ".join(sorted(known_routes)) or "<none>"
                self._add(
                    "CTL012",
                    "ERROR",
                    arg0,
                    f"Unknown route `{arg0.value}` on asset `{asset_id}` in `.route_mobject(...)` (available: {avail})",
                    "Use a route key present in `<asset_id>.anchors.json`.",
                )

    def finalize(self) -> None:
        if self.manifest_cues is not None:
            for cue in sorted(self.manifest_cues - self.referenced_cues):
                self.diagnostics.append(
                    LintDiagnostic(
                        rule_id="CTL009",
                        severity="WARNING",
                        line=1,
                        col=0,
                        message=f"Manifest audio cue `{cue}` is never referenced in scene.py",
                        hint="Sync visual events to cues via `self.timeline.wait_until(...)` or `span(...)`.",
                    )
                )


# ---------------------------------------------------------------------------
# Public Linting Functions
# ---------------------------------------------------------------------------


def lint_source(
    source: str,
    *,
    path: str | Path = "<memory>",
    audio_manifest: str | Path | None = None,
    math_engine: str | None = None,
) -> LintReport:
    """Lint Python scene source text against AST rules ``CTL001``–``CTL012``."""
    resolved_engine = math_engine or os.environ.get("CTL_MATH_ENGINE", "typst")
    report = LintReport(path=str(path), math_engine=resolved_engine)
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        report.syntax_error = f"SyntaxError at line {exc.lineno}: {exc.msg}"
        return report

    scene_path = Path(path) if str(path) != "<memory>" else None
    manifest_path = Path(audio_manifest) if audio_manifest is not None else None
    manifest_data, assets_data = _resolve_scene_context(scene_path, manifest_path)

    visitor = _SceneLinter(
        source,
        math_engine=resolved_engine,
        manifest_data=manifest_data,
        assets_data=assets_data,
    )
    visitor.visit(tree)
    visitor.finalize()
    report.diagnostics = sorted(
        visitor.diagnostics,
        key=lambda d: (0 if d.severity == "ERROR" else 1, d.line, d.col, d.rule_id),
    )
    return report


def lint_file(
    path: str | Path,
    *,
    audio_manifest: str | Path | None = None,
    math_engine: str | None = None,
) -> LintReport:
    """Read and lint a ``scene.py`` file."""
    target = Path(path)
    source = target.read_text(encoding="utf-8")
    return lint_source(
        source,
        path=target,
        audio_manifest=audio_manifest,
        math_engine=math_engine,
    )


# ---------------------------------------------------------------------------
# Antigravity PostToolUse Hook Handler (`--hook`)
# ---------------------------------------------------------------------------


def _extract_hook_target_path(payload: dict[str, Any]) -> tuple[Path | None, str]:
    """Extract and resolve target path from Antigravity PostToolUse protojson.

    Resolves relative paths strictly against ``payload["cwd"]`` (never ``os.getcwd()``).
    """
    tool_call = payload.get("toolCall")
    if not isinstance(tool_call, dict):
        return None, ""
    args = tool_call.get("args")
    if not isinstance(args, dict):
        return None, ""

    raw_path: str | None = None
    for key in HOOK_PATH_KEYS:
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            raw_path = val.strip()
            break
    if not raw_path:
        return None, ""

    norm_raw = raw_path.replace("\\", "/")
    candidate = Path(raw_path)
    if candidate.is_absolute():
        return candidate, candidate.as_posix()

    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        resolved = (Path(cwd) / candidate).resolve()
        return resolved, resolved.as_posix()
    return None, norm_raw


def handle_hook_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Process one Antigravity ``PostToolUse`` stdin JSON payload.

    Returns ``{}`` on fast-exit, non-scene files, or ``error_count == 0``, and
    returns ``{"overwriteResult": "..."}`` (single key only) when ``error_count >= 1``.
    """
    if not isinstance(payload, dict):
        return {}
    if payload.get("error"):
        return {}

    resolved_path, norm_path = _extract_hook_target_path(payload)
    if resolved_path is None or not SCENE_PATH_RE.search(norm_path):
        return {}
    if not resolved_path.is_file():
        return {}

    report = lint_file(resolved_path)
    if report.error_count == 0:
        return {}

    # Format concise display path relative to cwd if possible
    display_path = norm_path
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        try:
            display_path = resolved_path.relative_to(Path(cwd).resolve()).as_posix()
        except ValueError:
            pass

    lines: list[str] = [f"Saved {display_path}.", ""]
    if report.syntax_error:
        lines.append("[lint_scene.py] SYNTAX ERROR — fix before rendering:")
        lines.append(f"- {report.syntax_error}")
    else:
        err_word = "ERROR" if report.error_count == 1 else "ERRORS"
        warn_suffix = (
            f", {report.warning_count} WARNING{'S' if report.warning_count != 1 else ''}"
            if report.warning_count
            else ""
        )
        lines.append(
            f"[lint_scene.py] {report.error_count} {err_word}{warn_suffix} — fix before rendering:"
        )
        for diag in report.diagnostics:
            prefix = "[WARN] " if diag.severity == "WARNING" else ""
            lines.append(f"- L{diag.line} {prefix}[{diag.rule_id}] {diag.message} -> {diag.hint}")

    return {"overwriteResult": "\n".join(lines)}


def run_hook() -> int:
    """Read stdin protojson, emit strict PostToolUse JSON to stdout, fail-open exit 0."""
    try:
        raw = sys.stdin.read()
        if not raw.strip():
            print("{}")
            return 0
        payload = json.loads(raw)
        result = handle_hook_payload(payload)
        print(json.dumps(result, ensure_ascii=False))
    except Exception:  # noqa: BLE001  # Antigravity PostToolUse hooks must always fail open
        print("{}")
    return 0


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lint_scene.py",
        description="Stdlib-only AST linter for ManimCE v0.22.1 lecture scenes (CTL001-CTL012).",
    )
    parser.add_argument(
        "scene_path",
        nargs="?",
        type=Path,
        help="Path to 04_scenes/<scene_id>/scene.py (omitted in --hook mode).",
    )
    parser.add_argument(
        "--hook",
        action="store_true",
        help="Run in Antigravity PostToolUse protojson hook mode (reads stdin, exits 0).",
    )
    parser.add_argument(
        "--audio-manifest",
        type=Path,
        default=None,
        help="Optional explicit path to 03_audio/<scene_id>_audio_manifest.json.",
    )
    parser.add_argument(
        "--math-engine",
        choices=("typst", "latex"),
        default=None,
        help="Math engine mode (default: CTL_MATH_ENGINE env or 'typst').",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON lint report on stdout.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.hook:
        return run_hook()

    if args.scene_path is None:
        parser.error("scene_path is required unless --hook is specified")

    if not args.scene_path.is_file():
        err = {
            "passed": False,
            "error_count": 1,
            "syntax_error": f"File not found: {args.scene_path}",
        }
        if args.as_json:
            print(json.dumps(err, indent=2))
        else:
            print(f"FAIL: File not found: {args.scene_path}", file=sys.stderr)
        return 2

    try:
        report = lint_file(
            args.scene_path,
            audio_manifest=args.audio_manifest,
            math_engine=args.math_engine,
        )
    except OSError as exc:
        if args.as_json:
            print(json.dumps({"passed": False, "error_count": 1, "syntax_error": str(exc)}))
        else:
            print(f"FAIL: Unreadable file: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
    elif report.syntax_error:
        print(f"FAIL: {report.path}: {report.syntax_error}", file=sys.stderr)
    elif report.error_count > 0:
        print(
            f"FAIL: {report.path} ({report.error_count} error(s), {report.warning_count} warning(s))",
            file=sys.stderr,
        )
        for diag in report.diagnostics:
            print(f"  {diag.severity}: {diag.format_line()}", file=sys.stderr)
    else:
        warn_str = f" ({report.warning_count} warning(s))" if report.warning_count else ""
        print(f"OK: {report.path}{warn_str}")
        for diag in report.diagnostics:
            print(f"  WARNING: {diag.format_line()}", file=sys.stderr)

    if report.syntax_error:
        return 2
    return 0 if report.error_count == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
