# Selected Gate

PROVIDES changed-path selection of deterministic gate steps and level selection of test files for the local `check` wrapper, reuse of each passing result whose recorded inputs read the same, and the skip of the L3 tests from `just check` and `just check-full`
SO THAT coding agents, contributor workstations, and CI
CAN run the deterministic gate steps that prove the current slice without spending local time on unrelated full-gate work or on tests that need credentials and consume quota

## Assertions

### Mappings

- Changed repository paths map to a deterministic ordered subset of source-owned validation steps, with each selected step carrying a human-readable reason for inclusion: a Markdown or spec path selects the formatting check and the spx Markdown validation with the Markdown reason; a workflow or shell path selects actionlint and ShellCheck with the workflow reason; a Python path selects ruff format and ruff check, and a path of an importable product package also selects mypy and pyright, each with the Python reason; a plugin skill, shared fragment, or generated runtime path selects the steps the gate names as its skill surface with the skill reason; an instruction-block source path selects the instruction-block diff with the instruction-block reason; an eval prompt path selects the eval-prompt check with the eval reason; and a Product Tree path selects the evidence-link check with the evidence-link reason ([test](tests/test_selected_gate.mapping.l2.py))
- A changed path under `spx/` maps to the evidence-link integrity step alongside the markdown lane, and a changed path outside `spx/` does not select it — a spec edit that leaves a `[test]` or `[eval]` link dangling fails the selected gate ([test](tests/test_selected_gate.mapping.l1.py))
- [import-forms](tests/test_infrastructure_index.mapping.l1.py): Every import statement form an executed test or first-party module can carry — `import a.b`, `from a.b import c` naming a submodule, `from a.b import c` naming an attribute, `from . import c`, and `from .c import d` — maps to the first-party module names the static import index records for it: the imported module and every package on its dotted path, plus the submodule when the imported name resolves to one

### Scenarios

- Given a harness module that imports a generator module and an executed test that imports only the harness, when the index is built, then the generator's reach includes that test ([test](tests/test_infrastructure_index.scenario.l1.py))
- [one-node-repair](tests/test_selected_gate.scenario.l1.py): Given a tree whose Nodes `a` and `b` each hold one `l1` and one `l2` test file, no result record, and a changeset that edits only the `l2` test file of `a`, when the selected gate plans, then its pytest step targets the two `l1` files and the `l2` file of `a`, and not the `l2` file of `b`
- [unchanged-rerun](tests/test_selected_gate.scenario.l1.py): Given a test file whose latest record passed and whose recorded inputs all read the same, when the selected gate plans again, then its pytest step leaves the file out and the plan names it as reused with the head commit and the time of the run that made the record
- [shared-record](tests/test_selected_gate.scenario.l1.py): Given a record that one worktree of a pool wrote for a test file, when the selected gate plans in another worktree of the pool whose inputs for that file read the same, then the plan reuses that record

### Properties

- Gate selection is deterministic for any ordering or duplication of the same changed-path set ([test](tests/test_selected_gate.property.l1.py))
- [level-plan](tests/test_selected_gate.property.l1.py): For any test tree of `l1`, `l2`, and `l3` files across generated Nodes, with no result record, and any set of touched Nodes, the planned pytest step targets every `l1` file and exactly the `l2` files of the touched Nodes, and no `l3` file
- [input-invalidation](tests/test_selected_gate.property.l1.py): For any recorded passing run and any change of one input the record holds, a repository file the run read, `uv.lock`, `pyproject.toml`, a `conftest.py` on its path, the interpreter version, an added, deleted, or renamed path that `git ls-files --cached --others --exclude-standard` lists, or a named environment variable, the selected gate runs the file again
- [reach-chain](tests/test_infrastructure_index.property.l1.py): For any chain of first-party modules in which each imports the next and an executed test imports the first, every module in the chain reaches that test

### Compliance

