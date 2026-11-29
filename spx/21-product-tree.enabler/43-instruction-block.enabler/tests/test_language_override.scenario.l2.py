"""Scenario evidence for the CLI's rejection of an unsupported language override.

A real CLI process over an empty temporary repository root.
"""

from __future__ import annotations

from outcomeeng_testing.harnesses import instruction_block as harness

UNSUPPORTED_LANGUAGE = "cobol"


def test_language_override_cli() -> None:
    declared = harness.template_declared_languages(harness.read_canonical_template())
    assert UNSUPPORTED_LANGUAGE not in declared

    run = harness.run_cli_language_override(UNSUPPORTED_LANGUAGE)

    assert run.returncode == 2
    assert run.stderr == (
        f"error: unsupported --languages token(s): {UNSUPPORTED_LANGUAGE}; "
        f"allowed languages: {', '.join(declared)}\n"
    )
    assert "CLAUDE.md" not in run.root_files
    assert "AGENTS.md" not in run.root_files
