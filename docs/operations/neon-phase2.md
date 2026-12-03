# Phase 2 operating guide

The web service selects PostgreSQL when DATABASE_URL is set. The supplied local environment has been configured. The Render blueprint selects the Free plan, one instance and HDT_REQUIRE_POSTGRES=1. Its DATABASE_URL environment entry is a secret. Render deployment belongs to Phase 3. The team archive deliberately starts in offline mode without credentials.

## Ownership and schema

hospital_twin_v1 owns the 42 imported domain tables with their original primary keys, foreign keys, checks and indexes. The direct Neon connection is used only by migration. The web application uses the pooled hostname with TLS and channel binding. A reserved schema, a transaction-scoped migration lock and a single commit isolate installation; any content-verification failure rolls back the import. Rerunning a matching snapshot is a no-op. A different backup or schema version requires a new migration. There is no destructive replace mode.

Historical replay dates and timestamps retain source precision as C-collated text. This preserves the source calendar, nanosecond-looking event timestamps and original date comparisons. Numeric columns use PostgreSQL NUMERIC and logical flags use BOOLEAN. Keys are quoted and constraints are installed in parent-first order. A sorted SHA-256 comparison covers all rows of each source table before the transaction commits.

hdt_documents stores the salted account records, versioned decision/Sandbox document, scenario drafts and structured policy files. hdt_audit stores ordered JSONB events and sessions stores token digests and expiry. Preview records and associated events use relational tables. Each API request refreshes operational documents from PostgreSQL. A transaction and advisory lock serialize state changes, acknowledgments and audit. Decision generations additionally detect stale writers. After a connection interruption, the application verifies a replacement connection; it does not automatically repeat an interrupted approval.

Temporary parsed-policy files and lazily created caches of immutable tables live in a private process directory. Their only source is PostgreSQL. A process restart starts with a new directory. The code, bundled retrieval corpus and static frontend remain release assets. Read-only Assistant conversation context retains the Phase 1 policy of 16 volatile manager-scoped turns. Stored decisions, permissions, risk acknowledgments, sessions, policies and audit survive a complete process replacement.

## Verification and operations

- /livez identifies a running process. /readyz checks the configured backend identity. When PostgreSQL is required, missing credentials or schema incompatibility prevent startup. No automatic SQLite fallback is available in PostgreSQL mode.
- Database provisioning is a separate operator action. Build and verify a cold snapshot before invoking python -m db.neon_migration BACKUP --report REPORT.json. The migration derives a direct URL in memory for the supplied Neon pooled hostname; the web application retains the pooled URL.
- The independent verification command is python -m db.verify_neon BACKUP --report REPORT.json. It is a read-only cutover audit against the imported snapshot; subsequent legitimate edits to state or simulation history can cause a comparison difference. Archive the original report.
- scripts/check_neon.py exercises the real service against current state. It signs the manager in and out, runs a non-persisted preview, and records a read-only Assistant query in the audit. scripts/verify_process_restart.py starts two separate backend processes on ephemeral loopback ports and verifies persisted manager session, Sandbox and decisions.
- scripts/verify_postgres.py and the PostgreSQL Chromium suite accept only a loopback test cluster. Each creates a fresh disposable database cloned from the migrated QA template. Concurrent approval, connection interruption and schema-mismatch tests take place there. CI seeds the template with scripts/prepare_pg_qa.py. Credentials from the real project are unnecessary.
- Check storage with pg_database_size(current_database()) and per-table totals with pg_total_relation_size. Keep headroom for indexes, pinned evidence, audit, WAL and provider accounting. The provider dashboard is the authority for project-wide usage across branches. Monitor free compute limits, egress and cold starts. [Neon Free plan](https://neon.com/blog/neon-free-plan-1-gb-per-project)

## Backup, rotation and rollback

The original SQLite database and policy files remain on the source machine. The migration used a separate verified cold snapshot containing the whole runtime and policy directory plus a checksum manifest. Restrict access to that backup: it contains manager hashes, session digests and decision history.

For continuing PostgreSQL backups, use an access-controlled backup destination and pg_dump in custom format, selecting schema hospital_twin_v1, with a matching or newer PostgreSQL client and a direct SSL connection. Supply credentials through protected libpq configuration. Keep backup material outside the repository and team ZIP. Restore into a new database with pg_restore --exit-on-error, then validate table fingerprints, constraints, policy approvals and manager-state continuity before switching the service. Test restore time and retention against the owner's objectives. Provider restore windows complement these backups.

For a rollback before new business writes, stop the web process, retain the remote schema, then restore the matching application version and both verified local directories to a separate volume. Use SQLite mode only as a deliberate operator choice. The original source volume may require the Phase 1 offline version-zero upgrade on a copy. Once new decisions exist on PostgreSQL, snapshot and reconcile those changes and audit entries before any switch back. Using the older local snapshot alone would lose them.

Rotate the manager password with the service stopped and scripts/reset_users.py against the intended environment. In PostgreSQL mode it rotates the existing hash and revokes manager sessions in the same transaction. The database owner password is a separate Neon credential. Rotate it through the owning Neon account, then replace the application secret. No database password is shipped in the release.
