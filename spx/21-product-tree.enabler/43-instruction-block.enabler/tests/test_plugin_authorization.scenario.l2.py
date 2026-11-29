"""Scenario evidence for the authorized plugin list read from a real catalog file."""

from outcomeeng.distribution.contracts import Target
from outcomeeng_testing.harnesses.plugin_authorization import (
    render_authorization_from_checkout,
)


def test_catalog_plugin_list() -> None:
    document = render_authorization_from_checkout(Target.CLAUDE, ("alpha", "beta"))

    authorization_lines = [
        line for line in document.splitlines() if line.startswith("Authorized plugins:")
    ]
    assert authorization_lines == ["Authorized plugins: alpha, beta."]
