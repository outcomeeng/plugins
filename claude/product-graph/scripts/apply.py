"""Application, Round launch, Mechanical Repair, Handoff, close, and gated integration."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from launch import LaunchPrompt, assemble_launch_prompt
from runtime import (
    DEFAULT_MAX_PAGES,
    CommandRunner,
    GraphQLPage,
    default_runner,
    graphql_paginate,
    write_payload_file,
)

FOUR_GATES: tuple[str, ...] = (
    "VERIFICATION_READINESS",
    "MERGE_READINESS",
    "DEPLOYMENT_READINESS",
    "RELEASE_READINESS",
)

MALLEABILITY_LEVELS: frozenset[str] = frozenset(
    {"spec", "verification", "implementation"}
)

MECHANICAL_REPAIR_KINDS: frozenset[str] = frozenset(
    {"path", "link", "typo", "stated-wording", "renamed-identifier"}
)

_CONVENTIONAL_SUBJECT_RE = re.compile(
    r"^(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)"
    r"(\([a-z0-9._/-]+\))?!?: .+"
)

_AGENT_IDENTITY_RE = re.compile(
    r"\b("
    r"claude|codex|gemini|antigravity|openai|anthropic|"
    r"co-authored-by|generated with|opus|sonnet|haiku|gpt-[0-9]"
    r")\b",
    re.IGNORECASE,
)

_OPERATOR_WORD_RE = re.compile(
    r"\b(operator\s+(said|wrote|asked|told|replied|instructed|stated)|"
    r"quoted\s+from\s+the\s+operator)\b",
    re.IGNORECASE,
)

_DECISION_RECORD_RE = re.compile(r"(?:^|/)\d+-[a-z0-9-]+[.](?:adr|pdr)[.]md$")
_PRODUCT_PART_MARKER = "\n## This repository\n"
_UNSAFE_INLINE_CHARS = ("\n", "\r", "`", "'", '"', "$", ";", "|", "&", "<", ">")
_FULL_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_STAND_IN_RE = re.compile(
    r"[Ww]hen\s+`([^`]+)`\s+is\s+skipped\b"
    r"(?:`[^`]+`|[^.\n]|[.](?!\s|$))*?"
    r"\bwait\s+for\s+a\s+passing\s+`(@[^`\s]+)`\s+review\b"
)
_VIEW_JOB_LINK_RE = re.compile(
    r"\[View job\]\(https://github\.com/([^/\s]+)/([^/\s]+)/actions/runs/(\d+)(?:/[^)\s]*)?\)"
)
_STAND_IN_APP_LOGINS: frozenset[str] = frozenset({"claude", "claude[bot]"})


class ApplyError(RuntimeError):
    """Raised when an Application or integration invariant fails."""


def invoke_command(
    args: Sequence[str],
    *,
    runner: CommandRunner = default_runner,
    cwd: Path | None = None,
    stdin_path: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    """Execute one external command through the Protocol-typed runner."""
    return runner(args, cwd=cwd, stdin_path=stdin_path, check=False)


def _git(
    args: Sequence[str],
    *,
    repo: Path,
    runner: CommandRunner,
) -> subprocess.CompletedProcess[str]:
    return invoke_command(["git", *args], runner=runner, cwd=repo)


def _git_checked(
    args: Sequence[str],
    *,
    repo: Path,
    runner: CommandRunner,
) -> str:
    proc = _git(args, repo=repo, runner=runner)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise ApplyError(f"git {' '.join(args)} failed: {detail}")
    return proc.stdout


def _paths_to_add(
    repo: Path,
    paths: Sequence[str],
    *,
    runner: CommandRunner,
) -> tuple[str, ...]:
    """Return the named paths `git add` must stage, leaving out each whose deletion is already staged.

    A path stands in the index or the working tree, a symlink whose target is absent
    included, and `git add` stages its addition, change or deletion. A path in neither,
    which the head commit holds, is a deletion already staged, as `git rm` leaves it, and
    needs no `git add`. A path in none of the three names nothing to commit.
    """
    to_add: list[str] = []
    for path in paths:
        in_index = _git_checked(
            ["ls-files", "--cached", "--", path], repo=repo, runner=runner
        ).strip()
        if in_index or os.path.lexists(repo / path):
            to_add.append(path)
            continue
        in_head = _git(
            ["ls-tree", "--name-only", "HEAD", "--", path], repo=repo, runner=runner
        )
        if in_head.returncode != 0 or not in_head.stdout.strip():
            raise ApplyError(
                f"path {path!r} stands in neither the working tree, the index nor the head commit"
            )
    return tuple(to_add)


def _contains_agent_identity(text: str) -> str | None:
    match = _AGENT_IDENTITY_RE.search(text)
    return match.group(0) if match is not None else None


def _contains_operator_words(
    text: str, forbidden_quotes: Sequence[str] = ()
) -> str | None:
    match = _OPERATOR_WORD_RE.search(text)
    if match is not None:
        return match.group(0)
    for snippet in forbidden_quotes:
        cleaned = snippet.strip()
        if cleaned and cleaned in text:
            return cleaned
    return None


@dataclass(frozen=True)
class ProductPartPolicy:
    """Integration policy parsed from a repository's Product Part."""

    default_branch: str = "main"
    sync_strategy: str = "rebase"  # "rebase" | "merge"
    merge_transport: str = "gh-pr"  # "gh-pr" | "git-merge"
    merge_method: str = "merge"  # "merge" | "squash"
    required_checks: tuple[str, ...] = ()
    other_checks: str = "passed-or-skipped"  # "passed-or-skipped" | "not-read"
    stand_in_reviews: tuple[tuple[str, str], ...] = ()
    required_reviews: tuple[str, ...] = ()
    deploy_commands: tuple[tuple[str, ...], ...] = ()
    release_commands: tuple[tuple[str, ...], ...] = ()
    source_path: str | None = None

    def stand_in_for(self, check_name: str) -> str | None:
        """Return the stand-in review trigger configured for a skipped check, if any."""
        for named_check, trigger in self.stand_in_reviews:
            if named_check == check_name:
                return trigger
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "default_branch": self.default_branch,
            "sync_strategy": self.sync_strategy,
            "merge_transport": self.merge_transport,
            "merge_method": self.merge_method,
            "required_checks": list(self.required_checks),
            "other_checks": self.other_checks,
            "stand_in_reviews": dict(self.stand_in_reviews),
            "required_reviews": list(self.required_reviews),
            "deploy_commands": [list(cmd) for cmd in self.deploy_commands],
            "release_commands": [list(cmd) for cmd in self.release_commands],
            "source_path": self.source_path,
        }


def _discover_product_part_file(repo: Path) -> Path | None:
    for candidate in sorted(repo.glob("*.md")):
        if not candidate.is_file():
            continue
        text = candidate.read_text(encoding="utf-8")
        if _PRODUCT_PART_MARKER in text or text.startswith("## This repository\n"):
            return candidate
    return None


def parse_product_part_text(
    text: str,
    *,
    source_path: str | None = None,
) -> ProductPartPolicy:
    """Parse integration transport, sync strategy, checks, and reviews from Product Part markdown."""
    if _PRODUCT_PART_MARKER in text:
        part = "## This repository\n" + text.split(_PRODUCT_PART_MARKER, 1)[1]
    elif text.startswith("## This repository\n"):
        part = text
    else:
        part = text

    lower = part.lower()
    sync_strategy = (
        "merge"
        if "never a rebase" in lower or "by a merge commit" in lower
        else "rebase"
    )
    merge_method = "merge"
    if "never a squash" in lower or "by a merge commit" in lower:
        merge_method = "merge"
    elif "squash" in lower:
        merge_method = "squash"

    merge_transport = "gh-pr"
    if "direct git merge" in lower or "without a pull request" in lower:
        merge_transport = "git-merge"

    default_branch = "main"
    branch_match = re.search(
        r"(?:lands on|goes to|default branch)\s+`([a-zA-Z0-9._/-]+)`",
        part,
    )
    if branch_match is not None:
        default_branch = branch_match.group(1)

    checks: list[str] = []
    for check_match in re.finditer(
        r"the\s+`([^`]+)`\s+check\s+passes",
        part,
    ):
        name = check_match.group(1).strip()
        if name and name not in checks:
            checks.append(name)

    for group_match in re.finditer(
        r"every\s+check\s+run\s+on\s+its\s+head\s+passes,\s+([^.\n]+?)\s+among\s+them",
        part,
        re.IGNORECASE,
    ):
        for raw_name in re.findall(r"`([^`]+)`", group_match.group(1)):
            name = raw_name.strip()
            if name and name not in checks:
                checks.append(name)

    asks_all_checks = bool(
        re.search(
            r"every\s+check\s+run\s+on\s+its\s+head\s+passes",
            part,
            re.IGNORECASE,
        )
    )
    other_checks = (
        "passed-or-skipped" if (asks_all_checks or not checks) else "not-read"
    )

    stand_ins: list[tuple[str, str]] = []
    seen_stand_in_checks: set[str] = set()
    for stand_in_match in _STAND_IN_RE.finditer(part):
        check_name = stand_in_match.group(1).strip()
        trigger = stand_in_match.group(2).strip()
        if check_name and trigger and check_name not in seen_stand_in_checks:
            seen_stand_in_checks.add(check_name)
            stand_ins.append((check_name, trigger))

    reviews: list[str] = []
    for rev_match in re.finditer(
        r"`([^`]+)`\s+seals\s+its\s+Review\s+`approved`",
        part,
    ):
        reviewer = rev_match.group(1)
        if reviewer not in reviews:
            reviews.append(reviewer)

    deploy_cmds: list[tuple[str, ...]] = []
    for dep_match in re.finditer(r"^\s*-\s*Deploy:\s*`([^`]+)`", part, re.MULTILINE):
        tokens = tuple(dep_match.group(1).split())
        if tokens:
            deploy_cmds.append(tokens)

    release_cmds: list[tuple[str, ...]] = []
    for rel_match in re.finditer(r"^\s*-\s*Release:\s*`([^`]+)`", part, re.MULTILINE):
        tokens = tuple(rel_match.group(1).split())
        if tokens:
            release_cmds.append(tokens)

    return ProductPartPolicy(
        default_branch=default_branch,
        sync_strategy=sync_strategy,
        merge_transport=merge_transport,
        merge_method=merge_method,
        required_checks=tuple(checks),
        other_checks=other_checks,
        stand_in_reviews=tuple(stand_ins),
        required_reviews=tuple(reviews),
        deploy_commands=tuple(deploy_cmds),
        release_commands=tuple(release_cmds),
        source_path=source_path,
    )


