<a id="civicsafety-user-manual"></a>

# Townlight Safety User Manual

## Non-Technical Staff

Townlight Safety helps public-safety administrative staff prepare cited non-CJIS policy/SOP answers, build training checklists, draft PIO updates, summarize aggregate public statistics, and optionally save training/PIO workpapers for later supervisor review (saving workpapers is available in the Windows 1.13.0.3 `inspections-preview` candidate without staff-key protection, and on unreleased `main` behind the staff key; the released `v0.1.1` artifacts predate workpaper persistence).

Supervisors and PIO staff remain responsible for every answer, checklist, statistic, and public draft. Townlight Safety does not ingest CJI, connect to CAD/RMS, support dispatch, investigate cases, drive enforcement, manage evidence, provide legal advice, or replace public-safety systems of record.

## IT / Technical

Install with:

```bash
python -m pip install "git+https://github.com/townlight/core.git@90b54c3c56205173c70246b195e1f9bd1f5bd2a1"
python -m pip install -e ".[dev]"
python -m uvicorn civicsafety.main:app --host 127.0.0.1 --port 8143
```

Runtime dependency on unreleased `main`: Townlight Core `townlight-core==1.3.0.dev6`; the released `v0.1.1` wheel was built against `civiccore==0.3.0`. Townlight Core is not published on PyPI, so install the pinned Core commit from GitHub before the editable install.

Primary endpoints:

- `GET /health` - service and Townlight Core version.
- `GET /civicsafety` - public sample UI.
- `POST /api/v1/civicsafety/policy-answer` - cited non-CJIS policy/SOP answer draft.
- `POST /api/v1/civicsafety/training-checklist` - supervisor-reviewed training checklist.
- `GET /api/v1/civicsafety/training-checklist/{checklist_id}` - persisted training checklist retrieval when configured.
- `POST /api/v1/civicsafety/pio-draft` - PIO-reviewed public update draft.
- `GET /api/v1/civicsafety/pio-draft/{draft_id}` - persisted PIO draft retrieval when configured.
- `POST /api/v1/civicsafety/public-stats` - aggregate public-statistics summary.

Optional persistence is controlled by `CIVICSAFETY_WORKPAPER_DB_URL`. Store only non-CJI administrative training/PIO workpapers. Do not point this module at CAD/RMS, dispatch, evidence, or investigative data stores. On unreleased `main`, when `CIVICSAFETY_WORKPAPER_DB_URL` is configured, all four persisted routes require the staff key (`X-CivicSafety-Staff-Key` matching `CIVICSAFETY_STAFF_API_KEY`) with `X-CivicSafety-Role: staff`; an unconfigured staff key returns `503`, and a missing/wrong role or key returns `403`. Without the database variable the POST routes remain stateless and public and the GET routes return actionable `503` persistence guidance. The released `v0.1.1` artifacts predate workpaper persistence, and the Windows 1.13.0.3 build does not protect these writes with a staff key; staff-key protection is unreleased `main` only.

### D20 approved public information slice

The D20 slice stores three kinds of non-sensitive records: approved public information, non-sensitive training records, and reviewed aggregate statistics. Every record starts as a draft. A different named approver holding the `police-records-clerk` or `local-admin` role must approve the exact revision and SHA-256; the same person who authored a revision cannot approve it. Publication records a named publisher and target, and only approved, published, non-retracted revisions are returned by the public routes. A named approver can retract a release with a reason. `internal_notes` and training `staff_id` stay private and never appear in public output. Training-record and aggregate-statistics inputs that look like CJI (explicit CJI/criminal-history or case-identifier terms, record-system names, or personal identifiers) are refused on save with a `CJI is excluded: ...` message and nothing is stored or audited; this is a conservative refusal rule, not a full CJI classifier. Create, edit, approve, publish, and retract each append one hash-chained audit event.

- `POST /api/v1/civicsafety/d20/items` - create a draft (`public_information`, `training_record`, or `aggregate_statistics`).
- `GET /api/v1/civicsafety/d20/items` and `GET /api/v1/civicsafety/d20/items/{id}` - staff view (optional `?revision=`).
- `POST /api/v1/civicsafety/d20/items/{id}/edit` - append a new draft revision using `expected_revision`.
- `POST /api/v1/civicsafety/d20/items/{id}/approve` - named approver approves an exact `expected_revision` and `expected_sha256`.
- `POST /api/v1/civicsafety/d20/items/{id}/publish` - named approver publishes an approved revision.
- `POST /api/v1/civicsafety/d20/items/{id}/retract` - named approver retracts a release with a `reason`.
- `GET /api/v1/civicsafety/d20/items/{id}/audit` and `GET /api/v1/civicsafety/d20/audit/verify` - staff or `read-only-auditor` audit trail and chain verification.
- `GET /api/v1/civicsafety/d20/public` and `GET /api/v1/civicsafety/d20/public/{id}` - public approved snapshots (no auth).

Storage and identity are environment variables:

