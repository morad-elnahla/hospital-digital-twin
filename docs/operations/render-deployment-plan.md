# Historical Phase 1 Render plan

The active Phase 2 blueprint uses Render Free and Neon. See [Phase 2 operations](neon-phase2.md) for the current deployment and rollback procedure. The disk-based approach below is retained for offline SQLite installations.

The current service uses one process and one writable volume. Keep a single instance/worker while decisions, policies, audit and sessions span local files. A persistent disk is tied to one Render service instance and is available at runtime. Confirm plan and disk support in the Render dashboard after the database decision. [Render persistent disks](https://render.com/docs/disks)

Build and package the frontend using the release workflow. Serve the verified ui/ with python app.py on HDT_HOST=0.0.0.0 and the platform PORT. Set HDT_RUNTIME_DIR=/var/data/runtime and HDT_POLICY_DIR=/var/data/policies on the same disk. Use a private access boundary or authenticated ingress and TLS. Set a unique HDT_MANAGER_PASSWORD before initial start. Keep auxiliary credentials empty. GROQ_API_KEY is optional and only enables provider attempts. Set the probe token for detailed machine diagnostics. Keep secrets out of logs, Git, image layers and backups distributed to QA.

A fresh runtime builds the synthetic pack. The build tool refuses to replace an existing database. Verify /livez and /readyz before sending traffic. Use /api/health with the configured probe token for operational details. Confirm manager login, Arabic/English navigation, synthetic date selection, read-only Assistant fallback and no mutation from preview. Exercise Apply and Undo in a disposable staging Sandbox. Check that restart retains policies, decisions, Sandbox revision and audit evidence.

## Offline maintenance

Stop the service and every other writer. Set restrictive filesystem permissions on backups because they include session and manager state. Use absolute directory arguments in the following commands. BACKUP and RESTORED must be new directories on space reserved for the operator.

```text
python -m db.maintenance backup RUNTIME POLICIES BACKUP
python -m db.maintenance restore BACKUP RESTORED
python -m db.maintenance upgrade RESTORED/runtime RESTORED/policies UPGRADE_BACKUP
```

Run upgrade only for a previous version-zero format. It compares supplied rows with a fresh source import, validates schema and integrity, and commits version metadata as one transaction. Forecast evaluation is regenerated data. Additional legacy simulation records remain preserved. Start an isolated instance against the restored directories, check login, readiness, replay and audit, then compare counts and revisions before switching the volume. Preserve the original backup. A failed comparison requires investigation of the original data. Replacing the database would discard the evidence.

For password recovery stop the application, confirm the runtime volume, set HDT_MANAGER_PASSWORD to the replacement value and run python scripts/reset_users.py. Existing manager tokens are revoked. Older hand-authored numeric policy files need an explicit demo approval flag. Preserve the original and verify the approval evidence before marking a constraint active. The System page distinguishes manager-entered WARD/ICU assumptions from ER demo approval. Restart and verify a new login. Changing an environment variable alone does not rotate a stored password.

For rollback stop traffic and writers, retain a new backup of current state, then restore the matching earlier code, pack and volume together. Reconcile decisions made after the backup before resuming writes. Review disk headroom, WAL/backup growth, request latency, structured error logs, session expiry and external dependency advisories before enabling access. With PostgreSQL selected, replace the volume operations only after rehearsing cross-store consistency, backups and rollback.
