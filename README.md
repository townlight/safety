> **Unpublished candidate — included in Townlight for Windows 1.13.0.3.** Townlight Safety 0.1.1 is an unpublished `inspections-preview` candidate included in Windows 1.13.0.3 (not in Windows 1.13.0.2). It has no standalone release, is not police records, and Safety backup and restore proof on the installed product is pending. It excludes criminal-justice information (CJI), CAD/RMS, dispatch, case management and Maps, and makes no live AI or LLM calls. The module-side details, package names and dependency pins below describe the Safety module itself; for the Windows suite, see the [Windows Safety guide](https://github.com/townlight/townlight/blob/main/docs/windows-safety.md) and the [released Windows suite, current modules and acceptance limits](https://townlight.github.io/versions.html).

<a id="civicsafety"></a>

# Townlight Safety

Townlight Safety is an unpublished candidate, not ready for production, for public-safety administrative support such as SOP answers, training and public information drafts. [A Fork Commons project](https://forkcommons.org/townlight.html#parked-prototypes-not-in-the-windows-release).

Townlight Safety v0.1.1 ships the municipal public-safety administrative support foundation for Townlight: cited non-CJIS policy/SOP Q&A, training checklists, PIO draft support, aggregate public-statistics summaries, optional database-backed training/PIO workpapers, FastAPI runtime, public sample UI, docs, tests, browser QA, and release gates.

It is not a CAD/RMS integration, dispatch tool, enforcement workflow, investigative workflow, evidence system, CJI ingestion path, legal advice engine, live LLM runtime, or public-safety connector.

Install:

```bash
python -m pip install -e ".[dev]"
python -m uvicorn civicsafety.main:app --host 127.0.0.1 --port 8143
```

Townlight Safety v0.1.1 is pinned to `townlight-core==1.3.0.dev4`.

Optional workpaper persistence is available with `CIVICSAFETY_WORKPAPER_DB_URL`. Set it to a SQLAlchemy database URL to store generated non-CJI training checklists and PIO drafts for later supervisor/PIO review. If unset, POST endpoints remain stateless and retrieval endpoints return an actionable setup message.

## D20 slice

This repository now includes the first module-side D20 slice for approved public information, non-sensitive training records, and reviewed aggregate statistics. Each record is a draft until a different named approver (police records clerk or local admin) approves one exact revision and its SHA-256; only an approved revision with a named publication receipt can appear in the public output, and a named retraction hides it again. Drafts, approvals without publication, private `internal_notes`, and training `staff_id` never appear publicly. Training-record and aggregate-statistics inputs that look like CJI (explicit CJI/criminal-history or case-identifier terms, record-system names, or personal identifiers) are refused on save with a `CJI is excluded: ...` message and nothing is stored or audited; this is a conservative refusal rule, not a full CJI classifier. Every state change appends a hash-chained audit event using Townlight Core audit primitives.

- Storage: PostgreSQL (`CIVICSAFETY_D20_DB_URL`, using Core's shared `source_approval` tables under `scope_id="safety-d20"` plus `civicsafety_d20_*` companion tables created by `civicsafety.d20_pg.ensure_safety_schema`) or SQLite (`CIVICSAFETY_D20_SQLITE_PATH`). `civicsafety.migrate_sqlite_to_pg.migrate` copies a SQLite store into PostgreSQL idempotently without recomputing digests.
- Staff identity: module-side bearer tokens from `CIVICSAFETY_D20_PRINCIPALS` until spine S1 injects host identity. Tokens are never logged.
- Endpoints under `/api/v1/civicsafety/d20`: staff `POST /items`, `GET /items`, `GET /items/{id}`, `POST /items/{id}/edit`, `POST /items/{id}/approve`, `POST /items/{id}/publish`, `POST /items/{id}/retract`, `GET /items/{id}/audit`, `GET /audit/verify`; public `GET /public` and `GET /public/{id}` (no auth, approved published snapshots only).
- PostgreSQL tests use `TOWNLIGHT_SAFETY_TEST_PG_URL` or a testcontainers PostgreSQL container, and skip with one clear reason when neither is available (no Docker locally).

Limits: the D20 slice is the Safety module-side store for approved public information, training records and aggregate statistics. In Windows 1.13.0.3 it is included as an unpublished `inspections-preview` candidate; it has no standalone installer or release, and Safety backup and restore proof on the installed product is pending. It is not police records, and Maps (D37), case management, CAD/RMS, dispatch, CJI ingestion, and live LLM/AI calls remain out of scope.

## License

Code: Apache-2.0. See [LICENSE](LICENSE).
Documentation: CC BY 4.0 ([LICENSE-DOCS](LICENSE-DOCS)).
