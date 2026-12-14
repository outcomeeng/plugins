"""Verifier session launch dispatch and sealed verification-run drivers for Audit and Review."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

_SCRIPTS_DIR = Path(__file__).resolve().parent


def _load_sibling(stem: str) -> Any:
    path = (_SCRIPTS_DIR / f"{stem}.py").resolve()
    mod_name = f"_product_graph_{stem}"
    cached = sys.modules.get(mod_name)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load sibling module {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


if TYPE_CHECKING:
    from launch import LaunchPrompt, assemble_launch_prompt
    from runtime import (
        CommandRunner,
        RuntimeCommandError,
        default_runner,
        git_run,
        write_payload_file,
    )
else:
    _rt = _load_sibling("runtime")
    CommandRunner = _rt.CommandRunner
    RuntimeCommandError = _rt.RuntimeCommandError
    default_runner = _rt.default_runner
    git_run = _rt.git_run
    write_payload_file = _rt.write_payload_file
    _ln = _load_sibling("launch")
    LaunchPrompt = _ln.LaunchPrompt
    assemble_launch_prompt = _ln.assemble_launch_prompt

PLUGIN_NAME: Final = "product-graph"
PLUGIN_VERSION: Final = "0.1.0"
VERIFIER_AGENT: Final = "verifier"
SKILL_NAME: Final = "product-graph"

NODE_SUFFIXES: Final[tuple[str, ...]] = (
    ".product",
    ".substrate",
    ".capability",
    ".domain",
    ".interface",
    ".surface",
    ".variant",
)
ROLE_BUCKET_STEMS: Final[frozenset[str]] = frozenset(
    {
        "capabilities",
        "domains",
        "surfaces",
        "substrates",
        "interfaces",
        "variants",
        "utils",
        "helpers",
        "misc",
        "common",
    }
)
GENERATED_PATH_MARKERS: Final[tuple[str, ...]] = (
    "dist/",
    "build/",
    "generated/",
    ".generated.",
    "-generated.",
)

_NODE_SEG_RE: Final = re.compile(
    r"^(?P<index>[1-9][0-9](?:[.][0-9]{2})*)-(?P<slug>[a-z][a-z0-9]*(?:-[a-z0-9]+)*)[.](?P<kind>[a-z]+)$"
)
_DECISION_FILE_RE: Final = re.compile(
    r"^(?P<index>[1-9][0-9](?:[.][0-9]{2})*)-(?P<slug>[a-z][a-z0-9]*(?:-[a-z0-9]+)*)[.](?P<kind>adr|pdr)[.]md$"
)
_HEADING_RE: Final = re.compile(r"^(?P<hashes>#{2,6})\s+(?P<title>.+?)\s*$")
_ROW_RE: Final = re.compile(
    r"^-\s+(?:\[(?P<lslug>[a-z0-9]+(?:-[a-z0-9]+)*)\]\((?P<link>[^)\s]+)\)|(?P<pslug>[a-z0-9]+(?:-[a-z0-9]+)*))\s*:\s*(?P<text>.+?)\s*$"
)
_INLINE_TAG_RE: Final = re.compile(
    r"\[(?:test|eval|probe|audit|manual)\]", re.IGNORECASE
)
_TEMPORAL_VOICE_RE: Final = re.compile(
    r"\b(?:previously|used to|was refactored|was migrated|migrated from|formerly|in PR #|TODO:)\b",
    re.IGNORECASE,
)
_BARE_DECISION_RE: Final = re.compile(
    r"(?<![/\w-])\d{2}-[a-z0-9-]+[.](?:adr|pdr)[.]md\b"
)
_MARKDOWN_LINK_RE: Final = re.compile(r"\[[^\]]+\]\((?P<target>[^)\s]+)\)")
_PROSE_COUPLED_RE: Final = re.compile(
    r"(?:[.]spec[.]md|read_text\(\).*spec|assert\s+True\b)",
    re.IGNORECASE,
)


class VerificationError(RuntimeError):
    """Raised when a verification precondition or run command fails."""

    def __init__(
        self, code: str, message: str, *, detail: dict[str, Any] | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = dict(detail) if detail is not None else None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.detail is not None:
            payload["detail"] = dict(self.detail)
        return payload


@dataclass(frozen=True)
class AuditAssertionRow:
    """One parsed assertion row under a typed heading in a Node spec."""

    slug: str
    group_type: str
    heading: str
    text: str
    link: str | None


@dataclass(frozen=True)
class AuditFindingInput:
    """Structured finding to record through the verification run finding command."""

    unit_id: str
    rule: str
    location: str
    message: str
    observed: str
    expected: str
    severity: str = "blocking"


VALID_REVIEW_DISPOSITIONS: Final[frozenset[str]] = frozenset(
    {"BLOCKING", "DEBT", "FILED", "STALE"}
)
VALID_REVIEW_VERDICTS: Final[frozenset[str]] = frozenset({"approved", "rejected"})


@dataclass(frozen=True)
class ReviewFindingInput:
    """Structured finding to record on a changeset review run."""

    disposition: str
    summary: str
    body: str
    path: str | None = None
    issues_entry: dict[str, str] | None = None
    base_ref_evidence: str | None = None
    line: int | None = None
    position: int | None = None
    side: str | None = None
    diff_hunk: str | None = None


@dataclass
class RunDriverResult:
    """Summary of one sealed verification run."""

    run_token: str
    verification_type: str
    scope_type: str
    scope: str
    terminal_status: str
    scope_units: list[str] = field(default_factory=list)
    findings_count: int = 0
    rendered: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "runToken": self.run_token,
            "verificationType": self.verification_type,
            "scopeType": self.scope_type,
            "scope": self.scope,
            "terminalStatus": self.terminal_status,
            "scopeUnits": list(self.scope_units),
            "findingsCount": self.findings_count,
            "rendered": dict(self.rendered),
        }


def _producer_identity(invocation_role: str = "verifier") -> dict[str, str]:
    return {
        "producerKind": "agent",
        "agentName": VERIFIER_AGENT,
        "agentOwningPluginName": PLUGIN_NAME,
        "skillName": SKILL_NAME,
        "skillOwningPluginName": PLUGIN_NAME,
        "invocationRole": invocation_role,
    }


def _producer_provenance() -> dict[str, str]:
    return {
        "agentOwningPluginVersion": PLUGIN_VERSION,
        "skillOwningPluginVersion": PLUGIN_VERSION,
    }


def _parse_json_output(raw: str, label: str) -> dict[str, Any]:
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    for candidate in (raw.strip(), *(reversed(lines))):
        if not candidate:
            continue
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue
    raise VerificationError(
        "unusable_output",
        f"{label} did not emit a JSON object: {raw.strip()[:200]}",
    )


def _exec_spx(
    args: Sequence[str],
    *,
    repo: Path,
    runner: CommandRunner,
    label: str,
) -> dict[str, Any]:
    proc = runner(args, cwd=repo, check=False)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise VerificationError(
            "spx_command_failed",
            f"{label} failed (exit {proc.returncode}): {detail}",
            detail={"command": list(args), "returncode": proc.returncode},
        )
    return _parse_json_output(proc.stdout, label)


class VerificationRunDriver:
    """Drives the four verification run commands using file payloads exclusively."""

    def __init__(
        self,
        *,
        repo: Path,
        verification_type: str,
        scope_type: str,
        scope: str,
        scratch_dir: Path,
        runner: CommandRunner = default_runner,
        change_ref: str | None = None,
        verifier_id: str | None = None,
    ) -> None:
        self.repo = repo
        self.verification_type = verification_type
        self.scope_type = scope_type
        self.scope = scope
        self.scratch_dir = scratch_dir
        self.runner = runner
        self.change_ref = change_ref
        self.verifier_id = verifier_id
        self.run_token: str | None = None
        self.scope_units: list[str] = []
        self.findings_count = 0
        self._seq = 0

    def _next_file(self, stem: str) -> str:
        self._seq += 1
        return f"{stem}-{self._seq}.json"

    def start(
        self,
        input_payload: Mapping[str, Any],
        *,
        expectations: Mapping[str, Any] | None = None,
    ) -> str:
        input_path = write_payload_file(
            self.scratch_dir,
            self._next_file("start-input"),
            input_payload,
        )
        args = [
            "spx",
            "verification",
            "run",
            "start",
            "--verification-type",
            self.verification_type,
            "--scope-type",
            self.scope_type,
            "--scope",
            self.scope,
            "--input",
            str(input_path),
        ]
        if self.change_ref:
            args.extend(["--change", self.change_ref])
        if self.verifier_id:
            args.extend(["--verifier", self.verifier_id])
        if expectations is not None:
            exp_path = write_payload_file(
                self.scratch_dir,
                self._next_file("start-expectations"),
                expectations,
            )
            args.extend(["--expectations", str(exp_path)])

        started = _exec_spx(
            args,
            repo=self.repo,
            runner=self.runner,
            label="verification run start",
        )
        token = started.get("runToken")
        if not isinstance(token, str) or not token.strip():
            raise VerificationError(
                "missing_run_token",
                "verification run start returned no runToken",
            )
        self.run_token = token
        return token

    def add_scope(
        self,
        payload: Mapping[str, Any],
        *,
        unit_label: str,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        if self.run_token is None:
            raise VerificationError(
                "run_not_started", "start must be called before scope add"
            )
        payload_path = write_payload_file(
            self.scratch_dir,
            self._next_file("scope"),
            payload,
        )
        args = [
            "spx",
            "verification",
            "run",
            "scope",
            "add",
            "--verification-type",
            self.verification_type,
            "--scope-type",
            self.scope_type,
            "--scope",
            self.scope,
            "--run",
            self.run_token,
            "--payload",
            str(payload_path),
        ]
        if idempotency_key:
            args.extend(["--idempotency-key", idempotency_key])
        res = _exec_spx(
            args,
            repo=self.repo,
            runner=self.runner,
            label="verification run scope add",
        )
        self.scope_units.append(unit_label)
        return res

    def add_finding(
        self,
        payload: Mapping[str, Any],
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        if self.run_token is None:
            raise VerificationError(
                "run_not_started", "start must be called before finding add"
            )
        payload_path = write_payload_file(
            self.scratch_dir,
            self._next_file("finding"),
            payload,
        )
        args = [
            "spx",
            "verification",
            "run",
            "finding",
            "add",
            "--verification-type",
            self.verification_type,
            "--scope-type",
            self.scope_type,
            "--scope",
            self.scope,
            "--run",
            self.run_token,
            "--payload",
            str(payload_path),
        ]
        if idempotency_key:
            args.extend(["--idempotency-key", idempotency_key])
        res = _exec_spx(
            args,
            repo=self.repo,
            runner=self.runner,
            label="verification run finding add",
        )
        self.findings_count += 1
        return res

    def finish(
        self,
        terminal_status: str,
        *,
        terminal_metadata: Mapping[str, Any] | None = None,
    ) -> RunDriverResult:
        if self.run_token is None:
            raise VerificationError(
                "run_not_started", "start must be called before finish"
            )
        args = [
            "spx",
            "verification",
            "run",
            "finish",
            "--verification-type",
            self.verification_type,
            "--scope-type",
            self.scope_type,
            "--scope",
            self.scope,
            "--run",
            self.run_token,
            "--terminal-status",
            terminal_status,
        ]
        if terminal_metadata is not None:
            meta_path = write_payload_file(
                self.scratch_dir,
                self._next_file("finish-meta"),
                terminal_metadata,
            )
            args.extend(["--terminal-metadata", str(meta_path)])
        _exec_spx(
            args,
            repo=self.repo,
            runner=self.runner,
            label="verification run finish",
        )
        rendered = _exec_spx(
            [
                "spx",
                "verification",
                "run",
                "render",
                "--verification-type",
                self.verification_type,
                "--scope-type",
                self.scope_type,
                "--scope",
                self.scope,
                "--run",
                self.run_token,
            ],
            repo=self.repo,
            runner=self.runner,
            label="verification run render",
        )
        return RunDriverResult(
            run_token=self.run_token,
            verification_type=self.verification_type,
            scope_type=self.scope_type,
            scope=self.scope,
            terminal_status=terminal_status,
            scope_units=list(self.scope_units),
            findings_count=self.findings_count,
            rendered=rendered,
        )


def dispatch_verifier(
    move: str,
    target: str,
    *,
    commit: str,
    repo: Path | None = None,
    launcher_role: str | None = None,
    verifier_session: str | None = None,
    author_session: str | None = None,
    query_name: str | None = None,
    query_output: str | None = None,
    change_context_script: Path | None = None,
    earlier_artifacts: str | None = None,
    earlier_verdicts: str | None = None,
    fixer_instructions: str | None = None,
    launcher_reasoning: str | None = None,
    runner: CommandRunner = default_runner,
) -> LaunchPrompt:
    """Assemble an isolated Verifier launch prompt while rejecting Position/Author self-verification."""
    if launcher_role is not None and launcher_role.strip().lower() in {
        "position-inline",
        "author-self",
    }:
        raise VerificationError(
            "no_position_verifier",
            "a Position holder or Author must never act as the Verifier of a Round",
        )
    if (
        verifier_session is not None
        and author_session is not None
        and verifier_session.strip()
        and verifier_session.strip() == author_session.strip()
    ):
        raise VerificationError(
            "no_position_verifier",
            "Verifier session must be distinct from the Round's Author session",
        )
    resolved_move = move.strip().lower()
    if resolved_move not in {"audit", "review", "close"}:
        raise VerificationError(
            "invalid_move",
            f"unsupported verifier move {move!r}; expected audit, review, or close",
        )
    try:
        prompt: LaunchPrompt = assemble_launch_prompt(
            "verifier",
            target,
            move=resolved_move,
            repo=repo,
            commit=commit,
            earlier_artifacts=earlier_artifacts,
            earlier_verdicts=earlier_verdicts,
            fixer_instructions=fixer_instructions,
            launcher_reasoning=launcher_reasoning,
            query_name=query_name,
            query_output=query_output,
            change_context_script=change_context_script,
            runner=runner,
        )
    except ValueError as exc:
        raise VerificationError("verifier_isolation", str(exc)) from exc
    return prompt


def _git_show(repo: Path, commit: str, rel_path: str, *, runner: CommandRunner) -> str:
    try:
        return git_run(["show", f"{commit}:{rel_path}"], repo=repo, runner=runner)
    except RuntimeCommandError as exc:
        raise VerificationError(
            "missing_subject",
            f"cannot read {rel_path} at commit {commit}: {exc}",
        ) from exc


def _git_show_optional(
    repo: Path, commit: str, rel_path: str, *, runner: CommandRunner
) -> str | None:
    try:
        return git_run(["show", f"{commit}:{rel_path}"], repo=repo, runner=runner)
    except RuntimeCommandError:
        return None


def _git_object_exists(
    repo: Path, commit: str, rel_path: str, *, runner: CommandRunner
) -> None:
    try:
        git_run(["cat-file", "-e", f"{commit}:{rel_path}"], repo=repo, runner=runner)
    except RuntimeCommandError as exc:
        raise VerificationError(
            "missing_subject",
            f"cannot read {rel_path} at commit {commit}: {exc}",
        ) from exc


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            meta: dict[str, str] = {}
            for raw in lines[1:idx]:
                stripped = raw.split("#", 1)[0].strip()
                if ":" in stripped:
                    k, v = stripped.split(":", 1)
                    meta[k.strip()] = v.strip().strip("'\"")
            return meta, "\n".join(lines[idx + 1 :])
    return {}, text


def _resolve_node_spec_path(node_or_spec: str) -> tuple[str, str]:
    clean = node_or_spec.rstrip("/")
    if clean.endswith(".spec.md"):
        return str(Path(clean).parent.as_posix()), clean
    last = Path(clean).name
    match = _NODE_SEG_RE.match(last)
    if match:
        slug = match.group("slug")
        return clean, f"{clean}/{slug}.spec.md"
    raise VerificationError(
        "invalid_node_path",
        f"cannot resolve spec path from {node_or_spec!r}",
    )


def parse_spec_assertions(spec_text: str) -> list[AuditAssertionRow]:
    """Parse typed assertion rows from a Node spec body."""
    _, body = _parse_frontmatter(spec_text)
    rows: list[AuditAssertionRow] = []
    current_group = ""
    current_heading = ""
    for line in body.splitlines():
        h_match = _HEADING_RE.match(line)
        if h_match:
            title = h_match.group("title")
            current_heading = title
            if title.startswith("Audit"):
                current_group = "Audit"
            elif title.startswith("Test."):
                current_group = title.split(":", 1)[0].strip()
            elif title.startswith("Evaluate"):
                current_group = "Evaluate"
            elif title.startswith("Probe"):
                current_group = "Probe"
            else:
                current_group = ""
            continue
        if not current_group:
            continue
        r_match = _ROW_RE.match(line)
        if r_match:
            slug = r_match.group("lslug") or r_match.group("pslug")
            if slug:
                rows.append(
                    AuditAssertionRow(
                        slug=slug,
                        group_type=current_group,
                        heading=current_heading,
                        text=r_match.group("text"),
                        link=r_match.group("link"),
                    )
                )
    return rows


def _audit_scope_payload(
    *,
    unit_id: str,
    subject: str,
    audit_class: str,
    audit_kind: str,
    partition: str,
    concern: str,
    parent_unit_id: str | None = None,
    judged_paths: Sequence[str] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "unitId": unit_id,
        "subject": subject,
        "auditClass": audit_class,
        "auditKind": audit_kind,
        "coverageRequirement": "required",
        "coverageStatus": "audited",
        "priorContext": {
            "changedFilePartition": partition,
            "concernPartition": concern,
        },
        "expectedProducer": _producer_identity(),
        "recordedByRunDriver": _producer_identity(),
        "producerProvenance": _producer_provenance(),
    }
    if parent_unit_id is not None:
        payload["parentUnitId"] = parent_unit_id
    if judged_paths:
        payload["judgedPaths"] = list(judged_paths)
    return payload


def _audit_finding_payload(finding: AuditFindingInput) -> dict[str, Any]:
    return {
        "unitId": finding.unit_id,
        "rule": finding.rule,
        "location": finding.location,
        "message": finding.message,
        "severity": finding.severity,
        "producerIdentity": _producer_identity(),
        "producerProvenance": _producer_provenance(),
        "evidence": {
            "observed": finding.observed,
            "expected": finding.expected,
        },
    }


AssertionJudge = Callable[[AuditAssertionRow, str], list[AuditFindingInput]]


def _validate_audit_judgment(
    judgment: Mapping[str, Any] | None,
    *,
    coverage_field: str,
    required_items: Sequence[str],
    unread_code: str,
    context_label: str,
) -> tuple[list[str], list[AuditFindingInput], str]:
    """Validate an audit Verifier judgment payload before sealing any run."""
    if judgment is None:
        raise VerificationError(
            "missing_judgment",
            f"{context_label} requires --judgment-file holding the auditing Verifier's "
            f"{coverage_field}, findings, and verdict",
        )
    if not isinstance(judgment, Mapping):
        raise VerificationError(
            "invalid_judgment",
            f"{context_label} judgment payload must be a JSON object",
        )

    raw_covered = judgment.get(coverage_field)
    if not isinstance(raw_covered, list):
        raise VerificationError(
            "invalid_judgment",
            f"judgment payload field {coverage_field!r} must be a list of strings",
        )
    covered: list[str] = []
    for item in raw_covered:
        if not isinstance(item, str) or not item.strip():
            raise VerificationError(
                "invalid_judgment",
                f"each entry in {coverage_field!r} must be a non-empty string",
            )
        normalized = (
            Path(item.strip()).as_posix()
            if coverage_field == "judgedPaths"
            else item.strip()
        )
        covered.append(normalized)

    raw_findings = judgment.get("findings")
    if not isinstance(raw_findings, list):
        raise VerificationError(
            "invalid_judgment",
            "judgment payload field 'findings' must be a list",
        )
    parsed_findings: list[AuditFindingInput] = []
    for idx, raw_item in enumerate(raw_findings):
        if not isinstance(raw_item, Mapping):
            raise VerificationError(
                "invalid_judgment",
                f"finding at index {idx} must be a JSON object",
            )
        vals: dict[str, str] = {}
        for field_name in ("rule", "location", "message", "observed", "expected"):
            raw_val = raw_item.get(field_name)
            if not isinstance(raw_val, str) or not raw_val.strip():
                raise VerificationError(
                    "invalid_judgment",
                    f"finding at index {idx} requires a non-empty string {field_name!r}",
                )
            vals[field_name] = raw_val.strip()
        raw_sev = raw_item.get("severity", "blocking")
        if not isinstance(raw_sev, str) or not raw_sev.strip():
            raise VerificationError(
                "invalid_judgment",
                f"finding at index {idx} field 'severity' must be a non-empty string",
            )
        parsed_findings.append(
            AuditFindingInput(
                unit_id="",
                rule=vals["rule"],
                location=vals["location"],
                message=vals["message"],
                observed=vals["observed"],
                expected=vals["expected"],
                severity=raw_sev.strip(),
            )
        )

    raw_verdict = judgment.get("verdict")
    if not isinstance(raw_verdict, str) or raw_verdict not in VALID_REVIEW_VERDICTS:
        raise VerificationError(
            "invalid_judgment",
            f"judgment payload field 'verdict' must be 'approved' or 'rejected', got {raw_verdict!r}",
        )

    covered_set = set(covered)
    missing_items: list[str] = []
    for req in required_items:
        norm_req = Path(req).as_posix() if coverage_field == "judgedPaths" else req
        if norm_req not in covered_set:
            missing_items.append(norm_req)
    if missing_items:
        raise VerificationError(
            unread_code,
            f"cannot seal {context_label} while item(s) remain missing from {coverage_field}: "
            f"{', '.join(missing_items)}",
            detail={"unread": missing_items},
        )

    return covered, parsed_findings, raw_verdict


def _combine_audit_findings(
    deterministic: Sequence[AuditFindingInput],
    verifier_findings: Sequence[AuditFindingInput],
    *,
    default_unit_id: str,
) -> list[AuditFindingInput]:
    """Merge deterministic and Verifier findings with 1-to-1 matching on (rule, location)."""
    used = [False] * len(verifier_findings)
    combined: list[AuditFindingInput] = []
    for det in deterministic:
        matched_idx: int | None = None
        for idx, vf in enumerate(verifier_findings):
            if not used[idx] and vf.rule == det.rule and vf.location == det.location:
                matched_idx = idx
                break
        if matched_idx is not None:
            used[matched_idx] = True
            vf = verifier_findings[matched_idx]
            combined.append(
                AuditFindingInput(
                    unit_id=det.unit_id,
                    rule=vf.rule,
                    location=vf.location,
                    message=vf.message,
                    observed=vf.observed,
                    expected=vf.expected,
                    severity=vf.severity,
                )
            )
        else:
            combined.append(det)
    for idx, vf in enumerate(verifier_findings):
        if not used[idx]:
            combined.append(
                AuditFindingInput(
                    unit_id=vf.unit_id or default_unit_id,
                    rule=vf.rule,
                    location=vf.location,
                    message=vf.message,
                    observed=vf.observed,
                    expected=vf.expected,
                    severity=vf.severity,
                )
            )
    return combined


def _assert_audit_verdict_matches(verdict: str, findings_count: int) -> None:
    expected_verdict = "rejected" if findings_count >= 1 else "approved"
    if verdict != expected_verdict:
        raise VerificationError(
            "verdict_mismatch",
            f"judgment verdict {verdict!r} mismatches finding count ({findings_count}); "
            f"expected {expected_verdict!r}",
            detail={
                "verdict": verdict,
                "findingsCount": findings_count,
                "expectedVerdict": expected_verdict,
            },
        )


def audit_assertions(
    repo: Path,
    node_or_spec: str,
    *,
    commit: str,
    judgment: Mapping[str, Any] | None = None,
    judgment_file: Path | None = None,
    scratch_dir: Path | None = None,
    judge: AssertionJudge | None = None,
    runner: CommandRunner = default_runner,
    change_ref: str | None = None,
) -> dict[str, Any]:
    """Audit each Audit row of a Node spec (read-only) and seal one verification run."""
    node_dir, spec_rel = _resolve_node_spec_path(node_or_spec)
    spec_text = _git_show(repo, commit, spec_rel, runner=runner)
    rows = parse_spec_assertions(spec_text)
    audit_rows = [row for row in rows if row.group_type == "Audit"]
    skipped_non_audit = [row.slug for row in rows if row.group_type != "Audit"]

    if not audit_rows:
        raise VerificationError(
            "empty_audit_scope",
            f"spec {spec_rel!r} at {commit} declares 0 Audit assertion rows; cannot seal an empty assertion audit",
            detail={"path": spec_rel, "commit": commit},
        )

    resolved_judgment = (
        judgment
        if judgment is not None
        else (
            load_review_judgment(judgment_file) if judgment_file is not None else None
        )
    )
    judged_assertions, verifier_findings, verdict = _validate_audit_judgment(
        resolved_judgment,
        coverage_field="judgedAssertions",
        required_items=[row.slug for row in audit_rows],
        unread_code="unread_assertion",
        context_label="audit assertions",
    )

    root_unit = f"spec:{spec_rel}@{commit}"
    vf_by_slug: dict[str, list[AuditFindingInput]] = {
        row.slug: [] for row in audit_rows
    }
    unanchored_vf: list[AuditFindingInput] = []
    for vf in verifier_findings:
        matched_slug: str | None = None
        for row in audit_rows:
            if (
                vf.location == f"{spec_rel}#{row.slug}"
                or vf.location.endswith(f"#{row.slug}")
                or vf.location == row.slug
            ):
                matched_slug = row.slug
                break
        if matched_slug is not None:
            vf_by_slug[matched_slug].append(vf)
        else:
            unanchored_vf.append(vf)

    combined_by_slug: dict[str, list[AuditFindingInput]] = {}
    total_findings = 0
    for row in audit_rows:
        child_unit = f"assertion:{spec_rel}#{row.slug}@{commit}"
        det_findings: list[AuditFindingInput] = []
        if judge is not None:
            det_findings = judge(row, spec_text)
        else:
            if row.link is not None:
                det_findings.append(
                    AuditFindingInput(
                        unit_id=child_unit,
                        rule="audit-unlinked",
                        location=f"{spec_rel}#{row.slug}",
                        message="Audit assertion row must not carry an artifact link",
                        observed=f"linked to {row.link}",
                        expected="plain unlinked Audit slug",
                    )
                )
            if _INLINE_TAG_RE.search(row.text):
                det_findings.append(
                    AuditFindingInput(
                        unit_id=child_unit,
                        rule="no-inline-tag",
                        location=f"{spec_rel}#{row.slug}",
                        message="Audit assertion row carries an inline verification tag",
                        observed=row.text,
                        expected="untagged Audit assertion row",
                    )
                )
        row_combined = _combine_audit_findings(
            det_findings, vf_by_slug[row.slug], default_unit_id=child_unit
        )
        combined_by_slug[row.slug] = row_combined
        total_findings += len(row_combined)

    unanchored_combined = [
        AuditFindingInput(
            unit_id=root_unit,
            rule=vf.rule,
            location=vf.location,
            message=vf.message,
            observed=vf.observed,
            expected=vf.expected,
            severity=vf.severity,
        )
        for vf in unanchored_vf
    ]
    total_findings += len(unanchored_combined)
    _assert_audit_verdict_matches(verdict, total_findings)

    def _run_in(work_dir: Path) -> dict[str, Any]:
        driver = VerificationRunDriver(
            repo=repo,
            verification_type="audit",
            scope_type="file",
            scope=spec_rel,
            scratch_dir=work_dir,
            runner=runner,
            change_ref=change_ref,
            verifier_id=f"agent:{VERIFIER_AGENT}",
        )
        driver.start(
            {
                "commit": commit,
                "path": spec_rel,
                "node": node_dir,
                "auditKind": "spec",
                "sha256": hashlib.sha256(spec_text.encode("utf-8")).hexdigest(),
            }
        )
        driver.add_scope(
            _audit_scope_payload(
                unit_id=root_unit,
                subject=spec_rel,
                audit_class="spec",
                audit_kind="spec",
                partition=spec_rel,
                concern="audit-assertions",
                judged_paths=[spec_rel],
            ),
            unit_label=root_unit,
            idempotency_key=f"scope-root-{commit}",
        )
        for row in audit_rows:
            child_unit = f"assertion:{spec_rel}#{row.slug}@{commit}"
            driver.add_scope(
                _audit_scope_payload(
                    unit_id=child_unit,
                    parent_unit_id=root_unit,
                    subject=f"{spec_rel}#{row.slug}",
                    audit_class="spec",
                    audit_kind="spec",
                    partition=spec_rel,
                    concern=row.slug,
                ),
                unit_label=child_unit,
                idempotency_key=f"scope-{row.slug}-{commit}",
            )
            for idx, finding in enumerate(combined_by_slug[row.slug], start=1):
                driver.add_finding(
                    _audit_finding_payload(finding),
                    idempotency_key=f"finding-{row.slug}-{idx}-{commit}",
                )
        for idx, finding in enumerate(unanchored_combined, start=1):
            driver.add_finding(
                _audit_finding_payload(finding),
                idempotency_key=f"finding-root-{idx}-{commit}",
            )

        sealed = driver.finish(verdict)
        return {
            **sealed.to_dict(),
            "auditedAssertions": [row.slug for row in audit_rows],
            "judgedAssertions": judged_assertions,
            "skippedNonAudit": skipped_non_audit,
        }

    if scratch_dir is not None:
        return _run_in(scratch_dir)
    with tempfile.TemporaryDirectory(prefix="pg-audit-assertions-") as tmp:
        return _run_in(Path(tmp))


def _audit_linked_evidence_kind(
    *,
    repo: Path,
    node_dir: str,
    spec_rel: str,
    commit: str,
    audit_kind: str,
    linked_paths: Sequence[str],
    findings_by_path: Mapping[str, Sequence[AuditFindingInput]],
    root_findings: Sequence[AuditFindingInput],
    scratch_dir: Path,
    runner: CommandRunner,
    change_ref: str | None,
) -> dict[str, Any]:
    driver = VerificationRunDriver(
        repo=repo,
        verification_type="audit",
        scope_type="file",
        scope=spec_rel,
        scratch_dir=scratch_dir,
        runner=runner,
        change_ref=change_ref,
        verifier_id=f"agent:{VERIFIER_AGENT}",
    )
    driver.start(
        {
            "commit": commit,
            "path": spec_rel,
            "node": node_dir,
            "auditKind": audit_kind,
            "linkedPaths": list(linked_paths),
        }
    )
    root_unit = f"evidence:{audit_kind}:{spec_rel}@{commit}"
    driver.add_scope(
        _audit_scope_payload(
            unit_id=root_unit,
            subject=spec_rel,
            audit_class="implementation",
            audit_kind=audit_kind,
            partition=spec_rel,
            concern=audit_kind,
            judged_paths=[spec_rel, *linked_paths],
        ),
        unit_label=root_unit,
        idempotency_key=f"scope-root-{audit_kind}-{commit}",
    )
    for rel_path in linked_paths:
        child_unit = f"evidence:{audit_kind}:{rel_path}@{commit}"
        driver.add_scope(
            _audit_scope_payload(
                unit_id=child_unit,
                parent_unit_id=root_unit,
                subject=rel_path,
                audit_class="implementation",
                audit_kind=audit_kind,
                partition=rel_path,
                concern=audit_kind,
                judged_paths=[rel_path],
            ),
            unit_label=child_unit,
            idempotency_key=f"scope-{audit_kind}-{rel_path}-{commit}",
        )
        for idx, finding in enumerate(findings_by_path.get(rel_path, ()), start=1):
            driver.add_finding(
                _audit_finding_payload(finding),
                idempotency_key=f"finding-{audit_kind}-{rel_path}-{idx}-{commit}",
            )
    for idx, finding in enumerate(root_findings, start=1):
        driver.add_finding(
            _audit_finding_payload(finding),
            idempotency_key=f"finding-{audit_kind}-root-{idx}-{commit}",
        )

    terminal = "approved" if driver.findings_count == 0 else "rejected"
    return driver.finish(terminal).to_dict()


def _deterministic_evidence_findings(
    *,
    repo: Path,
    commit: str,
    audit_kind: str,
    rel_path: str,
    child_unit: str,
    runner: CommandRunner,
) -> list[AuditFindingInput]:
    findings: list[AuditFindingInput] = []
    content = _git_show_optional(repo, commit, rel_path, runner=runner)
    if content is None:
        findings.append(
            AuditFindingInput(
                unit_id=child_unit,
                rule="missing-evidence",
                location=rel_path,
                message=f"linked {audit_kind} artifact does not exist at {commit}",
                observed="missing file",
                expected=f"committed {audit_kind} file at {rel_path}",
            )
        )
        return findings
    if audit_kind == "tests" and _PROSE_COUPLED_RE.search(content):
        findings.append(
            AuditFindingInput(
                unit_id=child_unit,
                rule="prose-coupled-test",
                location=rel_path,
                message="test reads spec prose or uses a tautological assertion instead of exercising governed behavior",
                observed="spec prose read or tautological assert in test source",
                expected="behavior-coupled test exercising implementation contract",
            )
        )
    if audit_kind == "eval-evidence" and "threshold" not in content.lower():
        findings.append(
            AuditFindingInput(
                unit_id=child_unit,
                rule="eval-threshold-missing",
                location=rel_path,
                message="eval definition omits an explicit threshold",
                observed="no threshold field in eval definition",
                expected="explicit threshold defining pass criterion",
            )
        )
    return findings


def audit_evidence(
    repo: Path,
    node_or_spec: str,
    *,
    commit: str,
    judgment: Mapping[str, Any] | None = None,
    judgment_file: Path | None = None,
    scratch_dir: Path | None = None,
    runner: CommandRunner = default_runner,
    change_ref: str | None = None,
) -> dict[str, Any]:
    """Audit linked test and eval Evidence of an Implementation-Malleable Node (read-only)."""
    node_dir, spec_rel = _resolve_node_spec_path(node_or_spec)
    spec_text = _git_show(repo, commit, spec_rel, runner=runner)
    frontmatter, _ = _parse_frontmatter(spec_text)
    malleability = frontmatter.get("malleability", "implementation")
    if malleability != "implementation":
        raise VerificationError(
            "malleability_ineligible",
            f"evidence audit applies only to implementation-malleable Nodes; {node_dir} is {malleability!r}",
            detail={"node": node_dir, "malleability": malleability},
        )

    rows = parse_spec_assertions(spec_text)
    test_paths: list[str] = []
    eval_paths: list[str] = []
    for row in rows:
        if not row.link:
            continue
        resolved = (
            f"{node_dir}/{row.link}" if not row.link.startswith("spx/") else row.link
        )
        norm_resolved = Path(resolved).as_posix()
        if row.group_type.startswith("Test.") and norm_resolved not in test_paths:
            test_paths.append(norm_resolved)
        elif row.group_type == "Evaluate" and norm_resolved not in eval_paths:
            eval_paths.append(norm_resolved)

    all_evidence_paths = [*test_paths, *eval_paths]
    if not all_evidence_paths:
        raise VerificationError(
            "empty_evidence_scope",
            f"implementation-malleable Node {node_dir!r} at {commit} links 0 test or eval evidence paths; cannot seal an empty evidence audit",
            detail={"node": node_dir, "path": spec_rel, "commit": commit},
        )

    resolved_judgment = (
        judgment
        if judgment is not None
        else (
            load_review_judgment(judgment_file) if judgment_file is not None else None
        )
    )
    judged_paths, verifier_findings, verdict = _validate_audit_judgment(
        resolved_judgment,
        coverage_field="judgedPaths",
        required_items=all_evidence_paths,
        unread_code="unread_file",
        context_label="audit evidence",
    )

    vf_by_path: dict[str, list[AuditFindingInput]] = {
        rel: [] for rel in all_evidence_paths
    }
    unanchored_vf: list[AuditFindingInput] = []
    for vf in verifier_findings:
        matched_path: str | None = None
        for rel in all_evidence_paths:
            if (
                vf.location == rel
                or vf.location.startswith(f"{rel}:")
                or vf.location.startswith(f"{rel}#")
            ):
                matched_path = rel
                break
        if matched_path is not None:
            vf_by_path[matched_path].append(vf)
        else:
            unanchored_vf.append(vf)

    test_findings_by_path: dict[str, list[AuditFindingInput]] = {}
    eval_findings_by_path: dict[str, list[AuditFindingInput]] = {}
    total_findings = 0

    for rel_path in test_paths:
        child_unit = f"evidence:tests:{rel_path}@{commit}"
        det = _deterministic_evidence_findings(
            repo=repo,
            commit=commit,
            audit_kind="tests",
            rel_path=rel_path,
            child_unit=child_unit,
            runner=runner,
        )
        combined = _combine_audit_findings(
            det, vf_by_path[rel_path], default_unit_id=child_unit
        )
        test_findings_by_path[rel_path] = combined
        total_findings += len(combined)

    for rel_path in eval_paths:
        child_unit = f"evidence:eval-evidence:{rel_path}@{commit}"
        det = _deterministic_evidence_findings(
            repo=repo,
            commit=commit,
            audit_kind="eval-evidence",
            rel_path=rel_path,
            child_unit=child_unit,
            runner=runner,
        )
        combined = _combine_audit_findings(
            det, vf_by_path[rel_path], default_unit_id=child_unit
        )
        eval_findings_by_path[rel_path] = combined
        total_findings += len(combined)

    test_root_findings: list[AuditFindingInput] = []
    eval_root_findings: list[AuditFindingInput] = []
    if unanchored_vf:
        target_kind = "tests" if test_paths else "eval-evidence"
        target_root = f"evidence:{target_kind}:{spec_rel}@{commit}"
        assigned = [
            AuditFindingInput(
                unit_id=target_root,
                rule=vf.rule,
                location=vf.location,
                message=vf.message,
                observed=vf.observed,
                expected=vf.expected,
                severity=vf.severity,
            )
            for vf in unanchored_vf
        ]
        if test_paths:
            test_root_findings = assigned
        else:
            eval_root_findings = assigned
        total_findings += len(assigned)

    _assert_audit_verdict_matches(verdict, total_findings)

    def _run_in(work_dir: Path) -> dict[str, Any]:
        result: dict[str, Any] = {
            "node": node_dir,
            "malleability": malleability,
            "judgedPaths": judged_paths,
            "testRun": None,
            "evalRun": None,
        }
        if test_paths:
            result["testRun"] = _audit_linked_evidence_kind(
                repo=repo,
                node_dir=node_dir,
                spec_rel=spec_rel,
                commit=commit,
                audit_kind="tests",
                linked_paths=test_paths,
                findings_by_path=test_findings_by_path,
                root_findings=test_root_findings,
                scratch_dir=work_dir / "test-run",
                runner=runner,
                change_ref=change_ref,
            )
        if eval_paths:
            result["evalRun"] = _audit_linked_evidence_kind(
                repo=repo,
                node_dir=node_dir,
                spec_rel=spec_rel,
                commit=commit,
                audit_kind="eval-evidence",
                linked_paths=eval_paths,
                findings_by_path=eval_findings_by_path,
                root_findings=eval_root_findings,
                scratch_dir=work_dir / "eval-run",
                runner=runner,
                change_ref=change_ref,
            )
        return result

    if scratch_dir is not None:
        return _run_in(scratch_dir)
    with tempfile.TemporaryDirectory(prefix="pg-audit-evidence-") as tmp:
        return _run_in(Path(tmp))


def _check_decision_record(
    repo: Path,
    record_rel: str,
    commit: str,
    text: str,
    *,
    authority_approved: bool,
    runner: CommandRunner,
) -> list[tuple[str, str, str, str, str]]:
    """Return list of (rule, location, message, observed, expected) for a whole pinned Decision Record."""
    findings: list[tuple[str, str, str, str, str]] = []
    path_obj = Path(record_rel)
    file_match = _DECISION_FILE_RE.match(path_obj.name)
    if file_match is None:
        findings.append(
            (
                "decision-placement",
                record_rel,
                "Decision Record filename must match <NN>-<slug>.adr.md or <NN>-<slug>.pdr.md",
                path_obj.name,
                "<NN>-<slug>.adr.md or <NN>-<slug>.pdr.md",
            )
        )
        return findings

    kind = file_match.group("kind")
    parent_name = path_obj.parent.name
    if not any(parent_name.endswith(s) for s in NODE_SUFFIXES if s != ".product"):
        findings.append(
            (
                "decision-placement",
                record_rel,
                "Decision Record must stand inside an output Node directory, never at product root",
                str(path_obj.parent.as_posix()),
                "an indexed output Node directory",
            )
        )

    if not authority_approved:
        findings.append(
            (
                "decision-authority",
                record_rel,
                f"recorder lacks required authority for {kind.upper()}",
                "authority_approved=false",
                "Operator authority (or delegated ADR authority)",
            )
        )

    lines = text.splitlines()
    has_governs = any(line.startswith("GOVERNS ") for line in lines)
    has_can_rely = any(line.startswith("CAN RELY ON ") for line in lines)
    has_constrains = any(line.startswith("CONSTRAINS ") for line in lines)
    has_to = any(line.startswith("TO ") for line in lines)
    has_so_that = any(line.startswith("SO THAT ") for line in lines)

    if kind == "pdr":
        if has_constrains or has_to:
            findings.append(
                (
                    "type-content-fit",
                    record_rel,
                    "PDR carries ADR CONSTRAINS/TO form instead of product guarantee form",
                    "CONSTRAINS/TO in .pdr.md",
                    "GOVERNS / SO THAT / CAN RELY ON",
                )
            )
        if not (has_governs and has_so_that and has_can_rely):
            findings.append(
                (
                    "opening-form",
                    record_rel,
                    "PDR opening must hold GOVERNS, SO THAT, and CAN RELY ON lines",
                    "incomplete PDR opening",
                    "GOVERNS, SO THAT, and CAN RELY ON",
                )
            )
    else:
        if has_governs or has_can_rely:
            findings.append(
                (
                    "type-content-fit",
                    record_rel,
                    "ADR carries PDR GOVERNS/CAN RELY ON form instead of architecture constraint form",
                    "GOVERNS/CAN RELY ON in .adr.md",
                    "CONSTRAINS / TO / SO THAT",
                )
            )
        if not (has_constrains and has_to and has_so_that):
            findings.append(
                (
                    "opening-form",
                    record_rel,
                    "ADR opening must hold CONSTRAINS, TO, and SO THAT lines",
                    "incomplete ADR opening",
                    "CONSTRAINS, TO, and SO THAT",
                )
            )

    if _TEMPORAL_VOICE_RE.search(text):
        findings.append(
            (
                "atemporal-voice",
                record_rel,
                "Decision Record narrates history or temporary state instead of atemporal present tense",
                "temporal phrase detected",
                "atemporal present-tense rules only",
            )
        )

    if "## Verification" not in text:
        findings.append(
            (
                "rule-form",
                record_rel,
                "Decision Record lacks a ## Verification section",
                "missing ## Verification",
                "## Verification with typed rule groups",
            )
        )

    if _INLINE_TAG_RE.search(text):
        findings.append(
            (
                "rule-form",
                record_rel,
                "Decision Record carries an inline verification tag",
                "inline tag detected",
                "untagged slugged rules under typed headings",
            )
        )

    if _BARE_DECISION_RE.search(text):
        findings.append(
            (
                "rule-form",
                record_rel,
                "Decision Record cites a bare decision filename instead of a tree-absolute link",
                "bare decision filename",
                "tree-absolute Markdown link",
            )
        )

    for link_match in _MARKDOWN_LINK_RE.finditer(text):
        raw_target = link_match.group("target")
        if raw_target.startswith(("http://", "https://", "#")):
            continue
        target_path = raw_target.split("#", 1)[0]
        if (
            target_path
            and _git_show_optional(repo, commit, target_path, runner=runner) is None
        ):
            findings.append(
                (
                    "ancestor-consistency",
                    record_rel,
                    f"Decision Record links missing target {target_path!r} at commit {commit}",
                    f"missing link target {target_path}",
                    "resolvable committed target",
                )
            )

    cur_index = tuple(int(p) for p in file_match.group("index").split("."))
    try:
        tree_files = git_run(
            [
                "ls-tree",
                "-r",
                "--name-only",
                commit,
                "--",
                str(path_obj.parent.as_posix()),
            ],
            repo=repo,
            runner=runner,
        ).splitlines()
    except RuntimeCommandError:
        tree_files = []

    ancestor_nevers: list[tuple[str, str]] = []
    for candidate in tree_files:
        cand_path = Path(candidate.strip())
        if cand_path.parent != path_obj.parent or cand_path.name == path_obj.name:
            continue
        c_match = _DECISION_FILE_RE.match(cand_path.name)
        if c_match is None:
            continue
        cand_index = tuple(int(p) for p in c_match.group("index").split("."))
        if cand_index >= cur_index:
            continue
        anc_text = (
            _git_show_optional(repo, commit, candidate.strip(), runner=runner) or ""
        )
        for line in anc_text.splitlines():
            r_match = _ROW_RE.match(line)
            if r_match and r_match.group("text").startswith("NEVER:"):
                slug = r_match.group("lslug") or r_match.group("pslug") or ""
                ancestor_nevers.append((candidate.strip(), slug))

    for anc_file, anc_slug in ancestor_nevers:
        if anc_slug and f"overrides {anc_slug}" in text.lower():
            findings.append(
                (
                    "ancestor-consistency",
                    record_rel,
                    f"Decision Record contradicts ancestor rule {anc_file}#{anc_slug}",
                    f"overrides {anc_slug}",
                    "consistent with all lower-Index ancestor Decision Records",
                )
            )

    return findings


def audit_decision(
    repo: Path,
    record_rel: str,
    *,
    commit: str,
    judgment: Mapping[str, Any] | None = None,
    judgment_file: Path | None = None,
    scratch_dir: Path | None = None,
    authority_approved: bool | None = None,
    runner: CommandRunner = default_runner,
    change_ref: str | None = None,
) -> dict[str, Any]:
    """Audit one whole pinned record and seal one verification run."""
    norm_record = Path(record_rel).as_posix()
    text = _git_show(repo, commit, norm_record, runner=runner)
    kind = "pdr" if norm_record.endswith(".pdr.md") else "adr"

    resolved_judgment = (
        judgment
        if judgment is not None
        else (
            load_review_judgment(judgment_file) if judgment_file is not None else None
        )
    )
    judged_paths, verifier_findings, verdict = _validate_audit_judgment(
        resolved_judgment,
        coverage_field="judgedPaths",
        required_items=[norm_record],
        unread_code="unread_file",
        context_label="audit decision",
    )

    if authority_approved is not None:
        effective_authority = authority_approved
    elif isinstance(resolved_judgment, Mapping) and isinstance(
        resolved_judgment.get("authorityApproved"), bool
    ):
        effective_authority = resolved_judgment["authorityApproved"]
    else:
        effective_authority = True

    root_unit = f"decision:{norm_record}@{commit}"
    raw_findings = _check_decision_record(
        repo,
        norm_record,
        commit,
        text,
        authority_approved=effective_authority,
        runner=runner,
    )
    det_findings = [
        AuditFindingInput(
            unit_id=root_unit,
            rule=rule,
            location=loc,
            message=msg,
            observed=obs,
            expected=exp,
        )
        for rule, loc, msg, obs, exp in raw_findings
    ]
    combined_findings = _combine_audit_findings(
        det_findings, verifier_findings, default_unit_id=root_unit
    )
    _assert_audit_verdict_matches(verdict, len(combined_findings))

    def _run_in(work_dir: Path) -> dict[str, Any]:
        driver = VerificationRunDriver(
            repo=repo,
            verification_type="audit",
            scope_type="file",
            scope=norm_record,
            scratch_dir=work_dir,
            runner=runner,
            change_ref=change_ref,
            verifier_id=f"agent:{VERIFIER_AGENT}",
        )
        driver.start(
            {
                "commit": commit,
                "path": norm_record,
                "auditKind": kind,
                "wholeRecordPin": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            }
        )
        driver.add_scope(
            _audit_scope_payload(
                unit_id=root_unit,
                subject=norm_record,
                audit_class="spec",
                audit_kind=kind,
                partition=norm_record,
                concern="whole-record-decision-audit",
                judged_paths=[norm_record],
            ),
            unit_label=root_unit,
            idempotency_key=f"scope-decision-{commit}",
        )
        for idx, finding in enumerate(combined_findings, start=1):
            driver.add_finding(
                _audit_finding_payload(finding),
                idempotency_key=f"finding-decision-{idx}-{commit}",
            )
        sealed = driver.finish(verdict)
        return {
            **sealed.to_dict(),
            "judgedPaths": judged_paths,
        }

    if scratch_dir is not None:
        return _run_in(scratch_dir)
    with tempfile.TemporaryDirectory(prefix="pg-audit-decision-") as tmp:
        return _run_in(Path(tmp))


def _parse_scope_range(scope: str) -> tuple[str, str]:
    if ".." not in scope:
        raise VerificationError(
            "invalid_scope",
            f"changeset scope must be <base>..<head>, got {scope!r}",
        )
    base_ref, head_ref = scope.split("..", 1)
    if not base_ref.strip() or not head_ref.strip():
        raise VerificationError(
            "invalid_scope",
            f"changeset scope must name both base and head: {scope!r}",
        )
    return base_ref.strip(), head_ref.strip()


def _owning_node_dir(rel_path: str) -> str | None:
    parts = Path(rel_path).parts
    if not parts or parts[0] != "spx":
        return None
    last_node = 0
    for idx in range(1, len(parts)):
        if any(parts[idx].endswith(s) for s in NODE_SUFFIXES):
            last_node = idx
        else:
            break
    if last_node == 0:
        return None
    return "/".join(parts[: last_node + 1])


def load_review_judgment(judgment_file: Path) -> dict[str, Any]:
    """Read and parse a JSON review judgment payload from disk."""
    try:
        raw_text = judgment_file.read_text(encoding="utf-8")
    except OSError as exc:
        raise VerificationError(
            "invalid_judgment",
            f"cannot read judgment file {judgment_file}: {exc}",
            detail={"judgmentFile": str(judgment_file)},
        ) from exc
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise VerificationError(
            "invalid_judgment",
            f"judgment file {judgment_file} does not hold valid JSON: {exc}",
            detail={"judgmentFile": str(judgment_file)},
        ) from exc
    if not isinstance(parsed, dict):
        raise VerificationError(
            "invalid_judgment",
            f"judgment file {judgment_file} must hold a JSON object",
            detail={"judgmentFile": str(judgment_file)},
        )
    return parsed


def validate_review_judgment(
    judgment: Mapping[str, Any] | None,
    *,
    changed_files: Sequence[str],
) -> tuple[list[str], list[ReviewFindingInput], str]:
    """Validate Verifier judgment payload completeness, finding schemas, and verdict consistency."""
    if judgment is None:
        raise VerificationError(
            "missing_judgment",
            "review run requires --judgment-file holding the reviewing Verifier's judgedFiles, findings, and verdict",
        )
    if not isinstance(judgment, Mapping):
        raise VerificationError(
            "invalid_judgment",
            "review judgment payload must be a JSON object",
        )

    raw_judged = judgment.get("judgedFiles")
    if not isinstance(raw_judged, list):
        raise VerificationError(
            "invalid_judgment",
            "judgment payload field 'judgedFiles' must be a list of file paths",
        )
    judged_files: list[str] = []
    for item in raw_judged:
        if not isinstance(item, str) or not item.strip():
            raise VerificationError(
                "invalid_judgment",
                "each entry in 'judgedFiles' must be a non-empty string",
            )
        judged_files.append(Path(item.strip()).as_posix())

    raw_findings = judgment.get("findings")
    if not isinstance(raw_findings, list):
        raise VerificationError(
            "invalid_judgment",
            "judgment payload field 'findings' must be a list",
        )

    parsed_findings: list[ReviewFindingInput] = []
    for idx, raw_item in enumerate(raw_findings):
        if not isinstance(raw_item, Mapping):
            raise VerificationError(
                "invalid_judgment",
                f"finding at index {idx} must be a JSON object",
            )
        disposition = raw_item.get("disposition")
        if (
            not isinstance(disposition, str)
            or disposition not in VALID_REVIEW_DISPOSITIONS
        ):
            raise VerificationError(
                "invalid_judgment",
                f"finding at index {idx} has invalid disposition {disposition!r}; "
                f"expected one of {sorted(VALID_REVIEW_DISPOSITIONS)}",
            )
        summary = raw_item.get("summary")
        if not isinstance(summary, str) or not summary.strip():
            raise VerificationError(
                "invalid_judgment",
                f"finding at index {idx} requires a non-empty string 'summary'",
            )
        body = raw_item.get("body")
        if not isinstance(body, str) or not body.strip():
            raise VerificationError(
                "invalid_judgment",
                f"finding at index {idx} requires a non-empty string 'body'",
            )

        raw_path = raw_item.get("path")
        path_val: str | None = None
        if raw_path is not None:
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise VerificationError(
                    "invalid_judgment",
                    f"finding at index {idx} field 'path' must be a non-empty string when present",
                )
            path_val = Path(raw_path.strip()).as_posix()

        raw_issues_entry = raw_item.get("issuesEntry")
        if raw_issues_entry is None and "issues_entry" in raw_item:
            raw_issues_entry = raw_item.get("issues_entry")
        issues_entry_val: dict[str, str] | None = None
        if raw_issues_entry is not None:
            if not isinstance(raw_issues_entry, Mapping):
                raise VerificationError(
                    "invalid_judgment",
                    f"finding at index {idx} field 'issuesEntry' must be an object",
                )
            ie_path = raw_issues_entry.get("path")
            ie_heading = raw_issues_entry.get("heading")
            if (
                not isinstance(ie_path, str)
                or not ie_path.strip()
                or not isinstance(ie_heading, str)
                or not ie_heading.strip()
            ):
                raise VerificationError(
                    "invalid_judgment",
                    f"finding at index {idx} 'issuesEntry' requires non-empty 'path' and 'heading'",
                )
            issues_entry_val = {
                "path": ie_path.strip(),
                "heading": ie_heading.strip(),
            }
        elif disposition in {"FILED", "STALE"}:
            raise VerificationError(
                "invalid_judgment",
                f"finding at index {idx} with disposition {disposition!r} requires 'issuesEntry'",
            )

        raw_base_ev = raw_item.get("baseRefEvidence")
        if raw_base_ev is None and "base_ref_evidence" in raw_item:
            raw_base_ev = raw_item.get("base_ref_evidence")
        base_ev_val: str | None = None
        if raw_base_ev is not None:
            if not isinstance(raw_base_ev, str) or not raw_base_ev.strip():
                raise VerificationError(
                    "invalid_judgment",
                    f"finding at index {idx} field 'baseRefEvidence' must be a non-empty string",
                )
            base_ev_val = raw_base_ev.strip()
        elif disposition == "FILED":
            raise VerificationError(
                "invalid_judgment",
                f"finding at index {idx} with disposition 'FILED' requires 'baseRefEvidence'",
            )

        raw_line = raw_item.get("line")
        line_val: int | None = None
        if raw_line is not None:
            if (
                isinstance(raw_line, bool)
                or not isinstance(raw_line, int)
                or raw_line < 1
            ):
                raise VerificationError(
                    "invalid_judgment",
                    f"finding at index {idx} field 'line' must be a positive integer",
                )
            line_val = raw_line

        raw_pos = raw_item.get("position")
        pos_val: int | None = None
        if raw_pos is not None:
            if isinstance(raw_pos, bool) or not isinstance(raw_pos, int) or raw_pos < 1:
                raise VerificationError(
                    "invalid_judgment",
                    f"finding at index {idx} field 'position' must be a positive integer",
                )
            pos_val = raw_pos

        raw_side = raw_item.get("side")
        side_val: str | None = None
        if raw_side is not None:
            if raw_side not in {"LEFT", "RIGHT"}:
                raise VerificationError(
                    "invalid_judgment",
                    f"finding at index {idx} field 'side' must be 'LEFT' or 'RIGHT'",
                )
            side_val = raw_side

        raw_hunk = raw_item.get("diffHunk")
        if raw_hunk is None and "diff_hunk" in raw_item:
            raw_hunk = raw_item.get("diff_hunk")
        hunk_val: str | None = None
        if raw_hunk is not None:
            if not isinstance(raw_hunk, str) or not raw_hunk.strip():
                raise VerificationError(
                    "invalid_judgment",
                    f"finding at index {idx} field 'diffHunk' must be a non-empty string",
                )
            hunk_val = raw_hunk

        parsed_findings.append(
            ReviewFindingInput(
                disposition=disposition,
                summary=summary.strip(),
                body=body.strip(),
                path=path_val,
                issues_entry=issues_entry_val,
                base_ref_evidence=base_ev_val,
                line=line_val,
                position=pos_val,
                side=side_val,
                diff_hunk=hunk_val,
            )
        )

    raw_verdict = judgment.get("verdict")
    if not isinstance(raw_verdict, str) or raw_verdict not in VALID_REVIEW_VERDICTS:
        raise VerificationError(
            "invalid_judgment",
            f"judgment payload field 'verdict' must be 'approved' or 'rejected', got {raw_verdict!r}",
        )

    judged_set = set(judged_files)
    missing_files = [
        Path(rel).as_posix()
        for rel in changed_files
        if Path(rel).as_posix() not in judged_set
    ]
    if missing_files:
        raise VerificationError(
            "unread_file",
            f"cannot seal review while changed file(s) remain missing from judgedFiles: {', '.join(missing_files)}",
            detail={"unread": missing_files},
        )

    blocking_count = sum(1 for f in parsed_findings if f.disposition == "BLOCKING")
    expected_verdict = "rejected" if blocking_count >= 1 else "approved"
    if raw_verdict != expected_verdict:
        raise VerificationError(
            "verdict_mismatch",
            f"judgment verdict {raw_verdict!r} mismatches blocking finding count ({blocking_count}); expected {expected_verdict!r}",
            detail={
                "verdict": raw_verdict,
                "blockingFindings": blocking_count,
                "expectedVerdict": expected_verdict,
            },
        )

    return judged_files, parsed_findings, raw_verdict


def _build_review_finding_payload(
    item: ReviewFindingInput,
    *,
    head_sha: str,
    default_side: str = "RIGHT",
) -> dict[str, Any]:
    finding_obj: dict[str, Any] = {
        "disposition": item.disposition,
        "summary": item.summary,
    }
    if item.issues_entry is not None:
        finding_obj["issuesEntry"] = dict(item.issues_entry)
    if item.base_ref_evidence is not None:
        finding_obj["baseRefEvidence"] = item.base_ref_evidence

    payload: dict[str, Any] = {
        "originalCommit": head_sha,
        "body": item.body,
        "finding": finding_obj,
    }
    if item.path is not None:
        payload["path"] = item.path
        payload["side"] = item.side or default_side
        payload["diffHunk"] = item.diff_hunk or "@@ -1,1 +1,1 @@"
        if item.position is not None:
            payload["position"] = item.position
        else:
            payload["line"] = item.line or 1
    return payload


def review_run(
    repo: Path,
    scope: str,
    *,
    fetched_base_ref: str | None = None,
    judgment: Mapping[str, Any] | None = None,
    judgment_file: Path | None = None,
    scratch_dir: Path | None = None,
    runner: CommandRunner = default_runner,
    change_ref: str | None = None,
) -> dict[str, Any]:
    """Review a committed changeset and seal the Verifier session's own judgment and findings."""
    base_ref, head_ref = _parse_scope_range(scope)
    try:
        base_sha = git_run(["rev-parse", base_ref], repo=repo, runner=runner).strip()
        head_sha = git_run(["rev-parse", head_ref], repo=repo, runner=runner).strip()
    except RuntimeCommandError as exc:
        raise VerificationError("invalid_scope", str(exc)) from exc

    if fetched_base_ref is not None:
        check_proc = runner(
            ["git", "merge-base", "--is-ancestor", fetched_base_ref, head_sha],
            cwd=repo,
            check=False,
        )
        if check_proc.returncode != 0:
            raise VerificationError(
                "stale-base",
                f"head {head_sha} is behind fetched base {fetched_base_ref!r}",
                detail={
                    "base": base_sha,
                    "head": head_sha,
                    "fetchedBase": fetched_base_ref,
                },
            )

    diff_out = git_run(
        ["diff", "--name-status", f"{base_sha}..{head_sha}"],
        repo=repo,
        runner=runner,
    )
    changed_entries: list[tuple[str, str]] = []
    for line in diff_out.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        status_code = parts[0][0]
        rel = Path(parts[-1].strip()).as_posix()
        changed_entries.append((status_code, rel))

    resolved_judgment = (
        judgment
        if judgment is not None
        else (
            load_review_judgment(judgment_file) if judgment_file is not None else None
        )
    )
    judged_files, parsed_findings, verdict = validate_review_judgment(
        resolved_judgment,
        changed_files=[rel for _, rel in changed_entries],
    )

    changed_path_set = {rel for _, rel in changed_entries}
    anchored_by_path: dict[str, list[ReviewFindingInput]] = {}
    unanchored_findings: list[ReviewFindingInput] = []
    for item in parsed_findings:
        if item.path is not None and item.path in changed_path_set:
            anchored_by_path.setdefault(item.path, []).append(item)
        else:
            unanchored_findings.append(item)

    canonical_scope = f"{base_sha}..{head_sha}"

    def _run_in(work_dir: Path) -> dict[str, Any]:
        driver = VerificationRunDriver(
            repo=repo,
            verification_type="review",
            scope_type="changeset",
            scope=canonical_scope,
            scratch_dir=work_dir,
            runner=runner,
            change_ref=change_ref,
            verifier_id=f"agent:{VERIFIER_AGENT}",
        )
        driver.start(
            {
                "base": base_sha,
                "head": head_sha,
                "changedFiles": [rel for _, rel in changed_entries],
            }
        )

        read_files: list[str] = []
        blocking_count = 0
        filed_count = 0

        for idx, (status_code, rel) in enumerate(changed_entries, start=1):
            is_deleted = status_code == "D"
            if not is_deleted:
                _git_object_exists(repo, head_sha, rel, runner=runner)
                read_files.append(rel)

            file_findings = anchored_by_path.get(rel, [])
            scope_payload: dict[str, Any] = {
                "path": rel,
                "commit": base_sha if is_deleted else head_sha,
                "side": "LEFT" if is_deleted else "RIGHT",
                "coverageState": "finding" if file_findings else "clean",
            }
            if is_deleted:
                scope_payload["judgedDeletions"] = [rel]
            else:
                scope_payload["judgedPaths"] = [rel]
            driver.add_scope(
                scope_payload,
                unit_label=rel,
                idempotency_key=f"review-scope-{idx}-{head_sha}",
            )

            default_side = "LEFT" if is_deleted else "RIGHT"
            for f_idx, item in enumerate(file_findings, start=1):
                driver.add_finding(
                    _build_review_finding_payload(
                        item, head_sha=head_sha, default_side=default_side
                    ),
                    idempotency_key=f"review-finding-{idx}-{f_idx}-{head_sha}",
                )
                if item.disposition == "BLOCKING":
                    blocking_count += 1
                elif item.disposition == "FILED":
                    filed_count += 1

        for u_idx, item in enumerate(unanchored_findings, start=1):
            driver.add_finding(
                _build_review_finding_payload(item, head_sha=head_sha),
                idempotency_key=f"review-unanchored-{u_idx}-{head_sha}",
            )
            if item.disposition == "BLOCKING":
                blocking_count += 1
            elif item.disposition == "FILED":
                filed_count += 1

        sealed = driver.finish(verdict)
        return {
            **sealed.to_dict(),
            "readFiles": read_files,
            "judgedFiles": judged_files,
            "blockingFindings": blocking_count,
            "filedStandingDefects": filed_count,
        }

    if scratch_dir is not None:
        return _run_in(scratch_dir)
    with tempfile.TemporaryDirectory(prefix="pg-review-run-") as tmp:
        return _run_in(Path(tmp))


