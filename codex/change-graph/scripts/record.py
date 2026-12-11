"""Change Draft form check, recording, and revision publish over a Change Store."""

from __future__ import annotations

import argparse
import fnmatch
import importlib.util
import json
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

_SCRIPTS_DIR = Path(__file__).resolve().parent


def _load_sibling(stem: str) -> Any:
    mod_name = f"_change_graph_{stem}"
    cached = sys.modules.get(mod_name)
    if cached is not None:
        return cached
    path = _SCRIPTS_DIR / f"{stem}.py"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load sibling module {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


if TYPE_CHECKING:
    from runtime import (
        CommandRunner,
        RuntimeCommandError,
        default_runner,
        git_run,
    )
    from store import (
        CHANGE_REF_RE,
        DEFAULT_BODY_SIZE_LIMIT,
        DRAFT_METADATA_KEYS,
        INVESTMENTS,
        LIFECYCLES,
        MATURITIES,
        PRIMARY_VALUES,
        PRIORITIES,
        ChangeStore,
        ChangeStoreError,
        is_valid_uri,
        open_store,
        resolve_declared_store,
    )
else:
    _rt = _load_sibling("runtime")
    CommandRunner = _rt.CommandRunner
    RuntimeCommandError = _rt.RuntimeCommandError
    default_runner = _rt.default_runner
    git_run = _rt.git_run
    _st = _load_sibling("store")
    CHANGE_REF_RE = _st.CHANGE_REF_RE
    DEFAULT_BODY_SIZE_LIMIT = _st.DEFAULT_BODY_SIZE_LIMIT
    DRAFT_METADATA_KEYS = _st.DRAFT_METADATA_KEYS
    INVESTMENTS = _st.INVESTMENTS
    LIFECYCLES = _st.LIFECYCLES
    MATURITIES = _st.MATURITIES
    PRIMARY_VALUES = _st.PRIMARY_VALUES
    PRIORITIES = _st.PRIORITIES
    ChangeStore = _st.ChangeStore
    ChangeStoreError = _st.ChangeStoreError
    is_valid_uri = _st.is_valid_uri
    open_store = _st.open_store
    resolve_declared_store = _st.resolve_declared_store

TITLE_WORD_LIMIT: Final = 15
INTENT_WORD_LIMIT: Final = 120
NODE_BOUND: Final = 5
PARENT_RATIONALE_MIN_WORDS: Final = 5
DUPLICATE_JACCARD_THRESHOLD: Final = 0.50
DUPLICATE_MIN_SHARED_TOKENS: Final = 2
OPEN_LIFECYCLES: Final[tuple[str, ...]] = ("Available", "Submitted")

_TOKEN_RE: Final = re.compile(r"[a-z0-9]+")
_ENGLISH_STOPWORDS: Final[frozenset[str]] = frozenset(
    {
        "about",
        "above",
        "across",
        "after",
        "against",
        "all",
        "along",
        "also",
        "and",
        "any",
        "are",
        "around",
        "because",
        "been",
        "before",
        "behind",
        "being",
        "below",
        "between",
        "beyond",
        "both",
        "but",
        "can",
        "could",
        "did",
        "does",
        "doing",
        "during",
        "each",
        "few",
        "for",
        "from",
        "had",
        "has",
        "have",
        "having",
        "her",
        "here",
        "him",
        "his",
        "how",
        "however",
        "into",
        "its",
        "just",
        "may",
        "might",
        "more",
        "most",
        "must",
        "near",
        "nor",
        "not",
        "now",
        "off",
        "only",
        "onto",
        "other",
        "our",
        "out",
        "over",
        "own",
        "per",
        "same",
        "shall",
        "she",
        "should",
        "since",
        "some",
        "such",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "therefore",
        "these",
        "they",
        "this",
        "those",
        "through",
        "thus",
        "too",
        "under",
        "unless",
        "until",
        "very",
        "via",
        "was",
        "were",
        "what",
        "when",
        "where",
        "whether",
        "which",
        "while",
        "who",
        "whom",
        "whose",
        "why",
        "will",
        "with",
        "within",
        "without",
        "would",
        "yet",
        "you",
        "your",
    }
)

NODE_KINDS: Final[frozenset[str]] = frozenset(
    {
        "product",
        "substrate",
        "capability",
        "domain",
        "interface",
        "surface",
        "variant",
    }
)
MALLEABILITIES: Final[frozenset[str]] = frozenset(
    {"spec", "verification", "implementation"}
)
FORBIDDEN_GIT_HEADERS: Final[tuple[str, ...]] = (
    "diff --git",
    "index ",
    "--- ",
    "+++ ",
    "similarity index",
    "dissimilarity index",
    "old mode",
    "new mode",
    "copy from",
    "copy to",
)

_SHA_RE: Final = re.compile(r"^[0-9a-f]{40}$")
_NODE_SEG_RE: Final = re.compile(
    r"^(?P<index>NN|[1-9][0-9](?:[.][0-9]{2})*)-(?P<slug>[a-z][a-z0-9]*(?:-[a-z0-9]+)*)[.](?P<kind>[a-z]+)$"
)
_DECISION_SEG_RE: Final = re.compile(
    r"^(?P<index>NN|[1-9][0-9](?:[.][0-9]{2})*)-(?P<slug>[a-z][a-z0-9]*(?:-[a-z0-9]+)*)[.](?P<kind>adr|pdr)[.]md$"
)
_DEPENDS_RE: Final = re.compile(r"^Depends on: (?:none|`[^`\s]+`(?:, `[^`\s]+`)*)$")
_PRECEDES_RE: Final = re.compile(r"^Precedes: (?:none|`[^`\s]+`(?:, `[^`\s]+`)*)$")
_INFRA_RE: Final = re.compile(
    r"^Infrastructure: (?P<slug>[a-z0-9]+(?:-[a-z0-9]+)*(?:/[a-z0-9]+(?:-[a-z0-9]+)*)?) "
    r"(?P<paths>none|`[^`\s]+`(?:, `[^`\s]+`)*)$"
)
_FENCE_OPEN_RE: Final = re.compile(r"^(?P<fence>`{3,}|~{3,})(?P<info>.*)$")
_INLINE_TAG_RE: Final = re.compile(
    r"\[(?:test|eval|probe|audit|manual)\]", re.IGNORECASE
)
_PLUS_ASSERTION_RE: Final = re.compile(
    r"^\+\s*-\s*(?:\[(?P<lslug>[a-z0-9]+(?:-[a-z0-9]+)*)\]\([^)]+\)|(?P<pslug>[a-z0-9]+(?:-[a-z0-9]+)*))\s*:"
)
_MARKDOWN_LINK_RE: Final = re.compile(r"\[[^\]]*\]\((?P<target>[^)\s]+)\)")
_GIVEN_RE: Final = re.compile(r"^Given:\s*(?P<day>\d{4}-\d{2}-\d{2})\s*$")
_WIP_LIMIT_RE: Final = re.compile(
    r"^(?:-\s*)?(?:wip[_\s-]+limit|open[_\s-]+change[_\s-]+wip[_\s-]+limit)\s*:\s*(?P<limit>\d+)\s*$",
    re.IGNORECASE,
)
_WIP_OVERRIDE_RE: Final = re.compile(
    r"(?:override\s+wip|wip\s+override|record\s+past\s+(?:the\s+)?(?:wip\s+)?limit)",
    re.IGNORECASE,
)
_DESIGN_PINNED_VERSION_RE: Final = re.compile(r"[?&]v=[1-9][0-9]*(?:&|$)")
_META_LINE_RE: Final = re.compile(
    r"^(?:title|product|maturity|lifecycle|holder|parent|predecessors|blockers|base|priority|primary_value|investment|design)\s*:",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class FormFinding:
    """One form-check finding naming the breached rule."""

    rule: str
    location: str
    detail: str

    def to_dict(self) -> dict[str, str]:
        return {
            "rule": self.rule,
            "location": self.location,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class ReferenceHit:
    """One Base file referencing a deleted or moved path or Decision Record."""

    file: str
    names: tuple[str, ...]
    kind: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "names": list(self.names),
            "kind": self.kind,
        }


@dataclass
class ChangeDraft:
    """Local Change Draft holding metadata (excluding holder) and Markdown body."""

    metadata: dict[str, Any]
    body: str


@dataclass
class FormCheckResult:
    """Outcome of checking a Change Draft."""

    passed: bool
    findings: list[FormFinding] = field(default_factory=list)
    references: list[ReferenceHit] = field(default_factory=list)
    node_subsections: int = 0
    design_bundle_subsections: int = 0
    matched_parent: dict[str, str] | None = None
    duplicate_check_partial: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "status": "pass" if self.passed else "fail",
            "findings": [item.to_dict() for item in self.findings],
            "references": [item.to_dict() for item in self.references],
            "node_subsections": self.node_subsections,
            "design_bundle_subsections": self.design_bundle_subsections,
        }
        if self.matched_parent is not None:
            payload["matched_parent"] = dict(self.matched_parent)
        if self.duplicate_check_partial:
            payload["duplicate_check_partial"] = True
        return payload


@dataclass(frozen=True)
class WipPolicy:
    """Open-Change work-in-progress cap and authorized override delegates for one Product."""

    product: str
    limit: int | None
    override_delegates: frozenset[str]


class RecordOperationError(RuntimeError):
    """Raised when a record or publish operation is refused by form check or policy."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        findings: Sequence[FormFinding] = (),
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.findings = tuple(findings)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "findings": [item.to_dict() for item in self.findings],
        }


def _parse_yaml_scalar(raw: str) -> Any:
    text = raw.strip()
    if text in ("", "null", "~"):
        return None
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [_parse_yaml_scalar(part) for part in inner.split(",") if part.strip()]
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        return text[1:-1]
    return text


def _format_yaml_value(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, list):
        if not value:
            return "[]"
        rendered = ", ".join(_format_yaml_value(item) for item in value)
        return f"[{rendered}]"
    text = str(value)
    if any(ch in text for ch in (":", "#", '"', "'", "[", "]", "{", "}")):
        escaped = text.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return text


def parse_draft(text: str) -> ChangeDraft:
    """Parse a Change Draft with YAML front matter followed by a Markdown body."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise RecordOperationError(
            "invalid_draft",
            "Change Draft must begin with YAML front matter delimited by ---",
        )
    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        raise RecordOperationError(
            "invalid_draft",
            "Change Draft YAML front matter is missing its closing ---",
        )
    metadata: dict[str, Any] = {}
    idx = 1
    while idx < end_idx:
        raw_line = lines[idx]
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            idx += 1
            continue
        if ":" not in raw_line:
            raise RecordOperationError(
                "invalid_draft",
                f"malformed front-matter line: {raw_line!r}",
            )
        key, raw_val = raw_line.split(":", 1)
        key = key.strip()
        val_text = raw_val.strip()
        if (
            val_text == ""
            and idx + 1 < end_idx
            and lines[idx + 1].lstrip().startswith("- ")
        ):
            items: list[Any] = []
            idx += 1
            while idx < end_idx and lines[idx].lstrip().startswith("- "):
                items.append(_parse_yaml_scalar(lines[idx].lstrip()[2:]))
                idx += 1
            metadata[key] = items
        else:
            metadata[key] = _parse_yaml_scalar(val_text)
            idx += 1
    body = "\n".join(lines[end_idx + 1 :]).lstrip("\n")
    if body and not body.endswith("\n"):
        body += "\n"
    return ChangeDraft(metadata=metadata, body=body)


