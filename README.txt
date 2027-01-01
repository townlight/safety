  Three distinct 0.1.1 forms — GitHub release, Windows candidate, and unreleased main. The GitHub release v0.1.1 (2026-04-28, https://github.com/townlight/safety/releases/tag/v0.1.1) ships civicsafety-0.1.1-py3-none-any.whl and civicsafety-0.1.1.tar.gz (SHA-256 in SHA256SUMS.txt) and predates the D20 slice, workpaper persistence, staff-key protection, and Agent-Ready files. Townlight Safety 0.1.1 is also an unpublished inspections-preview candidate included in Windows 1.13.0.3 (not in Windows 1.13.0.2) with the D20 slice and workpaper persistence but without staff-key protection; that Windows build has no standalone installer, is not police records, and Safety backup and restore proof on the installed product is pending. Unreleased main (this repository) adds staff-key protection and the Agent-Ready surface. It excludes criminal-justice information (CJI), CAD/RMS, dispatch, case management and Maps, and makes no live AI or LLM calls. The module-side details, package names and dependency pins below describe the Safety module itself; for the Windows suite, see the Windows Safety guide at https://github.com/townlight/townlight/blob/main/docs/windows-safety.md and the released Windows suite, current modules and acceptance limits at https://townlight.org/.

Townlight Safety

Unreleased main (version 0.1.1) provides the municipal public-safety administrative support foundation for Townlight: cited non-CJIS policy/SOP Q&A, training checklists, PIO draft support, aggregate public-statistics summaries, optional database-backed training/PIO workpapers, FastAPI runtime, public sample UI, docs, tests, browser QA, and release gates. The released v0.1.1 artifacts predate workpaper persistence, the D20 slice, and the Agent-Ready surface.

It is not a CAD/RMS integration, dispatch tool, enforcement workflow, investigative workflow, evidence system, CJI ingestion path, legal advice engine, live LLM runtime, or public-safety connector.

Install:

    python -m pip install "git+https://github.com/townlight/core.git@90b54c3c56205173c70246b195e1f9bd1f5bd2a1"
    python -m pip install -e ".[dev]"
    python -m uvicorn civicsafety.main:app --host 127.0.0.1 --port 8143

Unreleased main (Townlight Safety 0.1.1) is pinned to Townlight Core townlight-core==1.3.0.dev6; the released v0.1.1 wheel was built against civiccore==0.3.0. Townlight Core is not published on PyPI, so install the pinned Core commit from GitHub before the editable install.

Optional workpaper persistence is available with CIVICSAFETY_WORKPAPER_DB_URL. Set it to a SQLAlchemy database URL to store generated non-CJI training checklists and PIO drafts for later supervisor/PIO review. If unset, POST endpoints remain stateless and retrieval endpoints return an actionable setup message. On unreleased main, when CIVICSAFETY_WORKPAPER_DB_URL is configured, all four persisted routes (POST/GET /api/v1/civicsafety/training-checklist + /{checklist_id}, POST/GET /api/v1/civicsafety/pio-draft + /{draft_id}) require the staff key (X-CivicSafety-Staff-Key matching CIVICSAFETY_STAFF_API_KEY) with X-CivicSafety-Role: staff; an unconfigured staff key returns 503, and a missing/wrong role or key returns 403. The released v0.1.1 artifacts predate workpaper persistence, and the Windows 1.13.0.3 build does not protect these writes with a staff key; staff-key protection is unreleased main only.

D20 slice: approved public information, non-sensitive training records, and reviewed aggregate statistics require a different named approver (police records clerk or local admin) for one exact revision and SHA-256 before publication; only approved published revisions appear on /api/v1/civicsafety/d20/public, and named retraction hides them again. Private internal_notes and training staff_id never appear publicly. Training-record and aggregate-statistics inputs that look like CJI (explicit CJI/criminal-history or case-identifier terms) are refused on save with a CJI is excluded message and nothing is stored or audited; this is a conservative refusal rule, not a full CJI classifier. Every state change appends a hash-chained audit event. Storage is PostgreSQL via CIVICSAFETY_D20_DB_URL (Core source_approval scope safety-d20 plus civicsafety_d20_* companion tables) or SQLite via CIVICSAFETY_D20_SQLITE_PATH; civicsafety.migrate_sqlite_to_pg.migrate copies SQLite into PostgreSQL idempotently. Module-side bearer tokens come from CIVICSAFETY_D20_PRINCIPALS until spine S1 injects host identity. PostgreSQL tests use TOWNLIGHT_SAFETY_TEST_PG_URL or testcontainers, and skip cleanly without Docker. In Windows 1.13.0.3 this slice is included as an unpublished inspections-preview candidate; the Windows build has no standalone installer, and the released v0.1.1 predates the D20 slice; Safety backup and restore proof on the installed product is pending; it is not police records, and Maps (D37), case management, CAD/RMS, dispatch, CJI, and live LLM calls remain out of scope.

Agent-Ready Standard v1.0

Unreleased main implements the ForkCommons Agent-Ready Standard v1.0 at Level 3 (the released v0.1.1 and Windows 1.13.0.3 artifacts predate the Agent-Ready files, so install-manifest.json declares Level 0 for them). Discovery endpoints are /robots.txt, /llms.txt, and /api/v1/public/openapi.json. Operator policy is controlled by CIVICSAFETY_PUBLIC_AGENTS_ENABLED (default on), CIVICSAFETY_AI_TRAINING_ALLOWED (default off), CIVICSAFETY_DELEGATED_AGENTS_ENABLED (default off), CIVICSAFETY_AGENT_RATE_LIMIT_PER_MINUTE (default 60), and the CIVICSAFETY_AGENT_ACCESS_PATH sidecar. Operator controls are API-only on unreleased main and require the staff key (CIVICSAFETY_STAFF_API_KEY, X-CivicSafety-Staff-Key, X-CivicSafety-Role: staff). Agent Bearer tokens are blocked on the persisted safety workpaper routes, the D20 staff routes, operator controls, and API docs; D20 public routes follow the public-agent policy and rate limit. See docs/AGENT-API.md for the full route, policy, and MCP reference.

Documentation

- User Manual
- Architecture
- Agent API & Discovery Guide
- LLM Discovery File
- Landing Page
- Release Notes

License

Code: Apache-2.0. See LICENSE. Documentation: CC BY 4.0 (LICENSE-DOCS).
