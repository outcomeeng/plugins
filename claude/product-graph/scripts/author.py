"""Deterministic authoring mechanics for /product-graph author (declare, specify, implement, fix)."""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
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
VALID_MALLEABILITIES = frozenset({"spec", "verification", "implementation"})
MAX_RULES_PER_GROUP = 10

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
    r"^([1-9][0-9](?:\.[0-9]{2})*)-([a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*)"
)
SLUG_RE = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*$")
GROUP_HEADING_RE = re.compile(
    r"^###\s+(Test[.](?:Scenario|Conformance|Property|Compliance)|Probe|Audit)(?::\s+(.+))?$"
)
SUBSECTION_HEADING_RE = re.compile(
    r"^###\s+(Test\.Mapping|Evaluate):\s+([a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*)$"
)
ROW_RE = re.compile(r"^- ([a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*):(.*)$")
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
                s_type, s_slug = s_match.group(1), s_match.group(2)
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
            slug, rest = r_match.group(1), r_match.group(2)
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
        status_doc: dict[str, Any] = {
            "state": "declared",
            "malleability": malleability or "implementation",
            "verification": (
                {"audit": {s: {"verdict": "not-run"} for s in sorted(audit_slugs)}}
                if audit_slugs
                else {}
            ),
        }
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


def specify_evidence(
    repo: Path,
    node_rel: str,
    payload: Mapping[str, Any],
    *,
    runner: CommandRunner = default_runner,
) -> dict[str, Any]:
    """Write verification artifacts matching each Assertion heading and link plain slugs."""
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
            s_type, s_slug = s_match.group(1), s_match.group(2)
            current_group = s_type
            if s_slug in artifacts:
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
            slug, rest = r_match.group(1), r_match.group(2)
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
    runner: CommandRunner = default_runner,
) -> dict[str, Any]:
    """Commit implementation paths after enforcing boundary rules, leaving no dirty governed files."""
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
        "declare", help="Write a Node declaration or Decision Record."
    )
    p_decl.add_argument("--repo", type=Path, required=True)
    p_decl.add_argument("--subsection-file", type=Path, required=True)

    p_spec = sub.add_parser(
        "specify", help="Write verification artifacts and link slugs."
    )
    p_spec.add_argument("--repo", type=Path, required=True)
    p_spec.add_argument("--node", required=True)
    p_spec.add_argument("--artifacts-file", type=Path, required=True)

    p_impl = sub.add_parser(
        "implement", help="Detect language skill or commit implementation."
    )
    p_impl.add_argument("--repo", type=Path, required=True)
    p_impl.add_argument("--available-skills", nargs="*", default=None)
    p_impl.add_argument("--paths-file", type=Path, default=None)
    p_impl.add_argument("--message-file", type=Path, default=None)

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
            payload = json.loads(args.subsection_file.read_text(encoding="utf-8"))
            out: dict[str, Any] = declare_subsection(args.repo, payload)
        elif args.command == "specify":
            payload = json.loads(args.artifacts_file.read_text(encoding="utf-8"))
            out = specify_evidence(args.repo, args.node, payload, runner=runner)
        elif args.command == "implement":
            if args.paths_file is not None:
                if args.message_file is None:
                    raise AuthorError("--message-file is required with --paths-file")
                paths = json.loads(args.paths_file.read_text(encoding="utf-8"))
                out = commit_implementation(
                    args.repo,
                    paths=[str(p) for p in paths],
                    message_file=args.message_file,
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