def format_draft(draft: ChangeDraft) -> str:
    """Serialize a Change Draft with canonical metadata key order and Markdown body."""
    lines: list[str] = ["---"]
    for key in DRAFT_METADATA_KEYS:
        if key == "base" and "base" not in draft.metadata:
            continue
        if key in draft.metadata:
            lines.append(f"{key}: {_format_yaml_value(draft.metadata[key])}")
    for key, value in draft.metadata.items():
        if key not in DRAFT_METADATA_KEYS:
            lines.append(f"{key}: {_format_yaml_value(value)}")
    lines.append("---")
    lines.append("")
    body = draft.body.rstrip("\n")
    if body:
        lines.append(body)
    return "\n".join(lines) + "\n"


@dataclass
class _FenceBlock:
    lang: str
    content: str
    fence: str


@dataclass
class _Subsection:
    heading: str
    depends_on: list[str]
    precedes: list[str]
    infra_lines: list[str]
    blocks: list[_FenceBlock]
    raw_lines: list[str]


def _extract_sections(body: str) -> list[tuple[str, list[str]]]:
    sections: list[tuple[str, list[str]]] = []
    fence: str | None = None
    current_heading: str | None = None
    current_lines: list[str] = []
    for line in body.splitlines():
        if fence is None:
            open_match = _FENCE_OPEN_RE.match(line)
            if open_match:
                fence = open_match.group("fence")
                current_lines.append(line)
                continue
            if line.startswith("## ") and not line.startswith("### "):
                if current_heading is not None:
                    sections.append((current_heading, current_lines))
                current_heading = line[3:].strip()
                current_lines = []
                continue
            if current_heading is not None:
                current_lines.append(line)
        else:
            if line.strip().startswith(fence[0] * len(fence)) and set(line.strip()) == {
                fence[0]
            }:
                fence = None
            current_lines.append(line)
    if current_heading is not None:
        sections.append((current_heading, current_lines))
    return sections


def _parse_subsections(decl_lines: Sequence[str]) -> list[_Subsection]:
    raw_subs: list[tuple[str, list[str]]] = []
    fence: str | None = None
    heading: str | None = None
    buf: list[str] = []
    for line in decl_lines:
        if fence is None:
            open_match = _FENCE_OPEN_RE.match(line)
            if open_match:
                fence = open_match.group("fence")
                buf.append(line)
                continue
            if line.startswith("### "):
                if heading is not None:
                    raw_subs.append((heading, buf))
                heading = line[4:].strip()
                buf = []
                continue
            if heading is not None:
                buf.append(line)
        else:
            if line.strip().startswith(fence[0] * len(fence)) and set(line.strip()) == {
                fence[0]
            }:
                fence = None
            buf.append(line)
    if heading is not None:
        raw_subs.append((heading, buf))

    parsed: list[_Subsection] = []
    for sub_heading, lines in raw_subs:
        depends_on: list[str] = []
        precedes: list[str] = []
        infra_lines: list[str] = []
        blocks: list[_FenceBlock] = []
        idx = 0
        while idx < len(lines):
            line = lines[idx]
            open_match = _FENCE_OPEN_RE.match(line)
            if open_match:
                fence_tok = open_match.group("fence")
                lang = open_match.group("info").strip()
                block_lines: list[str] = []
                idx += 1
                while idx < len(lines):
                    cur = lines[idx]
                    stripped = cur.strip()
                    if stripped.startswith(fence_tok[0] * len(fence_tok)) and set(
                        stripped
                    ) == {fence_tok[0]}:
                        idx += 1
                        break
                    block_lines.append(cur)
                    idx += 1
                blocks.append(
                    _FenceBlock(
                        lang=lang, content="\n".join(block_lines), fence=fence_tok
                    )
                )
                continue
            stripped = line.strip()
            if stripped.startswith("Depends on:"):
                depends_on.append(stripped)
            elif stripped.startswith("Precedes:"):
                precedes.append(stripped)
            elif stripped.startswith("Infrastructure:"):
                infra_lines.append(stripped)
            idx += 1
        parsed.append(
            _Subsection(
                heading=sub_heading,
                depends_on=depends_on,
                precedes=precedes,
                infra_lines=infra_lines,
                blocks=blocks,
                raw_lines=list(lines),
            )
        )
    return parsed


