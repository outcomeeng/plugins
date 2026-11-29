"""Root authorization follows every generated catalog change.

In process: each generated checkout lives in memory and holds only its catalogs.
The role case of ``plugin-list-complete`` runs against a real checkout in
``test_plugin_authorization.scenario.l2.py``, beside ``catalog-plugin-list``.
"""

from outcomeeng_testing.harnesses.plugin_authorization import (
    PluginAuthorizationObservation,
    for_all_plugin_authorization_changes,
)


def test_plugin_catalog_changes_drive_root_authorization() -> None:
    def follows_catalog(observation: PluginAuthorizationObservation) -> None:
        assert observation.initial_plugins == observation.catalog
        assert observation.updated_plugins == (
            *observation.catalog,
            observation.additional_plugin,
        )
        assert observation.plugin_added_document != observation.initial_document

    for_all_plugin_authorization_changes(follows_catalog)
