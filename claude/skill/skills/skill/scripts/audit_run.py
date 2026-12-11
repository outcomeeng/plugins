"""Start, pre-gate, record, carry-forward, and seal file-scoped spx audit runs for /skill audit."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

GOVERNING_PATHS: tuple[str, ...] = (
    "spx/31-artifact-kinds.domain/21-skill.domain/15-skill-form.adr.md",
    "spx/31-artifact-kinds.domain/21-skill.domain/25-skill-verification.adr.md",
    "src/plugins/skill/skills/skill/references/rubric.md",
)

JUST_PREGATE_RECIPES: tuple[str, ...] = (
    "fmt-check",
    "plugin-check",
    "plugin-version-check",
)

JUSTFILE_NAMES: tuple[str, ...] = (
    "justfile",
    "Justfile",
    ".justfile",
    ".Justfile",
)


class CommandRunner(Protocol):
    """Protocol for running external commands with explicit argument lists."""

    def __call__(
        self,
        args: Sequence[str],
        *,
        cwd: Path | None = None,
        check: bool = False,
    ) -> subprocess.CompletedProcess[str]: ...


class AuditRunError(RuntimeError):
    """Raised when a skill audit run operation fails."""


def default_runner(
    args: Sequence[str],
    *,
    cwd: Path | None = None,
    check: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Run an external command as an argument list, never through a shell."""
    return subprocess.run(
        list(args),
        cwd=cwd,
        check=check,
        capture_output=True,
        text=True,
    )


def _run_checked(
    args: Sequence[str],
    *,
    runner: CommandRunner,
    cwd: Path,
) -> str:
    proc = runner(args, cwd=cwd, check=False)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise AuditRunError(f"command {' '.join(args)} failed: {detail}")
    return proc.stdout


def _parse_first_json_object(raw: str) -> dict[str, Any]:
    stripped = raw.lstrip()
    if not stripped:
        raise AuditRunError("expected JSON output, received empty stdout")
    decoder = json.JSONDecoder()
    obj, _ = decoder.raw_decode(stripped)
    if not isinstance(obj, dict):
        raise AuditRunError("expected top-level JSON object from spx")
    return obj


def _resolve_target_paths(repo: Path, target: str) -> tuple[str, str]:
    """Resolve a skill directory or SKILL.md path inside repo to POSIX skill and bundle paths."""
    repo_resolved = repo.resolve()
    raw_path = Path(target)
    candidate = (
        raw_path.resolve()
        if raw_path.is_absolute()
        else (repo_resolved / raw_path).resolve()
    )
    try:
        candidate.relative_to(repo_resolved)
    except ValueError as exc:
        raise AuditRunError(
            f"target {target!r} escapes repository {repo_resolved}"
        ) from exc

    if candidate.is_dir():
        skill_file = candidate / "SKILL.md"
        bundle_dir = candidate
    else:
        skill_file = candidate
        bundle_dir = candidate.parent

    if not skill_file.is_file() or skill_file.name != "SKILL.md":
        raise AuditRunError(
            f"target {target!r} does not resolve to a readable SKILL.md"
        )

    skill_rel = skill_file.relative_to(repo_resolved).as_posix()
    bundle_dir_rel = bundle_dir.relative_to(repo_resolved).as_posix()
    return skill_rel, bundle_dir_rel


def enumerate_committed_bundle_files(
    repo: Path,
    bundle_dir_rel: str,
    commit_sha: str,
    *,
    runner: CommandRunner = default_runner,
) -> tuple[str, ...]:
    """Enumerate committed files under bundle_dir_rel at commit_sha via git ls-tree."""
    raw = _run_checked(
        [
            "git",
            "-C",
            str(repo),
            "ls-tree",
            "-r",
            "--name-only",
            commit_sha,
            "--",
            bundle_dir_rel,
        ],
        runner=runner,
        cwd=repo,
    )
    files = tuple(
        sorted(
            {
                line.strip()
                for line in raw.splitlines()
                if line.strip()
                and "__pycache__" not in Path(line.strip()).parts
                and not line.strip().endswith(".pyc")
            }
        )
    )
    if not files:
        raise AuditRunError(
            f"dirty_target: no committed files under {bundle_dir_rel} at {commit_sha}"
        )
    return files


