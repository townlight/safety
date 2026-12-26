  Parked foundation — outside the released Windows suite. This repository contains exploratory/support code, not a completed Townlight product. It is not installed or supported by Windows 1.8.1.1. Historical examples, package names and dependency pins below describe this foundation and must not be used as current suite installation instructions. Use the released Windows suite, current modules and acceptance limits.

Townlight Safety

Townlight Safety v0.1.1 ships the municipal public-safety administrative support foundation for Townlight: cited non-CJIS policy/SOP Q&A, training checklists, PIO draft support, aggregate public-statistics summaries, optional database-backed training/PIO workpapers, FastAPI runtime, public sample UI, docs, tests, browser QA, and release gates.

It is not a CAD/RMS integration, dispatch tool, enforcement workflow, investigative workflow, evidence system, CJI ingestion path, legal advice engine, live LLM runtime, or public-safety connector.

Install:

    python -m pip install -e ".[dev]"
    python -m uvicorn civicsafety.main:app --host 127.0.0.1 --port 8143

Townlight Safety v0.1.1 is pinned to townlight-core==1.3.0.dev4.

Optional workpaper persistence is available with CIVICSAFETY_WORKPAPER_DB_URL. Set it to a SQLAlchemy database URL to store generated non-CJI training checklists and PIO drafts for later supervisor/PIO review. If unset, POST endpoints remain stateless and retrieval endpoints return an actionable setup message.

D20 slice (module-side only): approved public information, non-sensitive training records, and reviewed aggregate statistics require a different named approver (police records clerk or local admin) for one exact revision and SHA-256 before publication; only approved published revisions appear on /api/v1/civicsafety/d20/public, and named retraction hides them again. Private internal_notes and training staff_id never appear publicly. Training-record and aggregate-statistics inputs that look like CJI (explicit CJI/criminal-history or case-identifier terms) are refused on save with a CJI is excluded message and nothing is stored or audited; this is a conservative refusal rule, not a full CJI classifier. Every state change appends a hash-chained audit event. Storage is PostgreSQL via CIVICSAFETY_D20_DB_URL (Core source_approval scope safety-d20 plus civicsafety_d20_* companion tables) or SQLite via CIVICSAFETY_D20_SQLITE_PATH; civicsafety.migrate_sqlite_to_pg.migrate copies SQLite into PostgreSQL idempotently. Module-side bearer tokens come from CIVICSAFETY_D20_PRINCIPALS until spine S1 injects host identity. PostgreSQL tests use TOWNLIGHT_SAFETY_TEST_PG_URL or testcontainers, and skip cleanly without Docker. This slice is not wired into the Windows host, has no staff screens or installer, and leaves Maps (D37), case management, police records, CAD/RMS, dispatch, CJI, and live LLM calls out of scope.

License

Code: Apache-2.0. See LICENSE. Documentation: CC BY 4.0 (LICENSE-DOCS).
