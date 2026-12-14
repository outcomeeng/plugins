"""Assemble the one isolated launch prompt for a Role session."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from layered_context import role_rules_layer, run_query_context
from runtime import CommandRunner, default_runner

LAUNCHED_ROLES = frozenset({"author", "fixer", "verifier", "applier"})
AGENT_FOR_ROLE: dict[str, str] = {
    "author": "author",
    "fixer": "fixer",
    "verifier": "verifier",
    "applier": "applier",
}
DEFAULT_MOVE: dict[str, str] = {
    "author": "declare",
    "fixer": "implement",
    "verifier": "audit",
    "applier": "apply",
}


@dataclass(frozen=True)
class LaunchPrompt:
    """Assembled launch prompt for one Role session."""

    role: str
    agent: str
    move: str
    target: str
    session_state: str
    rules: str
    query_name: str
    query_context: str

    def render_text(self) -> str:
        return (
            f"# Launch: {self.role}\n\n"
            f"Agent: {self.agent}\n"
            f"Target: {self.target}\n\n"
            f"# Session State\n\n{self.session_state}\n\n"
            f"# Role Rules: {self.role} ({self.move})\n\n{self.rules}\n\n"
            f"# Move Context: {self.query_name}\n\n{self.query_context}\n"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "agent": self.agent,
            "move": self.move,
            "target": self.target,
            "session_state": self.session_state,
            "rules": self.rules,
            "query_name": self.query_name,
            "query_context": self.query_context,
        }


def _resolve_query_context(
    query_name: str,
    target: str,
    *,
    repo: Path | None,
    query_output: str | None,
    change_context_script: Path | None,
    runner: CommandRunner,
) -> str:
    if query_output is not None:
        return query_output
    return run_query_context(
        query_name,
        target,
        repo=repo,
        change_context_script=change_context_script,
        runner=runner,
    )


def assemble_author_prompt(
    target: str,
    *,
    move: str = "declare",
    repo: Path | None = None,
    query_name: str | None = None,
    query_output: str | None = None,
    change_context_script: Path | None = None,
    runner: CommandRunner = default_runner,
) -> LaunchPrompt:
    """Assemble the launch prompt for an Author session on target subsection."""
    resolved_move = move.strip().lower()
    if resolved_move not in {"declare", "specify", "implement"}:
        raise ValueError(
            f"invalid Author move {move!r}; expected declare, specify, or implement"
        )
    rules = role_rules_layer("author", resolved_move)
    resolved_query = query_name if query_name is not None else "Work"
    context_text = _resolve_query_context(
        resolved_query,
        target,
        repo=repo,
        query_output=query_output,
        change_context_script=change_context_script,
        runner=runner,
    )
    return LaunchPrompt(
        role="author",
        agent=AGENT_FOR_ROLE["author"],
        move=resolved_move,
        target=target,
        session_state=f"Subsection: {target}",
        rules=rules,
        query_name=resolved_query,
        query_context=context_text,
    )


def assemble_fixer_prompt(
    target: str,
    *,
    earlier_artifacts: str,
    earlier_verdicts: str,
    move: str = "implement",
    repo: Path | None = None,
    query_name: str | None = None,
    query_output: str | None = None,
    change_context_script: Path | None = None,
    runner: CommandRunner = default_runner,
) -> LaunchPrompt:
    """Assemble a Fixer launch prompt for the dedicated fixer agent with earlier Round artifacts and verdicts appended."""
    if not earlier_artifacts.strip():
        raise ValueError("Fixer launch requires non-empty earlier_artifacts")
    if not earlier_verdicts.strip():
        raise ValueError("Fixer launch requires non-empty earlier_verdicts")
    base = assemble_author_prompt(
        target,
        move=move,
        repo=repo,
        query_name=query_name,
        query_output=query_output,
        change_context_script=change_context_script,
        runner=runner,
    )
    fixer_rules = role_rules_layer("fixer", base.move)
    session_state = (
        f"{base.session_state}\n\n"
        f"## Earlier Round Artifacts\n\n{earlier_artifacts.strip()}\n\n"
        f"## Earlier Round Verdicts\n\n{earlier_verdicts.strip()}"
    )
    return LaunchPrompt(
        role="fixer",
        agent=AGENT_FOR_ROLE["fixer"],
        move=base.move,
        target=base.target,
        session_state=session_state,
        rules=fixer_rules,
        query_name=base.query_name,
        query_context=base.query_context,
    )


def assemble_verifier_prompt(
    target: str,
    *,
    commit: str,
    move: str = "audit",
    repo: Path | None = None,
    query_name: str | None = None,
    query_output: str | None = None,
    change_context_script: Path | None = None,
    runner: CommandRunner = default_runner,
) -> LaunchPrompt:
    """Assemble an isolated Verifier launch prompt holding only target, commit, rules, and Query Context."""
    if not commit.strip():
        raise ValueError("Verifier launch requires a non-empty subject commit")
    resolved_move = move.strip().lower()
    default_queries = {
        "audit": "Verification",
        "review": "Review",
        "close": "Close",
    }
    if resolved_move not in default_queries:
        raise ValueError(
            f"invalid Verifier move {move!r}; expected audit, review, or close"
        )
    rules = role_rules_layer("verifier", resolved_move)
    resolved_query = (
        query_name if query_name is not None else default_queries[resolved_move]
    )
    context_text = _resolve_query_context(
        resolved_query,
        target,
        repo=repo,
        query_output=query_output,
        change_context_script=change_context_script,
        runner=runner,
    )
    return LaunchPrompt(
        role="verifier",
        agent=AGENT_FOR_ROLE["verifier"],
        move=resolved_move,
        target=target,
        session_state=f"Subject commit: {commit.strip()}",
        rules=rules,
        query_name=resolved_query,
        query_context=context_text,
    )


def assemble_applier_prompt(
    target: str,
    *,
    claim: str,
    handoff: str = "",
    repo: Path | None = None,
    query_name: str | None = None,
    query_output: str | None = None,
    change_context_script: Path | None = None,
    runner: CommandRunner = default_runner,
) -> LaunchPrompt:
    """Assemble an Applier launch prompt holding target, Claim, latest Handoff, rules, and Application Context."""
    if not claim.strip():
        raise ValueError("Applier launch requires a non-empty Claim")
    rules = role_rules_layer("applier", "apply")
    resolved_query = query_name if query_name is not None else "Application"
    context_text = _resolve_query_context(
        resolved_query,
        target,
        repo=repo,
        query_output=query_output,
        change_context_script=change_context_script,
        runner=runner,
    )
    handoff_line = handoff.strip() if handoff.strip() else "none"
    session_state = f"Claim: {claim.strip()}\nLatest Handoff: {handoff_line}"
    return LaunchPrompt(
        role="applier",
        agent=AGENT_FOR_ROLE["applier"],
        move="apply",
        target=target,
        session_state=session_state,
        rules=rules,
        query_name=resolved_query,
        query_context=context_text,
    )


def assemble_launch_prompt(
    role: str,
    target: str,
    *,
    move: str | None = None,
    repo: Path | None = None,
    commit: str | None = None,
    claim: str | None = None,
    handoff: str | None = None,
    earlier_artifacts: str | None = None,
    earlier_verdicts: str | None = None,
    fixer_instructions: str | None = None,
    launcher_reasoning: str | None = None,
    query_name: str | None = None,
    query_output: str | None = None,
    change_context_script: Path | None = None,
    runner: CommandRunner = default_runner,
) -> LaunchPrompt:
    """Dispatch launch prompt assembly for one launched Role with isolation checks."""
    normalized = role.strip().lower()
    if normalized not in LAUNCHED_ROLES:
        raise ValueError(
            f"unsupported launch role {role!r}; expected one of {', '.join(sorted(LAUNCHED_ROLES))}"
        )
    if launcher_reasoning is not None:
        raise ValueError("launch prompt never accepts launcher reasoning")
    if normalized == "verifier":
        if earlier_artifacts is not None or earlier_verdicts is not None:
            raise ValueError(
                "Verifier launch prompt never accepts earlier Round artifacts or verdicts"
            )
        if fixer_instructions is not None:
            raise ValueError("Verifier launch prompt never accepts Fixer instructions")
        if commit is None:
            raise ValueError("Verifier launch requires --commit")
        return assemble_verifier_prompt(
            target,
            commit=commit,
            move=move or DEFAULT_MOVE["verifier"],
            repo=repo,
            query_name=query_name,
            query_output=query_output,
            change_context_script=change_context_script,
            runner=runner,
        )
    if fixer_instructions is not None:
        raise ValueError(
            "launch prompt never accepts ad-hoc fixer instructions outside earlier Round verdicts"
        )
    if normalized == "author":
        if earlier_artifacts is not None or earlier_verdicts is not None:
            raise ValueError(
                "Author launch accepts no earlier Round artifacts or verdicts; use fixer"
            )
        return assemble_author_prompt(
            target,
            move=move or DEFAULT_MOVE["author"],
            repo=repo,
            query_name=query_name,
            query_output=query_output,
            change_context_script=change_context_script,
            runner=runner,
        )
    if normalized == "fixer":
        return assemble_fixer_prompt(
            target,
            earlier_artifacts=earlier_artifacts or "",
            earlier_verdicts=earlier_verdicts or "",
            move=move or DEFAULT_MOVE["fixer"],
            repo=repo,
            query_name=query_name,
            query_output=query_output,
            change_context_script=change_context_script,
            runner=runner,
        )
    if claim is None:
        raise ValueError("Applier launch requires --claim")
    return assemble_applier_prompt(
        target,
        claim=claim,
        handoff=handoff or "",
        repo=repo,
        query_name=query_name,
        query_output=query_output,
        change_context_script=change_context_script,
        runner=runner,
    )
