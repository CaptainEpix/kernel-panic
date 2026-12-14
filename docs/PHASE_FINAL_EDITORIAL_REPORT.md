# Final editorial review

This pass edits the judge build (commit `7c873ab`). Review captures referenced below as `review/…` ship in the private `KERNEL_PANIC_FINAL_EDITORIAL_REVIEW_HANDOFF.zip`, not in this repository.

## Problems found

- **The first briefing buried its own requirement.** First Shift described the controller, then the "submitted initial priority map", before saying what had to finish first. Other briefs had the same habit: setup first, the actual request last.
- **The fourteen Work Orders shared one voice.** Most opened with "The customer…" or "The replacement must…", and several repeated their requirement list in prose.
- **Qualifications crowded the copy.** Disclaimers such as "application events do not constitute a complete scheduler trace" appeared in briefs, tooltips, empty states and the graph caption, often several times on one screen.
- **Labels mixed three conventions.** All-caps machine strings (`IDLE / NO NATIVE JOB`, `SAVE REJECTED / …`, `RUN / ONE NATIVE CASE`), title case and sentence case appeared side by side. Equivalent things had different names: solution, draft, saved design; work order, Work Order, assignment; Event Recorder, Event recorder.
- **Failure feedback was generic where the evaluator knew more.** A construction output failure named the output and the published value but never the expected value. Commissioning diagnostics repeated failed-objective text a second time under "Configuration checks".
- **Non-verdict states sounded like engineering failures.** Status text such as `NATIVE STATUS UNAVAILABLE` and `Native infrastructure failure · No engineering verdict` led with machinery, not with what happened to the player's run.
- **Encoding.** `docs/FRONTEND_CONTRACT.md` had damaged ellipses and en dashes. `docs/DEPENDENCIES_AND_LICENSING.md` had a `Â·` separator in the committed public source.

## Writing decisions

- **Voice.** Axiom engineers write briefly and assume the reader is capable. Customers speak about their own problem: Northline's packaging line, Boreal's restart panel, Port Halcyon's watch. Requirements stay in the trusted requirement list. Briefs carry context only and add no implied requirements.
- **Order of information.** Each brief says what is wrong and what the customer needs. The Requirements column says what is checked. Engineering notes hold optional background.
- **Tutorial steps lead with the action.** "Select Safety Check. Each worker here is a thread…" replaces a definition followed by "Select Safety Check in the schematic." Location hints remain only where the highlight alone is ambiguous.
- **Caveats stated once, where they apply.** The graph caption states that bars span recorded application events and can include waiting. The Field handbook explains why gaps do not identify CPU residency. Briefs no longer repeat either.
- **Machine-voice all caps survive only as instrument chrome.** Panel headings, status rails and the target status keep the established industrial identity. Buttons, toasts, badges and messages use sentence case.

## Representative changes

| Where | Before | After |
| --- | --- | --- |
| First Shift brief | Northline Foods has one processor for its new packaging controller. … The submitted initial priority map is the plant's current unsatisfactory configuration. | The packaging line can wait. The safety check can’t. At shift start, Safety Check, Production Update, and Quality Log all become ready on one processor. Northline needs the safety check to finish first. |
| Welcome | Your job is to adjust and test designs on a real QNX machine. Commissioning gives you a safe place to learn… | Tune existing designs on a real QNX target. Once you’ve learned the workstation, you’ll build controllers of your own. **First job** Get Northline’s safety check to finish first. |
| Lesson 2 | The inspector shows the selected worker’s settings. Leave them as they are for now. Press Run Case to send one test to the QNX machine. | Choose Run case with the current settings. You’ll see what the original design does on QNX. |
| Mutex inheritance note | With mutex priority inheritance enabled, QNX can temporarily raise the owner’s effective priority while the urgent worker waits… | An inheriting mutex lets QNX temporarily raise the lock owner’s effective priority. Controller still waits for the lock to be released. |
| Output failure (illustrative values) | Publish one correct value for each required output. Check ledger total (published 41). | `ledger_total: Expected one value of 57. Published 41.` |
| Run status | `RUN / ONE NATIVE CASE` · `START REJECTED / NO NATIVE PROCESS` | Running one case · Run could not start |
| Infrastructure result | Native infrastructure failure · No engineering verdict | QNX run could not complete |
| Toasts | `SAVE REJECTED / …` · Solution saved to the local campaign workspace. | Draft not saved. … · Draft saved. |
| Qualification | Six commissioning and qualification orders accepted on verified native QNX evidence. | All six commissioning and qualification Work Orders are certified on native QNX runs. You’re cleared for field work. |
| Ending close | That judgment is part of real-time systems engineering. Take it with you into whatever you build next. | Axiom has your sign-off. The harbor can open. |
| README lead | An engineering puzzle game built around a real QNX kernel. | Build a concurrent system, run it on QNX 8.0, and find out why the safety check finished late. |

All fourteen briefs and engineering notes were rewritten. Training (both workstations), operation descriptions, Field handbook entries, evaluation and status messages, the campaign map, qualification, the ending, README, quick start, installation path chooser and codelab introduction were edited in place.

## Terminology

