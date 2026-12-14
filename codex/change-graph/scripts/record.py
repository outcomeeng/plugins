"""Change Draft form check, recording, and revision publish over a Change Store."""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import parse_qs, urlsplit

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
        OPEN_LIFECYCLES,
        PRIMARY_VALUES,
        PRIORITIES,
        ChangeStore,
        ChangeStoreError,
        is_valid_uri,
        open_store,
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
    OPEN_LIFECYCLES = _st.OPEN_LIFECYCLES
    PRIMARY_VALUES = _st.PRIMARY_VALUES
    PRIORITIES = _st.PRIORITIES
    ChangeStore = _st.ChangeStore
    ChangeStoreError = _st.ChangeStoreError
    is_valid_uri = _st.is_valid_uri
    open_store = _st.open_store

TITLE_WORD_LIMIT: Final = 15
INTENT_WORD_LIMIT: Final = 120
NODE_BOUND: Final = 5
PARENT_RATIONALE_MIN_WORDS: Final = 5
DUPLICATE_JACCARD_THRESHOLD: Final = 0.50
DUPLICATE_MIN_SHARED_TOKENS: Final = 2
INTENT_SECTION: Final = "Statement of Intent"
FRAME_SECTION: Final = "Frame"
OLD_FORM_SECTION: Final = "Declarations"
EMERGENCY_HOTFIX_PREFIX: Final = "- Emergency hotfix:"
BASE_BOUND_MATURITIES: Final[frozenset[str]] = frozenset({"Sliced", "Applicable"})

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

