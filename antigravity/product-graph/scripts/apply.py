"""Application, Round launch, Mechanical Repair, Handoff, close, and gated integration."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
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
DEFAULT_MAX_CHANGESET_FILES = 20
DEFAULT_MAX_CHANGESET_DIFF_LINES = 600
_DECLARED_LOCKFILES = frozenset({"uv.lock", "pnpm-lock.yaml", "package-lock.json", "yarn.lock", "Cargo.lock", "poetry.lock", "Gemfile.lock", "composer.lock", "flake.lock"})
_OVERRIDE_AUTHORITIES = frozenset({"overseer", "operator"})
_SELF_APPROVER_MARKERS = ("author", "contributor", "applier", "self")
_PLACEHOLDER_OVERRIDE_REFS = frozenset({"none", "n/a", "na", "todo", "tbd", "yes", "true", "override", "ok", "approved", "bypass"})
_OVERRIDE_REF_RE = re.compile(r"^(?:https://\S+|msg_[A-Za-z0-9_-]{4,}|[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#\d+|[A-Za-z0-9][A-Za-z0-9_.:/#-]{5,})$")
_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")

_CONVENTIONAL_SUBJECT_RE = re.compile(
    r"^(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)"
    r"(\([a-z0-9._/-]+\))?!?: .+"
)

_ATTRIBUTION_RE = re.compile(
    r"\bco-authored-by\b"
    r"|\bgenerated\s+with\b"
    r"|conversation://[^\s`\"'<>)\]]+"
    r"|https?://claude\.ai/code/session[^\s`\"'<>)\]]*",
    re.IGNORECASE,
)

_AGENT_PROSE_RE = re.compile(
    r"\b("
    r"claude|codex|gemini|antigravity|openai|anthropic|"
    r"opus|sonnet|haiku|gpt-[0-9]+"
    r")\b",
    re.IGNORECASE,
)

_FILENAME_WITH_EXT_RE = re.compile(
    r"^[A-Za-z0-9._-]*[A-Za-z0-9_-]\.([A-Za-z][A-Za-z0-9]{0,9})$"
)
_RECOGNIZED_FILE_EXTS: frozenset[str] = frozenset(
    {
        "bash",
        "bat",
        "c",
        "cc",
        "cfg",
        "cjs",
        "cmake",
        "cmd",
        "conf",
        "cpp",
        "cs",
        "css",
        "csv",
        "diff",
        "dockerfile",
        "env",
        "erl",
        "ex",
        "exs",
        "fish",
        "go",
        "gql",
        "gradle",
        "graphql",
        "gz",
        "h",
        "hcl",
        "hpp",
        "hs",
        "htm",
        "html",
        "ico",
        "ini",
        "java",
        "jpeg",
        "jpg",
        "js",
        "json",
        "jsonc",
        "jsonl",
        "jsx",
        "kt",
        "less",
        "lock",
        "log",
        "lua",
        "md",
        "mdx",
        "mjs",
        "mk",
        "ml",
        "nim",
        "nix",
        "patch",
        "pdf",
        "php",
        "pl",
        "png",
        "proto",
        "ps1",
        "py",
        "pyi",
        "r",
        "rb",
        "rs",
        "rst",
        "scala",
        "scss",
        "sh",
        "sql",
        "svg",
        "swift",
        "tar",
        "tf",
        "tfvars",
        "toml",
        "ts",
        "tsv",
        "tsx",
        "txt",
        "webp",
        "whl",
        "xml",
        "yaml",
        "yml",
        "zig",
        "zip",
        "zsh",
    }
)
_PATH_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_KNOWN_REPO_ROOT_PREFIXES: frozenset[str] = frozenset(
    {
        "agents",
        "assets",
        "config",
        "docs",
        "evals",
        "fixtures",
        "plugins",
        "probes",
        "references",
        "scripts",
        "skills",
        "spx",
        "src",
        "tests",
        "tools",
        "workflows",
    }
)
_LEADING_TOKEN_PUNCT = "()[]{}<>,;:'\"!?"
_TRAILING_TOKEN_PUNCT = "()[]{}<>,;:'\"!?."

_OPERATOR_WORD_RE = re.compile(
    r"\b(operator\s+(said|wrote|asked|told|replied|instructed|stated)|"
    r"quoted\s+from\s+the\s+operator)\b",
    re.IGNORECASE,
)

_DECISION_RECORD_RE = re.compile(r"(?:^|/)\d+-[a-z0-9-]+[.](?:adr|pdr)[.]md$")
_TREE_ROOT_NAME = "spx"
_NODE_KIND_ORDER: dict[str, int] = {
    "product": 0,
    "substrate": 1,
    "capability": 2,
    "domain": 3,
    "interface": 4,
    "surface": 5,
    "variant": 6,
}
_TRUTH_BRANCH_RE = re.compile(r"^change/[1-9][0-9]*(?:-[1-9][0-9]*)?$")
_NODE_SEG_RE = re.compile(
    r"^([1-9][0-9](?:[.][0-9]{2})*)-([a-z][a-z0-9]*(?:-[a-z0-9]+)*)[.]([a-z]+)$"
)
_INDEX_PREFIX_RE = re.compile(r"^([1-9][0-9](?:[.][0-9]{2})*)-")
_MARKDOWN_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)\s]+)\)")
_CODE_SPAN_RE = re.compile(r"`([^`]+)`")
_CHANGE_NUM_RE = re.compile(r"#?([1-9][0-9]*)$")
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
_PLAIN_SLUG_LINE_RE = re.compile(r"^- ([a-z][a-z0-9]*(?:-[a-z0-9]*)*):(.*)$")
_LINKED_SLUG_LINE_RE = re.compile(
    r"^- \[([a-z][a-z0-9]*(?:-[a-z0-9]*)*)\]\(((?:tests|evals|probes)/[^)\s]+)\):(.*)$"
)
_PLAIN_SUBSECTION_RE = re.compile(
    r"^(#{2,6}\s+(?:Test\.Mapping|Evaluate):\s+)([a-z][a-z0-9]*(?:-[a-z0-9]*)*)\s*$"
)
_LINKED_SUBSECTION_RE = re.compile(
    r"^(#{2,6}\s+(?:Test\.Mapping|Evaluate):\s+)\[([a-z][a-z0-9]*(?:-[a-z0-9]*)*)\]\(((?:tests|evals)/[^)\s]+)\)\s*$"
)
_AUDIT_HEADING_RE = re.compile(r"^#{2,6}\s+Audit(?:\s*:.*)?$")
_ANY_HEADING_RE = re.compile(r"^#{2,6}\s+")


class ApplyError(RuntimeError):
    """Raised when an Application or integration invariant fails."""

    def __init__(self, message: str, *, code: str = "apply_error") -> None:
        super().__init__(message)
        self.code = code


def _current_branch(repo: Path, *, runner: CommandRunner) -> str | None:
    proc = _git(
        ["symbolic-ref", "--quiet", "--short", "HEAD"], repo=repo, runner=runner
    )
    if proc.returncode != 0:
        return None
    name = proc.stdout.strip()
    return name or None


def _refuse_truth_branch(repo: Path, *, runner: CommandRunner, action: str) -> None:
    branch = _current_branch(repo, runner=runner)
    if branch is not None and _TRUTH_BRANCH_RE.match(branch):
        raise ApplyError(
            f"{action} refuses truth branch {branch!r}; never commit on a truth branch",
            code="truth_branch_forbidden",
        )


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


def _strip_fenced_code_blocks(text: str) -> str:
    kept: list[str] = []
    fence_char = ""
    fence_len = 0
    for line in text.splitlines():
        if fence_char:
            stripped = line.lstrip(" ")
            indent = len(line) - len(stripped)
            if (
                indent <= 3
                and stripped.startswith(fence_char * fence_len)
                and not stripped.strip(fence_char).strip()
            ):
                fence_char = ""
                fence_len = 0
            continue
        match = _FENCE_RE.match(line)
        if match is not None:
            marker = match.group(1)
            fence_char = marker[0]
            fence_len = len(marker)
            continue
        kept.append(line)
    return "\n".join(kept)


def _strip_inline_code_spans(text: str) -> str:
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] != "`":
            out.append(text[i])
            i += 1
            continue
        j = i
        while j < n and text[j] == "`":
            j += 1
        tick_len = j - i
        k = j
        closing = -1
        while k < n:
            if text[k] == "`":
                m = k
                while m < n and text[m] == "`":
                    m += 1
                if m - k == tick_len:
                    closing = m
                    break
                k = m
            else:
                k += 1
        if closing != -1:
            out.append(" ")
            i = closing
        else:
            out.append(text[i:j])
            i = j
    return "".join(out)


def _is_recognized_filename(token: str) -> bool:
    if "/" in token:
        return False
    match = _FILENAME_WITH_EXT_RE.match(token)
    if match is None:
        return False
    return match.group(1).lower() in _RECOGNIZED_FILE_EXTS


def _is_filesystem_path(token: str) -> bool:
    if "/" not in token or "://" in token or ":" in token:
        return False
    trimmed = token.rstrip("/")
    if not trimmed:
        return False
    has_leading_root = trimmed.startswith(("/", "./", "../", "~/"))
    body = trimmed
    if body.startswith("~/"):
        body = body[2:]
    elif body.startswith("/"):
        body = body[1:]
    segments = body.split("/")
    if len(segments) < 2 or any(
        not seg or _PATH_SEGMENT_RE.match(seg) is None for seg in segments
    ):
        return False

    first = segments[0]
    last = segments[-1]
    is_dot_config = first.startswith(".") and first not in {".", ".."}
    is_known_root = has_leading_root or first in _KNOWN_REPO_ROOT_PREFIXES
    last_is_filename = _is_recognized_filename(last)

    if is_dot_config:
        for seg in segments[1:]:
            if not _is_recognized_filename(seg) and _AGENT_PROSE_RE.search(seg):
                return False
        return True

    if last_is_filename:
        if is_known_root:
            return True
        return not any(_AGENT_PROSE_RE.search(seg) for seg in segments[:-1])

    if is_known_root:
        for seg in segments[1:]:
            if _AGENT_PROSE_RE.search(seg):
                return False
        return True

    return False


def _strip_path_and_filename_tokens(text: str) -> str:
    kept_lines: list[str] = []
    for line in text.splitlines():
        kept_tokens: list[str] = []
        for token in line.split():
            core = token.lstrip(_LEADING_TOKEN_PUNCT).rstrip(_TRAILING_TOKEN_PUNCT)
            if not core:
                continue
            if _is_filesystem_path(core) or _is_recognized_filename(core):
                continue
            kept_tokens.append(token)
        kept_lines.append(" ".join(kept_tokens))
    return "\n".join(kept_lines)


def _contains_agent_identity(text: str) -> str | None:
    attr_match = _ATTRIBUTION_RE.search(text)
    if attr_match is not None:
        return attr_match.group(0)
    prose = _strip_fenced_code_blocks(text)
    prose = _strip_inline_code_spans(prose)
    prose = _strip_path_and_filename_tokens(prose)
    prose_match = _AGENT_PROSE_RE.search(prose)
    return prose_match.group(0) if prose_match is not None else None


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
    _refuse_truth_branch(repo, runner=runner, action="commit_atomic")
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


@dataclass(frozen=True)
class ChangesetSizeResult:
    """Result of checking a Changeset's file count and net diff lines against configured limits."""

    admitted: bool
    changed_files: int
    net_diff_lines: int
    max_files: int
    max_diff_lines: int
    head_sha: str
    reason: str | None = None


