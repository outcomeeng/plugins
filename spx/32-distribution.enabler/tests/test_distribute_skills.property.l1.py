"""Property evidence for skill collection across plugins.

In process: each generated set of built plugins lives in memory. The scenarios
of skill collection read built plugins from disk.
"""

from collections import Counter

from outcomeeng_testing.harnesses.distribution import (
    for_all_plugin_skill_collections,
)


def test_skill_collection_union_holds() -> None:
    def collects_the_union(
        plugin_skills: dict[str, tuple[str, ...]], collected: tuple[str, ...]
    ) -> None:
        expected = Counter(
            skill_name
            for skill_names in plugin_skills.values()
            for skill_name in skill_names
        )
        assert Counter(collected) == expected

    for_all_plugin_skill_collections(collects_the_union)