- ALWAYS: `just check` and `just check-full` select no L3 test, the real-agent Codex tests among them, whatever the changeset changes ([test](tests/test_selected_gate.compliance.l1.py))
- NEVER: the skip of the L3 tests removes any other step or test from the selected deterministic scope, including when local selection widens to the full deterministic suite ([test](tests/test_selected_gate.compliance.l1.py))
- ALWAYS: the plan displays the skip of the L3 tests and its reason before running selected steps ([test](tests/test_selected_gate.compliance.l2.py))
- ALWAYS: the selected gate prints the selected steps and reasons before running them through the existing signal-safe recipe orchestrator, preserving bounded output and structured summaries ([test](tests/test_selected_gate.compliance.l2.py))
- ALWAYS: when the canonical changeset-scope helper cannot resolve the remote default branch, the selected gate returns its structured git-discovery failure instead of propagating the helper exception ([test](tests/test_selected_gate.compliance.l2.py))
- [index-no-import](tests/test_infrastructure_index.compliance.l1.py): NEVER: building the static import index imports, executes, or reloads a first-party or test module — a module whose import has an observable side effect leaves no trace after the index is built
- [index-required](tests/test_selected_gate.compliance.l1.py): NEVER: the planner classifies a changed module of `outcomeeng`, `outcomeeng_evals`, or `outcomeeng_testing` outside the full-gate surface without the static import index — a plan built with none supplied raises the source-owned error naming the paths it cannot classify
- [every-l1](tests/test_selected_gate.compliance.l1.py): ALWAYS: for every changeset that changes at least one path, the `check` plan's pytest step targets every `l1` test file under `spx/**/tests/` whose result it does not reuse
- [touched-l2](tests/test_selected_gate.compliance.l1.py): ALWAYS: the `check` plan's pytest step targets the `l2` test files of each touched Node whose result it does not reuse, and no other `l2` test file
- [node-directory-touch](tests/test_selected_gate.compliance.l1.py): ALWAYS: a changed path under `spx/` touches the deepest Node whose directory holds it, and each descendant of that Node
- [decision-record-touch](tests/test_selected_gate.compliance.l1.py): ALWAYS: a changed Decision Record touches each Node it governs: each sibling at a higher Index in its Index space, with every descendant of those siblings
- [module-touch](tests/test_selected_gate.compliance.l1.py): ALWAYS: a changed module of `outcomeeng`, `outcomeeng_evals`, or `outcomeeng_testing` outside the full-gate surface touches each Node whose executed tests import it, directly or through other first-party modules, by the static import index
- [other-path-touch](tests/test_selected_gate.compliance.l1.py): ALWAYS: a changed path outside `spx/` that no rule above assigns, a skill script, skill text, template, or generated runtime file among them, and every path of the full-gate surface, touches every Node that holds an `l2` test file
- [recorded-inputs](tests/test_selected_gate.compliance.l1.py): ALWAYS: the run of a test file under `check` records its outcome and its inputs: the content hash of each repository file the run imports or opens for reading, as the Python audit events `import` and `open` report them, a bytecode file under `__pycache__/` counting as its source file; the content hash of `uv.lock`, `pyproject.toml`, and each `conftest.py` on the test file's path; the interpreter version; the hash of the repository's path set as `git ls-files --cached --others --exclude-standard` lists it; and the value of each environment variable whose name begins with `OUTCOMEENG_` or `SPX_`, and of `HOME`, `PATH`, and `TMPDIR` ([test](tests/test_selected_gate.compliance.l2.py))
- [reuse-unchanged](tests/test_selected_gate.compliance.l1.py): ALWAYS: `check` reuses the result of a test file, and leaves the file out of its pytest step, exactly when its latest record passed and every input the record holds reads the same; the plan names each reused file with the head commit and the time of the run that made its record
- [no-reuse-process](tests/test_selected_gate.compliance.l1.py): NEVER: `check` reuses the result of a run that starts a process, as the audit events `subprocess.Popen`, `os.exec`, `os.posix_spawn`, `os.spawn`, and `os.system` report it, or that opens for reading a path Git ignores or a file outside the repository, other than a file under the interpreter's `sys.prefix` and `sys.base_prefix` and a bytecode file under `__pycache__/` ([test](tests/test_selected_gate.compliance.l2.py))
- [no-reuse-failed](tests/test_selected_gate.compliance.l1.py): NEVER: `check` reuses a result other than passed ([test](tests/test_selected_gate.compliance.l2.py))
- [full-no-reuse](tests/test_selected_gate.compliance.l1.py): NEVER: `check-full` reads or writes a result record; it runs the complete validation-plus-test recipe set for CI and explicit full-gate runs except the L3 tests [`spx/13-infrastructure.enabler/21-test-infrastructure.enabler/14-l3-tests.pdr.md`](spx/13-infrastructure.enabler/21-test-infrastructure.enabler/14-l3-tests.pdr.md) declares
- [pool-store](tests/test_selected_gate.compliance.l1.py): ALWAYS: the result records live in one directory under the path `git rev-parse --git-common-dir` prints, outside `.spx/`, so a record that one worktree of the pool writes serves a run in every other
- [atomic-record](tests/test_selected_gate.compliance.l1.py): ALWAYS: each record is written to a temporary file in the store and renamed into place under a name derived from its test file and the hash of its inputs, so no reader sees a partial record and no worktree overwrites the record of another

### Test.Compliance: Hypothesis profile

- [check-local-profile](tests/test_selected_gate.compliance.l1.py): ALWAYS: every pytest step `just check` plans, a full-surface plan's included, loads the Hypothesis profile `local`
- [check-full-profile](tests/test_selected_gate.compliance.l1.py): ALWAYS: every pytest step `just check-full` runs, on a workstation and in CI, loads the Hypothesis profile `full`

### Audit

- index-from-ast: ALWAYS: the static import index is built from `ast.parse` over the modules of `outcomeeng`, `outcomeeng_evals`, or `outcomeeng_testing` and executed test files, resolving absolute and relative import statements into first-party module names
- no-pattern-touch: NEVER: a changed first-party module touches a Node by path pattern alone — the Nodes it touches follow from the reach the index reports, and every Node that holds an `l2` test file follows from a reach the index cannot trace
