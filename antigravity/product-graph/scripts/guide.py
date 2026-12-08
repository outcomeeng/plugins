"""Render and verify the Base Guide above `## This repository` in CLAUDE.md and AGENTS.md."""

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

BUDGET_BYTES: Final = 32_768
ROOT_GUIDE_FILES: Final[tuple[str, str]] = ("CLAUDE.md", "AGENTS.md")
PRODUCT_PART_LINE: Final = b"## This repository"
PRODUCT_PART_RELPATH: Final = Path("spx") / "local" / "product-part.md"
VALID_VISIBILITIES: Final[tuple[str, str]] = ("public", "private")
DEFAULT_VISIBILITY: Final = "public"
BUNDLED_BASE_GUIDE: Final = (
    Path(__file__).resolve().parents[1]
    / "skills"
    / "product-graph"
    / "assets"
    / "base-guide.md"
)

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
    """Raised when root guides fail shape validation, privacy, visibility, or drift checks."""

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
class FileBudget:
    """Measured byte size of one root guide file against the 32768-byte budget."""

    name: str
    size_bytes: int
    budget_bytes: int = BUDGET_BYTES

    @property
    def overage_bytes(self) -> int:
        return max(0, self.size_bytes - self.budget_bytes)

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.name,
            "sizeBytes": self.size_bytes,
            "budgetBytes": self.budget_bytes,
            "overageBytes": self.overage_bytes,
        }

    def format_line(self) -> str:
        base = f"{self.name}: {self.size_bytes} / {self.budget_bytes} bytes"
        if self.overage_bytes > 0:
            return f"{base} (overage: {self.overage_bytes} bytes)"
        return base


@dataclass(frozen=True)
class PrivacyFinding:
    """One privacy-guard match in a Base Guide or Product Part."""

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


def expected_base_prefix(base_guide_bytes: bytes) -> bytes:
    """Normalize the bundled Base Guide prefix that precedes `## This repository`."""
    return base_guide_bytes.rstrip(b"\r\n") + b"\n\n"


def render_root_guide(base_guide_bytes: bytes, product_part_bytes: bytes) -> bytes:
    """Render a full root guide preserving every byte of the Product Part untouched."""
    return expected_base_prefix(base_guide_bytes) + product_part_bytes


def _load_bundled_base_guide(base_guide_path: Path | None) -> tuple[bytes, str]:
    target = base_guide_path if base_guide_path is not None else BUNDLED_BASE_GUIDE
    if not target.is_file():
        raise GuideError(
            "missing_base_guide",
            f"bundled Base Guide not found: {target}",
            files=(str(target),),
        )
    return target.read_bytes(), target.name