def enumerate_committed_governing_paths(
    repo: Path,
    commit_sha: str,
    *,
    runner: CommandRunner = default_runner,
) -> tuple[str, ...]:
    """Return governing skill rule and rubric paths committed at commit_sha."""
    raw = _run_checked(
        [
            "git",
            "-C",
            str(repo),
            "ls-tree",
            "--name-only",
            commit_sha,
            "--",
            *GOVERNING_PATHS,
        ],
        runner=runner,
        cwd=repo,
    )
    return tuple(sorted({line.strip() for line in raw.splitlines() if line.strip()}))


def resolve_skill_target(
    repo: Path,
    target: str,
    *,
    commit: str | None = None,
    runner: CommandRunner = default_runner,
) -> tuple[str, tuple[str, ...]]:
    """Resolve a skill directory or SKILL.md path inside repo to POSIX path and committed bundle files."""
    skill_rel, bundle_dir_rel = _resolve_target_paths(repo, target)
    commit_sha = resolve_commit(repo, commit, runner=runner)
    bundle_files = enumerate_committed_bundle_files(
        repo, bundle_dir_rel, commit_sha, runner=runner
    )
    return skill_rel, bundle_files


def resolve_commit(repo: Path, commit: str | None, *, runner: CommandRunner) -> str:
    """Resolve a commit ref (default HEAD) to a full commit SHA."""
    ref = commit if commit is not None else "HEAD"
    return _run_checked(
        ["git", "-C", str(repo), "rev-parse", "--verify", f"{ref}^{{commit}}"],
        runner=runner,
        cwd=repo,
    ).strip()


def resolve_spx_version(repo: Path, *, runner: CommandRunner) -> str:
    """Return the installed spx tool version string."""
    version = _run_checked(["spx", "--version"], runner=runner, cwd=repo).strip()
    if not version:
        raise AuditRunError("spx --version returned empty output")
    return version


def _read_plugin_version(manifest_path: Path) -> str | None:
    if not manifest_path.is_file():
        return None
    try:
        parsed = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise AuditRunError(f"failed to parse {manifest_path}: {exc}") from exc
    version = parsed.get("version")
    if isinstance(version, str) and version.strip():
        return version.strip()
    return None


def resolve_plugin_versions(
    repo: Path, *, plugin_version: str | None = None
) -> tuple[str, str]:
    """Return (skillOwningPluginVersion, agentOwningPluginVersion) from plugin.toml or override."""
    if plugin_version is not None:
        return plugin_version, plugin_version

    repo_resolved = repo.resolve()
    skill_manifest = repo_resolved / "src" / "plugins" / "skill" / "plugin.toml"
    agent_manifest = repo_resolved / "src" / "plugins" / "product-graph" / "plugin.toml"
    bundled_manifest = Path(__file__).resolve().parents[3] / "plugin.toml"

    skill_ver = _read_plugin_version(skill_manifest) or _read_plugin_version(
        bundled_manifest
    )
    if skill_ver is None:
        raise AuditRunError("unable to resolve skill plugin version from plugin.toml")

    agent_ver = _read_plugin_version(agent_manifest) or skill_ver
    return skill_ver, agent_ver


