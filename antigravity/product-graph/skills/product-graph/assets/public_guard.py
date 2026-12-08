#!/usr/bin/env python3
"""Self-contained stdlib pre-push and CI private-string guard for public repositories."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import socket
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol

ZERO_SHA: Final = "0" * 40

_AGENT_DIRS: Final[tuple[str, ...]] = (
    "claude",
    "codex",
    "gemini",
    "oa-bus",
    "config/engineering.outcome",
)

_AGENT_DIR_GROUP: Final = "|".join(re.escape(item) for item in _AGENT_DIRS)

SESSION_ID_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"conversation://[0-9a-f-]+", re.IGNORECASE),
    re.compile(r"\bbot:[0-9a-f-]{36}\b", re.IGNORECASE),
    re.compile(r"\b20\d{2}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}(?:-\d{3})?-[0-9a-f]{6,}\b"),
    re.compile(
        r"\b(?:session_id|session|conversation_id)\s*[:=]\s*[0-9a-f-]{8,}\b",
        re.IGNORECASE,
    ),
)

LOCAL_HOME_PATH_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"/Users/[A-Za-z0-9._-]+"),
    re.compile(r"/home/[A-Za-z0-9._-]+"),
    re.compile(r"[A-Za-z]:\\Users\\[A-Za-z0-9._-]+"),
    re.compile(r"/(?:private/)?var/folders/"),
    re.compile(r"(?:~|\$HOME)/\.(?:" + _AGENT_DIR_GROUP + r")/"),
)

ARTIFACTS_LINK_RE: Final = re.compile(
    r"https?://artifacts\.outcome\.engineering/a/([A-Za-z0-9_-]+)",
    re.IGNORECASE,
)

PRIVATE_ORG_URL_RE: Final = re.compile(
    r"https?://github\.com/(?:outcomeeng/(?:changes|methodology|orchestration)|(?:silvarbor|leoherds)/changes)(?:/|$)",
    re.IGNORECASE,
)

USER_OR_HOST_STRUCTURAL_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(
        r"^\s*(?:machine|hostname|holderMachine|worktree)\s*[:=]",
        re.IGNORECASE,
    ),
    re.compile(r"[A-Za-z0-9._-]+@[A-Za-z0-9._-]+\.local\b", re.IGNORECASE),
)

_GENERIC_OS_IDENTITIES: Final[frozenset[str]] = frozenset(
    {
        "root",
        "runner",
        "ubuntu",
        "admin",
        "user",
        "localhost",
        "github",
        "actions",
        "nobody",
        "daemon",
    }
)

_HUNK_HEADER_RE: Final = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


class SubprocessRunner(Protocol):
    """Protocol for running external commands without a shell."""

    def __call__(
        self,
        args: Sequence[str],
        *,
        cwd: Path | None = None,
        stdin_file: Path | None = None,
        check: bool = False,
    ) -> subprocess.CompletedProcess[str]: ...


def default_subprocess_runner(
    args: Sequence[str],
    *,
    cwd: Path | None = None,
    stdin_file: Path | None = None,
    check: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Run an external command directly with an argument list (never shell=True)."""
    if stdin_file is not None:
        with stdin_file.open("r", encoding="utf-8") as handle:
            return subprocess.run(
                list(args),
                cwd=cwd,
                stdin=handle,
                capture_output=True,
                text=True,
                check=check,
            )
    return subprocess.run(
        list(args),
        cwd=cwd,
        capture_output=True,
        text=True,
        check=check,
    )


@dataclass(frozen=True)
class GuardFinding:
    """One private-string finding without leaking raw secret content."""

    commit: str | None
    location: str
    rule: str

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "location": self.location,
            "rule": self.rule,
        }
        if self.commit is not None:
            payload["commit"] = self.commit
        return payload

    def format_line(self) -> str:
        prefix = f"{self.commit[:12]} " if self.commit else ""
        return f"{prefix}{self.location} [{self.rule}]"


