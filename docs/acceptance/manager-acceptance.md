# Single-manager local acceptance

## October 17, 2026 at 08:00

Increasing WARD demand by 50% over seven days gives projected peak demand of 44.83 beds against a capacity of 36. The isolated test sets ER to 4 patients per nurse and WARD to 8, with a separate approval for the ER entry. The test sets no ICU ratio.

| Beds from ER to WARD | ER capacity | WARD capacity | ER bed wait (min) | WARD bed wait (min) | ER peak queue | WARD peak queue | WARD shortage |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 12 | 36 | 33.7 | 826.1 | 2.3 | 24.0 | 9 |
| 1 | 11 | 37 | 52.5 | 654.3 | 8.6 | 20.7 | 8 |
| 2 | 10 | 38 | 90.4 | 509.3 | 15.6 | 18.4 | 7 |
| 3 | 9 | 39 | 179.7 | 388.1 | 24.9 | 15.8 | 6 |

Waits and queues are means across exploratory replays using the same seed for each alternative. Queue lengths can therefore be fractional. Every positive transfer improves WARD access and worsens ER access. The agents withhold a recommendation because the available evidence supplies no defensible relative priority. Zero beds provides the baseline. The uncertainty details show paired-change percentiles. The simulations have no clinical validation of the transfer effect.

## Manager workflow

- Simulator shows the selected quantity, capacity changes, before-and-after bed waits, remaining shortage and the department projected to worsen. The manager can expand the queue measurements, replay configuration, calibration and calculations.
- Decisions binds an override to its decision ID and selected quantity. The server checks current feasibility again and records the manager, time, actions, acknowledgment and projected risks. The packaged browser exercised three-bed and two-bed transfers, refresh and undo. The physical bed view retained its historical occupancy throughout.
- The Arabic assistant reads current Sandbox capacity and saved decision status. The dated demand question invokes a read-only preview at the requested date, including when the dashboard has a different date selected. Questions about patient identity continue to receive a refusal.
- With the screen on October 16, all three reported Egyptian Arabic capacity/history questions returned ER 12, WARD 36, total 48 and zero applied decisions after undo. The first also identified the transfer as rolled back. The October 17 what-if question selected 08:00 on October 17 and returned all four outcomes in the table above. Its follow-up comparing 3 versus 2 retained that preview. A nursing follow-up asked for department and count, then reported when the current constraints prevented the requested change.
- The 3D room panel lists the actual recorded beds in the selected room. The six historical WARD rooms contained 6, 6, 6, 5, 1 and 2 occupied beds, respectively, out of six per room. This reconciles to 26 occupied beds out of 36.
- The baseline ER wait forecast had WAPE 0.895 and MAPE 0.981 over three evaluated days. The Forecasts page displays the limited evidence and distinguishes wait to be seen from simulated wait for a bed. The OR history reconciled to 136 completed, 56 delayed and 25 cancelled operations. EGP 631,000 is estimated margin associated with the cancelled cases. Realized loss is unknown.
- The no-pressure WARD preview returned zero shortage and showed no decision submission button. The weekday-aware staffing check reported zero unusual days in the data pack.

## Performance

| Packaged Chromium action | Before (seconds) | After (seconds) | Independent repeat (seconds) |
|---|---:|---:|---:|
| Next hour on the same date | 0.782 | 1.950 | 1.288 |
| Change to a previously unloaded date | 8.658 | 2.690 | 2.271 |
| Switch language | 0.257 | 0.386 | 0.322 |
| Full refresh | 3.002 | 1.843 | 2.429 |

Each column is one local run using a fresh isolated application, the same scenario and the same interaction sequence. The date measurement includes the requested response, a 550 ms settling interval and network idle. The comparatively expensive date change improved by 69% on the first run and 74% on the independent repeat. The same-date hour and language measurements increased. These samples establish neither a latency distribution nor a deployment guarantee.

## Implementation and evidence

| Verification | Passed | Failed | Skipped |
|---|---:|---:|---:|
| Backend and packaging contracts, excluding the separately run Chromium suite | 245 | 0 | 1 |
| Frontend unit tests | 46 | 0 | 0 |
| Chromium against the packaged application | 9 | 0 | 0 |

Four backend subtests also passed. One legacy source-package rendering test explicitly skips browser rendering, which the separate Chromium suite exercises. TypeScript passed. ESLint reported zero errors and 15 warnings. The production build and packaging for `app.py` succeeded.

| Area | Main files |
|---|---|
| Alternative evaluation, selection, approval, audit and assistant | `hospital_agents/transfer_review.py`, `orchestrator.py`, `card.py`, `service.py`, `messages.py`, `assistant.py` |
| Historical query and rolling forecast costs | `hospital_agents/insights.py`, `forecasting.py` |
| Manager UI and translations | `lovable_src/hdt-ui/src/routes/{simulator,decisions,assistant,forecasts,overview,or,system,index}.tsx`, `components/hdt/scenario-result.tsx`, `components/twin/{layout.ts,scene.tsx}`, `lib/{app-state.tsx,model-status.ts,i18n-source.ts}`, `types/scenario.ts` |
| Browser journeys and restart/restore checks | `tests/test_browser.py`, `tests/test_release_state.py` |

[Simulator before](simulator-before.png) · [Simulator after](simulator-after.png) · [Decisions before](decisions-before.png) · [Decisions after](decisions-after.png)

The actual local manager chat on port 8000 returned HTTP 200 in live LLM mode for the Arabic ER occupancy question, with a sourced answer of 3 occupied out of 12 beds (25%). An isolated authentication-failure run returned the local sourced answer. Render deployment, redeployment, remote persistence and clinical use remain unverified.