def check_dirty_target(
    repo: Path,
    bundle_dir_rel: str,
    *,
    runner: CommandRunner = default_runner,
) -> None:
    """Refuse when the target skill directory has uncommitted edits or untracked files."""
    proc = runner(
        [
            "git",
            "-C",
            str(repo),
            "status",
            "--porcelain",
            "-uall",
            "--",
            bundle_dir_rel,
        ],
        cwd=repo,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise AuditRunError(f"dirty_target: git status check failed: {detail}")
    dirty_lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    if dirty_lines:
        raise AuditRunError(
            f"dirty_target: uncommitted edits or untracked files under {bundle_dir_rel}: "
            f"{', '.join(dirty_lines)}"
        )


def _has_justfile(repo_resolved: Path) -> bool:
    return any((repo_resolved / name).is_file() for name in JUSTFILE_NAMES)


def _declared_just_recipes(
    repo: Path, *, runner: CommandRunner = default_runner
) -> set[str]:
    if not _has_justfile(repo.resolve()):
        return set()
    proc = runner(["just", "--summary"], cwd=repo, check=False)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise AuditRunError(
            f"pre_gate_failed: command just --summary exited {proc.returncode}: {detail}"
        )
    return set(proc.stdout.split())


def collect_pre_gate_commands(
    repo: Path,
    *,
    commit_sha: str,
    base: str = "origin/main",
    runner: CommandRunner = default_runner,
) -> list[list[str]]:
    """Collect repo-present deterministic pre-gate commands in execution order."""
    repo_resolved = repo.resolve()
    commands: list[list[str]] = []

    recipes = _declared_just_recipes(repo, runner=runner)
    for recipe in JUST_PREGATE_RECIPES:
        if recipe in recipes:
            commands.append(["just", recipe])

    if (repo_resolved / "spx").is_dir():
        commands.append(["spx", "-C", str(repo), "test"])

    step_gate_rel = Path("tools", "step_gate.py")
    if (repo_resolved / step_gate_rel).is_file():
        commands.append(
            [
                "python3",
                step_gate_rel.as_posix(),
                "--repo",
                str(repo),
                "--base",
                base,
                "--head",
                commit_sha,
                "--no-audit-files",
                "--no-review-runs",
            ]
        )

    return commands


def run_pre_gate(
    repo: Path,
    target: str,
    *,
    commit: str | None = None,
    base: str = "origin/main",
    runner: CommandRunner = default_runner,
) -> dict[str, Any]:
    """Enforce HEAD match, clean target tree, committed-SHA enumeration, and repo-present pre-gates."""
    skill_rel, bundle_dir_rel = _resolve_target_paths(repo, target)
    commit_sha = resolve_commit(repo, commit, runner=runner)
    if commit is not None:
        head_sha = resolve_commit(repo, "HEAD", runner=runner)
        if commit_sha != head_sha:
            raise AuditRunError(
                f"commit_not_head: subject commit {commit_sha} does not match checked-out HEAD {head_sha}"
            )
    check_dirty_target(repo, bundle_dir_rel, runner=runner)
    bundle_files = enumerate_committed_bundle_files(
        repo, bundle_dir_rel, commit_sha, runner=runner
    )
    if skill_rel not in bundle_files:
        raise AuditRunError(
            f"dirty_target: {skill_rel} is not committed at {commit_sha}"
        )

    checks: list[dict[str, Any]] = []
    for cmd in collect_pre_gate_commands(
        repo, commit_sha=commit_sha, base=base, runner=runner
    ):
        proc = runner(cmd, cwd=repo, check=False)
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()
            raise AuditRunError(
                f"pre_gate_failed: command {' '.join(cmd)} exited {proc.returncode}: {detail}"
            )
        checks.append({"command": list(cmd), "returncode": proc.returncode})

    return {
        "passed": True,
        "scope": skill_rel,
        "commit": commit_sha,
        "base": base,
        "bundleFiles": list(bundle_files),
        "checks": checks,
    }


def _producer_identity() -> dict[str, str]:
    return {
        "producerKind": "skill",
        "agentName": "verifier",
        "agentOwningPluginName": "product-graph",
        "skillName": "skill",
        "skillOwningPluginName": "skill",
        "invocationRole": "leaf-skill",
    }


def _producer_provenance(
    skill_version: str, agent_version: str, tool_version: str
) -> dict[str, str]:
    return {
        "agentOwningPluginVersion": agent_version,
        "skillOwningPluginVersion": skill_version,
        "toolVersion": tool_version,
    }


def _unit_id(skill_rel: str, commit: str) -> str:
    return f"skill:{skill_rel}@{commit}"


def _write_json(path: Path, payload: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def start_run(
    repo: Path,
    target: str,
    *,
    scratch_dir: Path,
    commit: str | None = None,
    base: str = "origin/main",
    change: str | None = None,
    verifier: str = "agent:verifier",
    runner: CommandRunner = default_runner,
) -> dict[str, Any]:
    """Run deterministic pre-gates and start a file-scoped audit run naming the committed SHA."""
    pre = run_pre_gate(repo, target, commit=commit, base=base, runner=runner)
    skill_rel = str(pre["scope"])
    commit_sha = str(pre["commit"])
    bundle_files = list(pre["bundleFiles"])
    input_file = _write_json(
        scratch_dir / "audit-start-input.json",
        {
            "path": skill_rel,
            "commit": commit_sha,
            "bundleFiles": bundle_files,
        },
    )
    args = [
        "spx",
        "-C",
        str(repo),
        "verification",
        "run",
        "start",
        "--verification-type",
        "audit",
        "--scope-type",
        "file",
        "--scope",
        skill_rel,
        "--input",
        str(input_file),
        "--verifier",
        verifier,
    ]
    if change is not None:
        args.extend(["--change", change])
    raw = _run_checked(args, runner=runner, cwd=repo)
    locator = _parse_first_json_object(raw)
    run_token = locator.get("runToken")
    if not isinstance(run_token, str) or not run_token:
        raise AuditRunError("spx verification run start did not return a runToken")
    return {
        "runToken": run_token,
        "scope": skill_rel,
        "commit": commit_sha,
        "bundleFiles": bundle_files,
        "inputFile": str(input_file),
        "preGate": pre["checks"],
    }


def record_scope(
    repo: Path,
    target: str,
    *,
    commit: str,
    run_token: str,
    scratch_dir: Path,
    plugin_version: str | None = None,
    runner: CommandRunner = default_runner,
) -> dict[str, Any]:
    """Record the audited scope unit with committed bundle and governing paths."""
    skill_rel, bundle_dir_rel = _resolve_target_paths(repo, target)
    commit_sha = resolve_commit(repo, commit, runner=runner)
    bundle_files = enumerate_committed_bundle_files(
        repo, bundle_dir_rel, commit_sha, runner=runner
    )
    governing_files = enumerate_committed_governing_paths(
        repo, commit_sha, runner=runner
    )
    judged_paths = sorted(set(bundle_files) | set(governing_files))
    tool_version = resolve_spx_version(repo, runner=runner)
    skill_ver, agent_ver = resolve_plugin_versions(repo, plugin_version=plugin_version)
    unit = _unit_id(skill_rel, commit_sha)
    producer = _producer_identity()
    payload_file = _write_json(
        scratch_dir / "audit-scope.json",
        {
            "unitId": unit,
            "auditClass": "instructions",
            "auditKind": "skill",
            "subject": skill_rel,
            "coverageRequirement": "required",
            "coverageStatus": "audited",
            "priorContext": {
                "changedFilePartition": skill_rel,
                "concernPartition": "skill",
            },
            "expectedProducer": producer,
            "recordedByRunDriver": producer,
            "producerProvenance": _producer_provenance(
                skill_ver, agent_ver, tool_version
            ),
            "judgedPaths": judged_paths,
        },
    )
    raw = _run_checked(
        [
            "spx",
            "-C",
            str(repo),
            "verification",
            "run",
            "scope",
            "add",
            "--verification-type",
            "audit",
            "--scope-type",
            "file",
            "--scope",
            skill_rel,
            "--run",
            run_token,
            "--idempotency-key",
            unit,
            "--payload",
            str(payload_file),
        ],
        runner=runner,
        cwd=repo,
    )
    result = _parse_first_json_object(raw)
    result["unitId"] = unit
    result["payloadFile"] = str(payload_file)
    result["judgedPaths"] = judged_paths
    return result


def record_finding(
    repo: Path,
    target: str,
    *,
    commit: str,
    run_token: str,
    finding_file: Path,
    scratch_dir: Path,
    plugin_version: str | None = None,
    runner: CommandRunner = default_runner,
) -> dict[str, Any]:
    """Record one blocking or debt finding from a JSON file against the audited unit."""
    skill_rel, _ = _resolve_target_paths(repo, target)
    commit_sha = resolve_commit(repo, commit, runner=runner)
    tool_version = resolve_spx_version(repo, runner=runner)
    skill_ver, agent_ver = resolve_plugin_versions(repo, plugin_version=plugin_version)
    raw_finding = json.loads(finding_file.read_text(encoding="utf-8"))
    if not isinstance(raw_finding, dict):
        raise AuditRunError("finding file must contain a JSON object")
    required_keys = ("rule", "location", "message", "observed", "expected")
    missing = [
        key for key in required_keys if not isinstance(raw_finding.get(key), str)
    ]
    if missing:
        raise AuditRunError(f"finding file missing string fields: {', '.join(missing)}")

    rule = str(raw_finding["rule"])
    severity = str(raw_finding.get("severity", "blocking"))
    unit = _unit_id(skill_rel, commit_sha)
    safe_rule = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in rule)
    payload_file = _write_json(
        scratch_dir / f"audit-finding-{safe_rule}.json",
        {
            "unitId": unit,
            "rule": rule,
            "location": str(raw_finding["location"]),
            "message": str(raw_finding["message"]),
            "severity": severity,
            "producerIdentity": _producer_identity(),
            "producerProvenance": _producer_provenance(
                skill_ver, agent_ver, tool_version
            ),
            "evidence": {
                "observed": str(raw_finding["observed"]),
                "expected": str(raw_finding["expected"]),
            },
        },
    )
    raw = _run_checked(
        [
            "spx",
            "-C",
            str(repo),
            "verification",
            "run",
            "finding",
            "add",
            "--verification-type",
            "audit",
            "--scope-type",
            "file",
            "--scope",
            skill_rel,
            "--run",
            run_token,
            "--idempotency-key",
            f"{unit}:{rule}",
            "--payload",
            str(payload_file),
        ],
        runner=runner,
        cwd=repo,
    )
    result = _parse_first_json_object(raw)
    result["rule"] = rule
    result["payloadFile"] = str(payload_file)
    return result


def finish_run(
    repo: Path,
    target: str,
    *,
    run_token: str,
    status: str,
    runner: CommandRunner = default_runner,
) -> dict[str, Any]:
    """Seal the file-scoped audit run with terminal status and return its rendered projection."""
    if status not in {"approved", "rejected"}:
        raise AuditRunError(f"unsupported terminal status {status!r}")
    skill_rel, _ = _resolve_target_paths(repo, target)
    _run_checked(
        [
            "spx",
            "-C",
            str(repo),
            "verification",
            "run",
            "finish",
            "--verification-type",
            "audit",
            "--scope-type",
            "file",
            "--scope",
            skill_rel,
            "--run",
            run_token,
            "--terminal-status",
            status,
        ],
        runner=runner,
        cwd=repo,
    )
    rendered = _run_checked(
        [
            "spx",
            "-C",
            str(repo),
            "verification",
            "run",
            "render",
            "--verification-type",
            "audit",
            "--scope-type",
            "file",
            "--scope",
            skill_rel,
            "--run",
            run_token,
        ],
        runner=runner,
        cwd=repo,
    )
    return _parse_first_json_object(rendered)


def _parse_spx_render_metadata(
    rendered: dict[str, Any],
) -> tuple[str, list[str]] | None:
    """Strictly extract (headCommit, judgedPaths) from an spx verification run render projection."""
    events = rendered.get("events")
    if not isinstance(events, list) or not events:
        return None

    first = events[0]
    if not isinstance(first, dict) or first.get("type") != "sh.spx.verify.run-context":
        return None
    first_data = first.get("data")
    if not isinstance(first_data, dict):
        return None
    head_commit = first_data.get("headCommit")
    if not isinstance(head_commit, str) or not head_commit.strip():
        return None

    paths: set[str] = set()
    found_scope = False
    for event in events:
        if not isinstance(event, dict) or event.get("type") != "sh.spx.verify.scope":
            continue
        data = event.get("data")
        if not isinstance(data, dict):
            return None
        payload = data.get("payload")
        if not isinstance(payload, dict):
            return None
        judged = payload.get("judgedPaths")
        if not isinstance(judged, list) or not judged:
            return None
        for item in judged:
            if not isinstance(item, str) or not item.strip():
                return None
            paths.add(item.strip())
        found_scope = True

    if not found_scope or not paths:
        return None
    return head_commit.strip(), sorted(paths)


def check_carry_forward(
    repo: Path,
    target: str,
    *,
    run_token: str,
    commit: str | None = None,
    runner: CommandRunner = default_runner,
) -> dict[str, Any]:
    """Check whether a prior sealed approved audit run carries forward to commit after pre-gate passes."""
    skill_rel, _ = _resolve_target_paths(repo, target)
    target_commit = resolve_commit(repo, commit, runner=runner)
    rendered_raw = _run_checked(
        [
            "spx",
            "-C",
            str(repo),
            "verification",
            "run",
            "render",
            "--verification-type",
            "audit",
            "--scope-type",
            "file",
            "--scope",
            skill_rel,
            "--run",
            run_token,
        ],
        runner=runner,
        cwd=repo,
    )
    rendered = _parse_first_json_object(rendered_raw)

    sealed = rendered.get("sealed") is True
    terminal_status = rendered.get("terminalStatus")
    if not sealed or terminal_status != "approved":
        return {
            "carriedForward": False,
            "reason": "prior_run_not_approved",
            "priorRunToken": run_token,
            "priorCommit": None,
            "targetCommit": target_commit,
            "scope": skill_rel,
            "judgedPaths": [],
            "changedPaths": [],
        }

    parsed = _parse_spx_render_metadata(rendered)
    if parsed is None:
        return {
            "carriedForward": False,
            "reason": "unexpected_render_shape",
            "priorRunToken": run_token,
            "priorCommit": None,
            "targetCommit": target_commit,
            "scope": skill_rel,
            "judgedPaths": [],
            "changedPaths": [],
        }

    prior_commit, judged_paths = parsed
    anc = runner(
        [
            "git",
            "-C",
            str(repo),
            "merge-base",
            "--is-ancestor",
            prior_commit,
            target_commit,
        ],
        cwd=repo,
        check=False,
    )
    if anc.returncode != 0:
        return {
            "carriedForward": False,
            "reason": "prior_commit_not_ancestor",
            "priorRunToken": run_token,
            "priorCommit": prior_commit,
            "targetCommit": target_commit,
            "scope": skill_rel,
            "judgedPaths": judged_paths,
            "changedPaths": [],
        }

    diff_raw = _run_checked(
        [
            "git",
            "-C",
            str(repo),
            "diff",
            "--name-only",
            prior_commit,
            target_commit,
            "--",
            *judged_paths,
        ],
        runner=runner,
        cwd=repo,
    )
    changed_paths = sorted(
        {line.strip() for line in diff_raw.splitlines() if line.strip()}
    )
    return {
        "carriedForward": len(changed_paths) == 0,
        "priorRunToken": run_token,
        "priorCommit": prior_commit,
        "targetCommit": target_commit,
        "scope": skill_rel,
        "judgedPaths": judged_paths,
        "changedPaths": changed_paths,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="audit_run",
        description="Run pre-gates, carry-forward checks, and file-scoped spx verification runs for /skill audit.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_pregate = sub.add_parser(
        "pre-gate",
        help="Verify HEAD match, target cleanliness, and repo-present deterministic pre-gates.",
    )
    p_pregate.add_argument("--repo", type=Path, required=True, help="Repository root.")
    p_pregate.add_argument(
        "--path", required=True, help="Skill directory or SKILL.md path."
    )
    p_pregate.add_argument(
        "--commit", default=None, help="Subject commit SHA (default HEAD; must match checked-out HEAD)."
    )
    p_pregate.add_argument(
        "--base",
        default="origin/main",
        help="Base ref for step gate (default origin/main).",
    )

    p_start = sub.add_parser(
        "start", help="Run pre-gates and start a file-scoped skill audit run."
    )
    p_start.add_argument("--repo", type=Path, required=True, help="Repository root.")
    p_start.add_argument(
        "--path", required=True, help="Skill directory or SKILL.md path."
    )
    p_start.add_argument(
        "--scratch-dir",
        type=Path,
        default=None,
        help="Scratch directory for JSON payload files.",
    )
    p_start.add_argument(
        "--commit", default=None, help="Subject commit SHA (default HEAD; must match checked-out HEAD)."
    )
    p_start.add_argument(
        "--base",
        default="origin/main",
        help="Base ref for step gate (default origin/main).",
    )
    p_start.add_argument(
        "--change", default=None, help="Optional owner/repo#N Change reference."
    )
    p_start.add_argument(
        "--verifier", default="agent:verifier", help="Verifier identity."
    )

    p_scope = sub.add_parser(
        "record-scope", help="Record the audited skill scope unit."
    )
    p_scope.add_argument("--repo", type=Path, required=True, help="Repository root.")
    p_scope.add_argument(
        "--path", required=True, help="Skill directory or SKILL.md path."
    )
    p_scope.add_argument("--commit", required=True, help="Subject commit SHA.")
    p_scope.add_argument("--run", required=True, help="Run token returned by start.")
    p_scope.add_argument(
        "--scratch-dir",
        type=Path,
        default=None,
        help="Scratch directory for JSON payload files.",
    )
    p_scope.add_argument(
        "--plugin-version",
        default=None,
        help="Optional plugin version override (defaults to reading plugin.toml).",
    )

    p_finding = sub.add_parser(
        "record-finding", help="Record one audit finding from a file."
    )
    p_finding.add_argument("--repo", type=Path, required=True, help="Repository root.")
    p_finding.add_argument(
        "--path", required=True, help="Skill directory or SKILL.md path."
    )
    p_finding.add_argument("--commit", required=True, help="Subject commit SHA.")
    p_finding.add_argument("--run", required=True, help="Run token returned by start.")
    p_finding.add_argument(
        "--finding-file",
        type=Path,
        required=True,
        help="JSON file holding rule, location, message, observed, expected.",
    )
    p_finding.add_argument(
        "--scratch-dir",
        type=Path,
        default=None,
        help="Scratch directory for JSON payload files.",
    )
    p_finding.add_argument(
        "--plugin-version",
        default=None,
        help="Optional plugin version override (defaults to reading plugin.toml).",
    )

    p_finish = sub.add_parser("finish", help="Seal the run and render its projection.")
    p_finish.add_argument("--repo", type=Path, required=True, help="Repository root.")
    p_finish.add_argument(
        "--path", required=True, help="Skill directory or SKILL.md path."
    )
    p_finish.add_argument("--run", required=True, help="Run token returned by start.")
    p_finish.add_argument(
        "--status",
        choices=("approved", "rejected"),
        required=True,
        help="Terminal audit verdict.",
    )

    p_carry = sub.add_parser(
        "carry-forward",
        help="Check whether a sealed approved prior audit run carries forward to the target commit (run after pre-gate passes).",
    )
    p_carry.add_argument("--repo", type=Path, required=True, help="Repository root.")
    p_carry.add_argument(
        "--path", required=True, help="Skill directory or SKILL.md path."
    )
    p_carry.add_argument(
        "--run",
        "--prior-run",
        dest="run",
        required=True,
        help="Prior sealed run token to check.",
    )
    p_carry.add_argument(
        "--commit", default=None, help="Target commit SHA (default HEAD)."
    )
    return parser


def _resolve_scratch(scratch_dir: Path | None) -> Path:
    if scratch_dir is not None:
        return scratch_dir
    return Path(tempfile.mkdtemp(prefix="skill-audit-"))


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: CommandRunner = default_runner,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "pre-gate":
            output = run_pre_gate(
                args.repo,
                args.path,
                commit=args.commit,
                base=args.base,
                runner=runner,
            )
        elif args.command == "start":
            output = start_run(
                args.repo,
                args.path,
                scratch_dir=_resolve_scratch(args.scratch_dir),
                commit=args.commit,
                base=args.base,
                change=args.change,
                verifier=args.verifier,
                runner=runner,
            )
        elif args.command == "record-scope":
            output = record_scope(
                args.repo,
                args.path,
                commit=args.commit,
                run_token=args.run,
                scratch_dir=_resolve_scratch(args.scratch_dir),
                plugin_version=args.plugin_version,
                runner=runner,
            )
        elif args.command == "record-finding":
            output = record_finding(
                args.repo,
                args.path,
                commit=args.commit,
                run_token=args.run,
                finding_file=args.finding_file,
                scratch_dir=_resolve_scratch(args.scratch_dir),
                plugin_version=args.plugin_version,
                runner=runner,
            )
        elif args.command == "carry-forward":
            output = check_carry_forward(
                args.repo,
                args.path,
                run_token=args.run,
                commit=args.commit,
                runner=runner,
            )
        else:
            output = finish_run(
                args.repo,
                args.path,
                run_token=args.run,
                status=args.status,
                runner=runner,
            )
    except (AuditRunError, OSError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    sys.stdout.write(json.dumps(output, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