def _is_design_bundle_path(heading: str) -> bool:
    parts = Path(heading).parts
    return "design" in parts and parts[-1] != "design"


def _is_status_or_audit_path(heading: str) -> bool:
    parts = Path(heading).parts
    return "spx.status.json" in parts or "audits" in parts


def _classify_heading(heading: str) -> tuple[str, bool]:
    """Return (kind, is_new) for a subsection heading."""
    parts = Path(heading).parts
    if not parts:
        return ("other", False)
    last = parts[-1]
    dec_match = _DECISION_SEG_RE.match(last)
    if dec_match:
        return ("decision", dec_match.group("index") == "NN")
    node_match = _NODE_SEG_RE.match(last)
    if node_match and node_match.group("kind") in NODE_KINDS:
        return ("node", node_match.group("index") == "NN")
    if _is_design_bundle_path(heading):
        return ("design_bundle", False)
    return ("file", False)


def _node_spec_relpath(node_heading: str) -> str:
    last = Path(node_heading).name
    match = _NODE_SEG_RE.match(last)
    if match:
        slug = match.group("slug")
        return f"{node_heading.rstrip('/')}/{slug}.spec.md"
    return node_heading


def _extract_malleability_from_yaml(yaml_text: str) -> str | None:
    for line in yaml_text.splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        if k.strip() == "malleability":
            return v.strip().strip("'\"")
    return None


def _extract_malleability_from_markdown(md_text: str) -> str | None:
    lines = md_text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if ":" in line:
            k, v = line.split(":", 1)
            if k.strip() == "malleability":
                return v.strip().strip("'\"")
    return None


def _git_show_optional(
    repo_root: Path,
    rev: str,
    rel_path: str,
    *,
    runner: CommandRunner,
) -> str | None:
    try:
        return git_run(["show", f"{rev}:{rel_path}"], repo=repo_root, runner=runner)
    except RuntimeCommandError:
        return None


def _git_show_text(
    repo_root: Path,
    rev: str,
    rel_path: str,
    *,
    runner: CommandRunner,
) -> str | None:
    """Return a Base file's content, or None when it is absent or not UTF-8 text."""
    try:
        return _git_show_optional(repo_root, rev, rel_path, runner=runner)
    except UnicodeDecodeError:
        return None


def _git_blob_oid(
    repo_root: Path,
    rev: str,
    rel_path: str,
    *,
    runner: CommandRunner,
) -> str | None:
    try:
        out = git_run(["rev-parse", f"{rev}:{rel_path}"], repo=repo_root, runner=runner)
        return out.strip() or None
    except RuntimeCommandError:
        return None


def _git_tree_snapshot(
    repo_root: Path,
    rev: str,
    prefix: str,
    *,
    runner: CommandRunner,
) -> dict[str, str]:
    try:
        out = git_run(
            ["ls-tree", "-r", rev, "--", prefix],
            repo=repo_root,
            runner=runner,
        )
    except RuntimeCommandError:
        return {}
    entries: dict[str, str] = {}
    for line in out.splitlines():
        if "\t" not in line:
            continue
        meta, path = line.split("\t", 1)
        tokens = meta.split()
        if len(tokens) >= 3:
            entries[path] = tokens[2]
    return entries


def _effective_malleability(
    sub: _Subsection,
    *,
    repo_root: Path | None,
    base_sha: str | None,
    runner: CommandRunner,
) -> str:
    for block in sub.blocks:
        if block.lang == "yaml":
            found = _extract_malleability_from_yaml(block.content)
            if found in MALLEABILITIES:
                return found
        elif block.lang in ("markdown", "md"):
            found = _extract_malleability_from_markdown(block.content)
            if found in MALLEABILITIES:
                return found
    if repo_root is not None and base_sha and _SHA_RE.fullmatch(base_sha):
        spec_path = _node_spec_relpath(sub.heading)
        base_text = _git_show_optional(repo_root, base_sha, spec_path, runner=runner)
        if base_text is not None:
            found = _extract_malleability_from_markdown(base_text)
            if found in MALLEABILITIES:
                return found
    return "implementation"


def _added_assertion_slugs(sub: _Subsection) -> list[str]:
    slugs: list[str] = []
    for block in sub.blocks:
        if block.lang != "diff":
            continue
        for line in block.content.splitlines():
            match = _PLUS_ASSERTION_RE.match(line)
            if match:
                slug = match.group("lslug") or match.group("pslug")
                if slug:
                    slugs.append(slug)
    return slugs


def _diff_operation(sub: _Subsection) -> tuple[str, str | None, str | None]:
    """Return (operation, rename_from, rename_to) for a subsection."""
    has_diff = any(b.lang == "diff" for b in sub.blocks)
    has_non_yaml_replacement = any(
        b.lang not in ("diff", "yaml", "") for b in sub.blocks
    )
    diff_blocks = [b for b in sub.blocks if b.lang == "diff"]
    if diff_blocks:
        first_lines = [
            line.strip() for line in diff_blocks[0].content.splitlines() if line.strip()
        ]
        if first_lines and first_lines[0] == "deleted file":
            return ("delete", sub.heading, None)
        if first_lines and first_lines[0] == "new file":
            return ("new", None, None)
        if (
            len(first_lines) >= 2
            and first_lines[0].startswith("rename from ")
            and first_lines[1].startswith("rename to ")
        ):
            r_from = first_lines[0][len("rename from ") :].strip()
            r_to = first_lines[1][len("rename to ") :].strip()
            return ("move", r_from, r_to)
    if has_non_yaml_replacement and not has_diff:
        return ("replace", None, None)
    return ("edit", None, None)


def _is_skipped_dated_history(rel_path: str, globs: Sequence[str]) -> bool:
    for pattern in globs:
        if fnmatch.fnmatch(rel_path, pattern) or rel_path == pattern:
            return True
    return False


def _is_knowledge_path(rel_path: str) -> bool:
    return "knowledge" in Path(rel_path).parts


def _is_audit_file_path(rel_path: str) -> bool:
    return "audits" in Path(rel_path).parts


def _sweep_base_references(
    repo_root: Path,
    base_sha: str,
    removed_or_moved: Sequence[tuple[str, str]],
    *,
    dated_history_globs: Sequence[str],
    runner: CommandRunner,
) -> list[ReferenceHit]:
    """Sweep Base files for references to deleted or moved paths and Decision Records."""
    if not removed_or_moved or not _SHA_RE.fullmatch(base_sha):
        return []
    try:
        listed = git_run(
            ["ls-tree", "-r", "--name-only", base_sha], repo=repo_root, runner=runner
        )
    except RuntimeCommandError:
        return []
    base_files = [line.strip() for line in listed.splitlines() if line.strip()]

    target_paths: list[str] = []
    decision_targets: list[str] = []
    self_excluded: set[str] = set()
    for path, kind in removed_or_moved:
        clean = path.rstrip("/")
        target_paths.append(clean)
        self_excluded.add(clean)
        if kind == "decision":
            decision_targets.append(clean)
        elif kind == "node":
            prefix = clean + "/"
            for candidate in base_files:
                if candidate.startswith(prefix):
                    self_excluded.add(candidate)
                    target_paths.append(candidate)
                    if _DECISION_SEG_RE.match(Path(candidate).name):
                        decision_targets.append(candidate)

    hits: list[ReferenceHit] = []
    for rel_path in base_files:
        if rel_path in self_excluded:
            continue
        if _is_audit_file_path(rel_path):
            continue
        if _is_skipped_dated_history(rel_path, dated_history_globs):
            continue
        content = _git_show_text(repo_root, base_sha, rel_path, runner=runner)
        if content is None:
            continue

        if _is_knowledge_path(rel_path):
            linked_decisions: list[str] = []
            for match in _MARKDOWN_LINK_RE.finditer(content):
                raw_target = match.group("target").split("#", 1)[0]
                for dec_path in decision_targets:
                    if raw_target == dec_path or raw_target.endswith("/" + dec_path):
                        if dec_path not in linked_decisions:
                            linked_decisions.append(dec_path)
                    else:
                        resolved = (Path(rel_path).parent / raw_target).as_posix()
                        norm = str(Path(resolved))
                        if norm == dec_path and dec_path not in linked_decisions:
                            linked_decisions.append(dec_path)
            if linked_decisions:
                hits.append(
                    ReferenceHit(
                        file=rel_path,
                        names=tuple(sorted(linked_decisions)),
                        kind="knowledge-decision-link",
                    )
                )
            continue

        matched: list[str] = []
        for target in target_paths:
            if target in content and target not in matched:
                matched.append(target)
        if matched:
            hits.append(
                ReferenceHit(
                    file=rel_path,
                    names=tuple(sorted(matched)),
                    kind="base-path-reference",
                )
            )
    return hits