def _validate_size_limit(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ApplyError(f"{label} must be a positive integer >= 1, got {value!r}", code="invalid_changeset_config")
    return int(value)


def _validate_declared_lockfile(entry: Any, path: Path) -> str:
    if not isinstance(entry, str) or not entry.strip():
        raise ApplyError(f"invalid excluded_lockfiles entry in {path}: {entry!r}", code="invalid_changeset_config")
    norm = entry.strip().replace("\\", "/")
    base = Path(norm).name
    if norm.startswith("/") or ".." in norm.split("/") or any(c in "*?[]" for c in norm) or (
        base not in _DECLARED_LOCKFILES and not base.endswith((".lock", "-lock.yaml", "-lock.json"))
    ):
        raise ApplyError(f"invalid excluded_lockfiles entry {norm!r} in {path}", code="invalid_changeset_config")
    return norm


def _load_changeset_size_config(
    repo: Path, *, orchestration_config: Path | None = None, max_files: int | None = None, max_diff_lines: int | None = None
) -> tuple[int, int, frozenset[str]]:
    lim_files, lim_lines, lockfiles = DEFAULT_MAX_CHANGESET_FILES, DEFAULT_MAX_CHANGESET_DIFF_LINES, _DECLARED_LOCKFILES
    cfg = orchestration_config
    if cfg is not None and not cfg.is_file():
        raise ApplyError(f"orchestration config {cfg} does not exist", code="invalid_changeset_config")
    if cfg is None:
        wt_cfg = repo.parent.parent / "orchestration.toml"
        cfg = repo / "orchestration.toml" if (repo / "orchestration.toml").is_file() else (wt_cfg if repo.parent.name == "worktrees" and wt_cfg.is_file() else None)
    if cfg is not None:
        try:
            cs = tomllib.loads(cfg.read_text(encoding="utf-8")).get("changeset")
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise ApplyError(f"failed to parse {cfg}: {exc}", code="invalid_changeset_config") from exc
        if cs is not None:
            if not isinstance(cs, Mapping):
                raise ApplyError(f"[changeset] in {cfg} must be a table", code="invalid_changeset_config")
            if "max_files" in cs:
                lim_files = _validate_size_limit(cs["max_files"], f"[changeset].max_files in {cfg}")
            if "max_diff_lines" in cs:
                lim_lines = _validate_size_limit(cs["max_diff_lines"], f"[changeset].max_diff_lines in {cfg}")
            if "excluded_lockfiles" in cs:
                if not isinstance(cs["excluded_lockfiles"], list):
                    raise ApplyError(f"[changeset].excluded_lockfiles in {cfg} must be a list", code="invalid_changeset_config")
                lockfiles = frozenset(_validate_declared_lockfile(item, cfg) for item in cs["excluded_lockfiles"])
    if max_files is not None:
        lim_files = _validate_size_limit(max_files, "max_files")
    if max_diff_lines is not None:
        lim_lines = _validate_size_limit(max_diff_lines, "max_diff_lines")
    return lim_files, lim_lines, lockfiles


def _validate_changeset_override(override: Mapping[str, Any] | Path | str | None, expected_head_sha: str) -> tuple[bool, str]:
    if override is None:
        return False, "no override provided"
    raw: Any = override
    if isinstance(override, Path):
        try:
            raw = json.loads(override.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return False, f"unreadable override file: {exc}"
    if not isinstance(raw, Mapping):
        return False, "override must be a structured JSON record"
    authority = str(raw.get("authority") or "").strip().lower()
    approver = str(raw.get("approver") or "").strip()
    ref = str(raw.get("record_ref") or "").strip()
    reason = str(raw.get("reason") or "").strip()
    pin = str(raw.get("head_sha") or "").strip().lower()
    if authority not in _OVERRIDE_AUTHORITIES:
        return False, f"override authority must be 'overseer' or 'operator', got {authority!r}"
    if not approver or (authority == "overseer" and any(t in approver.lower() for t in _SELF_APPROVER_MARKERS)):
        return False, f"invalid override approver {approver!r}"
    if not ref or ref.lower() in _PLACEHOLDER_OVERRIDE_REFS or _OVERRIDE_REF_RE.match(ref) is None:
        return False, f"invalid override record_ref {ref!r}"
    if len(reason) < 8:
        return False, "override reason must be substantive (>= 8 chars)"
    if _HEX40_RE.match(pin) is None or pin != expected_head_sha.lower():
        return False, f"override head_sha {pin!r} does not match head {expected_head_sha}"
    return True, f"approved by {authority} ({approver}, {ref})"


def _is_retained_probe_transcript(rel_path: str) -> bool:
    """Return True only for retained Probe transcript paths under the Product Tree."""
    norm = rel_path.replace("\\", "/")
    if norm.startswith("/"):
        return False
    parts = [p for p in norm.split("/") if p]
    if len(parts) < 3 or parts[0] != _TREE_ROOT_NAME or ".." in parts:
        return False
    for idx in range(1, len(parts) - 1):
        if parts[idx] != "probes":
            continue
        tail = parts[idx + 1 :]
        if tail[-1] == "transcript.log" or "transcripts" in tail[:-1]:
            return True
    return False


def check_changeset_size(
    repo: Path, *, base_ref: str, head_ref: str = "HEAD", max_files: int | None = None,
    max_diff_lines: int | None = None, oversized_override: Mapping[str, Any] | Path | str | None = None,
    orchestration_config: Path | None = None, runner: CommandRunner = default_runner,
) -> ChangesetSizeResult:
    """Measure <merge_base>..<head> file count and net diff lines against configured limits."""
    lim_files, lim_lines, lockfiles = _load_changeset_size_config(
        repo, orchestration_config=orchestration_config, max_files=max_files, max_diff_lines=max_diff_lines
    )
    base_sha = _git_checked(["rev-parse", "--verify", base_ref], repo=repo, runner=runner).strip()
    head_sha = _git_checked(["rev-parse", "--verify", head_ref], repo=repo, runner=runner).strip()
    merge_base = _git_checked(["merge-base", base_sha, head_sha], repo=repo, runner=runner).strip()
    out = _git_checked(["-c", "core.quotePath=false", "diff", "--numstat", "--no-renames", f"{merge_base}..{head_sha}"], repo=repo, runner=runner)
    changed_files = net_diff_lines = 0
    for line in out.splitlines():
        parts = line.split("\t", 2)
        if len(parts) != 3:
            continue
        added_s, deleted_s, rel_path = parts
        if _is_retained_probe_transcript(rel_path):
            continue
        changed_files += 1
        if rel_path not in lockfiles and Path(rel_path).name not in lockfiles and added_s != "-" and deleted_s != "-":
            net_diff_lines += int(added_s) + int(deleted_s)
    if changed_files <= lim_files and net_diff_lines <= lim_lines:
        return ChangesetSizeResult(True, changed_files, net_diff_lines, lim_files, lim_lines, head_sha)
    ov_ok, ov_note = _validate_changeset_override(oversized_override, head_sha)
    if ov_ok:
        return ChangesetSizeResult(True, changed_files, net_diff_lines, lim_files, lim_lines, head_sha, ov_note)
    reason = f"oversized_changeset: {changed_files} changed files (limit {lim_files}), {net_diff_lines} net diff lines (limit {lim_lines}); {ov_note}. Run `review coherence` to sequence a split or obtain an explicit Overseer or Operator override."
    return ChangesetSizeResult(False, changed_files, net_diff_lines, lim_files, lim_lines, head_sha, reason)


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
    oversized_override: Mapping[str, Any] | Path | str | None = None,
    max_files: int | None = None,
    max_diff_lines: int | None = None,
    orchestration_config: Path | None = None,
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
    size_base_ref = f"origin/{resolved_base}" if _resolve_commit_optional(repo, f"origin/{resolved_base}", runner=runner) is not None else resolved_base
    sr = check_changeset_size(repo, base_ref=size_base_ref, head_ref="HEAD", max_files=max_files, max_diff_lines=max_diff_lines, oversized_override=oversized_override, orchestration_config=orchestration_config, runner=runner)
    if not sr.admitted:
        raise ApplyError(sr.reason or "oversized_changeset", code="oversized_changeset")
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
class DeclaredFilesGateInput:
    """Change bindings and recorded Mechanical Repairs verified by the declared-files gate."""

    change_number: int
    base_commit: str
    audited_sha: str
    truth_branch: str | None = None
    audited_ref: str | None = None
    mechanical_repairs: tuple[RepairFinding, ...] = ()


@dataclass(frozen=True)
class DeclaredFilesGateResult:
    """Outcome of checking every declared file against the verified audited ref."""

    status: str  # "passed" | "failed"
    code: str | None
    findings: tuple[str, ...]
    declared_files: tuple[str, ...]
    truth_branch: str
    audited_ref: str
    audited_sha: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "code": self.code,
            "findings": list(self.findings),
            "declared_files": list(self.declared_files),
            "truth_branch": self.truth_branch,
            "audited_ref": self.audited_ref,
            "audited_sha": self.audited_sha,
        }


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
    declared_files_gate: DeclaredFilesGateInput | None = None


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


def _read_github_merge_commit(
    pr_ref: str,
    pr_target: str,
    *,
    repo: Path,
    runner: CommandRunner,
) -> tuple[str | None, str | None]:
    view_proc = invoke_command(
        [
            "gh",
            "pr",
            "view",
            pr_ref,
            "--repo",
            pr_target,
            "--json",
            "mergeCommit",
        ],
        runner=runner,
        cwd=repo,
    )
    if view_proc.returncode != 0:
        detail = (view_proc.stderr or view_proc.stdout).strip()
        return (
            None,
            f"GitHub merge commit could not be read via gh pr view: {detail}",
        )
    try:
        payload = json.loads(view_proc.stdout)
    except json.JSONDecodeError:
        return (
            None,
            "GitHub merge commit missing or invalid: gh pr view returned non-JSON output",
        )
    if not isinstance(payload, dict):
        return (
            None,
            "GitHub merge commit missing or invalid: gh pr view payload was not a JSON object",
        )
    merge_obj = payload.get("mergeCommit")
    oid = merge_obj.get("oid") if isinstance(merge_obj, dict) else None
    if not isinstance(oid, str) or _FULL_SHA_RE.match(oid.strip()) is None:
        return (
            None,
            f"GitHub merge commit missing or invalid mergeCommit.oid: {oid!r}",
        )
    return oid.strip(), None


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

    if merge_readiness.declared_files_gate is not None:
        sync_base_ref = (
            f"origin/{resolved_policy.default_branch}"
            if _resolve_commit_optional(
                repo, f"origin/{resolved_policy.default_branch}", runner=runner
            )
            is not None
            else resolved_policy.default_branch
        )
        dfg_result = check_declared_files_gate(
            repo,
            target_commit=head_sha,
            gate_input=merge_readiness.declared_files_gate,
            base_branch_ref=sync_base_ref,
            runner=runner,
        )
        if dfg_result.status != "passed":
            mr_reasons.extend(dfg_result.findings)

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
        merge_commit, merge_commit_error = _read_github_merge_commit(
            pr_ref,
            pr_target,
            repo=repo,
            runner=runner,
        )
        if merge_commit is None:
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
                reasons=(
                    merge_commit_error
                    or "GitHub merge commit missing from gh pr view --json mergeCommit",
                ),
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
class ApplicationBranchCutResult:
    """Outcome of cutting and checking out apply/<N> from a verified audited head."""

    branch: str
    head: str
    truth_branch: str
    audited_ref: str
    audited_sha: str
    affected_nodes: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "branch": self.branch,
            "head": self.head,
            "truth_branch": self.truth_branch,
            "audited_ref": self.audited_ref,
            "audited_sha": self.audited_sha,
            "affected_nodes": list(self.affected_nodes),
        }


