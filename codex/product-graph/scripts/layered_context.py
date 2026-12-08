"""Assemble layered context for any Position or Role and move."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from role_rules import get_role_move, render_rules_text
from runtime import (
    CommandRunner,
    RuntimeCommandError,
    default_runner,
    invoke_command,
)

PRODUCT_TREE_QUERIES = frozenset(
    {
        "Scope",
        "Structure",
        "Work",
        "Provides",
        "Verification",
        "State",
        "Record",
        "Naming",
        "History",
        "Entry",
    }
)
CHANGE_GRAPH_QUERIES = frozenset(
    {
        "Refinement",
        "Application",
        "Audit",
        "Close",
        "Review",
        "Priority",
        "Parent",
        "Carry-forward",
    }
)


@dataclass(frozen=True)
class LayeredContext:
    """The layers a Position or Role receives for one move."""

    role: str
    move: str
    category: str
    rules: str
    session_state: str
    query_name: str | None
    query_context: str | None

    def layer_names(self) -> tuple[str, ...]:
        names = ["role-rules", "session-state"]
        if self.query_name is not None:
            names.append("move-context")
        return tuple(names)

    def render_text(self) -> str:
        parts = [
            f"# Role Rules: {self.role} ({self.move})\n\n{self.rules}",
            f"# Session State\n\n{self.session_state}",
        ]
        if self.query_name is not None:
            body = self.query_context if self.query_context is not None else ""
            parts.append(f"# Move Context: {self.query_name}\n\n{body}")
        return "\n\n".join(parts) + "\n"

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "move": self.move,
            "category": self.category,
            "layers": list(self.layer_names()),
            "rules": self.rules,
            "session_state": self.session_state,
            "query_name": self.query_name,
            "query_context": self.query_context,
        }


def role_rules_layer(role: str, move: str) -> str:
    """Return the composed rules layer for one (role, move) from the single rules home."""
    spec = get_role_move(role, move)
    return render_rules_text(spec)


def run_query_context(
    query_name: str,
    target: str,
    *,
    repo: Path | None = None,
    change_context_script: Path | None = None,
    runner: CommandRunner = default_runner,
) -> str:
    """Execute the Query command for query_name on target and return its stdout unchanged."""
    cwd = repo if repo is not None else Path.cwd()

    if query_name in PRODUCT_TREE_QUERIES:
        args = ["spx", "spec", "context", "show", target]
    elif query_name in CHANGE_GRAPH_QUERIES:
        if change_context_script is None:
            raise ValueError(
                f"Change Graph Query {query_name!r} requires --change-context-script or --query-output"
            )
        args = ["python3", str(change_context_script), "--query", query_name, target]
    else:
        raise ValueError(f"unknown Query {query_name!r}")

    proc = invoke_command(args, runner=runner, cwd=cwd)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeCommandError(f"Query {query_name} failed for {target!r}: {detail}")
    return proc.stdout


def build_layered_context(
    role: str,
    move: str,
    *,
    repo: Path | None = None,
    target: str | None = None,
    session_state: str | None = None,
    query_name: str | None = None,
    query_output: str | None = None,
    change_context_script: Path | None = None,
    runner: CommandRunner = default_runner,
) -> LayeredContext:
    """Build the ordered Session Context layers for one Position or Role and move."""
    spec = get_role_move(role, move)
    rules = render_rules_text(spec)
    resolved_state = (
        session_state if session_state is not None else spec.session_state_description
    )

    resolved_query = query_name if query_name is not None else spec.default_query
    if spec.default_query is None and query_name is None:
        resolved_context: str | None = None
    elif query_output is not None:
        resolved_context = query_output
    elif resolved_query is not None and target is not None:
        resolved_context = run_query_context(
            resolved_query,
            target,
            repo=repo,
            change_context_script=change_context_script,
            runner=runner,
        )
    elif resolved_query is not None:
        resolved_context = f"Query: {resolved_query} (no target supplied)"
    else:
        resolved_context = None

    return LayeredContext(
        role=spec.role,
        move=spec.move,
        category=spec.category,
        rules=rules,
        session_state=resolved_state,
        query_name=resolved_query,
        query_context=resolved_context,
    )
