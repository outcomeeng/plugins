"""Deterministic authoring mechanics for /product-graph author (declare, specify, implement, fix)."""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shlex
import sys
import time
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from launch import assemble_launch_prompt
from runtime import CommandRunner, RuntimeCommandError, default_runner

VALID_NODE_KINDS: tuple[str, ...] = (
    "product",
    "substrate",
    "capability",
    "domain",
    "interface",
    "surface",
    "variant",
)
OUTPUT_NODE_KINDS: frozenset[str] = frozenset(
    {
        "substrate",
        "capability",
        "domain",
        "interface",
        "surface",
        "variant",
    }
)
FORBIDDEN_SURFACE_DIRS: frozenset[str] = frozenset(
    {"audits", "tests", "evals", "probes", "knowledge"}
)
VALID_MALLEABILITIES = frozenset({"spec", "verification", "implementation"})
MAX_RULES_PER_GROUP = 10
PRODUCT_PART_MARKER = "\n## This repository\n"

CANONICAL_NODE_OPENINGS: dict[str, tuple[str, ...]] = {
    "substrate": ("SUPPLIES", "SO THAT", "CAN"),
    "capability": ("PROVIDES", "SO THAT", "CAN"),
    "domain": ("OWNS", "SO THAT", "CAN"),
    "interface": ("ADAPTS", "FOR", "SO THAT", "CAN"),
    "surface": ("EXPOSES", "TO", "SO THAT", "CAN"),
}
CANONICAL_RECORD_OPENINGS: dict[str, tuple[str, ...]] = {
    "pdr": ("GOVERNS", "SO THAT", "CAN RELY ON"),
    "adr": ("CONSTRAINS", "TO", "SO THAT"),
}
MANIFEST_LANGUAGE_SKILLS: tuple[tuple[str, str], ...] = (
    ("pyproject.toml", "python"),
    ("tsconfig.json", "typescript"),
    ("Cargo.toml", "rust"),
    ("go.mod", "go"),
)

INDEX_PREFIX_RE = re.compile(
    r"^([1-9][0-9](?:[.][0-9]{2})*)-([a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*)"
)
NODE_DIR_RE = re.compile(
    r"^(NN|[1-9][0-9](?:[.][0-9]{2})*)-([a-z][a-z0-9]*(?:-[a-z0-9]+)*)[.]([a-z]+)$"
)
DECISION_FILE_RE = re.compile(
    r"^(NN|[1-9][0-9](?:[.][0-9]{2})*)-([a-z][a-z0-9]*(?:-[a-z0-9]+)*)[.](adr|pdr)[.]md$"
)
DECLARED_PATHS_RE = re.compile(r"^\s*-\s+Declared paths:\s*(.+)$")
GATE_LINE_RE = re.compile(r"^\s*-\s+Gate:\s*(.+)$")
CODE_SPAN_RE = re.compile(r"`([^`]+)`")
TRUTH_BRANCH_RE = re.compile(r"^change/[1-9][0-9]*(?:-[1-9][0-9]*)?$")
SLUG_RE = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*$")
GROUP_HEADING_RE = re.compile(
    r"^###\s+(Test[.](?:Scenario|Conformance|Property|Compliance)|Probe|Audit)(?::\s+(.+))?$"
)
SUBSECTION_HEADING_RE = re.compile(
    r"^###\s+(Test[.]Mapping|Evaluate):\s+(?:\[([a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*)\]\([^)\s]+\)|([a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*))$"
)
ROW_RE = re.compile(
    r"^- (?:\[([a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*)\]\([^)\s]+\)|([a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*)):(.*)$"
)
INLINE_TAG_RE = re.compile(
    r"\[(?:test|audit|eval|probe|scenario|mapping|conformance|property|compliance|unit|integration)\]",
    re.IGNORECASE,
)
MARKDOWN_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
BARE_DECISION_RE = re.compile(r"(?<![/\w.-])[a-z][a-z0-9-]*[.](?:adr|pdr)[.]md\b")
FORBIDDEN_CODE_REF_RE = re.compile(
    r"(?:spx/|[.][a-z]+[.](?:spec|adr|pdr)[.]md|spx[.]status[.]json)"
)


class AuthorError(RuntimeError):
    """Raised when an authoring operation violates structural or workflow rules."""


def _exec_cmd(
    args: Sequence[str],
    *,
    runner: CommandRunner,
    cwd: Path,
) -> str:
    proc = runner(args, cwd=cwd, check=False)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeCommandError(f"command {' '.join(args)} failed: {detail}")
    return proc.stdout


def _mint_uuidv7() -> str:
    """Mint an RFC 9562 UUIDv7 string compatible with Python 3.13+."""
    ms = time.time_ns() // 1_000_000
    rand = int.from_bytes(os.urandom(10), "big")
    val = (ms & 0xFFFFFFFFFFFF) << 80
    val |= 0x7 << 76
    val |= ((rand >> 68) & 0x0FFF) << 64
    val |= 0b10 << 62
    val |= rand & 0x3FFFFFFFFFFFFFFF
    return str(uuid.UUID(int=val))


def _parse_index(name: str) -> tuple[int, ...] | None:
    match = INDEX_PREFIX_RE.match(name)
    if not match:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def _format_index(idx: tuple[int, ...]) -> str:
    return ".".join(f"{part:02d}" for part in idx)


def _index_lt(a: tuple[int, ...], b: tuple[int, ...]) -> bool:
    return a < b


def assign_index(
    parent_dir: Path,
    *,
    depends_on: Sequence[str] = (),
    precedes: Sequence[str] = (),
    is_decision: bool = False,
) -> str:
    """Assign a sibling Index strictly above prerequisites and below dependents.

    Reuses an existing eligible peer Index when prerequisites and governing
    decision scope allow, rather than defaulting to the next free number.
    """
    existing_nodes: dict[str, tuple[int, ...]] = {}
    existing_decisions: dict[str, tuple[int, ...]] = {}
    if parent_dir.is_dir():
        for entry in sorted(parent_dir.iterdir()):
            parsed = _parse_index(entry.name)
            if parsed is None:
                continue
            if entry.is_dir():
                existing_nodes[entry.name] = parsed
            elif entry.is_file() and entry.name.endswith((".adr.md", ".pdr.md")):
                existing_decisions[entry.name] = parsed

    all_entries = {**existing_nodes, **existing_decisions}

    lower_bounds: list[tuple[int, ...]] = []
    for dep in depends_on:
        dep_name = Path(dep).name
        if dep_name in all_entries:
            lower_bounds.append(all_entries[dep_name])
        else:
            parsed = _parse_index(dep_name)
            if parsed is not None:
                lower_bounds.append(parsed)

    upper_bounds: list[tuple[int, ...]] = []
    for prec in precedes:
        prec_name = Path(prec).name
        if prec_name in all_entries:
            upper_bounds.append(all_entries[prec_name])
        else:
            parsed = _parse_index(prec_name)
            if parsed is not None:
                upper_bounds.append(parsed)

    # A new Node must sit above every existing decision record in parent_dir
    # unless explicitly placed below it via precedes.
    if not is_decision:
        precedes_names = {Path(p).name for p in precedes}
        for dec_name, dec_idx in existing_decisions.items():
            if dec_name not in precedes_names:
                lower_bounds.append(dec_idx)

    max_lower = max(lower_bounds) if lower_bounds else None
    min_upper = min(upper_bounds) if upper_bounds else None

    if (
        max_lower is not None
        and min_upper is not None
        and not _index_lt(max_lower, min_upper)
    ):
        raise AuthorError(
            f"no Index satisfies lower bound {_format_index(max_lower)} < upper bound {_format_index(min_upper)}"
        )

    # Reuse an existing peer Index of the same kind (Node with Node, decision with decision)
    # when it strictly satisfies all prerequisite/dependent bounds and decision scope.
    peer_pool = existing_decisions if is_decision else existing_nodes
    decision_indices = set(existing_decisions.values())
    eligible_peers = sorted(
        {
            idx
            for idx in peer_pool.values()
            if (max_lower is None or _index_lt(max_lower, idx))
            and (min_upper is None or _index_lt(idx, min_upper))
            and (is_decision or idx not in decision_indices)
        }
    )
    if eligible_peers:
        return _format_index(eligible_peers[0])

    low_int = max_lower[0] if max_lower is not None else 10
    high_int = min_upper[0] if min_upper is not None else 99

    if max_lower is None and min_upper is None:
        return "15" if is_decision else "21"
    if max_lower is None and min_upper is not None:
        if min_upper[0] > 15:
            return "15"
        if min_upper[0] > 11:
            return f"{min_upper[0] - 1:02d}"
        raise AuthorError(f"no free Index below {_format_index(min_upper)}")
    if max_lower is not None and min_upper is None:
        candidate = min(max_lower[0] + 10, 99)
        if candidate > max_lower[0]:
            return f"{candidate:02d}"
        return f"{max_lower[0]:02d}.50"

    assert max_lower is not None and min_upper is not None
    if high_int - low_int >= 2:
        mid = (low_int + high_int) // 2
        return f"{mid:02d}"
    if len(max_lower) == 1:
        return f"{low_int:02d}.50"
    next_frac = max_lower[-1] + 10
    if next_frac < 99:
        return _format_index((*max_lower[:-1], next_frac))
    return _format_index((*max_lower, 50))


