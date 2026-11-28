# Test-Infrastructure Reach by Static Import Index

The selected gate decides how far a changed first-party module reaches by a static import index: the set of executed test files that import the module, directly or through other first-party modules, derived from `ast` import statements over the modules of `outcomeeng`, `outcomeeng_evals`, or `outcomeeng_testing` and every `spx/**/tests/` file. A module touches the Node of each executed test it reaches, and a module no test reaches touches no Node; a changed artifact the index cannot trace, such as a non-Python file read by path, touches every Node that holds an `l2` test file. The planner receives the index as a value; the command edge builds it from the repository root.

## Rationale

Test infrastructure is production code whose only consumers are executed tests, so the tests that import a module are the complete set of evidence its change can alter. A directory-level rule cannot see that boundary and escalates every harness edit to the whole bundle, while a per-node rule that trusts a path prefix cannot see a harness two nodes share. The import graph is the one observable that answers both, and `ast` reads it without executing any module — importing a harness to discover its importers would run test-infrastructure code inside the gate and couple selection to the interpreter's module cache. Text search over import lines is rejected because it cannot resolve relative imports or distinguish a package import from a submodule import. A fixture consumed by path leaves no import edge, so the index cannot bound its reach and the full surface is the only safe answer. Passing the index as a value keeps `build_selected_gate_plan` a pure function of its inputs, so planning is verifiable against a synthetic repository under `tmp_path` while the command edge alone touches the real checkout.

## Invariants

- Reach is monotone: adding an importer never narrows a module's reach.
- A package `__init__` module is reached by every importer of any name from that package.
- The node of an executed test is the path prefix before its `tests/` directory.

## Verification

### Test.Mapping: import-forms

Each import statement form an executed test or first-party module carries resolves to the first-party module names it depends on: the imported module and every package on its dotted path, plus the submodule when the imported name resolves to one, with a relative import resolving against the package of the module that holds it.

| Case             | Statement in a module of package `a.b` | Module names the index records                             |
| ---------------- | -------------------------------------- | ---------------------------------------------------------- |
| plain-import     | `import a.b`                           | `a`, `a.b`                                                 |
| from-submodule   | `from a.b import c`, `c` a submodule   | `a`, `a.b`, `a.b.c`                                        |
| from-attribute   | `from a.b import c`, `c` an attribute  | `a`, `a.b`                                                 |
| relative-package | `from . import c`                      | `a`, `a.b`, and `a.b.c` when `c` is a submodule            |
| relative-module  | `from .c import d`                     | `a`, `a.b`, `a.b.c`, and `a.b.c.d` when `d` is a submodule |

### Test.Property: reach

- reach-chain: ALWAYS: reach closes transitively over first-party modules before it is projected onto executed tests — for any chain of first-party modules in which each imports the next, an executed test importing the first reaches every module in the chain

### Test.Compliance: index

- index-no-import: NEVER: the index imports, executes, or reloads a first-party or test module to discover its dependencies — a module whose import has an observable side effect leaves no trace after the index is built

### Audit

- ALWAYS: `build_selected_gate_plan` accepts the test-infrastructure index as a parameter typed by a source-owned value class, and only the command edge (`run_selected_check`) constructs it from the repository root — enables `l1` verification of reach decisions against a synthetic repository ([audit])
- index-from-ast: ALWAYS: the index is built from `ast.parse` over the modules of `outcomeeng`, `outcomeeng_evals`, or `outcomeeng_testing` and executed test files, resolving absolute and relative import statements into first-party module names
- NEVER: the planner reads the filesystem or the environment to decide reach — every reach decision comes from the injected index ([audit])
- no-pattern-touch: NEVER: a changed first-party module touches a Node by path pattern alone — the Nodes it touches follow from the reach the index reports, and every Node that holds an `l2` test file follows from a reach the index cannot trace
