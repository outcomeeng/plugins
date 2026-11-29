"""Real template renders around isolated catalog and role changes.

Exposes:

- ``for_all_plugin_authorization_changes``. Replayable generated catalog changes,
  each rendered in process from an in-memory checkout: the render reads each
  catalog through the catalog validation the build uses, from the text the
  in-memory checkout holds at the catalog's path. No file is written and no
  process starts.
- ``render_authorization_from_checkout``. One render for a target from a real
  checkout in a temporary directory whose catalogs list the given plugins and
  whose first plugin holds the given roles, read from disk.

Exception case: the in-memory checkout is a controlled implementation of the
catalog read under the Stage 5 combinatorial-cost exception. It holds only the
catalogs, so a role added to it is visible to no read the render makes; the
role case of the authorization property therefore runs against a real checkout,
beside the catalog case ``catalog-plugin-list``, in the l2 scenario file.
"""

from collections.abc import Callable
from dataclasses import dataclass
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from hypothesis import given

from outcomeeng.distribution.build import SHARED_DIR_NAME, CatalogReader, render_text
from outcomeeng.distribution.contracts import (
    AGENTS_SUBDIR_NAME,
    PLUGINS_DIR_NAME,
    SOURCE_ROOT_NAME,
    Target,
)
from outcomeeng.distribution.installation import (
    CATALOG_PLUGIN_NAME_FIELD,
    CATALOG_PLUGINS_FIELD,
    CLAUDE_CATALOG_PATH,
    CODEX_CATALOG_PATH,
    catalog_plugin_names,
    catalog_plugin_names_from_text,
)
from outcomeeng.distribution.instruction_block import (
    AUTHORED_TEMPLATE_PATH,
    AUTHORIZED_PLUGIN_LIST_PREFIX,
    load_instruction_block_module,
)
from outcomeeng_testing.generators.plugin_authorization import (
    PluginAuthorizationCase,
    plugin_authorization_cases,
)
from outcomeeng_testing.harnesses.instruction_block import (
    run_instruction_block_property,
)

# The in-memory checkout's root; nothing is read from or written to this path.
IN_MEMORY_CHECKOUT = Path("/checkout")
CATALOG_PATHS = {
    Target.CLAUDE: CLAUDE_CATALOG_PATH,
    Target.CODEX: CODEX_CATALOG_PATH,
}
PLUGIN_AUTHORIZATION_PROPERTY_REPLAY = (
    "just test spx/21-product-tree.enabler/43-instruction-block.enabler/tests/"
    "test_plugin_authorization.property.l1.py"
)


@dataclass(frozen=True)
class PluginAuthorizationObservation:
    catalog: tuple[str, ...]
    additional_plugin: str
    initial_document: str
    plugin_added_document: str
    initial_plugins: tuple[str, ...]
    updated_plugins: tuple[str, ...]


def _catalog_text(names: tuple[str, ...]) -> str:
    return json.dumps(
        {CATALOG_PLUGINS_FIELD: [{CATALOG_PLUGIN_NAME_FIELD: name} for name in names]}
    )


def _listed_plugins(document: str) -> tuple[str, ...]:
    return tuple(
        name
        for line in document.splitlines()
        if line.startswith(AUTHORIZED_PLUGIN_LIST_PREFIX)
        for name in line.removeprefix(AUTHORIZED_PLUGIN_LIST_PREFIX)
        .strip()
        .removesuffix(".")
        .split(", ")
    )


def _render_root_guide(
    checkout: Path, target: Target, catalog_reader: CatalogReader
) -> str:
    """Render the authored template's root guide for ``target`` from ``checkout``."""
    module = load_instruction_block_module()
    rendered = render_text(
        AUTHORED_TEMPLATE_PATH.read_text(encoding="utf-8"),
        shared_root=checkout / SOURCE_ROOT_NAME / SHARED_DIR_NAME,
        variables={"target": target.value},
        catalog_reader=catalog_reader,
    )
    version = module.parse_template_version(rendered)
    if version is None:
        raise ValueError("authorization template has no version")
    return module.render(rendered, (), version, target.value)


def render_authorization_from_checkout(
    target: Target, plugins: tuple[str, ...], roles: tuple[str, ...] = ()
) -> str:
    """Render ``target``'s root guide from a real checkout listing ``plugins``.

    The temporary checkout holds the Claude Code and Codex catalogs, each listing
    ``plugins``, and one agent file for each of ``roles`` in the first plugin's
    agents directory; the render reads the checkout from disk.
    """
    with TemporaryDirectory() as directory:
        checkout = Path(directory)
        (checkout / SOURCE_ROOT_NAME / SHARED_DIR_NAME).mkdir(parents=True)
        for catalog_path in CATALOG_PATHS.values():
            path = checkout / catalog_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(_catalog_text(plugins), encoding="utf-8")
        for role in roles:
            path = _role_path(checkout, plugins[0], role)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(_role_text(role), encoding="utf-8")
        return _render_root_guide(checkout, target, catalog_plugin_names)


def _role_path(checkout: Path, plugin: str, role: str) -> Path:
    return (
        checkout
        / SOURCE_ROOT_NAME
        / PLUGINS_DIR_NAME
        / plugin
        / AGENTS_SUBDIR_NAME
        / f"{role}.md"
    )


def _role_text(role: str) -> str:
    return f"---\nname: {role}\ndescription: Inspect the requested artifact.\n---\n"


def for_all_plugin_authorization_changes(
    assertion: Callable[[PluginAuthorizationObservation], None],
) -> None:
    @given(case=plugin_authorization_cases())
    def generated_assertion(case: PluginAuthorizationCase) -> None:
        files: dict[Path, str] = {
            IN_MEMORY_CHECKOUT / CATALOG_PATHS[target]: _catalog_text(names)
            for target, names in case.catalogs.items()
        }

        def read_catalog(path: Path) -> tuple[str, ...]:
            return catalog_plugin_names_from_text(files[path], path)

        def render(target: Target) -> str:
            return _render_root_guide(IN_MEMORY_CHECKOUT, target, read_catalog)

        initial = {target: render(target) for target in Target}
        for target, names in case.catalogs.items():
            files[IN_MEMORY_CHECKOUT / CATALOG_PATHS[target]] = _catalog_text(
                (*names, case.additional_plugin)
            )
        for target, names in case.catalogs.items():
            plugin_added = render(target)
            assertion(
                PluginAuthorizationObservation(
                    catalog=names,
                    additional_plugin=case.additional_plugin,
                    initial_document=initial[target],
                    plugin_added_document=plugin_added,
                    initial_plugins=_listed_plugins(initial[target]),
                    updated_plugins=_listed_plugins(plugin_added),
                )
            )

    run_instruction_block_property(
        generated_assertion,
        replay_path=PLUGIN_AUTHORIZATION_PROPERTY_REPLAY,
    )
