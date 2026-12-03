# Engineering acceptance record, 3 December 2026

Scope is the private, synthetic hospital decision-support demo. The independent baseline used an extraction of mail_version.zip, an empty runtime and the packaged application. It returned 257 passed, one intentional legacy harness skip and four passing subtests across Python and Chromium. The baseline frontend had 46 passing tests. All rebuild, migration, credential and lifecycle experiments used disposable volumes. The original runtime and policy directories were outside the test trees.

## Architecture and decision authority

FastAPI resolves the bearer session to its stored account before checking permissions. TwinData reads the 42-table synthetic replay pack. Forecasts select a model against rolling-origin baselines. Hard constraints use capacity, commitments, donor reserves and available nursing assumptions. The paired ER/WARD queue simulation compares feasible quantities, then the transfer review considers changes in both units. Arbitration, review and manager approval are distinct steps. A preview has no capacity effect. The manager records a pending decision and acknowledges the exact decision ID and quantity when overriding abstention. Approval updates the revisioned Sandbox. Undo records a subsequent transition. The read-only Assistant grounds its answers in current state, stored comparisons and the selected replay time.

The maintained frontend is lovable_src/hdt-ui. The production entry serves ui/dashboard.html and ui/assets. Other frontend trees, historical reports and the older root HTML were retained. No alternative client is used as evidence that the packaged application works.

## Traceability

| Finding | Root cause | Files changed or reviewed | Implementation | Regression evidence | Status |
|---|---|---|---|---|---|
| HDT-01 | Arbitration eligibility looked like a recommendation | service.py, decision-view.tsx, scenario-result.tsx, decisions.tsx, i18n-source.ts | Explicit feasible quantities, recommendation, selected candidate, approval stage and risk acknowledgment. Bilingual candidate and Sandbox labels. | Reference replay, transfer review, bilingual Chromium lifecycle | FIXED AND VERIFIED |
| HDT-02 | A single-unit simulated wait was displayed as global savings | card.py, service.py, decision-view.tsx, scenario-result.tsx | Remove the transfer-card aggregate, including legacy decision display. Compare ER and WARD before/after individually. | Reference table and packaged decision lifecycle | FIXED AND VERIFIED |
| HDT-03 | One unavailable waiting label covered several measures | service.py, i18n.ts, scenario-result.tsx | Historical reported ER waiting, modeled bed-access waiting and unavailable clinician-wait effects have distinct sources, units and labels. | Scenario contract and reference queue comparisons | FIXED AND VERIFIED |
| HDT-04 | Path existence selected a database irrespective of compatibility | db/compatibility.py, build_db.py, maintenance.py, service.py | Versioned schema and source digest, integrity/FK/schema checks, exclusive publication, verified offline v0 upgrade and cold backup/restore. | Hardening and release-state tests | FIXED AND VERIFIED |
| HDT-05 | First provisioning and later rotation used different state without an explicit lifecycle | auth.py, reset_users.py, app.py, docker-compose.yml, START_HERE.md | Fresh startup requires a configured manager. Offline rotation updates the hash and revokes tokens. | Bootstrap, changed environment, rotation, restart, restore | FIXED AND VERIFIED |
| HDT-06 | Overview decoded every preview and simulation reference lists grew indefinitely | insights.py, service.py, compatibility.py, store.py | Indexed limited summaries and pagination, twelve cached replay snapshots, newest 100 disposable previews, protected legacy and linked history. Decision retention includes rolled-back records. | Retention, pagination and three measured database sizes | FIXED AND VERIFIED |
| HDT-07 | Offset-aware datetimes were compared with naive synthetic dates | service.py | Normalize to fixed UTC+02, then truncate to the replay hour and check bounds. | Seven clock inputs covering midnight, offset equivalence and rejection | FIXED AND VERIFIED |
| HDT-08 | Readiness reflected only object creation | app.py, service.py | Public liveness and bounded readiness; protected diagnostics; startup errors keep the data API closed. Empty preview history is valid. | Healthy/failing volume, role matrix, fresh replay probe | FIXED AND VERIFIED |
| HDT-09 | Report contained the original machine path and lacked dataset identity | validate_data.py, validation_report.json, package_release.py, data/combined.json | UTC generation time, source and validator digests, portable source labels and explicit counts. Only the corpus metadata input path changed in the 47 source files. | Rebuild and package checksum gate | FIXED AND VERIFIED |
| HDT-10 | CI omitted frontend build and allowed browser skips | ci.yml, test_browser.py, verify_release.py, Makefile | Clean npm installation, lint, types, unit tests, production build, app packaging and mandatory real Chromium. | Clean build, extraction and separate browser suite | FIXED AND VERIFIED |
| HDT-11 | Synthetic replay context and forecast limitations could be lost between pages | shell.tsx, service.py, forecasting.py, overview.tsx | Global replay-clock label, baseline versus what-if context and preserved abstention/model-selection gates. | Rolling evaluation passes 4 of 9 targets; the other five retain baseline safeguards | FIXED AND VERIFIED |
| HDT-12 | Room inventory and virtual capacity could be mistaken for the same allocation | index.tsx, twin layout tests, scenario-result.tsx | Existing historical room inventory remains independent of per-unit virtual pools. Capacity comparisons label the unit adjustment. | Room navigation, occupancy counts and Sandbox Apply/Undo | FIXED AND VERIFIED |
| HDT-13 | Fresh installations provisioned all four accounts | auth.py, role fixtures | Only one manager by default. Auxiliary credentials require explicit provisioning. Deployed access to legacy auxiliary roles requires opt-in. A second manager identity is refused. | Manager-only provisioning, role matrix and unauthorized approvals | FIXED AND VERIFIED |
| HDT-14 | Unbounded body buffering, runtime/dev dependency overlap and vulnerable Node graph | app.py, Dockerfile, .dockerignore, requirements files, package-lock.json, ci.yml | Streaming request cap, private state paths, nonroot container, separate test dependency, audited runtime pins, updated Node graph and component inventory. | npm audit, pip-audit, role/session tests and rebuilt client | FIXED BUT NOT FULLY VERIFIED |
| HDT-15 | Manager could assume that chat survived a restart | assistant.py, i18n-source.ts | Explicitly volatile, user-scoped context capped at 16 turns. Reset clears it. Decision and audit evidence remain durable. | Restart/reset/isolation test and conversational acceptance | FIXED AND VERIFIED |

