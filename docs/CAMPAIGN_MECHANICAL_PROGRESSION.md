# Campaign mechanical progression

Difficulty estimates reflect design review and test builds. Fresh-player difficulty and enjoyment remain for owner review.

| Order | Classification and difficulty | Preparation and new decision | Trusted enforcement and repetition check |
| --- | --- | --- | --- |
| 01 First Shift | Introduction · low | Configure relative priorities and read which worker finishes first. | Native timing and scheduling observations constrain the fixed workload. Subsequent construction jobs let the player choose architecture. |
| 02 Critical Section | Introduction · low–medium | Use First Shift’s priority model to reason about a worker waiting on a lock held by another. | The supplied scenario checks native ownership, ordering and inheritance. Progress depends on the holder releasing the resource. |
| 03 Special Delivery | Introduction · low–medium | Transfer temporary priority elevation to a separately scheduled client and server. Learn synchronous request and reply. | The fixed workload verifies native client and server behavior during a request. It introduces transport alongside scheduling. |
| 04 Batch Ledger | Introduction · low | Move from tuning to building operations, retaining local values and publishing a result. | The correct total must follow both native range calculations, including a zero range. A single thread is valid. |
| 05 Shared Actuator | Synthesis · medium | Combine Batch Ledger’s functional data flow with protected storage or synchronous delivery. Choose where independent contributions meet. | The original contract accepts protected updates or acknowledged IPC. Silo Snapshot later audits the origin of the total itself. |
| 06 Telemetry Router | Escalation · medium | Route several independent sensor values through receiving service work. | Separate source reports and observed native receipt and reply are required before publication. One service suffices. |
| 07 Signal Marshalling | Introduction · low | Treat publication order as part of a customer protocol. A header and release bracket two freely ordered reports. | The grouped output rule enforces the required sequence only. The numbers already work in the starter, permitting a small correction. |
| 08 Meter Exchange | Escalation · low–medium | Reuse Batch Ledger’s local values across related results while fitting the installed card. | An eleven-operation limit constrains four correct outputs. Formula choice and publication order are open. |
| 09 Cold Start | Escalation · medium | Carry Signal Marshalling’s publication guarantees across separately scheduled controllers. | Three operations per thread and the load/publish vocabulary force separate responsibilities. Serial startup chains are legitimate. |
| 10 Silo Snapshot | Synthesis · medium | Combine Shared Actuator’s deposits with Cold Start’s coordinated completion. Reconcile what was committed. | Each source makes a protected deposit that must feed the inventory. IPC is unavailable and multiple slots remain valid. |
| 11 Twin Dispatch | Escalation · medium | Carry two logical reports over native IPC and decide how to keep traffic identifiable when values coincide. | Each aggregate must use receipts attributable to its own sources. Multiple channels or sufficiently separated use of one channel qualify. |
| 12 Relay Station | Escalation · medium–high | Apply Twin Dispatch’s logical message groups in series. One group provides data to the next. | Two route objectives make an intermediate report into a later source. A larger fan-in alone cannot establish that chain. |
| 13 Inspection Latch | Synthesis · medium–high | Reverse Silo’s fan-in. One sealed input feeds separate reviewers with their own readings and published responsibilities. | The inspector’s deposit feeds both independent books through protected loads. Fresh calculations or ignored loads miss the required handoff. |
| 14 Harbor Exchange | Synthesis · high | Combine ordered release, acknowledged traffic and storage reconciliation. | Gate receipts establish a berth tally. Protected deposits supply the final total. The manifest precedes source reports. The order keeps channel and storage topology open. |

The first six orders and both field branches keep their prerequisites. Signal Marshalling opens Meter Exchange, Twin Dispatch and Relay Station on one branch and Cold Start, Silo Snapshot and Inspection Latch on the other. Both lead to Harbor Exchange.

Inclusive ranges and named outputs recur. Field orders distinguish themselves by how data must move, be retained, or be released. Scheduling and priority inheritance remain essential during commissioning. Construction still exposes priority controls, with room to revisit those tradeoffs in a future evidence-backed contract.