_SHA_RE: Final = re.compile(r"^[0-9a-f]{40}$")
_NODE_SEG_RE: Final = re.compile(
    r"^(?P<index>NN|[1-9][0-9](?:[.][0-9]{2})*)-(?P<slug>[a-z][a-z0-9]*(?:-[a-z0-9]+)*)[.](?P<kind>[a-z]+)$"
)
_NODE_PATH_IN_TEXT_RE: Final = re.compile(
    r"\bspx(?:/(?:NN|[1-9][0-9](?:[.][0-9]{2})*)-[a-z][a-z0-9]*(?:-[a-z0-9]+)*[.](?:product|substrate|capability|domain|interface|surface|variant))+\b"
)
_FRAME_LINE_RE: Final = re.compile(r"^- `(?P<path>[^`\s]+)`:(?P<decision>.*)$")
_FRAME_NONE_RE: Final = re.compile(r"^- none(?::(?P<reason>.*))?$")
_FRAME_INFRA_RE: Final = re.compile(
    r"^- Infrastructure: [a-z0-9]+(?:-[a-z0-9]+)*(?:/[a-z0-9]+(?:-[a-z0-9]+)*)? "
    r"(?:none|`[^`\s]+`(?:, `[^`\s]+`)*)$"
)
_BINDING_RE: Final = re.compile(
    r"(?<![\w-])(?:refine|change|apply)/[1-9][0-9]*\b"
    r"|\brefs/changes/[1-9][0-9]*\b"
    r"|^\s*(?:- )?`?(?:reviewed|audited)`?:"
)
_PAGE_URL_RE: Final = re.compile(r"https?://[^\s)\]>`]*[^\s)\]>`.,;:]")
_FENCE_OPEN_RE: Final = re.compile(r"^(?P<fence>`{3,}|~{3,})(?P<info>.*)$")
_GIVEN_RE: Final = re.compile(r"^Given:\s*(?P<day>\d{4}-\d{2}-\d{2})\s*$")
_WIP_LIMIT_RE: Final = re.compile(
    r"^(?:-\s*)?(?:wip[_\s-]+limit|open[_\s-]+change[_\s-]+wip[_\s-]+limit)\s*:\s*(?P<limit>\d+)\s*$",
    re.IGNORECASE,
)
_WIP_OVERRIDE_RE: Final = re.compile(
    r"(?:override\s+wip|wip\s+override|record\s+past\s+(?:the\s+)?(?:wip\s+)?limit)",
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
    frame_nodes: int = 0
    matched_parent: dict[str, str] | None = None
    duplicate_check_partial: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "status": "pass" if self.passed else "fail",
            "findings": [item.to_dict() for item in self.findings],
            "frame_nodes": self.frame_nodes,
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


def _check_metadata(meta: Mapping[str, Any]) -> list[FormFinding]:
    """Judge the metadata of a record or Draft."""
    findings: list[FormFinding] = []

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
    elif (
        isinstance(maturity, str)
        and maturity in MATURITIES
        and isinstance(lifecycle, str)
    ):
        if lifecycle == "Refining" and maturity == "Applicable":
            findings.append(
                FormFinding(
                    rule="record-keys",
                    location="front-matter.lifecycle",
                    detail="lifecycle 'Refining' is only valid below Maturity 'Applicable'",
                )
            )
        elif lifecycle in ("Applying", "Verifying") and maturity != "Applicable":
            findings.append(
                FormFinding(
                    rule="record-keys",
                    location="front-matter.lifecycle",
                    detail=f"lifecycle {lifecycle!r} is only valid at Maturity 'Applicable'",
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

    return findings


def _outside_fences(lines: Sequence[str]) -> tuple[list[str], bool]:
    """Return the lines that stand outside every fenced block, and whether one stands among them."""
    outside: list[str] = []
    fence: str | None = None
    fenced = False
    for line in lines:
        if fence is None:
            open_match = _FENCE_OPEN_RE.match(line)
            if open_match is None:
                outside.append(line)
                continue
            fence = open_match.group("fence")
            fenced = True
        elif line.strip().startswith(fence) and set(line.strip()) == {fence[0]}:
            fence = None
    return outside, fenced


def _is_design_bundle_path(path: str) -> bool:
    parts = Path(path).parts
    return "design" in parts and parts[-1] != "design"


def _is_node_path(path: str) -> bool:
    match = _NODE_SEG_RE.match(Path(path).name)
    return match is not None and match.group("kind") in NODE_KINDS


def _page_version(url: str) -> tuple[str, str | None]:
    """Split a page link into the page it names and the version it pins, or None where it pins none."""
    parts = urlsplit(url)
    pinned = parse_qs(parts.query).get("v", [""])[0]
    version = pinned if pinned.isdigit() and int(pinned) > 0 else None
    return f"{parts.scheme}://{parts.netloc}{parts.path}".rstrip("/"), version


def _check_bundle_line(
    path: str, decision: str, design: object, location: str
) -> list[FormFinding]:
    linked = _PAGE_URL_RE.search(decision)
    page = _page_version(linked.group(0)) if linked is not None else None
    if page is None or page[1] is None:
        return [
            FormFinding(
                rule="frame-line",
                location=location,
                detail=f"the line of bundle {path} links no Design Document page at a ?v= version",
            )
        ]
    if not isinstance(design, str) or _page_version(design) != page:
        return [
            FormFinding(
                rule="design-link",
                location=location,
                detail=f"design names {design!r} and the line of bundle {path} names {page[0]}?v={page[1]}",
            )
        ]
    return []


def _check_frame(
    lines: Sequence[str], metadata: Mapping[str, Any]
) -> tuple[list[FormFinding], int]:
    """Judge each line of a Frame, and count the Nodes its lines name."""
    findings: list[FormFinding] = []
    nodes: set[str] = set()
    entries: list[str] = []
    for line in lines:
        if not line.strip():
            continue
        if line[0].isspace() and entries:
            entries[-1] = f"{entries[-1]} {line.strip()}"
        else:
            entries.append(line.rstrip())

    none_lines = 0
    for entry in entries:
        location = f"Frame: {entry[:60]}"
        none_match = _FRAME_NONE_RE.match(entry)
        if none_match is not None:
            none_lines += 1
            if not (none_match.group("reason") or "").strip():
                findings.append(
                    FormFinding(
                        rule="frame-none",
                        location=location,
                        detail="a Frame that declares nothing reads - none: and its reason",
                    )
                )
            continue
        if _BINDING_RE.search(entry):
            continue
        if entry.startswith("- Infrastructure:"):
            if not _FRAME_INFRA_RE.match(entry):
                findings.append(
                    FormFinding(
                        rule="infrastructure-form",
                        location=location,
                        detail="an infrastructure line reads - Infrastructure:, an Assertion slug, "
                        "then each Node path in a code span with a comma between two paths, or none",
                    )
                )
            continue
        line_match = _FRAME_LINE_RE.match(entry)
        if line_match is None or not line_match.group("decision").strip():
            findings.append(
                FormFinding(
                    rule="frame-line",
                    location=location,
                    detail="a Frame line reads - `<path>`: <decision>",
                )
            )
            continue
        path = line_match.group("path")
        if _is_node_path(path):
            nodes.add(path)
        if _is_design_bundle_path(path):
            findings.extend(
                _check_bundle_line(
                    path,
                    line_match.group("decision"),
                    metadata.get("design"),
                    location,
                )
            )

    if not entries:
        findings.append(
            FormFinding(
                rule="frame-none",
                location=FRAME_SECTION,
                detail="the Frame holds no line; one that declares nothing reads - none: and its reason",
            )
        )
    elif none_lines and len(entries) > 1:
        findings.append(
            FormFinding(
                rule="frame-none",
                location=FRAME_SECTION,
                detail="a Frame that declares nothing holds its none line alone",
            )
        )
    if metadata.get("maturity") == "Sliced" and len(nodes) > NODE_BOUND:
        findings.append(
            FormFinding(
                rule="node-bound",
                location=FRAME_SECTION,
                detail=f"the Frame of a Sliced Leaf names {len(nodes)} Nodes; maximum is {NODE_BOUND}",
            )
        )
    return findings, len(nodes)


def _intent_bullet_lines(body: str) -> list[str]:
    """Return stripped bullet lines outside fences inside ## Statement of Intent."""
    for name, sec_lines in _extract_sections(body):
        if name != INTENT_SECTION:
            continue
        outside, _ = _outside_fences(sec_lines)
        return [line.strip() for line in outside if line.strip().startswith("- ")]
    return []


def _emergency_hotfix_lines(body: str) -> list[str]:
    """Return all stripped - Emergency hotfix: lines outside fences inside ## Statement of Intent."""
    return [
        line
        for line in _intent_bullet_lines(body)
        if line.startswith(EMERGENCY_HOTFIX_PREFIX)
    ]


def _has_emergency_hotfix_line(body: str) -> bool:
    """Return True when ## Statement of Intent carries any - Emergency hotfix: bullet."""
    return bool(_emergency_hotfix_lines(body))


def has_emergency_hotfix_marker(body: str) -> bool:
    """Return True when ## Statement of Intent carries a non-empty - Emergency hotfix: citation."""
    for line in _intent_bullet_lines(body):
        if (
            line.startswith(EMERGENCY_HOTFIX_PREFIX)
            and line[len(EMERGENCY_HOTFIX_PREFIX) :].strip()
        ):
            return True
    return False


def _inject_emergency_hotfix_marker(body: str, citation: str) -> str:
    """Insert - Emergency hotfix: <citation> at the end of ## Statement of Intent when absent."""
    if _has_emergency_hotfix_line(body):
        return body
    clean_citation = " ".join(citation.strip().splitlines()).strip()
    if not clean_citation:
        return body
    marker_line = f"{EMERGENCY_HOTFIX_PREFIX} {clean_citation}"
    lines = body.splitlines()
    fence: str | None = None
    in_intent = False
    insert_after: int | None = None
    for idx, line in enumerate(lines):
        if fence is None:
            open_match = _FENCE_OPEN_RE.match(line)
            if open_match:
                fence = open_match.group("fence")
                continue
            if line.startswith("## ") and not line.startswith("### "):
                heading = line[3:].strip()
                if in_intent:
                    break
                if heading == INTENT_SECTION:
                    in_intent = True
                    insert_after = idx
                continue
            if in_intent and line.strip():
                insert_after = idx
        elif line.strip().startswith(fence[0] * len(fence)) and set(line.strip()) == {
            fence[0]
        }:
            fence = None
    if insert_after is None:
        return body
    updated = [*lines[: insert_after + 1], marker_line, *lines[insert_after + 1 :]]
    result = "\n".join(updated)
    if body.endswith("\n"):
        result += "\n"
    return result


def _check_intent(lines: Sequence[str]) -> list[FormFinding]:
    findings: list[FormFinding] = []
    items = [line.strip() for line in lines if line.strip().startswith("- ")]
    hotfix_items = [item for item in items if item.startswith(EMERGENCY_HOTFIX_PREFIX)]
    core_items = [
        item for item in items if not item.startswith(EMERGENCY_HOTFIX_PREFIX)
    ]
    prefixes = ("- Output:", "- Why:", "- Verification:")
    if len(core_items) != len(prefixes) or not all(
        item.startswith(prefix)
        for item, prefix in zip(core_items, prefixes, strict=True)
    ):
        findings.append(
            FormFinding(
                rule="statement-of-intent",
                location=INTENT_SECTION,
                detail="Statement of Intent must list - Output:, - Why:, and - Verification: in order",
            )
        )
    if len(hotfix_items) > 1 or any(
        not item[len(EMERGENCY_HOTFIX_PREFIX) :].strip() for item in hotfix_items
    ):
        findings.append(
            FormFinding(
                rule="statement-of-intent",
                location=INTENT_SECTION,
                detail="Statement of Intent admits at most one non-empty - Emergency hotfix: <citation> bullet",
            )
        )
    word_count = len(" ".join(lines).split())
    if word_count > INTENT_WORD_LIMIT:
        findings.append(
            FormFinding(
                rule="statement-of-intent",
                location=INTENT_SECTION,
                detail=f"Statement of Intent has {word_count} words; maximum is {INTENT_WORD_LIMIT}",
            )
        )
    return findings


def _check_body(
    draft: ChangeDraft, body_size_limit: int
) -> tuple[list[FormFinding], int]:
    """Judge a body in the Frame form, refusing one in the old form with that one finding."""
    sections = _extract_sections(draft.body)
    names = [name for name, _ in sections]
    if (
        INTENT_SECTION in names
        and OLD_FORM_SECTION in names
        and FRAME_SECTION not in names
    ):
        return [
            FormFinding(
                rule="old-form",
                location=OLD_FORM_SECTION,
                detail="the body holds ## Declarations; write it in the Frame form: "
                "## Statement of Intent, then ## Frame with one line per decision, "
                "and the declared files on the truth branch",
            )
        ], 0

    findings: list[FormFinding] = []
    body_bytes = len(draft.body.encode("utf-8"))
    if body_bytes > body_size_limit:
        findings.append(
            FormFinding(
                rule="size-limit",
                location="body",
                detail=f"body size {body_bytes} bytes exceeds store size limit {body_size_limit}",
            )
        )
    if names not in ([INTENT_SECTION], [INTENT_SECTION, FRAME_SECTION]):
        findings.append(
            FormFinding(
                rule="record-body",
                location="body",
                detail="body holds ## Statement of Intent, then ## Frame from Framed on, "
                f"and no other section; got {names}",
            )
        )
        return findings, 0
    for line in draft.body.splitlines():
        if line.startswith("## "):
            break
        if line.strip():
            findings.append(
                FormFinding(
                    rule="record-body",
                    location="body",
                    detail=f"a line stands before ## Statement of Intent: {line.strip()!r}",
                )
            )
            break

    by_name = dict(sections)
    intent_lines, intent_fenced = _outside_fences(by_name[INTENT_SECTION])
    frame_lines, frame_fenced = _outside_fences(by_name.get(FRAME_SECTION, []))
    findings.extend(_check_intent(intent_lines))
    if intent_fenced or frame_fenced:
        findings.append(
            FormFinding(
                rule="one-home",
                location="body",
                detail="the body holds file text; the truth branch holds each declared file",
            )
        )
    for line in [*intent_lines, *frame_lines]:
        if _BINDING_RE.search(line):
            findings.append(
                FormFinding(
                    rule="no-binding",
                    location="body",
                    detail=f"a line names a branch, a reviewed commit, or an audited commit: {line.strip()!r}",
                )
            )
    frame_nodes = 0
    if FRAME_SECTION in by_name:
        if draft.metadata.get("parent") is None and not has_emergency_hotfix_marker(
            draft.body
        ):
            findings.append(
                FormFinding(
                    rule="outcome-parent-required",
                    location=FRAME_SECTION,
                    detail=(
                        "outcome-parent-required: a root Change (parent: null) cannot hold ## Frame "
                        "unless authorized as a single-PR emergency hotfix carrying "
                        "- Emergency hotfix: <citation> in ## Statement of Intent"
                    ),
                )
            )
        frame_findings, frame_nodes = _check_frame(frame_lines, draft.metadata)
        findings.extend(frame_findings)
    return findings, frame_nodes


def check_form(
    draft: ChangeDraft,
    *,
    body_size_limit: int = DEFAULT_BODY_SIZE_LIMIT,
) -> FormCheckResult:
    """Validate a Change Draft against the form rules and return structured findings."""
    body_findings, frame_nodes = _check_body(draft, body_size_limit)
    findings = [*_check_metadata(draft.metadata), *body_findings]
    return FormCheckResult(
        passed=not findings,
        findings=findings,
        frame_nodes=frame_nodes,
    )


def _change_number(ref: str) -> int:
    return int(ref.rsplit("#", 1)[1])


def _origin_refs(
    repo_root: Path, *patterns: str, runner: CommandRunner
) -> dict[str, str]:
    """Map each ref of origin the patterns match to the commit it names."""
    listed = git_run(["ls-remote", "origin", *patterns], repo=repo_root, runner=runner)
    pairs = (line.split("\t", 1) for line in listed.splitlines())
    return {ref: commit for commit, ref in pairs}


def _numbered_refs(refs: Mapping[str, str], prefix: str) -> list[tuple[int, str, str]]:
    """List (number, ref, commit) of each ref that reads the prefix then a number, lowest first."""
    numbered: list[tuple[int, str, str]] = []
    for ref, commit in refs.items():
        match = re.fullmatch(re.escape(prefix) + r"([1-9][0-9]*)", ref)
        if match is not None:
            numbered.append((int(match.group(1)), ref, commit))
    return sorted(numbered)


def _cuts_for_prefix(refs: Mapping[str, str], first: str) -> list[tuple[str, str]]:
    cuts = [(first, refs[first])] if first in refs else []
    return cuts + [(ref, head) for _, ref, head in _numbered_refs(refs, f"{first}-")]


def _truth_cuts(
    repo_root: Path, number: int, *, runner: CommandRunner
) -> list[tuple[str, str]]:
    """List (ref, head) of each cut of a Change's truth branch on origin, the latest last.

    Canonical refine/<N> cuts take precedence; legacy change/<N> cuts serve as read
    fallback during cutover when origin holds no refine/<N> cut.
    """
    canonical = f"refs/heads/refine/{number}"
    legacy = f"refs/heads/change/{number}"
    refs = _origin_refs(
        repo_root,
        canonical,
        f"{canonical}-*",
        legacy,
        f"{legacy}-*",
        runner=runner,
    )
    canonical_cuts = _cuts_for_prefix(refs, canonical)
    if canonical_cuts:
        return canonical_cuts
    return _cuts_for_prefix(refs, legacy)


def _fetch(repo_root: Path, refs: Sequence[str], *, runner: CommandRunner) -> None:
    git_run(
        ["fetch", "--quiet", "--no-tags", "origin", *refs],
        repo=repo_root,
        runner=runner,
    )


def _cut_base(
    repo_root: Path, head: str, default_head: str, *, runner: CommandRunner
) -> str | None:
    """Return the commit of the default branch a branch is cut from.

    Both walks follow first parents, so the base stays the same once a merge brings the branch into the default branch.
    """
    walk = ["rev-list", "--first-parent"]
    mainline = set(
        git_run([*walk, default_head], repo=repo_root, runner=runner).split()
    )
    commits = git_run([*walk, head], repo=repo_root, runner=runner).split()
    return next((commit for commit in commits if commit in mainline), None)


def _latest_cut(
    repo_root: Path, number: int, *, runner: CommandRunner
) -> tuple[str, str, str | None, str] | None:
    """Return (ref, head, base, default head) of the latest cut, or None where the Change has none."""
    cuts = _truth_cuts(repo_root, number, runner=runner)
    if not cuts:
        return None
    ref, head = cuts[-1]
    default_head = _origin_refs(repo_root, "HEAD", runner=runner)["HEAD"]
    _fetch(repo_root, ["HEAD", ref], runner=runner)
    base = _cut_base(repo_root, head, default_head, runner=runner)
    return ref, head, base, default_head


def _check_truth_base(
    number: int, base: object, *, repo_root: Path, runner: CommandRunner
) -> list[FormFinding]:
    """Refuse a base the latest cut of the truth branch is not cut from."""
    cut = _latest_cut(repo_root, number, runner=runner)
    if cut is not None and cut[2] is not None and cut[2] == base:
        return []
    if cut is None:
        stands = f"origin holds no refine/{number}"
    else:
        stands = f"{cut[0].removeprefix('refs/heads/')} is cut from {cut[2]}"
    return [
        FormFinding(
            rule="draft-base",
            location="front-matter.base",
            detail=f"base {base} is not the commit the truth branch is cut from: {stands}",
        )
    ]


def _keeps_review(
    number: int, new_base: object, *, repo_root: Path, runner: CommandRunner
) -> str | None:
    """Return why a new base does not keep the review of a Sliced record, or None where it does."""
    cut = _latest_cut(repo_root, number, runner=runner)
    if cut is None or cut[2] != new_base:
        branch_label = (
            cut[0].removeprefix("refs/heads/")
            if cut is not None
            else f"refine/{number}"
        )
        return f"the latest cut of {branch_label} is not cut from it"
    _, head, base, default_head = cut
    prefix = f"refs/changes/{number}/reviewed/"
    reviews = _numbered_refs(
        _origin_refs(repo_root, f"{prefix}*", runner=runner), prefix
    )
    if not reviews:
        return f"origin holds no reviewed head under {prefix}"
    _, reviewed_ref, reviewed = reviews[-1]
    _fetch(repo_root, [reviewed_ref], runner=runner)
    reviewed_base = _cut_base(repo_root, reviewed, default_head, runner=runner)
    if reviewed_base is None:
        return f"{reviewed_ref} is cut from no commit of the default branch"
    diff = ["diff-tree", "-r", "--raw", "--no-abbrev", "--no-renames"]
    before = git_run([*diff, reviewed_base, reviewed], repo=repo_root, runner=runner)
    after = git_run([*diff, str(base), head], repo=repo_root, runner=runner)
    if before != after:
        return "the diff of a declared file differs from the reviewed one"
    return None


def _check_base_change(
    number: int,
    maturity: object,
    new_base: object,
    *,
    repo_root: Path | None,
    runner: CommandRunner,
) -> list[FormFinding]:
    """Refuse a new base on an Applicable record, and on a Sliced one whose re-cut does not keep the review."""
    if maturity == "Applicable":
        reason: str | None = "the truth branch of an Applicable Change is immutable"
    elif repo_root is None:
        reason = "no repository was named to read its re-cut from"
    else:
        try:
            reason = _keeps_review(number, new_base, repo_root=repo_root, runner=runner)
        except RuntimeCommandError as exc:
            reason = str(exc)
    if reason is None:
        return []
    return [
        FormFinding(
            rule="operator-bound-base",
            location="front-matter.base",
            detail=f"base {new_base} is refused: {reason}; re-cut the truth branch from the new base, "
            "or lower the Change to Framed where the new base changes the reviewed diff",
        )
    ]


def _keep_truth_cuts(
    store: ChangeStore, parent: str, *, repo_root: Path, runner: CommandRunner
) -> None:
    """Keep every cut of a Leaf's truth branch as a read-only ref before its first Child makes it a Parent."""
    listed = store.list_children(parent)
    if listed["children"]:
        return
    if listed.get("partial"):
        raise ChangeStoreError(
            "partial_read",
            f"the listing of the Children of {parent} was partial; cannot tell its first Child",
            detail={"ref": parent},
        )
    number = _change_number(parent)
    prefix = f"refs/changes/{number}/kept/"
    try:
        cuts = _truth_cuts(repo_root, number, runner=runner)
        if not cuts:
            return
        kept = _origin_refs(repo_root, f"{prefix}*", runner=runner)
        numbered = _numbered_refs(kept, prefix)
        last = numbered[-1][0] if numbered else 0
        unkept = [(ref, head) for ref, head in cuts if head not in kept.values()]
        for index, (ref, head) in enumerate(unkept, start=last + 1):
            _fetch(repo_root, [ref], runner=runner)
            git_run(
                ["push", "--quiet", "origin", f"{head}:{prefix}{index}"],
                repo=repo_root,
                runner=runner,
            )
    except RuntimeCommandError as exc:
        raise RecordOperationError(
            "truth_branch_not_kept",
            f"cannot keep the truth branch of {parent} before its first Child: {exc}",
        ) from exc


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
        if name != INTENT_SECTION:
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


def _extract_node_paths(text: str) -> frozenset[str]:
    return frozenset(_NODE_PATH_IN_TEXT_RE.findall(text))


def _extract_frame_node_paths(body: str) -> frozenset[str]:
    found: set[str] = set()
    for name, sec_lines in _extract_sections(body):
        if name != FRAME_SECTION:
            continue
        for raw_line in sec_lines:
            match = _FRAME_LINE_RE.match(raw_line.strip())
            if match is not None:
                found.update(_NODE_PATH_IN_TEXT_RE.findall(match.group("path")))
    return frozenset(found)


def is_shell_parent_restated_output(
    parent_body: str, child_body: str
) -> tuple[bool, str]:
    """Return True when a sole Child's Output restates a root Parent's Output on the same Nodes."""
    p_out = _extract_statement_output(parent_body)
    c_out = _extract_statement_output(child_body)
    if not p_out or not c_out:
        return False, ""
    p_nodes = _extract_node_paths(p_out) | _extract_frame_node_paths(parent_body)
    c_nodes = _extract_node_paths(c_out) | _extract_frame_node_paths(child_body)
    if p_nodes and c_nodes and p_nodes != c_nodes:
        return False, ""
    p_prose = _substantive_tokens(_NODE_PATH_IN_TEXT_RE.sub(" ", p_out))
    c_prose = _substantive_tokens(_NODE_PATH_IN_TEXT_RE.sub(" ", c_out))
    p_full = _substantive_tokens(p_out)
    c_full = _substantive_tokens(c_out)
    prose_j = (
        len(p_prose & c_prose) / len(p_prose | c_prose) if (p_prose and c_prose) else 0.0
    )
    full_j = (
        len(p_full & c_full) / len(p_full | c_full) if (p_full and c_full) else 0.0
    )
    same_nodes = bool(p_nodes) and p_nodes == c_nodes
    child_has_frame = any(name == FRAME_SECTION for name, _ in _extract_sections(child_body))
    if same_nodes and max(prose_j, full_j) >= DUPLICATE_JACCARD_THRESHOLD:
        return True, f"same Nodes {sorted(p_nodes)}, Jaccard={max(prose_j, full_j):.2f}"
    if not p_nodes and child_has_frame and prose_j >= DUPLICATE_JACCARD_THRESHOLD:
        return True, f"restated framed Output, Jaccard={prose_j:.2f}"
    return False, ""


def _check_shell_parent_restated_output(
    store: ChangeStore,
    *,
    parent_ref: str,
    child_body: str,
    child_ref: str | None = None,
    is_published: bool = False,
) -> list[FormFinding]:
    try:
        parent_rec = store.read_record(
            parent_ref, include_history=False, include_transitions=False
        )["record"]
    except ChangeStoreError:
        return []
    parent_body = str(parent_rec.get("body") or "")
    if parent_rec.get("parent") is not None or has_emergency_hotfix_marker(parent_body):
        return []
    restated, detail = is_shell_parent_restated_output(parent_body, child_body)
    if not restated:
        return []
    listed = store.list_children(parent_ref)
    if listed.get("partial"):
        raise ChangeStoreError(
            "partial_read",
            f"child listing for {parent_ref!r} was partial; cannot verify shell-Parent guard",
        )
    active_children = [
        c for c in listed.get("children", ()) if c.get("lifecycle") != "Abandoned"
    ]
    if child_ref is not None:
        if any(c.get("ref") != child_ref for c in active_children):
            return []
    elif is_published:
        if len(active_children) > 1:
            return []
    elif active_children:
        return []
    return [
        FormFinding(
            rule="outcome-parent-required",
            location="front-matter.parent",
            detail=(
                f"outcome-parent-required: {parent_ref} is a single-Child shell Parent "
                f"whose sole Child restates its Output ({detail}); frame a broader Outcome "
                "Parent or authorize a single-PR emergency hotfix"
            ),
        )
    ]


def _check_shell_root_against_sole_child(
    store: ChangeStore, *, root_ref: str, root_body: str
) -> list[FormFinding]:
    if has_emergency_hotfix_marker(root_body):
        return []
    listed = store.list_children(root_ref)
    if listed.get("partial"):
        raise ChangeStoreError(
            "partial_read",
            f"child listing for {root_ref!r} was partial; cannot verify shell-Parent guard",
        )
    active = [
        c for c in listed.get("children", ()) if c.get("lifecycle") != "Abandoned"
    ]
    if len(active) != 1:
        return []
    try:
        sole_child = store.read_record(
            str(active[0]["ref"]), include_history=False, include_transitions=False
        )["record"]
    except ChangeStoreError:
        return []
    restated, detail = is_shell_parent_restated_output(
        root_body, str(sole_child.get("body") or "")
    )
    if not restated:
        return []
    return [
        FormFinding(
            rule="outcome-parent-required",
            location=INTENT_SECTION,
            detail=(
                f"outcome-parent-required: {root_ref} is a single-Child shell Parent "
                f"whose sole Child {active[0]['ref']} restates its Output ({detail})"
            ),
        )
    ]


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


def _check_emergency_hotfix_pairing(
    body: str,
    *,
    parent: object,
    emergency_hotfix: bool,
) -> list[FormFinding]:
    has_marker = _has_emergency_hotfix_line(body)
    if parent is not None:
        if emergency_hotfix or has_marker:
            return [
                FormFinding(
                    rule="outcome-parent-required",
                    location="front-matter.parent",
                    detail=(
                        "outcome-parent-required: --emergency-hotfix and - Emergency hotfix: "
                        "markers are admitted only on root Changes (parent: null), never on Child Changes"
                    ),
                )
            ]
        return []
    if has_marker and not emergency_hotfix:
        return [
            FormFinding(
                rule="outcome-parent-required",
                location=INTENT_SECTION,
                detail=(
                    "outcome-parent-required: a root Draft carrying - Emergency hotfix: "
                    "on creation requires --emergency-hotfix"
                ),
            )
        ]
    return []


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
    emergency_hotfix: bool = False,
    child_ref: str | None = None,
    runner: CommandRunner = default_runner,
) -> FormCheckResult:
    """Run standard form check plus creation-only guards on unpublished Drafts."""
    del dated_history_globs, runner
    if repo_root is not None and not Path(repo_root).is_dir():
        return FormCheckResult(
            passed=False,
            findings=[
                FormFinding(
                    rule="invalid-repo-root",
                    location="repo_root",
                    detail=f"repo_root must be an existing directory, got {repo_root!s}",
                )
            ],
            frame_nodes=(),
        )

    maturity = draft.metadata.get("maturity")
    is_unpublished = published_draft is None
    parent = draft.metadata.get("parent")
    effective_draft = draft
    if (
        is_unpublished
        and emergency_hotfix
        and parent is None
        and isinstance(operator_instruction, str)
        and operator_instruction.strip()
        and not _has_emergency_hotfix_line(draft.body)
    ):
        effective_draft = ChangeDraft(
            metadata=draft.metadata,
            body=_inject_emergency_hotfix_marker(draft.body, operator_instruction),
        )

    result = check_form(
        effective_draft,
        body_size_limit=body_size_limit,
    )
    if any(item.rule == "old-form" for item in result.findings):
        return result
    if not is_unpublished:
        if (
            store is not None
            and isinstance(parent, str)
            and CHANGE_REF_RE.fullmatch(parent)
        ):
            extra = _check_shell_parent_restated_output(
                store,
                parent_ref=parent,
                child_body=effective_draft.body,
                child_ref=child_ref,
                is_published=True,
            )
            if extra:
                return FormCheckResult(
                    passed=False,
                    findings=[*result.findings, *extra],
                    frame_nodes=result.frame_nodes,
                )
        return result

    findings: list[FormFinding] = []
    if maturity is not None and maturity != "Proposed":
        findings.append(
            FormFinding(
                rule="proposed-only",
                location="front-matter.maturity",
                detail=f"unpublished Draft admits only Maturity 'Proposed', got {maturity!r}",
            )
        )
    findings.extend(result.findings)
    matched_parent: dict[str, str] | None = None
    duplicate_check_partial = False

    if parent is None:
        findings.extend(_check_root_change_authorization(operator_instruction))
        findings.extend(
            _check_emergency_hotfix_pairing(
                effective_draft.body,
                parent=None,
                emergency_hotfix=emergency_hotfix,
            )
        )
    elif isinstance(parent, str) and CHANGE_REF_RE.fullmatch(parent):
        findings.extend(
            _check_emergency_hotfix_pairing(
                effective_draft.body,
                parent=parent,
                emergency_hotfix=emergency_hotfix,
            )
        )
        parent_findings, matched_parent = _check_parent_match_rationale(
            parent,
            parent_rationale=parent_rationale,
            parent_output=parent_output,
            store=store,
        )
        findings.extend(parent_findings)
        if store is not None:
            findings.extend(
                _check_shell_parent_restated_output(
                    store, parent_ref=parent, child_body=effective_draft.body
                )
            )

    if store is not None:
        dup_findings, duplicate_check_partial = _check_duplicate_open_change(
            effective_draft,
            store=store,
            allow_duplicate=allow_duplicate,
        )
        findings.extend(dup_findings)

    return FormCheckResult(
        passed=len(findings) == 0,
        findings=findings,
        frame_nodes=result.frame_nodes,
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
    emergency_hotfix: bool = False,
    dated_history_globs: Sequence[str] = (),
    runner: CommandRunner = default_runner,
) -> dict[str, Any]:
    """Enforce creation guards in exact order, keep truth cuts on split, and record a new Proposed Change."""
    del dated_history_globs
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
    normalized_body = draft.body
    parent = normalized_meta.get("parent")
    if (
        parent is None
        and emergency_hotfix
        and isinstance(operator_instruction, str)
        and operator_instruction.strip()
        and not _has_emergency_hotfix_line(normalized_body)
    ):
        normalized_body = _inject_emergency_hotfix_marker(
            normalized_body, operator_instruction
        )
    normalized_draft = ChangeDraft(metadata=normalized_meta, body=normalized_body)

    # 2. standard check_form rules (including outcome-parent-required for ## Frame on non-hotfix roots)
    check = check_form(
        normalized_draft,
        body_size_limit=store.body_size_limit,
    )
    if not check.passed:
        raise RecordOperationError(
            "form_check_failed",
            f"form check failed with {len(check.findings)} finding(s)",
            findings=check.findings,
        )

    # 3. root-change-authorization (+ emergency-hotfix pairing) or parent-match-rationale (+ Child hotfix refusal)
    matched_parent: dict[str, str] | None = None
    if parent is None:
        root_findings = _check_root_change_authorization(operator_instruction)
        if root_findings:
            raise RecordOperationError(
                "root-change-authorization",
                root_findings[0].detail,
                findings=root_findings,
            )
        hotfix_findings = _check_emergency_hotfix_pairing(
            normalized_draft.body,
            parent=None,
            emergency_hotfix=emergency_hotfix,
        )
        if hotfix_findings:
            raise RecordOperationError(
                "outcome-parent-required",
                hotfix_findings[0].detail,
                findings=hotfix_findings,
            )
    else:
        hotfix_findings = _check_emergency_hotfix_pairing(
            normalized_draft.body,
            parent=parent,
            emergency_hotfix=emergency_hotfix,
        )
        if hotfix_findings:
            raise RecordOperationError(
                "outcome-parent-required",
                hotfix_findings[0].detail,
                findings=hotfix_findings,
            )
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
        shell_findings = _check_shell_parent_restated_output(
            store, parent_ref=str(parent), child_body=normalized_draft.body
        )
        if shell_findings:
            raise RecordOperationError(
                "outcome-parent-required",
                shell_findings[0].detail,
                findings=shell_findings,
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

    if isinstance(parent, str) and repo_root is not None:
        _keep_truth_cuts(store, parent, repo_root=repo_root, runner=runner)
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
    runner: CommandRunner = default_runner,
) -> dict[str, Any]:
    """Check revision currency and what the publish writes, and publish it.

    A publish that writes no body skips the body check, and keeps the base unless it moves the base of a record whose
    base a review binds. A metadata patch overrides the Draft.
    """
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

    patch: dict[str, Any] = {}
    target_body = body
    if draft is not None:
        target_body = draft.body
        for key in DRAFT_METADATA_KEYS:
            if key in draft.metadata:
                patch[key] = draft.metadata[key]
    patch.update(metadata_patch or {})

    maturity = current.get("maturity")
    writes_body = target_body is not None and target_body != current["body"]
    moves_bound_base = (
        maturity in BASE_BOUND_MATURITIES
        and "base" in patch
        and patch["base"] != current.get("base")
    )
    if not writes_body and not moves_bound_base:
        patch.pop("base", None)

    merged: dict[str, Any] = {key: current.get(key) for key in DRAFT_METADATA_KEYS}
    merged.update(patch)
    findings = _check_metadata(merged)
    for field_name in ("maturity", "lifecycle"):
        if field_name in patch and patch[field_name] != current.get(field_name):
            findings.append(
                FormFinding(
                    rule="transition-only-field",
                    location=f"front-matter.{field_name}",
                    detail=(
                        f"cannot change {field_name} from {current.get(field_name)!r} "
                        f"to {patch[field_name]!r} via publish; use a Transition instead"
                    ),
                )
            )
    if writes_body:
        check_draft = ChangeDraft(metadata=merged, body=str(target_body))
        body_findings, _ = _check_body(check_draft, store.body_size_limit)
        findings.extend(body_findings)
        stored_hotfix_lines = _emergency_hotfix_lines(str(current.get("body") or ""))
        new_hotfix_lines = _emergency_hotfix_lines(str(target_body))
        if merged.get("parent") is not None and new_hotfix_lines:
            findings.append(
                FormFinding(
                    rule="outcome-parent-required",
                    location="front-matter.parent",
                    detail=(
                        "outcome-parent-required: Child Changes cannot carry "
                        "- Emergency hotfix: markers"
                    ),
                )
            )
        elif (
            merged.get("parent") is None
            and new_hotfix_lines
            and new_hotfix_lines != stored_hotfix_lines
        ):
            findings.append(
                FormFinding(
                    rule="outcome-parent-required",
                    location=INTENT_SECTION,
                    detail=(
                        "outcome-parent-required: cannot add or alter "
                        "- Emergency hotfix: via publish; authorize single-PR "
                        "emergency hotfixes at record creation with "
                        "--emergency-hotfix and --operator-instruction"
                    ),
                )
            )
        if isinstance(merged.get("parent"), str) and CHANGE_REF_RE.fullmatch(
            str(merged["parent"])
        ):
            findings.extend(
                _check_shell_parent_restated_output(
                    store,
                    parent_ref=str(merged["parent"]),
                    child_body=str(target_body),
                    child_ref=ref,
                )
            )
        elif merged.get("parent") is None:
            findings.extend(
                _check_shell_root_against_sole_child(
                    store, root_ref=ref, root_body=str(target_body)
                )
            )
        sections = {name for name, _ in _extract_sections(check_draft.body)}
        if (
            repo_root is not None
            and "Sliced" in (maturity, merged.get("maturity"))
            and FRAME_SECTION in sections
        ):
            try:
                findings.extend(
                    _check_truth_base(
                        _change_number(ref),
                        merged.get("base"),
                        repo_root=repo_root,
                        runner=runner,
                    )
                )
            except RuntimeCommandError as exc:
                findings.append(
                    FormFinding(
                        rule="draft-base",
                        location="front-matter.base",
                        detail=f"cannot read the truth branch: {exc}",
                    )
                )
    if moves_bound_base:
        findings.extend(
            _check_base_change(
                _change_number(ref),
                maturity,
                patch["base"],
                repo_root=repo_root,
                runner=runner,
            )
        )
    if findings:
        raise RecordOperationError(
            "form_check_failed",
            f"form check failed with {len(findings)} finding(s)",
            findings=findings,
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
    check_p.add_argument("--ref", type=str, default=None)
    check_p.add_argument("--operator-instruction", type=str, default=None)
    check_p.add_argument("--operator-instruction-file", type=Path, default=None)
    check_p.add_argument("--parent-rationale", type=str, default=None)
    check_p.add_argument("--parent-rationale-file", type=Path, default=None)
    check_p.add_argument("--parent-output", type=str, default=None)
    check_p.add_argument("--parent-output-file", type=Path, default=None)
    check_p.add_argument("--check-store", action="store_true")
    check_p.add_argument("--allow-duplicate", action="store_true")
    check_p.add_argument("--emergency-hotfix", action="store_true")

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
    rec_p.add_argument("--emergency-hotfix", action="store_true")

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
                emergency_hotfix=args.emergency_hotfix,
                child_ref=args.ref,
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
                emergency_hotfix=args.emergency_hotfix,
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