def _check_sliced_base_guard(
    draft: ChangeDraft,
    published_draft: ChangeDraft,
    subsections: Sequence[_Subsection],
    *,
    repo_root: Path,
    runner: CommandRunner,
) -> list[FormFinding]:
    old_base = published_draft.metadata.get("base")
    new_base = draft.metadata.get("base")
    if not isinstance(old_base, str) or not isinstance(new_base, str):
        return []
    if old_base == new_base:
        return []

    findings: list[FormFinding] = []
    try:
        git_run(
            ["rev-parse", "--verify", f"{old_base}^{{commit}}"],
            repo=repo_root,
            runner=runner,
        )
    except RuntimeCommandError:
        findings.append(
            FormFinding(
                rule="operator-bound-base",
                location="base",
                detail=f"former Base {old_base!r} no longer resolves in repository",
            )
        )
        return findings

    for sub in subsections:
        op, _, _ = _diff_operation(sub)
        if op not in ("delete", "move", "replace"):
            continue
        kind, _ = _classify_heading(sub.heading)
        bound = False
        if kind == "decision":
            bound = True
        elif kind == "node":
            old_mal = _effective_malleability(
                sub,
                repo_root=repo_root,
                base_sha=old_base,
                runner=runner,
            )
            bound = old_mal != "spec"
        else:
            bound = True

        if not bound:
            continue

        if kind == "node":
            old_tree = _git_tree_snapshot(
                repo_root, old_base, sub.heading, runner=runner
            )
            new_tree = _git_tree_snapshot(
                repo_root, new_base, sub.heading, runner=runner
            )
            if old_tree != new_tree:
                findings.append(
                    FormFinding(
                        rule="operator-bound-base",
                        location=sub.heading,
                        detail=f"new base {new_base} alters Operator-reviewed {op} of {sub.heading}",
                    )
                )
        else:
            old_oid = _git_blob_oid(repo_root, old_base, sub.heading, runner=runner)
            new_oid = _git_blob_oid(repo_root, new_base, sub.heading, runner=runner)
            if old_oid != new_oid:
                findings.append(
                    FormFinding(
                        rule="operator-bound-base",
                        location=sub.heading,
                        detail=f"new base {new_base} alters Operator-reviewed {op} of {sub.heading}",
                    )
                )
    return findings