## Synthetic reference case

October 17, 2026 at 08:00, seven days, seed zero, WARD demand ×1.5. The test entered 8 patients per nurse in WARD and approved 4 in ER for this demo. ICU had no ratio. Peak projected WARD demand was 44.83 beds. Nursing headroom allowed four; protected donor capacity allowed three.

| Beds transferred | ER / WARD capacity | ER / WARD mean bed wait (min) | ER / WARD mean peak queue | WARD shortage |
|---:|---|---|---|---:|
| 0 | 12 / 36 | 33.7 / 826.1 | 2.292 / 24.000 | 9 |
| 1 | 11 / 37 | 52.5 / 654.3 | 8.583 / 20.667 | 8 |
| 2 | 10 / 38 | 90.4 / 509.3 | 15.625 / 18.417 | 7 |
| 3 | 9 / 39 | 179.7 / 388.1 | 24.875 / 15.833 | 6 |

Agent recommendation was null. The nonzero alternatives reduce modeled WARD waiting and increase modeled ER waiting. The demo has no approved weighting rule for that trade-off. Paired replay percentiles describe simulation variability. They do not establish clinical safety.

## Performance

Three warmed full-service Overview calls per size at the reference date. Payload includes JSON serialization. Peak allocation is measured in a separate tracemalloc run and excludes SQLite native memory. Disk figures are main database bytes. Synthetic retained rows deliberately bypass disposable pruning for this stress test.

