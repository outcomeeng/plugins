"""Generated test trees and recorded-input changes for level-selection evidence."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from hypothesis import strategies as st
from hypothesis.strategies import SearchStrategy

from outcomeeng.validation._steps import EXECUTION_LEVELS
from outcomeeng.validation.result_reuse import ENVIRONMENT_NAMES, FIXED_INPUT_FILES

NODE_SLUG_ALPHABET: Final = "abcdefghijklmnopqrstuvwxyz"
MAX_NODES: Final = 6
MAX_FILES_PER_LEVEL: Final = 2
# The generated tree's test file and the inputs its record holds; the harness
# builds the repository these name.
GENERATED_TEST_FILE: Final = "spx/21-alpha.enabler/tests/test_subject.compliance.l1.py"
READ_INPUTS: Final = ("outcomeeng/subject.py", "spx/21-alpha.enabler/alpha.md")
CONFTEST_INPUTS: Final = (
    "conftest.py",
    "spx/conftest.py",
    "spx/21-alpha.enabler/conftest.py",
    "spx/21-alpha.enabler/tests/conftest.py",
)
NAMED_ENVIRONMENT: Final = (*ENVIRONMENT_NAMES, "OUTCOMEENG_SAMPLE", "SPX_SAMPLE")
ADDED_ENVIRONMENT: Final = ("OUTCOMEENG_ADDED", "SPX_ADDED")
ADDED_PATH: Final = "src/added.md"


def node_paths() -> SearchStrategy[tuple[str, ...]]:
    """Flat Node directories under `spx/`, each with a distinct Index."""

    return st.lists(
        st.text(alphabet=NODE_SLUG_ALPHABET, min_size=1, max_size=6),
        min_size=1,
        max_size=MAX_NODES,
        unique=True,
    ).map(
        lambda slugs: tuple(
            f"spx/{10 + position}-{slug}.enabler" for position, slug in enumerate(slugs)
        )
    )


def level_trees() -> SearchStrategy[tuple[tuple[str, ...], frozenset[str]]]:
    """Test files of every level across generated Nodes, and a set of touched Nodes."""

    def tree(
        nodes: tuple[str, ...],
    ) -> SearchStrategy[tuple[tuple[str, ...], frozenset[str]]]:
        files = st.lists(
            st.tuples(
                st.sampled_from(nodes),
                st.sampled_from(EXECUTION_LEVELS),
                st.integers(min_value=0, max_value=MAX_FILES_PER_LEVEL - 1),
            ),
            unique=True,
        ).map(
            lambda entries: tuple(
                sorted(
                    f"{node}/tests/test_case{number}.compliance.{level}.py"
                    for node, level, number in entries
                )
            )
        )
        touched = st.frozensets(st.sampled_from(nodes))
        return st.tuples(files, touched)

    return node_paths().flatmap(tree)


@dataclass(frozen=True)
class InputChange:
    """One change of an input a record holds."""

    kind: str
    target: str
    value: str = ""


def input_changes() -> SearchStrategy[InputChange]:
    """Every kind of input change the input-invalidation property names."""

    return st.one_of(
        st.sampled_from((*READ_INPUTS, *FIXED_INPUT_FILES, GENERATED_TEST_FILE)).map(
            lambda path: InputChange(kind="file", target=path)
        ),
        st.sampled_from(CONFTEST_INPUTS).map(
            lambda path: InputChange(kind="add-conftest", target=path)
        ),
        st.text(alphabet="0123456789.", min_size=1, max_size=4).map(
            lambda value: InputChange(kind="interpreter", target="", value=value)
        ),
        st.just(InputChange(kind="add-path", target=ADDED_PATH)),
        st.sampled_from(READ_INPUTS).map(
            lambda path: InputChange(kind="delete-path", target=path)
        ),
        st.sampled_from(READ_INPUTS).map(
            lambda path: InputChange(
                kind="rename-path", target=path, value=f"{path}.moved"
            )
        ),
        st.tuples(
            st.sampled_from((*NAMED_ENVIRONMENT, *ADDED_ENVIRONMENT)),
            st.text(alphabet=NODE_SLUG_ALPHABET, min_size=1, max_size=5),
        ).map(
            lambda pair: InputChange(kind="environment", target=pair[0], value=pair[1])
        ),
    )