def check_form(
    draft: ChangeDraft,
    *,
    repo_root: Path | None = None,
    body_size_limit: int = DEFAULT_BODY_SIZE_LIMIT,
    published_draft: ChangeDraft | None = None,
    dated_history_globs: Sequence[str] = (),
    runner: CommandRunner = default_runner,
) -> FormCheckResult:
    """Validate a Change Draft against 4.0 form rules and return structured findings."""
    findings: list[FormFinding] = []
    meta = draft.metadata

    if "holder" in meta:
        findings.append(
            FormFinding(
                rule="record-keys",
                location="front-matter.holder",
                detail="a Change Draft must not hold a holder key",
            )
        )

    for required_key in ("title", "product", "maturity", "lifecycle"):
        val = meta.get(required_key)
        if not isinstance(val, str) or not val.strip():
            findings.append(
                FormFinding(
                    rule="record-keys",
                    location=f"front-matter.{required_key}",
                    detail=f"missing or empty required key {required_key!r}",
                )
            )

    title = meta.get("title")
    if isinstance(title, str) and len(title.split()) > TITLE_WORD_LIMIT:
        findings.append(
            FormFinding(
                rule="record-keys",
                location="front-matter.title",
                detail=f"title has {len(title.split())} words; maximum is {TITLE_WORD_LIMIT}",
            )
        )

    product = meta.get("product")
    if product is not None and not isinstance(product, str):
        findings.append(
            FormFinding(
                rule="one-product",
                location="front-matter.product",
                detail="product must be a single Product name string",
            )
        )

    maturity = meta.get("maturity")
    if isinstance(maturity, str) and maturity not in MATURITIES:
        findings.append(
            FormFinding(
                rule="record-keys",
                location="front-matter.maturity",
                detail=f"unsupported maturity {maturity!r}",
            )
        )

    lifecycle = meta.get("lifecycle")
    if isinstance(lifecycle, str) and lifecycle not in LIFECYCLES:
        findings.append(
            FormFinding(
                rule="record-keys",
                location="front-matter.lifecycle",
                detail=f"unsupported lifecycle {lifecycle!r}",
            )
        )

    priority = meta.get("priority")
    if priority is not None and priority not in PRIORITIES:
        findings.append(
            FormFinding(
                rule="record-keys",
                location="front-matter.priority",
                detail=f"unsupported priority {priority!r}",
            )
        )

    primary_value = meta.get("primary_value")
    if primary_value is not None and primary_value not in PRIMARY_VALUES:
        findings.append(
            FormFinding(
                rule="record-keys",
                location="front-matter.primary_value",
                detail=f"unsupported primary_value {primary_value!r}",
            )
        )

    investment = meta.get("investment")
    if investment is not None and investment not in INVESTMENTS:
        findings.append(
            FormFinding(
                rule="record-keys",
                location="front-matter.investment",
                detail=f"unsupported investment {investment!r}",
            )
        )

    parent = meta.get("parent")
    if parent is not None and (
        not isinstance(parent, str) or not CHANGE_REF_RE.fullmatch(parent)
    ):
        findings.append(
            FormFinding(
                rule="record-keys",
                location="front-matter.parent",
                detail=f"parent must be canonical owner/repo#N or null, got {parent!r}",
            )
        )

    for list_key in ("predecessors", "blockers"):
        entries = meta.get(list_key, [])
        if not isinstance(entries, list) or not all(
            isinstance(item, str) and CHANGE_REF_RE.fullmatch(item) for item in entries
        ):
            findings.append(
                FormFinding(
                    rule="record-keys",
                    location=f"front-matter.{list_key}",
                    detail=f"{list_key} must be a list of canonical owner/repo#N references",
                )
            )

    design = meta.get("design")
    if design is not None and (not isinstance(design, str) or not is_valid_uri(design)):
        findings.append(
            FormFinding(
                rule="record-keys",
                location="front-matter.design",
                detail=f"design must be a valid URI or null, got {design!r}",
            )
        )

    base_sha = meta.get("base")
    if base_sha is not None and (
        not isinstance(base_sha, str) or not _SHA_RE.fullmatch(base_sha)
    ):
        findings.append(
            FormFinding(
                rule="draft-base",
                location="front-matter.base",
                detail=f"base must be a 40-character commit SHA or null, got {base_sha!r}",
            )
        )

    body_bytes = len(draft.body.encode("utf-8"))
    if body_bytes > body_size_limit:
        findings.append(
            FormFinding(
                rule="size-limit",
                location="body",
                detail=f"body size {body_bytes} bytes exceeds store size limit {body_size_limit}",
            )
        )

    sections = _extract_sections(draft.body)
    section_names = [name for name, _ in sections]
    if not section_names or section_names[0] != "Statement of Intent":
        findings.append(
            FormFinding(
                rule="record-body",
                location="body",
                detail="body must open with ## Statement of Intent",
            )
        )
    elif section_names not in (
        ["Statement of Intent"],
        ["Statement of Intent", "Declarations"],
    ):
        findings.append(
            FormFinding(
                rule="record-body",
                location="body",
                detail=f"unexpected level-two sections: {section_names}",
            )
        )

    for line in draft.body.splitlines():
        if line.startswith("## "):
            break
        if _META_LINE_RE.match(line.strip()):
            findings.append(
                FormFinding(
                    rule="one-home",
                    location="body",
                    detail=f"metadata line stands in body: {line.strip()!r}",
                )
            )

    intent_lines: list[str] = []
    decl_lines: list[str] = []
    for name, sec_lines in sections:
        if name == "Statement of Intent":
            intent_lines = sec_lines
        elif name == "Declarations":
            decl_lines = sec_lines

    if intent_lines:
        items = [line.strip() for line in intent_lines if line.strip().startswith("- ")]
        expected_prefixes = ("- Output:", "- Why:", "- Verification:")
        if len(items) != 3 or not all(
            items[idx].startswith(expected_prefixes[idx]) for idx in range(3)
        ):
            findings.append(
                FormFinding(
                    rule="statement-of-intent",
                    location="Statement of Intent",
                    detail="Statement of Intent must list - Output:, - Why:, and - Verification: in order",
                )
            )
        word_count = len(" ".join(intent_lines).split())
        if word_count > INTENT_WORD_LIMIT:
            findings.append(
                FormFinding(
                    rule="statement-of-intent",
                    location="Statement of Intent",
                    detail=f"Statement of Intent has {word_count} words; maximum is {INTENT_WORD_LIMIT}",
                )
            )

    subsections = _parse_subsections(decl_lines)
    node_subsections = 0
    design_bundle_subsections = 0
    seen_headings: set[str] = set()
    removed_or_moved: list[tuple[str, str]] = []

    for sub in subsections:
        loc = f"Declarations/{sub.heading}"
        if sub.heading in seen_headings:
            findings.append(
                FormFinding(
                    rule="one-subsection-per-file",
                    location=loc,
                    detail=f"duplicate subsection heading {sub.heading!r}",
                )
            )
        seen_headings.add(sub.heading)

        if _is_status_or_audit_path(sub.heading):
            findings.append(
                FormFinding(
                    rule="operation-kinds",
                    location=loc,
                    detail=f"subsection must not target status claims or Audit Files: {sub.heading}",
                )
            )
            continue

        kind, is_new = _classify_heading(sub.heading)

        if kind == "design_bundle":
            design_bundle_subsections += 1
            if len(sub.blocks) != 1 or sub.blocks[0].lang != "yaml":
                findings.append(
                    FormFinding(
                        rule="payloads",
                        location=loc,
                        detail="design/ bundle subsection must hold one yaml block as its sole payload",
                    )
                )
            else:
                yaml_lines = sub.blocks[0].content.splitlines()
                design_val: str | None = None
                version_val: str | None = None
                for y_line in yaml_lines:
                    if ":" not in y_line:
                        continue
                    yk, yv = y_line.split(":", 1)
                    if yk.strip() == "design":
                        design_val = yv.strip().strip("'\"")
                    elif yk.strip() == "version":
                        version_val = yv.strip().strip("'\"")
                has_pin = bool(
                    design_val
                    and (
                        _DESIGN_PINNED_VERSION_RE.search(design_val)
                        or (version_val is not None and version_val.isdigit())
                    )
                )
                if not design_val or not is_valid_uri(design_val) or not has_pin:
                    findings.append(
                        FormFinding(
                            rule="payloads",
                            location=loc,
                            detail="design/ bundle yaml block must hold a design: URI with a pinned version",
                        )
                    )
            continue

        if kind == "node":
            node_subsections += 1

        if is_new:
            if not sub.depends_on or not all(
                _DEPENDS_RE.match(line) for line in sub.depends_on
            ):
                findings.append(
                    FormFinding(
                        rule="depends-on-form",
                        location=loc,
                        detail=f"new {kind} subsection {sub.heading} requires a valid Depends on: line",
                    )
                )
            if kind == "decision" and (
                not sub.precedes
                or not all(_PRECEDES_RE.match(line) for line in sub.precedes)
            ):
                findings.append(
                    FormFinding(
                        rule="precedes-form",
                        location=loc,
                        detail=f"new Decision Record {sub.heading} requires a valid Precedes: line",
                    )
                )
        else:
            if (
                kind in ("node", "decision")
                and repo_root is not None
                and isinstance(base_sha, str)
                and _SHA_RE.fullmatch(base_sha)
            ):
                target_check = (
                    _node_spec_relpath(sub.heading) if kind == "node" else sub.heading
                )
                if (
                    _git_blob_oid(repo_root, base_sha, target_check, runner=runner)
                    is None
                ):
                    findings.append(
                        FormFinding(
                            rule="no-index",
                            location=loc,
                            detail=f"new {kind} {sub.heading} carries a concrete Index instead of NN",
                        )
                    )

        for block in sub.blocks:
            if not block.lang:
                findings.append(
                    FormFinding(
                        rule="fence",
                        location=loc,
                        detail="fenced payload block has no language specifier",
                    )
                )
            if block.lang == "diff":
                for d_line in block.content.splitlines():
                    for bad_hdr in FORBIDDEN_GIT_HEADERS:
                        if d_line.startswith(bad_hdr):
                            findings.append(
                                FormFinding(
                                    rule="no-mode",
                                    location=loc,
                                    detail=f"disallowed git diff header: {d_line!r}",
                                )
                            )
                    if d_line.startswith("+") and _INLINE_TAG_RE.search(d_line):
                        findings.append(
                            FormFinding(
                                rule="no-tag",
                                location=loc,
                                detail=f"Declarations line adds an inline tag: {d_line!r}",
                            )
                        )

        op, rename_from, _ = _diff_operation(sub)
        if op in ("delete", "move"):
            removed_or_moved.append((rename_from or sub.heading, kind))

        if kind == "node":
            malleability = _effective_malleability(
                sub,
                repo_root=repo_root,
                base_sha=base_sha if isinstance(base_sha, str) else None,
                runner=runner,
            )
            if malleability == "spec":
                if sub.infra_lines:
                    findings.append(
                        FormFinding(
                            rule="spec-node-none",
                            location=loc,
                            detail="spec-malleable Node subsection must not carry Infrastructure: lines",
                        )
                    )
            else:
                infra_slugs: set[str] = set()
                for i_line in sub.infra_lines:
                    m = _INFRA_RE.match(i_line)
                    if m is None:
                        findings.append(
                            FormFinding(
                                rule="infrastructure-form",
                                location=loc,
                                detail=f"malformed Infrastructure: line: {i_line!r}",
                            )
                        )
                    else:
                        infra_slugs.add(m.group("slug"))
                added_slugs = _added_assertion_slugs(sub)
                for slug in added_slugs:
                    if slug not in infra_slugs:
                        findings.append(
                            FormFinding(
                                rule="infrastructure-line",
                                location=loc,
                                detail=f"missing Infrastructure: line for Assertion {slug!r} at {malleability} malleability",
                            )
                        )

    if maturity == "Sliced" and node_subsections > NODE_BOUND:
        findings.append(
            FormFinding(
                rule="node-bound",
                location="Declarations",
                detail=f"Sliced Leaf holds {node_subsections} Node subsections; maximum is {NODE_BOUND}",
            )
        )

    effective_history_globs: list[str] = list(dated_history_globs)
    if repo_root is not None:
        try:
            declared = resolve_declared_store(repo_root)
            for pattern in declared.dated_history:
                if pattern not in effective_history_globs:
                    effective_history_globs.append(pattern)
        except ChangeStoreError:
            pass

    references: list[ReferenceHit] = []
    if repo_root is not None and isinstance(base_sha, str) and removed_or_moved:
        references = _sweep_base_references(
            repo_root,
            base_sha,
            removed_or_moved,
            dated_history_globs=effective_history_globs,
            runner=runner,
        )

    if maturity == "Sliced" and published_draft is not None and repo_root is not None:
        findings.extend(
            _check_sliced_base_guard(
                draft,
                published_draft,
                subsections,
                repo_root=repo_root,
                runner=runner,
            )
        )

    return FormCheckResult(
        passed=len(findings) == 0,
        findings=findings,
        references=references,
        node_subsections=node_subsections,
        design_bundle_subsections=design_bundle_subsections,
    )


