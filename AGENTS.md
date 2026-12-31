<a id="civicsafety-agent-notes"></a>

# Townlight Safety Agent Notes

Do not implement CJI ingestion, CAD/RMS integration, dispatch, enforcement, investigations, evidence workflows, legal advice, live LLM calls, or public-safety connectors in v0.1.1.

Use `townlight-core==1.3.0.dev6` and do not import from Townlight Core placeholder packages.

## D20 slice boundaries

- D20 covers approved public information, non-sensitive training records, and reviewed aggregate statistics only. In Windows 1.13.0.3 the Windows host wires the D20 slice as an unpublished `inspections-preview` candidate with a staff screen in the signed installer build; it has no standalone installer or release, and Safety backup and restore proof on the installed product is pending. It is not police records, and Maps (D37), case management, CAD/RMS, dispatch, CJI, or live LLM/AI calls remain out of scope.
- Every published revision requires a different named approver bound to its exact revision and SHA-256; self-approval is prohibited. Public output uses allowlists and never includes `internal_notes` or training `staff_id`.
- State changes append hash-chained audit events using `townlight_core.audit`; the PostgreSQL `civicsafety_d20_audit_events` table rejects UPDATE and DELETE.
- PostgreSQL storage uses Core's shared `source_approval` tables under `scope_id="safety-d20"` plus `civicsafety_d20_*` companion tables. Run Core migrations through head and `civicsafety.d20_pg.ensure_safety_schema` before use.
- PostgreSQL tests use `TOWNLIGHT_SAFETY_TEST_PG_URL` or testcontainers, and skip cleanly when neither is available locally. Trace PG tests carefully against both the SQLite store and the PostgreSQL SQL before relying on CI.

## Agent-Ready wiring

Agent-Ready wiring lives in `civicsafety/agent_ready.py` (mounted at the end of `civicsafety/main.py`). Keep `install-manifest.json`, `docs/AGENT-API.md`, and the generated `docs/llms.txt` in sync with the runtime routes, policy environment variables (`CIVICSAFETY_*`), and staff-key gates. All four persisted training-checklist and PIO-draft routes keep the conditional staff-key dependency (`CIVICSAFETY_STAFF_API_KEY`, `X-CivicSafety-Staff-Key`, `X-CivicSafety-Role: staff`) when `CIVICSAFETY_WORKPAPER_DB_URL` is configured; without the database variable the POST routes remain stateless and public and the GET routes return `503` persistence guidance. D20 staff routes stay human-only with `CIVICSAFETY_D20_PRINCIPALS` bearer tokens; D20 public routes are public routes under the public-agent policy and rate limit. Agent Bearer tokens must stay blocked on the persisted safety workpaper routes, D20 staff routes, operator controls, and API docs.

## CHECK TESTS TWICE RULE (Scott, Dec 10 2026) - every project, every agent, every time

Check every test twice before you run it, dispatch it, or build on it. Every time. No exceptions.
- Check 1: re-read the test against the code it tests. At each step: what process is running, what state exists, what happened just before (stops, restarts, in-memory vs saved state, timing, machine load).
- Check 2: confirm it another way before spending CI time, a long run, or money: a local run, a fixture test, or a written step-by-step trace.
- Only then run it. In your report, say what each check covered.
- Why: bad tests cost Scott time, usage, effort and money (Dec 10 2026: two rounds of hour-long CI exit runs failed only because of test mistakes a careful trace would have caught).
- Put this rule in every brief, handoff and prompt that you give to another agent.