def load_product_part_policy(
    repo: Path,
    *,
    product_part_file: Path | None = None,
    policy_file: Path | None = None,
) -> ProductPartPolicy:
    """Load integration policy from an explicit policy JSON or the repository's Product Part."""
    if policy_file is not None:
        raw = json.loads(policy_file.read_text(encoding="utf-8"))
        if not isinstance(raw, Mapping):
            raise ApplyError("policy file must hold a JSON object")
        raw_stand_ins = raw.get("stand_in_reviews", {})
        parsed_stand_ins: list[tuple[str, str]] = []
        if isinstance(raw_stand_ins, Mapping):
            for k, v in raw_stand_ins.items():
                parsed_stand_ins.append((str(k), str(v)))
        elif isinstance(raw_stand_ins, Sequence) and not isinstance(
            raw_stand_ins, (str, bytes)
        ):
            for entry in raw_stand_ins:
                if isinstance(entry, Sequence) and len(entry) == 2:
                    parsed_stand_ins.append((str(entry[0]), str(entry[1])))
        return ProductPartPolicy(
            default_branch=str(raw.get("default_branch", "main")),
            sync_strategy=str(raw.get("sync_strategy", "rebase")),
            merge_transport=str(raw.get("merge_transport", "gh-pr")),
            merge_method=str(raw.get("merge_method", "merge")),
            required_checks=tuple(str(c) for c in raw.get("required_checks", ())),
            other_checks=str(raw.get("other_checks", "passed-or-skipped")),
            stand_in_reviews=tuple(parsed_stand_ins),
            required_reviews=tuple(str(r) for r in raw.get("required_reviews", ())),
            deploy_commands=tuple(
                tuple(str(tok) for tok in cmd) for cmd in raw.get("deploy_commands", ())
            ),
            release_commands=tuple(
                tuple(str(tok) for tok in cmd)
                for cmd in raw.get("release_commands", ())
            ),
            source_path=str(policy_file),
        )
    target = (
        product_part_file
        if product_part_file is not None
        else _discover_product_part_file(repo)
    )
    if target is None or not target.exists():
        return ProductPartPolicy()
    return parse_product_part_text(
        target.read_text(encoding="utf-8"),
        source_path=str(target),
    )


@dataclass(frozen=True)
class CommitResult:
    """Result of one atomic commit."""

    commit_sha: str
    staged_paths: tuple[str, ...]
    message_file: str
    verification_state: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "commit_sha": self.commit_sha,
            "staged_paths": list(self.staged_paths),
            "message_file": self.message_file,
            "verification_state": self.verification_state,
        }


def commit_atomic(
    repo: Path,
    *,
    paths: Sequence[str],
    message: str,
    verification_state: str,
    scratch_dir: Path,
    no_verify: bool = False,
    runner: CommandRunner = default_runner,
) -> CommitResult:
    """Stage explicit paths for one concern and commit via scratch message file."""
    if no_verify:
        raise ApplyError("bypassing commit hooks with --no-verify is forbidden")
    cleaned_paths = tuple(p.strip() for p in paths if p.strip())
    if not cleaned_paths:
        raise ApplyError("at least one explicit path is required for atomic commit")
    for path_item in cleaned_paths:
        if path_item in {".", "-A", "--all", "*"}:
            raise ApplyError(
                f"broad staging selector {path_item!r} is forbidden; name explicit paths"
            )
    stripped_msg = message.strip()
    if not stripped_msg:
        raise ApplyError("commit message must be non-empty")
    first_line = stripped_msg.splitlines()[0]
    if _CONVENTIONAL_SUBJECT_RE.match(first_line) is None:
        raise ApplyError(
            f"commit subject {first_line!r} does not follow Conventional Commits"
        )
    identity_hit = _contains_agent_identity(stripped_msg)
    if identity_hit is not None:
        raise ApplyError(
            f"commit message must not contain agent, model, or attribution marker {identity_hit!r}"
        )
    if not verification_state.strip():
        raise ApplyError("verification_state must be recorded on commit")

    to_add = _paths_to_add(repo, cleaned_paths, runner=runner)
    if to_add:
        add_proc = _git(["add", "--", *to_add], repo=repo, runner=runner)
        if add_proc.returncode != 0:
            detail = (add_proc.stderr or add_proc.stdout).strip()
            raise ApplyError(f"git add failed: {detail}")

    msg_file = write_payload_file(
        scratch_dir, "commit-message.txt", stripped_msg + "\n"
    )
    commit_proc = _git(["commit", "-F", str(msg_file)], repo=repo, runner=runner)
    if commit_proc.returncode != 0:
        detail = (commit_proc.stderr or commit_proc.stdout).strip()
        raise ApplyError(f"git commit failed: {detail}")

    commit_sha = _git_checked(["rev-parse", "HEAD"], repo=repo, runner=runner).strip()
    committed_raw = _git_checked(
        ["diff-tree", "--no-commit-id", "--name-only", "-r", commit_sha],
        repo=repo,
        runner=runner,
    )
    committed_paths = tuple(
        line.strip() for line in committed_raw.splitlines() if line.strip()
    )
    return CommitResult(
        commit_sha=commit_sha,
        staged_paths=committed_paths or cleaned_paths,
        message_file=str(msg_file),
        verification_state=verification_state.strip(),
    )


@dataclass(frozen=True)
class SyncResult:
    """Result of bringing a branch or detached HEAD current with its base."""

    status: str  # "already_current" | "rebased" | "merged" | "conflict" | "dirty_tree" | "git_failure"
    strategy: str
    target_ref: str
    before_head: str
    after_head: str
    preservation_proof: str
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "strategy": self.strategy,
            "target_ref": self.target_ref,
            "before_head": self.before_head,
            "after_head": self.after_head,
            "preservation_proof": self.preservation_proof,
            "detail": self.detail,
        }


def sync_base(
    repo: Path,
    *,
    base_branch: str | None = None,
    remote: str = "origin",
    product_part_file: Path | None = None,
    policy: ProductPartPolicy | None = None,
    runner: CommandRunner = default_runner,
) -> SyncResult:
    """Bring the current branch or clean detached HEAD current without reset or stash."""
    resolved_policy = (
        policy
        if policy is not None
        else load_product_part_policy(repo, product_part_file=product_part_file)
    )
    resolved_base = (
        base_branch if base_branch is not None else resolved_policy.default_branch
    )
    target_ref = f"{remote}/{resolved_base}"

    head_proc = _git(["rev-parse", "HEAD"], repo=repo, runner=runner)
    if head_proc.returncode != 0:
        detail = (head_proc.stderr or head_proc.stdout).strip()
        return SyncResult(
            status="git_failure",
            strategy=resolved_policy.sync_strategy,
            target_ref=target_ref,
            before_head="",
            after_head="",
            preservation_proof="HEAD could not be resolved; no mutation attempted",
            detail=detail,
        )
    before_head = head_proc.stdout.strip()

    status_proc = _git(["status", "--porcelain"], repo=repo, runner=runner)
    if status_proc.returncode != 0:
        detail = (status_proc.stderr or status_proc.stdout).strip()
        return SyncResult(
            status="git_failure",
            strategy=resolved_policy.sync_strategy,
            target_ref=target_ref,
            before_head=before_head,
            after_head=before_head,
            preservation_proof=f"HEAD preserved at {before_head}; git status failed before any write",
            detail=detail,
        )
    if status_proc.stdout.strip():
        return SyncResult(
            status="dirty_tree",
            strategy=resolved_policy.sync_strategy,
            target_ref=target_ref,
            before_head=before_head,
            after_head=before_head,
            preservation_proof=f"uncommitted changes untouched; HEAD preserved at {before_head} without git stash or git reset",
            detail=status_proc.stdout.strip(),
        )

    fetch_proc = _git(["fetch", remote, resolved_base], repo=repo, runner=runner)
    if fetch_proc.returncode != 0:
        detail = (fetch_proc.stderr or fetch_proc.stdout).strip()
        return SyncResult(
            status="git_failure",
            strategy=resolved_policy.sync_strategy,
            target_ref=target_ref,
            before_head=before_head,
            after_head=before_head,
            preservation_proof=f"fetch failed before any local update; HEAD preserved at {before_head}",
            detail=detail,
        )

    target_proc = _git(["rev-parse", target_ref], repo=repo, runner=runner)
    if target_proc.returncode != 0:
        detail = (target_proc.stderr or target_proc.stdout).strip()
        return SyncResult(
            status="git_failure",
            strategy=resolved_policy.sync_strategy,
            target_ref=target_ref,
            before_head=before_head,
            after_head=before_head,
            preservation_proof=f"target ref {target_ref} unresolved; HEAD preserved at {before_head}",
            detail=detail,
        )
    target_sha = target_proc.stdout.strip()

    ancestor_proc = _git(
        ["merge-base", "--is-ancestor", target_sha, before_head],
        repo=repo,
        runner=runner,
    )
    if ancestor_proc.returncode == 0:
        return SyncResult(
            status="already_current",
            strategy=resolved_policy.sync_strategy,
            target_ref=target_ref,
            before_head=before_head,
            after_head=before_head,
            preservation_proof=f"{target_ref} ({target_sha}) is already an ancestor of {before_head}",
        )

    sym_proc = _git(["symbolic-ref", "-q", "--short", "HEAD"], repo=repo, runner=runner)
    is_attached = sym_proc.returncode == 0 and bool(sym_proc.stdout.strip())
    branch_name = sym_proc.stdout.strip() if is_attached else ""

    if not is_attached:
        ff_check = _git(
            ["merge-base", "--is-ancestor", before_head, target_sha],
            repo=repo,
            runner=runner,
        )
        if ff_check.returncode != 0:
            return SyncResult(
                status="conflict",
                strategy="fast-forward-detach",
                target_ref=target_ref,
                before_head=before_head,
                after_head=before_head,
                preservation_proof=f"detached HEAD {before_head} has commits absent from {target_ref} ({target_sha}); left untouched",
                detail="detached HEAD is not fast-forwardable",
            )
        detach_proc = _git(["switch", "--detach", target_ref], repo=repo, runner=runner)
        if detach_proc.returncode != 0:
            detail = (detach_proc.stderr or detach_proc.stdout).strip()
            return SyncResult(
                status="git_failure",
                strategy="fast-forward-detach",
                target_ref=target_ref,
                before_head=before_head,
                after_head=before_head,
                preservation_proof=f"detach failed; HEAD preserved at {before_head}",
                detail=detail,
            )
        after_head = _git_checked(
            ["rev-parse", "HEAD"], repo=repo, runner=runner
        ).strip()
        return SyncResult(
            status="rebased",
            strategy="fast-forward-detach",
            target_ref=target_ref,
            before_head=before_head,
            after_head=after_head,
            preservation_proof=f"detached HEAD fast-forwarded from {before_head} to {after_head} via git switch --detach; prior commit remains an ancestor",
        )

    if resolved_policy.sync_strategy == "merge":
        merge_proc = _git(["merge", "--no-edit", target_ref], repo=repo, runner=runner)
        if merge_proc.returncode == 0:
            after_head = _git_checked(
                ["rev-parse", "HEAD"], repo=repo, runner=runner
            ).strip()
            return SyncResult(
                status="merged",
                strategy="merge",
                target_ref=target_ref,
                before_head=before_head,
                after_head=after_head,
                preservation_proof=f"branch {branch_name} merged {target_ref} ({target_sha}) onto {before_head} -> {after_head}; original head preserved as first parent",
            )
        _git(["merge", "--abort"], repo=repo, runner=runner)
        restored = _git_checked(["rev-parse", "HEAD"], repo=repo, runner=runner).strip()
        return SyncResult(
            status="conflict",
            strategy="merge",
            target_ref=target_ref,
            before_head=before_head,
            after_head=restored,
            preservation_proof=f"merge conflicted and aborted cleanly; branch {branch_name} preserved at {restored}",
            detail=(merge_proc.stderr or merge_proc.stdout).strip(),
        )

    rebase_proc = _git(["rebase", target_ref], repo=repo, runner=runner)
    if rebase_proc.returncode == 0:
        after_head = _git_checked(
            ["rev-parse", "HEAD"], repo=repo, runner=runner
        ).strip()
        return SyncResult(
            status="rebased",
            strategy="rebase",
            target_ref=target_ref,
            before_head=before_head,
            after_head=after_head,
            preservation_proof=f"branch {branch_name} rebased from {before_head} onto {target_ref} ({target_sha}) -> {after_head}; original head preserved in reflog",
        )
    _git(["rebase", "--abort"], repo=repo, runner=runner)
    restored = _git_checked(["rev-parse", "HEAD"], repo=repo, runner=runner).strip()
    return SyncResult(
        status="conflict",
        strategy="rebase",
        target_ref=target_ref,
        before_head=before_head,
        after_head=restored,
        preservation_proof=f"rebase conflicted and aborted cleanly; branch {branch_name} preserved at {restored}",
        detail=(rebase_proc.stderr or rebase_proc.stdout).strip(),
    )