def parse_wip_policy(grant_record_path: Path | None, product: str) -> WipPolicy:
    """Parse open-Change WIP limit and override delegates for a Product from a grant record."""
    if grant_record_path is None or not grant_record_path.is_file():
        return WipPolicy(product=product, limit=None, override_delegates=frozenset())

    text = grant_record_path.read_text(encoding="utf-8")
    sections: list[tuple[str, list[str]]] = []
    current_heading: str | None = None
    buf: list[str] = []
    for line in text.splitlines():
        if line.startswith("## ") and not line.startswith("### "):
            if current_heading is not None:
                sections.append((current_heading, buf))
            current_heading = line[3:].strip()
            buf = []
        elif current_heading is not None:
            buf.append(line)
    if current_heading is not None:
        sections.append((current_heading, buf))

    limit: int | None = None
    delegates: set[str] = set()
    prod_lower = product.lower()

    for heading, sec_lines in sections:
        non_blank = [line.strip() for line in sec_lines if line.strip()]
        if not non_blank:
            continue
        given_match = _GIVEN_RE.match(non_blank[0])
        if given_match is None:
            continue
        try:
            date.fromisoformat(given_match.group("day"))
        except ValueError:
            continue
        sec_text = "\n".join(sec_lines)
        heading_matches_product = heading.lower() == prod_lower
        mentions_product = (
            prod_lower in sec_text.lower() or heading.lower() == "every position"
        )
        for line in non_blank[1:]:
            lim_match = _WIP_LIMIT_RE.match(line)
            if lim_match and (
                heading_matches_product or prod_lower in sec_text.lower()
            ):
                limit = int(lim_match.group("limit"))
        if _WIP_OVERRIDE_RE.search(sec_text) and (
            heading_matches_product or mentions_product
        ):
            delegates.add(heading)

    return WipPolicy(
        product=product,
        limit=limit,
        override_delegates=frozenset(delegates),
    )


def _normalize_title(title: str) -> str:
    return " ".join(_TOKEN_RE.findall(title.lower()))


def _substantive_tokens(text: str) -> frozenset[str]:
    return frozenset(
        tok
        for tok in _TOKEN_RE.findall(text.lower())
        if len(tok) >= 3 and tok not in _ENGLISH_STOPWORDS
    )


def _extract_statement_output(body: str) -> str:
    for name, sec_lines in _extract_sections(body):
        if name != "Statement of Intent":
            continue
        collecting = False
        parts: list[str] = []
        for raw_line in sec_lines:
            stripped = raw_line.strip()
            if not stripped:
                if collecting:
                    break
                continue
            if stripped.startswith("- Output:"):
                collecting = True
                rest = stripped[len("- Output:") :].strip()
                if rest:
                    parts.append(rest)
                continue
            if collecting:
                if stripped.startswith("- "):
                    break
                parts.append(stripped)
        if parts:
            return " ".join(parts).strip()
    return ""


def _resolve_text_argument(
    inline: str | None,
    file_path: Path | None,
) -> str | None:
    if file_path is not None:
        return file_path.read_text(encoding="utf-8")
    return inline


def _check_root_change_authorization(
    operator_instruction: str | None,
) -> list[FormFinding]:
    if isinstance(operator_instruction, str) and operator_instruction.strip():
        return []
    return [
        FormFinding(
            rule="root-change-authorization",
            location="front-matter.parent",
            detail=(
                "root-change-authorization: recording a new root Change (parent: null) "
                "requires a direct Operator instruction citation via --operator-instruction "
                "or --operator-instruction-file"
            ),
        )
    ]


def _check_parent_match_rationale(
    parent_ref: str,
    *,
    parent_rationale: str | None,
    parent_output: str | None = None,
    store: ChangeStore | None = None,
) -> tuple[list[FormFinding], dict[str, str] | None]:
    rationale_text = (
        parent_rationale.strip() if isinstance(parent_rationale, str) else ""
    )
    if not rationale_text:
        return (
            [
                FormFinding(
                    rule="parent-match-rationale",
                    location="front-matter.parent",
                    detail=(
                        f"parent-match-rationale: Child Draft naming Parent {parent_ref!r} "
                        "requires --parent-rationale or --parent-rationale-file"
                    ),
                )
            ],
            None,
        )

    words = rationale_text.split()
    if len(words) < PARENT_RATIONALE_MIN_WORDS:
        return (
            [
                FormFinding(
                    rule="parent-match-rationale",
                    location="front-matter.parent",
                    detail=(
                        f"parent-match-rationale: rationale has {len(words)} words; "
                        f"minimum is {PARENT_RATIONALE_MIN_WORDS}"
                    ),
                )
            ],
            None,
        )

    matched_parent: dict[str, str] | None = None
    resolved_output: str | None = None

    if store is not None:
        try:
            parent_resp = store.read_record(
                parent_ref,
                include_history=False,
                include_transitions=False,
            )
        except ChangeStoreError as exc:
            return (
                [
                    FormFinding(
                        rule="parent-match-rationale",
                        location="front-matter.parent",
                        detail=(
                            f"parent-match-rationale: Parent Change {parent_ref!r} "
                            f"could not be read from Change Store ({exc.message})"
                        ),
                    )
                ],
                None,
            )
        parent_rec = parent_resp["record"]
        parent_title = str(parent_rec.get("title") or "")
        resolved_output = _extract_statement_output(str(parent_rec.get("body") or ""))
        matched_parent = {
            "ref": str(parent_rec.get("ref") or parent_ref),
            "title": parent_title,
            "output": resolved_output,
        }
    elif parent_output is not None:
        resolved_output = parent_output.strip()

    if resolved_output is not None:
        rationale_tokens = _substantive_tokens(rationale_text)
        output_tokens = _substantive_tokens(resolved_output)
        if not (rationale_tokens & output_tokens):
            return (
                [
                    FormFinding(
                        rule="parent-match-rationale",
                        location="front-matter.parent",
                        detail=(
                            f"parent-match-rationale: rationale shares 0 substantive tokens "
                            f"with Parent {parent_ref!r} Output"
                        ),
                    )
                ],
                None,
            )

    return ([], matched_parent)


