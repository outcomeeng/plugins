"""CLI for product-graph context: `context role` and `context launch`."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from launch import assemble_launch_prompt
from layered_context import build_layered_context
from role_rules import DEFAULT_MOVE_FOR_ROLE
from runtime import CommandRunner, RuntimeCommandError, default_runner


def _read_optional_file(path: Path | None) -> str | None:
    if path is None:
        return None
    return path.read_text(encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="context",
        description="Print layered Role rules and assemble isolated Role session launch prompts.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    role_parser = sub.add_parser(
        "role",
        help="Print the Session Context layers for a Position or Role and move.",
    )
    role_parser.add_argument("role", help="Position or Role name.")
    role_parser.add_argument(
        "move",
        nargs="?",
        default=None,
        help="Move name for that Position or Role (defaults per Role when omitted).",
    )
    role_parser.add_argument(
        "--repo", type=Path, default=None, help="Repository root for Query execution."
    )
    role_parser.add_argument(
        "--target", default=None, help="Target path or Change reference for the Query."
    )
    role_parser.add_argument(
        "--session-state-file",
        type=Path,
        default=None,
        help="File holding Layer 4 session state text.",
    )
    role_parser.add_argument(
        "--query", default=None, help="Override Query name for Layer 5."
    )
    role_parser.add_argument(
        "--query-output-file",
        type=Path,
        default=None,
        help="File holding verbatim Query Context stdout.",
    )
    role_parser.add_argument(
        "--change-context-script",
        type=Path,
        default=None,
        help="Path to the Change Graph Query script.",
    )
    role_parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format (default: text).",
    )

    launch_parser = sub.add_parser(
        "launch",
        help="Assemble the isolated launch prompt for an Author, Fixer, Verifier, or Applier session.",
    )
    launch_parser.add_argument(
        "role", help="Launched Role (author, fixer, verifier, or applier)."
    )
    launch_parser.add_argument(
        "target", help="Target subsection, Node, Decision Record, or Change."
    )
    launch_parser.add_argument(
        "--move",
        default=None,
        help="Move name (e.g. declare, specify, implement, audit, review, close, apply).",
    )
    launch_parser.add_argument(
        "--repo", type=Path, default=None, help="Repository root for Query execution."
    )
    launch_parser.add_argument(
        "--commit", default=None, help="Subject commit SHA (required for verifier)."
    )
    launch_parser.add_argument(
        "--claim", default=None, help="Active Claim holder (required for applier)."
    )
    launch_parser.add_argument(
        "--handoff-file",
        type=Path,
        default=None,
        help="File holding latest Handoff text (optional for applier).",
    )
    launch_parser.add_argument(
        "--earlier-artifacts-file",
        type=Path,
        default=None,
        help="File holding earlier Round artifacts (required for fixer; forbidden for verifier).",
    )
    launch_parser.add_argument(
        "--earlier-verdicts-file",
        type=Path,
        default=None,
        help="File holding earlier Round verdicts (required for fixer; forbidden for verifier).",
    )
    launch_parser.add_argument(
        "--query", default=None, help="Named Query for the move."
    )
    launch_parser.add_argument(
        "--query-output-file",
        type=Path,
        default=None,
        help="File holding verbatim Query Context stdout.",
    )
    launch_parser.add_argument(
        "--change-context-script",
        type=Path,
        default=None,
        help="Path to the Change Graph Query script.",
    )
    launch_parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format (default: text).",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: CommandRunner = default_runner,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "role":
            resolved_move = args.move
            if resolved_move is None:
                role_key = args.role.strip().lower()
                if role_key not in DEFAULT_MOVE_FOR_ROLE:
                    known = ", ".join(sorted(DEFAULT_MOVE_FOR_ROLE))
                    raise ValueError(
                        f"unknown role {args.role!r}; expected one of {known}"
                    )
                resolved_move = DEFAULT_MOVE_FOR_ROLE[role_key]
            layered_result = build_layered_context(
                args.role,
                resolved_move,
                repo=args.repo,
                target=args.target,
                session_state=_read_optional_file(args.session_state_file),
                query_name=args.query,
                query_output=_read_optional_file(args.query_output_file),
                change_context_script=args.change_context_script,
                runner=runner,
            )
            output_text = (
                json.dumps(layered_result.to_dict(), indent=2) + "\n"
                if args.format == "json"
                else layered_result.render_text()
            )
        else:
            launch_result = assemble_launch_prompt(
                args.role,
                args.target,
                move=args.move,
                repo=args.repo,
                commit=args.commit,
                claim=args.claim,
                handoff=_read_optional_file(args.handoff_file),
                earlier_artifacts=_read_optional_file(args.earlier_artifacts_file),
                earlier_verdicts=_read_optional_file(args.earlier_verdicts_file),
                query_name=args.query,
                query_output=_read_optional_file(args.query_output_file),
                change_context_script=args.change_context_script,
                runner=runner,
            )
            output_text = (
                json.dumps(launch_result.to_dict(), indent=2) + "\n"
                if args.format == "json"
                else launch_result.render_text()
            )
    except (ValueError, OSError, RuntimeCommandError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    sys.stdout.write(output_text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