def _read_and_validate_root_guides(
    repo: Path,
) -> dict[str, tuple[bytes, bytes, bytes]]:
    """Read both root guides and verify existence and exact `## This repository` line."""
    missing: list[str] = []
    for name in ROOT_GUIDE_FILES:
        if not (repo / name).is_file():
            missing.append(name)
    if missing:
        raise GuideError(
            "shape_refused",
            f"missing root guide file(s): {', '.join(missing)}",
            files=missing,
        )

    parsed: dict[str, tuple[bytes, bytes, bytes]] = {}
    bad_shape: list[str] = []
    for name in ROOT_GUIDE_FILES:
        raw = (repo / name).read_bytes()
        offset = _find_product_part_offset(raw)
        if offset is None:
            bad_shape.append(name)
        else:
            parsed[name] = (raw, raw[:offset], raw[offset:])
    if bad_shape:
        raise GuideError(
            "shape_refused",
            f"missing '## This repository' line in: {', '.join(bad_shape)}",
            files=bad_shape,
        )
    return parsed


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
    base_bytes: bytes,
    base_name: str,
    product_parts: Sequence[tuple[str, bytes, int]],
) -> None:
    if visibility != "public":
        return
    findings: list[PrivacyFinding] = []
    findings.extend(scan_privacy(base_bytes, filename=base_name, start_line=1))
    for fname, raw, start_line in product_parts:
        findings.extend(scan_privacy(raw, filename=fname, start_line=start_line))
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
    """Check CLAUDE.md and AGENTS.md against the bundled Base Guide and Product Part without writing."""
    base_bytes, base_name = _load_bundled_base_guide(base_guide_path)
    expected_prefix = expected_base_prefix(base_bytes)

    product_part_file = repo / PRODUCT_PART_RELPATH
    source_rel = PRODUCT_PART_RELPATH.as_posix()
    fm_visibility: str | None = None
    source_product_bytes: bytes | None = None
    source_start_line = 1

    if product_part_file.is_file():
        fm_visibility, source_product_bytes, source_start_line = parse_product_part_source(
            product_part_file.read_bytes(),
            filename=source_rel,
        )

    effective_visibility = _resolve_visibility(
        explicit=visibility,
        front_matter=fm_visibility,
    )

    if verify_remote:
        verify_remote_visibility(repo, visibility=effective_visibility, runner=runner)

    parsed = _read_and_validate_root_guides(repo)

    if source_product_bytes is not None:
        privacy_sources: list[tuple[str, bytes, int]] = [
            (source_rel, source_product_bytes, source_start_line)
        ]
    else:
        privacy_sources = [
            (
                name,
                parsed[name][2],
                parsed[name][1].decode("utf-8", errors="replace").count("\n") + 1,
            )
            for name in ROOT_GUIDE_FILES
        ]

    _enforce_public_privacy(
        visibility=effective_visibility,
        base_bytes=base_bytes,
        base_name=base_name,
        product_parts=privacy_sources,
    )

    budgets = [
        FileBudget(name=name, size_bytes=len(parsed[name][0]))
        for name in ROOT_GUIDE_FILES
    ]

    drifted_files: list[str] = []
    reasons: list[str] = []
    for name in ROOT_GUIDE_FILES:
        _, base_part, prod_part = parsed[name]
        if base_part != expected_prefix:
            drifted_files.append(name)
            reasons.append(f"{name}: Base Guide differs from bundled Base Guide")
        if source_product_bytes is not None and prod_part != source_product_bytes:
            if name not in drifted_files:
                drifted_files.append(name)
            reasons.append(f"{name}: Product Part differs from {source_rel}")

    claude_product = parsed["CLAUDE.md"][2]
    agents_product = parsed["AGENTS.md"][2]
    product_part_differs = claude_product != agents_product
    if product_part_differs:
        for name in ROOT_GUIDE_FILES:
            if name not in drifted_files:
                drifted_files.append(name)
        reasons.append(
            "CLAUDE.md and AGENTS.md differ at or below '## This repository'"
        )

    passed = not drifted_files
    return {
        "command": "check",
        "passed": passed,
        "visibility": effective_visibility,
        "budgetBytes": BUDGET_BYTES,
        "files": [b.to_dict() for b in budgets],
        "driftedFiles": drifted_files,
        "productPartDiffers": product_part_differs,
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
    """Render CLAUDE.md and AGENTS.md byte-identical from bundled Base Guide and Product Part."""
    base_bytes, base_name = _load_bundled_base_guide(base_guide_path)

    product_part_file = repo / PRODUCT_PART_RELPATH
    source_rel = PRODUCT_PART_RELPATH.as_posix()
    fm_visibility: str | None = None
    product_part_bytes: bytes
    privacy_sources: list[tuple[str, bytes, int]]

    if product_part_file.is_file():
        fm_visibility, product_part_bytes, source_start_line = parse_product_part_source(
            product_part_file.read_bytes(),
            filename=source_rel,
        )
        privacy_sources = [(source_rel, product_part_bytes, source_start_line)]
    else:
        parsed = _read_and_validate_root_guides(repo)
        claude_product = parsed["CLAUDE.md"][2]
        agents_product = parsed["AGENTS.md"][2]
        if claude_product != agents_product:
            raise GuideError(
                "product_part_mismatch",
                "CLAUDE.md and AGENTS.md differ at or below '## This repository'; refusing to write",
                files=ROOT_GUIDE_FILES,
            )
        product_part_bytes = claude_product
        start_line = parsed["CLAUDE.md"][1].decode("utf-8", errors="replace").count("\n") + 1
        privacy_sources = [("CLAUDE.md", claude_product, start_line)]

    effective_visibility = _resolve_visibility(
        explicit=visibility,
        front_matter=fm_visibility,
    )

    _enforce_public_privacy(
        visibility=effective_visibility,
        base_bytes=base_bytes,
        base_name=base_name,
        product_parts=privacy_sources,
    )

    if verify_remote:
        verify_remote_visibility(repo, visibility=effective_visibility, runner=runner)

    rendered = render_root_guide(base_bytes, product_part_bytes)
    for name in ROOT_GUIDE_FILES:
        (repo / name).write_bytes(rendered)

    budgets = [
        FileBudget(name=name, size_bytes=len(rendered)) for name in ROOT_GUIDE_FILES
    ]
    return {
        "command": "write",
        "passed": True,
        "visibility": effective_visibility,
        "budgetBytes": BUDGET_BYTES,
        "files": [b.to_dict() for b in budgets],
        "written": list(ROOT_GUIDE_FILES),
    }


def _format_text_report(report: dict[str, Any]) -> str:
    lines: list[str] = []
    for entry in report.get("files", []):
        fb = FileBudget(
            name=str(entry["file"]),
            size_bytes=int(entry["sizeBytes"]),
            budget_bytes=int(entry["budgetBytes"]),
        )
        lines.append(fb.format_line())
    if report.get("passed"):
        lines.append(
            f"guide {report['command']}: OK (visibility: {report.get('visibility', DEFAULT_VISIBILITY)})"
        )
    else:
        for reason in report.get("reasons", []):
            lines.append(f"drift: {reason}")
        lines.append(
            f"guide {report['command']}: FAILED ({', '.join(report.get('driftedFiles', []))})"
        )
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Render or check the bundled Base Guide in CLAUDE.md and AGENTS.md."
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
