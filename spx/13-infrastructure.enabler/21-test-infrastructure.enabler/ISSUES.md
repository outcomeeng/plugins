# Issues

## The CI gate harness types parsed workflow data as unjustified `Any` (SH-19644-02)

Standing finding SH-19644-02 on `outcomeeng_testing/harnesses/ci_gate.py`. The harness stands on main, outside the changeset of https://github.com/outcomeeng/plugins/pull/706, by the range `git diff --stat 39d028747bc38610adb6d74d4bba5488a861b65f...1efe32296f4afdbf35c7f91db0724576f24d3710 -- outcomeeng_testing/harnesses/ci_gate.py`, which prints nothing.

**Evidence**: `workflow`, `gate_job`, `gate_steps`, `setup_python_version`, and the workflow-job observer return or `cast` to `dict[str, Any]` and `list[dict[str, Any]]`. The observers `observe_gate_triggers`, `observe_gate_run_commands`, `observe_ci_toolchain`, `observe_gate_steps`, and `observe_workflow_jobs` then narrow each field with `cast` and no shape check.

**Impact**: a workflow whose shape differs from the cast reaches the tests as a wrong-typed value instead of a typed failure at the parse boundary, and the type checker accepts every use of the parsed data.

**Settlement condition**: parsed workflow and pyproject data cross the harness boundary as typed records, validated at the parse, with no unjustified `Any` and no unchecked `cast`. https://github.com/outcomeeng/changes/issues/816 carries that remedy.

## The CI gate test owns a gate-step predicate and a workflow file name

Standing finding on `spx/13-infrastructure.enabler/21-test-infrastructure.enabler/tests/test_ci_gate.compliance.l1.py`. The changeset of https://github.com/outcomeeng/plugins/pull/706 changes only the test's step-environment checks; `_inlined_gate_steps`, `test_gate_workflow_never_inlines_a_gate_step`, `test_inlined_gate_steps_are_detected`, and `test_yaml_suffixed_workflow_jobs_are_observed` stand as on main.

**Evidence**: the module-level function `_inlined_gate_steps` decides which workflow shell lines count as an inlined gate step, and `test_gate_workflow_never_inlines_a_gate_step` and `test_inlined_gate_steps_are_detected` both call it. `test_yaml_suffixed_workflow_jobs_are_observed` compares the observation with the literal file name `unbounded.yaml`, which the test chooses rather than imports.

**Impact**: the inlined-step rule lives in a test helper, outside both the linked test bodies and any production module, and the expected file name is test-owned data; neither the enforcement nor the expectation has a source owner.

**Settlement condition**: a production validator owns the inlined-step rule and the tests import it, and the expected workflow file name comes from the fixture's source rather than a test literal. https://github.com/outcomeeng/changes/issues/816 carries that remedy.

## `l1` tests cross an `l2` boundary

**Evidence:** A run of every `l1` test file of the Product Tree at commit `744cf8cf23`, and of `tests/test_hypothesis_profiles.compliance.l1.py` at commit `e33f02b421`, which adds it, traced through the Python audit events of each test's setup, call and teardown, records that these `l1` files cross a boundary [`l1-boundaries`](spx/31-outcomeeng.enabler/31-verification.enabler/31-test-verification.enabler/21-evidence-types.pdr.md) places at `l2`:

- `tests/test_hypothesis_profiles.compliance.l1.py`: write a file, start a process, make a temporary directory
- `tests/test_infra_placement.compliance.l1.py`: start a process
- `tests/test_l3_tests.compliance.l1.py`: start a process
- `tests/test_l3_tests.mapping.l1.py`: write a file, start a process, make a temporary directory
- `tests/test_spx_fixture_corpus.compliance.l1.py`: write a file, start a process
- `tests/test_spx_fixture_corpus.scenario.l1.py`: write a file
- `tests/test_spx_version_floor.compliance.l1.py`: write a file, start a process

**Impact:** Each run of these files starts processes or writes into temporary trees on the host every Position shares, so local and CI gates spend that load on every run.

**Settlement condition:** Each listed file covers the same linked Assertions in process, with no lower line or branch coverage of this Node's code, or the evidence that needs the boundary stands in an `l2` file written for it.

## No test compares a declared Hypothesis example count with the Base

**Evidence:** The Assertion `full-profile-count` in `test-infrastructure.md` states that under the `full` profile each Hypothesis test runs the example count its harness or test file declares at the Base, or 100 where neither declares one. Its linked file `tests/test_hypothesis_profiles.compliance.l1.py` holds two tests for it. `test_the_full_profile_runs_every_declared_count` checks that `profile_examples(n)` returns `n` under `full` for sample counts. `test_every_declared_count_reads_the_loaded_profile` checks that every `max_examples` keyword routes through `profile_examples`. Neither reads a count a harness or test file declares, and neither compares one with the Base. Changing a declared count, such as `LEVEL_PLAN_PROPERTY_EXAMPLES` in `outcomeeng_testing/harnesses/level_selection.py` from 60 to 5, leaves both tests passing. The test-evidence Audits of runs `2026-11-28_15-31-41-495-e7609f4ee229` and `2026-11-29_09-48-34-499-4b0222481fcf` record this gap.

**Impact:** A changed declared count lowers or raises the examples the `full` profile runs, and no gate notices, so CI's Quality Gate can run fewer examples than the Assertion states.

**Settlement condition:** A test fails when a declared count under `full` differs from an independent record of the Base counts, or the Assertion states only what the evidence shows: each test runs the count its harness or test file declares, or 100 where neither declares one.
