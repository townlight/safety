<a id="civicsafety-user-manual"></a>

# Townlight Safety User Manual

## Non-Technical Staff

Townlight Safety helps public-safety administrative staff prepare cited non-CJIS policy/SOP answers, build training checklists, draft PIO updates, summarize aggregate public statistics, and optionally save training/PIO workpapers for later supervisor review.

Supervisors and PIO staff remain responsible for every answer, checklist, statistic, and public draft. Townlight Safety does not ingest CJI, connect to CAD/RMS, support dispatch, investigate cases, drive enforcement, manage evidence, provide legal advice, or replace public-safety systems of record.

## IT / Technical

Install with:

```bash
python -m pip install -e ".[dev]"
python -m uvicorn civicsafety.main:app --host 127.0.0.1 --port 8143
```

Runtime dependency: `townlight-core==1.3.0.dev4`.

Primary endpoints:

- `GET /health` - service and Townlight Core version.
- `GET /civicsafety` - public sample UI.
- `POST /api/v1/civicsafety/policy-answer` - cited non-CJIS policy/SOP answer draft.
- `POST /api/v1/civicsafety/training-checklist` - supervisor-reviewed training checklist.
- `GET /api/v1/civicsafety/training-checklist/{checklist_id}` - persisted training checklist retrieval when configured.
- `POST /api/v1/civicsafety/pio-draft` - PIO-reviewed public update draft.
- `GET /api/v1/civicsafety/pio-draft/{draft_id}` - persisted PIO draft retrieval when configured.
- `POST /api/v1/civicsafety/public-stats` - aggregate public-statistics summary.

Optional persistence is controlled by `CIVICSAFETY_WORKPAPER_DB_URL`. Store only non-CJI administrative training/PIO workpapers. Do not point this module at CAD/RMS, dispatch, evidence, or investigative data stores.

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

In Windows 1.13.0.3 this slice is wired into the `inspections-preview` build of the signed Windows installer as an unpublished candidate, with a staff screen in the Windows host. It is not in Windows 1.13.0.2, has no standalone installer or release, and Safety backup and restore proof on the installed product is pending. It is not police records, and it does not add CJI, CAD/RMS, dispatch, case management, Maps (D37), or live LLM/AI calls.

## Architecture

![Townlight Safety architecture](docs/architecture-civicsafety.svg)

Townlight Safety is a module on top of Townlight Core. v0.1.1 is deterministic and local with optional workpaper persistence: no CJI ingestion, CAD/RMS integration, dispatch, enforcement, investigations, evidence workflows, legal advice, live LLM calls, or connector runtime is shipped.