@dataclass(frozen=True)
class PreserveBranchResult:
    """Outcome of preserving apply/<N> under an immutable kept-apply ref on lowering."""

    change_number: int
    branch: str
    head: str
    kept_ref: str
    remote: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "change_number": self.change_number,
            "branch": self.branch,
            "head": self.head,
            "kept_ref": self.kept_ref,
            "remote": self.remote,
        }


@dataclass(frozen=True)
class RebaseCheckInput:
    """Inputs verified by run_rebase_check against the current default branch."""

    change_id: str
    change_number: int
    base_commit: str
    audited_sha: str
    truth_branch: str | None = None
    apply_branch: str | None = None
    audited_ref: str | None = None
    open_blockers: tuple[str, ...] = ()
    default_branch: str = "main"


@dataclass(frozen=True)
class RebaseCheckResult:
    """Outcome of running the five-part rebase check against the default branch."""

    change_id: str
    status: str  # "passed" | "waiting_on_blockers" | "failed"
    recommended_maturity: str  # "Applicable" | "Sliced"
    lower_to_sliced: bool
    findings: tuple[str, ...]
    failure_codes: tuple[str, ...] = ()
    rebased_head: str | None = None
    pre_check_head: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "change_id": self.change_id,
            "status": self.status,
            "recommended_maturity": self.recommended_maturity,
            "lower_to_sliced": self.lower_to_sliced,
            "findings": list(self.findings),
            "failure_codes": list(self.failure_codes),
            "rebased_head": self.rebased_head,
            "pre_check_head": self.pre_check_head,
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