def _check_duplicate_open_change(
    draft: ChangeDraft,
    *,
    store: ChangeStore,
    allow_duplicate: bool = False,
    listed: Mapping[str, Any] | None = None,
) -> tuple[list[FormFinding], bool]:
    product = str(draft.metadata.get("product") or "")
    effective_listed = (
        listed
        if listed is not None
        else store.list_records(product=product, lifecycle=list(OPEN_LIFECYCLES))
    )
    partial = bool(effective_listed.get("partial", False))
    if allow_duplicate:
        return ([], partial)

    cand_title = str(draft.metadata.get("title") or "")
    cand_norm_title = _normalize_title(cand_title)
    cand_output = _extract_statement_output(draft.body)
    cand_tokens = _substantive_tokens(f"{cand_title} {cand_output}")

    matches: list[tuple[str, str]] = []
    for rec in effective_listed.get("records", []):
        if rec.get("product") != product:
            continue
        if rec.get("lifecycle") not in OPEN_LIFECYCLES:
            continue
        rec_ref = str(rec.get("ref") or "")
        rec_title = str(rec.get("title") or "")
        rec_norm_title = _normalize_title(rec_title)
        title_equal = bool(cand_norm_title) and cand_norm_title == rec_norm_title

        rec_output = _extract_statement_output(str(rec.get("body") or ""))
        rec_tokens = _substantive_tokens(f"{rec_title} {rec_output}")
        shared = cand_tokens & rec_tokens
        union = cand_tokens | rec_tokens
        jaccard_match = (
            len(shared) >= DUPLICATE_MIN_SHARED_TOKENS
            and len(union) > 0
            and (len(shared) / len(union)) >= DUPLICATE_JACCARD_THRESHOLD
        )

        if title_equal or jaccard_match:
            matches.append((rec_ref, rec_title))

    if not matches:
        return ([], partial)

    match_desc = ", ".join(f"{ref} ({title!r})" for ref, title in matches)
    return (
        [
            FormFinding(
                rule="duplicate-open-change",
                location="front-matter.title",
                detail=(
                    f"duplicate-open-change: Draft duplicates open Change(s) {match_desc}; "
                    "reuse an existing Change or pass --allow-duplicate"
                ),
            )
        ],
        partial,
    )


def check_draft(
    draft: ChangeDraft,
    *,
    repo_root: Path | None = None,
    body_size_limit: int = DEFAULT_BODY_SIZE_LIMIT,
    published_draft: ChangeDraft | None = None,
    dated_history_globs: Sequence[str] = (),
    operator_instruction: str | None = None,
    parent_rationale: str | None = None,
    parent_output: str | None = None,
    store: ChangeStore | None = None,
    allow_duplicate: bool = False,
    runner: CommandRunner = default_runner,
) -> FormCheckResult:
    """Run standard form check plus creation-only guards on new Proposed Drafts."""
    result = check_form(
        draft,
        repo_root=repo_root,
        body_size_limit=body_size_limit,
        published_draft=published_draft,
        dated_history_globs=dated_history_globs,
        runner=runner,
    )
    maturity = draft.metadata.get("maturity")
    is_new_proposed = published_draft is None and maturity in (None, "Proposed")
    if not is_new_proposed:
        return result

    findings = list(result.findings)
    matched_parent: dict[str, str] | None = None
    duplicate_check_partial = False

    parent = draft.metadata.get("parent")
    if parent is None:
        findings.extend(_check_root_change_authorization(operator_instruction))
    elif isinstance(parent, str) and CHANGE_REF_RE.fullmatch(parent):
        parent_findings, matched_parent = _check_parent_match_rationale(
            parent,
            parent_rationale=parent_rationale,
            parent_output=parent_output,
            store=store,
        )
        findings.extend(parent_findings)

    if store is not None:
        dup_findings, duplicate_check_partial = _check_duplicate_open_change(
            draft,
            store=store,
            allow_duplicate=allow_duplicate,
        )
        findings.extend(dup_findings)

    return FormCheckResult(
        passed=len(findings) == 0,
        findings=findings,
        references=list(result.references),
        node_subsections=result.node_subsections,
        design_bundle_subsections=result.design_bundle_subsections,
        matched_parent=matched_parent,
        duplicate_check_partial=duplicate_check_partial,
    )


def record_new_change(
    store: ChangeStore,
    draft: ChangeDraft,
    *,
    repo_root: Path | None = None,
    grant_record_path: Path | None = None,
    actor: str | None = None,
    override_wip: bool = False,
    operator_instruction: str | None = None,
    parent_rationale: str | None = None,
    allow_duplicate: bool = False,
    dated_history_globs: Sequence[str] = (),
    runner: CommandRunner = default_runner,
) -> dict[str, Any]:
    """Enforce creation guards in exact order and record a new Proposed Change."""
    # 1. proposed-only
    requested_maturity = draft.metadata.get("maturity")
    if requested_maturity is not None and requested_maturity != "Proposed":
        finding = FormFinding(
            rule="proposed-only",
            location="front-matter.maturity",
            detail=f"recording admits only Maturity 'Proposed', got {requested_maturity!r}",
        )
        raise RecordOperationError(
            "proposed_only",
            finding.detail,
            findings=[finding],
        )

    normalized_meta = dict(draft.metadata)
    normalized_meta["maturity"] = "Proposed"
    normalized_meta["lifecycle"] = "Submitted"
    normalized_draft = ChangeDraft(metadata=normalized_meta, body=draft.body)

    # 2. standard check_form rules
    check = check_form(
        normalized_draft,
        repo_root=repo_root,
        body_size_limit=store.body_size_limit,
        dated_history_globs=dated_history_globs,
        runner=runner,
    )
    if not check.passed:
        raise RecordOperationError(
            "form_check_failed",
            f"form check failed with {len(check.findings)} finding(s)",
            findings=check.findings,
        )

    # 3. root-change-authorization (parent is None) or parent-match-rationale (parent is not None)
    matched_parent: dict[str, str] | None = None
    parent = normalized_meta.get("parent")
    if parent is None:
        root_findings = _check_root_change_authorization(operator_instruction)
        if root_findings:
            raise RecordOperationError(
                "root-change-authorization",
                root_findings[0].detail,
                findings=root_findings,
            )
    else:
        parent_findings, matched_parent = _check_parent_match_rationale(
            str(parent),
            parent_rationale=parent_rationale,
            store=store,
        )
        if parent_findings:
            raise RecordOperationError(
                "parent-match-rationale",
                parent_findings[0].detail,
                findings=parent_findings,
            )

    # 4. wip-limit
    product = str(normalized_meta["product"])
    listed_open: dict[str, Any] | None = None
    wip_policy = parse_wip_policy(grant_record_path, product)
    if wip_policy.limit is not None:
        listed_open = store.list_records(
            product=product,
            lifecycle=list(OPEN_LIFECYCLES),
        )
        if listed_open.get("partial"):
            raise ChangeStoreError(
                "partial_read",
                f"open-Change listing for {product!r} was partial; cannot evaluate WIP limit",
            )
        open_count = len(listed_open["records"])
        if open_count >= wip_policy.limit:
            authorized = override_wip and (
                actor == "Operator"
                or (actor is not None and actor in wip_policy.override_delegates)
                or "Every Position" in wip_policy.override_delegates
            )
            if not authorized:
                finding = FormFinding(
                    rule="wip-limit",
                    location="front-matter.product",
                    detail=f"Product {product!r} is at open-Change WIP limit ({open_count}/{wip_policy.limit}) without an authorized override",
                )
                raise RecordOperationError(
                    "wip_limit",
                    finding.detail,
                    findings=[finding],
                )

    # 5. duplicate-open-change
    dup_findings, duplicate_check_partial = _check_duplicate_open_change(
        normalized_draft,
        store=store,
        allow_duplicate=allow_duplicate,
        listed=listed_open,
    )
    if dup_findings:
        raise RecordOperationError(
            "duplicate-open-change",
            dup_findings[0].detail,
            findings=dup_findings,
        )

    recorded = dict(store.record_change(normalized_meta, normalized_draft.body))
    if matched_parent is not None:
        recorded["matched_parent"] = matched_parent
    if duplicate_check_partial:
        recorded["duplicate_check_partial"] = True
    return recorded


