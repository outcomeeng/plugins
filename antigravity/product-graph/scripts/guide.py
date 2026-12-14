"""Render and verify canonical AGENTS.md with thin CLAUDE.md and GEMINI.md deltas."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from runtime import CommandRunner, default_runner

BUDGET_BYTES: Final = 24_000
AGENTS_FILE: Final = "AGENTS.md"
CLAUDE_FILE: Final = "CLAUDE.md"
GEMINI_FILE: Final = "GEMINI.md"
ROOT_GUIDE_FILES: Final[tuple[str, str, str]] = (AGENTS_FILE, CLAUDE_FILE, GEMINI_FILE)
PRODUCT_PART_LINE: Final = b"## This repository"
PRODUCT_PART_RELPATH: Final = Path("spx") / "local" / "product-part.md"
VALID_VISIBILITIES: Final[tuple[str, str]] = ("public", "private")
DEFAULT_VISIBILITY: Final = "public"
VALID_HARNESSES: Final[tuple[str, str]] = ("claude", "agy")
BUNDLED_BASE_GUIDE: Final = (
    Path(__file__).resolve().parents[1]
    / "skills"
    / "product-graph"
    / "assets"
    / "base-guide.tmpl"
)

_HARNESS_OPEN_RE: Final = re.compile(r"^[ \t]*<!-- harness:(claude|agy) -->[ \t]*$")
_HARNESS_CLOSE_RE: Final = re.compile(r"^[ \t]*<!-- /harness:(claude|agy) -->[ \t]*$")
_HARNESS_ANY_RE: Final = re.compile(r"<!--\s*/?harness(?::|\b)")
_MULTI_NEWLINE_RE: Final = re.compile(r"\n{3,}")

PRIVACY_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    (
        "open_artifacts_link",
        re.compile(
            r"https?://artifacts\.outcome\.engineering/a/[A-Za-z0-9_-]+",
            re.IGNORECASE,
        ),
    ),
    (
        "private_org_url",
        re.compile(
            r"https?://github\.com/(?:outcomeeng/(?:changes|methodology|orchestration)|(?:silvarbor|leoherds)/changes)(?:/|$)",
            re.IGNORECASE,
        ),
    ),
    (
        "local_home_path",
        re.compile(
            r"(?:/Users/[A-Za-z0-9._-]+|/home/[A-Za-z0-9._-]+|[A-Za-z]:\\Users\\[A-Za-z0-9._-]+|/(?:private/)?var/folders/|(?:~|\$HOME)/\.(?:claude|codex|gemini|oa-bus|config/engineering\.outcome)/)"
        ),
    ),
    (
        "session_or_bot_id",
        re.compile(
            r"(?:conversation://[0-9a-f-]+|bot:[0-9a-f-]{36}|orca\s+orchestration|\b20\d{2}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}(?:-\d{3})?-[0-9a-f]{6,}\b|(?:session_id|session|conversation_id)\s*[:=]\s*[0-9a-f-]{8,})",
            re.IGNORECASE,
        ),
    ),
    (
        "user_or_host_metadata",
        re.compile(
            r"(?:^\s*(?:machine|hostname|holderMachine|worktree)\s*[:=]|[A-Za-z0-9._-]+@[A-Za-z0-9._-]+\.local)",
            re.IGNORECASE,
        ),
    ),
)

_FRONT_MATTER_KEY_RE: Final = re.compile(r"^[A-Za-z0-9_-]+$")


class GuideError(RuntimeError):
    """Raised when root guides fail shape validation, privacy, visibility, budget, or drift checks."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        files: Sequence[str] = (),
        detail: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.files = tuple(files)
        self.detail = dict(detail) if detail is not None else None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "files": list(self.files),
        }
        if self.detail is not None:
            payload["detail"] = dict(self.detail)
        return payload


@dataclass(frozen=True)
class BaseGuideParts:
    """Bundled Base Guide split into harness-neutral common prefix and harness-specific spans."""

    common_prefix: bytes
    claude_spans: str
    agy_spans: str


