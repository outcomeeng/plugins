---
name: product-graph
description: >-
  Operates Product Tree (`spx/`) context, root guides, public privacy guard, authoring, verification,
  and integration workflows (`context`, `guide`, `guard`, `author`, `audit`, `review`, `apply`). Use
  when loading Role rules or Query Context, assembling Role launch prompts, checking or rendering
  root guides (`CLAUDE.md`, the canonical shared guide, and `GEMINI.md`), installing or checking the public-repository
  privacy guard, declaring or implementing `spx/` nodes, auditing specs or Decision Records, reviewing
  changesets, or syncing, opening PRs, and merging Product Tree branches.
allowed-tools:
  - Read
  - Write
  - Edit
  - Grep
  - Glob
  - Agent
  - Skill
  - Bash(python3:*)
  - Bash(git:*)
arguments: group verb target
argument-hint: context role <role> [move] | context launch <role> <target> | guide <check|write> | guard <check|install|patterns> | author <declare|specify|implement|fix> <target> | audit <assertions|evidence|decision|close> <target> | review <run|coherence> <scope> | apply <cut|check|preserve|round|repair|handoff|commit|sync|pr|merge> <target>
---

# product-graph

The `/product-graph` skill exposes the `context`, `guide`, `guard`, `author`, `audit`, `review`, and `apply` command groups, backed by the plugin's bundled scripts, `assets/base-guide.tmpl`, and `assets/public_guard.py`, and pairs with the Role subagents (`author`, `fixer`, `verifier`, and `applier`).

| Command                                         | Verb               | Result                                                                                                                                                                                                                                                                                         |
| ----------------------------------------------- | ------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `/product-graph context role <role> [move]`     | `context role`     | Prints the ordered Session Context layers (Role rules, session state, and named Query Context) for one Position or Role and move (defaulting omitted `move` via `DEFAULT_MOVE_FOR_ROLE`, e.g., `director` -> `oversee`, and running cleanly in bare `<org>/changes` checkouts without `spx/`). |
| `/product-graph context launch <role> <target>` | `context launch`   | Assembles the one isolated launch prompt for an `author`, `fixer`, `verifier`, or `applier` session under its Role subagent.                                                                                                                                              |
| `/product-graph guide check`                    | `guide check`      | Checks the canonical shared root guide plus thin harness deltas (`CLAUDE.md` and `GEMINI.md` when Antigravity spans exist) against bundled `assets/base-guide.tmpl`, `spx/local/product-part.md`, 5-class privacy rules, and the 24000-byte ceiling without writing.             |
| `/product-graph guide write`                    | `guide write`      | Renders the canonical harness-neutral shared root guide (`<= 24000` bytes) above the Product Part plus thin harness-specific root-guide deltas (`CLAUDE.md` and `GEMINI.md` omitting any `@` import) with fail-safe `public` visibility and privacy checks.                      |
| `/product-graph guard check`                    | `guard check`      | Scans a commit range, pre-push ref updates, or tracked files for session IDs, user or host names, local home paths, and private page links, or checks installed guard files against `assets/public_guard.py`.                                                                                  |
| `/product-graph guard install`                  | `guard install`    | Installs standalone stdlib `.githooks/public_guard.py` (from `assets/public_guard.py`), the repository `pre-push` hook (or `lefthook.yml` entry), and `.github/workflows/public-privacy-guard.yml` into a public repository.                                                                   |
| `/product-graph guard patterns`                 | `guard patterns`   | Lists the four public-repository private-string rule classes (`session_id`, `user_or_host`, `local_home_path`, `private_page_link`) in text or JSON format.                                                                                                                                    |
| `/product-graph author declare <change>`        | `author declare`   | Launches an Author session to open truth branch `change/<N>` from Base, write declared files matching the Change's Frame, validate Product Part gates, and commit on `change/<N>`.                                                                                                             |
| `/product-graph author specify <node>`          | `author specify`   | Launches an Author session on Application branch `apply/<N>` (never `change/<N>`) to write Evidence artifacts matching the Node's Malleability, link their slugs, and commit for the next step's gate.                                                                                         |
| `/product-graph author implement <node>`        | `author implement` | Verifies settled `Verification` before writing (stopping to return to Refinement on any gap), launches one Author session on `apply/<N>` directing composed skills to execute inside it without nested launch, and commits before Verification.                                                |
| `/product-graph author fix <node>`              | `author fix`       | Verifies settled `Verification` before writing (stopping to return to Refinement on any gap), launches one fresh Fixer session (never the author of the rejected Round) directing composed skills to execute inside it without nested launch, and commits the repair.                          |
| `/product-graph audit assertions <node>`        | `audit assertions` | Launches an isolated Verifier session to audit a Node's `Audit` rows (read-only) and seal one `spx verification run` returning its token.                                                                                                                                                      |
| `/product-graph audit evidence <node>`          | `audit evidence`   | Launches an isolated Verifier session to audit linked `tests/` and `evals/` of an Implementation-Malleable Node and seal separate `test` and `eval` runs.                                                                                                                                      |
| `/product-graph audit decision <record>`        | `audit decision`   | Launches an isolated Verifier session to audit a whole pinned PDR or ADR on type-content fit, placement, authority, form, and consistency, sealing one run.                                                                                                                                    |
| `/product-graph audit close <change>`           | `audit close`      | Launches an isolated Verifier session to read every declared file at close, verify `refs/changes/<N>/audited/<k>` and `change/<N>` against logged `audited`, and seal one `spx verification run`.                                                                                              |
| `/product-graph review run <scope>`             | `review run`       | Launches an isolated Verifier session to judge every changed file in `<base>..<head>` and seal its own findings and verdict via `--judgment-file` (`stale-base` or missing/incomplete judgment refused with 0 sealed runs).                                                                    |
| `/product-graph review coherence <scope>`       | `review coherence` | Launches an isolated Verifier session to judge whether `<base>..<head>` is one coherent unit (`APPROVED`, `REJECTED` with split sequence, or `UNKNOWN`).                                                                                                                                       |
| `/product-graph apply cut <change>`             | `apply cut`        | Verifies `refs/changes/<N>/audited/<k>` and `change/<N>` against logged `audited` and cuts Application branch `apply/<N>` from the verified audited head (refusing commits on `change/<N>`).                                                                                                   |
| `/product-graph apply check <change>`           | `apply check`      | Runs the five-failure rebase check on `apply/<N>` against the current default branch, waiting on open blockers and lowering to `Sliced` on binding mismatch, rebase conflict, Malleability drift, index collision, or unready infrastructure.                                                  |
| `/product-graph apply preserve <change>`        | `apply preserve`   | Preserves `apply/<N>` under immutable `refs/changes/<N>/kept-apply/<k>` without force-push before lowering or retargeting Application work.                                                                                                                                                    |
| `/product-graph apply round <node>`             | `apply round`      | Launches the next Author, Fixer, or Verifier Round in tree order via `/product-graph context launch`, releasing the Change when the Maintainer Round cap is reached.                                                                                                                           |
| `/product-graph apply repair <finding>`         | `apply repair`     | Applies and commits a bounded Mechanical Repair (refusing Decision Record or behavioral edits) and reruns Validate plus invalidated checks.                                                                                                                                                    |
| `/product-graph apply handoff <change>`         | `apply handoff`    | Stages an operational Handoff naming `apply/<N>` (never `change/<N>`) and release Transition YAML, or verifies Applied close conditions (including the declared-files gate) and stages Applied Transition YAML.                                                                                |
| `/product-graph apply commit <paths>`           | `apply commit`     | Stages explicit paths for one concern on `apply/<N>` (refusing `change/<N>`), commits via a scratch message file (`git commit -F`) without `--no-verify` or agent identity markers, and records the verification state.                                                                        |
| `/product-graph apply sync`                     | `apply sync`       | Fetches and brings the current branch or clean detached HEAD current per the repository's Product Part without `git reset` or `git stash`, reporting status with preservation proof.                                                                                                           |
| `/product-graph apply pr <branch>`              | `apply pr`         | Verifies `VERIFICATION_READINESS` and matching write target, pushes with explicit `HEAD:refs/heads/<branch>`, opens the pull request ready via `--body-file`, and watches checks once.                                                                                                         |
| `/product-graph apply merge <pr>`               | `apply merge`      | Enforces `VERIFICATION_READINESS`, `MERGE_READINESS` (including the declared-files merge gate against `refs/changes/<N>/audited/<k>`), `DEPLOYMENT_READINESS`, and `RELEASE_READINESS` in order per least Malleability and the Product Part.                                                   |

