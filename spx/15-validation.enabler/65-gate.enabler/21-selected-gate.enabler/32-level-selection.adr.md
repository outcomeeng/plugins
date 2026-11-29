# Local Gate Test Selection

CONSTRAINS the test files the local `check` wrapper runs and the results it reuses
TO every `l1` test file, the `l2` test files of each touched Node, and a passing result reused while every input its run recorded reads the same
SO THAT a local run spends host time only on the tests whose verdict a changeset can change, while `check-full` and CI run the whole suite

## Verification

### Test.Compliance: level selection

- every-l1: ALWAYS: for every changeset that changes at least one path, the `check` plan's pytest step targets every `l1` test file under `spx/**/tests/` whose result it does not reuse.
- touched-l2: ALWAYS: the `check` plan's pytest step targets the `l2` test files of each touched Node whose result it does not reuse, and no other `l2` test file.
- node-directory-touch: ALWAYS: a changed path under `spx/` touches the deepest Node whose directory holds it, and each descendant of that Node.
- decision-record-touch: ALWAYS: a changed Decision Record touches each Node it governs: each sibling at a higher Index in its Index space, with every descendant of those siblings.
- module-touch: ALWAYS: a changed module of `outcomeeng`, `outcomeeng_evals`, or `outcomeeng_testing` outside the full-gate surface touches each Node whose executed tests import it, directly or through other first-party modules, by the static import index.
- other-path-touch: ALWAYS: a changed path outside `spx/` that no rule above assigns, a skill script, skill text, template, or generated runtime file among them, and every path of the full-gate surface, touches every Node that holds an `l2` test file.

### Test.Compliance: result reuse

- recorded-inputs: ALWAYS: the run of a test file under `check` records its outcome and its inputs: the content hash of each repository file the run imports or opens for reading, as the Python audit events `import` and `open` report them, a bytecode file under `__pycache__/` counting as its source file; the content hash of `uv.lock`, `pyproject.toml`, and each `conftest.py` on the test file's path; the interpreter version; the hash of the repository's path set as `git ls-files --cached --others --exclude-standard` lists it; and the value of each environment variable whose name begins with `OUTCOMEENG_` or `SPX_`, and of `HOME`, `PATH`, and `TMPDIR`.
- reuse-unchanged: ALWAYS: `check` reuses the result of a test file, and leaves the file out of its pytest step, exactly when its latest record passed and every input the record holds reads the same; the plan names each reused file with the head commit and the time of the run that made its record.
- no-reuse-process: NEVER: `check` reuses the result of a run that starts a process, as the audit events `subprocess.Popen`, `os.exec`, `os.posix_spawn`, `os.spawn`, and `os.system` report it, or that opens for reading a path Git ignores or a file outside the repository, other than a file under the interpreter's `sys.prefix` and `sys.base_prefix` and a bytecode file under `__pycache__/`.
- no-reuse-failed: NEVER: `check` reuses a result other than passed.
- full-no-reuse: NEVER: `check-full` reads or writes a result record; it runs the complete validation-plus-test recipe set for CI and explicit full-gate runs except the L3 tests [`spx/13-infrastructure.enabler/21-test-infrastructure.enabler/14-l3-tests.pdr.md`](spx/13-infrastructure.enabler/21-test-infrastructure.enabler/14-l3-tests.pdr.md) declares.

### Test.Compliance: result store

- pool-store: ALWAYS: the result records live in one directory under the path `git rev-parse --git-common-dir` prints, outside `.spx/`, so a record that one worktree of the pool writes serves a run in every other.
- atomic-record: ALWAYS: each record is written to a temporary file in the store and renamed into place under a name derived from its test file and the hash of its inputs, so no reader sees a partial record and no worktree overwrites the record of another.