def load_allowlist(repo: Path, allow_file: Path | None = None) -> set[str]:
    """Load intentionally public Open Artifacts page IDs from .public-guard-allow.json."""
    target = allow_file if allow_file is not None else repo / ".public-guard-allow.json"
    if not target.is_file():
        return set()
    raw = json.loads(target.read_text(encoding="utf-8"))
    allowed: set[str] = set()
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str) and item.strip():
                allowed.add(item.strip())
    elif isinstance(raw, dict):
        for key in ("allowArtifacts", "artifacts", "allow"):
            vals = raw.get(key)
            if isinstance(vals, list):
                for item in vals:
                    if isinstance(item, str) and item.strip():
                        allowed.add(item.strip())
    return allowed


def _compile_identity_patterns(
    *,
    runtime_user: str | None,
    runtime_host: str | None,
    auto_runtime_identity: bool,
    extra_deny_patterns: Sequence[str] = (),
) -> list[re.Pattern[str]]:
    tokens: list[str] = []
    if runtime_user is not None and runtime_user.strip():
        tokens.append(runtime_user.strip())
    elif auto_runtime_identity:
        try:
            detected_user = getpass.getuser().strip()
        except (KeyError, OSError):
            detected_user = ""
        if len(detected_user) >= 3 and detected_user.lower() not in _GENERIC_OS_IDENTITIES:
            tokens.append(detected_user)

    if runtime_host is not None and runtime_host.strip():
        host_val = runtime_host.strip()
        tokens.append(host_val)
        short_host = host_val.split(".", 1)[0]
        if short_host and short_host != host_val:
            tokens.append(short_host)
    elif auto_runtime_identity:
        try:
            detected_host = socket.gethostname().strip()
        except OSError:
            detected_host = ""
        for candidate in (detected_host, detected_host.split(".", 1)[0]):
            if len(candidate) >= 3 and candidate.lower() not in _GENERIC_OS_IDENTITIES:
                tokens.append(candidate)

    patterns: list[re.Pattern[str]] = []
    seen: set[str] = set()
    for token in tokens:
        key = token.lower()
        if key in seen:
            continue
        seen.add(key)
        patterns.append(re.compile(r"\b" + re.escape(token) + r"\b", re.IGNORECASE))

    env_deny = os.environ.get("PUBLIC_GUARD_DENY_PATTERNS", "")
    deny_lines = [line.strip() for line in env_deny.splitlines() if line.strip()]
    deny_lines.extend(p.strip() for p in extra_deny_patterns if p.strip())
    for raw_pat in deny_lines:
        patterns.append(re.compile(raw_pat, re.IGNORECASE))
    return patterns


def scan_line(
    line: str,
    *,
    commit: str | None,
    location: str,
    allow_artifacts: set[str],
    identity_patterns: Sequence[re.Pattern[str]],
) -> list[GuardFinding]:
    """Scan one text line across all four private-string classes."""
    findings: list[GuardFinding] = []
    matched_rules: set[str] = set()

    for pat in SESSION_ID_PATTERNS:
        if pat.search(line):
            matched_rules.add("session_id")
            break

    for pat in LOCAL_HOME_PATH_PATTERNS:
        if pat.search(line):
            matched_rules.add("local_home_path")
            break

    if PRIVATE_ORG_URL_RE.search(line):
        matched_rules.add("private_page_link")
    else:
        for match in ARTIFACTS_LINK_RE.finditer(line):
            artifact_id = match.group(1)
            if artifact_id not in allow_artifacts:
                matched_rules.add("private_page_link")
                break

    for pat in USER_OR_HOST_STRUCTURAL_PATTERNS:
        if pat.search(line):
            matched_rules.add("user_or_host")
            break
    if "user_or_host" not in matched_rules:
        for pat in identity_patterns:
            if pat.search(line):
                matched_rules.add("user_or_host")
                break

    for rule in ("session_id", "local_home_path", "private_page_link", "user_or_host"):
        if rule in matched_rules:
            findings.append(GuardFinding(commit=commit, location=location, rule=rule))
    return findings