@dataclass(frozen=True)
class PullRequestResult:
    """Result of pushing a branch, opening a ready PR, and watching checks."""

    pr_url: str
    branch: str
    base_branch: str
    push_refspec: str
    body_file: str
    checks_exit_code: int
    checks_output: str
    gates_passed: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "pr_url": self.pr_url,
            "branch": self.branch,
            "base_branch": self.base_branch,
            "push_refspec": self.push_refspec,
            "body_file": self.body_file,
            "checks_exit_code": self.checks_exit_code,
            "checks_output": self.checks_output,
            "gates_passed": list(self.gates_passed),
        }


def open_and_watch_pr(
    repo: Path,
    *,
    branch: str,
    base_branch: str | None = None,
    title: str,
    body: str,
    verification_readiness_passed: bool,
    pr_target: str,
    push_target: str,
    has_write_permission: bool,
    scratch_dir: Path,
    product_part_file: Path | None = None,
    policy: ProductPartPolicy | None = None,
    runner: CommandRunner = default_runner,
) -> PullRequestResult:
    """Push with explicit refspec, open a ready PR via body file, and watch checks once."""
    if not verification_readiness_passed:
        raise ApplyError(
            "VERIFICATION_READINESS must pass before opening a pull request"
        )
    if not pr_target.strip() or pr_target.strip() != push_target.strip():
        raise ApplyError(
            f"pr_target ({pr_target!r}) must match push_target ({push_target!r})"
        )
    if not has_write_permission:
        raise ApplyError(f"write permission required on push target {push_target!r}")
    if any(ch in title for ch in _UNSAFE_INLINE_CHARS):
        raise ApplyError(
            "pull request title must be single-line plain text without quotes or shell metacharacters"
        )
    for field_name, content in (("title", title), ("body", body)):
        hit = _contains_agent_identity(content)
        if hit is not None:
            raise ApplyError(f"pull request {field_name} must not contain {hit!r}")

    resolved_policy = (
        policy
        if policy is not None
        else load_product_part_policy(repo, product_part_file=product_part_file)
    )
    resolved_base = (
        base_branch if base_branch is not None else resolved_policy.default_branch
    )
    push_refspec = f"HEAD:refs/heads/{branch}"

    push_proc = _git(["push", "-u", "origin", push_refspec], repo=repo, runner=runner)
    if push_proc.returncode != 0:
        detail = (push_proc.stderr or push_proc.stdout).strip()
        raise ApplyError(f"git push failed: {detail}")

    body_file = write_payload_file(scratch_dir, "pr-body.md", body.strip() + "\n")
    pr_proc = invoke_command(
        [
            "gh",
            "pr",
            "create",
            "--repo",
            pr_target,
            "--base",
            resolved_base,
            "--head",
            branch,
            "--title",
            title.strip(),
            "--body-file",
            str(body_file),
        ],
        runner=runner,
        cwd=repo,
    )
    if pr_proc.returncode != 0:
        detail = (pr_proc.stderr or pr_proc.stdout).strip()
        raise ApplyError(f"gh pr create failed: {detail}")
    pr_url = (
        pr_proc.stdout.strip().splitlines()[-1].strip()
        if pr_proc.stdout.strip()
        else ""
    )
    if not pr_url:
        raise ApplyError("gh pr create returned no pull request URL")

    watch_proc = invoke_command(
        ["gh", "pr", "checks", pr_url, "--repo", pr_target, "--watch"],
        runner=runner,
        cwd=repo,
    )
    return PullRequestResult(
        pr_url=pr_url,
        branch=branch,
        base_branch=resolved_base,
        push_refspec=push_refspec,
        body_file=str(body_file),
        checks_exit_code=watch_proc.returncode,
        checks_output=(watch_proc.stdout or watch_proc.stderr).strip(),
        gates_passed=("VERIFICATION_READINESS",),
    )


@dataclass(frozen=True)
class UnrelatedDefect:
    """Standing defect unrelated to the current Changeset recorded in an owning Node's ISSUES.md."""

    node_dir: str
    title: str
    evidence: str
    impact: str
    settlement_condition: str


@dataclass(frozen=True)
class VerificationReadinessInput:
    """Inputs evaluated at the VERIFICATION_READINESS gate."""

    validate_passed: bool
    drift_checks_passed: bool = True
    decision_audits_passed: bool = True
    probes_attested: bool = True
    tests_passed: bool = True
    evidence_audits_passed: bool = True
    edited_linked_assertion: bool = False
    product_or_outcome_change: bool = False


@dataclass(frozen=True)
class MergeReadinessInput:
    """Inputs evaluated at the MERGE_READINESS gate."""

    checks: Mapping[str, str]  # check name -> "passed" | "failing" | "pending"
    review_approved: bool = False
    review_head_sha: str | None = None
    override_run_token: str | None = None
    live_head_sha: str | None = None
    pr_state: str = "OPEN"
    mergeable: bool = True


@dataclass(frozen=True)
class MergeGateResult:
    """Outcome of running the four integration gates in order."""

    status: str  # "merged" | "blocked"
    gates_passed: tuple[str, ...]
    blocked_gate: str | None
    least_malleability: str
    merge_transport: str
    merge_method: str
    merge_commit: str | None
    recorded_issues: tuple[str, ...]
    partial: bool
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "gates_passed": list(self.gates_passed),
            "blocked_gate": self.blocked_gate,
            "least_malleability": self.least_malleability,
            "merge_transport": self.merge_transport,
            "merge_method": self.merge_method,
            "merge_commit": self.merge_commit,
            "recorded_issues": list(self.recorded_issues),
            "partial": self.partial,
            "reasons": list(self.reasons),
        }


def list_pr_checks_bounded(
    owner: str,
    repo_name: str,
    pr_number: int,
    *,
    max_pages: int = DEFAULT_MAX_PAGES,
    scratch_dir: Path | None = None,
    runner: CommandRunner = default_runner,
    cwd: Path | None = None,
) -> tuple[dict[str, str], bool]:
    """Read paginated PR status checks with an explicit page bound and partial reporting."""
    query = (
        "query($owner: String!, $name: String!, $number: Int!, $cursor: String) {"
        " repository(owner: $owner, name: $name) {"
        "  pullRequest(number: $number) {"
        "   commits(last: 1) { nodes { commit { statusCheckRollup {"
        "    contexts(first: 100, after: $cursor) {"
        "     pageInfo { hasNextPage endCursor }"
        "     nodes { ... on CheckRun { name status conclusion } }"
        "    }"
        "   } } } }"
        "  }"
        " }"
        "}"
    )

    def _extract(payload: Mapping[str, Any]) -> GraphQLPage:
        repo_obj = payload.get("data", {}).get("repository", {})
        pr_obj = repo_obj.get("pullRequest", {})
        commit_nodes = pr_obj.get("commits", {}).get("nodes", [])
        if not commit_nodes:
            return GraphQLPage(items=(), has_next_page=False, end_cursor=None)
        rollup = commit_nodes[0].get("commit", {}).get("statusCheckRollup") or {}
        contexts = rollup.get("contexts") or {}
        page_info = contexts.get("pageInfo") or {}
        nodes = tuple(n for n in contexts.get("nodes", ()) if isinstance(n, dict))
        return GraphQLPage(
            items=nodes,
            has_next_page=bool(page_info.get("hasNextPage", False)),
            end_cursor=page_info.get("endCursor"),
        )

    result = graphql_paginate(
        query,
        extract_page=_extract,
        variables={"owner": owner, "name": repo_name, "number": pr_number},
        max_pages=max_pages,
        scratch_dir=scratch_dir,
        runner=runner,
        cwd=cwd,
    )
    checks: dict[str, str] = {}
    for item in result.items:
        name = str(item.get("name", "")).strip()
        if not name:
            continue
        status = str(item.get("status", "")).upper()
        conclusion = str(item.get("conclusion", "")).upper()
        if status != "COMPLETED":
            checks[name] = "pending"
        elif conclusion == "SKIPPED":
            checks[name] = "skipped"
        elif conclusion in {"SUCCESS", "NEUTRAL"}:
            checks[name] = "passed"
        else:
            checks[name] = "failing"
    return checks, result.partial


def format_stand_in_request_comment(trigger: str, head_sha: str) -> str:
    """Format the stand-in review request comment from the parsed trigger and full head SHA."""
    return (
        f"{trigger} please review head {head_sha} and end with "
        f"`No blocking finding at {head_sha}` alone on a line if there are no blocking findings."
    )