@dataclass(frozen=True)
class FileBudget:
    """Measured byte size of one root guide file against the 24000-byte ceiling."""

    name: str
    size_bytes: int
    budget_bytes: int = BUDGET_BYTES
    missing: bool = False

    @property
    def overage_bytes(self) -> int:
        return max(0, self.size_bytes - self.budget_bytes)

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.name,
            "sizeBytes": self.size_bytes,
            "budgetBytes": self.budget_bytes,
            "overageBytes": self.overage_bytes,
            "missing": self.missing,
        }

    def format_line(self) -> str:
        if self.missing:
            return f"{self.name}: missing (0 / {self.budget_bytes} bytes)"
        base = f"{self.name}: {self.size_bytes} / {self.budget_bytes} bytes"
        if self.overage_bytes > 0:
            return f"{base} (overage: {self.overage_bytes} bytes)"
        return base


@dataclass(frozen=True)
class PrivacyFinding:
    """One privacy-guard match in a Base Guide, Product Part, or rendered root guide."""

    file: str
    line: int
    rule: str
    match: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "line": self.line,
            "rule": self.rule,
            "match": self.match,
        }

    def format_line(self) -> str:
        return f"{self.file}:{self.line} [{self.rule}] {self.match}"


def scan_privacy(raw: bytes, *, filename: str, start_line: int = 1) -> list[PrivacyFinding]:
    """Scan UTF-8 bytes line by line against all five privacy-guard classes."""
    text = raw.decode("utf-8", errors="replace")
    findings: list[PrivacyFinding] = []
    for line_no, line in enumerate(text.splitlines(), start=start_line):
        for rule_name, pattern in PRIVACY_PATTERNS:
            for match in pattern.finditer(line):
                findings.append(
                    PrivacyFinding(
                        file=filename,
                        line=line_no,
                        rule=rule_name,
                        match=match.group(0),
                    )
                )
    return findings


