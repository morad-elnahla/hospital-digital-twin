# Phase 2 database decision

Neon PostgreSQL was selected and the versioned schema has been imported. The [verification manifest](../acceptance/neon-migration-verification.json) records the migration results and [operations guide](../operations/neon-phase2.md) describes the implemented storage model. The following comparison records the original decision criteria.

The replay pack, model inputs and time boundaries must be reproducible after migration. One manager owns changes. The first benefit of PostgreSQL here is transactional consistency between a decision, capacity revision and its audit, rather than throughput.

| Owner today | Contents | Proposed destination |
|---|---|---|
| Versioned data/ and data_contracts/ | CSV tables, JSON retrieval corpus, source definitions | Immutable release artifact or versioned object storage identified by SHA-256 |
| SQLite source tables | Visits, stays, rooms, beds, staffing, schedules, hourly/daily series, historical bookings and costs | Read-only replay schema keyed by dataset version |
| Forecast tables | Synthetic supplied predictions and rolling evaluations | Distinct supplied and derived tables with data version, cutoff and algorithm revision |
| simulation_runs and simulation_events | Supplied runs, manager previews, pinned evidence | Relational run identities, indexed summaries, versioned JSONB results and retention ownership |
| state.json and decision-lock.sqlite | Ordered decision records, actions, Sandbox revision, optimistic generation | Transactional decision, event, action and revision tables |
| Policies and drafts | Per-unit ratios, approval evidence, saved scenario inputs | Versioned policy and draft records with actor and effective time |
| audit.jsonl | Operation and acknowledgment evidence | Append-only transaction-bound audit table and restricted backup |
| users.json and sessions.sqlite | Salted password hashes and token digests | Restricted identity/session schema, expiry indexes |
| Process environment and RAM | Provider credentials, transaction-local cache and short-lived conversation | Hosting secrets and bounded process memory |

Keep SQLite as the supported single-instance reference. For external persistence, compare managed Render PostgreSQL with Supabase PostgreSQL. Both support transactions, constraints and JSONB. Render colocates service and database on a private network. Supabase offers managed storage and optional authentication, with a deliberate choice between direct and pooled connections. Supabase Auth would require a separate identity migration. Additional services are unnecessary for the present one-manager workflow. Confirm regional availability, connection limits, backup retention, restore granularity, egress and actual pricing before purchase. [Render PostgreSQL](https://render.com/docs/postgresql-creating-connecting) · [Supabase connection modes](https://supabase.com/docs/guides/database/connecting-to-postgres)

1. Inventory the complete cold backup and hash the immutable source pack. Enumerate keys, row counts, null semantics and cross-table references using the 42 contracts. Preserve synthetic record identifiers and canonical ordering.
2. Introduce a repository adapter at the decision store and preview-summary boundary first. Replace SQLite parameter markers, PRAGMA checks, WAL and filesystem locks with driver parameters, catalog checks and transaction-scoped row locks. Keep a single writer during the change.
3. Stage bulk COPY with explicit numerics, boolean/null conversion and foreign-key load ordering. Preserve unzoned synthetic replay time as local timestamp and store actual event instants with timezone. Version schema changes separately from dataset identity. Keep original result JSON for comparison.
4. Import a **copy** of state, policy approval history, exact acknowledgments, undo events and audit actors. Link previews only where evidence identifies the linkage. Reconcile decision IDs, revisions, checksums, totals, authorized transitions and the October scenario before switching reads.
5. Rehearse restart, restore, concurrent stale decisions, rollback and parity on both backends. Store credentials outside artifacts. Use private connectivity/TLS and separate schema-owner, read-only and application roles. Record measured backup/restore time and storage growth.
6. Freeze writes for cutover, capture a final verified backup, repeat parity and switch one application instance. Preserve the former volume read-only. Before allowing writes, rollback means reverting the connection and app version. After new writes, reconcile/export those transactions before reverting to avoid lost approvals.

Owner decisions include hosting region, database provider, budget, who can restore state, recovery time and data-loss objectives, preservation of authentication sessions, audit retention and the maintenance window. Phase 2 should begin with an isolated rehearsal.
