# Skill audit rubric

Judge the committed skill bundle against every rule below. Record one blocking finding per breached rule slug naming the exact file path, line or section, observed state, and expected state.

## Skill form

- `open-format`: The skill directory obeys the Agent Skills open specification: one `SKILL.md` with lowercase-alphanumeric-hyphen `name` and `description` in front matter, and optional `scripts/`, `references/`, and `assets/` directories.
- `no-extra-files`: The skill directory holds no `README.md` or other extra file outside `SKILL.md`, `scripts/`, `references/`, and `assets/`.
- `body-under-500-lines`: The `SKILL.md` body stays under 500 lines, moving longer detail into on-demand files under `references/`.
- `references-one-level`: Every reference file loaded from `SKILL.md` sits at most one level deep from `SKILL.md`, with no chained reference indirection.
- `one-command-table`: `SKILL.md` lists each command with its verb and its one-line result in one Markdown table.
- `command-section`: Each command listed in the command table has one section in `SKILL.md` stating its steps and the result each step yields.
- `bundled-named`: Every file under the skill's directory is named by its path in `SKILL.md` or in a file that `SKILL.md` names.

## Skill writing

- `description-trigger`: The `description` in `SKILL.md` front matter is written in third person, states what the skill acts on and when to invoke it, and names the trigger keywords that activate it.
- `no-trigger-overlap`: Two skills shipped by the Product never claim the same trigger keywords or overlapping activation scope in their descriptions.
- `body-concise-timeless`: The `SKILL.md` body states only what the model does not already know, uses consistent terms, holds no time-sensitive or dated text (including negative migration narration or forbidden-methodology-path bans that narrate retired layouts or legacy paths — including naming a methodology path to forbid reading it — instead of stating what the skill invokes positively), and specifies stricter low-freedom steps where a mistake is costly.
- `script-output-readable`: Every bundled script the skill invokes solves fragile deterministic steps directly and emits concise, agent-readable output.

## Plugin source format

- `one-source-format`: Every skill, agent definition, hook, shared fragment, and manifest stands under `src/plugins/` in the source layout, uses only admitted source front matter keys, and names any target-divergent tool, field, file, or variable only through its registry token, a per-target conditional, or a listed guard exemption.

## Skill and command naming

- `one-skill`: Each plugin ships one skill named as its plugin by what it acts on.
- `verb-commands`: Each move is a command of that skill named by its verb, and a group of moves is a verb whose commands name each move.
- `no-role-type`: Neither a skill name nor a command name pairs a role with a type; the role is the command.

## Plugin catalog and scope

- `no-position-skills`: No plugin holds, oversees, or controls a Position, drives a session host, or reads or writes a mail store.
- `thin`: A skill holds no rule owned by a domain or capability; it names the move and composes `/product-graph context`.
- `author-root`: An authoring command directs writes only under the source root `src/plugins/`.

## Hook safety

- `non-blocking-events`: No hook registers on an event whose result can deny, block, or defer an action.
- `empty-floor`: Every registered hook yields a valid empty result when its command fails or an optional external command is absent.

## Methodology carriage and Role launch

- `one-context-skill`: Every skill and Role agent receives its Role rules and Context positively from `/product-graph context` — loading Role Context through `/product-graph context role` for Role or Position execution moves, or `/product-graph context launch` when launching a Role session — and holds no rule of a Role; reject any Role- or Position-operating skill that omits positive Role Context loading through `/product-graph context role` (or `/product-graph context launch` for session-launching moves).
- `no-methodology-read`: No skill or agent definition tells a session to read an external methodology file or Role Part, or to invoke a skill that loads context by search or judgment.
- `no-chapter-shipped`: No skill, agent definition, or context layer names a methodology chapter, path, version, or commit — including naming a methodology path inside a negative prohibition or forbidden-methodology-path ban forbidding the session from reading it.
- `context-by-query`: Every Context handed to a session is the verbatim output of a named Query.
- `launch-on-step`: A skill starts a Role session only at an explicit step through `/product-graph context launch`, passing no launcher reasoning, Fixer instructions, or prior verdicts to a Verifier.

## Shipped scripts

Apply when the skill bundles scripts under `scripts/`:

- `standalone`: Every script imports only the Python standard library and modules of its own plugin, and names no path into another plugin or the plugin cache.
- `runner-parameter`: Every function that runs an external command takes its runner as a parameter typed by a Protocol, with one default runner per plugin calling `subprocess.run` with an argument list and never `shell=True`.
- `python-floor`: The linter and type checker configuration that governs shipped scripts targets the older of the two most recent Python feature releases.
- `bounded-reads`: No script reads a paginated GitHub listing without a page bound written in its source, or drops the partial marker when a read reaches that bound.
- `payload-files`: No skill or shipped script passes multi-line text, code spans, quotes, shell metacharacters, or JSON to an external command inline, through a heredoc, or through a pipe; payloads are written to files in the harness scratch directory and passed by path.

## Skill verification

- `live-agent-probe`: Only a live agent session built locally from the skill's own worktree through pinned `plugin-build` — with no other worktree and no published marketplace or repository taking part — verifies a skill of the skill kind; the live run executes at least three scenarios in disposable agent homes, checks that each `spx` call the skill makes does what the skill calls it for on the `spx` version the repository pins beyond the command existing, and retains the session transcripts as the Probe's artifact.
- `baseline-before-write`: Before every new skill and every skill edit, at least three scenarios run live without the skill or the edit to record the failure, then run live again with the skill or the edit, with both baseline and post-change session transcripts retained.
- `no-unjustified-skill`: A skill or skill edit whose live baseline across those scenarios shows no failure is never written.
- `no-fixture-only-skill-check`: The repository never holds a skill test that does not run the skill in a live agent session, except a syntax or form check; deterministic compliance tests of bundled Python scripts verify those scripts, remain alongside syntax, form, and hook checks, and never count as skill verification.

## Verdict rules

- Reject a `SKILL.md` that names a methodology chapter, path, version, or commit (including naming a methodology path inside a forbidden-methodology-path ban) under `no-chapter-shipped`.
- Reject a `SKILL.md` that carries negative migration narration or a forbidden-methodology-path ban (time-sensitive or dated narration of retired layouts or legacy paths instead of stating what the skill invokes positively) under `body-concise-timeless` (and also under `no-chapter-shipped` when it names a methodology path).
- Reject a Role- or Position-operating `SKILL.md` that omits positive Role Context loading through `/product-graph context role` (or `/product-graph context launch` for session-launching moves) under `one-context-skill`.
- Reject a `SKILL.md` that lacks a command table under `one-command-table`.
- Reject a skill accompanied by a fixture-only skill test under `no-fixture-only-skill-check`.
- Reject any other breached rule above with one blocking finding per breached rule slug.
- Approve a compliant `SKILL.md` and skill bundle with `approved` and zero findings.
