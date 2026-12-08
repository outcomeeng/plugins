"""Plugin driver for /product-graph guard check, install, and patterns."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import stat
import sys
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType
from typing import Any, Final

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from runtime import CommandRunner, default_runner

TEMPLATE_SCRIPT: Final = (
    Path(__file__).resolve().parents[1]
    / "skills"
    / "product-graph"
    / "assets"
    / "public_guard.py"
)

INSTALLED_SCRIPT_REL: Final = ".githooks/public_guard.py"
INSTALLED_HOOK_REL: Final = ".githooks/pre-push"
INSTALLED_WORKFLOW_REL: Final = ".github/workflows/public-privacy-guard.yml"
LEFTHOOK_REL: Final = "lefthook.yml"

PRE_PUSH_HOOK_CONTENT: Final = """#!/usr/bin/env sh
set -eu
REPO_ROOT="$(git rev-parse --show-toplevel)"
exec python3 "${REPO_ROOT}/.githooks/public_guard.py" check --repo "${REPO_ROOT}" --pre-push
"""

WORKFLOW_CONTENT: Final = """name: Public Privacy Guard

on:
  push:
    branches: [main]
  pull_request:

permissions: {}

jobs:
  public-privacy-guard:
    name: Public Privacy Guard
    runs-on: ubuntu-latest
    permissions:
      contents: read
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 0

      - name: Check commits for private strings
        env:
          EVENT_NAME: ${{ github.event_name }}
          PR_BASE: ${{ github.event.pull_request.base.sha }}
          PR_HEAD: ${{ github.event.pull_request.head.sha }}
          PUSH_BEFORE: ${{ github.event.before }}
          PUSH_AFTER: ${{ github.sha }}
          PUBLIC_GUARD_DENY_PATTERNS: ${{ secrets.PUBLIC_GUARD_DENY_PATTERNS }}
        run: |
          set -euo pipefail
          if [ "${EVENT_NAME}" = "pull_request" ]; then
            RANGE="${PR_BASE}..${PR_HEAD}"
          elif [ "${PUSH_BEFORE}" = "0000000000000000000000000000000000000000" ] || [ -z "${PUSH_BEFORE}" ]; then
            RANGE="${PUSH_AFTER}"
          else
            RANGE="${PUSH_BEFORE}..${PUSH_AFTER}"
          fi
          python3 .githooks/public_guard.py check --repo "${GITHUB_WORKSPACE}" --range "${RANGE}"
"""

LEFTHOOK_BLOCK: Final = """pre-push:
  commands:
    public-privacy-guard:
      run: python3 .githooks/public_guard.py check --pre-push
