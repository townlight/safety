<a id="civicsafety-agent-notes"></a>

# Townlight Safety Agent Notes

Do not implement CJI ingestion, CAD/RMS integration, dispatch, enforcement, investigations, evidence workflows, legal advice, live LLM calls, or public-safety connectors in v0.1.1.

Use `townlight-core==1.3.0.dev4` and do not import from Townlight Core placeholder packages.

## D20 slice boundaries

- D20 covers approved public information, non-sensitive training records, and reviewed aggregate statistics only. It stays module-side: no Windows host wiring, staff screens, installer, Maps (D37), case management, police records, CAD/RMS, dispatch, CJI, or live LLM/AI calls.
- Every published revision requires a different named approver bound to its exact revision and SHA-256; self-approval is prohibited. Public output uses allowlists and never includes `internal_notes` or training `staff_id`.
- State changes append hash-chained audit events using `townlight_core.audit`; the PostgreSQL `civicsafety_d20_audit_events` table rejects UPDATE and DELETE.
- PostgreSQL storage uses Core's shared `source_approval` tables under `scope_id="safety-d20"` plus `civicsafety_d20_*` companion tables. Run Core migrations through head and `civicsafety.d20_pg.ensure_safety_schema` before use.
- PostgreSQL tests use `TOWNLIGHT_SAFETY_TEST_PG_URL` or testcontainers, and skip cleanly when neither is available locally. Trace PG tests carefully against both the SQLite store and the PostgreSQL SQL before relying on CI.

## CHECK TESTS TWICE RULE (Scott, Dec 10 2026) - every project, every agent, every time

Check every test twice before you run it, dispatch it, or build on it. Every time. No exceptions.
- Check 1: re-read the test against the code it tests. At each step: what process is running, what state exists, what happened just before (stops, restarts, in-memory vs saved state, timing, machine load).
- Check 2: confirm it another way before spending CI time, a long run, or money: a local run, a fixture test, or a written step-by-step trace.
- Only then run it. In your report, say what each check covered.
- Why: bad tests cost Scott time, usage, effort and money (Dec 10 2026: two rounds of hour-long CI exit runs failed only because of test mistakes a careful trace would have caught).
- Put this rule in every brief, handoff and prompt that you give to another agent.
