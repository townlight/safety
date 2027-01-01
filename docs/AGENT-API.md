# Townlight Safety Agent API & Discovery Guide

Townlight Safety implements the [ForkCommons Agent-Ready Standard v1.0](https://github.com/forkcommons/.github/blob/main/docs/AGENT-READY-STANDARD.md).

- **Released `v0.1.1` and Windows 1.13.0.3 candidate:** Level 0. The GitHub release [`v0.1.1`](https://github.com/townlight/safety/releases/tag/v0.1.1) (2026-04-28, wheel and sdist) predates the D20 slice, workpaper persistence, staff-key protection, and Agent-Ready files. Townlight Safety 0.1.1 is also an unpublished `inspections-preview` candidate included in the signed Windows 1.13.0.3 MSI (no standalone installer; D20 and workpaper persistence without staff-key protection). Neither has the Agent-Ready surface, so `install-manifest.json` declares `agent_readiness_level: 0`.
- **Unreleased `main` (Townlight Safety 0.1.1 + Townlight Core 1.3.0.dev6):** Level 3. Adds runtime discovery endpoints (`/robots.txt`, `/llms.txt`, `/api/v1/public/openapi.json`), operator-managed public-agent policy and rate limits, scoped delegated Bearer tokens, the `POST /api/v1/agent/mcp` JSON-RPC endpoint, and the persisted agent audit log.

> **Operator control surface status on unreleased `main`:** The Level 3 operator controls are exposed as authenticated operator API routes (`/api/v1/agent/policy`, `/api/v1/agent/tokens`, `DELETE /api/v1/agent/tokens/{id}`, `/api/v1/agent/audit`) secured by the staff-key contract (`X-CivicSafety-Staff-Key` matching `CIVICSAFETY_STAFF_API_KEY` plus `X-CivicSafety-Role: staff`; unconfigured staff key returns `503`, wrong role or missing/invalid staff key returns `403`). A dedicated Agent Access UI panel or CLI command is pending; the API routes are the complete control surface today.

## Default Operator Policy

| Control | Default | Environment Variable | Invalid/Typo Behavior |
| :--- | :--- | :--- | :--- |
| Public live-agent read access (`ai-input`) | **ON** (`true`) | `CIVICSAFETY_PUBLIC_AGENTS_ENABLED` | Fails closed to `false` (warning logged) |
| AI model training crawlers (`ai-train`) | **OFF** (`false`) | `CIVICSAFETY_AI_TRAINING_ALLOWED` | Fails closed to `false` (warning logged) |
| Delegated operator agents (Bearer + MCP) | **OFF** (`false`) | `CIVICSAFETY_DELEGATED_AGENTS_ENABLED` | Fails closed to `false` (warning logged) |
| Public/MCP rate limit (per client IP or token/min) | `60` (`1..=600`) | `CIVICSAFETY_AGENT_RATE_LIMIT_PER_MINUTE` | Falls back to `60` (warning logged) |
| Agent Access sidecar path | Platform default (see below) | `CIVICSAFETY_AGENT_ACCESS_PATH` | Overrides profile/testing defaults |

The sidecar path resolves in this order: `CIVICSAFETY_AGENT_ACCESS_PATH`, `TOWNLIGHT_PROFILE_ROOT/agent-access/civicsafety.json`, a per-process temporary file when `CIVICSAFETY_TESTING=1`, `%LOCALAPPDATA%\CivicSuite\agent-access\civicsafety.json` on Windows, and `~/.local/state/townlight/agent-access/civicsafety.json` on Linux/macOS. Once the sidecar exists, it wins over environment defaults; change policy through `PUT /api/v1/agent/policy`. The directory that holds the sidecar must be writable by the service account; if the sidecar file cannot be created, the application fails to start. A corrupt sidecar is quarantined (`*.corrupt.<timestamp>`) and fails closed (`public_agents_enabled=false`, `delegated_agents_enabled=false`, `ai_training_allowed=false`).

Behind a reverse proxy, start the app with uvicorn `--proxy-headers --forwarded-allow-ips=<gateway IP>` (never `*`) so per-client rate limits use the real client address; an untrusted proxy header is ignored and all visitors share one bucket.

## Runtime Discovery Endpoints (unreleased `main`)

| Method & Path | Purpose |
| :--- | :--- |
| `GET /health` | JSON liveness probe (`{"status":"ok","service":"civicsafety","version":"0.1.1","civiccore_version":"1.3.0.dev6"}`); always available |
| `GET /robots.txt` | Crawler rules with `Content-Signal` matching active policy and `Allow` before `Disallow`; always available |
| `GET /llms.txt` | Plain-Markdown overview, public routes, operator controls, and human-only gates (`403 public_agents_disabled` when off) |
| `GET /api/v1/public/openapi.json` | Filtered OpenAPI 3.1 schema containing only public GET routes, with security schemes and requirements stripped (`403` when off) |

## Public Routes (enforced by public-agent policy and rate limit)

| Method & Path | Purpose |
| :--- | :--- |
| `GET /health` | Dependency/version health JSON (exempt from the public rate limit and OFF switch) |
| `GET /` | Module status and boundaries |
| `GET /civicsafety` | Public safety support sample page (UI) |
| `POST /api/v1/civicsafety/policy-answer` | Cited non-CJIS policy/SOP answer draft helper (public compute route; excluded from the public OpenAPI schema because it is POST-only) |
| `POST /api/v1/civicsafety/public-stats` | Aggregate public-statistics summary helper (public compute route; POST-only) |
| `GET /api/v1/civicsafety/d20/public` | D20 public list of approved, published, non-retracted snapshots (no auth; public read route) |
| `GET /api/v1/civicsafety/d20/public/{identifier}` | D20 public snapshot for one approved, published, non-retracted revision (no auth; public read route) |

The public OpenAPI schema at `/api/v1/public/openapi.json` contains only the GET public routes (`/health`, `/`, `/civicsafety`, `/api/v1/civicsafety/d20/public`, `/api/v1/civicsafety/d20/public/{identifier}`); the POST-only public helper routes are documented here and in `/llms.txt` instead.

The persisted safety workpaper routes (`POST /api/v1/civicsafety/training-checklist`, `GET /api/v1/civicsafety/training-checklist/{checklist_id}`, `POST /api/v1/civicsafety/pio-draft`, `GET /api/v1/civicsafety/pio-draft/{draft_id}`) are excluded from the public OpenAPI schema, the public routes list in `/llms.txt`, `/robots.txt` allow rules, the public-agent OFF switch, and the public rate limit. When `CIVICSAFETY_WORKPAPER_DB_URL` is configured, all four routes require the `X-CivicSafety-Staff-Key` staff key (`CIVICSAFETY_STAFF_API_KEY`) with `X-CivicSafety-Role: staff` (unconfigured staff key returns `503`, wrong role or missing/invalid staff key returns `403`); without the database variable the two POST routes remain stateless with `checklist_id`/`draft_id` `null` and the two `GET` routes return `503` persistence guidance. Agent tokens are blocked on all four persisted safety workpaper routes.

The D20 staff routes (`/api/v1/civicsafety/d20/items`, `/api/v1/civicsafety/d20/items/{identifier}`, `/api/v1/civicsafety/d20/audit/verify`, and their edit, approve, publish, retract, and audit sub-routes) are also excluded from public discovery, the OFF switch, and the public rate limit, and agent Bearer tokens are blocked on all of them. D20 staff identity uses bearer tokens from `CIVICSAFETY_D20_PRINCIPALS` (unset returns `503`, missing or unknown token returns `401`); D20 storage uses `CIVICSAFETY_D20_DB_URL` or `CIVICSAFETY_D20_SQLITE_PATH` (neither set returns `503`).

All public routes and discovery share one per-client sliding-window rate limit (`CIVICSAFETY_AGENT_RATE_LIMIT_PER_MINUTE`, default `60` per minute) across `/llms.txt`, `/api/v1/public/openapi.json`, `/`, `/civicsafety`, the public safety helper POST routes, and the D20 public routes. Exceeding it returns HTTP `429 Too Many Requests` with a `Retry-After` header and `{"error":{"code":"public_rate_limited",...}}`. `/health` and `/robots.txt` are exempt from the public rate limit. The public rate limit is enforced per process in memory; with N server workers, a client can receive up to N times the configured limit.

Turning public agent access off (`public_agents_enabled=false`) returns HTTP `403` with `{"error":{"code":"public_agents_disabled",...}}` on `/`, `/civicsafety`, the public safety helper POST routes, the D20 public routes, `/llms.txt`, and `/api/v1/public/openapi.json`. Because those are shared public routes, this also blocks human visitors on them until public access is turned back on; `/health`, `/robots.txt`, the persisted safety workpaper routes, and the D20 staff routes remain available.

## Level 3 Delegated Agent Access (Operator-Controlled, Default Off)

1. An authenticated human operator enables delegated access with `PUT /api/v1/agent/policy` (`{"delegated_agents_enabled": true}`).
2. The operator mints a scoped token with `POST /api/v1/agent/tokens` (`{"name": "...", "scopes": ["read"]}`, optional `ttl_seconds`). The plaintext `tl_agent_<id>.<secret>` token is returned once; only its SHA-256 hash is persisted.
3. The agent calls `POST /api/v1/agent/mcp` with `Authorization: Bearer tl_agent_...` using JSON-RPC 2.0 (`initialize`, `notifications/initialized`, `ping`, `tools/list`, `tools/call`).

Available MCP tools (all require the `read` scope):

| Tool | Description |
| :--- | :--- |
| `safety_health` | Return Townlight Safety health status and version. |

Every authenticated MCP call is recorded in the bounded persisted audit log (`GET /api/v1/agent/audit`) with `token_id`, `token_name`, `method`, `path_or_tool`, `outcome`, and `status_code`. `ping` calls update in-memory counters only and never evict tool-read audit entries. Revoking a token with `DELETE /api/v1/agent/tokens/{id}` immediately rejects further calls with `401 agent_token_revoked`.

## Human-Only Gates

The following routes are blocked for delegated `tl_agent_...` Bearer tokens with `403` (`This operation requires a human operator session.`), even when delegated access is enabled:

- Persisted safety workpaper routes (`POST /api/v1/civicsafety/training-checklist`, `GET /api/v1/civicsafety/training-checklist/{checklist_id}`, `POST /api/v1/civicsafety/pio-draft`, `GET /api/v1/civicsafety/pio-draft/{draft_id}`): agent tokens are blocked on all four. When `CIVICSAFETY_WORKPAPER_DB_URL` is configured, all four routes require the `X-CivicSafety-Staff-Key` staff key (`CIVICSAFETY_STAFF_API_KEY`) with `X-CivicSafety-Role: staff`.
- D20 staff routes (`/api/v1/civicsafety/d20/items`, `/api/v1/civicsafety/d20/items/{identifier}`, `/api/v1/civicsafety/d20/audit/verify`, and their edit, approve, publish, retract, and audit sub-routes): agent tokens blocked; D20 staff identity uses `CIVICSAFETY_D20_PRINCIPALS` bearer tokens (unset returns `503`, missing or unknown token returns `401`).
- Agent Access policy, token, and audit administration (`/api/v1/agent/policy`, `/api/v1/agent/tokens`, `/api/v1/agent/audit`); requires the `X-CivicSafety-Staff-Key` staff key (`CIVICSAFETY_STAFF_API_KEY`) with `X-CivicSafety-Role: staff`
- API docs (`/openapi.json`, `/docs`, `/redoc`, `/favicon.ico`, `/docs/oauth2-redirect`); agent tokens blocked

Discovery/health paths (`/health`, `/robots.txt`, `/llms.txt`, `/api/v1/public/openapi.json`), public routes (`/`, `/civicsafety`, the public safety helper POST routes, and the D20 public routes), and the MCP endpoint `/api/v1/agent/mcp` remain reachable with an agent Bearer token.

## Verifying Locally

```bash
python <forkcommons-.github>/tools/forkcommons-agent-check/agent_check.py verify-manifest install-manifest.json
python <forkcommons-.github>/tools/forkcommons-agent-check/agent_check.py verify-live http://127.0.0.1:8000 --require-level 2 --public-openapi-path /api/v1/public/openapi.json
```

On Git Bash for Windows, prefix the `verify-live` command with `MSYS_NO_PATHCONV=1` so the `/api/v1/public/openapi.json` path is not rewritten.
