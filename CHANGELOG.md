# Changelog

## [Unreleased]

### Added

- Module-side D20 slice for approved public information, non-sensitive training records, and reviewed aggregate statistics.
  - SQLite store (`civicsafety.d20`) and PostgreSQL store (`civicsafety.d20_pg`) on Townlight Core's shared `source_approval` tables under `scope_id="safety-d20"` with companion `civicsafety_d20_items`, `civicsafety_d20_releases`, and append-only `civicsafety_d20_audit_events` tables.
  - Idempotent SQLite-to-PostgreSQL migration (`civicsafety.migrate_sqlite_to_pg.migrate`) that copies revisions, approvals, links, releases, and audit events without recomputing digests or hashes.
  - Named-approver publication: a different named approver must approve the exact revision and SHA-256; self-approval is prohibited; drafts, approval-only revisions, retracted releases, `internal_notes`, and training `staff_id` never appear in public output.
  - Hash-chained audit events for create, edit, approve, publish, and retract using `townlight_core.audit`; PostgreSQL rejects UPDATE and DELETE on the Safety audit table.
  - FastAPI router at `/api/v1/civicsafety/d20` with module-side bearer principals (`CIVICSAFETY_D20_PRINCIPALS`) and storage via `CIVICSAFETY_D20_DB_URL` or `CIVICSAFETY_D20_SQLITE_PATH`; public routes serve approved snapshots without auth.
  - PostgreSQL integration tests using `TOWNLIGHT_SAFETY_TEST_PG_URL` or a testcontainers PostgreSQL container, skipping cleanly when neither is available.
- In Windows 1.13.0.3 the Windows host wires this slice as an unpublished `inspections-preview` candidate with a staff screen in the signed installer build; it has no standalone installer or release, and Safety backup and restore proof on the installed product is pending. It is not police records, and Maps (D37), case management, CAD/RMS, dispatch, CJI ingestion, or live LLM/AI calls remain out of scope.
- ForkCommons Agent-Ready Standard v1.0 surface on unreleased main: `install-manifest.json`, `docs/AGENT-API.md`, `docs/llms.txt`, `/robots.txt`, `/api/v1/public/openapi.json`, and operator-gated `/api/v1/agent/mcp`.
- Staff-key protection for persisted training-checklist and PIO-draft workpaper routes when `CIVICSAFETY_WORKPAPER_DB_URL` is configured (`CIVICSAFETY_STAFF_API_KEY` with `X-CivicSafety-Staff-Key` and `X-CivicSafety-Role` headers) (unreleased `main` only; the Windows 1.13.0.3 build does not protect these writes and released `v0.1.1` predates workpaper persistence).
- Optional SQLAlchemy-backed non-CJI training checklist and PIO draft workpaper persistence behind `CIVICSAFETY_WORKPAPER_DB_URL`, with retrieval endpoints and actionable setup errors (unreleased `main` and Windows 1.13.0.3 build only; not in the published `v0.1.1` artifacts).
- Human-only gate metadata for D20 staff routes (`CIVICSAFETY_D20_PRINCIPALS` bearer principals) and the persisted workpaper routes.

### Changed

- Bumped the Townlight Core pin to `townlight-core==1.3.0.dev6` and raised the FastAPI lower bound to `fastapi>=0.135.0,<1.0.0`.
- Hardened Agent-Ready middleware to strip odd `root_path` values literally so the public OFF switch and rate limit stay fail-closed; the public policy and rate-limit checks now apply to every public agent read route instead of an allow-list.
- Install instructions now install the pinned Townlight Core git commit before the editable install (Townlight Core is not published on PyPI).
- Request text fields (including D20 staff request models and nested statistics) reject unpaired UTF-8 surrogates with 422; empty `CIVICSAFETY_WORKPAPER_DB_URL` is treated as unset; invalid database URLs or database errors on persisted routes return an actionable 503.
- Request validation errors now sanitize dictionary keys and replace non-finite floats (`NaN`, `Infinity`) with text, so malformed JSON such as `{"\ud800": 1}` and `{"question": NaN}` returns 422 instead of 500; raw invalid UTF-8 request bodies return 400.
- Text fields and path IDs reject NUL (`\x00`) characters with 422.
- D20 revision numbers above the PostgreSQL integer ceiling (`2147483647`) are refused with 422 instead of a SQLite overflow 500 on public get, staff get, edit, approve, publish, and retract.
- Training-checklist `staff_id` and PIO-draft `topic` longer than 255 characters are refused with 422 instead of a PostgreSQL truncation 503 (whether or not workpaper persistence is configured).
- Corrected docs and manifest wording: workpaper persistence exists in the Windows 1.13.0.3 `inspections-preview` candidate (without staff-key protection) and on unreleased `main` (behind the staff key); the manifest notes the `v0.1.1` wheel's `civiccore==0.3.0` requirement and describes a source-checkout install in `signature_note` while keeping the install commands directly runnable.
- D20 storage failures (invalid database URL, unreachable PostgreSQL, SQLite errors) return an actionable 503 instead of 500.
- PostgreSQL D20 tests fail instead of silently skipping in CI when `TOWNLIGHT_SAFETY_TEST_REQUIRE_PG=1`.
- `install-manifest.json` and docs now name the three distinct `0.1.1` forms (GitHub release `v0.1.1`, Windows 1.13.0.3 unpublished candidate, unreleased `main`) and record the `v0.1.1` release download URL and checksum.
- Clarified that staff-key protection for persisted safety workpaper routes is unreleased `main` only, the Windows 1.13.0.3 build does not protect those writes, and released `v0.1.1` predates workpaper persistence; updated the architecture diagram to v0.1.1 and split MCP from operator controls in the user-manual diagram.
- Pinned GitHub Actions in `verify.yml` to commit SHAs and added an `agent-manifest` CI job that validates `install-manifest.json` and runs the Agent-Ready regression tests.
- Updated README, user manual, architecture docs, landing page, and `AGENTS.md` for the Agent-Ready surface and current Core pin.
- Removed the hardcoded WindowsApps Python fallback from `scripts/verify-release.sh`.

## [0.1.1] - 2026-04-28

License note: versions already released keep the license they shipped with (AGPL-3.0-only); new versions are Apache-2.0 for code and CC BY 4.0 for documents.

Note: the published `v0.1.1` wheel and sdist contain only the runtime foundation helpers; the D20 slice, workpaper persistence, staff-key protection, and Agent-Ready surface listed under Unreleased landed after the release.

### Changed

- Dependency-alignment release: moved CivicSafety to `civiccore==0.3.0` while preserving the existing v0.1.0 runtime foundation behavior.
- Updated CI, verification gates, package metadata, docs, runtime tests, landing page, and public UI labels for the v0.1.1 release.

## [0.1.0] - 2026-04-27

### Added

- CivicSafety runtime foundation with FastAPI health, root, public UI, and deterministic API endpoints.
- Non-CJIS policy/SOP Q&A, training checklist, PIO draft, and aggregate public-statistics helpers.
- Professional docs, browser QA artifacts, GitHub community templates, placeholder-import gate, release gate, and package build.
