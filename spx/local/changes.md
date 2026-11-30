# Changes

Loaded by `/manage-change`, `/author-change`, `/audit-change`, `/apply-change`, and `/report-changes` when present. It names where this repository's Changes and Handoffs live. Values only; the workflow is the skill's.

## Change store

- Repository: `outcomeeng/changes`
- Product: `plugins`
- Fields: the `outcomeeng` organization issue fields `Product` (methodology | spx | plugins), `Maturity` (Proposed | Framed | Sliced | Applicable), `Lifecycle` (Available | Submitted | Applied | Abandoned), the text issue field `Predecessors`, the text issue field `Base`, and the number issue field `Parent`; no project field holds a Change field
- Priority: the `outcomeeng` single-select issue field `Priority`, whose order from first to last is Critical, Urgent, Normal, Deferred; a Change with no value stands with Deferred

The store keeps one issue per Change, issues only. The Product value is the `Product` field value of every Change this repository picks up or hands off.