def split_base_guide(raw: bytes, *, filename: str = "base-guide.tmpl") -> BaseGuideParts:
    """Split a Base Guide into harness-neutral common prefix, Claude spans, and Antigravity spans."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise GuideError(
            "shape_refused",
            f"{filename}: invalid UTF-8 in Base Guide",
            files=(filename,),
        ) from exc

    common_lines: list[str] = []
    blocks: dict[str, list[str]] = {"claude": [], "agy": []}
    active_harness: str | None = None
    active_open_line = 0
    current_block: list[str] = []
    saw_blocks = False

    for line_no, line in enumerate(text.splitlines(keepends=True), start=1):
        stripped = line.rstrip("\r\n")
        open_match = _HARNESS_OPEN_RE.match(stripped)
        close_match = _HARNESS_CLOSE_RE.match(stripped)

        if open_match is not None:
            harness = open_match.group(1)
            if active_harness is not None:
                raise GuideError(
                    "shape_refused",
                    f"{filename}:{line_no}: nested harness marker '<!-- harness:{harness} -->' inside '{active_harness}' block opened at line {active_open_line}",
                    files=(filename,),
                )
            active_harness = harness
            active_open_line = line_no
            current_block = []
            saw_blocks = True
            continue

        if close_match is not None:
            harness = close_match.group(1)
            if active_harness is None:
                raise GuideError(
                    "shape_refused",
                    f"{filename}:{line_no}: stray closing harness marker '<!-- /harness:{harness} -->'",
                    files=(filename,),
                )
            if active_harness != harness:
                raise GuideError(
                    "shape_refused",
                    f"{filename}:{line_no}: mismatched closing marker '<!-- /harness:{harness} -->' for '{active_harness}' block opened at line {active_open_line}",
                    files=(filename,),
                )
            block_text = "".join(current_block).replace("\r\n", "\n").strip()
            if block_text:
                blocks[active_harness].append(block_text)
            active_harness = None
            active_open_line = 0
            current_block = []
            continue

        if _HARNESS_ANY_RE.search(stripped) is not None:
            raise GuideError(
                "shape_refused",
                f"{filename}:{line_no}: malformed or unrecognized harness marker line",
                files=(filename,),
            )

        if active_harness is not None:
            current_block.append(line)
        else:
            common_lines.append(line)

    if active_harness is not None:
        raise GuideError(
            "shape_refused",
            f"{filename}:{active_open_line}: unclosed harness marker '<!-- harness:{active_harness} -->'",
            files=(filename,),
        )

    common_text = "".join(common_lines)
    if saw_blocks:
        common_text = _MULTI_NEWLINE_RE.sub("\n\n", common_text.replace("\r\n", "\n"))
    common_prefix = (common_text.rstrip("\r\n") + "\n\n").encode("utf-8")

    return BaseGuideParts(
        common_prefix=common_prefix,
        claude_spans="\n\n".join(blocks["claude"]),
        agy_spans="\n\n".join(blocks["agy"]),
    )


def _find_product_part_offset(raw: bytes) -> int | None:
    """Return the byte offset of the first exact `## This repository` line, or None."""
    offset = 0
    for line in raw.splitlines(keepends=True):
        stripped = line.rstrip(b"\r\n")
        if stripped == PRODUCT_PART_LINE:
            return offset
        offset += len(line)
    return None


def split_root_guide(raw: bytes, *, filename: str) -> tuple[bytes, bytes]:
    """Split a root guide into bytes before `## This repository` and bytes from it onward."""
    offset = _find_product_part_offset(raw)
    if offset is None:
        raise GuideError(
            "shape_refused",
            f"{filename}: missing line '## This repository'",
            files=(filename,),
        )
    return raw[:offset], raw[offset:]


def _unquote_yaml_scalar(value: str, *, filename: str, line_no: int) -> str:
    stripped = value.strip()
    if not stripped:
        return ""
    if stripped[0] in ("'", '"'):
        quote = stripped[0]
        if len(stripped) < 2 or not stripped.endswith(quote):
            raise GuideError(
                "invalid_frontmatter",
                f"{filename}:{line_no}: unclosed quote in YAML front matter",
                files=(filename,),
            )
        return stripped[1:-1]
    if any(ch in stripped for ch in ("{", "}", "[", "]", "\t")):
        raise GuideError(
            "invalid_frontmatter",
            f"{filename}:{line_no}: malformed YAML front matter value",
            files=(filename,),
        )
    return stripped


def parse_product_part_source(
    raw: bytes,
    *,
    filename: str = "spx/local/product-part.md",
) -> tuple[str | None, bytes, int]:
    """Parse optional YAML front matter and return (visibility, product_part_bytes, start_line)."""
    lines = raw.splitlines(keepends=True)
    body_offset = 0
    body_start_line = 1
    declared_visibility: str | None = None

    if lines and lines[0].rstrip(b"\r\n") == b"---":
        closing_idx: int | None = None
        offset = len(lines[0])
        for idx in range(1, len(lines)):
            stripped_line = lines[idx].rstrip(b"\r\n")
            offset += len(lines[idx])
            if stripped_line == b"---":
                closing_idx = idx
                break
        if closing_idx is None:
            raise GuideError(
                "invalid_frontmatter",
                f"{filename}: unclosed YAML front matter",
                files=(filename,),
            )
        seen_keys: set[str] = set()
        for idx in range(1, closing_idx):
            line_no = idx + 1
            try:
                decoded = lines[idx].decode("utf-8").rstrip("\r\n")
            except UnicodeDecodeError as exc:
                raise GuideError(
                    "invalid_frontmatter",
                    f"{filename}:{line_no}: invalid UTF-8 in front matter",
                    files=(filename,),
                ) from exc
            if not decoded.strip() or decoded.lstrip().startswith("#"):
                continue
            if decoded[0] in (" ", "\t") or ":" not in decoded:
                raise GuideError(
                    "invalid_frontmatter",
                    f"{filename}:{line_no}: malformed YAML front matter entry",
                    files=(filename,),
                )
            key, _, raw_val = decoded.partition(":")
            key = key.strip()
            if not key or not _FRONT_MATTER_KEY_RE.match(key):
                raise GuideError(
                    "invalid_frontmatter",
                    f"{filename}:{line_no}: invalid front matter key {key!r}",
                    files=(filename,),
                )
            if key in seen_keys:
                raise GuideError(
                    "invalid_frontmatter",
                    f"{filename}:{line_no}: duplicate front matter key {key!r}",
                    files=(filename,),
                )
            seen_keys.add(key)
            val = _unquote_yaml_scalar(raw_val, filename=filename, line_no=line_no)
            if key == "visibility":
                if val not in VALID_VISIBILITIES:
                    raise GuideError(
                        "invalid_frontmatter",
                        f"{filename}:{line_no}: unrecognized visibility {val!r}; expected 'public' or 'private'",
                        files=(filename,),
                    )
                declared_visibility = val
        body_offset = offset
        body_start_line = closing_idx + 2

    body = raw[body_offset:]
    heading_offset = _find_product_part_offset(body)
    if heading_offset is None:
        raise GuideError(
            "shape_refused",
            f"{filename}: missing line '## This repository'",
            files=(filename,),
        )
    leading_text = body[:heading_offset].decode("utf-8", errors="replace")
    if leading_text.strip():
        raise GuideError(
            "invalid_frontmatter",
            f"{filename}: unexpected content before '## This repository' outside YAML front matter",
            files=(filename,),
        )
    heading_line = body_start_line + leading_text.count("\n")
    return declared_visibility, body[heading_offset:], heading_line


def expected_base_prefix(base_guide_bytes: bytes, *, filename: str = "base-guide.tmpl") -> bytes:
    """Return the normalized harness-neutral common Base Guide prefix preceding `## This repository`."""
    return split_base_guide(base_guide_bytes, filename=filename).common_prefix


def render_agents_guide(common_prefix: bytes, product_part_bytes: bytes) -> bytes:
    """Render canonical harness-neutral AGENTS.md preserving every byte of the Product Part."""
    return common_prefix + product_part_bytes


def render_claude_guide(claude_spans: str) -> bytes:
    """Render thin CLAUDE.md starting with `@AGENTS.md` plus Claude-specific spans only."""
    if claude_spans:
        return f"@AGENTS.md\n\n{claude_spans}\n".encode()
    return b"@AGENTS.md\n"


def render_gemini_guide(agy_spans: str) -> bytes | None:
    """Render thin GEMINI.md holding Antigravity spans only (or None when empty)."""
    if agy_spans:
        return f"{agy_spans}\n".encode()
    return None


def render_root_guide(
    base_guide_bytes: bytes,
    product_part_bytes: bytes,
    *,
    filename: str = "base-guide.tmpl",
) -> bytes:
    """Render canonical AGENTS.md from a Base Guide and verbatim Product Part."""
    parts = split_base_guide(base_guide_bytes, filename=filename)
    return render_agents_guide(parts.common_prefix, product_part_bytes)


def _load_bundled_base_guide(base_guide_path: Path | None) -> tuple[bytes, str]:
    target = base_guide_path if base_guide_path is not None else BUNDLED_BASE_GUIDE
    if not target.is_file():
        raise GuideError(
            "missing_base_guide",
            f"bundled Base Guide not found: {target}",
            files=(str(target),),
        )
    return target.read_bytes(), target.name


def _read_fallback_agents(repo: Path) -> tuple[bytes, bytes, bytes]:
    """Read existing AGENTS.md when spx/local/product-part.md is absent, verifying shape."""
    agents_path = repo / AGENTS_FILE
    if not agents_path.is_file():
        raise GuideError(
            "shape_refused",
            f"missing root guide file: {AGENTS_FILE}",
            files=(AGENTS_FILE,),
        )
    raw = agents_path.read_bytes()
    base_part, prod_part = split_root_guide(raw, filename=AGENTS_FILE)
    return raw, base_part, prod_part


def _resolve_visibility(
    *,
    explicit: str | None,
    front_matter: str | None,
) -> str:
    if explicit is not None:
        if explicit not in VALID_VISIBILITIES:
            raise GuideError(
                "invalid_visibility",
                f"unrecognized --visibility value {explicit!r}; expected 'public' or 'private'",
            )
        return explicit
    if front_matter is not None:
        return front_matter
    return DEFAULT_VISIBILITY


def verify_remote_visibility(
    repo: Path,
    *,
    visibility: str,
    runner: CommandRunner | None = None,
) -> None:
    """Confirm via `gh repo view --json visibility` that a private render does not target a PUBLIC repo."""
    if visibility != "private":
        return
    exec_runner = runner if runner is not None else default_runner
    proc = exec_runner(
        ["gh", "repo", "view", "--json", "visibility"],
        cwd=repo,
        check=False,
    )
    if proc.returncode != 0:
        raise GuideError(
            "remote_check_failed",
            f"gh repo view --json visibility failed (exit {proc.returncode}): {proc.stderr.strip()}",
            files=ROOT_GUIDE_FILES,
        )
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise GuideError(
            "remote_check_failed",
            "gh repo view --json visibility returned invalid JSON",
            files=ROOT_GUIDE_FILES,
        ) from exc
    remote_vis = str(payload.get("visibility", "")).strip().upper()
    if remote_vis == "PUBLIC":
        raise GuideError(
            "visibility_mismatch",
            "declared visibility is 'private' but GitHub remote repository visibility is PUBLIC; refusing to write",
            files=ROOT_GUIDE_FILES,
            detail={
                "declaredVisibility": "private",
                "remoteVisibility": "PUBLIC",
            },
        )


def _enforce_public_privacy(
    *,
    visibility: str,
    sources: Sequence[tuple[str, bytes, int]],
) -> None:
    if visibility != "public":
        return
    findings: list[PrivacyFinding] = []
    seen: set[tuple[str, int, str, str]] = set()
    for fname, raw, start_line in sources:
        for finding in scan_privacy(raw, filename=fname, start_line=start_line):
            key = (finding.file, finding.line, finding.rule, finding.match)
            if key not in seen:
                seen.add(key)
                findings.append(finding)
    if findings:
        files = tuple(dict.fromkeys(f.file for f in findings))
        summary = "; ".join(f.format_line() for f in findings)
        raise GuideError(
            "privacy_violation",
            f"public visibility privacy violation ({len(findings)} finding(s)): {summary}",
            files=files,
            detail={"findings": [f.to_dict() for f in findings]},
        )


def check_guides(
    repo: Path,
    *,
    base_guide_path: Path | None = None,
    visibility: str | None = None,
    verify_remote: bool = False,
    runner: CommandRunner | None = None,
) -> dict[str, Any]:
    """Check AGENTS.md, CLAUDE.md, and GEMINI.md against the bundled Base Guide and Product Part."""
    base_bytes, base_name = _load_bundled_base_guide(base_guide_path)
    parts = split_base_guide(base_bytes, filename=base_name)

    product_part_file = repo / PRODUCT_PART_RELPATH
    source_rel = PRODUCT_PART_RELPATH.as_posix()
    fm_visibility: str | None = None
    source_product_bytes: bytes | None = None
    source_start_line = 1
    fallback_agents: tuple[bytes, bytes, bytes] | None = None

    if product_part_file.is_file():
        fm_visibility, source_product_bytes, source_start_line = parse_product_part_source(
            product_part_file.read_bytes(),
            filename=source_rel,
        )
    else:
        fallback_agents = _read_fallback_agents(repo)

    effective_visibility = _resolve_visibility(
        explicit=visibility,
        front_matter=fm_visibility,
    )

    if verify_remote:
        verify_remote_visibility(repo, visibility=effective_visibility, runner=runner)

    expected_product_bytes = (
        source_product_bytes
        if source_product_bytes is not None
        else fallback_agents[2]  # type: ignore[index]
    )
    expected_agents = render_agents_guide(parts.common_prefix, expected_product_bytes)
    expected_claude = render_claude_guide(parts.claude_spans)
    expected_gemini = render_gemini_guide(parts.agy_spans)

    agents_path = repo / AGENTS_FILE
    claude_path = repo / CLAUDE_FILE
    gemini_path = repo / GEMINI_FILE

    disk_agents = agents_path.read_bytes() if agents_path.is_file() else None
    disk_claude = claude_path.read_bytes() if claude_path.is_file() else None
    disk_gemini = gemini_path.read_bytes() if gemini_path.is_file() else None

    privacy_sources: list[tuple[str, bytes, int]] = [(base_name, base_bytes, 1)]
    if source_product_bytes is not None:
        privacy_sources.append((source_rel, source_product_bytes, source_start_line))
    elif fallback_agents is not None:
        fb_start = fallback_agents[1].decode("utf-8", errors="replace").count("\n") + 1
        privacy_sources.append((AGENTS_FILE, fallback_agents[2], fb_start))

    privacy_sources.append((AGENTS_FILE, expected_agents, 1))
    privacy_sources.append((CLAUDE_FILE, expected_claude, 1))
    if expected_gemini is not None:
        privacy_sources.append((GEMINI_FILE, expected_gemini, 1))

    if disk_agents is not None:
        privacy_sources.append((AGENTS_FILE, disk_agents, 1))
    if disk_claude is not None:
        privacy_sources.append((CLAUDE_FILE, disk_claude, 1))
    if disk_gemini is not None:
        privacy_sources.append((GEMINI_FILE, disk_gemini, 1))

    _enforce_public_privacy(
        visibility=effective_visibility,
        sources=privacy_sources,
    )

    budgets: list[FileBudget] = []
    drifted_files: list[str] = []
    over_budget_files: list[str] = []
    reasons: list[str] = []

    def _mark_drift(fname: str, reason: str) -> None:
        if fname not in drifted_files:
            drifted_files.append(fname)
        reasons.append(reason)

    # 1. AGENTS.md
    if disk_agents is None:
        budgets.append(FileBudget(name=AGENTS_FILE, size_bytes=0, missing=True))
        _mark_drift(AGENTS_FILE, f"{AGENTS_FILE}: missing")
    else:
        fb_agents = FileBudget(name=AGENTS_FILE, size_bytes=len(disk_agents))
        budgets.append(fb_agents)
        offset = _find_product_part_offset(disk_agents)
        if offset is None:
            _mark_drift(AGENTS_FILE, f"{AGENTS_FILE}: missing '## This repository' line")
        else:
            disk_prefix = disk_agents[:offset]
            disk_prod = disk_agents[offset:]
            if disk_prefix != parts.common_prefix:
                _mark_drift(
                    AGENTS_FILE,
                    f"{AGENTS_FILE}: Base Guide differs from bundled harness-neutral Base Guide",
                )
            if source_product_bytes is not None and disk_prod != source_product_bytes:
                _mark_drift(
                    AGENTS_FILE,
                    f"{AGENTS_FILE}: Product Part differs from {source_rel}",
                )
        if fb_agents.overage_bytes > 0:
            over_budget_files.append(AGENTS_FILE)

    # 2. CLAUDE.md
    if disk_claude is None:
        budgets.append(FileBudget(name=CLAUDE_FILE, size_bytes=0, missing=True))
        _mark_drift(CLAUDE_FILE, f"{CLAUDE_FILE}: missing")
    else:
        fb_claude = FileBudget(name=CLAUDE_FILE, size_bytes=len(disk_claude))
        budgets.append(fb_claude)
        if disk_claude != expected_claude:
            _mark_drift(
                CLAUDE_FILE,
                f"{CLAUDE_FILE}: differs from expected thin Claude delta",
            )
        if fb_claude.overage_bytes > 0:
            over_budget_files.append(CLAUDE_FILE)

    # 3. GEMINI.md
    if expected_gemini is not None:
        if disk_gemini is None:
            budgets.append(FileBudget(name=GEMINI_FILE, size_bytes=0, missing=True))
            _mark_drift(GEMINI_FILE, f"{GEMINI_FILE}: missing")
        else:
            fb_gemini = FileBudget(name=GEMINI_FILE, size_bytes=len(disk_gemini))
            budgets.append(fb_gemini)
            if disk_gemini != expected_gemini:
                _mark_drift(
                    GEMINI_FILE,
                    f"{GEMINI_FILE}: differs from expected thin Antigravity delta",
                )
            if fb_gemini.overage_bytes > 0:
                over_budget_files.append(GEMINI_FILE)
    elif disk_gemini is not None:
        fb_unexpected = FileBudget(name=GEMINI_FILE, size_bytes=len(disk_gemini))
        budgets.append(fb_unexpected)
        _mark_drift(
            GEMINI_FILE,
            f"{GEMINI_FILE}: unexpected file exists on disk when Antigravity spans are empty",
        )
        if fb_unexpected.overage_bytes > 0:
            over_budget_files.append(GEMINI_FILE)

    budget_reasons: list[str] = []
    if over_budget_files:
        budget_by_name = {b.name: b for b in budgets}
        for fname in over_budget_files:
            fb = budget_by_name[fname]
            budget_reasons.append(f"budget_exceeded: {fb.format_line()}")
        reasons.extend(budget_reasons)

    error_code = "budget_exceeded" if over_budget_files else None
    passed = not drifted_files and not over_budget_files
    return {
        "command": "check",
        "passed": passed,
        "visibility": effective_visibility,
        "budgetBytes": BUDGET_BYTES,
        "files": [b.to_dict() for b in budgets],
        "driftedFiles": drifted_files,
        "overBudgetFiles": over_budget_files,
        "errorCode": error_code,
        "reasons": reasons,
    }


def write_guides(
    repo: Path,
    *,
    base_guide_path: Path | None = None,
    visibility: str | None = None,
    verify_remote: bool = False,
    runner: CommandRunner | None = None,
) -> dict[str, Any]:
    """Render canonical AGENTS.md plus thin CLAUDE.md and GEMINI.md deltas from Base Guide and Product Part."""
    base_bytes, base_name = _load_bundled_base_guide(base_guide_path)
    parts = split_base_guide(base_bytes, filename=base_name)

    product_part_file = repo / PRODUCT_PART_RELPATH
    source_rel = PRODUCT_PART_RELPATH.as_posix()
    fm_visibility: str | None = None
    product_part_bytes: bytes
    product_source_meta: tuple[str, bytes, int]

    if product_part_file.is_file():
        fm_visibility, product_part_bytes, source_start_line = parse_product_part_source(
            product_part_file.read_bytes(),
            filename=source_rel,
        )
        product_source_meta = (source_rel, product_part_bytes, source_start_line)
    else:
        _, agents_prefix, product_part_bytes = _read_fallback_agents(repo)
        start_line = agents_prefix.decode("utf-8", errors="replace").count("\n") + 1
        product_source_meta = (AGENTS_FILE, product_part_bytes, start_line)

    effective_visibility = _resolve_visibility(
        explicit=visibility,
        front_matter=fm_visibility,
    )

    rendered_targets: list[tuple[str, bytes]] = [
        (AGENTS_FILE, render_agents_guide(parts.common_prefix, product_part_bytes)),
        (CLAUDE_FILE, render_claude_guide(parts.claude_spans)),
    ]
    rendered_gemini = render_gemini_guide(parts.agy_spans)
    if rendered_gemini is not None:
        rendered_targets.append((GEMINI_FILE, rendered_gemini))

    privacy_sources: list[tuple[str, bytes, int]] = [
        (base_name, base_bytes, 1),
        product_source_meta,
    ]
    for fname, content in rendered_targets:
        privacy_sources.append((fname, content, 1))

    _enforce_public_privacy(
        visibility=effective_visibility,
        sources=privacy_sources,
    )

    if verify_remote:
        verify_remote_visibility(repo, visibility=effective_visibility, runner=runner)

    budgets = [FileBudget(name=fname, size_bytes=len(content)) for fname, content in rendered_targets]
    over_budget = [b for b in budgets if b.overage_bytes > 0]
    if over_budget:
        summary = "; ".join(b.format_line() for b in over_budget)
        raise GuideError(
            "budget_exceeded",
            f"root guide budget ceiling ({BUDGET_BYTES} bytes) exceeded: {summary}",
            files=[b.name for b in over_budget],
            detail={
                "budgetBytes": BUDGET_BYTES,
                "files": [b.to_dict() for b in budgets],
                "overBudgetFiles": [b.name for b in over_budget],
            },
        )

    for fname, content in rendered_targets:
        (repo / fname).write_bytes(content)

    return {
        "command": "write",
        "passed": True,
        "visibility": effective_visibility,
        "budgetBytes": BUDGET_BYTES,
        "files": [b.to_dict() for b in budgets],
        "written": [fname for fname, _ in rendered_targets],
    }


def _format_text_report(report: dict[str, Any]) -> str:
    lines: list[str] = []
    for entry in report.get("files", []):
        fb = FileBudget(
            name=str(entry["file"]),
            size_bytes=int(entry["sizeBytes"]),
            budget_bytes=int(entry["budgetBytes"]),
            missing=bool(entry.get("missing", False)),
        )
        lines.append(fb.format_line())
    if report.get("passed"):
        lines.append(
            f"guide {report['command']}: OK (visibility: {report.get('visibility', DEFAULT_VISIBILITY)})"
        )
    else:
        for reason in report.get("reasons", []):
            if str(reason).startswith("budget_exceeded:"):
                lines.append(str(reason))
            else:
                lines.append(f"drift: {reason}")
        failed_items = list(
            dict.fromkeys(
                [
                    *report.get("driftedFiles", []),
                    *report.get("overBudgetFiles", []),
                ]
            )
        )
        suffix = f" ({', '.join(failed_items)})" if failed_items else ""
        if report.get("errorCode"):
            suffix = f" [{report['errorCode']}]{suffix}"
        lines.append(f"guide {report['command']}: FAILED{suffix}")
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Render or check canonical AGENTS.md with thin CLAUDE.md and GEMINI.md deltas."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for cmd in ("check", "write"):
        sp = sub.add_parser(cmd)
        sp.add_argument("--repo", type=Path, required=True)
        sp.add_argument("--base-guide", type=Path, default=None)
        sp.add_argument("--visibility", choices=VALID_VISIBILITIES, default=None)
        sp.add_argument("--verify-remote", action="store_true", default=False)
        sp.add_argument("--format", choices=("text", "json"), default="text")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: CommandRunner | None = None,
) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "check":
            report = check_guides(
                args.repo,
                base_guide_path=args.base_guide,
                visibility=args.visibility,
                verify_remote=args.verify_remote,
                runner=runner,
            )
        else:
            report = write_guides(
                args.repo,
                base_guide_path=args.base_guide,
                visibility=args.visibility,
                verify_remote=args.verify_remote,
                runner=runner,
            )
    except GuideError as exc:
        if args.format == "json":
            print(json.dumps({"passed": False, "error": exc.to_dict()}, indent=2))
        else:
            print(f"error ({exc.code}): {exc.message}", file=sys.stderr)
        return 1

    if args.format == "json":
        print(json.dumps(report, indent=2))
    else:
        print(_format_text_report(report))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