def _parse_index_tuple(name: str) -> tuple[int, ...] | None:
    match = _INDEX_PREFIX_RE.match(name)
    if match is None:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def _is_node_dir_name(name: str) -> bool:
    match = _NODE_SEG_RE.match(name)
    return match is not None and match.group(3) in _NODE_KIND_ORDER


def _node_dir_for_path(rel_path: str) -> str | None:
    parts = Path(rel_path).parts
    if not parts or parts[0] != _TREE_ROOT_NAME:
        return None
    last_node_idx: int | None = None
    for idx in range(1, len(parts)):
        if _is_node_dir_name(parts[idx]):
            last_node_idx = idx
    if last_node_idx is None:
        return None
    return Path(*parts[: last_node_idx + 1]).as_posix()


def _node_sort_key(node_dir: str) -> tuple[tuple[tuple[int, ...], int, str], ...]:
    parts = Path(node_dir).parts
    key_items: list[tuple[tuple[int, ...], int, str]] = []
    for seg in parts[1:]:
        match = _NODE_SEG_RE.match(seg)
        if match is not None:
            idx_tuple = tuple(int(p) for p in match.group(1).split("."))
            kind_rank = _NODE_KIND_ORDER.get(match.group(3), 99)
            key_items.append((idx_tuple, kind_rank, match.group(2)))
        else:
            key_items.append(((999,), 99, seg))
    return tuple(key_items)


def _latest_binding_ref(
    repo: Path,
    change_number: int,
    kind: str,
    *,
    runner: CommandRunner,
) -> str:
    prefix = f"refs/changes/{change_number}/{kind}/"
    proc = _git(
        ["for-each-ref", "--format=%(refname)", prefix],
        repo=repo,
        runner=runner,
    )
    slots: list[tuple[int, str]] = []
    if proc.returncode == 0:
        for line in proc.stdout.splitlines():
            ref = line.strip()
            if not ref.startswith(prefix):
                continue
            suffix = ref[len(prefix) :]
            if suffix.isdigit():
                slots.append((int(suffix), ref))
    if slots:
        slots.sort()
        return slots[-1][1]
    return f"{prefix}1"


def _resolve_commit_optional(
    repo: Path,
    ref: str,
    *,
    runner: CommandRunner,
) -> str | None:
    proc = _git(
        ["rev-parse", "--verify", f"{ref}^{{commit}}"], repo=repo, runner=runner
    )
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def _verify_audited_binding(
    repo: Path,
    *,
    change_number: int,
    audited_sha: str,
    truth_branch: str,
    audited_ref: str,
    runner: CommandRunner,
) -> tuple[str | None, str | None]:
    logged_sha = _resolve_commit_optional(repo, audited_sha, runner=runner)
    if logged_sha is None:
        return None, f"logged audited SHA {audited_sha!r} does not resolve"
    ref_sha = _resolve_commit_optional(repo, audited_ref, runner=runner)
    if ref_sha is None or ref_sha != logged_sha:
        return (
            None,
            f"audited ref {audited_ref!r} resolves to {ref_sha!r}, expected logged SHA {logged_sha!r}",
        )
    truth_sha = _resolve_commit_optional(
        repo, f"refs/heads/{truth_branch}", runner=runner
    )
    if truth_sha is None or truth_sha != logged_sha:
        return (
            None,
            f"truth branch {truth_branch!r} resolves to {truth_sha!r}, expected logged SHA {logged_sha!r}",
        )
    return logged_sha, None


def _parse_name_status(
    repo: Path,
    rev_range: str,
    *,
    runner: CommandRunner,
) -> tuple[set[str], set[str], set[str], list[tuple[str, str]], set[str]]:
    out = _git_checked(
        ["diff", "--name-status", "-M", rev_range],
        repo=repo,
        runner=runner,
    )
    added: set[str] = set()
    modified: set[str] = set()
    deleted: set[str] = set()
    renames: list[tuple[str, str]] = []
    all_paths: set[str] = set()
    for line in out.splitlines():
        if not line.strip():
            continue
        cols = line.split("\t")
        code = cols[0]
        if code.startswith("R") and len(cols) >= 3:
            old_p = Path(cols[1]).as_posix()
            new_p = Path(cols[2]).as_posix()
            deleted.add(old_p)
            added.add(new_p)
            renames.append((old_p, new_p))
            all_paths.add(old_p)
            all_paths.add(new_p)
        elif code.startswith("C") and len(cols) >= 3:
            new_p = Path(cols[2]).as_posix()
            added.add(new_p)
            all_paths.add(new_p)
        elif len(cols) >= 2:
            p = Path(cols[1]).as_posix()
            all_paths.add(p)
            if code == "A":
                added.add(p)
            elif code == "D":
                deleted.add(p)
            else:
                modified.add(p)
    return added, modified, deleted, renames, all_paths


def _is_slug_link_only_text_diff(expected_text: str, actual_text: str) -> bool:
    """Return True when actual_text differs from expected_text strictly by non-Audit slug links."""
    if expected_text == actual_text:
        return True
    exp_norm = expected_text.replace("\r\n", "\n")
    act_norm = actual_text.replace("\r\n", "\n")
    if exp_norm == act_norm:
        return True
    exp_lines = exp_norm.splitlines()
    act_lines = act_norm.splitlines()
    if len(exp_lines) != len(act_lines):
        return False

    in_audit_section = False
    for old_line, new_line in zip(exp_lines, act_lines, strict=True):
        if _AUDIT_HEADING_RE.match(old_line):
            in_audit_section = True
        elif _ANY_HEADING_RE.match(old_line):
            in_audit_section = False
        if old_line == new_line:
            continue
        if in_audit_section:
            return False
        old_plain = _PLAIN_SLUG_LINE_RE.match(old_line)
        new_linked = _LINKED_SLUG_LINE_RE.match(new_line)
        if old_plain is not None and new_linked is not None:
            if old_plain.group(1) == new_linked.group(1) and old_plain.group(
                2
            ) == new_linked.group(3):
                continue
            return False
        old_sub = _PLAIN_SUBSECTION_RE.match(old_line)
        new_sub = _LINKED_SUBSECTION_RE.match(new_line)
        if old_sub is not None and new_sub is not None:
            if old_sub.group(1) == new_sub.group(1) and old_sub.group(
                2
            ) == new_sub.group(2):
                continue
            return False
        return False
    return True


def _resolve_sync_base_sha(
    repo: Path,
    *,
    target_sha: str,
    base_sha: str,
    base_branch_ref: str | None,
    runner: CommandRunner = default_runner,
) -> str | None:
    """Resolve the sync_base commit when the base branch advanced past Base."""
    if base_branch_ref is not None:
        proc = _git(["merge-base", target_sha, base_branch_ref], repo=repo, runner=runner)
        if proc.returncode != 0:
            return None
        sync_sha = proc.stdout.strip()
        return sync_sha if sync_sha and sync_sha != base_sha else None
    if _resolve_commit_optional(repo, f"{target_sha}^2", runner=runner) is not None:
        sync_sha = _resolve_commit_optional(repo, f"{target_sha}^1", runner=runner)
        return sync_sha if sync_sha and sync_sha != base_sha else None
    return None


def _resolve_merged_declared_baseline(
    repo: Path,
    *,
    base_sha: str,
    sync_base_sha: str | None,
    rel_path: str,
    audited_text: str | None,
    runner: CommandRunner = default_runner,
) -> tuple[str | None, bool]:
    """Compute the 3-way merged baseline for a non-Decision-Record declared file."""
    if sync_base_sha is None:
        return audited_text, False
    base_text = _git_show_optional(repo, base_sha, rel_path, runner=runner)
    sync_text = _git_show_optional(repo, sync_base_sha, rel_path, runner=runner)
    if sync_text == base_text or sync_text == audited_text:
        return audited_text, False
    if audited_text is None or base_text is None or sync_text is None:
        return None, True
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_root = Path(tmp_dir)
        audited_file = tmp_root / "audited"
        base_file = tmp_root / "base"
        sync_file = tmp_root / "sync"
        audited_file.write_text(audited_text, encoding="utf-8")
        base_file.write_text(base_text, encoding="utf-8")
        sync_file.write_text(sync_text, encoding="utf-8")
        proc = _git(
            ["merge-file", "-p", str(audited_file), str(base_file), str(sync_file)],
            repo=repo,
            runner=runner,
        )
        if proc.returncode != 0:
            return None, True
        return proc.stdout, False


