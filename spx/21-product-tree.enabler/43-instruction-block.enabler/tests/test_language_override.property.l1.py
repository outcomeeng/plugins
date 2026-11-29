"""Property evidence for explicit language override validation.

In process: each generated token is judged through the rejection the CLI prints.
The scenario ``language-override-cli`` runs the CLI itself.
"""

from __future__ import annotations

from outcomeeng_testing.harnesses import instruction_block as harness


def test_unsupported_language_overrides_are_rejected() -> None:
    def rejects_the_token(observation: harness.LanguageOverrideObservation) -> None:
        assert observation.rejection is not None, observation.token
        assert observation.token in observation.rejection
        for language in observation.supported_languages:
            assert language in observation.rejection, language

    harness.for_all_unsupported_language_overrides(rejects_the_token)