| Additional retained runs | Median elapsed ms | JSON bytes | Peak Python bytes | Database bytes |
|---:|---:|---:|---:|---:|
| 0 | 7.40 | 8,729 | 1,848 | 152,342,528 |
| 100 | 9.43 | 10,626 | 7,599 | 154,882,048 |
| 1,000 | 7.00 | 10,646 | 7,619 | 177,893,376 |

On the same host, bounded history queries before caching historical calculations took 692, 1,028 and 940 ms respectively. One Chromium navigation sample took 616 ms to open Capacity, 279 ms to reopen cached Overview, and 3,859 ms to fetch Overview for a different replay hour. These local samples do not establish hosted latency guarantees.

## Data, access and operational boundaries

The fresh import produced 678,013 records in 42 data tables. SQLite reported integrity OK and zero foreign-key violations. Regenerated forecast evaluation wrote 144 derived rows. Data validation reported eight passing checks, one warning about approved policies and zero failures. The clean package intentionally contains only a policy template. Statistical forecasting and bed access simulation are exploratory. The 3D view uses schematic geometry and historical room assignments.

The first provider probe received an authentication rejection. Later tests used the same local credential-loading path as the desktop app. A real Assistant request returned a validated LLM response. On a separate run the model-list and inference probe succeeded for openai/gpt-oss-120b, but a structured Assistant answer failed evidence validation. The application returned a local answer citing E1 and E2. Three provider calls were counted in that process. Successful authentication alone cannot guarantee usable structured output.

The initial npm audit reported seven moderate, three high and one critical finding. The revised lockfile reported zero known findings. pip-audit reported zero known findings in the resolved Python runtime. The CycloneDX inventory lists 659 components from the installed QA environment and frontend lockfile. Security scans are time-specific. This pass did not deploy a service, test the cloud control plane, perform a live data migration or establish clinical validation.

## Release gates

| Gate | Observed result |
|---|---|
| Python API/domain suite on extracted release | 260 passed, 0 failed, 1 skipped, plus 4 passing subtests in 490.52 seconds. The intentional skip is an obsolete source-only rendering harness. |
| Additional simultaneous manager approval regression | 1 passed in 47.82 seconds. One request succeeded and the other returned 409. Undo restored the original capacities and both decision records remained. |
| Frontend | Clean install, TypeScript, production build and app packaging passed on Node 24.21.0. Vitest passed 46/46. ESLint returned zero errors and 15 warnings. |
| Chromium | 10 passed, 0 failed, 0 skipped in 165.94 seconds. Browser coverage includes authenticating, both languages, mobile, real packaged assets, navigation, reference transfer, risk acknowledgment, Apply, Undo, assistant and 3D inventory. Provider failure simulations are part of this suite; live provider evidence is recorded separately above. |
| Dependency checks | Updated npm audit and pip-audit returned zero known findings for their scanned graphs. Clean Python 3.13 environment passed pip check. |
| Configuration | Docker Compose config validation passed. Docker Desktop Linux engine was unavailable, so an actual container boot and shutdown remain unverified. Render infrastructure was outside Phase 1. |
| Distribution | Independent API and browser extractions. All 47 synthetic source files compared against the prior archive. Only the corpus generator input path changed. Packaged UI matched extraction byte-for-byte. The archive scan found no configured local secret, hardcoded shared demo password, personal machine path, database or installed dependency tree. |

The bundled release-tests.json lists individual test outcomes. The backend total across the suite and the additional concurrency regression is 261 passed, 0 failed and 1 skipped. Four subtests are reported separately.

**Verdict.** The verified application is suitable for independent team QA and Phase 2 database selection and isolated migration rehearsal. Full operational sign-off remains open for a container restart/restore smoke test on a Linux Docker engine. Retain one writer and rehearse a cold restore of a copy of the intended persistent volume before applying migrations. Confirm provider credentials at deployment, disk capacity, private access and rollback before any Render release. Runtime clinical integration and validation are outside the scope of this demo.