def check_declared_files_gate(
    repo: Path,
    *,
    target_commit: str,
    gate_input: DeclaredFilesGateInput,
    base_branch_ref: str | None = None,
    runner: CommandRunner = default_runner,
) -> DeclaredFilesGateResult:
    """Verify audited bindings and confirm declared files hold only slug links and Mechanical Repairs."""
    truth_branch = (
        gate_input.truth_branch.strip()
        if gate_input.truth_branch and gate_input.truth_branch.strip()
        else f"change/{gate_input.change_number}"
    )
    audited_ref = (
        gate_input.audited_ref.strip()
        if gate_input.audited_ref and gate_input.audited_ref.strip()
        else _latest_binding_ref(
            repo, gate_input.change_number, "audited", runner=runner
        )
    )
    logged_sha, binding_err = _verify_audited_binding(
        repo,
        change_number=gate_input.change_number,
        audited_sha=gate_input.audited_sha,
        truth_branch=truth_branch,
        audited_ref=audited_ref,
        runner=runner,
    )
    if binding_err is not None or logged_sha is None:
        return DeclaredFilesGateResult(
            status="failed",
            code="binding_sha_mismatch",
            findings=(
                f"binding_sha_mismatch: {binding_err or 'audited binding check failed'}",
            ),
            declared_files=(),
            truth_branch=truth_branch,
            audited_ref=audited_ref,
            audited_sha=gate_input.audited_sha,
        )

    base_sha = _resolve_commit_optional(repo, gate_input.base_commit, runner=runner)
    if base_sha is None:
        return DeclaredFilesGateResult(
            status="failed",
            code="binding_sha_mismatch",
            findings=(
                f"binding_sha_mismatch: base commit {gate_input.base_commit!r} does not resolve",
            ),
            declared_files=(),
            truth_branch=truth_branch,
            audited_ref=audited_ref,
            audited_sha=logged_sha,
        )
    target_sha = _resolve_commit_optional(repo, target_commit, runner=runner)
    if target_sha is None:
        return DeclaredFilesGateResult(
            status="failed",
            code="binding_sha_mismatch",
            findings=(
                f"binding_sha_mismatch: target commit {target_commit!r} does not resolve",
            ),
            declared_files=(),
            truth_branch=truth_branch,
            audited_ref=audited_ref,
            audited_sha=logged_sha,
        )

    _, _, _, _, all_declared = _parse_name_status(
        repo, f"{base_sha}..{logged_sha}", runner=runner
    )
    declared_files = tuple(sorted(all_declared))

    repairs_by_path: dict[str, list[RepairFinding]] = {}
    for repair in gate_input.mechanical_repairs:
        norm = Path(repair.path).as_posix()
        repairs_by_path.setdefault(norm, []).append(repair)

    findings: list[str] = []
    first_code: str | None = None
    sync_base_sha = _resolve_sync_base_sha(
        repo,
        target_sha=target_sha,
        base_sha=base_sha,
        base_branch_ref=base_branch_ref,
        runner=runner,
    )

    for rel_path in declared_files:
        audited_text = _git_show_optional(repo, logged_sha, rel_path, runner=runner)
        target_text = _git_show_optional(repo, target_sha, rel_path, runner=runner)
        if _DECISION_RECORD_RE.search(rel_path) is not None:
            if audited_text == target_text:
                continue
            findings.append(
                f"decision_record_modified: declared Decision Record {rel_path!r} differs from audited head {logged_sha}"
            )
            if first_code is None:
                first_code = "decision_record_modified"
            continue
        if audited_text == target_text and sync_base_sha is None:
            continue
        baseline_text, merge_conflict = _resolve_merged_declared_baseline(
            repo,
            base_sha=base_sha,
            sync_base_sha=sync_base_sha,
            rel_path=rel_path,
            audited_text=audited_text,
            runner=runner,
        )
        if merge_conflict:
            findings.append(
                f"declared_file_modified: 3-way merge conflict on declared file {rel_path!r} between audited head {logged_sha} and {sync_base_sha}"
            )
            if first_code is None:
                first_code = "declared_file_modified"
            continue
        if baseline_text is None and target_text is None:
            continue
        if baseline_text is None or target_text is None:
            findings.append(
                f"declared_file_modified: declared file {rel_path!r} presence differs between audited head {logged_sha} and {target_sha}"
            )
            if first_code is None:
                first_code = "declared_file_modified"
            continue

        repaired_text = baseline_text
        for repair in repairs_by_path.get(rel_path, ()):
            if (
                repair.kind in MECHANICAL_REPAIR_KINDS
                and repair.old_text in repaired_text
            ):
                repaired_text = repaired_text.replace(
                    repair.old_text, repair.new_text, 1
                )

        if repaired_text == target_text:
            continue
        if rel_path.endswith(".spec.md") and _is_slug_link_only_text_diff(
            repaired_text, target_text
        ):
            continue

        findings.append(
            f"declared_file_modified: declared file {rel_path!r} differs from audited head {logged_sha} beyond slug links and recorded Mechanical Repairs"
        )
        if first_code is None:
            first_code = "declared_file_modified"

    if findings:
        return DeclaredFilesGateResult(
            status="failed",
            code=first_code,
            findings=tuple(findings),
            declared_files=declared_files,
            truth_branch=truth_branch,
            audited_ref=audited_ref,
            audited_sha=logged_sha,
        )

    return DeclaredFilesGateResult(
        status="passed",
        code=None,
        findings=(),
        declared_files=declared_files,
        truth_branch=truth_branch,
        audited_ref=audited_ref,
        audited_sha=logged_sha,
    )


def _spec_file_in_tree(
    repo: Path,
    ref: str,
    node_dir: str,
    *,
    runner: CommandRunner,
) -> str | None:
    proc = _git(
        ["ls-tree", "--name-only", ref, f"{node_dir}/"], repo=repo, runner=runner
    )
    if proc.returncode != 0:
        return None
    for line in proc.stdout.splitlines():
        rel = line.strip()
        if rel.endswith(".spec.md"):
            return rel
    return None


def _normalize_target_path(raw_target: str, node_dir: str) -> str | None:
    clean = raw_target.split("#", 1)[0].strip()
    if not clean or clean.startswith(("http://", "https://", "mailto:")):
        return None
    if clean.startswith(f"{_TREE_ROOT_NAME}/") or clean == _TREE_ROOT_NAME:
        return Path(os.path.normpath(clean)).as_posix()
    joined = Path(os.path.normpath(str(Path(node_dir) / clean))).as_posix()
    if joined.startswith(".."):
        return None
    return joined


def _extract_spec_references(spec_text: str, node_dir: str) -> set[str]:
    refs: set[str] = set()
    for target in _MARKDOWN_LINK_RE.findall(spec_text):
        norm = _normalize_target_path(target, node_dir)
        if norm is not None:
            refs.add(norm)
    for span in _CODE_SPAN_RE.findall(spec_text):
        cleaned = span.strip()
        if cleaned.startswith(f"{_TREE_ROOT_NAME}/"):
            refs.add(Path(os.path.normpath(cleaned)).as_posix())
    return refs


def _path_existed_in_tree(
    repo: Path,
    ref: str,
    rel_path: str,
    *,
    runner: CommandRunner,
) -> bool:
    proc = _git(
        ["ls-tree", "-r", "--name-only", ref, "--", rel_path], repo=repo, runner=runner
    )
    return proc.returncode == 0 and bool(proc.stdout.strip())