def _scan_commit(
    repo: Path,
    sha: str,
    *,
    allow_artifacts: set[str],
    identity_patterns: Sequence[re.Pattern[str]],
    runner: SubprocessRunner,
) -> list[GuardFinding]:
    findings: list[GuardFinding] = []
    msg_proc = runner(["git", "log", "-1", "--format=%B", sha], cwd=repo, check=True)
    msg_rules: set[str] = set()
    for line in msg_proc.stdout.splitlines():
        for finding in scan_line(
            line,
            commit=sha,
            location="commit-message",
            allow_artifacts=allow_artifacts,
            identity_patterns=identity_patterns,
        ):
            if finding.rule not in msg_rules:
                msg_rules.add(finding.rule)
                findings.append(finding)

    diff_proc = runner(
        ["git", "show", "--format=", "--unified=0", "--no-color", sha],
        cwd=repo,
        check=True,
    )
    current_path: str | None = None
    next_line_no = 0
    for raw_line in diff_proc.stdout.splitlines():
        if raw_line.startswith("+++ b/"):
            current_path = raw_line[6:]
            continue
        if raw_line.startswith("+++ "):
            current_path = None
            continue
        hunk = _HUNK_HEADER_RE.match(raw_line)
        if hunk is not None:
            next_line_no = int(hunk.group(1))
            continue
        if raw_line.startswith("+") and not raw_line.startswith("+++"):
            if current_path is not None:
                added_text = raw_line[1:]
                findings.extend(
                    scan_line(
                        added_text,
                        commit=sha,
                        location=f"{current_path}:{next_line_no}",
                        allow_artifacts=allow_artifacts,
                        identity_patterns=identity_patterns,
                    )
                )
            next_line_no += 1
    return findings


def _commits_in_range(
    repo: Path,
    rev_range: str,
    *,
    runner: SubprocessRunner,
) -> list[str]:
    proc = runner(["git", "rev-list", "--reverse", rev_range], cwd=repo, check=True)
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def _commits_from_pre_push(
    repo: Path,
    stdin_text: str,
    *,
    runner: SubprocessRunner,
) -> list[str]:
    commits: list[str] = []
    seen: set[str] = set()
    for raw_line in stdin_text.splitlines():
        parts = raw_line.strip().split()
        if len(parts) != 4:
            continue
        _, local_sha, _, remote_sha = parts
        if local_sha == ZERO_SHA:
            continue
        if remote_sha == ZERO_SHA:
            proc = runner(
                ["git", "rev-list", "--reverse", local_sha, "--not", "--remotes"],
                cwd=repo,
                check=True,
            )
        else:
            proc = runner(
                ["git", "rev-list", "--reverse", f"{remote_sha}..{local_sha}"],
                cwd=repo,
                check=True,
            )
        for line in proc.stdout.splitlines():
            sha = line.strip()
            if sha and sha not in seen:
                seen.add(sha)
                commits.append(sha)
    return commits


def check_commits(
    repo: Path,
    commits: Sequence[str],
    *,
    allow_file: Path | None = None,
    runtime_user: str | None = None,
    runtime_host: str | None = None,
    auto_runtime_identity: bool = False,
    extra_deny_patterns: Sequence[str] = (),
    runner: SubprocessRunner | None = None,
) -> dict[str, Any]:
    """Scan a list of commits (messages and added diff lines) for private strings."""
    exec_runner = runner if runner is not None else default_subprocess_runner
    allow_artifacts = load_allowlist(repo, allow_file)
    identity_patterns = _compile_identity_patterns(
        runtime_user=runtime_user,
        runtime_host=runtime_host,
        auto_runtime_identity=auto_runtime_identity,
        extra_deny_patterns=extra_deny_patterns,
    )
    findings: list[GuardFinding] = []
    for sha in commits:
        findings.extend(
            _scan_commit(
                repo,
                sha,
                allow_artifacts=allow_artifacts,
                identity_patterns=identity_patterns,
                runner=exec_runner,
            )
        )
    return {
        "command": "check",
        "passed": len(findings) == 0,
        "commitsChecked": len(commits),
        "findings": [f.to_dict() for f in findings],
    }