def _governing_test_types(repo: Path, governing_decisions: Sequence[str]) -> set[str]:
    """Collect Test.<type> rule group kinds declared by governing decision records."""
    allowed: set[str] = set()
    for rel in governing_decisions:
        path = repo / rel
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            match = GROUP_HEADING_RE.match(line.strip())
            if match and match.group(1).startswith("Test."):
                allowed.add(match.group(1))
    return allowed


def _validate_opening(
    lines: Sequence[str],
    expected_keywords: Sequence[str],
    *,
    label: str,
) -> None:
    opening_lines: list[str] = []
    for raw in lines:
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped.startswith("# "):
            continue
        if stripped.startswith("## "):
            break
        opening_lines.append(stripped)

    if not expected_keywords:
        return

    filtered = [
        line for line in opening_lines if not line.startswith(("DEFINES ", "EXCLUDES "))
    ]
    if len(filtered) < len(expected_keywords):
        raise AuthorError(
            f"{label} opening lacks required keywords: {', '.join(expected_keywords)}"
        )
    for kw, line in zip(expected_keywords, filtered, strict=False):
        if not line.startswith(f"{kw} "):
            raise AuthorError(
                f"{label} opening expected line starting with {kw!r}, got {line!r}"
            )


def _validate_groups_and_rows(
    lines: Sequence[str],
    *,
    is_decision: bool,
    malleability: str | None,
    allowed_derived_tests: set[str],
) -> tuple[dict[str, list[str]], list[str]]:
    """Validate typed group headings, unique leading slugs, no inline tags, and malleability rules."""
    section_heading = "## Verification" if is_decision else "## Assertions"
    in_section = False
    current_group: str | None = None
    group_counts: dict[str, int] = {}
    group_slugs: dict[str, list[str]] = {}
    seen_slugs: set[str] = set()
    audit_slugs: list[str] = []

    for raw in lines:
        stripped = raw.strip()
        if stripped == section_heading:
            in_section = True
            current_group = None
            continue
        if not in_section:
            continue
        if stripped.startswith("## "):
            in_section = False
            continue
        if stripped.startswith("### "):
            g_match = GROUP_HEADING_RE.match(stripped)
            s_match = SUBSECTION_HEADING_RE.match(stripped)
            if g_match:
                g_type = g_match.group(1)
                if is_decision and g_type == "Probe":
                    raise AuthorError("Decision Record cannot hold a Probe group")
                if (
                    malleability == "spec"
                    and g_type.startswith("Test.")
                    and g_type not in allowed_derived_tests
                ):
                    raise AuthorError(
                        f"spec-malleable Node refuses non-derived heading {g_type!r}"
                    )
                current_group = g_type
                group_counts[stripped] = 0
                group_slugs.setdefault(g_type, [])
                continue
            if s_match:
                s_type = s_match.group(1)
                s_slug = s_match.group(2) or s_match.group(3)
                assert s_slug is not None
                if malleability == "spec":
                    raise AuthorError(
                        f"spec-malleable Node refuses {s_type!r} heading {s_slug!r}"
                    )
                if s_slug in seen_slugs or s_slug == "title":
                    raise AuthorError(f"duplicate or reserved slug {s_slug!r}")
                seen_slugs.add(s_slug)
                current_group = s_type
                group_slugs.setdefault(s_type, []).append(s_slug)
                continue
            raise AuthorError(f"invalid verification group heading: {stripped!r}")

        if stripped.startswith("- ") and not raw.startswith("  "):
            if current_group is None:
                raise AuthorError(f"row outside typed group heading: {stripped!r}")
            r_match = ROW_RE.match(stripped)
            if not r_match:
                raise AuthorError(
                    f"row lacks valid kebab-case leading slug: {stripped!r}"
                )
            linked_slug, plain_slug, rest = (
                r_match.group(1),
                r_match.group(2),
                r_match.group(3),
            )
            slug = linked_slug or plain_slug
            assert slug is not None
            if current_group == "Audit" and linked_slug is not None:
                raise AuthorError(f"Audit row {slug!r} must remain unlinked")
            if slug == "title" or slug in seen_slugs:
                raise AuthorError(f"duplicate or reserved slug {slug!r}")
            if INLINE_TAG_RE.search(rest):
                raise AuthorError(f"inline tag forbidden on row {slug!r}: {stripped!r}")
            seen_slugs.add(slug)
            group_slugs.setdefault(current_group, []).append(slug)
            if current_group == "Audit":
                audit_slugs.append(slug)
            # Enforce max 10 rules per group on Decision Records and specs.
            last_key = list(group_counts)[-1] if group_counts else current_group
            group_counts[last_key] = group_counts.get(last_key, 0) + 1
            if group_counts[last_key] > MAX_RULES_PER_GROUP:
                raise AuthorError(
                    f"group {last_key!r} exceeds maximum of {MAX_RULES_PER_GROUP} rows"
                )

        if is_decision:
            for _, target in MARKDOWN_LINK_RE.findall(stripped):
                if target.startswith(("http://", "https://", "#")):
                    continue
                if target.startswith("/") or ".." in Path(target).parts:
                    raise AuthorError(
                        f"disallowed link shape in decision record: {target!r}"
                    )
            outside_links = MARKDOWN_LINK_RE.sub("", stripped)
            if BARE_DECISION_RE.search(outside_links):
                raise AuthorError(
                    f"bare decision filename forbidden in decision record line: {stripped!r}"
                )

    if is_decision and not seen_slugs:
        raise AuthorError(
            "Decision Record must hold at least one rule under ## Verification"
        )
    return group_slugs, audit_slugs


