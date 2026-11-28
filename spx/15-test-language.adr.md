# Test Language Selection

Python (pytest) is the language and runner for all `[test]` evidence in the Product Tree. Test files follow `test_{subject}.{evidence}.{level}[.{runner}].py` and live under each node's `tests/` directory. The `[test]` lane is one of the evidence-execution lanes declared in [`spx/31-outcomeeng.enabler/31-verification.enabler/14-verification.pdr.md`](spx/31-outcomeeng.enabler/31-verification.enabler/14-verification.pdr.md); this decision selects its language and runner. `[eval]` evidence lives in a separate lane this decision does not govern.

## Rationale

Two categories of artifact produce `[test]` evidence: infrastructure scripts (validation, distribution, xml-spacing, eval-harness internals), which are Python tested with pytest; and skill behavior verified through observable side effects — file outputs, structured verdicts, link-integrity checks — where pytest verifies the harness contract and the lane stays deterministic because the grader is code, not an LLM. LLM-driven skill behavior, where the assertion is about what the model concludes rather than what observable artifact it produces, belongs in the `[eval]` lane. Implementation code in the marketplace is Python, the marketplace ships a single quality gate, and orphaned test files that no runner collects create phantom evidence — a single language and runner makes collection deterministic. Product tree node directories are kebab-case while Python modules require snake_case imports, so one file-naming rule reconciles both. A single runner spanning all evidence mechanisms collapses cost profiles into one gate; shell runners lose import-mode discovery and parametrization; per-node runner configuration drifts when a node moves.

## Verification

### Audit

- ALWAYS: use Python (pytest) for all `[test]` evidence in the Product Tree — the quality gate runs a single runner for this lane ([audit])
- ALWAYS: reference Python test files with a `[test]` link whose path matches `tests/test_{subject}.{evidence}.{level}.py` ([audit])
- ALWAYS: `pytest.ini` (or `pyproject.toml` `[tool.pytest.ini_options]`) declares `testpaths` covering `spx/` so pytest discovers every `test_*.py` under any `spx/**/tests/` directory ([audit])
- NEVER: use a non-pytest runner for `[test]` evidence in the Product Tree — the lane is single-runner by decision ([audit])
- NEVER: route `[eval]` evidence through pytest as its primary execution surface — `[eval]` belongs to the lane governed by [`spx/31-outcomeeng.enabler/31-verification.enabler/14-verification.pdr.md`](spx/31-outcomeeng.enabler/31-verification.enabler/14-verification.pdr.md) ([audit])
- NEVER: reference a `[test]` link from a spec assertion to a path outside `spx/**/tests/` — co-location is mandatory for `[test]`-lane evidence ([audit])
- rewrite-not-rename: NEVER: a test file that breaks its declared execution level is repaired by renaming its level; the repair rewrites it so that it covers the same linked Assertions at less cost, with no lower line or branch coverage of its Node's code, measured with `pytest-cov` before and after the rewrite