def _resolve_pr_number(pr_ref: str, pr_number: int | None) -> int | None:
    if pr_number is not None:
        return pr_number
    cleaned = pr_ref.strip().lstrip("#")
    if cleaned.isdigit():
        return int(cleaned)
    match = re.search(r"/pull/(\d+)(?:[/?#].*)?$", pr_ref.strip())
    if match is not None:
        return int(match.group(1))
    return None


def list_pr_comments_bounded(
    owner: str,
    repo_name: str,
    pr_number: int,
    *,
    max_pages: int = DEFAULT_MAX_PAGES,
    scratch_dir: Path | None = None,
    runner: CommandRunner = default_runner,
    cwd: Path | None = None,
) -> tuple[tuple[dict[str, Any], ...], bool]:
    """Read paginated PR issue comments with an explicit page bound and partial reporting."""
    query = (
        "query($owner: String!, $name: String!, $number: Int!, $cursor: String) {"
        " repository(owner: $owner, name: $name) {"
        "  pullRequest(number: $number) {"
        "   comments(first: 100, after: $cursor) {"
        "    pageInfo { hasNextPage endCursor }"
        "    nodes { body author { __typename login } }"
        "   }"
        "  }"
        " }"
        "}"
    )

    def _extract(payload: Mapping[str, Any]) -> GraphQLPage:
        repo_obj = payload.get("data", {}).get("repository", {})
        pr_obj = repo_obj.get("pullRequest", {})
        comments = pr_obj.get("comments") or {}
        page_info = comments.get("pageInfo") or {}
        nodes = tuple(n for n in comments.get("nodes", ()) if isinstance(n, dict))
        return GraphQLPage(
            items=nodes,
            has_next_page=bool(page_info.get("hasNextPage", False)),
            end_cursor=page_info.get("endCursor"),
        )

    result = graphql_paginate(
        query,
        extract_page=_extract,
        variables={"owner": owner, "name": repo_name, "number": pr_number},
        max_pages=max_pages,
        scratch_dir=scratch_dir,
        runner=runner,
        cwd=cwd,
    )
    return result.items, result.partial


def get_workflow_run_conclusion(
    owner: str,
    repo_name: str,
    run_id: str,
    *,
    runner: CommandRunner = default_runner,
    cwd: Path | None = None,
) -> str | None:
    """Read one workflow run's conclusion via gh api."""
    proc = invoke_command(
        ["gh", "api", f"repos/{owner}/{repo_name}/actions/runs/{run_id}"],
        runner=runner,
        cwd=cwd,
    )
    if proc.returncode != 0:
        return None
    try:
        parsed = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, Mapping):
        return None
    conclusion = parsed.get("conclusion")
    if conclusion is None:
        return None
    return str(conclusion).strip().lower()


def _is_stand_in_app_author(author: Any) -> bool:
    if not isinstance(author, Mapping):
        return False
    login = str(author.get("login", "")).strip().lower()
    if login not in _STAND_IN_APP_LOGINS:
        return False
    typename = str(author.get("__typename", author.get("type", ""))).strip()
    if typename:
        return typename.lower() == "bot"
    return login == "claude[bot]"


def _comment_holds_standalone_verdict_line(body: str, head_sha: str) -> bool:
    if _FULL_SHA_RE.match(head_sha) is None:
        return False
    expected_sha = head_sha.lower()
    prefix = "No blocking finding at "
    in_fence_char: str | None = None
    in_fence_len = 0
    for line in body.splitlines():
        fence_match = _FENCE_RE.match(line)
        if fence_match is not None:
            marker = fence_match.group(1)
            if in_fence_char is None:
                in_fence_char = marker[0]
                in_fence_len = len(marker)
            elif marker[0] == in_fence_char and len(marker) >= in_fence_len:
                in_fence_char = None
                in_fence_len = 0
            continue
        if in_fence_char is not None:
            continue
        stripped_right = line.rstrip(" \t")
        if stripped_right.startswith("    "):
            continue
        candidate = stripped_right.lstrip(" ")
        if candidate.startswith(prefix):
            sha_part = candidate[len(prefix) :]
            if len(sha_part) == 40 and sha_part.lower() == expected_sha:
                return True
    return False


def _extract_own_view_job_run_id(body: str, owner: str, repo_name: str) -> str | None:
    in_fence_char: str | None = None
    in_fence_len = 0
    for line in body.splitlines():
        fence_match = _FENCE_RE.match(line)
        if fence_match is not None:
            marker = fence_match.group(1)
            if in_fence_char is None:
                in_fence_char = marker[0]
                in_fence_len = len(marker)
            elif marker[0] == in_fence_char and len(marker) >= in_fence_len:
                in_fence_char = None
                in_fence_len = 0
            continue
        if in_fence_char is not None:
            continue
        if line.lstrip().startswith(">"):
            continue
        link_match = _VIEW_JOB_LINK_RE.search(line)
        if link_match is not None:
            link_owner, link_repo, run_id = link_match.groups()
            if (
                link_owner.lower() == owner.lower()
                and link_repo.lower() == repo_name.lower()
            ):
                return run_id
            return None
    return None


def _has_valid_stand_in_review(
    comments: Sequence[Mapping[str, Any]],
    *,
    owner: str,
    repo_name: str,
    head_sha: str,
    runner: CommandRunner,
    cwd: Path,
) -> bool:
    for comment in comments:
        if not _is_stand_in_app_author(comment.get("author")):
            continue
        body = str(comment.get("body", ""))
        if not _comment_holds_standalone_verdict_line(body, head_sha):
            continue
        run_id = _extract_own_view_job_run_id(body, owner, repo_name)
        if run_id is None:
            continue
        conclusion = get_workflow_run_conclusion(
            owner,
            repo_name,
            run_id,
            runner=runner,
            cwd=cwd,
        )
        if conclusion == "success":
            return True
    return False


def _record_unrelated_defects(
    repo: Path,
    defects: Sequence[UnrelatedDefect],
) -> tuple[str, ...]:
    recorded: list[str] = []
    for defect in defects:
        issues_path = repo / defect.node_dir / "ISSUES.md"
        issues_path.parent.mkdir(parents=True, exist_ok=True)
        existing = (
            issues_path.read_text(encoding="utf-8")
            if issues_path.exists()
            else "# Issues\n"
        )
        entry = (
            f"\n## {defect.title}\n\n"
            f"- Evidence: {defect.evidence}\n"
            f"- Impact: {defect.impact}\n"
            f"- Settlement condition: {defect.settlement_condition}\n"
        )
        issues_path.write_text(existing.rstrip() + "\n" + entry, encoding="utf-8")
        recorded.append(str(issues_path.relative_to(repo)))
    return tuple(recorded)


def _requires_review(
    least_malleability: str,
    verification_readiness: VerificationReadinessInput,
    policy: ProductPartPolicy,
) -> bool:
    if verification_readiness.edited_linked_assertion:
        return True
    if verification_readiness.product_or_outcome_change:
        return True
    if least_malleability in {"verification", "implementation"}:
        return True
    return bool(policy.required_reviews)