def cut_application_branch(
    repo: Path,
    *,
    change_number: int,
    base_commit: str,
    audited_sha: str,
    truth_branch: str | None = None,
    audited_ref: str | None = None,
    runner: CommandRunner = default_runner,
) -> ApplicationBranchCutResult:
    """Verify audited binding and cut apply/<N> from the audited head without modifying change/<N>."""
    if change_number < 1:
        raise ApplyError(f"change_number must be positive, got {change_number}")
    resolved_truth = truth_branch or f"change/{change_number}"
    resolved_ref = audited_ref or _latest_binding_ref(
        repo, change_number, "audited", runner=runner
    )
    apply_branch = f"apply/{change_number}"

    logged_sha, err = _verify_audited_binding(
        repo,
        change_number=change_number,
        audited_sha=audited_sha,
        truth_branch=resolved_truth,
        audited_ref=resolved_ref,
        runner=runner,
    )
    if err is not None or logged_sha is None:
        raise ApplyError(f"binding_sha_mismatch: {err}", code="binding_sha_mismatch")

    base_sha = _resolve_commit_optional(repo, base_commit, runner=runner)
    if base_sha is None:
        raise ApplyError(f"Base commit {base_commit!r} does not resolve")

    _, _, _, _, truth_paths = _parse_name_status(
        repo, f"{base_sha}..{logged_sha}", runner=runner
    )
    node_dirs: set[str] = set()
    for rel in truth_paths:
        nd = _node_dir_for_path(rel)
        if nd is not None:
            node_dirs.add(nd)
    ordered_nodes = tuple(sorted(node_dirs, key=_node_sort_key))

    exists_proc = _git(
        ["show-ref", "--verify", "--quiet", f"refs/heads/{apply_branch}"],
        repo=repo,
        runner=runner,
    )
    if exists_proc.returncode == 0:
        raise ApplyError(f"Application branch {apply_branch!r} already exists")

    _git_checked(["checkout", "-b", apply_branch, logged_sha], repo=repo, runner=runner)
    return ApplicationBranchCutResult(
        branch=apply_branch,
        head=logged_sha,
        truth_branch=resolved_truth,
        audited_ref=resolved_ref,
        audited_sha=logged_sha,
        affected_nodes=ordered_nodes,
    )


def preserve_application_branch(
    repo: Path,
    *,
    change_number: int,
    apply_branch: str | None = None,
    target_slot: int | None = None,
    remote: str = "origin",
    runner: CommandRunner = default_runner,
) -> PreserveBranchResult:
    """Push apply/<N> head to an immutable refs/changes/<N>/kept-apply/<k> ref without force-push."""
    if change_number < 1:
        raise ApplyError(f"change_number must be positive, got {change_number}")
    branch = apply_branch or f"apply/{change_number}"
    head_sha = _resolve_commit_optional(repo, f"refs/heads/{branch}", runner=runner)
    if head_sha is None:
        raise ApplyError(f"Application branch {branch!r} does not resolve")

    prefix = f"refs/changes/{change_number}/kept-apply/"
    ls_proc = _git(["ls-remote", remote, f"{prefix}*"], repo=repo, runner=runner)
    if ls_proc.returncode != 0:
        detail = (ls_proc.stderr or ls_proc.stdout).strip()
        raise ApplyError(f"git ls-remote {remote} failed: {detail}")

    existing_slots: dict[int, str] = {}
    for line in ls_proc.stdout.splitlines():
        parts = line.strip().split()
        if len(parts) < 2:
            continue
        sha_val, ref_name = parts[0], parts[1]
        if ref_name.startswith(prefix):
            suffix = ref_name[len(prefix) :]
            if suffix.isdigit():
                existing_slots[int(suffix)] = sha_val

    if target_slot is not None:
        if target_slot < 1:
            raise ApplyError(f"target_slot must be positive, got {target_slot}")
        if target_slot in existing_slots:
            raise ApplyError(
                f"binding_exists: {prefix}{target_slot} already exists on {remote}",
                code="binding_exists",
            )
        slot = target_slot
    else:
        slot = max(existing_slots, default=0) + 1

    target_ref = f"{prefix}{slot}"
    push_proc = _git(
        ["push", remote, f"{head_sha}:{target_ref}"],
        repo=repo,
        runner=runner,
    )
    if push_proc.returncode != 0:
        detail = (push_proc.stderr or push_proc.stdout).strip()
        lower_detail = detail.lower()
        if (
            "already exists" in lower_detail
            or "non-fast-forward" in lower_detail
            or "rejected" in lower_detail
        ):
            raise ApplyError(
                f"binding_exists: {target_ref} already exists on {remote}: {detail}",
                code="binding_exists",
            )
        raise ApplyError(f"git push to {target_ref} failed: {detail}")

    return PreserveBranchResult(
        change_number=change_number,
        branch=branch,
        head=head_sha,
        kept_ref=target_ref,
        remote=remote,
    )