def declare_subsection(repo: Path, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Write a Node declaration or Decision Record from a structured Declarations subsection."""
    target_type = str(payload.get("target_type", "node")).strip().lower()
    parent_rel = str(payload.get("parent_dir", "spx")).strip().rstrip("/")
    slug = str(payload.get("slug", "")).strip()
    body = str(payload.get("body", "")).strip()
    depends_on = [str(item) for item in payload.get("depends_on", ())]
    precedes = [str(item) for item in payload.get("precedes", ())]
    governing_decisions = [str(item) for item in payload.get("governing_decisions", ())]

    if not SLUG_RE.match(slug):
        raise AuthorError(f"invalid kebab-case slug {slug!r}")
    if not body:
        raise AuthorError("Declarations subsection body must be non-empty")

    parent_dir = repo / parent_rel
    parent_dir.mkdir(parents=True, exist_ok=True)
    body_lines = body.splitlines()

    if target_type == "decision":
        record_kind = str(payload.get("record_kind", "")).strip().lower()
        if record_kind not in CANONICAL_RECORD_OPENINGS:
            raise AuthorError(
                f"invalid record_kind {record_kind!r}; expected 'pdr' or 'adr'"
            )
        _validate_opening(
            body_lines,
            CANONICAL_RECORD_OPENINGS[record_kind],
            label=record_kind.upper(),
        )
        _validate_groups_and_rows(
            body_lines,
            is_decision=True,
            malleability=None,
            allowed_derived_tests=set(),
        )
        assigned = assign_index(
            parent_dir,
            depends_on=depends_on,
            precedes=precedes,
            is_decision=True,
        )
        out_file = parent_dir / f"{assigned}-{slug}.{record_kind}.md"
        out_file.write_text(body + "\n", encoding="utf-8")
        return {
            "target_type": "decision",
            "index": assigned,
            "path": out_file.relative_to(repo).as_posix(),
            "written_files": [out_file.relative_to(repo).as_posix()],
        }

    node_kind = str(payload.get("node_kind", "")).strip().lower()
    if node_kind not in VALID_NODE_KINDS:
        raise AuthorError(
            f"unsupported node kind {node_kind!r}; expected one of {', '.join(VALID_NODE_KINDS)}"
        )

    raw_malleability = payload.get("malleability")
    if node_kind == "product":
        if raw_malleability is not None:
            raise AuthorError("a .product Node never declares malleability")
        malleability: str | None = None
    else:
        malleability = (
            str(raw_malleability).strip().lower()
            if raw_malleability is not None
            else "implementation"
        )
        if malleability not in VALID_MALLEABILITIES:
            raise AuthorError(f"invalid malleability {malleability!r}")

    expected_opening = CANONICAL_NODE_OPENINGS.get(node_kind, ())
    _validate_opening(body_lines, expected_opening, label=f".{node_kind}")

    allowed_derived = _governing_test_types(repo, governing_decisions)
    _, audit_slugs = _validate_groups_and_rows(
        body_lines,
        is_decision=False,
        malleability=malleability,
        allowed_derived_tests=allowed_derived,
    )

    assigned = assign_index(
        parent_dir,
        depends_on=depends_on,
        precedes=precedes,
        is_decision=False,
    )
    node_dir = parent_dir / f"{assigned}-{slug}.{node_kind}"
    node_dir.mkdir(parents=True, exist_ok=True)
    node_id = str(payload.get("id") or _mint_uuidv7())

    fm_lines = ["---", f"id: {node_id}"]
    if node_kind == "product":
        fm_lines.append("kind: product")
    elif malleability is not None and malleability != "implementation":
        fm_lines.append(f"malleability: {malleability}")
    fm_lines.append("---")

    spec_file = node_dir / f"{slug}.spec.md"
    spec_file.write_text("\n".join(fm_lines) + "\n\n" + body + "\n", encoding="utf-8")
    written = [spec_file.relative_to(repo).as_posix()]

    if node_kind != "product":
        status_file = node_dir / "spx.status.json"
        if status_file.exists():
            raise AuthorError(
                f"existing-node-status: refuses overwriting existing status file {status_file.relative_to(repo).as_posix()}"
            )
        status_doc = _build_declared_status_doc(
            malleability or "implementation",
            audit_slugs,
        )
        status_file.write_text(
            json.dumps(status_doc, indent=2) + "\n", encoding="utf-8"
        )
        written.append(status_file.relative_to(repo).as_posix())

    return {
        "target_type": "node",
        "node_kind": node_kind,
        "index": assigned,
        "node_dir": node_dir.relative_to(repo).as_posix(),
        "spec_path": spec_file.relative_to(repo).as_posix(),
        "written_files": written,
    }


def _build_declared_status_doc(
    malleability: str,
    audit_slugs: Sequence[str],
) -> dict[str, Any]:
    """Build an initial State Declared status claim carrying no results."""
    return {
        "state": "declared",
        "malleability": malleability,
        "verification": (
            {"audit": {s: {"verdict": "not-run"} for s in sorted(audit_slugs)}}
            if audit_slugs
            else {}
        ),
    }


def _validate_declared_status_file(path: Path, rel_path: str) -> None:
    """Verify a newly created status file claims State Declared and no results."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AuthorError(f"invalid status file {rel_path}: {exc}") from exc
    if not isinstance(doc, dict):
        raise AuthorError(f"status file {rel_path} must be a JSON object")
    extra_keys = set(doc) - {"state", "malleability", "verification"}
    if extra_keys:
        raise AuthorError(
            f"status file {rel_path} holds disallowed keys: {', '.join(sorted(extra_keys))}"
        )
    state = doc.get("state")
    if state != "declared":
        raise AuthorError(
            f"status file {rel_path} claims state {state!r} beyond Declared"
        )
    malleability = doc.get("malleability")
    if malleability is not None and (
        not isinstance(malleability, str) or malleability not in VALID_MALLEABILITIES
    ):
        raise AuthorError(
            f"status file {rel_path} holds invalid malleability {malleability!r}"
        )
    verification = doc.get("verification", {})
    if not isinstance(verification, dict):
        raise AuthorError(f"status file {rel_path} verification must be a JSON object")
    for bucket, entries in verification.items():
        if not isinstance(entries, dict):
            raise AuthorError(
                f"status file {rel_path} verification bucket {bucket!r} must be an object"
            )
        if not entries:
            continue
        if bucket != "audit":
            raise AuthorError(
                f"status file {rel_path} claims {bucket!r} results beyond Declared"
            )
        for slug, entry in entries.items():
            if not isinstance(entry, dict) or entry != {"verdict": "not-run"}:
                raise AuthorError(
                    f"status file {rel_path} claims result for audit {slug!r} beyond not-run"
                )


def _split_frontmatter(text: str) -> tuple[dict[str, str], list[str], str, bool]:
    """Split optional YAML front matter from a Markdown document."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, [], text, False
    meta: dict[str, str] = {}
    keys: list[str] = []
    end_idx: int | None = None
    for idx, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            end_idx = idx
            break
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        clean_key = key.strip()
        clean_val = val.strip().strip('"').strip("'")
        meta[clean_key] = clean_val
        if clean_key not in keys:
            keys.append(clean_key)
    if end_idx is None:
        return {}, [], text, False
    body = "\n".join(lines[end_idx + 1 :]).lstrip("\n")
    return meta, keys, body, True


def _render_frontmatter(
    meta: Mapping[str, str],
    ordered_keys: Sequence[str],
    body: str,
) -> str:
    """Render YAML front matter and Markdown body back to text."""
    fm_lines = ["---"]
    emitted: set[str] = set()
    if "id" in meta:
        fm_lines.append(f"id: {meta['id']}")
        emitted.add("id")
    for key in ordered_keys:
        if key in emitted or key not in meta:
            continue
        if key == "malleability" and meta[key] == "implementation":
            continue
        fm_lines.append(f"{key}: {meta[key]}")
        emitted.add(key)
    for key, val in meta.items():
        if key in emitted:
            continue
        if key == "malleability" and val == "implementation":
            continue
        fm_lines.append(f"{key}: {val}")
    fm_lines.append("---")
    return "\n".join(fm_lines) + "\n\n" + body.rstrip("\n") + "\n"


def _discover_governing_decisions(
    repo: Path,
    spec_rel: str,
    spec_text: str,
    *,
    precedes: Sequence[str] = (),
) -> list[str]:
    """Discover governing Decision Records by ancestor Index space and Markdown citations."""
    discovered: set[str] = set()
    precedes_names = {Path(item).name for item in precedes}
    spec_path = repo / spec_rel
    tree_root = repo / "spx"

    current = spec_path.parent
    while current != tree_root and tree_root in current.parents:
        parent_dir = current.parent
        node_idx = _parse_index(current.name)
        is_placeholder = current.name.startswith("NN-")
        if parent_dir.is_dir():
            for entry in sorted(parent_dir.iterdir()):
                if not entry.is_file() or not entry.name.endswith(
                    (".adr.md", ".pdr.md")
                ):
                    continue
                dec_idx = _parse_index(entry.name)
                if dec_idx is None:
                    continue
                if (is_placeholder and entry.name not in precedes_names) or (
                    node_idx is not None and _index_lt(dec_idx, node_idx)
                ):
                    discovered.add(entry.relative_to(repo).as_posix())
        current = parent_dir

    queue = [spec_text]
    visited_texts: set[str] = set()
    while queue:
        text = queue.pop()
        for _, target in MARKDOWN_LINK_RE.findall(text):
            clean = target.split("#", 1)[0]
            if not clean.endswith((".adr.md", ".pdr.md")):
                continue
            candidate = repo / clean
            if candidate.is_file():
                rel = candidate.relative_to(repo).as_posix()
                discovered.add(rel)
                if rel not in visited_texts:
                    visited_texts.add(rel)
                    queue.append(candidate.read_text(encoding="utf-8"))

    return sorted(discovered)


def _find_product_part(
    repo: Path,
    product_part_file: Path | None = None,
) -> str | None:
    """Locate and return the repository's Product Part markdown text, if present."""
    if product_part_file is not None:
        if not product_part_file.is_file():
            raise AuthorError(f"Product Part file not found: {product_part_file}")
        text = product_part_file.read_text(encoding="utf-8")
        if PRODUCT_PART_MARKER in text:
            return "## This repository\n" + text.split(PRODUCT_PART_MARKER, 1)[1]
        return text

    local_part = repo / "spx" / "local" / "product-part.md"
    if local_part.is_file():
        text = local_part.read_text(encoding="utf-8")
        if PRODUCT_PART_MARKER in text:
            return "## This repository\n" + text.split(PRODUCT_PART_MARKER, 1)[1]
        return text

    for candidate in sorted(repo.glob("*.md")):
        if not candidate.is_file():
            continue
        text = candidate.read_text(encoding="utf-8")
        if PRODUCT_PART_MARKER in text:
            return "## This repository\n" + text.split(PRODUCT_PART_MARKER, 1)[1]
        if text.startswith("## This repository\n"):
            return text
    return None


def _parse_gate_commands(product_part_text: str) -> list[list[str]]:
    """Extract command argument lists from every - Gate: line in a Product Part."""
    commands: list[list[str]] = []
    for line in product_part_text.splitlines():
        match = GATE_LINE_RE.match(line)
        if not match:
            continue
        val = match.group(1).strip()
        if not val:
            continue
        if val.startswith("`"):
            span = CODE_SPAN_RE.match(val)
            if span is None:
                continue
            tokens = shlex.split(span.group(1))
        else:
            tokens = shlex.split(val)
        if tokens:
            commands.append(tokens)
    return commands


def _load_declared_paths(repo: Path) -> list[str]:
    """Read declared outside-tree path prefixes from local changes binding."""
    changes_md = repo / "spx" / "local" / "changes.md"
    if not changes_md.is_file():
        return []
    prefixes: list[str] = []
    for line in changes_md.read_text(encoding="utf-8").splitlines():
        match = DECLARED_PATHS_RE.match(line)
        if not match:
            continue
        for span in CODE_SPAN_RE.findall(match.group(1)):
            cleaned = span.strip().lstrip("./")
            if cleaned:
                prefixes.append(cleaned)
    return prefixes


def _matches_declared_outside_path(
    rel: str,
    declared_paths: Sequence[str],
) -> bool:
    for prefix in declared_paths:
        if prefix.endswith("/"):
            if rel.startswith(prefix):
                return True
        elif rel == prefix or rel.startswith(prefix + "/"):
            return True
    return False


def _list_dirty_paths(repo: Path, *, runner: CommandRunner) -> list[str]:
    """List every modified, staged, deleted, or untracked path in the working tree."""
    out = _exec_cmd(
        ["git", "-C", str(repo), "status", "--porcelain=v1", "-uall", "-z"],
        runner=runner,
        cwd=repo,
    )
    if not out:
        return []
    tokens = out.split("\0")
    paths: list[str] = []
    idx = 0
    while idx < len(tokens):
        entry = tokens[idx]
        idx += 1
        if not entry:
            continue
        status = entry[:2]
        rel = entry[3:]
        if rel:
            paths.append(Path(rel).as_posix())
        if (status[0] in ("R", "C") or status[1] in ("R", "C")) and (
            idx < len(tokens) and tokens[idx]
        ):
            paths.append(Path(tokens[idx]).as_posix())
            idx += 1
    return sorted(set(paths))


def _load_new_nodes_entries(new_nodes_file: Path | None) -> list[dict[str, Any]]:
    """Parse an optional new-Nodes JSON specification file."""
    if new_nodes_file is None:
        return []
    if not new_nodes_file.is_file():
        raise AuthorError(f"new-Nodes file not found: {new_nodes_file}")
    raw = json.loads(new_nodes_file.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        items = raw.get("new_nodes", raw.get("entries", []))
    elif isinstance(raw, list):
        items = raw
    else:
        raise AuthorError("new-Nodes file must hold a JSON list or object")
    if not isinstance(items, list):
        raise AuthorError("new-Nodes entries must be a JSON list")
    parsed: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise AuthorError("each new-Nodes entry must be an object with a 'path'")
        parsed.append(
            {
                "path": Path(item["path"]).as_posix().rstrip("/"),
                "depends_on": [str(dep) for dep in item.get("depends_on", ())],
                "precedes": [str(prec) for prec in item.get("precedes", ())],
            }
        )
    return parsed


def _entry_covers_path(entry_path: str, rel_path: str) -> bool:
    return rel_path == entry_path or rel_path.startswith(entry_path + "/")


def open_truth_branch(
    repo: Path,
    *,
    change: int,
    base: str,
    runner: CommandRunner = default_runner,
) -> dict[str, Any]:
    """Cut or check out a Change's truth branch from its Base without modifying the default branch."""
    if change < 1:
        raise AuthorError(f"change number must be a positive integer, got {change}")
    branch = f"change/{change}"
    base_arg = base.strip()
    if not base_arg:
        raise AuthorError(f"cannot open {branch}: base commit must be non-empty")

    verify_proc = runner(
        ["git", "-C", str(repo), "rev-parse", "--verify", f"{base_arg}^{{commit}}"],
        cwd=repo,
        check=False,
    )
    if verify_proc.returncode != 0:
        raise AuthorError(
            f"cannot open {branch}: base {base_arg} does not resolve to a commit"
        )
    base_sha = verify_proc.stdout.strip()

    dirty = _exec_cmd(
        ["git", "-C", str(repo), "status", "--porcelain"],
        runner=runner,
        cwd=repo,
    ).strip()
    if dirty:
        raise AuthorError(
            f"cannot open {branch} from {base_arg}: working tree is not clean"
        )

    exists_proc = runner(
        ["git", "-C", str(repo), "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
        cwd=repo,
        check=False,
    )
    if exists_proc.returncode != 0:
        _exec_cmd(
            ["git", "-C", str(repo), "checkout", "-b", branch, base_sha],
            runner=runner,
            cwd=repo,
        )
        return {
            "branch": branch,
            "base": base_sha,
            "head": base_sha,
            "created": True,
        }

    head_sha = _exec_cmd(
        ["git", "-C", str(repo), "rev-parse", f"refs/heads/{branch}"],
        runner=runner,
        cwd=repo,
    ).strip()
    anc_proc = runner(
        ["git", "-C", str(repo), "merge-base", "--is-ancestor", base_sha, head_sha],
        cwd=repo,
        check=False,
    )
    if anc_proc.returncode != 0:
        raise AuthorError(
            f"refused to open {branch}: branch head {head_sha} does not descend from base {base_arg} ({base_sha})"
        )

    _exec_cmd(
        ["git", "-C", str(repo), "checkout", branch],
        runner=runner,
        cwd=repo,
    )
    return {
        "branch": branch,
        "base": base_sha,
        "head": head_sha,
        "created": False,
    }


def _validate_spec_file_on_disk(
    repo: Path,
    rel: str,
    *,
    is_new_entry: bool,
    precedes: Sequence[str] = (),
) -> tuple[str, str | None, list[str]]:
    """Validate a root or output Node specification file and return (node_kind, malleability, audit_slugs)."""
    parts = Path(rel).parts
    full = repo / rel
    text = full.read_text(encoding="utf-8")
    meta, _, body, _ = _split_frontmatter(text)
    body_lines = body.splitlines()
    if not body.strip():
        raise AuthorError(f"declaration body must be non-empty: {rel}")

    if len(parts) == 2:
        if meta.get("kind") != "product":
            raise AuthorError(f"root declaration must declare kind: product: {rel}")
        if "malleability" in meta:
            raise AuthorError(f"a .product Node never declares malleability: {rel}")
        if not meta.get("id") and not is_new_entry:
            raise AuthorError(f"root declaration lacks id: {rel}")
        return "product", None, []

    parent_name = parts[-2]
    dir_match = NODE_DIR_RE.match(parent_name)
    if dir_match is None:
        raise AuthorError(f"invalid Node directory name in path: {rel}")
    _, dir_slug, node_kind = dir_match.group(1), dir_match.group(2), dir_match.group(3)
    if node_kind == "product":
        raise AuthorError(f"a .product Node stands only at the tree root: {rel}")
    if node_kind not in OUTPUT_NODE_KINDS:
        raise AuthorError(
            f"unsupported node kind {node_kind!r} in {rel}; expected one of {', '.join(VALID_NODE_KINDS)}"
        )
    expected_name = f"{dir_slug}.spec.md"
    if parts[-1] != expected_name:
        raise AuthorError(
            f"declaration filename {parts[-1]!r} must match Node slug {expected_name!r}"
        )
    raw_mall = meta.get("malleability")
    malleability = raw_mall.strip().lower() if raw_mall is not None else "implementation"
    if malleability not in VALID_MALLEABILITIES:
        raise AuthorError(f"invalid malleability {malleability!r} in {rel}")
    if not meta.get("id") and not is_new_entry:
        raise AuthorError(f"declaration lacks id: {rel}")

    expected_opening = CANONICAL_NODE_OPENINGS.get(node_kind, ())
    _validate_opening(body_lines, expected_opening, label=f".{node_kind}")
    governing = _discover_governing_decisions(repo, rel, text, precedes=precedes)
    allowed_derived = _governing_test_types(repo, governing)
    _, audit_slugs = _validate_groups_and_rows(
        body_lines,
        is_decision=False,
        malleability=malleability,
        allowed_derived_tests=allowed_derived,
    )
    return node_kind, malleability, audit_slugs


def _validate_decision_file_on_disk(repo: Path, rel: str) -> None:
    """Validate a Decision Record file's opening and verification groups."""
    name = Path(rel).name
    match = DECISION_FILE_RE.match(name)
    if match is None:
        raise AuthorError(f"invalid Decision Record filename: {rel}")
    record_kind = match.group(3)
    body = (repo / rel).read_text(encoding="utf-8")
    body_lines = body.splitlines()
    _validate_opening(
        body_lines,
        CANONICAL_RECORD_OPENINGS[record_kind],
        label=record_kind.upper(),
    )
    _validate_groups_and_rows(
        body_lines,
        is_decision=True,
        malleability=None,
        allowed_derived_tests=set(),
    )


def commit_truth_branch(
    repo: Path,
    *,
    change: int,
    message_file: Path,
    new_nodes_file: Path | None = None,
    product_part_file: Path | None = None,
    runner: CommandRunner = default_runner,
) -> dict[str, Any]:
    """Validate declared surface, form, and Product Part gates, materialize new Nodes, and commit on change/<N>."""
    if change < 1:
        raise AuthorError(f"change number must be a positive integer, got {change}")
    expected_branch = f"change/{change}"

    branch_proc = runner(
        ["git", "-C", str(repo), "symbolic-ref", "--quiet", "--short", "HEAD"],
        cwd=repo,
        check=False,
    )
    current_branch = branch_proc.stdout.strip() if branch_proc.returncode == 0 else None
    if current_branch != expected_branch:
        raise AuthorError(
            f"commit-on-truth-branch-only: checkout stands on {current_branch!r}, expected {expected_branch!r}"
        )

    if not message_file.is_file():
        raise AuthorError(f"commit message file not found: {message_file}")
    if not message_file.read_text(encoding="utf-8").strip():
        raise AuthorError(f"commit message file is empty: {message_file}")

    product_part = _find_product_part(repo, product_part_file=product_part_file)
    gate_commands = _parse_gate_commands(product_part) if product_part is not None else []
    if not gate_commands:
        raise AuthorError("missing gate: Product Part holds no - Gate: line")

    dirty_paths = _list_dirty_paths(repo, runner=runner)
    if not dirty_paths:
        raise AuthorError("nothing to commit on truth branch")

    new_nodes_entries = _load_new_nodes_entries(new_nodes_file)
    declared_outside = _load_declared_paths(repo)

    def _exists_in_head(path_prefix: str) -> bool:
        proc = runner(
            ["git", "-C", str(repo), "ls-tree", "-r", "--name-only", "HEAD", "--", path_prefix],
            cwd=repo,
            check=False,
        )
        return proc.returncode == 0 and bool(proc.stdout.strip())

    def _entry_for(rel: str) -> dict[str, Any] | None:
        for entry in new_nodes_entries:
            if _entry_covers_path(entry["path"], rel):
                return entry
        return None

    new_output_node_dirs: set[str] = set()
    for rel in dirty_paths:
        parts = Path(rel).parts
        if (
            len(parts) >= 3
            and parts[0] == "spx"
            and parts[-1].endswith(".spec.md")
            and (repo / rel).is_file()
        ):
            node_dir_rel = Path(rel).parent.as_posix()
            if not _exists_in_head(node_dir_rel):
                new_output_node_dirs.add(node_dir_rel)

    spec_audit_map: dict[str, tuple[str, str | None, list[str]]] = {}

    for rel in dirty_paths:
        if not rel.startswith("spx/"):
            if not _matches_declared_outside_path(rel, declared_outside):
                raise AuthorError(f"path outside declared surface: {rel}")
            continue

        parts = Path(rel).parts
        name = parts[-1]
        inner_dirs = parts[1:-1]

        if any(seg in FORBIDDEN_SURFACE_DIRS for seg in inner_dirs) or name == "ISSUES.md":
            raise AuthorError(f"path outside declared surface: {rel}")

        if name == "spx.status.json":
            if len(parts) < 3:
                raise AuthorError(f"path outside declared surface: {rel}")
            dir_match = NODE_DIR_RE.match(parts[-2])
            if dir_match is None or dir_match.group(3) not in OUTPUT_NODE_KINDS:
                raise AuthorError(f"path outside declared surface: {rel}")
            node_dir_rel = Path(rel).parent.as_posix()
            if _exists_in_head(node_dir_rel):
                raise AuthorError(
                    f"existing-node-status: cannot modify status file on existing Node {rel}"
                )
            if node_dir_rel not in new_output_node_dirs or not (repo / rel).is_file():
                raise AuthorError(f"path outside declared surface: {rel}")
            _validate_declared_status_file(repo / rel, rel)
            continue

        if "design" in inner_dirs:
            continue
        if "contracts" in inner_dirs:
            continue
        if name.endswith(".outcome.md"):
            continue

        if DECISION_FILE_RE.match(name):
            entry = _entry_for(rel)
            if name.startswith("NN-") and entry is None:
                raise AuthorError(
                    f"unresolved NN placeholder requires --new-nodes-file: {rel}"
                )
            if (repo / rel).is_file():
                _validate_decision_file_on_disk(repo, rel)
            continue

        if name.endswith(".spec.md"):
            entry = _entry_for(rel)
            if any(seg.startswith("NN-") for seg in parts) and entry is None:
                raise AuthorError(
                    f"unresolved NN placeholder requires --new-nodes-file: {rel}"
                )
            if (repo / rel).is_file():
                node_dir_rel = Path(rel).parent.as_posix()
                is_new = entry is not None or (
                    len(parts) == 2 and not _exists_in_head(rel)
                ) or node_dir_rel in new_output_node_dirs
                precedes = entry["precedes"] if entry is not None else ()
                spec_audit_map[rel] = _validate_spec_file_on_disk(
                    repo,
                    rel,
                    is_new_entry=is_new,
                    precedes=precedes,
                )
            continue

        raise AuthorError(f"path outside declared surface: {rel}")

    created_nodes: list[str] = []
    processed_node_dirs: set[str] = set()

    for entry in new_nodes_entries:
        entry_rel = entry["path"]
        entry_full = repo / entry_rel
        deps = entry["depends_on"]
        precs = entry["precedes"]

        if entry_rel.endswith((".adr.md", ".pdr.md")):
            if not entry_full.is_file():
                raise AuthorError(f"new Decision Record not found: {entry_rel}")
            match = DECISION_FILE_RE.match(entry_full.name)
            if match is None:
                raise AuthorError(f"invalid new Decision Record path: {entry_rel}")
            prefix, slug, kind = match.group(1), match.group(2), match.group(3)
            if prefix == "NN":
                assigned = assign_index(
                    entry_full.parent,
                    depends_on=deps,
                    precedes=precs,
                    is_decision=True,
                )
                target = entry_full.parent / f"{assigned}-{slug}.{kind}.md"
                entry_full.rename(target)
                created_nodes.append(target.relative_to(repo).as_posix())
            else:
                created_nodes.append(entry_rel)
            continue

        entry_parts = Path(entry_rel).parts
        if len(entry_parts) == 2 and entry_parts[0] == "spx" and entry_parts[1].endswith(".spec.md"):
            if not entry_full.is_file():
                raise AuthorError(f"new root declaration not found: {entry_rel}")
            text = entry_full.read_text(encoding="utf-8")
            meta, keys, body, _ = _split_frontmatter(text)
            if not meta.get("id"):
                meta["id"] = _mint_uuidv7()
                entry_full.write_text(
                    _render_frontmatter(meta, keys, body),
                    encoding="utf-8",
                )
            created_nodes.append(entry_rel)
            continue

        if entry_rel.endswith(".spec.md"):
            old_dir = entry_full.parent
            old_spec_rel = entry_rel
        else:
            old_dir = entry_full
            matches = sorted(old_dir.glob("*.spec.md")) if old_dir.is_dir() else []
            if len(matches) != 1:
                raise AuthorError(f"expected one declaration file in {entry_rel}")
            old_spec_rel = matches[0].relative_to(repo).as_posix()

        dir_match = NODE_DIR_RE.match(old_dir.name)
        if dir_match is None:
            raise AuthorError(f"invalid new Node directory: {entry_rel}")
        prefix, slug, node_kind = dir_match.group(1), dir_match.group(2), dir_match.group(3)
        if node_kind not in OUTPUT_NODE_KINDS:
            raise AuthorError(f"unsupported node kind {node_kind!r} in {entry_rel}")

        if prefix == "NN":
            assigned = assign_index(
                old_dir.parent,
                depends_on=deps,
                precedes=precs,
                is_decision=False,
            )
            target_dir = old_dir.parent / f"{assigned}-{slug}.{node_kind}"
            old_dir.rename(target_dir)
        else:
            target_dir = old_dir

        spec_file = target_dir / f"{slug}.spec.md"
        text = spec_file.read_text(encoding="utf-8")
        meta, keys, body, _ = _split_frontmatter(text)
        if not meta.get("id"):
            meta["id"] = _mint_uuidv7()
            spec_file.write_text(
                _render_frontmatter(meta, keys, body),
                encoding="utf-8",
            )

        _, malleability, audit_slugs = spec_audit_map.get(
            old_spec_rel,
            (node_kind, meta.get("malleability", "implementation"), []),
        )
        status_file = target_dir / "spx.status.json"
        if not status_file.exists():
            status_doc = _build_declared_status_doc(
                malleability or "implementation",
                audit_slugs,
            )
            status_file.write_text(
                json.dumps(status_doc, indent=2) + "\n",
                encoding="utf-8",
            )
        target_dir_rel = target_dir.relative_to(repo).as_posix()
        processed_node_dirs.add(target_dir_rel)
        created_nodes.append(target_dir_rel)

    for node_dir_rel in sorted(new_output_node_dirs):
        if node_dir_rel in processed_node_dirs or not (repo / node_dir_rel).is_dir():
            continue
        target_dir = repo / node_dir_rel
        status_file = target_dir / "spx.status.json"
        if not status_file.exists():
            spec_matches = sorted(target_dir.glob("*.spec.md"))
            if len(spec_matches) == 1:
                spec_rel = spec_matches[0].relative_to(repo).as_posix()
                _, malleability, audit_slugs = spec_audit_map.get(
                    spec_rel,
                    ("capability", "implementation", []),
                )
                status_doc = _build_declared_status_doc(
                    malleability or "implementation",
                    audit_slugs,
                )
                status_file.write_text(
                    json.dumps(status_doc, indent=2) + "\n",
                    encoding="utf-8",
                )

    for cmd_tokens in gate_commands:
        gate_proc = runner(
            ["spx", "orchestration", "lock", "--", *cmd_tokens],
            cwd=repo,
            check=False,
        )
        if gate_proc.returncode != 0:
            detail = (gate_proc.stderr or gate_proc.stdout).strip()
            raise AuthorError(
                f"gate command failed ({' '.join(cmd_tokens)}): {detail}"
            )

    final_dirty = _list_dirty_paths(repo, runner=runner)
    if any(
        any(seg.startswith("NN-") for seg in Path(rel).parts)
        for rel in final_dirty
    ):
        raise AuthorError("unresolved NN placeholder remains in working tree")

    _exec_cmd(
        ["git", "-C", str(repo), "add", "-A", "--", *final_dirty],
        runner=runner,
        cwd=repo,
    )
    _exec_cmd(
        ["git", "-C", str(repo), "commit", "-F", str(message_file)],
        runner=runner,
        cwd=repo,
    )
    head = _exec_cmd(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        runner=runner,
        cwd=repo,
    ).strip()

    return {
        "branch": expected_branch,
        "commit": head,
        "committed_paths": final_dirty,
        "created_nodes": created_nodes,
        "gate_commands": gate_commands,
    }


def _parse_spec_malleability(text: str) -> str:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return "implementation"
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if line.strip().startswith("malleability:"):
            return line.split(":", 1)[1].strip().strip('"').strip("'")
    return "implementation"


def _spec_file_for_node(node_dir: Path) -> Path:
    matches = sorted(node_dir.glob("*.spec.md"))
    if len(matches) != 1:
        raise AuthorError(f"expected one spec file in {node_dir}, found {len(matches)}")
    return matches[0]


def _enforce_application_branch(
    repo: Path,
    *,
    change: int | None,
    runner: CommandRunner,
    verb: str,
) -> None:
    """Enforce that specify and implement never run on a truth branch and match apply/<N> when --change is given."""
    probe = runner(
        ["git", "-C", str(repo), "rev-parse", "--is-inside-work-tree"],
        cwd=repo,
        check=False,
    )
    if probe.returncode != 0 or probe.stdout.strip().lower() != "true":
        if change is not None:
            raise AuthorError(
                f"{verb} with --change {change} requires a git checkout on apply/{change}"
            )
        return

    branch_proc = runner(
        ["git", "-C", str(repo), "symbolic-ref", "--quiet", "--short", "HEAD"],
        cwd=repo,
        check=False,
    )
    current_branch = branch_proc.stdout.strip() if branch_proc.returncode == 0 else None
    if current_branch is not None and TRUTH_BRANCH_RE.match(current_branch):
        raise AuthorError(
            f"{verb} refuses truth branch {current_branch!r}; Evidence and implementation belong on apply/<N>"
        )
    if change is not None:
        if change < 1:
            raise AuthorError(f"change number must be a positive integer, got {change}")
        expected = f"apply/{change}"
        if current_branch != expected:
            raise AuthorError(
                f"{verb} requires Application branch {expected!r}, got {current_branch!r}"
            )


def specify_evidence(
    repo: Path,
    node_rel: str,
    payload: Mapping[str, Any],
    *,
    change: int | None = None,
    runner: CommandRunner = default_runner,
) -> dict[str, Any]:
    """Write verification artifacts matching each Assertion heading and link plain slugs."""
    _enforce_application_branch(
        repo, change=change, runner=runner, verb="author specify"
    )
    node_dir = repo / node_rel
    spec_file = _spec_file_for_node(node_dir)
    spec_text = spec_file.read_text(encoding="utf-8")
    malleability = _parse_spec_malleability(spec_text)
    governing = [str(p) for p in payload.get("governing_decisions", ())]
    allowed_derived = _governing_test_types(repo, governing)

    artifacts: Mapping[str, Any] = payload.get("artifacts", {})
    reachability_tests: Sequence[Mapping[str, Any]] = payload.get(
        "reachability_tests", ()
    )

    lines = spec_text.splitlines()
    new_lines: list[str] = []
    current_group: str | None = None
    written_files: list[str] = []
    linked_slugs: dict[str, str] = {}
    unlinked_audits: list[str] = []

    for line in lines:
        stripped = line.strip()
        g_match = GROUP_HEADING_RE.match(stripped)
        s_match = SUBSECTION_HEADING_RE.match(stripped)
        if g_match:
            current_group = g_match.group(1)
            new_lines.append(line)
            continue
        if s_match:
            s_type = s_match.group(1)
            s_slug = s_match.group(2) or s_match.group(3)
            assert s_slug is not None
            current_group = s_type
            if s_match.group(2) is None and s_slug in artifacts:
                if s_type == "Evaluate" and malleability == "spec":
                    raise AuthorError(
                        f"spec-malleable Node refuses Evaluate artifact for {s_slug!r}"
                    )
                if s_type == "Evaluate":
                    eval_rel = f"evals/{s_slug}/eval.toml"
                    eval_path = node_dir / eval_rel
                    eval_path.parent.mkdir(parents=True, exist_ok=True)
                    eval_path.write_text(str(artifacts[s_slug]), encoding="utf-8")
                    written_files.append(eval_path.relative_to(repo).as_posix())
                    linked_slugs[s_slug] = eval_rel
                    new_lines.append(f"### Evaluate: [{s_slug}]({eval_rel})")
                    continue
                if s_type == "Test.Mapping":
                    if malleability == "spec" and "Test.Mapping" not in allowed_derived:
                        raise AuthorError(
                            f"spec-malleable Node refuses non-derived Test.Mapping for {s_slug!r}"
                        )
                    test_rel = f"tests/test_{s_slug}.mapping.l1.py"
                    test_path = node_dir / test_rel
                    test_path.parent.mkdir(parents=True, exist_ok=True)
                    test_path.write_text(str(artifacts[s_slug]), encoding="utf-8")
                    written_files.append(test_path.relative_to(repo).as_posix())
                    linked_slugs[s_slug] = test_rel
                    new_lines.append(f"### Test.Mapping: [{s_slug}]({test_rel})")
                    continue
            new_lines.append(line)
            continue

        r_match = ROW_RE.match(stripped)
        if r_match and current_group is not None:
            linked_slug, plain_slug, rest = (
                r_match.group(1),
                r_match.group(2),
                r_match.group(3),
            )
            slug = linked_slug or plain_slug
            assert slug is not None
            if linked_slug is not None:
                new_lines.append(line)
                continue
            if current_group == "Audit":
                if slug in artifacts:
                    raise AuthorError(f"Audit row {slug!r} must remain unlinked")
                unlinked_audits.append(slug)
                new_lines.append(line)
                continue
            if slug in artifacts:
                if current_group.startswith("Test."):
                    if malleability == "spec" and current_group not in allowed_derived:
                        raise AuthorError(
                            f"spec-malleable Node refuses non-derived {current_group} test for {slug!r}"
                        )
                    assertion_type = current_group.split(".", 1)[1].lower()
                    test_rel = f"tests/test_{slug}.{assertion_type}.l1.py"
                    test_path = node_dir / test_rel
                    test_path.parent.mkdir(parents=True, exist_ok=True)
                    test_path.write_text(str(artifacts[slug]), encoding="utf-8")
                    written_files.append(test_path.relative_to(repo).as_posix())
                    linked_slugs[slug] = test_rel
                    new_lines.append(f"- [{slug}]({test_rel}):{rest}")
                    continue
                if current_group == "Probe":
                    probe_rel = f"probes/{slug}/probe.md"
                    probe_path = node_dir / probe_rel
                    probe_path.parent.mkdir(parents=True, exist_ok=True)
                    probe_path.write_text(str(artifacts[slug]), encoding="utf-8")
                    written_files.append(probe_path.relative_to(repo).as_posix())
                    linked_slugs[slug] = probe_rel
                    new_lines.append(f"- [{slug}]({probe_rel}):{rest}")
                    continue
        new_lines.append(line)

    # Check if any requested artifact targeted an absent/disallowed Evaluate or non-derived Test
    for extra_slug, entry in artifacts.items():
        if extra_slug in linked_slugs:
            continue
        if isinstance(entry, Mapping):
            req_kind = str(entry.get("kind", "")).strip()
            if malleability == "spec" and (
                req_kind == "Evaluate"
                or (req_kind.startswith("Test.") and req_kind not in allowed_derived)
            ):
                raise AuthorError(
                    f"spec-malleable Node refuses {req_kind!r} artifact request for {extra_slug!r}"
                )

    for rtest in reachability_tests:
        filename = str(rtest["filename"]).strip()
        content = str(rtest["content"])
        rpath = node_dir / "tests" / filename
        rpath.parent.mkdir(parents=True, exist_ok=True)
        rpath.write_text(content, encoding="utf-8")
        written_files.append(rpath.relative_to(repo).as_posix())

    spec_file.write_text("\n".join(new_lines) + "\n", encoding="utf-8")

    failing_check: dict[str, Any] | None = None
    check_test = payload.get("verify_failing_test")
    if isinstance(check_test, str) and check_test:
        test_target = node_dir / check_test
        proc = runner(
            [
                sys.executable,
                "-m",
                "pytest",
                "--import-mode=importlib",
                str(test_target),
            ],
            cwd=repo,
            check=False,
        )
        if proc.returncode == 0:
            raise AuthorError(
                f"expected unimplemented test {check_test!r} to fail, but it passed"
            )
        if proc.returncode != 1:
            raise AuthorError(
                f"test {check_test!r} failed to execute cleanly (exit {proc.returncode}): {proc.stdout}\n{proc.stderr}"
            )
        failing_check = {
            "test": check_test,
            "returncode": proc.returncode,
            "failed_for_absent_behavior": True,
        }

    return {
        "node_dir": node_rel,
        "malleability": malleability,
        "linked": linked_slugs,
        "unlinked_audits": unlinked_audits,
        "written_files": written_files,
        "failing_check": failing_check,
    }


def detect_language_skill(
    repo: Path,
    *,
    available_skills: Sequence[str] | None = None,
) -> dict[str, str]:
    """Detect the repository's language manifest and resolve its installed language skill."""
    detected: tuple[str, str] | None = None
    for manifest_name, skill_name in MANIFEST_LANGUAGE_SKILLS:
        if (repo / manifest_name).is_file():
            detected = (manifest_name, skill_name)
            break
    if detected is None:
        raise AuthorError("no recognized language manifest found at repository root")

    manifest_name, skill_name = detected
    if available_skills is None:
        plugins_root = repo / "src" / "plugins"
        discovered = (
            {p.name for p in plugins_root.iterdir() if p.is_dir()}
            if plugins_root.is_dir()
            else set()
        )
    else:
        discovered = {item.strip() for item in available_skills if item.strip()}

    if skill_name not in discovered:
        raise AuthorError(
            f"missing language skill {skill_name!r} required by manifest {manifest_name!r}"
        )
    return {"manifest": manifest_name, "language_skill": skill_name}


def _check_no_forbidden_refs_in_code(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".py":
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(
                node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
            ):
                doc = ast.get_docstring(node)
                if doc and FORBIDDEN_CODE_REF_RE.search(doc):
                    raise AuthorError(
                        f"{path.name}: docstring contains forbidden tree reference"
                    )
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("#") and FORBIDDEN_CODE_REF_RE.search(stripped):
                raise AuthorError(
                    f"{path.name}: comment contains forbidden tree reference"
                )


def commit_implementation(
    repo: Path,
    *,
    paths: Sequence[str],
    message_file: Path,
    change: int | None = None,
    runner: CommandRunner = default_runner,
) -> dict[str, Any]:
    """Commit implementation paths after enforcing boundary rules, leaving no dirty governed files."""
    _enforce_application_branch(
        repo, change=change, runner=runner, verb="author implement"
    )
    if not paths:
        raise AuthorError(
            "commit_implementation requires at least one implementation path"
        )
    if not message_file.is_file():
        raise AuthorError(f"commit message file not found: {message_file}")

    for rel in paths:
        norm = Path(rel).as_posix()
        if norm.startswith("spx/") or norm.endswith((".spec.md", ".adr.md", ".pdr.md")):
            raise AuthorError(
                f"no-spec-weakening: implement step refuses to edit governance or evidence path {norm!r}"
            )
        full = repo / norm
        if full.is_file():
            _check_no_forbidden_refs_in_code(full)

    _exec_cmd(["git", "-C", str(repo), "add", "--", *paths], runner=runner, cwd=repo)
    _exec_cmd(
        ["git", "-C", str(repo), "commit", "-F", str(message_file)],
        runner=runner,
        cwd=repo,
    )
    head = _exec_cmd(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        runner=runner,
        cwd=repo,
    ).strip()
    status_after = _exec_cmd(
        ["git", "-C", str(repo), "status", "--porcelain", "--", *paths],
        runner=runner,
        cwd=repo,
    ).strip()
    if status_after:
        raise AuthorError(
            f"governed files remain uncommitted after commit: {status_after}"
        )

    return {"commit": head, "committed_paths": list(paths), "clean": True}


def prepare_author_round(
    command: str,
    target: str,
    *,
    repo: Path,
    session_id: str | None = None,
    prior_author_session: str | None = None,
    earlier_artifacts: str | None = None,
    earlier_verdicts: str | None = None,
    fix_instructions: str | None = None,
    artifact_kind: str | None = None,
    available_skills: Sequence[str] | None = None,
    query_output: str | None = None,
    runner: CommandRunner = default_runner,
) -> dict[str, Any]:
    """Assemble an Author or Fixer launch prompt via context launch and resolve kind dispatch."""
    cmd = command.strip().lower()
    if cmd not in {"declare", "specify", "implement", "fix"}:
        raise AuthorError(f"unsupported author command {command!r}")

    if cmd == "fix":
        if (
            session_id is not None
            and prior_author_session is not None
            and session_id.strip() == prior_author_session.strip()
        ):
            raise AuthorError(
                "no-self-revision: Fixer Round cannot run in the same session that authored the rejected Round"
            )
        verdicts_payload = (earlier_verdicts or "").strip()
        if fix_instructions and fix_instructions.strip():
            verdicts_payload = f"{verdicts_payload}\n\nAuthorized Fix Instructions:\n{fix_instructions.strip()}"
        prompt = assemble_launch_prompt(
            "fixer",
            target,
            move="implement",
            repo=repo,
            earlier_artifacts=earlier_artifacts or "",
            earlier_verdicts=verdicts_payload,
            query_output=query_output,
            runner=runner,
        )
    else:
        prompt = assemble_launch_prompt(
            "author",
            target,
            move=cmd,
            repo=repo,
            query_output=query_output,
            runner=runner,
        )

    if artifact_kind is not None:
        resolved_skill = artifact_kind.strip()
    elif cmd == "implement":
        resolved_skill = detect_language_skill(repo, available_skills=available_skills)[
            "language_skill"
        ]
    else:
        resolved_skill = "product-graph"

    return {
        "command": cmd,
        "role": prompt.role,
        "agent": prompt.agent,
        "artifact_skill": resolved_skill,
        "query_name": prompt.query_name,
        "launch_prompt": prompt.render_text(),
    }


def _read_optional(path: Path | None) -> str | None:
    if path is None:
        return None
    return path.read_text(encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="author",
        description="Deterministic authoring helpers for /product-graph author.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_decl = sub.add_parser(
        "declare", help="Open a truth branch or commit declared files on it."
    )
    decl_sub = p_decl.add_subparsers(dest="declare_command", required=True)

    p_decl_open = decl_sub.add_parser(
        "open", help="Cut or check out change/<N> from its Base commit."
    )
    p_decl_open.add_argument("--repo", type=Path, default=Path("."))
    p_decl_open.add_argument("--change", type=int, required=True)
    p_decl_open.add_argument("--base", required=True)

    p_decl_commit = decl_sub.add_parser(
        "commit",
        help="Validate declared surface, form, and Product Part gates, then commit on change/<N>.",
    )
    p_decl_commit.add_argument("--repo", type=Path, default=Path("."))
    p_decl_commit.add_argument("--change", type=int, required=True)
    p_decl_commit.add_argument("--message-file", type=Path, required=True)
    p_decl_commit.add_argument("--new-nodes-file", type=Path, default=None)
    p_decl_commit.add_argument("--product-part-file", type=Path, default=None)

    p_spec = sub.add_parser(
        "specify", help="Write verification artifacts and link slugs."
    )
    p_spec.add_argument("--repo", type=Path, required=True)
    p_spec.add_argument("--node", required=True)
    p_spec.add_argument("--artifacts-file", type=Path, required=True)
    p_spec.add_argument("--change", type=int, default=None)

    p_impl = sub.add_parser(
        "implement", help="Detect language skill or commit implementation."
    )
    p_impl.add_argument("--repo", type=Path, required=True)
    p_impl.add_argument("--available-skills", nargs="*", default=None)
    p_impl.add_argument("--paths-file", type=Path, default=None)
    p_impl.add_argument("--message-file", type=Path, default=None)
    p_impl.add_argument("--change", type=int, default=None)

    p_disp = sub.add_parser(
        "dispatch", help="Prepare an Author or Fixer Round via context launch."
    )
    p_disp.add_argument("verb", choices=("declare", "specify", "implement", "fix"))
    p_disp.add_argument("target")
    p_disp.add_argument("--repo", type=Path, required=True)
    p_disp.add_argument("--session-id", default=None)
    p_disp.add_argument("--prior-author-session", default=None)
    p_disp.add_argument("--earlier-artifacts-file", type=Path, default=None)
    p_disp.add_argument("--earlier-verdicts-file", type=Path, default=None)
    p_disp.add_argument("--fix-instructions-file", type=Path, default=None)
    p_disp.add_argument("--artifact-kind", default=None)
    p_disp.add_argument("--available-skills", nargs="*", default=None)
    p_disp.add_argument("--query-output-file", type=Path, default=None)
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: CommandRunner = default_runner,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "declare":
            if args.declare_command == "open":
                out: dict[str, Any] = open_truth_branch(
                    args.repo,
                    change=args.change,
                    base=args.base,
                    runner=runner,
                )
            else:
                out = commit_truth_branch(
                    args.repo,
                    change=args.change,
                    message_file=args.message_file,
                    new_nodes_file=args.new_nodes_file,
                    product_part_file=args.product_part_file,
                    runner=runner,
                )
        elif args.command == "specify":
            payload = json.loads(args.artifacts_file.read_text(encoding="utf-8"))
            out = specify_evidence(
                args.repo,
                args.node,
                payload,
                change=args.change,
                runner=runner,
            )
        elif args.command == "implement":
            if args.paths_file is not None:
                if args.message_file is None:
                    raise AuthorError("--message-file is required with --paths-file")
                paths = json.loads(args.paths_file.read_text(encoding="utf-8"))
                out = commit_implementation(
                    args.repo,
                    paths=[str(p) for p in paths],
                    message_file=args.message_file,
                    change=args.change,
                    runner=runner,
                )
            else:
                out = detect_language_skill(
                    args.repo, available_skills=args.available_skills
                )
        else:
            out = prepare_author_round(
                args.verb,
                args.target,
                repo=args.repo,
                session_id=args.session_id,
                prior_author_session=args.prior_author_session,
                earlier_artifacts=_read_optional(args.earlier_artifacts_file),
                earlier_verdicts=_read_optional(args.earlier_verdicts_file),
                fix_instructions=_read_optional(args.fix_instructions_file),
                artifact_kind=args.artifact_kind,
                available_skills=args.available_skills,
                query_output=_read_optional(args.query_output_file),
                runner=runner,
            )
    except (
        AuthorError,
        ValueError,
        OSError,
        json.JSONDecodeError,
        RuntimeCommandError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    sys.stdout.write(json.dumps(out, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