## context role

1. **Stage payload files.** Write any multi-line session state or pre-fetched Change Graph Query Context to files inside the harness scratch directory (never pass multi-line text, code spans, quotes, shell metacharacters, or JSON inline, through a heredoc, or through a pipe).
   - Result: scratch file paths ready for `--session-state-file` or `--query-output-file` when needed.
2. **Print the layered context.** Run the context script with the Position or Role, optional `[move]` (omitting `[move]` resolves the Role's default move via `DEFAULT_MOVE_FOR_ROLE`, such as `director` -> `oversee`, while unknown roles exit `2`), repository root (`--repo`), and optional `--target` (`--target` for Product Tree Queries `Scope`, `Structure`, `Work`, `Provides`, `Verification`, `State`, `Record`, `Naming`, `History`, and `Entry`, or `--query-output-file` / `--change-context-script` for Change Graph Queries `Refinement`, `Application`, `Audit`, `Close`, `Review`, `Priority`, `Parent`, and `Carry-forward`). Bare `<org>/changes` checkouts lacking a local `spx/` tree run cleanly without `--target`:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/context.py" role <role> [move] --repo <repo-root> [--target <target>]
   ```

   Pass `--format json` when structured layer fields are needed, and pass `--session-state-file <path>`, `--query <query>`, or `--query-output-file <path>` when overriding defaults.
   - Result: the ordered Session Context layers (`# Role Rules`, `# Session State`, and `# Move Context: <Query>` when the move names a Query) printed verbatim to standard output.
3. **Deliver layers verbatim.** Hand the script's output unchanged to the invoking Position or Role session without summarizing, omitting, or adding Role rules outside the script output.
   - Result: the invoking session holds its exact Role rules, session state, and verbatim Query Context.

## context launch

1. **Validate the Role and session state.** Select the Role (`author`, `fixer`, `verifier`, or `applier`), target, move (`declare`, `specify`, `implement`, `audit`, `review`, `close`, or `apply`), and session state inputs:
   - `author`: target subsection (default Query: `Work`); dispatches `product-graph:author`.
   - `fixer`: target subsection plus earlier Round artifacts and verdicts written to scratch files (`--earlier-artifacts-file`, `--earlier-verdicts-file`; default Query: `Work`); dispatches `product-graph:fixer`.
   - `verifier`: target plus committed subject SHA (`--commit <sha>`; default Query: `Verification` for `audit`, `Review` for `review`, `Close` for `close`); never pass earlier Round artifacts, earlier verdicts, Fixer instructions, or launcher reasoning; dispatches `product-graph:verifier`.
   - `applier`: target Change plus active Claim (`--claim <holder>`) and optional Handoff scratch file (`--handoff-file <path>`; default Query: `Application`); dispatches `product-graph:applier`.
   - Result: validated Role inputs and scratch file paths preserving Verifier isolation.
2. **Assemble the launch prompt.** Run the context script to print the one isolated launch prompt:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/context.py" launch <role> <target> --move <move> --repo <repo-root>
   ```

   Pass `--commit <sha>` for `verifier`, `--earlier-artifacts-file <file> --earlier-verdicts-file <file>` for `fixer`, and `--claim <holder>` (with optional `--handoff-file <file>`) for `applier`. Pass `--query <query>`, `--query-output-file <file>`, or `--change-context-script <file>` when supplying an explicit Query or Change Graph Query output.
   - Result: one launch prompt holding only the target, session state, Role rules from `context role`, and verbatim Query Context printed to standard output.
3. **Start the Role session.** Launch the Role's subagent with the assembled launch prompt alone and no text from the launcher's conversation.
   - Result: an isolated Role session running under `CLAUDE.md` and its assembled launch prompt.

## guide check

1. **Check the canonical shared root guide and thin harness deltas without modifying any file.** Run the guide script against the target repository root using the bundled public-safe `assets/base-guide.tmpl` (`${CLAUDE_SKILL_DIR}/assets/base-guide.tmpl`). Visibility defaults fail-safe to `public` unless `--visibility private` or `spx/local/product-part.md` front matter sets `visibility: private`; pass `--verify-remote` when checking a `private` repository with a GitHub remote and `gh` available:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/guide.py" check --repo <repo-root> --base-guide "${CLAUDE_SKILL_DIR}/assets/base-guide.tmpl"
   ```

   - Result: exits zero when the canonical harness-neutral shared root guide (imported by `CLAUDE.md`) matches the common Base Guide prefix above `## This repository` and `spx/local/product-part.md` (when present), the thin Claude delta (`@`-importing the canonical guide plus Claude spans) and thin `GEMINI.md` Antigravity delta (when Antigravity spans are non-empty, or absent when empty) match their rendered bytes, every rendered and on-disk file satisfies the five-class privacy guard under `public` visibility, and every present file stays within the 24000-byte ceiling; fails without writing naming offending files (`shape_refused`, `invalid_frontmatter`, `privacy_violation`, `visibility_mismatch`, `budget_exceeded`, or drift) while printing every expected file's size against 24000 bytes (reporting missing delta files as `missing (0 / 24000 bytes)`).

## guide write

1. **Render the canonical shared root guide plus thin harness-specific deltas.** Run the guide script against the target repository root using the bundled public-safe `assets/base-guide.tmpl` (`${CLAUDE_SKILL_DIR}/assets/base-guide.tmpl`). The script splits `assets/base-guide.tmpl` on standalone `<!-- harness:claude -->`..`<!-- /harness:claude -->` and `<!-- harness:agy -->`..`<!-- /harness:agy -->` markers into harness-neutral common text, Claude spans, and Antigravity spans. When `spx/local/product-part.md` is present, its valid YAML front matter (`visibility: public | private`) is stripped and its bytes from `## This repository` onward render verbatim into the canonical shared root guide (creating all target files if absent); when absent, the script preserves `## This repository` onward from the existing canonical shared root guide. Pass `--verify-remote` when writing with `visibility: private` and a GitHub remote with `gh` available:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/guide.py" write --repo <repo-root> --base-guide "${CLAUDE_SKILL_DIR}/assets/base-guide.tmpl"
   ```

   - Result: refuses before writing any file on malformed or unclosed harness markers (`shape_refused`), malformed front matter or unrecognized `visibility` (`invalid_frontmatter`), missing canonical shared root guide or missing `## This repository` heading (`shape_refused`), any five-class privacy finding under `public` visibility across any source or rendered file (`privacy_violation`), a `PUBLIC` GitHub remote under `--verify-remote` (`visibility_mismatch`), or any rendered file exceeding 24000 bytes (`budget_exceeded` naming each over-ceiling file and overage); otherwise writes the canonical harness-neutral shared root guide, the thin `@`-importing Claude delta, and thin `GEMINI.md` (Antigravity spans only, omitting any `@` import, or omitted when empty) and prints every written file's size against 24000 bytes.

## guard check

1. **Scan commits, tracked files, or installed guard files without writing.** Run the public privacy guard script against the target repository root. Pass `--range <base>..<head>` to scan commit messages and added diff lines across a commit range, `--tree` to scan tracked files at `HEAD`, `--pre-push` to read Git pre-push ref updates from standard input, or `--check-installed` (with `--template "${CLAUDE_SKILL_DIR}/assets/public_guard.py"`) to verify that `.githooks/public_guard.py`, the repository pre-push hook, and `.github/workflows/public-privacy-guard.yml` exist and match the bundled template:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/public_guard.py" check --repo <repo-root> --template "${CLAUDE_SKILL_DIR}/assets/public_guard.py" --check-installed
   ```

   - Result: exits zero when no session IDs (`session_id`), user or host names (`user_or_host`), local home paths (`local_home_path`), private page links (`private_page_link`), or installed-file drift exist (honoring allowlisted public artifact IDs listed under the `allowArtifacts` array in `.public-guard-allow.json`, e.g., `{"allowArtifacts": ["<artifact-id>"]}`); otherwise exits 1 naming each offending commit SHA, `commit-message` or `path:line`, and rule class (or drifted file path).

## guard install

1. **Install the standalone stdlib pre-push hook and CI workflow.** Run the public privacy guard installer against the target repository root using the bundled standalone template (`${CLAUDE_SKILL_DIR}/assets/public_guard.py`). Pass `--hook-mode githooks` (default, configuring `core.hooksPath` to `.githooks`) or `--hook-mode lefthook` when the repository manages hooks with Lefthook:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/public_guard.py" install --repo <repo-root> --template "${CLAUDE_SKILL_DIR}/assets/public_guard.py"
   ```

   - Result: writes `.githooks/public_guard.py` byte-identical to `assets/public_guard.py` (with zero plugin imports), writes `.githooks/pre-push` (or updates `lefthook.yml`) and `.github/workflows/public-privacy-guard.yml` with zero embedded local home paths or private literals, configures `core.hooksPath` when using `githooks`, and reports each installed path.
2. **Verify the installed guard immediately.** Run `guard check --check-installed` on the same repository root:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/public_guard.py" check --repo <repo-root> --template "${CLAUDE_SKILL_DIR}/assets/public_guard.py" --check-installed
   ```

   - Result: exits zero confirming `.githooks/public_guard.py`, the repository pre-push hook, and `.github/workflows/public-privacy-guard.yml` are installed and drift-free.

## guard patterns

1. **List the public privacy guard rule classes.** Run the public privacy guard script with `patterns` to print all four rule classes (`session_id`, `user_or_host`, `local_home_path`, `private_page_link`) in text format (default) or structured JSON (`--format json`):

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/public_guard.py" patterns [--format text|json]
   ```

   - Result: exits zero printing each `<rule>: <description>` line in text format, or a JSON object `{"command": "patterns", "rules": [...]}` carrying all four rule classes and descriptions when `--format json` is passed.

## author declare

1. **Assemble the Author launch prompt.** Assemble the `author` launch prompt (`declare` move, `Work` Query) through `/product-graph context launch`:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/author.py" dispatch declare <target> --repo <repo-root>
   ```

   - Result: an isolated Author launch prompt carrying Role rules from `/product-graph context` and verbatim `Work` Query Context.
2. **Open truth branch `change/<N>` from Base and author declared files.** Start `product-graph:author` with the assembled prompt alone. Inside the Author session, cut or check out `change/<N>` from Base before editing declared files (specs, Decision Records, contracts, Outcomes, or Committed Design Document bundles) matching the Change's Frame:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/author.py" declare open --repo <repo-root> --change <N> --base <base-sha>
   ```

   - Result: checkout positioned on truth branch `change/<N>` descending from `<base-sha>`, with declared files written cleanly and no tests, evals, probes, or implementation code touched.
3. **Validate gates and commit on `change/<N>`.** Inside the Author session, run `declare commit` with a scratch commit message file (and optional `--new-nodes-file <scratch-nodes-json>` for `NN` index assignment) to validate declared surface, form, and Product Part gates and commit on `change/<N>`:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/author.py" declare commit --repo <repo-root> --change <N> --message-file <scratch-message> [--new-nodes-file <scratch-nodes-json>]
   ```

   - Result: declared files committed on truth branch `change/<N>` ready for Operator review (`refs/changes/<N>/reviewed/<k>`) and independent Verifier Audit (`refs/changes/<N>/audited/<k>`).

## author specify

1. **Assemble the Author launch prompt.** Assemble the `author` launch prompt (`specify` move, `Work` Query) through `/product-graph context launch`:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/author.py" dispatch specify <node> --repo <repo-root>
   ```

   - Result: an isolated Author launch prompt carrying Role rules from `/product-graph context` and verbatim `Work` Query Context.
2. **Launch the Author session to write and link Evidence on `apply/<N>`.** Start `product-graph:author` with the assembled prompt alone. Inside the Author session, run `python3 "${CLAUDE_SKILL_DIR}/../../scripts/author.py" specify --repo <repo-root> --node <node> --artifacts-file <scratch-file> --change <N>` (enforcing checkout on `apply/<N>` and refusing `change/<N>`) to write behavior-coupled tests, eval definitions, or probe protocols matching the Node's Malleability, leave `Audit` rows unlinked, verify unimplemented tests fail only because governed behavior is absent, and link each plain slug.
   - Result: Evidence artifacts written and linked from the Node spec on `apply/<N>` without weakening declarations.
3. **Commit the verification step.** Commit the linked Evidence artifacts and slug-link updates on `apply/<N>` with a scratch message file before handing back to the next step's gate.
   - Result: committed verification step on `apply/<N>` ready for implementation.

## author implement

1. **Verify the settled `Verification` opening gate.** Confirm the governing Node holds settled `Verification` (including baseline-failing live Probe scenarios for skill nodes or failing tests for implementation nodes) with no spec or Verification gap. If `Verification` is unsettled or a spec or Verification gap exists, stop immediately and return to Refinement without modifying product files or weakening specs or Verification.
   - Result: confirmed settled `Verification`, or an immediate stop returning to Refinement with zero product files modified.
2. **Resolve the artifact kind or language skill and assemble the launch prompt.** Assemble the `author` launch prompt (`implement` move, `Work` Query) through `/product-graph context launch` and detect the matching language skill from the repository manifest (`pyproject.toml`, `tsconfig.json`, `Cargo.toml`, or `go.mod`) when not dispatching an artifact-kind skill, stopping cleanly naming the missing capability when absent:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/author.py" dispatch implement <node> --repo <repo-root>
   ```

   - Result: resolved artifact-kind or language skill dispatch target and one isolated Author launch prompt.
3. **Launch one Author session to implement with single-launch composition.** Start `product-graph:author` once with the assembled prompt alone. Direct any composed artifact-kind skill (such as `/skill author`) or language skill to execute directly inside this already-launched Author session without spawning a nested `product-graph:author` session, without editing spec Assertions, Decision Records, or linked Evidence, and without placing Product Tree paths in code comments or docstrings.
   - Result: implementation satisfying declared Evidence produced by one Author session on `apply/<N>` with zero nested launches and zero governance edits.
4. **Commit on `apply/<N>` before Verification.** Run `python3 "${CLAUDE_SKILL_DIR}/../../scripts/author.py" implement --repo <repo-root> --paths-file <scratch-paths-file> --message-file <scratch-message-file> --change <N>` (refusing `change/<N>`) to verify boundaries and commit the exact implementation state before handing back for Verification.
   - Result: clean committed implementation state on `apply/<N>` ready for Verification.

## author fix

1. **Verify the settled `Verification` opening gate.** Confirm the governing Node holds settled `Verification` and that the rejected Round's findings are repairable without weakening specs or Verification. If a spec or Verification gap blocks repair, stop immediately and return to Refinement without modifying product files or weakening specs or Verification.
   - Result: confirmed settled `Verification` and repairable findings, or an immediate stop returning to Refinement with zero product files modified.
2. **Enforce fresh Fixer identity and stage prior Round inputs.** Write the earlier Round's artifacts, sealed verdicts, and any Maintainer-authorized fix instructions to scratch files. Assemble the `fixer` launch prompt (`Work` Query) through `/product-graph context launch`, verifying the Fixer session is never the session that authored the rejected Round:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/author.py" dispatch fix <node> --repo <repo-root> --session-id <current-session> --prior-author-session <rejected-session> --earlier-artifacts-file <scratch-artifacts> --earlier-verdicts-file <scratch-verdicts>
   ```

   - Result: one isolated Fixer launch prompt under the `fixer` subagent carrying the earlier Round's artifacts and verdicts.
3. **Launch one fresh Fixer session with single-launch composition.** Start `product-graph:fixer` once with the assembled Fixer prompt alone so it repairs every finding in the rejected Round without touching unrelated work. Direct any composed artifact-kind skill (such as `/skill author`) to execute directly inside this already-launched Fixer session without spawning a nested `product-graph:author` or `product-graph:fixer` session.
   - Result: repaired artifacts on the target Node or step produced by one fresh Fixer session with zero nested launches.
4. **Commit the repair before Verification.** Commit the exact repair state with a scratch message file before handing back for an isolated Verifier Round.
   - Result: clean committed repair ready for fresh Verification.

## audit assertions

1. **Assemble the isolated Verifier launch prompt.** Assemble the `verifier` launch prompt (`audit` move, `Verification` Query) through `/product-graph context launch` with the target Node and committed subject SHA, never passing earlier verdicts, Fixer instructions, or launcher reasoning, and never running verification inline as an Author, Claim holder, or other Position holder:
   - **Inline Advisor verification rule (applies to `audit assertions`, `audit evidence`, `audit decision`, `audit close`, `review run`, and `review coherence`):** When the repository's root guide forbids subagents and routes Audits and Reviews directly to the Product's Advisor in its own session (holding no Claim and having authored no artifact in the Round), the Product's Advisor judges directly inline without launching a `product-graph_verifier` subagent and seals each verdict via `spx verification run` (or `verify.py ... --judgment-file`); Authors, Claim holders, and other Position holders remain forbidden from verifying inline.

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/verify.py" dispatch audit <node> --commit <sha> --repo <repo-root>
   ```

   - Result: an isolated Verifier launch prompt holding only the target, committed SHA, Role rules from `/product-graph context`, and verbatim `Verification` Query Context.
2. **Launch the Verifier session to judge `Audit` rows read-only and stage `--judgment-file`.** Start `product-graph:verifier` with the assembled prompt alone (or judge inline as the Product's Advisor under a no-subagents root guide per step 1). Inside the Verifier session, inspect every `Audit` row read-only, write your judgment JSON to `<scratch-dir>/judgment.json` holding `judgedAssertions` (covering every `Audit` assertion slug in scope), `findings` (each with non-empty `rule`, `location`, `message`, `observed`, and `expected`), and `verdict` (`rejected` when findings >= 1, `approved` when findings == 0), and seal through `python3 "${CLAUDE_SKILL_DIR}/../../scripts/verify.py" audit assertions <node> --repo <repo-root> --commit <sha> --judgment-file <scratch-dir>/judgment.json --scratch-dir <scratch-dir>` or direct-`spx` `spx verification run batch --manifest <file|stdin>` (skipping non-`Audit` rows, never modifying any file or executing tests/evals).
   - **Direct `spx` & native batch rule (applies to all `audit` and `review` moves):** Never write or run ad-hoc Python wrapper scripts, shell loops, or subprocess fan-out drivers around `spx` (including `ThreadPoolExecutor` or `multiprocessing`). For both single-run and multi-run direct-`spx` verification rounds, write one scratch JSON manifest (`{ "schemaVersion": 1, "defaults": { ... }, "runs": [ ... ] }`, each scope or finding item `{ "payload": { ... } }`) and invoke `spx verification run batch --manifest <file|stdin>` as the sole direct-`spx` sealing path (strictly sequential in-process execution with per-entry failure isolation, `isolate-per-entry`), returning every sealed run token and per-run diagnostic.
   - Result: refuses missing, malformed, incomplete, verdict-mismatched, or 0-`Audit`-row inputs (`missing_judgment`, `invalid_judgment`, `unread_assertion`, `verdict_mismatch`, `empty_audit_scope`) with 0 sealed runs; otherwise returns the sealed `spx verification run` (`approved` or `rejected`), its run token, and its rendered projection (or every sealed run token and per-run diagnostic from `spx verification run batch --manifest`) to the launcher.

## audit evidence

1. **Assemble the isolated Verifier launch prompt.** Assemble the `verifier` launch prompt (`audit` move, `Verification` Query) through `/product-graph context launch` for the target Implementation-Malleable Node and committed subject SHA:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/verify.py" dispatch audit <node> --commit <sha> --repo <repo-root>
   ```

   - Result: an isolated Verifier launch prompt for evidence inspection.
2. **Launch the Verifier session to judge linked `tests/` and `evals/` and stage `--judgment-file`.** Start `product-graph:verifier` with the assembled prompt alone (or judge inline as the Product's Advisor under a no-subagents root guide per `## audit assertions`). Inside the Verifier session, inspect linked tests and evals read-only, write your judgment JSON to `<scratch-dir>/judgment.json` holding `judgedPaths` (covering every linked evidence path in scope), `findings` (each with non-empty `rule`, `location`, `message`, `observed`, and `expected`), and `verdict` (`rejected` when findings >= 1, `approved` when findings == 0), and run `python3 "${CLAUDE_SKILL_DIR}/../../scripts/verify.py" audit evidence <node> --repo <repo-root> --commit <sha> --judgment-file <scratch-dir>/judgment.json --scratch-dir <scratch-dir>` (or single-path `spx verification run batch --manifest <file|stdin>` for 1-run or multi-run rounds; never ad-hoc Python wrappers or subprocess fan-out around `spx`) to refuse non-implementation Malleability and seal separate `test` and `eval` `spx verification run` verdicts.
   - Result: refuses ineligible Malleability, empty evidence scope, or missing, malformed, incomplete, or verdict-mismatched judgments (`malleability_ineligible`, `empty_evidence_scope`, `missing_judgment`, `invalid_judgment`, `unread_file`, `verdict_mismatch`) with 0 sealed runs; otherwise returns separate sealed `test` and `eval` run tokens and rendered projections.

## audit decision

1. **Assemble the isolated Verifier launch prompt.** Assemble the `verifier` launch prompt (`audit` move, `Verification` Query) through `/product-graph context launch` for the target PDR or ADR and committed subject SHA:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/verify.py" dispatch audit <record> --commit <sha> --repo <repo-root>
   ```

   - Result: an isolated Verifier launch prompt targeting the whole pinned Decision Record.
2. **Launch the Verifier session to judge the whole pinned Decision Record and stage `--judgment-file`.** Start `product-graph:verifier` with the assembled prompt alone (or judge inline as the Product's Advisor under a no-subagents root guide per `## audit assertions`). Inside the Verifier session, judge type-content fit, placement, authority, opening, voice, rule form, and ancestor consistency across the whole pinned record without exempting unchanged lines, write your judgment JSON to `<scratch-dir>/judgment.json` holding `judgedPaths` (including the pinned Decision Record path), `findings` (each with non-empty `rule`, `location`, `message`, `observed`, and `expected`), and `verdict` (`rejected` when findings >= 1, `approved` when findings == 0), and run `python3 "${CLAUDE_SKILL_DIR}/../../scripts/verify.py" audit decision <record> --repo <repo-root> --commit <sha> --judgment-file <scratch-dir>/judgment.json --scratch-dir <scratch-dir>` (or single-path `spx verification run batch --manifest <file|stdin>` for 1-run or multi-run rounds; never ad-hoc Python wrappers or subprocess fan-out around `spx`) to seal the run.
   - Result: refuses missing, malformed, unread-record, or verdict-mismatched judgments (`missing_judgment`, `invalid_judgment`, `unread_file`, `verdict_mismatch`) with 0 sealed runs; otherwise returns the sealed `spx verification run` token (`approved` or `rejected`) and rendered projection to the launcher.

## audit close

1. **Assemble the isolated Verifier launch prompt.** Assemble the `verifier` launch prompt (`close` move, `Close` Query) through `/product-graph context launch` for the target Change and merge commit SHA:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/verify.py" dispatch close <change> --commit <merge-sha> --repo <repo-root>
   ```

   - Result: an isolated Verifier launch prompt carrying verbatim `Close` Query Context and no earlier verdicts.
2. **Launch the Verifier session to read every declared file at close.** Start `product-graph:verifier` with the assembled prompt alone (or judge inline as the Product's Advisor under a no-subagents root guide per `## audit assertions`). Inside the Verifier session, run `python3 "${CLAUDE_SKILL_DIR}/../../scripts/verify.py" audit close --repo <repo-root> --change <N> --base <base-sha> --audited-sha <audited-sha> --commit <merge-sha> --scratch-dir <scratch-dir>` (read-only) to verify `refs/changes/<N>/audited/<k>` and `change/<N>` against logged `<audited-sha>`, record 1 root scope unit and 1 child scope unit per declared file reading every declared file from `<merge-sha>`, append any `binding_sha_mismatch`, `decision_record_modified`, or `declared_file_modified` finding via payload file incrementally, and seal the `spx verification run`.
   - Result: sealed close Audit `spx verification run` token (`approved` or `rejected`) and rendered projection returned to the launcher.

## review run

1. **Assemble the isolated Verifier launch prompt.** Assemble the `verifier` launch prompt (`review` move, `Review` Query) through `/product-graph context launch` for the committed `<base>..<head>` scope:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/verify.py" dispatch review <base>..<head> --commit <head-sha> --repo <repo-root>
   ```

   - Result: an isolated Verifier launch prompt carrying verbatim `Review` Query Context and no earlier verdicts.
2. **Launch the Verifier session to judge every changed file and stage `--judgment-file`.** Start `product-graph:verifier` with the assembled prompt alone (or judge inline as the Product's Advisor under a no-subagents root guide per `## audit assertions`). Inside the Verifier session, read every changed file in `<base>..<head>`, judge specs against Malleability and structural quality, and write your own judgment JSON to `<scratch-dir>/judgment.json` holding `judgedFiles` (covering every changed file), `findings` (each with valid disposition `BLOCKING`, `DEBT`, `FILED`, or `STALE`, non-empty `summary` and `body`, optional anchor `path`/`line`/`side`/`diffHunk`, plus `issuesEntry` and `baseRefEvidence` for `FILED`), and `verdict` (`rejected` when blocking findings >= 1, `approved` when blocking findings == 0). Seal through `verify.py review run` or single-path `spx verification run batch --manifest <file|stdin>` for 1-run and multi-run rounds (never ad-hoc Python wrappers or subprocess fan-out around `spx`):

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/verify.py" review run <base>..<head> --repo <repo-root> --fetched-base <origin-base> --judgment-file <scratch-dir>/judgment.json --scratch-dir <scratch-dir>
   ```

   - Result: refuses behind-base scopes (`stale-base`) and missing, malformed, incomplete, or verdict-mismatched judgment payloads (`missing_judgment`, `invalid_judgment`, `unread_file`, `verdict_mismatch`) with 0 sealed runs; otherwise records each changed file's scope unit and every Verifier finding incrementally via file payloads before `finish` (filing `FILED` standing defects without blocking) and seals one `review` run returning its run token and rendered projection.

## review coherence

1. **Assemble the isolated Verifier launch prompt.** Assemble the `verifier` launch prompt (`review` move, `Review` Query) through `/product-graph context launch` for the committed `<base>..<head>` scope:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/verify.py" dispatch review <base>..<head> --commit <head-sha> --repo <repo-root>
   ```

   - Result: an isolated Verifier launch prompt for changeset coherence analysis.
2. **Launch the Verifier session to judge coherence and split order.** Start `product-graph:verifier` with the assembled prompt alone (or judge inline as the Product's Advisor under a no-subagents root guide per `## audit assertions`). Inside the Verifier session, run `python3 "${CLAUDE_SKILL_DIR}/../../scripts/verify.py" review coherence <base>..<head> --repo <repo-root> --generators-file <scratch-generators>` to attribute generated outputs only from declared build relationships and emit `APPROVED`, `REJECTED` with a dependency-ordered split sequence, or `UNKNOWN` when attribution or evidence is missing.
   - Result: coherence verdict (`APPROVED`, `REJECTED`, or `UNKNOWN`) with cluster or split sequence details.

## apply cut

1. **Verify the audited binding and cut Application branch `apply/<N>`.** Confirm `refs/changes/<N>/audited/<k>` and `change/<N>` both match the Transition's logged `audited` SHA, then cut and check out `apply/<N>` from that verified audited head (never committing Application work on `change/<N>`):

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/apply.py" cut --repo <repo-root> --change <N> --base <base-sha> --audited-sha <audited-sha>
   ```

   - Result: checkout positioned on `apply/<N>` at `<audited-sha>` with affected Nodes reported in tree order, or a refusal on binding mismatch (`binding_sha_mismatch`).

## apply check

1. **Load Applier rules and Application Context.** Run `/product-graph context role applier apply` (or `/product-graph context launch applier <change> --claim <holder>`) so the session receives its Role rules and verbatim `Application` Query Context from `/product-graph context`.
   - Result: Applier Role rules and verbatim `Application` Query Context loaded without reading external documents.
2. **Run the five-failure rebase check on `apply/<N>` against the default branch.** Write the Change check JSON (`change_id`, `change_number`, `base_commit`, `audited_sha`, and optional `open_blockers`) to a scratch file and execute:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/apply.py" check --repo <repo-root> --record-file <scratch-record-json> --default-branch <default-branch>
   ```

   - Result: returns `waiting_on_blockers` (keeping Maturity `Applicable`), `failed` (directing `apply preserve` and lowering to `Sliced` on any of the five failures: audited binding mismatch, rebase conflict, Malleability drift, index collision, or unready infrastructure), or `passed` with the rebased `apply/<N>` head.

## apply preserve

1. **Preserve `apply/<N>` under an immutable kept-apply ref without force-push.** Before lowering to `Sliced` or retargeting Application work, run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/apply.py" preserve --repo <repo-root> --change <N> [--remote origin]
   ```

   - Result: `apply/<N>` preserved at `refs/changes/<N>/kept-apply/<k>` with zero force-push and the exact preserved ref and SHA reported.

## apply round

1. **Stage affected Node order and Round inputs.** Write the ordered affected Nodes and completed paths to a scratch file; for a `fixer` Round, write earlier Round artifacts and sealed verdicts to scratch files (never pass earlier verdicts, Fixer instructions, or launcher reasoning to a `verifier` Round).
   - Result: validated scratch payload files honoring tree order and Verifier isolation.
2. **Assemble and launch the Round through `/product-graph context launch`.** Execute:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/apply.py" round <node> --repo <repo-root> --subsections-file <scratch-subsections-json> --round <n> --round-cap <cap> --role <author|fixer|verifier> --move <move>
   ```

   Pass `--commit <sha>` for `verifier` and `--earlier-artifacts-file <file> --earlier-verdicts-file <file>` for `fixer`. When `status` is `launched`, start the returned Role subagent with the printed launch prompt alone; when `status` is `cap_reached`, write a Handoff naming `apply/<N>` and release the Change.
   - Result: an isolated Author, Fixer, or Verifier Round launched exclusively through `/product-graph context launch`, or a clean release on Round cap.

## apply repair

1. **Stage the finding payload and verify Mechanical Repair boundary.** Write the finding JSON (`path`, `kind`, `old_text`, `new_text`, `summary`, `validate_command`, and `invalidated_checks`) to a scratch file and run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/apply.py" repair --repo <repo-root> --finding-file <scratch-finding-json> --scratch-dir <scratch-dir>
   ```

   - Result: refuses any Decision Record edit or non-mechanical behavioral change without modifying files; for bounded mechanical fixes (path, link, typo, stated wording, or renamed identifier), applies the edit on `apply/<N>`, commits via a scratch message file, and reruns Validate and every invalidated check.

## apply handoff

1. **Stage an operational Handoff naming `apply/<N>` before release or session end.** Write the operational Handoff JSON (`change_id`, `branch` naming `apply/<N>` and never `change/<N>`, `head`, `completed_subsections`, `next_subsection`, `blockers`, `hazards`, `maturity`, `harness`, `session_id`, `location`, and optional `position`, with zero words of the Operator) to a scratch file and run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/apply.py" handoff --handoff-file <scratch-handoff-json> --scratch-dir <scratch-dir>
   ```

   - Result: validated operational Handoff naming `apply/<N>` and release Transition YAML staged in scratch files ready for publication to the Change Store (refusing any Handoff naming `change/<N>`).
2. **Verify Applied close conditions including the declared-files gate before closing.** Write the close JSON (`change_id`, `declarations_mode` as `changeset` or `none`, close Audit verdict, finding count, run token, optional `merge_commit`, and `declared_files_gate` bindings for Changeset Leaves) to a scratch file and run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/apply.py" close --repo <repo-root> --close-file <scratch-close-json> --scratch-dir <scratch-dir> --default-branch <default-branch>
   ```

   - Result: refuses close unless the close Audit is `approved` with zero findings, merge-commit ancestry matches `declarations_mode`, and the declared-files gate passes against `refs/changes/<N>/audited/<k>` and `change/<N>`; otherwise stages the Applied Transition YAML in a scratch file.

## apply commit

1. **Stage explicit paths on `apply/<N>` and commit via scratch message file.** Write the JSON array of explicit paths for one concern and the Conventional Commits message (containing no agent, model, or attribution marker) to scratch files and run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/apply.py" commit --repo <repo-root> --paths-file <scratch-paths-json> --message-file <scratch-message-txt> --verification-state <state> --scratch-dir <scratch-dir>
   ```

   - Result: refuses commits on truth branch `change/<N>`, stages only the named paths on `apply/<N>`, commits via `git commit -F` without `--no-verify`, and prints the commit SHA, staged paths, and recorded verification state.

## apply sync

1. **Fetch and synchronize according to the repository's Product Part.** Run the sync script pointing to the repository root (and `CLAUDE.md` or an explicit policy file when overriding):

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/apply.py" sync --repo <repo-root> --product-part-file "CLAUDE.md"
   ```

   - Result: brings a behind-base attached branch current by rebase or merge commit per the Product Part (or fast-forwards a clean detached HEAD via `git switch --detach`) without ever running `git reset` or `git stash`, reporting `already_current`, `rebased`, `merged`, `conflict`, `dirty_tree`, or `git_failure` with a preservation proof.

## apply pr

1. **Verify `VERIFICATION_READINESS`, push explicitly, open ready PR, and watch checks.** Write the pull request body to a scratch file and run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/apply.py" pr --repo <repo-root> --branch <branch> --title "<single-line-title>" --body-file <scratch-body-md> --pr-target <owner/repo> --push-target <owner/repo> --scratch-dir <scratch-dir> --verification-ready --write-permission --product-part-file "CLAUDE.md"
   ```

   - Result: verifies `VERIFICATION_READINESS` and matching write target, pushes with explicit `HEAD:refs/heads/<branch>`, opens the pull request ready via `--body-file`, and watches required checks through one foreground `gh pr checks --watch` invocation.

## apply merge

1. **Enforce all four readiness gates and the declared-files merge gate in order.** Write the merge gate JSON (`pr_ref`, `pr_target`, `head_sha`, `least_malleability`, `verification_readiness`, `merge_readiness` including `declared_files_gate` holding `change_number`, `base_commit`, `audited_sha`, and any recorded `mechanical_repairs`, plus any `unrelated_defects` to file in `ISSUES.md`) to a scratch file and run:

   ```bash
   python3 "${CLAUDE_SKILL_DIR}/../../scripts/apply.py" merge --repo <repo-root> --merge-file <scratch-merge-json> --scratch-dir <scratch-dir> --product-part-file "CLAUDE.md"
   ```

   - Result: passes `VERIFICATION_READINESS`, `MERGE_READINESS` (including required checks, Malleability-composed Review or Override, mutation-point head guard, and the declared-files merge gate verifying `refs/changes/<N>/audited/<k>` and `change/<N>` match logged `audited_sha` and every declared file in `Base..A1` holds nothing beyond slug links and recorded Mechanical Repairs with zero Decision Record edits), `DEPLOYMENT_READINESS`, and `RELEASE_READINESS` in order using `CLAUDE.md`'s Product Part.