def run_rebase_check(
    repo: Path,
    *,
    check_input: RebaseCheckInput,
    runner: CommandRunner = default_runner,
) -> RebaseCheckResult:
    """Run the five-part rebase check against the default branch, rebasing apply/<N> only on pass."""
    truth_branch = check_input.truth_branch or f"change/{check_input.change_number}"
    apply_branch = check_input.apply_branch or f"apply/{check_input.change_number}"
    audited_ref = check_input.audited_ref or _latest_binding_ref(
        repo, check_input.change_number, "audited", runner=runner
    )
    default_branch = check_input.default_branch

    pre_head = _resolve_commit_optional(
        repo, f"refs/heads/{apply_branch}", runner=runner
    )

    if check_input.open_blockers:
        return RebaseCheckResult(
            change_id=check_input.change_id,
            status="waiting_on_blockers",
            recommended_maturity="Applicable",
            lower_to_sliced=False,
            findings=tuple(
                f"open blocking Change: {blk}" for blk in check_input.open_blockers
            ),
            failure_codes=(),
            rebased_head=None,
            pre_check_head=pre_head,
        )

    logged_sha, binding_err = _verify_audited_binding(
        repo,
        change_number=check_input.change_number,
        audited_sha=check_input.audited_sha,
        truth_branch=truth_branch,
        audited_ref=audited_ref,
        runner=runner,
    )
    if binding_err is not None or logged_sha is None:
        return RebaseCheckResult(
            change_id=check_input.change_id,
            status="failed",
            recommended_maturity="Sliced",
            lower_to_sliced=True,
            findings=(f"binding-sha-mismatch: {binding_err}",),
            failure_codes=("binding-sha-mismatch",),
            rebased_head=None,
            pre_check_head=pre_head,
        )

    base_sha = _resolve_commit_optional(repo, check_input.base_commit, runner=runner)
    default_sha = _resolve_commit_optional(repo, default_branch, runner=runner)
    if base_sha is None or default_sha is None or pre_head is None:
        return RebaseCheckResult(
            change_id=check_input.change_id,
            status="failed",
            recommended_maturity="Sliced",
            lower_to_sliced=True,
            findings=(
                f"binding-sha-mismatch: missing base ({base_sha!r}), default ({default_sha!r}), or apply ({pre_head!r}) ref",
            ),
            failure_codes=("binding-sha-mismatch",),
            rebased_head=None,
            pre_check_head=pre_head,
        )

    truth_added, _, truth_deleted, truth_renames, truth_all = _parse_name_status(
        repo, f"{base_sha}..{logged_sha}", runner=runner
    )
    main_added, _, _, _, main_all = _parse_name_status(
        repo, f"{base_sha}..{default_sha}", runner=runner
    )

    touched_node_dirs: set[str] = set()
    for rel in truth_all:
        nd = _node_dir_for_path(rel)
        if nd is not None:
            touched_node_dirs.add(nd)

    deleted_or_moved_dirs: set[str] = set()
    for rel in truth_deleted:
        if rel.endswith(".spec.md"):
            nd = _node_dir_for_path(rel)
            if nd is not None:
                deleted_or_moved_dirs.add(nd)
    for old_p, new_p in truth_renames:
        old_nd = _node_dir_for_path(old_p)
        new_nd = _node_dir_for_path(new_p)
        if old_nd is not None and old_nd != new_nd:
            deleted_or_moved_dirs.add(old_nd)

    findings: list[str] = []
    codes: list[str] = []

    def _add_failure(code: str, detail: str) -> None:
        if code not in codes:
            codes.append(code)
        findings.append(f"{code}: {detail}")

    # Failure 1b: file name or sibling Index collision on newly added Nodes / Decision Records
    truth_new_entries: list[tuple[str, str, tuple[int, ...] | None, str]] = []
    seen_truth_new: set[str] = set()
    for rel in sorted(truth_added):
        if rel.endswith((".adr.md", ".pdr.md")):
            parent = Path(rel).parent.as_posix()
            name = Path(rel).name
            if rel not in seen_truth_new and not _path_existed_in_tree(
                repo, base_sha, rel, runner=runner
            ):
                seen_truth_new.add(rel)
                truth_new_entries.append((parent, name, _parse_index_tuple(name), rel))
        elif rel.endswith(".spec.md"):
            nd = _node_dir_for_path(rel)
            if (
                nd is not None
                and nd not in seen_truth_new
                and not _path_existed_in_tree(repo, base_sha, nd, runner=runner)
            ):
                seen_truth_new.add(nd)
                parent = Path(nd).parent.as_posix()
                name = Path(nd).name
                truth_new_entries.append((parent, name, _parse_index_tuple(name), nd))

    main_new_entries: list[tuple[str, str, tuple[int, ...] | None, str]] = []
    seen_main_new: set[str] = set()
    for rel in sorted(main_added):
        if rel.endswith((".adr.md", ".pdr.md")):
            parent = Path(rel).parent.as_posix()
            name = Path(rel).name
            if rel not in seen_main_new and not _path_existed_in_tree(
                repo, base_sha, rel, runner=runner
            ):
                seen_main_new.add(rel)
                main_new_entries.append((parent, name, _parse_index_tuple(name), rel))
        elif rel.endswith(".spec.md"):
            nd = _node_dir_for_path(rel)
            if (
                nd is not None
                and nd not in seen_main_new
                and not _path_existed_in_tree(repo, base_sha, nd, runner=runner)
            ):
                seen_main_new.add(nd)
                parent = Path(nd).parent.as_posix()
                name = Path(nd).name
                main_new_entries.append((parent, name, _parse_index_tuple(name), nd))

    for t_parent, t_name, t_idx, t_path in truth_new_entries:
        for m_parent, m_name, m_idx, m_path in main_new_entries:
            if t_parent != m_parent:
                continue
            if t_name == m_name or (t_idx is not None and m_idx == t_idx):
                _add_failure(
                    "name-or-index-collision",
                    f"{t_path} collides with {default_branch} addition {m_path}",
                )

    # Failure 2: Governing Decision Record added or edited at Index <= touched Node in Node dir or ancestor
    for rel in sorted(main_all):
        if not rel.endswith((".adr.md", ".pdr.md")):
            continue
        dec_parent = Path(rel).parent.as_posix()
        dec_idx = _parse_index_tuple(Path(rel).name)
        if dec_idx is None:
            continue
        for nd in sorted(touched_node_dirs):
            nd_path = Path(nd)
            # Check Node's own directory (index <= Node's own index) and ancestor directories
            cur = nd_path
            while len(cur.parts) >= 2 and cur.parts[0] == _TREE_ROOT_NAME:
                cur_idx = _parse_index_tuple(cur.name)
                if (
                    cur_idx is not None
                    and (
                        dec_parent == cur.parent.as_posix()
                        or dec_parent == cur.as_posix()
                    )
                    and dec_idx <= cur_idx
                ):
                    _add_failure(
                        "governing-decision-changed",
                        f"Decision Record {rel} governs {nd}",
                    )
                    break
                cur = cur.parent

    # Failure 3: Cited Decision Record, linked contract, or lower-Index provider spec edited
    for nd in sorted(touched_node_dirs):
        spec_texts: list[str] = []
        for ref_name in (logged_sha, base_sha):
            spec_rel = _spec_file_in_tree(repo, ref_name, nd, runner=runner)
            if spec_rel is not None:
                text = _git_show_optional(repo, ref_name, spec_rel, runner=runner)
                if text is not None:
                    spec_texts.append(text)
        refs: set[str] = set()
        for text in spec_texts:
            refs.update(_extract_spec_references(text, nd))

        nd_idx = _parse_index_tuple(Path(nd).name)
        for rel in sorted(main_all):
            if rel.endswith((".adr.md", ".pdr.md")) and rel in refs:
                _add_failure(
                    "cited-decision-changed",
                    f"cited Decision Record {rel} changed on {default_branch} for {nd}",
                )
            elif "contracts" in Path(rel).parts and (
                rel in refs or Path(rel).parent.as_posix() in refs
            ):
                _add_failure(
                    "linked-contract-changed",
                    f"linked contract {rel} changed on {default_branch} for {nd}",
                )
            elif rel.endswith(".spec.md"):
                prov_dir = _node_dir_for_path(rel)
                if prov_dir is None or prov_dir == nd:
                    continue
                if rel not in refs and prov_dir not in refs:
                    continue
                prov_idx = _parse_index_tuple(Path(prov_dir).name)
                if nd_idx is not None and prov_idx is not None and prov_idx < nd_idx:
                    _add_failure(
                        "provider-spec-changed",
                        f"consumed lower-Index provider {rel} changed on {default_branch} for {nd}",
                    )

    # Failure 4: Malleability changed on a touched Node after Base
    for nd in sorted(touched_node_dirs):
        base_spec_rel = _spec_file_in_tree(repo, base_sha, nd, runner=runner)
        head_spec_rel = _spec_file_in_tree(repo, default_sha, nd, runner=runner)
        if base_spec_rel is None or head_spec_rel is None:
            continue
        base_text = _git_show_optional(repo, base_sha, base_spec_rel, runner=runner)
        head_text = _git_show_optional(repo, default_sha, head_spec_rel, runner=runner)
        if base_text is None or head_text is None:
            continue
        base_mal = _extract_malleability(base_text)
        head_mal = _extract_malleability(head_text)
        if base_mal != head_mal:
            _add_failure(
                "malleability-changed",
                f"Malleability of {nd} changed from {base_mal!r} to {head_mal!r} on {default_branch}",
            )

    # Failure 5: Change inside subtree of a Node that truth branch deletes or moves
    for dead_dir in sorted(deleted_or_moved_dirs):
        for rel in sorted(main_all):
            if rel == dead_dir or rel.startswith(dead_dir + "/"):
                _add_failure(
                    "deleted-or-moved-branch-changed",
                    f"{default_branch} changed {rel} inside deleted or moved Node {dead_dir}",
                )

    if findings:
        return RebaseCheckResult(
            change_id=check_input.change_id,
            status="failed",
            recommended_maturity="Sliced",
            lower_to_sliced=True,
            findings=tuple(findings),
            failure_codes=tuple(codes),
            rebased_head=None,
            pre_check_head=pre_head,
        )

    # Failure 1a / Clean rebase: rebase apply/<N> onto default_branch
    anc_proc = _git(
        ["merge-base", "--is-ancestor", default_sha, pre_head],
        repo=repo,
        runner=runner,
    )
    if anc_proc.returncode == 0:
        return RebaseCheckResult(
            change_id=check_input.change_id,
            status="passed",
            recommended_maturity="Applicable",
            lower_to_sliced=False,
            findings=(),
            failure_codes=(),
            rebased_head=pre_head,
            pre_check_head=pre_head,
        )

    orig_branch = _current_branch(repo, runner=runner)
    if orig_branch != apply_branch:
        _git_checked(["checkout", apply_branch], repo=repo, runner=runner)

    rebase_proc = _git(["rebase", default_branch], repo=repo, runner=runner)
    if rebase_proc.returncode != 0:
        detail = (rebase_proc.stderr or rebase_proc.stdout).strip()
        _git(["rebase", "--abort"], repo=repo, runner=runner)
        if orig_branch is not None and orig_branch != apply_branch:
            _git(["checkout", orig_branch], repo=repo, runner=runner)
        return RebaseCheckResult(
            change_id=check_input.change_id,
            status="failed",
            recommended_maturity="Sliced",
            lower_to_sliced=True,
            findings=(
                f"git-conflict: rebase of {apply_branch} onto {default_branch} conflicted: {detail}",
            ),
            failure_codes=("git-conflict",),
            rebased_head=None,
            pre_check_head=pre_head,
        )

    rebased_head = _git_checked(["rev-parse", "HEAD"], repo=repo, runner=runner).strip()
    return RebaseCheckResult(
        change_id=check_input.change_id,
        status="passed",
        recommended_maturity="Applicable",
        lower_to_sliced=False,
        findings=(),
        failure_codes=(),
        rebased_head=rebased_head,
        pre_check_head=pre_head,
    )