| Term | Meaning in the game |
| --- | --- |
| Work Order | One of the fourteen campaign entries. It replaces "assignment" and "order" in player-facing text. Internal IDs are unchanged. |
| Worker / thread | A worker is a QNX thread. Construction workers share one process. Special Delivery's client and service run in separate processes. |
| Operation | One step in a thread's ordered list. "Instruction" is reserved for Meter Exchange's card budget. |
| Mutex / lock | Mutex names the object. "Lock" names the operation and appears in the Critical Section narrative. The old "key" metaphor is gone. |
| Base / effective priority | Base is configured. Effective can differ temporarily through mutex inheritance or message-driven priority. A blocked thread waits whatever its priority. |
| QNX channel / message | Synchronous `MsgSend`/`MsgReceive`/`MsgReply`. A sender waits for the reply. |
| Draft | The player's saved design. It replaces "solution". |
| Run case | Tests one case and gives a provisional result. |
| Certify all cases | Tests the full Work Order. Only this sets completion. |
| Playback / recording | Review of recorded events. Never a new native run, never certification. |
| Qualification | In-game clearance after six Work Orders. Not a professional credential. |
| Personal record | Tracked only from complete, verified certification. |

## Text-related presentation

- Work Order paragraphs use 1.5 line height. The duplicated "Your assignment" heading and the Run/Certify footer paragraph were removed from the briefing.
- Failed objectives show the requirement with evaluator evidence wrapped beneath it. Diagnostics already shown on an objective are not repeated under "Design checks and diagnostics".
- Toasts, badges (`Certified`, `Not certified`, `Recertify · rev. N`), inspector empty states and keyboard hints (`Ctrl+Z Undo · Ctrl+Y Redo · Ctrl+S Save draft`) use one convention in both workstations.
- No colours, fonts or layouts were redesigned.

## Left unchanged on purpose

- The trusted `requirements` lists, `objective_summary`, case data, budgets, locked parameters, prerequisites and contract revisions. They are engineering contracts, and their wording already matches the evaluator.
- The v1 `tutorial_text` fields, which read accurately in context.
- "Well done, engineer.", the campaign map structure, audio, and the installation steps and commands themselves.
- Verified native measurements in the codelab and `docs/VERIFICATION.md`.
- Internal diagnostics from Python validators, which the player sees only for invalid designs.

## Contract and progress compatibility

- Puzzle text is not hashed. v1 solution IDs hash only parameter changes. v2 design hashes cover the executable plan, and certifications bind to `contract_revision`. A field-level diff of every JSON file against the judge source reports changes in only `briefing`, `educational_context`, `engineering_context` and `technical_explanation`.
- Isolated profiles seeded with existing certification evidence opened construction, the 8/14 branch map and the 14/14 ending without a recertification prompt.
- Owner data was fingerprinted before editing and re-checked before packaging. All files in `.local/owner-playtest/profile` and `.local/phase5d1-owner/profile` are unchanged. The 5D.1 owner profile still lists First Shift and Critical Section. No owner profile was opened by a QA server.

## Verification

- Host tests on the candidate: **88 Python tests passed** (`python -m unittest discover -s tests`). **29 JavaScript tests passed** (`node --test tests/*.js`). Host results are not native evidence.
- **Native QNX 8.0.0 verification on the final candidate** (`review/final-native`): First Shift starter, FAIL (run `rdd6f1347a5f7-001`); passing priority map, PASS (`re915014089ec-001`); certification across `steady_shift` and `line_surge`, PASS (`r45e1c03b4ff3-001`, `r81ec15582a10-001`). Every trial returned 23 events, verified QNX 8.0 identity and verified cleanup. The pending-run registry was empty afterwards.
- Graphical walkthrough on isolated profiles at 1280×720 and 1920×1080: welcome, first Work Order, first two lessons, audio settings, Batch Ledger brief and workspace, construction lesson, Field handbook, branch map, Silo Snapshot and Harbor Exchange briefs, qualification dialog, ending and the stepped recorded demo. Harbor Exchange was also captured at 125% and 150% zoom. Every campaign node label fits its box.
- `review/baseline` is the pre-edit build. `review/refined` is the first rewrite. `review/final` follows the second refinement pass, which fixed residual all-caps toasts, the "Run Case" and "Work order" variants, the qualification wording, the construction badge and the glossary's priority entry.
- UTF-8 scan of every shipped text file: no control characters, replacement characters or mojibake. Windows paths in the installation guide keep their backslashes.
- `Diagnose-KernelPanic.cmd` runs as documented.

## Accuracy checks

- **Priority.** The highest-priority ready thread runs first under FIFO. The handbook now states that a blocked thread waits whatever its priority.
- **Mutex inheritance.** Inheritance raises the owner's effective priority, and the tutorial says the controller still waits for the release. See [pthread_mutexattr_setprotocol](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/p/pthread_mutexattr_setprotocol.html). That page's `PTHREAD_PRIO_INHERIT` wording was confirmed only through a fetch summary, not verbatim, so check the page directly before quoting it.
- **Message passing.** A `MsgSend` caller blocks until the reply. By default a receiving thread takes on the sender's priority, and `_NTO_CHF_FIXED_PRIORITY` suppresses this. Both points are verbatim on the ChannelCreate page. See [MsgSend](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/m/msgsend.html) and [ChannelCreate](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/c/channelcreate.html).
- **Graph evidence.** The graph does not claim CPU residency or a complete kernel trace. Timings carry no hard-real-time guarantee. Recordings cannot certify, and the ending and qualification claim no professional accreditation.

## Limitations

- No full fourteen-order native replay was run. The later screens use existing QA certification evidence copied into isolated profiles.
- No separate capture shows the moment qualification is granted. The dialog was captured from a completed profile.
- No fresh SDK installation was performed. The installation commands were not changed.
- Under Git Bash, Python resolves MSYS `ssh`, which rejects the quoted `UserKnownHostsFile` path that the judge build passes. `cmd`, PowerShell and the `.cmd` launchers resolve Windows OpenSSH and work. Players are unaffected, but scripted QA should launch from PowerShell.