def merge_through_gates(
    repo: Path,
    *,
    pr_ref: str,
    pr_target: str,
    head_sha: str,
    least_malleability: str,
    verification_readiness: VerificationReadinessInput,
    merge_readiness: MergeReadinessInput,
    product_part_file: Path | None = None,
    policy: ProductPartPolicy | None = None,
    unrelated_defects: Sequence[UnrelatedDefect] = (),
    query_live_checks: bool = False,
    pr_number: int | None = None,
    max_pages: int = DEFAULT_MAX_PAGES,
    scratch_dir: Path | None = None,
    runner: CommandRunner = default_runner,
) -> MergeGateResult:
    """Pass VERIFICATION_READINESS, MERGE_READINESS, DEPLOYMENT_READINESS, and RELEASE_READINESS in order."""
    malleability = least_malleability.strip().lower()
    if malleability not in MALLEABILITY_LEVELS:
        raise ApplyError(
            f"invalid least_malleability {least_malleability!r}; expected one of {', '.join(sorted(MALLEABILITY_LEVELS))}"
        )
    resolved_policy = (
        policy
        if policy is not None
        else load_product_part_policy(repo, product_part_file=product_part_file)
    )

    recorded_issues = _record_unrelated_defects(repo, unrelated_defects)

    # Gate 1: VERIFICATION_READINESS
    vr_reasons: list[str] = []
    if not verification_readiness.validate_passed:
        vr_reasons.append("Validate failed")
    if not verification_readiness.drift_checks_passed:
        vr_reasons.append("generated-text drift check failed")
    if not verification_readiness.decision_audits_passed:
        vr_reasons.append("required Decision Record audit not approved")
    if malleability == "spec":
        if not verification_readiness.probes_attested:
            vr_reasons.append("Attested Probe results missing for Spec-Malleable Node")
    elif malleability == "verification":
        if not verification_readiness.tests_passed:
            vr_reasons.append("required Tests failed for Verification-Malleable Node")
    elif malleability == "implementation":
        if not verification_readiness.tests_passed:
            vr_reasons.append("required Tests failed for Implementation-Malleable Node")
        if not verification_readiness.evidence_audits_passed:
            vr_reasons.append(
                "Evidence Audits not approved for Implementation-Malleable Node"
            )

    if vr_reasons:
        return MergeGateResult(
            status="blocked",
            gates_passed=(),
            blocked_gate="VERIFICATION_READINESS",
            least_malleability=malleability,
            merge_transport=resolved_policy.merge_transport,
            merge_method=resolved_policy.merge_method,
            merge_commit=None,
            recorded_issues=recorded_issues,
            partial=False,
            reasons=tuple(vr_reasons),
        )

    # Gate 2: MERGE_READINESS
    checks_map: dict[str, str] = dict(merge_readiness.checks)
    partial = False
    if query_live_checks and pr_number is not None and "/" in pr_target:
        owner, repo_name = pr_target.split("/", 1)
        live_checks, partial = list_pr_checks_bounded(
            owner,
            repo_name,
            pr_number,
            max_pages=max_pages,
            scratch_dir=scratch_dir,
            runner=runner,
            cwd=repo,
        )
        checks_map.update(live_checks)

    mr_reasons: list[str] = []
    if partial:
        mr_reasons.append(
            f"check listing hit page bound ({max_pages}); partial check state refused"
        )

    resolved_pr_number = _resolve_pr_number(pr_ref, pr_number)
    cached_comments: tuple[dict[str, Any], ...] | None = None
    comments_partial = False

    def _load_stand_in_comments() -> tuple[tuple[dict[str, Any], ...], bool]:
        nonlocal cached_comments, comments_partial
        if cached_comments is not None:
            return cached_comments, comments_partial
        if resolved_pr_number is None or "/" not in pr_target:
            cached_comments = ()
            comments_partial = False
            return cached_comments, comments_partial
        owner, repo_name = pr_target.split("/", 1)
        cached_comments, comments_partial = list_pr_comments_bounded(
            owner,
            repo_name,
            resolved_pr_number,
            max_pages=max_pages,
            scratch_dir=scratch_dir,
            runner=runner,
            cwd=repo,
        )
        return cached_comments, comments_partial

    for check_name in resolved_policy.required_checks:
        state = checks_map.get(check_name, "missing").strip().lower()
        if state == "passed":
            continue
        if state == "skipped":
            stand_in_trigger = resolved_policy.stand_in_for(check_name)
            if stand_in_trigger is None:
                mr_reasons.append(f"required check {check_name!r} is skipped")
                continue
            request_comment = format_stand_in_request_comment(
                stand_in_trigger, head_sha
            )
            if resolved_pr_number is None or "/" not in pr_target:
                mr_reasons.append(
                    f"required check {check_name!r} is skipped without a valid "
                    f"{stand_in_trigger} stand-in review; post request comment: {request_comment}"
                )
                continue
            comments, c_partial = _load_stand_in_comments()
            if c_partial:
                partial = True
                mr_reasons.append(
                    f"comment listing hit page bound ({max_pages}) while verifying "
                    f"{stand_in_trigger} stand-in review for {check_name!r}; "
                    f"post request comment: {request_comment}"
                )
                continue
            owner, repo_name = pr_target.split("/", 1)
            if not _has_valid_stand_in_review(
                comments,
                owner=owner,
                repo_name=repo_name,
                head_sha=head_sha,
                runner=runner,
                cwd=repo,
            ):
                mr_reasons.append(
                    f"required check {check_name!r} is skipped without a valid "
                    f"{stand_in_trigger} stand-in review; post request comment: {request_comment}"
                )
            continue
        mr_reasons.append(f"required check {check_name!r} is {state}")

    if resolved_policy.other_checks == "passed-or-skipped":
        named_checks = set(resolved_policy.required_checks)
        for check_name in sorted(checks_map.keys()):
            if check_name in named_checks:
                continue
            state = checks_map[check_name].strip().lower()
            if state not in {"passed", "skipped"}:
                mr_reasons.append(f"check {check_name!r} is {state}")

    review_needed = _requires_review(
        malleability, verification_readiness, resolved_policy
    )
    if review_needed:
        current_head_approved = (
            merge_readiness.review_approved
            and merge_readiness.review_head_sha == head_sha
        )
        has_override = bool(
            merge_readiness.override_run_token
            and merge_readiness.override_run_token.strip()
        )
        if not current_head_approved and not has_override:
            mr_reasons.append(
                f"current-head Review ({head_sha}) or recorded Override required for {malleability}-malleable Changeset"
            )

    # Mutation-point guard immediately before merge
    if merge_readiness.pr_state.upper() != "OPEN":
        mr_reasons.append(
            f"mutation-point guard: PR state is {merge_readiness.pr_state!r}, expected OPEN"
        )
    if not merge_readiness.mergeable:
        mr_reasons.append("mutation-point guard: PR is not mergeable")
    if (
        merge_readiness.live_head_sha is not None
        and merge_readiness.live_head_sha != head_sha
    ):
        mr_reasons.append(
            f"mutation-point guard: live PR head {merge_readiness.live_head_sha} differs from verified head {head_sha}"
        )

    if mr_reasons:
        return MergeGateResult(
            status="blocked",
            gates_passed=("VERIFICATION_READINESS",),
            blocked_gate="MERGE_READINESS",
            least_malleability=malleability,
            merge_transport=resolved_policy.merge_transport,
            merge_method=resolved_policy.merge_method,
            merge_commit=None,
            recorded_issues=recorded_issues,
            partial=partial,
            reasons=tuple(mr_reasons),
        )

    merge_commit: str | None = None
    if resolved_policy.merge_transport == "git-merge":
        merge_flag = (
            "--no-ff" if resolved_policy.merge_method == "merge" else "--squash"
        )
        merge_proc = _git(
            ["merge", merge_flag, "--no-edit", head_sha], repo=repo, runner=runner
        )
        if merge_proc.returncode != 0:
            detail = (merge_proc.stderr or merge_proc.stdout).strip()
            return MergeGateResult(
                status="blocked",
                gates_passed=("VERIFICATION_READINESS",),
                blocked_gate="MERGE_READINESS",
                least_malleability=malleability,
                merge_transport=resolved_policy.merge_transport,
                merge_method=resolved_policy.merge_method,
                merge_commit=None,
                recorded_issues=recorded_issues,
                partial=partial,
                reasons=(f"git merge failed: {detail}",),
            )
        merge_commit = _git_checked(
            ["rev-parse", "HEAD"], repo=repo, runner=runner
        ).strip()
    else:
        method_flag = (
            "--merge" if resolved_policy.merge_method == "merge" else "--squash"
        )
        merge_proc = invoke_command(
            [
                "gh",
                "pr",
                "merge",
                pr_ref,
                "--repo",
                pr_target,
                method_flag,
                "--match-head-commit",
                head_sha,
            ],
            runner=runner,
            cwd=repo,
        )
        if merge_proc.returncode != 0:
            detail = (merge_proc.stderr or merge_proc.stdout).strip()
            return MergeGateResult(
                status="blocked",
                gates_passed=("VERIFICATION_READINESS",),
                blocked_gate="MERGE_READINESS",
                least_malleability=malleability,
                merge_transport=resolved_policy.merge_transport,
                merge_method=resolved_policy.merge_method,
                merge_commit=None,
                recorded_issues=recorded_issues,
                partial=partial,
                reasons=(f"gh pr merge failed: {detail}",),
            )
        merge_commit = (
            merge_proc.stdout.strip().splitlines()[-1].strip()
            if merge_proc.stdout.strip()
            else head_sha
        )

    # Gate 3: DEPLOYMENT_READINESS
    for cmd in resolved_policy.deploy_commands:
        dep_proc = invoke_command(cmd, runner=runner, cwd=repo)
        if dep_proc.returncode != 0:
            detail = (dep_proc.stderr or dep_proc.stdout).strip()
            return MergeGateResult(
                status="blocked",
                gates_passed=("VERIFICATION_READINESS", "MERGE_READINESS"),
                blocked_gate="DEPLOYMENT_READINESS",
                least_malleability=malleability,
                merge_transport=resolved_policy.merge_transport,
                merge_method=resolved_policy.merge_method,
                merge_commit=merge_commit,
                recorded_issues=recorded_issues,
                partial=partial,
                reasons=(f"deploy step {' '.join(cmd)} failed: {detail}",),
            )

    # Gate 4: RELEASE_READINESS
    for cmd in resolved_policy.release_commands:
        rel_proc = invoke_command(cmd, runner=runner, cwd=repo)
        if rel_proc.returncode != 0:
            detail = (rel_proc.stderr or rel_proc.stdout).strip()
            return MergeGateResult(
                status="blocked",
                gates_passed=(
                    "VERIFICATION_READINESS",
                    "MERGE_READINESS",
                    "DEPLOYMENT_READINESS",
                ),
                blocked_gate="RELEASE_READINESS",
                least_malleability=malleability,
                merge_transport=resolved_policy.merge_transport,
                merge_method=resolved_policy.merge_method,
                merge_commit=merge_commit,
                recorded_issues=recorded_issues,
                partial=partial,
                reasons=(f"release step {' '.join(cmd)} failed: {detail}",),
            )

    return MergeGateResult(
        status="merged",
        gates_passed=FOUR_GATES,
        blocked_gate=None,
        least_malleability=malleability,
        merge_transport=resolved_policy.merge_transport,
        merge_method=resolved_policy.merge_method,
        merge_commit=merge_commit,
        recorded_issues=recorded_issues,
        partial=partial,
        reasons=(),
    )


@dataclass(frozen=True)
class SubsectionCheckSpec:
    """Declarative operations of one Declarations subsection checked against Base and default branch."""

    path: str
    operation: str = "edit"  # "edit" | "new" | "delete" | "move" | "replace"
    rename_to: str | None = None
    expected_malleability: str | None = None
    added_slugs: tuple[str, ...] = ()
    removed_slugs: tuple[str, ...] = ()
    added_headings: tuple[str, ...] = ()
    removed_headings: tuple[str, ...] = ()
    removed_lines: tuple[str, ...] = ()
    context_lines: tuple[str, ...] = ()
    infrastructure_nodes: tuple[str, ...] = ()


@dataclass(frozen=True)
class ChangeApplicationRecord:
    """Change metadata and Declarations checked by apply check."""

    change_id: str
    base_commit: str
    record_revision: str
    audited_revision: str
    reviewed_revision: str | None = None
    open_blockers: tuple[str, ...] = ()
    blocking_builder_nodes: tuple[str, ...] = ()
    subsections: tuple[SubsectionCheckSpec, ...] = ()


@dataclass(frozen=True)
class ApplicationCheckResult:
    """Result of running the Application check against the current default branch."""

    change_id: str
    status: str  # "passed" | "waiting_on_blockers" | "drifted"
    recommended_maturity: str  # "Applicable" | "Sliced"
    lower_to_sliced: bool
    findings: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "change_id": self.change_id,
            "status": self.status,
            "recommended_maturity": self.recommended_maturity,
            "lower_to_sliced": self.lower_to_sliced,
            "findings": list(self.findings),
        }


def _git_show_optional(
    repo: Path,
    ref: str,
    rel_path: str,
    *,
    runner: CommandRunner,
) -> str | None:
    proc = _git(["show", f"{ref}:{rel_path}"], repo=repo, runner=runner)
    if proc.returncode != 0:
        return None
    return proc.stdout


def _extract_malleability(spec_text: str) -> str:
    match = re.search(r"^\s*malleability:\s*([a-zA-Z]+)\s*$", spec_text, re.MULTILINE)
    if match is None:
        return "implementation"
    return match.group(1).strip().lower()


def _has_slug(spec_text: str, slug: str) -> bool:
    pattern = re.compile(
        rf"^\s*-\s+(?:\[{re.escape(slug)}\]\([^)]+\)|{re.escape(slug)}):",
        re.MULTILINE,
    )
    return pattern.search(spec_text) is not None


def _node_is_passing(
    repo: Path,
    default_branch: str,
    node_path: str,
    *,
    runner: CommandRunner,
) -> bool:
    status_rel = f"{node_path.rstrip('/')}/spx.status.json"
    content = _git_show_optional(repo, default_branch, status_rel, runner=runner)
    if content is None:
        return False
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        return False
    return (
        isinstance(parsed, Mapping)
        and str(parsed.get("state", "")).lower() == "passing"
    )


