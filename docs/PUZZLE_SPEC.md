# Puzzle and player-solution specification, version 1

Commissioning puzzles live in `config/puzzles/` and validate against `config/puzzle.schema.json` plus the stricter checks in `scripts/game.py`. Their player solutions use `config/solution.schema.json` and contain no briefing, workload workers, locked fields, evaluation cases, or objectives. The customer work orders live separately in `config/puzzles_v2/` and use the contracts in `docs/SYSTEM_PLAN_SPEC.md`. V1 and v2 progress/draft stores remain separate under ignored `.local/game/` and `.local/game_v2/`.

## Puzzle definition

Each puzzle is an object with exactly these top-level keys:

| Field | Meaning |
|---|---|
| `schema_version` | Integer `1`; future incompatible contracts use a new version. |
| `puzzle_id`, `campaign_order` | Stable ID and unique ascending campaign position. |
| `title`, `briefing`, `educational_context` | Assignment presentation and engineering context. |
| `initial_system_configuration` | Workload template accepted by the existing version-1 workload validator, without player-editable objectives. |
| `editable_parameters` | Explicit solution parameter catalog. |
| `locked_parameters` | JSON-path/value/reason declarations held constant by the host. |
| `engineering_constraints` | Configuration-only checks; never treated as evidence of native behavior. |
| `mandatory_objectives` | Immutable objectives evaluated from native event/output evidence. |
| `optional_optimization_objectives` | Metric reports that do not gate completion. |
| `evaluation_cases` | One to four workload conditions executed using the same solution. Overrides can change only bounded CPU-work units. |
| `tutorial_text`, `technical_explanation` | Hint and post-evaluation interpretation. |

Editable parameter records have exactly `id`, `path`, `type`, `initial`, `minimum`, `maximum`, `values`, and `description`. `type` is `integer`, `boolean`, or `enum`. Integer bounds are checked against the native workload safety envelope; booleans are actual JSON booleans, not integers. A `path: null` parameter is not currently used by the commissioning assignments: First Shift exposes only priorities, while its worker policies and CPU work are locked. Other editable paths remain restricted to supported worker priority, scheduling policy, bounded work units, and declared native options. A player cannot create an allowed path by naming it in a solution.

Locked values are checked against the trusted initial template during puzzle loading. Every solution update is applied only by matching an editable parameter ID. Objective lists and evaluation cases are not read from player data. Unknown keys, duplicate JSON object keys, unsafe values, IDs outside the supported character/length range, invalid relationships, and attempts to name locked fields are rejected before deployment.

## Player solution

```json
{
  "schema_version": 1,
  "puzzle_id": "assignment_01_first_shift",
  "changes": {
    "safety_priority": 50,
    "production_priority": 30,
    "quality_priority": 20
  }
}
```

`changes` may omit parameters; omitted values use the puzzle's initial configuration. Keys are editable parameter IDs, never paths. The evaluator assigns a stable content-derived solution ID, applies the allowed edits to a deep copy of the trusted template, applies a trusted evaluation-case CPU-work override, adds the puzzle-owned native objectives, and validates the final workload with the existing Phase 1 validator.

## Constraints and objectives

Version 1 engineering constraint types are:

- `parameter_range`: an editable numeric value remains between the puzzle-defined bounds.
- `same_value`: the listed editable parameters equal one required value; optional `when` activates a strategy-specific constraint.
- `ordered_values`: the listed editable parameters or trusted `@workers.<id>.<field>` paths are strictly increasing.

Version 1 behavioral objective types include `required_event`, `observed_priority`, `observed_priority_at_least`, `event_order`, `completion_order`, `all_workers_completed`, `no_unexpected_errors`, `maximum_worker_count`, `maximum_duration_ms`, and `ipc_reply_valid`. The latter also requires captured native client output matching the configured request and the native server's reply rule. Host objective fixtures test evaluator logic only and are never native execution evidence.

All mandatory objectives must pass in every trial of every evaluation case for an assignment completion. Any complete failed trial makes that solution attempt `FAIL`; missing evidence is `INCONCLUSIVE`; target/build/deploy/cleanup errors are `INFRASTRUCTURE_ERROR`. The last two statuses never mark an engineering solution as failed and never revoke existing completion.

## Unified campaign display

The workstation displays v1 assignment orders 01–03 as Engineer Commissioning and the separate v2 assignments 04–06 as Customer Work Orders. Stable IDs and data schemas remain unchanged; the display order does not merge the execution engines. Work order 04 requires all commissioning certifications; orders 05 and 06 require sequential v2 certification. Final Inspection is a deferred stretch assignment.

## Native boundary and limits

The workload template remains governed by `config/workload.schema.json` and `scripts/workload.py`: three workers, safe priorities, fixed supported operations, bounded CPU loops, and the existing QNX experiment-specific layouts. The puzzle layer cannot expand these limits. Evaluation-case overrides can alter only CPU work in an existing operation, within the same engine bounds. The VM clock and host scheduler are noisy; event ordering, target identity, and successful native completion are campaign evidence, whereas timing distributions are exploratory metrics.