# KERNEL PANIC campaign structure

## Unified campaign

The Axiom Systems workstation presents a fourteen-order campaign. It starts with the six original commissioning and qualification assignments. The contracts keep their stable identifiers and native execution boundaries.

| Order | Section | Assignment | Stable ID | Native boundary |
|---:|---|---|---|---|
| 01 | Engineer commissioning | First Shift | `assignment_01_first_shift` | v1 native scheduling workers |
| 02 | Engineer commissioning | Critical Section | `assignment_02_critical_section` | v1 pthread mutex inversion experiment |
| 03 | Engineer commissioning | Special Delivery | `assignment_03_special_delivery` | v1 separate-process QNX synchronous IPC |
| 04 | Customer work orders | Batch Ledger | `batch_ledger` | v2 composed pthread system plan |
| 05 | Customer work orders | Shared Actuator | `shared_actuator` | v2 composed pthread system plan |
| 06 | Customer work orders | Telemetry Router | `telemetry_router` | v2 composed pthread system plan |
| 07–14 | Field contracts | Signal Marshalling through Harbor Exchange | See field contract design | Same v2 composed pthread system plan |

The v1 assignments unlock in their existing order and retain their progress identifiers. Work order 04 becomes available after all three commissioning assignments have native certification. Work orders 05 and 06 then unlock sequentially from complete native certification for the preceding customer order. The engineering qualification opens a first field contract, then two branches with a common finale. Each order requires certification on every trusted case. [Mechanical progression](CAMPAIGN_MECHANICAL_PROGRESSION.md)

The campaign API merges display metadata only. V1 solutions, progress and the recording index live under `.local/game/`; recorded v1 results live under `artifacts/games/`. V2 plans, progress, latest results and layouts live under `.local/game_v2/`. The v2 executor is still one native process containing pthread workers; the v1 Special Delivery remains a separate-process example. Existing IDs and schemas are not rewritten to create a fictional common engine.

## Assignment progression and design intent

### Engineer commissioning

The first three exercises introduce native scheduling, resource contention, and separate-process synchronous messages through deliberately constrained fixed workloads. They establish the language of worker identity, base/effective priority, message request/reply, event evidence, and certification before the open-ended construction editor appears. First Shift no longer offers a named strategy or CPU-work budget controls: it is explicitly an observed scheduling-order exercise.

### Customer work orders

- **Batch Ledger** asks for exact totals from two locked, nonadjacent range inputs and requires native calculation evidence for both inputs before publication. The customer checks both inputs in every case, including when an input sums to zero.
- **Shared Actuator** has two independent command contributions, exact per-command output records, and one aggregate position. The behavioral contract accepts either native mutex-protected updates that match the source outputs or a synchronous request/receipt/reply/completion path for both sources.
- **Telemetry Router** requires all three distinct sensor totals and the aggregate. Each source value must traverse a QNX message endpoint to a receiving service that replies.

No reference solution is selectable from the workstation. Starter designs are intentionally inadequate, but incomplete drafts remain editable. A simple architecture is valid when it meets the locked contract; evaluator weaknesses are corrected in trusted objectives rather than punished through invented component-count restrictions.

## Personal records

Optimization metrics are independent, per-assignment personal bests: worker count, endpoint count, mutex count, static operation count, observed completed operation count, observed completed IPC transactions, and observed functional-output latency. Static operation counts are not CPU instruction counts. The latency spans native application markers on the monotonic clock and is not a hard-real-time guarantee. Each metric retains its own certified solution and design hash; no composite score or online leaderboard is used.

Only a complete successful certification with every trial reporting `PASS`, verified QNX 8.0 identity, complete native event evidence, and verified cleanup may update a metric. A single `Run`, a host evaluator fixture, a replay, a canceled attempt, or any failed/inconclusive/infrastructure-error trial cannot replace an existing best. Reopening a record loads the player's declarative plan as a draft and still requires fresh validation and native certification.

Historical completion continues to grant campaign access after a contract revision. The register marks earlier certificates for recertification. Passing every current case creates a separate certificate and can establish current personal records. Existing drafts and layouts remain editable. [Current mechanical progression](CAMPAIGN_MECHANICAL_PROGRESSION.md)