def run_application_check(
    repo: Path,
    *,
    record: ChangeApplicationRecord,
    default_branch: str = "main",
    runner: CommandRunner = default_runner,
) -> ApplicationCheckResult:
    """Run the Application check against the current default branch."""
    if record.open_blockers:
        return ApplicationCheckResult(
            change_id=record.change_id,
            status="waiting_on_blockers",
            recommended_maturity="Applicable",
            lower_to_sliced=False,
            findings=tuple(
                f"open blocking Change: {blk}" for blk in record.open_blockers
            ),
        )

    findings: list[str] = []
    base_proc = _git(
        ["rev-parse", "--verify", f"{record.base_commit}^{{commit}}"],
        repo=repo,
        runner=runner,
    )
    if base_proc.returncode != 0:
        findings.append(f"Base commit {record.base_commit!r} does not resolve")

    if record.record_revision != record.audited_revision:
        findings.append(
            f"record revision {record.record_revision!r} differs from audited revision {record.audited_revision!r}"
        )
    if (
        record.reviewed_revision is not None
        and record.record_revision != record.reviewed_revision
    ):
        findings.append(
            f"record revision {record.record_revision!r} differs from Operator-reviewed revision {record.reviewed_revision!r}"
        )

    if findings:
        return ApplicationCheckResult(
            change_id=record.change_id,
            status="drifted",
            recommended_maturity="Sliced",
            lower_to_sliced=True,
            findings=tuple(findings),
        )

    created_earlier: set[str] = set()
    builder_nodes = set(record.blocking_builder_nodes)

    for sub in record.subsections:
        base_text = _git_show_optional(
            repo, record.base_commit, sub.path, runner=runner
        )
        head_text = _git_show_optional(repo, default_branch, sub.path, runner=runner)

        for infra_node in sub.infrastructure_nodes:
            if infra_node in created_earlier or infra_node in builder_nodes:
                continue
            if not _node_is_passing(repo, default_branch, infra_node, runner=runner):
                findings.append(
                    f"infrastructure Node {infra_node!r} is not Passing on {default_branch}"
                )

        if sub.operation == "new":
            if head_text is not None:
                findings.append(
                    f"new file {sub.path!r} already exists on {default_branch}"
                )
            created_earlier.add(sub.path)
            continue

        if sub.operation == "delete":
            if head_text is None:
                findings.append(
                    f"deleted target {sub.path!r} is absent on {default_branch}"
                )
            elif base_text != head_text:
                findings.append(
                    f"deleted target {sub.path!r} drifted between Base and {default_branch}"
                )
            continue

        if sub.operation == "move":
            if head_text is None:
                findings.append(
                    f"move source {sub.path!r} is absent on {default_branch}"
                )
            elif base_text != head_text:
                findings.append(
                    f"move source {sub.path!r} drifted between Base and {default_branch}"
                )
            if not sub.rename_to:
                findings.append(f"move subsection {sub.path!r} missing rename_to path")
            else:
                dest_text = _git_show_optional(
                    repo, default_branch, sub.rename_to, runner=runner
                )
                if dest_text is not None:
                    findings.append(
                        f"move destination {sub.rename_to!r} already exists on {default_branch}"
                    )
                created_earlier.add(sub.rename_to)
            continue

        if sub.operation == "replace":
            if head_text is None or base_text != head_text:
                findings.append(
                    f"replaced file {sub.path!r} drifted between Base and {default_branch}"
                )
            continue

        # Default: edit
        if head_text is None and sub.path not in created_earlier:
            findings.append(f"edited target {sub.path!r} is absent on {default_branch}")
            continue
        effective_head = head_text or ""
        effective_base = base_text or ""

        if sub.expected_malleability is not None:
            base_mal = _extract_malleability(effective_base)
            head_mal = _extract_malleability(effective_head)
            if base_mal != head_mal or head_mal != sub.expected_malleability.lower():
                findings.append(
                    f"Malleability of {sub.path!r} drifted (base={base_mal}, {default_branch}={head_mal}, expected={sub.expected_malleability})"
                )

        removed_set = set(sub.removed_slugs)
        for slug in sub.added_slugs:
            if slug not in removed_set and _has_slug(effective_head, slug):
                findings.append(f"added slug {slug!r} already present in {sub.path!r}")
        for slug in sub.removed_slugs:
            if not _has_slug(effective_head, slug):
                findings.append(f"removed slug {slug!r} absent from {sub.path!r}")
        for heading in sub.added_headings:
            if heading not in sub.removed_headings and heading in effective_head:
                findings.append(
                    f"added heading {heading!r} already present in {sub.path!r}"
                )
        for heading in sub.removed_headings:
            if heading not in effective_head:
                findings.append(f"removed heading {heading!r} absent from {sub.path!r}")
        for line in (*sub.removed_lines, *sub.context_lines):
            if line not in effective_base or line not in effective_head:
                findings.append(
                    f"line {line!r} in {sub.path!r} does not match Base on {default_branch}"
                )

    if findings:
        return ApplicationCheckResult(
            change_id=record.change_id,
            status="drifted",
            recommended_maturity="Sliced",
            lower_to_sliced=True,
            findings=tuple(findings),
        )
    return ApplicationCheckResult(
        change_id=record.change_id,
        status="passed",
        recommended_maturity="Applicable",
        lower_to_sliced=False,
        findings=(),
    )


@dataclass(frozen=True)
class RoundLaunchResult:
    """Result of launching one Author, Fixer, or Verifier Round via launch assembly."""

    status: str  # "launched" | "cap_reached"
    release_change: bool
    subsection: str
    role: str
    move: str
    round_number: int
    round_cap: int
    agent: str | None
    prompt_text: str | None
    launch_prompt: LaunchPrompt | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "release_change": self.release_change,
            "subsection": self.subsection,
            "role": self.role,
            "move": self.move,
            "round_number": self.round_number,
            "round_cap": self.round_cap,
            "agent": self.agent,
            "prompt_text": self.prompt_text,
        }


def run_round(
    repo: Path,
    *,
    subsections: Sequence[str],
    completed_subsections: Sequence[str],
    current_subsection: str,
    round_number: int,
    round_cap: int,
    role: str,
    move: str,
    commit: str | None = None,
    earlier_artifacts: str | None = None,
    earlier_verdicts: str | None = None,
    fixer_instructions: str | None = None,
    launcher_reasoning: str | None = None,
    query_output: str | None = None,
    runner: CommandRunner = default_runner,
) -> RoundLaunchResult:
    """Launch one Author, Fixer, or Verifier Round in record order through launch assembly."""
    if round_cap < 1:
        raise ApplyError("round_cap must be at least 1")
    if round_number < 1:
        raise ApplyError("round_number must be at least 1")
    completed_set = set(completed_subsections)
    pending = [sub for sub in subsections if sub not in completed_set]
    if not pending:
        raise ApplyError("no pending Declarations subsections remain")
    if current_subsection != pending[0]:
        raise ApplyError(
            f"subsection {current_subsection!r} is out of record order; next pending subsection is {pending[0]!r}"
        )

    if round_number > round_cap:
        return RoundLaunchResult(
            status="cap_reached",
            release_change=True,
            subsection=current_subsection,
            role=role,
            move=move,
            round_number=round_number,
            round_cap=round_cap,
            agent=None,
            prompt_text=None,
            launch_prompt=None,
        )

    normalized_role = role.strip().lower()
    if normalized_role not in {"author", "fixer", "verifier"}:
        raise ApplyError(
            f"apply round launches only author, fixer, or verifier; got {role!r}"
        )

    prompt = assemble_launch_prompt(
        normalized_role,
        current_subsection,
        move=move,
        repo=repo,
        commit=commit,
        earlier_artifacts=earlier_artifacts,
        earlier_verdicts=earlier_verdicts,
        fixer_instructions=fixer_instructions,
        launcher_reasoning=launcher_reasoning,
        query_output=query_output,
        runner=runner,
    )
    return RoundLaunchResult(
        status="launched",
        release_change=False,
        subsection=current_subsection,
        role=prompt.role,
        move=prompt.move,
        round_number=round_number,
        round_cap=round_cap,
        agent=prompt.agent,
        prompt_text=prompt.render_text(),
        launch_prompt=prompt,
    )


@dataclass(frozen=True)
class RepairFinding:
    """One finding candidate for an Applier Mechanical Repair."""

    path: str
    kind: str
    old_text: str
    new_text: str
    summary: str


@dataclass(frozen=True)
class MechanicalRepairResult:
    """Result of attempting one Mechanical Repair within boundary."""

    status: str  # "repaired" | "refused"
    path: str
    kind: str
    reason: str
    commit_sha: str | None
    validate_passed: bool
    invalidated_passed: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "path": self.path,
            "kind": self.kind,
            "reason": self.reason,
            "commit_sha": self.commit_sha,
            "validate_passed": self.validate_passed,
            "invalidated_passed": self.invalidated_passed,
        }


def apply_mechanical_repair(
    repo: Path,
    *,
    finding: RepairFinding,
    validate_command: Sequence[str],
    invalidated_checks: Sequence[Sequence[str]] = (),
    scratch_dir: Path,
    runner: CommandRunner = default_runner,
) -> MechanicalRepairResult:
    """Apply and commit a Mechanical Repair inside boundary and rerun Validate and invalidated checks."""
    normalized_path = finding.path.strip().replace("\\", "/")
    if _DECISION_RECORD_RE.search(normalized_path):
        return MechanicalRepairResult(
            status="refused",
            path=normalized_path,
            kind=finding.kind,
            reason="Mechanical Repair never covers Decision Record text; lower to Sliced for Operator review",
            commit_sha=None,
            validate_passed=False,
            invalidated_passed=False,
        )
    if finding.kind not in MECHANICAL_REPAIR_KINDS:
        return MechanicalRepairResult(
            status="refused",
            path=normalized_path,
            kind=finding.kind,
            reason=(
                f"repair kind {finding.kind!r} changes behavior or lies outside Mechanical Repair; "
                "route to a Fixer Round"
            ),
            commit_sha=None,
            validate_passed=False,
            invalidated_passed=False,
        )

    target = repo / normalized_path
    if not target.exists():
        return MechanicalRepairResult(
            status="refused",
            path=normalized_path,
            kind=finding.kind,
            reason=f"target file {normalized_path!r} does not exist",
            commit_sha=None,
            validate_passed=False,
            invalidated_passed=False,
        )
    original = target.read_text(encoding="utf-8")
    if finding.old_text not in original:
        return MechanicalRepairResult(
            status="refused",
            path=normalized_path,
            kind=finding.kind,
            reason=f"expected text not present in {normalized_path!r}",
            commit_sha=None,
            validate_passed=False,
            invalidated_passed=False,
        )

    updated = original.replace(finding.old_text, finding.new_text, 1)
    target.write_text(updated, encoding="utf-8")

    commit_res = commit_atomic(
        repo,
        paths=(normalized_path,),
        message=f"fix(repair): {finding.summary.strip()}",
        verification_state="mechanical-repair-pending-validate",
        scratch_dir=scratch_dir,
        runner=runner,
    )

    val_proc = invoke_command(validate_command, runner=runner, cwd=repo)
    validate_passed = val_proc.returncode == 0
    invalidated_passed = True
    for check_cmd in invalidated_checks:
        chk_proc = invoke_command(check_cmd, runner=runner, cwd=repo)
        if chk_proc.returncode != 0:
            invalidated_passed = False

    return MechanicalRepairResult(
        status="repaired",
        path=normalized_path,
        kind=finding.kind,
        reason="mechanical repair committed and checks re-executed",
        commit_sha=commit_res.commit_sha,
        validate_passed=validate_passed,
        invalidated_passed=invalidated_passed,
    )


