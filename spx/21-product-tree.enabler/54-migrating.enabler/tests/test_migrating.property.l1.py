"""Property evidence for the idempotence of the citation conversion.

In process: each generated tree lives in memory and converts through the
script's ``convert_files``. The scenario tests run the script over trees on disk.
"""

from __future__ import annotations

from outcomeeng_testing.harnesses.link_conversion import (
    MemoryConversionPass,
    exercise_generated_trees,
)


def test_converting_a_converted_tree_changes_nothing() -> None:
    def verifies(first: MemoryConversionPass, second: MemoryConversionPass) -> None:
        assert second.files == first.files
        assert second.rewritten == ()
        assert second.unconvertible == first.unconvertible

    exercise_generated_trees(verifies)
