# Issues: Selected Gate

## Gate-step path selection duplicates the generated-sources declaration

`outcomeeng/validation/selected_gate.py` selects gate steps from hardcoded `dist/claude/**`, `dist/codex/**`, and instruction-block path lists that duplicate relations 1 and 2 of `spx/local/generated-sources.toml`, while [`spx/31-outcomeeng.enabler/31-verification.enabler/15-generated-attribution.pdr.md`](spx/31-outcomeeng.enabler/31-verification.enabler/15-generated-attribution.pdr.md) makes the committed declaration the single source of generated-path knowledge for verifiers and consumers.

**Resolution shape**: derive the selector's generated-path patterns from `spx/local/generated-sources.toml`. The migration is deferred because it is an implementation change with its own test evidence in the validation infrastructure, and the `spx` verification scope projection partly supersedes the selector's consumption of the declaration; revisit the migration scope when that projection lands. `spx/31-outcomeeng.enabler/31-verification.enabler/ISSUES.md` records the agentic-runner side of the same projection.

## `l1` tests cross an `l2` boundary

**Evidence:** A run of every `l1` test file of the Product Tree at commit `744cf8cf23`, traced through the Python audit events of each test's setup, call and teardown, records that these `l1` files cross a boundary [`l1-boundaries`](spx/31-outcomeeng.enabler/31-verification.enabler/31-test-verification.enabler/21-evidence-types.pdr.md) places at `l2`:

- `tests/test_infrastructure_index.compliance.l1.py`: write a file, make a temporary directory
- `tests/test_infrastructure_index.scenario.l1.py`: write a file, make a temporary directory
- `tests/test_selected_gate.compliance.l1.py`: write a file, start a process, make a temporary directory
- `tests/test_selected_gate.mapping.l1.py`: write a file, start a process, make a temporary directory

**Impact:** Each run of these files starts processes or writes into temporary trees on the host every Position shares, so local and CI gates spend that load on every run.

**Settlement condition:** Each listed file covers the same linked Assertions in process, with no lower line or branch coverage of this Node's code, or the evidence that needs the boundary stands in an `l2` file written for it.