@dataclass(frozen=True)
class HandoffInput:
    """Operational state recorded in a Handoff before release or session end."""

    change_id: str
    branch: str
    head: str
    completed_subsections: tuple[str, ...]
    next_subsection: str
    blockers: str
    hazards: str
    maturity: str
    harness: str
    session_id: str
    location: str
    position: str | None = None
    forbidden_operator_words: tuple[str, ...] = ()


@dataclass(frozen=True)
class HandoffResult:
    """Rendered operational Handoff and release Transition YAML staged in scratch files."""

    handoff_text: str
    handoff_file: str
    transition_yaml: str
    transition_file: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "handoff_text": self.handoff_text,
            "handoff_file": self.handoff_file,
            "transition_yaml": self.transition_yaml,
            "transition_file": self.transition_file,
        }


def record_handoff(
    handoff: HandoffInput,
    *,
    scratch_dir: Path,
) -> HandoffResult:
    """Validate and stage an operational Handoff and release Transition block with no Operator words."""
    completed_str = (
        ", ".join(handoff.completed_subsections)
        if handoff.completed_subsections
        else "none"
    )
    fields_to_check = (
        handoff.branch,
        handoff.head,
        completed_str,
        handoff.next_subsection,
        handoff.blockers,
        handoff.hazards,
    )
    for value in fields_to_check:
        op_hit = _contains_operator_words(value, handoff.forbidden_operator_words)
        if op_hit is not None:
            raise ApplyError(
                f"Handoff must hold no word of the Operator (matched {op_hit!r})"
            )

    handoff_text = (
        f"Branch: {handoff.branch}\n"
        f"Head: {handoff.head}\n"
        f"Completed: {completed_str}\n"
        f"Next: {handoff.next_subsection}\n"
        f"Blockers: {handoff.blockers}\n"
        f"Hazards: {handoff.hazards}\n"
    )
    yaml_lines = [
        "```yaml",
        "transition: release",
        f"maturity: {handoff.maturity}",
        f"harness: {handoff.harness}",
        f"session: {handoff.session_id}",
    ]
    if handoff.position:
        yaml_lines.append(f"position: {handoff.position}")
    yaml_lines.extend(
        [
            "handoff:",
            f"  branch: {handoff.branch}",
            f"  head: {handoff.head}",
            f"  next: {handoff.next_subsection}",
            f"  location: {handoff.location}",
            "```",
        ]
    )
    transition_yaml = "\n".join(yaml_lines) + "\n"

    handoff_file = write_payload_file(scratch_dir, "handoff.txt", handoff_text)
    transition_file = write_payload_file(
        scratch_dir, "release-transition.md", transition_yaml
    )
    return HandoffResult(
        handoff_text=handoff_text,
        handoff_file=str(handoff_file),
        transition_yaml=transition_yaml,
        transition_file=str(transition_file),
    )


@dataclass(frozen=True)
class CloseInput:
    """Inputs verified before closing a Leaf Applied."""

    change_id: str
    declarations_mode: str  # "changeset" | "none"
    close_audit_verdict: str
    close_audit_findings: int
    close_audit_run_token: str
    harness: str
    session_id: str
    merge_commit: str | None = None
    changeset_ref: str | None = None
    position: str | None = None


@dataclass(frozen=True)
class CloseResult:
    """Result of verifying close conditions and staging the Applied Transition block."""

    status: str  # "ready" | "refused"
    reasons: tuple[str, ...]
    transition_yaml: str | None
    transition_file: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reasons": list(self.reasons),
            "transition_yaml": self.transition_yaml,
            "transition_file": self.transition_file,
        }


def verify_close_conditions(
    repo: Path,
    *,
    close_input: CloseInput,
    scratch_dir: Path,
    default_branch: str = "main",
    runner: CommandRunner = default_runner,
) -> CloseResult:
    """Verify close conditions for a merged Changeset Leaf or a none Leaf and stage Transition YAML."""
    reasons: list[str] = []
    if close_input.close_audit_verdict.strip().lower() != "approved":
        reasons.append(
            f"close audit verdict is {close_input.close_audit_verdict!r}; expected 'approved'"
        )
    if close_input.close_audit_findings != 0:
        reasons.append(
            f"close audit reported {close_input.close_audit_findings} findings; expected 0"
        )
    if not close_input.close_audit_run_token.strip():
        reasons.append("close audit run token is required")

    mode = close_input.declarations_mode.strip().lower()
    if mode == "changeset":
        if not close_input.merge_commit:
            reasons.append("merged Changeset Leaf requires merge_commit")
        else:
            anc_proc = _git(
                [
                    "merge-base",
                    "--is-ancestor",
                    close_input.merge_commit,
                    default_branch,
                ],
                repo=repo,
                runner=runner,
            )
            if anc_proc.returncode != 0:
                reasons.append(
                    f"merge commit {close_input.merge_commit!r} is not an ancestor of {default_branch!r}"
                )
    elif mode == "none":
        if close_input.merge_commit is not None:
            reasons.append("none Leaf must carry no merge commit")
        if close_input.changeset_ref is not None:
            reasons.append("none Leaf must carry no changeset key")
    else:
        reasons.append(
            f"invalid declarations_mode {close_input.declarations_mode!r}; expected 'changeset' or 'none'"
        )

    if reasons:
        return CloseResult(
            status="refused",
            reasons=tuple(reasons),
            transition_yaml=None,
            transition_file=None,
        )

    yaml_lines = [
        "```yaml",
        "transition: applied",
        "maturity: Applicable",
        f"harness: {close_input.harness}",
        f"session: {close_input.session_id}",
    ]
    if close_input.position:
        yaml_lines.append(f"position: {close_input.position}")
    if mode == "changeset":
        yaml_lines.extend(
            [
                "changeset:",
                f"  ref: {close_input.changeset_ref or close_input.change_id}",
                f"  merge_commit: {close_input.merge_commit}",
                f"audit_run: {close_input.close_audit_run_token}",
            ]
        )
    else:
        yaml_lines.append(f"audit_run: {close_input.close_audit_run_token}")
    yaml_lines.append("```")
    transition_yaml = "\n".join(yaml_lines) + "\n"
    transition_file = write_payload_file(
        scratch_dir, "applied-transition.md", transition_yaml
    )
    return CloseResult(
        status="ready",
        reasons=(),
        transition_yaml=transition_yaml,
        transition_file=str(transition_file),
    )