def check_tree(
    repo: Path,
    *,
    allow_file: Path | None = None,
    runtime_user: str | None = None,
    runtime_host: str | None = None,
    auto_runtime_identity: bool = False,
    extra_deny_patterns: Sequence[str] = (),
    runner: SubprocessRunner | None = None,
) -> dict[str, Any]:
    """Scan all tracked files in the repository tree for private strings."""
    exec_runner = runner if runner is not None else default_subprocess_runner
    allow_artifacts = load_allowlist(repo, allow_file)
    identity_patterns = _compile_identity_patterns(
        runtime_user=runtime_user,
        runtime_host=runtime_host,
        auto_runtime_identity=auto_runtime_identity,
        extra_deny_patterns=extra_deny_patterns,
    )
    proc = exec_runner(["git", "ls-files"], cwd=repo, check=True)
    paths = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    findings: list[GuardFinding] = []
    for rel in paths:
        full = repo / rel
        if not full.is_file():
            continue
        raw = full.read_bytes()
        if b"\x00" in raw:
            continue
        text = raw.decode("utf-8", errors="replace")
        for line_no, line in enumerate(text.splitlines(), start=1):
            findings.extend(
                scan_line(
                    line,
                    commit=None,
                    location=f"{rel}:{line_no}",
                    allow_artifacts=allow_artifacts,
                    identity_patterns=identity_patterns,
                )
            )
    return {
        "command": "check",
        "passed": len(findings) == 0,
        "filesChecked": len(paths),
        "findings": [f.to_dict() for f in findings],
    }


def _format_text(report: dict[str, Any]) -> str:
    if report["passed"]:
        return "public-guard check: OK (0 findings)"
    lines = [f"public-guard check: FAILED ({len(report['findings'])} finding(s))"]
    for item in report["findings"]:
        commit = item.get("commit")
        prefix = f"{commit[:12]} " if isinstance(commit, str) else ""
        lines.append(f"  - {prefix}{item['location']} [{item['rule']}]")
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Refuse commits or tracked files holding private strings in public repositories."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    chk = sub.add_parser("check")
    chk.add_argument("--repo", type=Path, default=None)
    chk.add_argument("--range", dest="rev_range", default=None)
    chk.add_argument("--pre-push", action="store_true", default=False)
    chk.add_argument("--tree", action="store_true", default=False)
    chk.add_argument("--allow-file", type=Path, default=None)
    chk.add_argument("--runtime-user", default=None)
    chk.add_argument("--runtime-host", default=None)
    chk.add_argument("--no-runtime-identity", action="store_true", default=False)
    chk.add_argument("--format", choices=("text", "json"), default="text")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: SubprocessRunner | None = None,
    stdin_text: str | None = None,
) -> int:
    args = _build_parser().parse_args(argv)
    exec_runner = runner if runner is not None else default_subprocess_runner
    repo = (args.repo if args.repo is not None else Path.cwd()).resolve()
    env_user = os.environ.get("PUBLIC_GUARD_RUNTIME_USER")
    env_host = os.environ.get("PUBLIC_GUARD_RUNTIME_HOST")
    rt_user = args.runtime_user if args.runtime_user is not None else env_user
    rt_host = args.runtime_host if args.runtime_host is not None else env_host

    if args.tree:
        report = check_tree(
            repo,
            allow_file=args.allow_file,
            runtime_user=rt_user,
            runtime_host=rt_host,
            auto_runtime_identity=False,
            runner=exec_runner,
        )
    elif args.pre_push:
        raw_stdin = stdin_text if stdin_text is not None else sys.stdin.read()
        commits = _commits_from_pre_push(repo, raw_stdin, runner=exec_runner)
        report = check_commits(
            repo,
            commits,
            allow_file=args.allow_file,
            runtime_user=rt_user,
            runtime_host=rt_host,
            auto_runtime_identity=not args.no_runtime_identity,
            runner=exec_runner,
        )
    else:
        rev_range = args.rev_range if args.rev_range is not None else "HEAD~1..HEAD"
        commits = _commits_in_range(repo, rev_range, runner=exec_runner)
        report = check_commits(
            repo,
            commits,
            allow_file=args.allow_file,
            runtime_user=rt_user,
            runtime_host=rt_host,
            auto_runtime_identity=False,
            runner=exec_runner,
        )

    if args.format == "json":
        print(json.dumps(report, indent=2))
    else:
        print(_format_text(report))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