- `CIVICSAFETY_D20_DB_URL` - PostgreSQL URL; requires Townlight Core migrations through head (`townlight_core.migrations.runner.upgrade_to_head`) plus `civicsafety.d20_pg.ensure_safety_schema`. Uses Core's shared `source_approval` tables under `scope_id="safety-d20"` and companion `civicsafety_d20_*` tables, including an append-only audit table.
- `CIVICSAFETY_D20_SQLITE_PATH` - local SQLite D20 store used when no PostgreSQL URL is set. `civicsafety.migrate_sqlite_to_pg.migrate(sqlite_path, engine)` copies it into PostgreSQL idempotently.
- `CIVICSAFETY_D20_PRINCIPALS` - JSON object mapping bearer tokens to `{"actor_id", "display_name", "roles"}` for module-side staff auth until spine S1 injects host identity. Unset means staff routes return an actionable 503; missing or unknown tokens return 401; tokens are never logged.

In Windows 1.13.0.3 this slice is wired into the `inspections-preview` build of the signed Windows installer as an unpublished candidate, with a staff screen in the Windows host. It is not in Windows 1.13.0.2, the Windows build has no standalone installer, and the released `v0.1.1` predates the D20 slice; Safety backup and restore proof on the installed product is pending. It is not police records, and it does not add CJI, CAD/RMS, dispatch, case management, Maps (D37), or live LLM/AI calls.

## Agent-Ready Access (Unreleased `main`)

### Non-Technical Overview

Unreleased `main` adds a published discovery surface for automated assistants and search crawlers: `/robots.txt`, `/llms.txt`, and `/api/v1/public/openapi.json`. Public agent access is on by default and can be turned off by an operator; AI training crawlers and delegated operator agents are off by default. Operator controls are currently API-only on unreleased `main`; a dedicated Agent Access panel is pending.

### Technical

- Policy environment variables: `CIVICSAFETY_PUBLIC_AGENTS_ENABLED` (default `true`), `CIVICSAFETY_AI_TRAINING_ALLOWED` (default `false`), `CIVICSAFETY_DELEGATED_AGENTS_ENABLED` (default `false`), `CIVICSAFETY_AGENT_RATE_LIMIT_PER_MINUTE` (default `60`), and `CIVICSAFETY_AGENT_ACCESS_PATH`.
- Operator controls: `/api/v1/agent/policy`, `/api/v1/agent/tokens`, `/api/v1/agent/audit` require the `X-CivicSafety-Staff-Key` staff key (`CIVICSAFETY_STAFF_API_KEY`) with `X-CivicSafety-Role: staff`.
- Delegated agents: when enabled, scoped `tl_agent_...` Bearer tokens call `POST /api/v1/agent/mcp` (JSON-RPC 2.0) with the `safety_health` tool.
- Human-only gates: agent Bearer tokens are blocked on the persisted safety workpaper routes, the D20 staff routes, operator controls, and API docs. D20 public routes follow the public-agent policy and rate limit; D20 staff identity keeps using `CIVICSAFETY_D20_PRINCIPALS` bearer tokens.
- Full reference: [docs/AGENT-API.md](docs/AGENT-API.md) and [docs/llms.txt](docs/llms.txt).

### Architecture

```mermaid
flowchart LR
  Client["Human visitor or agent client"] --> Discovery["Discovery: /robots.txt, /llms.txt, /api/v1/public/openapi.json"]
  Client --> Public["Public routes: /, /civicsafety, policy-answer, public-stats, d20/public"]
  Client --> AgentAPI["Operator controls: /api/v1/agent/policy, tokens, audit"]
  Client --> MCP["MCP: /api/v1/agent/mcp (agent Bearer token)"]
  Discovery --> Policy["AgentAccessStore sidecar policy + rate limit"]
  Public --> Policy
  AgentAPI --> StaffKey["Staff key: CIVICSAFETY_STAFF_API_KEY"]
  MCP --> Policy
  Public --> Safety["Townlight Safety API"]
  Safety --> Core["Townlight Core 1.3.0.dev6"]
  Safety --> DB["Optional training/PIO workpaper DB"]
  Safety --> D20["D20 approved public information store (SQLite/PostgreSQL)"]
```

## Architecture

![Townlight Safety architecture](docs/architecture-civicsafety.svg)

```mermaid
flowchart LR
  Staff["Public-safety administrative staff"] --> API["Townlight Safety FastAPI runtime"]
  API --> Core["Townlight Core 1.3.0.dev6"]
  API --> Workpapers["Optional persisted training and PIO workpapers"]
  API --> D20["D20 approved public information store"]
  API --> AgentReady["Agent-Ready discovery, policy, MCP, and audit"]
  API -. excluded .-> External["CJI, CAD/RMS, dispatch, investigations, evidence, live LLM calls"]
```

Townlight Safety is a module on top of Townlight Core. Unreleased `main` (version 0.1.1) is deterministic and local with optional workpaper persistence; the released `v0.1.1` artifacts predate workpaper persistence, the D20 slice, and the Agent-Ready surface. No CJI ingestion, CAD/RMS integration, dispatch, enforcement, investigations, evidence workflows, legal advice, live LLM calls, or connector runtime is shipped.
