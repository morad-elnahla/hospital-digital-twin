# Hospital Digital Twin QA installation

The configured local workspace starts in Neon mode with `python app.py`. The secret-free team ZIP defaults to offline QA. See [Phase 2 operations](docs/operations/neon-phase2.md) for PostgreSQL setup, recovery and test isolation.

Extract to a writable directory. Use Python 3.13 and Node 24. The included UI is built. Install dependencies in a virtual environment with `python -m pip install -r requirements-dev.txt`. Copy `.env.example` to `.env` and set a unique `HDT_MANAGER_PASSWORD` of at least eight characters. Leave auxiliary passwords empty for a manager-only installation. The Assistant supports offline operation.

On a fresh installation run `python -m db.build_db`, `python -m db.evaluate_forecasts` and `python -m db.validate_data`. Start `python app.py`, open http://127.0.0.1:8000 and sign in as `manager`. The application also builds a missing database on first startup. The synthetic replay clock is fixed UTC+02 throughout the year. Applying a decision changes the virtual Sandbox.

Use a separate extraction for tests. Install Chromium with `python -m playwright install chromium`, set `HDT_REQUIRE_CHROMIUM=1`, then run `python -m pytest tests -q`. To run the complete frontend, backend, packaging and Chromium gates from one command, use `python scripts/verify_release.py`. It creates an isolated QA directory and prints its path.

Existing users keep their stored passwords across environment changes. For rotation, stop the service, back up the volume, set the replacement manager password locally and run `python scripts/reset_users.py`. This revokes existing manager sessions. See the operations guide before opening a version-zero database.

[Operations and recovery](docs/operations/render-deployment-plan.md) · [Engineering audit](docs/acceptance/FINAL_ENGINEERING_AUDIT.md)