def _load_json_object(path: Path) -> dict[str, Any]:
    parsed = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        raise ApplyError(f"{path} must hold a JSON object")
    return parsed


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="apply.py",
        description="Run /product-graph apply moves: check, round, repair, handoff, close, commit, sync, pr, merge.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser(
        "check", help="Run the Application check against the default branch."
    )
    p_check.add_argument("--repo", type=Path, required=True)
    p_check.add_argument("--record-file", type=Path, required=True)
    p_check.add_argument("--default-branch", default="main")
    p_check.add_argument("--format", choices=("text", "json"), default="json")

    p_round = sub.add_parser(
        "round", help="Launch one Author, Fixer, or Verifier Round."
    )
    p_round.add_argument("subsection")
    p_round.add_argument("--repo", type=Path, required=True)
    p_round.add_argument("--subsections-file", type=Path, required=True)
    p_round.add_argument("--round", dest="round_number", type=int, required=True)
    p_round.add_argument("--round-cap", type=int, required=True)
    p_round.add_argument(
        "--role", choices=("author", "fixer", "verifier"), required=True
    )
    p_round.add_argument("--move", required=True)
    p_round.add_argument("--commit")
    p_round.add_argument("--earlier-artifacts-file", type=Path)
    p_round.add_argument("--earlier-verdicts-file", type=Path)
    p_round.add_argument("--query-output-file", type=Path)
    p_round.add_argument("--format", choices=("text", "json"), default="json")

    p_repair = sub.add_parser(
        "repair", help="Apply a Mechanical Repair within boundary."
    )
    p_repair.add_argument("--repo", type=Path, required=True)
    p_repair.add_argument("--finding-file", type=Path, required=True)
    p_repair.add_argument("--scratch-dir", type=Path, required=True)
    p_repair.add_argument("--format", choices=("text", "json"), default="json")

    p_handoff = sub.add_parser(
        "handoff", help="Stage an operational Handoff and release Transition."
    )
    p_handoff.add_argument("--handoff-file", type=Path, required=True)
    p_handoff.add_argument("--scratch-dir", type=Path, required=True)
    p_handoff.add_argument("--format", choices=("text", "json"), default="json")

    p_close = sub.add_parser(
        "close", help="Verify close conditions and stage Applied Transition."
    )
    p_close.add_argument("--repo", type=Path, required=True)
    p_close.add_argument("--close-file", type=Path, required=True)
    p_close.add_argument("--scratch-dir", type=Path, required=True)
    p_close.add_argument("--default-branch", default="main")
    p_close.add_argument("--format", choices=("text", "json"), default="json")

    p_commit = sub.add_parser(
        "commit", help="Stage explicit paths and commit via scratch message file."
    )
    p_commit.add_argument("--repo", type=Path, required=True)
    p_commit.add_argument("--paths-file", type=Path, required=True)
    p_commit.add_argument("--message-file", type=Path, required=True)
    p_commit.add_argument("--verification-state", required=True)
    p_commit.add_argument("--scratch-dir", type=Path, required=True)
    p_commit.add_argument("--format", choices=("text", "json"), default="json")

    p_sync = sub.add_parser(
        "sync",
        help="Bring branch or clean detached HEAD current without reset or stash.",
    )
    p_sync.add_argument("--repo", type=Path, required=True)
    p_sync.add_argument("--base", dest="base_branch")
    p_sync.add_argument("--remote", default="origin")
    p_sync.add_argument("--product-part-file", type=Path)
    p_sync.add_argument("--policy-file", type=Path)
    p_sync.add_argument("--format", choices=("text", "json"), default="json")

    p_pr = sub.add_parser(
        "pr", help="Push with explicit refspec, open ready PR, and watch checks once."
    )
    p_pr.add_argument("--repo", type=Path, required=True)
    p_pr.add_argument("--branch", required=True)
    p_pr.add_argument("--base", dest="base_branch")
    p_pr.add_argument("--title", required=True)
    p_pr.add_argument("--body-file", type=Path, required=True)
    p_pr.add_argument("--pr-target", required=True)
    p_pr.add_argument("--push-target", required=True)
    p_pr.add_argument("--scratch-dir", type=Path, required=True)
    p_pr.add_argument("--verification-ready", action="store_true")
    p_pr.add_argument("--write-permission", action="store_true")
    p_pr.add_argument("--product-part-file", type=Path)
    p_pr.add_argument("--policy-file", type=Path)
    p_pr.add_argument("--format", choices=("text", "json"), default="json")

    p_merge = sub.add_parser(
        "merge", help="Integrate through the four readiness gates in order."
    )
    p_merge.add_argument("--repo", type=Path, required=True)
    p_merge.add_argument("--merge-file", type=Path, required=True)
    p_merge.add_argument("--scratch-dir", type=Path)
    p_merge.add_argument("--product-part-file", type=Path)
    p_merge.add_argument("--policy-file", type=Path)
    p_merge.add_argument("--format", choices=("text", "json"), default="json")

    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: CommandRunner = default_runner,
) -> int:
    """CLI entry point for /product-graph apply commands."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            raw = _load_json_object(args.record_file)
            subs = tuple(
                SubsectionCheckSpec(
                    path=str(item["path"]),
                    operation=str(item.get("operation", "edit")),
                    rename_to=item.get("rename_to"),
                    expected_malleability=item.get("expected_malleability"),
                    added_slugs=tuple(item.get("added_slugs", ())),
                    removed_slugs=tuple(item.get("removed_slugs", ())),
                    added_headings=tuple(item.get("added_headings", ())),
                    removed_headings=tuple(item.get("removed_headings", ())),
                    removed_lines=tuple(item.get("removed_lines", ())),
                    context_lines=tuple(item.get("context_lines", ())),
                    infrastructure_nodes=tuple(item.get("infrastructure_nodes", ())),
                )
                for item in raw.get("subsections", ())
            )
            record = ChangeApplicationRecord(
                change_id=str(raw["change_id"]),
                base_commit=str(raw["base_commit"]),
                record_revision=str(raw["record_revision"]),
                audited_revision=str(raw["audited_revision"]),
                reviewed_revision=raw.get("reviewed_revision"),
                open_blockers=tuple(raw.get("open_blockers", ())),
                blocking_builder_nodes=tuple(raw.get("blocking_builder_nodes", ())),
                subsections=subs,
            )
            res_dict = run_application_check(
                args.repo,
                record=record,
                default_branch=args.default_branch,
                runner=runner,
            ).to_dict()
        elif args.command == "round":
            sub_raw = _load_json_object(args.subsections_file)
            res_dict = run_round(
                args.repo,
                subsections=tuple(sub_raw.get("subsections", ())),
                completed_subsections=tuple(sub_raw.get("completed_subsections", ())),
                current_subsection=args.subsection,
                round_number=args.round_number,
                round_cap=args.round_cap,
                role=args.role,
                move=args.move,
                commit=args.commit,
                earlier_artifacts=(
                    args.earlier_artifacts_file.read_text(encoding="utf-8")
                    if args.earlier_artifacts_file is not None
                    else None
                ),
                earlier_verdicts=(
                    args.earlier_verdicts_file.read_text(encoding="utf-8")
                    if args.earlier_verdicts_file is not None
                    else None
                ),
                query_output=(
                    args.query_output_file.read_text(encoding="utf-8")
                    if args.query_output_file is not None
                    else None
                ),
                runner=runner,
            ).to_dict()
        elif args.command == "repair":
            raw = _load_json_object(args.finding_file)
            finding = RepairFinding(
                path=str(raw["path"]),
                kind=str(raw["kind"]),
                old_text=str(raw["old_text"]),
                new_text=str(raw["new_text"]),
                summary=str(raw["summary"]),
            )
            val_cmd = tuple(
                str(x) for x in raw.get("validate_command", ("spx", "spec", "status"))
            )
            inv_cmds = tuple(
                tuple(str(x) for x in cmd) for cmd in raw.get("invalidated_checks", ())
            )
            res_dict = apply_mechanical_repair(
                args.repo,
                finding=finding,
                validate_command=val_cmd,
                invalidated_checks=inv_cmds,
                scratch_dir=args.scratch_dir,
                runner=runner,
            ).to_dict()
        elif args.command == "handoff":
            raw = _load_json_object(args.handoff_file)
            h_in = HandoffInput(
                change_id=str(raw["change_id"]),
                branch=str(raw["branch"]),
                head=str(raw["head"]),
                completed_subsections=tuple(raw.get("completed_subsections", ())),
                next_subsection=str(raw["next_subsection"]),
                blockers=str(raw.get("blockers", "none")),
                hazards=str(raw.get("hazards", "none")),
                maturity=str(raw.get("maturity", "Applicable")),
                harness=str(raw["harness"]),
                session_id=str(raw["session_id"]),
                location=str(raw["location"]),
                position=raw.get("position"),
                forbidden_operator_words=tuple(raw.get("forbidden_operator_words", ())),
            )
            res_dict = record_handoff(h_in, scratch_dir=args.scratch_dir).to_dict()
        elif args.command == "close":
            raw = _load_json_object(args.close_file)
            c_in = CloseInput(
                change_id=str(raw["change_id"]),
                declarations_mode=str(raw["declarations_mode"]),
                close_audit_verdict=str(raw["close_audit_verdict"]),
                close_audit_findings=int(raw["close_audit_findings"]),
                close_audit_run_token=str(raw["close_audit_run_token"]),
                harness=str(raw["harness"]),
                session_id=str(raw["session_id"]),
                merge_commit=raw.get("merge_commit"),
                changeset_ref=raw.get("changeset_ref"),
                position=raw.get("position"),
            )
            res_dict = verify_close_conditions(
                args.repo,
                close_input=c_in,
                scratch_dir=args.scratch_dir,
                default_branch=args.default_branch,
                runner=runner,
            ).to_dict()
        elif args.command == "commit":
            paths_raw = json.loads(args.paths_file.read_text(encoding="utf-8"))
            if not isinstance(paths_raw, list):
                raise ApplyError("paths file must hold a JSON array of relative paths")
            res_dict = commit_atomic(
                args.repo,
                paths=tuple(str(p) for p in paths_raw),
                message=args.message_file.read_text(encoding="utf-8"),
                verification_state=args.verification_state,
                scratch_dir=args.scratch_dir,
                runner=runner,
            ).to_dict()
        elif args.command == "sync":
            policy = load_product_part_policy(
                args.repo,
                product_part_file=args.product_part_file,
                policy_file=args.policy_file,
            )
            res_dict = sync_base(
                args.repo,
                base_branch=args.base_branch,
                remote=args.remote,
                policy=policy,
                runner=runner,
            ).to_dict()
        elif args.command == "pr":
            policy = load_product_part_policy(
                args.repo,
                product_part_file=args.product_part_file,
                policy_file=args.policy_file,
            )
            res_dict = open_and_watch_pr(
                args.repo,
                branch=args.branch,
                base_branch=args.base_branch,
                title=args.title,
                body=args.body_file.read_text(encoding="utf-8"),
                verification_readiness_passed=args.verification_ready,
                pr_target=args.pr_target,
                push_target=args.push_target,
                has_write_permission=args.write_permission,
                scratch_dir=args.scratch_dir,
                policy=policy,
                runner=runner,
            ).to_dict()
        else:
            raw = _load_json_object(args.merge_file)
            policy = load_product_part_policy(
                args.repo,
                product_part_file=args.product_part_file,
                policy_file=args.policy_file,
            )
            vr_raw = raw.get("verification_readiness", {})
            mr_raw = raw.get("merge_readiness", {})
            defects = tuple(
                UnrelatedDefect(
                    node_dir=str(d["node_dir"]),
                    title=str(d["title"]),
                    evidence=str(d["evidence"]),
                    impact=str(d["impact"]),
                    settlement_condition=str(d["settlement_condition"]),
                )
                for d in raw.get("unrelated_defects", ())
            )
            with tempfile.TemporaryDirectory(prefix="apply-merge-") as tmp:
                sc_dir = args.scratch_dir if args.scratch_dir is not None else Path(tmp)
                res_dict = merge_through_gates(
                    args.repo,
                    pr_ref=str(raw["pr_ref"]),
                    pr_target=str(raw["pr_target"]),
                    head_sha=str(raw["head_sha"]),
                    least_malleability=str(raw["least_malleability"]),
                    verification_readiness=VerificationReadinessInput(
                        validate_passed=bool(vr_raw.get("validate_passed", False)),
                        drift_checks_passed=bool(
                            vr_raw.get("drift_checks_passed", True)
                        ),
                        decision_audits_passed=bool(
                            vr_raw.get("decision_audits_passed", True)
                        ),
                        probes_attested=bool(vr_raw.get("probes_attested", True)),
                        tests_passed=bool(vr_raw.get("tests_passed", True)),
                        evidence_audits_passed=bool(
                            vr_raw.get("evidence_audits_passed", True)
                        ),
                        edited_linked_assertion=bool(
                            vr_raw.get("edited_linked_assertion", False)
                        ),
                        product_or_outcome_change=bool(
                            vr_raw.get("product_or_outcome_change", False)
                        ),
                    ),
                    merge_readiness=MergeReadinessInput(
                        checks=dict(mr_raw.get("checks", {})),
                        review_approved=bool(mr_raw.get("review_approved", False)),
                        review_head_sha=mr_raw.get("review_head_sha"),
                        override_run_token=mr_raw.get("override_run_token"),
                        live_head_sha=mr_raw.get("live_head_sha"),
                        pr_state=str(mr_raw.get("pr_state", "OPEN")),
                        mergeable=bool(mr_raw.get("mergeable", True)),
                    ),
                    policy=policy,
                    unrelated_defects=defects,
                    query_live_checks=bool(raw.get("query_live_checks", False)),
                    pr_number=raw.get("pr_number"),
                    max_pages=int(raw.get("max_pages", DEFAULT_MAX_PAGES)),
                    scratch_dir=sc_dir,
                    runner=runner,
                ).to_dict()
        sys.stdout.write(json.dumps(res_dict, ensure_ascii=False, indent=2) + "\n")
        return 0
    except (ApplyError, ValueError, KeyError, json.JSONDecodeError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
