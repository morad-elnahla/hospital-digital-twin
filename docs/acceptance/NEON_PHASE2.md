# Phase 2 acceptance — Hospital Digital Twin

## Cutover

The supplied Frankfurt Neon endpoint accepted both pooled and direct TLS connections to neondb. The rehearsal used a separate loopback PostgreSQL cluster. Production migration then committed to the reserved hospital_twin_v1 schema in a single transaction. The original SQLite runtime, policies and a verified cold backup were preserved. No Render deployment was performed.

| Verification | Result |
|---|---:|
| Data tables | 42 |
| Source records in the clean synthetic pack | 678,013 |
| Additional saved simulation runs / events | 58 / 116 |
| Verified records in migrated domain tables | 678,187 |
| Foreign keys / unvalidated foreign keys | 33 / 0 |
| Indexes, including primary keys and operational tables | 136 |
| Schema size including table indexes and TOAST | 188,596,224 bytes |
| Entire database at cutover | 197,214,208 bytes |
| Persisted decision records / applied decisions / Sandbox revision | 4 / 1 / 5 |
| Audit events imported | 137 |
| Policy files / existing accounts / session digests at verification | 3 / 4 / 11 |

The full contents of each source table were hashed in primary-key order on both databases before commit. A separate read-only check matched per-table counts, all account hash records, decision/Sandbox and draft documents, policy text and the audit sequence. A local row comparison confirmed that the runtime contained every original row from the 42-table release pack. Repeating the migration recognized the original backup identifier and inserted nothing. The per-table counts and SHA-256 digests are recorded in **neon-migration-verification.json**.

Database storage at cutover was approximately 197 MB, compared with the published 1 GB Neon Free project allowance. An additional read-only sample after smoke tests returned 197,787,648 bytes, PostgreSQL 18.7 and two database backends at that instant. Project-wide billing, other branches, monthly compute and egress are available through the owner's control plane; these figures are SQL database measurements. [Neon Free storage](https://neon.com/blog/neon-free-plan-1-gb-per-project)

## Scientific and operational acceptance

The migrated production Sandbox already had an applied transfer of three beds from ER to WARD on October 17. Reapplying a fresh-baseline fixture to production would have altered existing history. The production preview was run in a read-only transaction with persistence disabled and returned ESCALATE under that existing state.

The original fixture was verified in a disposable PostgreSQL database with the original 12/36 ER/WARD capacities, ER demo ratio 4 approved, WARD ratio 8 entered, WARD ×1.5, seven days, seed zero. It produced alternatives 0–3, shortage 9 before and 6 after a three-bed transfer, ER wait 179.7 minutes and WARD wait 388.1 minutes on the three-bed option. Agents abstained. Missing risk acknowledgment was rejected. Two simultaneous approvals returned one 200 and one 409. Applied capacities were 9/39. Fresh service startup retained the winner, its audit and the manager session. Undo restored 12/36.

The production service successfully authenticated the existing manager. Readiness, Overview, 3D inventory, beds, staffing, operating rooms, forecasts, alerts, policies, decisions, audit, Sandbox and current-manager endpoints returned HTTP 200. The offline Assistant returned a grounded answer with three evidence items. A separate test started and stopped two independent OS backend processes: they used the same manager session, returned identical Sandbox state and all four decision records. These tests did not apply or undo any production decision.

In the disposable PostgreSQL cluster, terminating idle pooled connections was followed by successful readiness and authenticated reads. A deliberately incompatible test schema prevented startup. Request transactions keep authorization, policy edits, audit writes and Sandbox revisions in PostgreSQL. The only local data caches in PostgreSQL mode are disposable. Conversation turns retain their documented volatile lifetime.

## Verification gates

| Release gate | Actual result |
|---|---|
| SQLite compatibility and Chromium | 261 backend tests passed, 10 Chromium tests passed, 0 failed. One obsolete source-only rendering harness intentionally skipped. Four additional subtests passed. |
| PostgreSQL integration | Verified migration, committed data, idempotent rerun, exact acknowledgment, concurrent conflict, restart/session continuity, Undo, stale connection replacement and schema-version rejection. |
| PostgreSQL Chromium | 10 passed, 0 failed, 0 skipped in 151.72 s against an isolated clone. Includes Arabic/English, mobile, 3D, agent comparison, manager approval and Undo. |
| Production Neon browser smoke | A real Chromium session authenticated the migrated manager and rendered Overview and Decisions through the locally running web service. No uncaught page errors. |
| Frontend | Clean npm installation, TypeScript, production build and app packaging succeeded. 46/46 unit tests passed. ESLint recorded zero errors and 15 warnings. All 145 packaged UI files matched the new production build. |
| Dependency resolution | Clean Python 3.13 installation from requirements-dev.txt passed pip check. pip-audit reported zero known findings for the Python runtime requirements. |

Machine-readable results are in neon-release-tests.json. After the restart and browser checks the local API on port 8000 reported PostgreSQL storage and all four decisions. A repeat read-only verification confirmed the decision document, policies, accounts and original audit prefix still matched the backup. The source runtime and policy directories also matched their backup checksums.

## Phase 3 prerequisites

The blueprint selects Render Free with one Python process, pooled DATABASE_URL, a required PostgreSQL backend and /readyz. It has no disk declaration. The static frontend is included. Supply the rotated database credential through Render's secret settings at deployment. The credential originally supplied in chat should be replaced before sharing operational access. Managed backup/restore rehearsal, access restrictions and operational monitoring remain deployment responsibilities. No hosted Render cold-start, memory or availability guarantee is inferred from the local acceptance results.