"""

RULE_CATALOG: Final[tuple[dict[str, str], ...]] = (
    {
        "rule": "session_id",
        "description": "Session URLs, bot UUID addresses, timestamped verification/session IDs, and explicit session UUID key-value lines.",
    },
    {
        "rule": "local_home_path",
        "description": "Absolute macOS/Linux/Windows user home directories, temp folder paths, and agent home config directories.",
    },
    {
        "rule": "private_page_link",
        "description": "Non-allowlisted Open Artifacts page links and private organization Change Store, methodology, or orchestration URLs.",
    },
    {
        "rule": "user_or_host",
        "description": "Provenance metadata keys, .local user@host handles, dynamic OS user/host in pre-push, and optional CI deny patterns.",
    },
)


def _load_template_module(template_path: Path | None = None) -> ModuleType:
    resolved_template = template_path if template_path is not None else TEMPLATE_SCRIPT
    spec = importlib.util.spec_from_file_location("pg_public_guard_template", resolved_template)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load public_guard template at {resolved_template}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _make_executable(path: Path) -> None:
    mode = path.stat().st_mode
    os.chmod(path, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def install_guard(
    repo: Path,
    *,
    hook_mode: str = "githooks",
    template_path: Path | None = None,
    runner: CommandRunner | None = None,
) -> dict[str, Any]:
    """Install standalone public_guard.py, pre-push hook wiring, and CI workflow into a repository."""
    exec_runner = runner if runner is not None else default_runner
    repo_root = repo.resolve()
    resolved_template = template_path if template_path is not None else TEMPLATE_SCRIPT
    template_bytes = resolved_template.read_bytes()

    script_dest = repo_root / INSTALLED_SCRIPT_REL
    script_dest.parent.mkdir(parents=True, exist_ok=True)
    script_dest.write_bytes(template_bytes)
    _make_executable(script_dest)

    workflow_dest = repo_root / INSTALLED_WORKFLOW_REL
    workflow_dest.parent.mkdir(parents=True, exist_ok=True)
    workflow_dest.write_text(WORKFLOW_CONTENT, encoding="utf-8")

    written = [INSTALLED_SCRIPT_REL, INSTALLED_WORKFLOW_REL]
    if hook_mode == "lefthook":
        lefthook_dest = repo_root / LEFTHOOK_REL
        if lefthook_dest.is_file():
            existing = lefthook_dest.read_text(encoding="utf-8")
            if "public-privacy-guard:" not in existing:
                sep = "" if existing.endswith("\n") or not existing else "\n"
                lefthook_dest.write_text(
                    existing + sep + "\n" + LEFTHOOK_BLOCK, encoding="utf-8"
                )
        else:
            lefthook_dest.write_text(LEFTHOOK_BLOCK, encoding="utf-8")
        written.append(LEFTHOOK_REL)
    else:
        hook_dest = repo_root / INSTALLED_HOOK_REL
        hook_dest.parent.mkdir(parents=True, exist_ok=True)
        hook_dest.write_text(PRE_PUSH_HOOK_CONTENT, encoding="utf-8")
        _make_executable(hook_dest)
        written.append(INSTALLED_HOOK_REL)
        exec_runner(
            ["git", "config", "--local", "core.hooksPath", ".githooks"],
            cwd=repo_root,
            check=True,
        )

    return {
        "command": "install",
        "passed": True,
        "hookMode": hook_mode,
        "written": sorted(written),
    }


def check_installed(
    repo: Path,
    *,
    hook_mode: str = "githooks",
    template_path: Path | None = None,
) -> dict[str, Any]:
    """Verify installed public_guard.py, hook wiring, and CI workflow match bundled templates."""
    repo_root = repo.resolve()
    resolved_template = template_path if template_path is not None else TEMPLATE_SCRIPT
    expected_script = resolved_template.read_bytes()
    drifted: list[str] = []
    reasons: list[str] = []

    script_dest = repo_root / INSTALLED_SCRIPT_REL
    if not script_dest.is_file():
        drifted.append(INSTALLED_SCRIPT_REL)
        reasons.append(f"{INSTALLED_SCRIPT_REL}: missing")
    elif script_dest.read_bytes() != expected_script:
        drifted.append(INSTALLED_SCRIPT_REL)
        reasons.append(f"{INSTALLED_SCRIPT_REL}: differs from bundled template")

    workflow_dest = repo_root / INSTALLED_WORKFLOW_REL
    if not workflow_dest.is_file():
        drifted.append(INSTALLED_WORKFLOW_REL)
        reasons.append(f"{INSTALLED_WORKFLOW_REL}: missing")
    elif workflow_dest.read_text(encoding="utf-8") != WORKFLOW_CONTENT:
        drifted.append(INSTALLED_WORKFLOW_REL)
        reasons.append(f"{INSTALLED_WORKFLOW_REL}: differs from bundled workflow template")

    if hook_mode == "lefthook":
        lefthook_dest = repo_root / LEFTHOOK_REL
        if not lefthook_dest.is_file():
            drifted.append(LEFTHOOK_REL)
            reasons.append(f"{LEFTHOOK_REL}: missing")
        elif "public_guard.py" not in lefthook_dest.read_text(encoding="utf-8"):
            drifted.append(LEFTHOOK_REL)
            reasons.append(f"{LEFTHOOK_REL}: missing public-privacy-guard hook entry")
    else:
        hook_dest = repo_root / INSTALLED_HOOK_REL
        if not hook_dest.is_file():
            drifted.append(INSTALLED_HOOK_REL)
            reasons.append(f"{INSTALLED_HOOK_REL}: missing")
        elif hook_dest.read_text(encoding="utf-8") != PRE_PUSH_HOOK_CONTENT:
            drifted.append(INSTALLED_HOOK_REL)
            reasons.append(f"{INSTALLED_HOOK_REL}: differs from bundled pre-push hook")

    return {
        "command": "check-installed",
        "passed": len(drifted) == 0,
        "hookMode": hook_mode,
        "driftedFiles": drifted,
        "reasons": reasons,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Check or install the public-repository private-string guard."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    chk = sub.add_parser("check")
    chk.add_argument("--repo", type=Path, default=None)
    chk.add_argument("--range", dest="rev_range", default=None)
    chk.add_argument("--pre-push", action="store_true", default=False)
    chk.add_argument("--tree", action="store_true", default=False)
    chk.add_argument("--check-installed", action="store_true", default=False)
    chk.add_argument(
        "--hook-mode",
        "--hook-manager",
        dest="hook_mode",
        choices=("githooks", "lefthook"),
        default="githooks",
    )
    chk.add_argument("--template", type=Path, default=None)
    chk.add_argument("--allow-file", type=Path, default=None)
    chk.add_argument("--runtime-user", default=None)
    chk.add_argument("--runtime-host", default=None)
    chk.add_argument("--no-runtime-identity", action="store_true", default=False)
    chk.add_argument("--format", choices=("text", "json"), default="text")

    inst = sub.add_parser("install")
    inst.add_argument("--repo", type=Path, required=True)
    inst.add_argument(
        "--hook-mode",
        "--hook-manager",
        dest="hook_mode",
        choices=("githooks", "lefthook"),
        default="githooks",
    )
    inst.add_argument("--template", type=Path, default=None)
    inst.add_argument("--format", choices=("text", "json"), default="text")

    pats = sub.add_parser("patterns")
    pats.add_argument("--format", choices=("text", "json"), default="text")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: CommandRunner | None = None,
    stdin_text: str | None = None,
) -> int:
    args = _build_parser().parse_args(argv)
    exec_runner = runner if runner is not None else default_runner

    if args.command == "patterns":
        payload = {"command": "patterns", "rules": list(RULE_CATALOG)}
        if args.format == "json":
            print(json.dumps(payload, indent=2))
        else:
            for item in RULE_CATALOG:
                print(f"{item['rule']}: {item['description']}")
        return 0

    if args.command == "install":
        report = install_guard(
            args.repo,
            hook_mode=args.hook_mode,
            template_path=args.template,
            runner=exec_runner,
        )
        if args.format == "json":
            print(json.dumps(report, indent=2))
        else:
            print(f"public-guard install: OK ({', '.join(report['written'])})")
        return 0

    repo_arg = args.repo if args.repo is not None else Path.cwd()
    if args.check_installed:
        report = check_installed(
            repo_arg,
            hook_mode=args.hook_mode,
            template_path=args.template,
        )
        if args.format == "json":
            print(json.dumps(report, indent=2))
        elif report["passed"]:
            print("public-guard check --check-installed: OK")
        else:
            for reason in report["reasons"]:
                print(f"drift: {reason}")
            print(
                f"public-guard check --check-installed: FAILED ({', '.join(report['driftedFiles'])})"
            )
        return 0 if report["passed"] else 1

    template_mod = _load_template_module(args.template)
    forwarded: list[str] = ["check", "--repo", str(repo_arg), "--format", args.format]
    if args.rev_range is not None:
        forwarded.extend(["--range", args.rev_range])
    if args.pre_push:
        forwarded.append("--pre-push")
    if args.tree:
        forwarded.append("--tree")
    if args.allow_file is not None:
        forwarded.extend(["--allow-file", str(args.allow_file)])
    if args.runtime_user is not None:
        forwarded.extend(["--runtime-user", args.runtime_user])
    if args.runtime_host is not None:
        forwarded.extend(["--runtime-host", args.runtime_host])
    if args.no_runtime_identity:
        forwarded.append("--no-runtime-identity")
    return int(template_mod.main(forwarded, runner=exec_runner, stdin_text=stdin_text))


if __name__ == "__main__":
    raise SystemExit(main())
