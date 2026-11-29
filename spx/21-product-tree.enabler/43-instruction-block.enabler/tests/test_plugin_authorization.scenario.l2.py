"""Scenario evidence for the authorized plugin list read from a real checkout on disk.

``test_role_on_disk_leaves_guide_unchanged`` adds one role file to a real checkout,
the case of ``plugin-list-complete`` a render could read from disk outside the
checkout reader the in-memory property serves.
"""

from outcomeeng.distribution.contracts import Target
from outcomeeng_testing.harnesses.plugin_authorization import (
    render_authorization_from_checkout,
)

PLUGINS = ("alpha", "beta")


def test_catalog_plugin_list() -> None:
    document = render_authorization_from_checkout(Target.CLAUDE, PLUGINS)

    authorization_lines = [
        line for line in document.splitlines() if line.startswith("Authorized plugins:")
    ]
    assert authorization_lines == ["Authorized plugins: alpha, beta."]


def test_role_on_disk_leaves_guide_unchanged() -> None:
    without_role = render_authorization_from_checkout(Target.CLAUDE, PLUGINS)
    with_role = render_authorization_from_checkout(
        Target.CLAUDE, PLUGINS, roles=("inspector",)
    )

    assert with_role == without_role
