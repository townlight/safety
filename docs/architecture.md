<a id="civicsafety-architecture"></a>

# Townlight Safety Architecture

Unreleased `main` (Townlight Safety 0.1.1) is a deterministic FastAPI module over Townlight Core (`townlight-core==1.3.0.dev7`); the released `v0.1.1` artifacts were built against `civiccore==0.3.0` and predate the D20 slice, workpaper persistence, and the Agent-Ready surface. It provides non-CJIS public-safety administrative support while explicitly avoiding CAD/RMS integration, dispatch, enforcement, investigations, evidence workflows, and other high-risk decision surfaces.

![Townlight Safety architecture](architecture-civicsafety.svg)

```mermaid
flowchart LR
  Staff["Public-safety administrative staff"] --> API["Townlight Safety FastAPI runtime"]
  API --> Core["Townlight Core 1.3.0.dev7"]
  API --> Workpapers["Optional persisted training and PIO workpapers"]
  API --> D20["D20 approved public information store"]
  API --> AgentReady["Agent-Ready discovery, policy, MCP, and audit"]
  API -. excluded .-> External["CJI, CAD/RMS, dispatch, investigations, evidence, live LLM calls"]
```

## Shipped (module package)

- Non-CJIS policy/SOP answer drafts with citations.
- Training checklist scaffolds for supervisor review.
- PIO-reviewed public-information drafts.
- Aggregate public-statistics summaries.
- Optional SQLAlchemy workpaper persistence for training/PIO drafts (`CIVICSAFETY_WORKPAPER_DB_URL`) with staff-key protection on all four persisted routes when the database is configured (`CIVICSAFETY_STAFF_API_KEY`, `X-CivicSafety-Staff-Key`, `X-CivicSafety-Role: staff`) (unreleased `main` only; the Windows 1.13.0.3 build persists workpapers without staff-key protection, and released `v0.1.1` predates persistence).
- D20 slice (unreleased `main` and Windows 1.13.0.3 build; not in released `v0.1.1`): approved public information, non-sensitive training records, and reviewed aggregate statistics stored in PostgreSQL (Core `source_approval` scope `safety-d20` plus `civicsafety_d20_*` companion tables) or SQLite, with a SQLite-to-PostgreSQL migrator. Every published revision needs a different named approver bound to its exact revision and SHA-256; self-approval is prohibited; drafts, approval-only revisions, retracted releases, `internal_notes`, and training `staff_id` never appear publicly. Training-record and aggregate-statistics inputs that look like CJI are refused on save with a `CJI is excluded: ...` message and write no record or audit row; this is a conservative refusal rule, not a full CJI classifier. Every state change appends a hash-chained audit event built on `townlight_core.audit`; PostgreSQL rejects UPDATE and DELETE on the Safety audit table and enforces the approval and active-release constraints.
- Public sample UI and release gates.

## Agent-Ready Standard v1.0 (Unreleased `main`)

Unreleased `main` mounts the ForkCommons Agent-Ready Standard v1.0 surface at Level 3 (the released `v0.1.1` and Windows 1.13.0.3 artifacts predate the Agent-Ready files and are declared Level 0):

```mermaid
flowchart TD
  Request["Incoming HTTP request"] --> HumanGate["Human-only gate: block tl_agent_ tokens on non-public routes"]
  Request --> Exempt["/health, /robots.txt: exempt from public policy and rate limit"]
  HumanGate --> PolicyGate["Public policy + rate-limit gate (discovery and public routes only)"]
  PolicyGate --> Discovery["/llms.txt, /api/v1/public/openapi.json"]
  PolicyGate --> Public["Public routes: /, /civicsafety, policy-answer, public-stats, d20/public"]
  HumanGate --> AgentRoutes["/api/v1/agent/policy, /tokens, /audit, /mcp (skip public policy gate)"]
  AgentRoutes --> Store["AgentAccessStore sidecar (civicsafety.json)"]
  AgentRoutes --> StaffKey["Staff key: CIVICSAFETY_STAFF_API_KEY, X-CivicSafety-Role: staff"]
  HumanGate --> Workpapers["Persisted workpaper routes: staff key when CIVICSAFETY_WORKPAPER_DB_URL is set"]
  HumanGate --> D20Staff["D20 staff routes: CIVICSAFETY_D20_PRINCIPALS bearer tokens"]
```

- Discovery: `/robots.txt`, `/llms.txt`, `/api/v1/public/openapi.json`.
- Policy: `CIVICSAFETY_PUBLIC_AGENTS_ENABLED`, `CIVICSAFETY_AI_TRAINING_ALLOWED`, `CIVICSAFETY_DELEGATED_AGENTS_ENABLED`, `CIVICSAFETY_AGENT_RATE_LIMIT_PER_MINUTE`, `CIVICSAFETY_AGENT_ACCESS_PATH`.
- Operator controls: API-only on unreleased `main`, staff-key authenticated.
- Delegated agents: scoped `tl_agent_...` Bearer tokens with the `safety_health` MCP tool.
- Human-only gates: persisted safety workpaper routes, D20 staff routes, operator controls, and API docs are blocked for agent Bearer tokens; D20 public routes follow the public-agent policy and rate limit.

## Windows candidate (unpublished)

- Townlight Safety 0.1.1 is an unpublished `inspections-preview` candidate included in Townlight for Windows 1.13.0.3 (not in Windows 1.13.0.2). The Windows host wires the D20 slice with a staff screen in the signed installer build (pinned `townlight/safety` at `ddd525604f1a345eeb11911f142894b25efb62fd`). It has no standalone installer or release, and Safety backup and restore proof on the installed product is pending. It is not police records, and it makes no live AI or LLM calls.

## Not Shipped

- Standalone release or installer for the D20 slice; Windows 1.13.0.3 includes it only as an unpublished `inspections-preview` candidate.
- Maps (D37) or other host UI beyond the Safety staff screen.
- Case management and police records.
- CJI ingestion or exposure.
- CAD/RMS integration.
- Dispatch, enforcement, investigations, or evidence workflows.
- Legal advice.
- Live public-safety connectors.
- Live LLM or AI calls.
