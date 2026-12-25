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

## Architecture

![Townlight Safety architecture](docs/architecture-civicsafety.svg)

Townlight Safety is a module on top of Townlight Core. v0.1.1 is deterministic and local with optional workpaper persistence: no CJI ingestion, CAD/RMS integration, dispatch, enforcement, investigations, evidence workflows, legal advice, live LLM calls, or connector runtime is shipped.
