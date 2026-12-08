"""Start, record, and seal file-scoped spx audit runs for /skill audit."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol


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


def resolve_skill_target(repo: Path, target: str) -> tuple[str, tuple[str, ...]]:
    """Resolve a skill directory or SKILL.md path inside repo to posix path and bundle files."""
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
    bundle_files = tuple(
        sorted(
            p.relative_to(repo_resolved).as_posix()
            for p in bundle_dir.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
        )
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


def _producer_identity() -> dict[str, str]:
    return {
        "producerKind": "skill",
        "agentName": "verifier",
        "agentOwningPluginName": "product-graph",
        "skillName": "skill",
        "skillOwningPluginName": "skill",
        "invocationRole": "leaf-skill",
    }


def _producer_provenance(plugin_version: str, tool_version: str) -> dict[str, str]:
    return {
        "agentOwningPluginVersion": plugin_version,
        "skillOwningPluginVersion": plugin_version,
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
    change: str | None = None,
    verifier: str = "agent:verifier",
    runner: CommandRunner = default_runner,
) -> dict[str, Any]:
    """Start a file-scoped audit run on target naming the committed SHA in its input."""
    skill_rel, bundle_files = resolve_skill_target(repo, target)
    commit_sha = resolve_commit(repo, commit, runner=runner)
    input_file = _write_json(
        scratch_dir / "audit-start-input.json",
        {
            "path": skill_rel,
            "commit": commit_sha,
            "bundleFiles": list(bundle_files),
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
        "bundleFiles": list(bundle_files),
        "inputFile": str(input_file),
    }


def record_scope(
    repo: Path,
    target: str,
    *,
    commit: str,
    run_token: str,
    scratch_dir: Path,
    plugin_version: str = "0.1.0",
    runner: CommandRunner = default_runner,
) -> dict[str, Any]:
    """Record the audited scope unit for a started file-scoped skill audit run."""
    skill_rel, bundle_files = resolve_skill_target(repo, target)
    commit_sha = resolve_commit(repo, commit, runner=runner)
    tool_version = resolve_spx_version(repo, runner=runner)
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
            "producerProvenance": _producer_provenance(plugin_version, tool_version),
            "judgedPaths": list(bundle_files),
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
    return result


def record_finding(
    repo: Path,
    target: str,
    *,
    commit: str,
    run_token: str,
    finding_file: Path,
    scratch_dir: Path,
    plugin_version: str = "0.1.0",
    runner: CommandRunner = default_runner,
) -> dict[str, Any]:
    """Record one blocking or debt finding from a JSON file against the audited unit."""
    skill_rel, _ = resolve_skill_target(repo, target)
    commit_sha = resolve_commit(repo, commit, runner=runner)
    tool_version = resolve_spx_version(repo, runner=runner)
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
            "producerProvenance": _producer_provenance(plugin_version, tool_version),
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
    skill_rel, _ = resolve_skill_target(repo, target)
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="audit_run",
        description="Start, record, and seal file-scoped spx verification runs for /skill audit.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_start = sub.add_parser("start", help="Start a file-scoped skill audit run.")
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
        "--commit", default=None, help="Subject commit SHA (default HEAD)."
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
        "--plugin-version", default="0.1.0", help="Plugin version string."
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
        "--plugin-version", default="0.1.0", help="Plugin version string."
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
        if args.command == "start":
            output = start_run(
                args.repo,
                args.path,
                scratch_dir=_resolve_scratch(args.scratch_dir),
                commit=args.commit,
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