def _is_generated_candidate(rel_path: str) -> bool:
    return any(marker in rel_path for marker in GENERATED_PATH_MARKERS)


def _cluster_key_for_path(rel_path: str) -> tuple[tuple[int, ...], str]:
    parts = Path(rel_path).parts
    if len(parts) >= 2 and parts[0] == "spx":
        m = _NODE_SEG_RE.match(parts[1])
        if m:
            idx = tuple(int(p) for p in m.group("index").split("."))
            return (idx, f"spx/{parts[1]}")
    if len(parts) >= 3 and parts[0] == "src" and parts[1] == "plugins":
        return ((900,), f"src/plugins/{parts[2]}")
    return ((999,), parts[0] if parts else rel_path)


def review_coherence(
    repo: Path,
    scope: str,
    *,
    declared_generators: Mapping[str, str] | None = None,
    verification_evidence_complete: bool = True,
    runner: CommandRunner = default_runner,
) -> dict[str, Any]:
    """Judge whether a committed changeset is one coherent review unit, needs splitting, or is unknown."""
    base_ref, head_ref = _parse_scope_range(scope)
    base_sha = git_run(["rev-parse", base_ref], repo=repo, runner=runner).strip()
    head_sha = git_run(["rev-parse", head_ref], repo=repo, runner=runner).strip()
    diff_out = git_run(
        ["diff", "--name-only", f"{base_sha}..{head_sha}"],
        repo=repo,
        runner=runner,
    )
    changed_paths = [line.strip() for line in diff_out.splitlines() if line.strip()]
    generators = dict(declared_generators or {})

    unattributed_generated: list[str] = []
    clusters: dict[str, tuple[tuple[int, ...], list[str]]] = {}

    for rel in changed_paths:
        if rel in generators:
            source_path = generators[rel]
            sort_key, cluster_name = _cluster_key_for_path(source_path)
            entry = clusters.setdefault(cluster_name, (sort_key, []))
            entry[1].append(rel)
            continue
        if _is_generated_candidate(rel):
            unattributed_generated.append(rel)
            continue
        sort_key, cluster_name = _cluster_key_for_path(rel)
        entry = clusters.setdefault(cluster_name, (sort_key, []))
        entry[1].append(rel)

    if unattributed_generated or not verification_evidence_complete:
        reasons: list[str] = []
        if unattributed_generated:
            reasons.append(
                f"unattributed generated artifacts without declared build source: {unattributed_generated}"
            )
        if not verification_evidence_complete:
            reasons.append("required verification evidence is missing or incomplete")
        return {
            "verdict": "UNKNOWN",
            "scope": f"{base_sha}..{head_sha}",
            "reasons": reasons,
            "unattributedGenerated": unattributed_generated,
        }

    ordered_clusters = sorted(
        clusters.items(),
        key=lambda item: (item[1][0], item[0]),
    )
    if len(ordered_clusters) <= 1:
        return {
            "verdict": "APPROVED",
            "scope": f"{base_sha}..{head_sha}",
            "clusters": [
                {"cluster": name, "files": sorted(files)}
                for name, (_, files) in ordered_clusters
            ],
        }

    return {
        "verdict": "REJECTED",
        "scope": f"{base_sha}..{head_sha}",
        "splitSequence": [
            {"order": idx, "cluster": name, "files": sorted(files)}
            for idx, (name, (_, files)) in enumerate(ordered_clusters, start=1)
        ],
    }