def publish_change_revision(
    store: ChangeStore,
    ref: str,
    expected_revision: str,
    *,
    draft: ChangeDraft | None = None,
    metadata_patch: Mapping[str, Any] | None = None,
    body: str | None = None,
    repo_root: Path | None = None,
    published_draft: ChangeDraft | None = None,
    dated_history_globs: Sequence[str] = (),
    runner: CommandRunner = default_runner,
) -> dict[str, Any]:
    """Check form and revision currency, preserve base on metadata-only writes, and publish."""
    current_resp = store.read_record(
        ref,
        include_history=False,
        include_transitions=False,
    )
    current = current_resp["record"]
    if current["revision"] != expected_revision:
        raise ChangeStoreError(
            "stale_revision",
            f"stored revision {current['revision']!r} differs from expected {expected_revision!r}",
            detail={
                "ref": ref,
                "expected_revision": expected_revision,
                "stored_revision": current["revision"],
            },
        )

    patch: dict[str, Any] = dict(metadata_patch) if metadata_patch is not None else {}
    target_body = body

    if draft is not None:
        target_body = draft.body
        for key in DRAFT_METADATA_KEYS:
            if key in draft.metadata:
                patch[key] = draft.metadata[key]

    writes_body = target_body is not None and target_body != current["body"]
    merged_maturity = patch.get("maturity", current.get("maturity"))
    sliced_base_change = (
        (merged_maturity == "Sliced" or current.get("maturity") == "Sliced")
        and "base" in patch
        and patch.get("base") != current.get("base")
    )

    if not writes_body and not sliced_base_change:
        patch.pop("base", None)

    merged_meta: dict[str, Any] = {key: current.get(key) for key in DRAFT_METADATA_KEYS}
    merged_meta.update(patch)
    merged_body = (
        target_body
        if writes_body and target_body is not None
        else str(current.get("body") or "")
    )
    check_draft = ChangeDraft(metadata=merged_meta, body=merged_body)
    effective_published = published_draft
    if effective_published is None and (
        current.get("maturity") == "Sliced" or merged_maturity == "Sliced"
    ):
        effective_published = ChangeDraft(
            metadata={key: current.get(key) for key in DRAFT_METADATA_KEYS},
            body=str(current.get("body") or ""),
        )

    check = check_form(
        check_draft,
        repo_root=repo_root,
        body_size_limit=store.body_size_limit,
        published_draft=effective_published,
        dated_history_globs=dated_history_globs,
        runner=runner,
    )
    if not check.passed:
        raise RecordOperationError(
            "form_check_failed",
            f"form check failed with {len(check.findings)} finding(s)",
            findings=check.findings,
        )

    return store.publish_revision(
        ref,
        expected_revision,
        metadata_patch=patch,
        body=target_body if writes_body else None,
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: CommandRunner = default_runner,
    store: ChangeStore | None = None,
) -> int:
    """Command-line entry point for form check, recording, and revision publish."""
    parser = argparse.ArgumentParser(
        prog="record.py",
        description="Form check, record, and publish Change Drafts through a Change Store.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    check_p = subparsers.add_parser("check", help="Run the 4.0 form check on a Draft.")
    check_p.add_argument("--root", type=Path, required=True)
    check_p.add_argument("--draft", type=Path, required=True)
    check_p.add_argument("--published", type=Path, default=None)
    check_p.add_argument("--operator-instruction", type=str, default=None)
    check_p.add_argument("--operator-instruction-file", type=Path, default=None)
    check_p.add_argument("--parent-rationale", type=str, default=None)
    check_p.add_argument("--parent-rationale-file", type=Path, default=None)
    check_p.add_argument("--parent-output", type=str, default=None)
    check_p.add_argument("--parent-output-file", type=Path, default=None)
    check_p.add_argument("--check-store", action="store_true")
    check_p.add_argument("--allow-duplicate", action="store_true")

    rec_p = subparsers.add_parser("record", help="Record a new Proposed Change.")
    rec_p.add_argument("--root", type=Path, required=True)
    rec_p.add_argument("--draft", type=Path, required=True)
    rec_p.add_argument("--grant-record", type=Path, default=None)
    rec_p.add_argument("--actor", type=str, default=None)
    rec_p.add_argument("--override-wip", action="store_true")
    rec_p.add_argument("--operator-instruction", type=str, default=None)
    rec_p.add_argument("--operator-instruction-file", type=Path, default=None)
    rec_p.add_argument("--parent-rationale", type=str, default=None)
    rec_p.add_argument("--parent-rationale-file", type=Path, default=None)
    rec_p.add_argument("--allow-duplicate", action="store_true")

    pub_p = subparsers.add_parser("publish", help="Publish a revision of a Change.")
    pub_p.add_argument("--root", type=Path, required=True)
    pub_p.add_argument("--ref", type=str, required=True)
    pub_p.add_argument("--expected-revision", type=str, required=True)
    pub_p.add_argument("--draft", type=Path, default=None)
    pub_p.add_argument("--design", type=str, default=None)
    pub_p.add_argument("--clear-design", action="store_true")

    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        if args.command == "check":
            draft = parse_draft(args.draft.read_text(encoding="utf-8"))
            published = (
                parse_draft(args.published.read_text(encoding="utf-8"))
                if args.published is not None
                else None
            )
            active_store: ChangeStore | None = None
            if args.check_store:
                active_store = (
                    store if store is not None else open_store(args.root, runner=runner)
                )
            result = check_draft(
                draft,
                repo_root=args.root,
                body_size_limit=(
                    active_store.body_size_limit
                    if active_store is not None
                    else DEFAULT_BODY_SIZE_LIMIT
                ),
                published_draft=published,
                operator_instruction=_resolve_text_argument(
                    args.operator_instruction, args.operator_instruction_file
                ),
                parent_rationale=_resolve_text_argument(
                    args.parent_rationale, args.parent_rationale_file
                ),
                parent_output=_resolve_text_argument(
                    args.parent_output, args.parent_output_file
                ),
                store=active_store,
                allow_duplicate=args.allow_duplicate,
                runner=runner,
            )
            print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
            return 0 if result.passed else 1

        active_store = (
            store if store is not None else open_store(args.root, runner=runner)
        )
        if args.command == "record":
            draft = parse_draft(args.draft.read_text(encoding="utf-8"))
            output = record_new_change(
                active_store,
                draft,
                repo_root=args.root,
                grant_record_path=args.grant_record,
                actor=args.actor,
                override_wip=args.override_wip,
                operator_instruction=_resolve_text_argument(
                    args.operator_instruction, args.operator_instruction_file
                ),
                parent_rationale=_resolve_text_argument(
                    args.parent_rationale, args.parent_rationale_file
                ),
                allow_duplicate=args.allow_duplicate,
                runner=runner,
            )
            print(json.dumps(output, indent=2, sort_keys=True))
            return 0

        if args.command == "publish":
            draft_obj = (
                parse_draft(args.draft.read_text(encoding="utf-8"))
                if args.draft is not None
                else None
            )
            patch: dict[str, Any] | None = None
            if args.clear_design:
                patch = {"design": None}
            elif args.design is not None:
                patch = {"design": args.design}
            output = publish_change_revision(
                active_store,
                args.ref,
                args.expected_revision,
                draft=draft_obj,
                metadata_patch=patch,
                repo_root=args.root,
                runner=runner,
            )
            print(json.dumps(output, indent=2, sort_keys=True))
            return 0
    except (ChangeStoreError, RecordOperationError) as exc:
        print(json.dumps(exc.to_dict(), indent=2, sort_keys=True))
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