@dataclass(frozen=True)
class RoundLaunchResult:
    """Result of launching one Author, Fixer, or Verifier Round via launch assembly."""

    status: str  # "launched" | "cap_reached" | "oversized_changeset"
    release_change: bool
    subsection: str
    role: str
    move: str
    round_number: int
    round_cap: int
    agent: str | None
    prompt_text: str | None
    launch_prompt: LaunchPrompt | None
    requires_coherence_split: bool = False
    changed_files: int | None = None
    net_diff_lines: int | None = None
    max_files: int | None = None
    max_diff_lines: int | None = None
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "status": self.status, "release_change": self.release_change, "subsection": self.subsection,
            "role": self.role, "move": self.move, "round_number": self.round_number, "round_cap": self.round_cap,
            "agent": self.agent, "prompt_text": self.prompt_text, "requires_coherence_split": self.requires_coherence_split,
        }
        if self.changed_files is not None:
            out.update({"changed_files": self.changed_files, "net_diff_lines": self.net_diff_lines, "max_files": self.max_files, "max_diff_lines": self.max_diff_lines})
        if self.reason is not None:
            out["reason"] = self.reason
        return out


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
    base_commit: str | None = None,
    commit: str | None = None,
    earlier_artifacts: str | None = None,
    earlier_verdicts: str | None = None,
    fixer_instructions: str | None = None,
    launcher_reasoning: str | None = None,
    query_output: str | None = None,
    oversized_override: Mapping[str, Any] | Path | str | None = None,
    max_files: int | None = None,
    max_diff_lines: int | None = None,
    orchestration_config: Path | None = None,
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

    if normalized_role == "verifier" and base_commit is not None and commit is not None:
        sr = check_changeset_size(repo, base_ref=base_commit, head_ref=commit, max_files=max_files, max_diff_lines=max_diff_lines, oversized_override=oversized_override, orchestration_config=orchestration_config, runner=runner)
        if not sr.admitted:
            return RoundLaunchResult(
                status="oversized_changeset", release_change=False, subsection=current_subsection, role=normalized_role, move=move,
                round_number=round_number, round_cap=round_cap, agent=None, prompt_text=None, launch_prompt=None, requires_coherence_split=True,
                changed_files=sr.changed_files, net_diff_lines=sr.net_diff_lines, max_files=sr.max_files, max_diff_lines=sr.max_diff_lines, reason=sr.reason,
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
    branch = _current_branch(repo, runner=runner)
    if branch is not None and _TRUTH_BRANCH_RE.match(branch):
        return MechanicalRepairResult(
            status="refused",
            path=normalized_path,
            kind=finding.kind,
            reason=f"apply_mechanical_repair refuses truth branch {branch!r}; never commit on a truth branch",
            commit_sha=None,
            validate_passed=False,
            invalidated_passed=False,
        )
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
    num_match = _CHANGE_NUM_RE.search(handoff.change_id.strip())
    if num_match is None:
        raise ApplyError(
            f"Handoff change_id {handoff.change_id!r} must end with a positive Change number"
        )
    expected_apply_branch = f"apply/{int(num_match.group(1))}"
    branch_val = handoff.branch.strip()
    if _TRUTH_BRANCH_RE.match(branch_val):
        raise ApplyError(
            f"Handoff must name Application branch {expected_apply_branch!r}, never truth branch {branch_val!r}"
        )
    if branch_val != expected_apply_branch:
        raise ApplyError(
            f"Handoff must name Application branch {expected_apply_branch!r}, got {branch_val!r}"
        )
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
    declared_files_gate: DeclaredFilesGateInput | None = None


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
            elif close_input.declared_files_gate is not None:
                dfg_result = check_declared_files_gate(
                    repo,
                    target_commit=close_input.merge_commit,
                    gate_input=close_input.declared_files_gate,
                    runner=runner,
                )
                if dfg_result.status != "passed":
                    reasons.extend(dfg_result.findings)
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


def _parse_declared_files_gate(
    raw: Mapping[str, Any] | None,
) -> DeclaredFilesGateInput | None:
    if raw is None:
        return None
    repairs = tuple(
        RepairFinding(
            path=str(r["path"]),
            kind=str(r["kind"]),
            old_text=str(r["old_text"]),
            new_text=str(r["new_text"]),
            summary=str(r.get("summary", "")),
        )
        for r in raw.get("mechanical_repairs", ())
    )
    return DeclaredFilesGateInput(
        change_number=int(raw["change_number"]),
        base_commit=str(raw["base_commit"]),
        audited_sha=str(raw["audited_sha"]),
        truth_branch=raw.get("truth_branch"),
        audited_ref=raw.get("audited_ref"),
        mechanical_repairs=repairs,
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
        "check", help="Run the five-part rebase check against the default branch."
    )
    p_check.add_argument("--repo", type=Path, required=True)
    p_check.add_argument("--record-file", type=Path, required=True)
    p_check.add_argument("--default-branch", default="main")
    p_check.add_argument("--format", choices=("text", "json"), default="json")

    p_cut = sub.add_parser(
        "cut", help="Verify audited binding and cut apply/<N> from the audited head."
    )
    p_cut.add_argument("--repo", type=Path, required=True)
    p_cut.add_argument("--change", dest="change_number", type=int, required=True)
    p_cut.add_argument("--base", dest="base_commit", required=True)
    p_cut.add_argument("--audited-sha", required=True)
    p_cut.add_argument("--truth-branch", default=None)
    p_cut.add_argument("--audited-ref", default=None)
    p_cut.add_argument("--format", choices=("text", "json"), default="json")

    p_preserve = sub.add_parser(
        "preserve",
        help="Preserve apply/<N> under an immutable kept-apply ref without force-push.",
    )
    p_preserve.add_argument("--repo", type=Path, required=True)
    p_preserve.add_argument("--change", dest="change_number", type=int, required=True)
    p_preserve.add_argument("--apply-branch", default=None)
    p_preserve.add_argument("--target-slot", type=int, default=None)
    p_preserve.add_argument("--remote", default="origin")
    p_preserve.add_argument("--format", choices=("text", "json"), default="json")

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
    p_round.add_argument("--base-commit")
    p_round.add_argument("--commit")
    p_round.add_argument("--oversized-override-file", type=Path)
    p_round.add_argument("--max-files", type=int)
    p_round.add_argument("--max-diff-lines", type=int)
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
    p_pr.add_argument("--oversized-override-file", type=Path)
    p_pr.add_argument("--max-files", type=int)
    p_pr.add_argument("--max-diff-lines", type=int)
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
            check_in = RebaseCheckInput(
                change_id=str(raw["change_id"]),
                change_number=int(raw["change_number"]),
                base_commit=str(raw["base_commit"]),
                audited_sha=str(raw["audited_sha"]),
                truth_branch=raw.get("truth_branch"),
                apply_branch=raw.get("apply_branch"),
                audited_ref=raw.get("audited_ref"),
                open_blockers=tuple(str(b) for b in raw.get("open_blockers", ())),
                default_branch=str(raw.get("default_branch", args.default_branch)),
            )
            res_dict = run_rebase_check(
                args.repo,
                check_input=check_in,
                runner=runner,
            ).to_dict()
        elif args.command == "cut":
            res_dict = cut_application_branch(
                args.repo,
                change_number=args.change_number,
                base_commit=args.base_commit,
                audited_sha=args.audited_sha,
                truth_branch=args.truth_branch,
                audited_ref=args.audited_ref,
                runner=runner,
            ).to_dict()
        elif args.command == "preserve":
            res_dict = preserve_application_branch(
                args.repo,
                change_number=args.change_number,
                apply_branch=args.apply_branch,
                target_slot=args.target_slot,
                remote=args.remote,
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
                base_commit=args.base_commit,
                commit=args.commit,
                oversized_override=args.oversized_override_file,
                max_files=args.max_files,
                max_diff_lines=args.max_diff_lines,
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
                declared_files_gate=_parse_declared_files_gate(
                    raw.get("declared_files_gate")
                ),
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
                oversized_override=args.oversized_override_file,
                max_files=args.max_files,
                max_diff_lines=args.max_diff_lines,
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
                        declared_files_gate=_parse_declared_files_gate(
                            mr_raw.get("declared_files_gate")
                            or raw.get("declared_files_gate")
                        ),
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