def _close_audit_child_kind(rel_path: str) -> tuple[str, str]:
    name = Path(rel_path).name
    if name.endswith(".adr.md"):
        return "spec", "adr"
    if name.endswith(".pdr.md"):
        return "spec", "pdr"
    if name.endswith(".spec.md"):
        return "spec", "spec"
    return "coordination", "change"


def audit_close(
    repo: Path,
    *,
    change_number: int,
    base_commit: str,
    audited_sha: str,
    commit: str,
    truth_branch: str | None = None,
    audited_ref: str | None = None,
    mechanical_repairs: Sequence[Mapping[str, str]] = (),
    scratch_dir: Path | None = None,
    runner: CommandRunner = default_runner,
    change_ref: str | None = None,
) -> dict[str, Any]:
    """Read every declared file at close, verify audited bindings, and seal one Audit run."""
    apply_mod = _load_sibling("apply")
    try:
        base_sha = git_run(
            ["rev-parse", f"{base_commit}^{{commit}}"], repo=repo, runner=runner
        ).strip()
        commit_sha = git_run(
            ["rev-parse", f"{commit}^{{commit}}"], repo=repo, runner=runner
        ).strip()
    except RuntimeCommandError as exc:
        raise VerificationError("invalid_commit", str(exc)) from exc

    resolved_truth = (
        truth_branch.strip()
        if truth_branch and truth_branch.strip()
        else f"change/{change_number}"
    )
    resolved_audited_ref = (
        audited_ref.strip()
        if audited_ref and audited_ref.strip()
        else apply_mod._latest_binding_ref(
            repo, change_number, "audited", runner=runner
        )
    )
    logged_sha, binding_err = apply_mod._verify_audited_binding(
        repo,
        change_number=change_number,
        audited_sha=audited_sha,
        truth_branch=resolved_truth,
        audited_ref=resolved_audited_ref,
        runner=runner,
    )

    declared_files: tuple[str, ...] = ()
    if logged_sha is not None:
        _, _, _, _, all_declared = apply_mod._parse_name_status(
            repo, f"{base_sha}..{logged_sha}", runner=runner
        )
        declared_files = tuple(sorted(all_declared))

    repair_objects = tuple(
        apply_mod.RepairFinding(
            path=str(item["path"]),
            kind=str(item["kind"]),
            old_text=str(item["old_text"]),
            new_text=str(item["new_text"]),
            summary=str(item.get("summary", "")),
        )
        for item in mechanical_repairs
    )
    repairs_by_path: dict[str, list[Any]] = {}
    for rep in repair_objects:
        norm = Path(rep.path).as_posix()
        repairs_by_path.setdefault(norm, []).append(rep)

    canonical_scope = f"{base_sha}..{commit_sha}"

    def _run_in(work_dir: Path) -> dict[str, Any]:
        driver = VerificationRunDriver(
            repo=repo,
            verification_type="audit",
            scope_type="changeset",
            scope=canonical_scope,
            scratch_dir=work_dir,
            runner=runner,
            change_ref=change_ref,
            verifier_id=f"agent:{VERIFIER_AGENT}",
        )
        driver.start(
            {
                "changeNumber": change_number,
                "base": base_sha,
                "commit": commit_sha,
                "auditedSha": audited_sha,
                "truthBranch": resolved_truth,
                "auditedRef": resolved_audited_ref,
                "declaredFiles": list(declared_files),
                "auditKind": "change",
            }
        )
        root_unit = f"close:change/{change_number}@{commit_sha}"
        driver.add_scope(
            _audit_scope_payload(
                unit_id=root_unit,
                subject=resolved_truth,
                audit_class="coordination",
                audit_kind="change",
                partition=resolved_truth,
                concern="close-audit",
                judged_paths=list(declared_files) if declared_files else None,
            ),
            unit_label=root_unit,
            idempotency_key=f"close-root-{change_number}-{commit_sha}",
        )

        read_files: list[str] = []

        if binding_err is not None or logged_sha is None:
            driver.add_finding(
                _audit_finding_payload(
                    AuditFindingInput(
                        unit_id=root_unit,
                        rule="binding_sha_mismatch",
                        location=resolved_audited_ref,
                        message=binding_err or "audited binding check failed",
                        observed=binding_err or "binding mismatch",
                        expected=(
                            f"{resolved_audited_ref} and {resolved_truth} match logged {audited_sha}"
                        ),
                        severity="blocking",
                    )
                ),
                idempotency_key=f"close-binding-mismatch-{change_number}-{commit_sha}",
            )
            sealed = driver.finish("rejected")
            return {
                **sealed.to_dict(),
                "changeNumber": change_number,
                "auditedSha": audited_sha,
                "truthBranch": resolved_truth,
                "auditedRef": resolved_audited_ref,
                "declaredFiles": list(declared_files),
                "readFiles": read_files,
            }

        sync_base_sha = apply_mod._resolve_sync_base_sha(
            repo,
            target_sha=commit_sha,
            base_sha=base_sha,
            base_branch_ref=None,
            runner=runner,
        )

        for idx, rel_path in enumerate(declared_files, start=1):
            audited_text = _git_show_optional(repo, logged_sha, rel_path, runner=runner)
            target_text = _git_show_optional(repo, commit_sha, rel_path, runner=runner)
            if target_text is not None:
                read_files.append(rel_path)

            child_class, child_kind = _close_audit_child_kind(rel_path)
            child_unit = f"close-file:{rel_path}@{commit_sha}"
            driver.add_scope(
                _audit_scope_payload(
                    unit_id=child_unit,
                    parent_unit_id=root_unit,
                    subject=rel_path,
                    audit_class=child_class,
                    audit_kind=child_kind,
                    partition=rel_path,
                    concern="declared-file",
                    judged_paths=[rel_path] if target_text is not None else None,
                ),
                unit_label=child_unit,
                idempotency_key=f"close-file-{idx}-{commit_sha}",
            )

            if apply_mod._DECISION_RECORD_RE.search(rel_path) is not None:
                if audited_text == target_text:
                    continue
                driver.add_finding(
                    _audit_finding_payload(
                        AuditFindingInput(
                            unit_id=child_unit,
                            rule="decision_record_modified",
                            location=rel_path,
                            message=(
                                f"declared Decision Record {rel_path!r} differs from audited head {logged_sha}"
                            ),
                            observed=f"Decision Record {rel_path!r} modified at {commit_sha}",
                            expected=f"Decision Record {rel_path!r} byte-identical to audited head {logged_sha}",
                            severity="blocking",
                        )
                    ),
                    idempotency_key=f"close-finding-{idx}-{commit_sha}",
                )
                continue

            if audited_text == target_text and sync_base_sha is None:
                continue

            baseline_text, merge_conflict = apply_mod._resolve_merged_declared_baseline(
                repo,
                base_sha=base_sha,
                sync_base_sha=sync_base_sha,
                rel_path=rel_path,
                audited_text=audited_text,
                runner=runner,
            )
            if merge_conflict:
                driver.add_finding(
                    _audit_finding_payload(
                        AuditFindingInput(
                            unit_id=child_unit,
                            rule="declared_file_modified",
                            location=rel_path,
                            message=(
                                f"3-way merge conflict on declared file {rel_path!r} between audited head {logged_sha} and {sync_base_sha}"
                            ),
                            observed=f"merge conflict at {commit_sha}",
                            expected=f"clean 3-way merge or byte-identical to audited head {logged_sha}",
                            severity="blocking",
                        )
                    ),
                    idempotency_key=f"close-finding-{idx}-{commit_sha}",
                )
                continue

            if baseline_text is None and target_text is None:
                continue
            if baseline_text is None or target_text is None:
                driver.add_finding(
                    _audit_finding_payload(
                        AuditFindingInput(
                            unit_id=child_unit,
                            rule="declared_file_modified",
                            location=rel_path,
                            message=(
                                f"declared file {rel_path!r} presence differs between audited head {logged_sha} and {commit_sha}"
                            ),
                            observed="present" if target_text is not None else "absent",
                            expected="present"
                            if baseline_text is not None
                            else "absent",
                            severity="blocking",
                        )
                    ),
                    idempotency_key=f"close-finding-{idx}-{commit_sha}",
                )
                continue

            repaired_text = baseline_text
            for rep in repairs_by_path.get(rel_path, ()):
                if (
                    rep.kind in apply_mod.MECHANICAL_REPAIR_KINDS
                    and rep.old_text in repaired_text
                ):
                    repaired_text = repaired_text.replace(rep.old_text, rep.new_text, 1)

            if repaired_text == target_text:
                continue
            if rel_path.endswith(".spec.md") and apply_mod._is_slug_link_only_text_diff(
                repaired_text, target_text
            ):
                continue

            driver.add_finding(
                _audit_finding_payload(
                    AuditFindingInput(
                        unit_id=child_unit,
                        rule="declared_file_modified",
                        location=rel_path,
                        message=(
                            f"declared file {rel_path!r} differs from audited head {logged_sha} "
                            "beyond slug links and recorded Mechanical Repairs"
                        ),
                        observed=f"unauthorized diff in {rel_path!r} at {commit_sha}",
                        expected=f"only slug links and recorded Mechanical Repairs against {logged_sha}",
                        severity="blocking",
                    )
                ),
                idempotency_key=f"close-finding-{idx}-{commit_sha}",
            )

        terminal = "approved" if driver.findings_count == 0 else "rejected"
        sealed = driver.finish(terminal)
        return {
            **sealed.to_dict(),
            "changeNumber": change_number,
            "auditedSha": logged_sha,
            "truthBranch": resolved_truth,
            "auditedRef": resolved_audited_ref,
            "declaredFiles": list(declared_files),
            "readFiles": read_files,
        }

    if scratch_dir is not None:
        return _run_in(scratch_dir)
    with tempfile.TemporaryDirectory(prefix="pg-audit-close-") as tmp:
        return _run_in(Path(tmp))


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: CommandRunner = default_runner,
) -> int:
    """Command-line entry point for Verifier launch dispatch, Audit, and Review moves."""
    parser = argparse.ArgumentParser(
        prog="verify.py",
        description="Dispatch isolated Verifier sessions and run sealed Audit and Review workflows.",
    )
    sub = parser.add_subparsers(dest="group", required=True)

    disp = sub.add_parser(
        "dispatch", help="Assemble an isolated Verifier launch prompt."
    )
    disp.add_argument("move", choices=("audit", "review", "close"))
    disp.add_argument("target")
    disp.add_argument("--commit", required=True)
    disp.add_argument("--repo", type=Path, default=None)
    disp.add_argument("--query", default=None)
    disp.add_argument("--query-output-file", type=Path, default=None)
    disp.add_argument("--verifier-session", default=None)
    disp.add_argument("--author-session", default=None)
    disp.add_argument("--format", choices=("text", "json"), default="text")

    aud = sub.add_parser("audit", help="Run read-only Audit workflows.")
    aud_sub = aud.add_subparsers(dest="verb", required=True)
    for verb in ("assertions", "evidence", "decision"):
        p = aud_sub.add_parser(verb)
        p.add_argument("target")
        p.add_argument("--repo", type=Path, required=True)
        p.add_argument("--commit", required=True)
        p.add_argument("--judgment-file", type=Path, default=None)
        p.add_argument("--scratch-dir", type=Path, default=None)
        p.add_argument("--change", default=None)

    p_close = aud_sub.add_parser(
        "close",
        help="Read every declared file at close, verify audited bindings, and seal one Audit run.",
    )
    p_close.add_argument("--repo", type=Path, required=True)
    p_close.add_argument("--change", dest="change_number", type=int, required=True)
    p_close.add_argument("--base", dest="base_commit", required=True)
    p_close.add_argument("--audited-sha", required=True)
    p_close.add_argument("--commit", required=True)
    p_close.add_argument("--truth-branch", default=None)
    p_close.add_argument("--audited-ref", default=None)
    p_close.add_argument("--repairs-file", type=Path, default=None)
    p_close.add_argument("--scratch-dir", type=Path, default=None)
    p_close.add_argument("--change-ref", default=None)

    rev = sub.add_parser("review", help="Run Changeset Review and coherence workflows.")
    rev_sub = rev.add_subparsers(dest="verb", required=True)
    rr = rev_sub.add_parser("run")
    rr.add_argument("scope")
    rr.add_argument("--repo", type=Path, required=True)
    rr.add_argument("--fetched-base", default=None)
    rr.add_argument("--judgment-file", type=Path, default=None)
    rr.add_argument("--scratch-dir", type=Path, default=None)
    rr.add_argument("--change", default=None)

    rc = rev_sub.add_parser("coherence")
    rc.add_argument("scope")
    rc.add_argument("--repo", type=Path, required=True)
    rc.add_argument("--generators-file", type=Path, default=None)
    rc.add_argument("--missing-evidence", action="store_true")

    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        if args.group == "dispatch":
            q_out = (
                args.query_output_file.read_text(encoding="utf-8")
                if args.query_output_file is not None
                else None
            )
            prompt = dispatch_verifier(
                args.move,
                args.target,
                commit=args.commit,
                repo=args.repo,
                query_name=args.query,
                query_output=q_out,
                verifier_session=args.verifier_session,
                author_session=args.author_session,
                runner=runner,
            )
            if args.format == "json":
                print(json.dumps(prompt.to_dict(), indent=2, sort_keys=True))
            else:
                print(prompt.render_text())
            return 0

        if args.group == "audit":
            if args.verb == "assertions":
                res = audit_assertions(
                    args.repo,
                    args.target,
                    commit=args.commit,
                    judgment_file=args.judgment_file,
                    scratch_dir=args.scratch_dir,
                    change_ref=args.change,
                    runner=runner,
                )
            elif args.verb == "evidence":
                res = audit_evidence(
                    args.repo,
                    args.target,
                    commit=args.commit,
                    judgment_file=args.judgment_file,
                    scratch_dir=args.scratch_dir,
                    change_ref=args.change,
                    runner=runner,
                )
            elif args.verb == "decision":
                res = audit_decision(
                    args.repo,
                    args.target,
                    commit=args.commit,
                    judgment_file=args.judgment_file,
                    scratch_dir=args.scratch_dir,
                    change_ref=args.change,
                    runner=runner,
                )
            else:
                repairs_list: list[Mapping[str, str]] = []
                if args.repairs_file is not None:
                    raw_rep = json.loads(args.repairs_file.read_text(encoding="utf-8"))
                    if isinstance(raw_rep, list):
                        repairs_list = [r for r in raw_rep if isinstance(r, Mapping)]
                res = audit_close(
                    args.repo,
                    change_number=args.change_number,
                    base_commit=args.base_commit,
                    audited_sha=args.audited_sha,
                    commit=args.commit,
                    truth_branch=args.truth_branch,
                    audited_ref=args.audited_ref,
                    mechanical_repairs=repairs_list,
                    scratch_dir=args.scratch_dir,
                    change_ref=args.change_ref,
                    runner=runner,
                )
            print(json.dumps(res, indent=2, sort_keys=True))
            return 0

        if args.group == "review":
            if args.verb == "run":
                res = review_run(
                    args.repo,
                    args.scope,
                    fetched_base_ref=args.fetched_base,
                    judgment_file=args.judgment_file,
                    scratch_dir=args.scratch_dir,
                    change_ref=args.change,
                    runner=runner,
                )
            else:
                gens: dict[str, str] = {}
                if args.generators_file is not None:
                    gens = json.loads(args.generators_file.read_text(encoding="utf-8"))
                res = review_coherence(
                    args.repo,
                    args.scope,
                    declared_generators=gens,
                    verification_evidence_complete=not args.missing_evidence,
                    runner=runner,
                )
            print(json.dumps(res, indent=2, sort_keys=True))
            return 0
    except VerificationError as exc:
        print(json.dumps(exc.to_dict(), indent=2, sort_keys=True))
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
