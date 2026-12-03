# Manager chat acceptance

## Reproduced in the local application

The Arabic hospital check-in and the question about gains and losses from moving three beds previously returned the same saved-decision counts. The browser received HTTP 200 for both. Intent logging showed `decisions`, followed by a rejected model answer and a fallback built from the decision inventory.

After the change, the same hospital check-in returned a greeting, the status of operational warnings and the observed census at the selected time. The live app reported ER 3/12, ICU 9/12 and WARD 26/36. The full response passed evidence validation and was served in `llm` mode. A second live Groq question returned ER occupancy of 25%, citing 3 occupied beds out of 12.

The transfer question returned `decision_impact` with the actual saved decision status and comparison. In the October 17 test, mean ER bed wait increased from 33.7 to 179.7 minutes, mean WARD bed wait decreased from 826.1 to 388.1 minutes, and WARD shortage fell from 9 to 6 beds. This answer is rendered directly from the saved alternative. Clinical validation and a hospital policy for weighing these outcomes are unavailable.

## What changed

- `hospital_agents/conversation.py` identifies operational questions, separates execution from historical and hypothetical readings, and resolves transfer references using the selected decision, previous turn, explicit quantity and recency.
- `hospital_agents/assistant.py` retrieves the census, baseline alerts, saved alternative, current Sandbox and decision history according to the question. A hypothetical undo computes the inverse of the latest applied actions without changing state. Unqualified Sandbox totals include every bed unit.
- `hospital_agents/llm.py` requests JSON-object output for structured assistant completions. The response cache distinguishes structured and ordinary requests. The assistant validates claims and citations, attempts one repair and falls back to evidence from the original query when necessary.
- The packaged assistant view shows evidence sources and a localized fallback notice. Internal validation diagnostics stay off the chat screen.
- `tests/test_assistant.py` exercises malformed, recoverable and authentication-error responses. `tests/test_browser.py` exercises the exact reported questions, paraphrases, English and mixed-language inputs, the applied state, hypothetical undo, explicit write refusal, real undo through Decisions, and a dated scenario preview.

## Scope

| Final check | Passed | Failed | Skipped |
|---|---:|---:|---:|
| Backend and source-package contracts | 247 | 0 | 1 |
| Frontend unit tests | 46 | 0 | 0 |
| Chromium against the packaged app | 10 | 0 | 0 |

Four additional backend subtests passed. The skipped legacy source-package test delegates rendering to the Chromium suite. TypeScript, production build and packaging succeeded.

The live Groq check used the real local app. Authentication rejection and malformed output are reproducible fault-injection cases. The rollback and application tests used an isolated Sandbox. Chat context is bounded per signed-in user and held in server memory; decisions, acknowledgments and Sandbox state use the existing persisted records. The simulation and approval rules were unchanged.
