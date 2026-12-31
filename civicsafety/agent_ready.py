"""ForkCommons Agent-Ready Standard v1.0 wiring for Townlight Safety."""

from __future__ import annotations

import os
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.routing import APIRoute, request_response
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, PlainTextResponse, Response
from townlight_core.agent_ready import (
    AgentAccessStore,
    HumanOnlyAccessError,
    SlidingWindowRateLimiter,
    assert_human_only_route,
    load_policy_from_env,
    mount_agent_ready,
)
from townlight_core.agent_ready.openapi import (
    DEFAULT_OPENAPI_EXACT,
    DEFAULT_PRIVATE_PREFIXES,
    DEFAULT_PUBLIC_PREFIXES,
    matches_public_path,
    strip_root_prefix,
)

ENV_PREFIX = "CIVICSAFETY"
AGENT_ROUTES_PREFIX = "/api/v1/agent"
_PUBLIC_PREFIXES = ("/api/v1/civicsafety/d20/public/",)
PUBLIC_ROUTES = (
    "/health",
    "/",
    "/civicsafety",
    "/api/v1/civicsafety/policy-answer",
    "/api/v1/civicsafety/public-stats",
    "/api/v1/civicsafety/d20/public",
    "/api/v1/civicsafety/d20/public/{identifier}",
)
_PUBLIC_POST_ROUTES = (
    "/api/v1/civicsafety/policy-answer",
    "/api/v1/civicsafety/public-stats",
)
_DISCOVERY_EXACT_PATHS = frozenset(
    {
        "/",
        "/health",
        "/robots.txt",
        "/llms.txt",
        "/api/v1/public/openapi.json",
    }
)
_SELF_HANDLED_PATHS = frozenset({"/robots.txt", "/health", "/healthz"})
_RATE_LIMITED_DISCOVERY_PATHS = frozenset({"/llms.txt", "/api/v1/public/openapi.json"})
_ALLOWED_EXACT = tuple(dict.fromkeys([*DEFAULT_OPENAPI_EXACT, *PUBLIC_ROUTES]))
_ALLOWED_PREFIXES = tuple(dict.fromkeys([*DEFAULT_PUBLIC_PREFIXES, *_PUBLIC_PREFIXES]))
_PERSISTED_PREFIXES = (
    "/api/v1/civicsafety/training-checklist",
    "/api/v1/civicsafety/pio-draft",
)
_D20_STAFF_PREFIXES = (
    "/api/v1/civicsafety/d20/items",
    "/api/v1/civicsafety/d20/audit",
)
_DENIED_PREFIXES = tuple(
    dict.fromkeys(
        [
            *DEFAULT_PRIVATE_PREFIXES,
            *_PERSISTED_PREFIXES,
            *_D20_STAFF_PREFIXES,
        ]
    )
)
_LLMS_STATUS_SECTION = (
    "\n## Operator Control Surface Status\n"
    "- Agent Access policy, token, and audit controls are API-only on unreleased `main`; "
    "a dedicated Agent Access UI panel or CLI is pending. They require the "
    "`X-CivicSafety-Staff-Key` staff key (`CIVICSAFETY_STAFF_API_KEY`) with "
    "`X-CivicSafety-Role: staff`.\n"
    "- Turning public agent access off also returns 403 `public_agents_disabled` on the shared "
    "public routes (`/`, `/civicsafety`, the public safety helper POST routes, and the D20 "
    "public routes `/api/v1/civicsafety/d20/public` and "
    "`/api/v1/civicsafety/d20/public/{identifier}`) for human visitors until it is turned "
    "back on; `/health` and `/robots.txt` remain available, and the persisted safety workpaper "
    "routes (`POST /api/v1/civicsafety/training-checklist`, "
    "`GET /api/v1/civicsafety/training-checklist/{checklist_id}`, "
    "`POST /api/v1/civicsafety/pio-draft`, `GET /api/v1/civicsafety/pio-draft/{draft_id}`) "
    "plus the D20 staff routes keep working.\n"
    "- Public rate limiting uses one shared per-client bucket across discovery (`/llms.txt`, "
    "`/api/v1/public/openapi.json`) and the public routes (`/`, `/civicsafety`, the public "
    "safety helper POST routes, and the D20 public routes).\n"
)


def resolve_agent_access_path() -> Path:
    """Resolve the persistent AgentAccessStore sidecar path for Townlight Safety."""
    override = os.environ.get("CIVICSAFETY_AGENT_ACCESS_PATH", "").strip()
    if override:
        return Path(override).expanduser()
    profile_root = os.environ.get("TOWNLIGHT_PROFILE_ROOT", "").strip()
    if profile_root:
        return Path(profile_root).expanduser() / "agent-access" / "civicsafety.json"
    if os.environ.get("CIVICSAFETY_TESTING", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }:
        return Path(tempfile.gettempdir()) / "townlight-agent-access" / (
            f"civicsafety-{os.getpid()}-{uuid.uuid4().hex[:8]}.json"
        )
    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return (
            Path(local_app_data)
            / "CivicSuite"
            / "agent-access"
            / "civicsafety.json"
        )
    return (
        Path.home()
        / ".local"
        / "state"
        / "townlight"
        / "agent-access"
        / "civicsafety.json"
    )


def _resolve_app_path(raw_path: str, root_path: str) -> str:
    """Strip the ASGI root_path, falling back to a literal strip for odd root_path values.

    Core's ``strip_root_prefix`` normalizes duplicate slashes in ``root_path``, so a
    root_path such as ``/a//b`` is not stripped and would bypass the public policy
    and rate-limit checks. A literal prefix strip keeps the OFF switch fail-closed.
    """
    app_path = strip_root_prefix(raw_path, root_path)
    if root_path:
        raw = "/" + raw_path.rstrip("\r\n").lstrip("/")
        rp = "/" + root_path.strip("/")
        if raw == rp:
            return "/"
        if raw.startswith(rp + "/"):
            return "/" + raw[len(rp) :].lstrip("/")
    return app_path


def is_public_agent_read_path(path: str) -> bool:
    """Return True for discovery, public read-only, public compute, and core agent routes."""
    if path in _DISCOVERY_EXACT_PATHS:
        return True
    if path == AGENT_ROUTES_PREFIX or path.startswith(AGENT_ROUTES_PREFIX + "/"):
        return True
    if path.startswith(_PUBLIC_PREFIXES):
        return True
    return path in PUBLIC_ROUTES


def require_agent_operator(request: Request) -> str:
    """Operator dependency: authenticated human staff-key session."""
    from civicsafety.main import _require_staff_key

    principal = _require_staff_key(
        role=request.headers.get("X-CivicSafety-Role"),
        staff_key=request.headers.get("X-CivicSafety-Staff-Key"),
    )
    return principal.token_fingerprint or "civicsafety-staff"


def _safety_health() -> dict[str, Any]:
    from townlight_core import __version__ as core_version

    from civicsafety import __version__

    return {
        "status": "ok",
        "service": "civicsafety",
        "version": __version__,
        "civiccore_version": core_version,
    }


class _PublicRateLimiter:
    """Shared public sliding-window limiter with a test-only reset hook."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._limiter = SlidingWindowRateLimiter()

    def check(self, key: str, *, limit_per_minute: int) -> tuple[bool, int]:
        with self._lock:
            return self._limiter.check(key, limit_per_minute=limit_per_minute)

    def reset(self) -> None:
        with self._lock:
            self._limiter = SlidingWindowRateLimiter()


def _make_llms_wrapper(original: Any) -> Any:
    def _llms_with_status(request: Request) -> Response:
        response = original(request)
        if not isinstance(response, PlainTextResponse) or response.status_code != 200:
            return response
        text = response.body.decode("utf-8")
        text = text.replace(
            "host module supplies operator UI controls",
            "operator controls are API-only on unreleased `main`, dedicated UI/CLI pending",
        )
        text = text.replace(
            "- Operator controls (human operator session only): ",
            "- Operator controls (human operator session only; API-only on unreleased `main`, "
            "dedicated UI/CLI pending; requires the `X-CivicSafety-Staff-Key` staff key "
            "(`CIVICSAFETY_STAFF_API_KEY`) with `X-CivicSafety-Role: staff`): ",
        )
        text = text.replace(
            "Municipal publication windows, policy changes, and token administration",
            "Policy changes and token administration",
        )
        text = text.replace(
            "- Policy changes and token administration require an authenticated human operator session and are blocked for agent Bearer tokens.",
            "- Policy changes and token administration require an authenticated human operator session and are blocked for agent Bearer tokens.\n"
            "- Persisted safety workpaper routes (`POST /api/v1/civicsafety/training-checklist`, `GET /api/v1/civicsafety/training-checklist/{checklist_id}`, `POST /api/v1/civicsafety/pio-draft`, `GET /api/v1/civicsafety/pio-draft/{draft_id}`): agent tokens are blocked on all four. When `CIVICSAFETY_WORKPAPER_DB_URL` is configured, all four routes require the `X-CivicSafety-Staff-Key` staff key (`CIVICSAFETY_STAFF_API_KEY`) with `X-CivicSafety-Role: staff`; without the database variable the two POST routes remain stateless and public and the two GET routes return `503` persistence guidance.\n"
            "- D20 staff routes (`/api/v1/civicsafety/d20/items`, `/api/v1/civicsafety/d20/items/{identifier}`, `/api/v1/civicsafety/d20/audit/verify`, and their edit, approve, publish, retract, and audit sub-routes) are blocked for agent Bearer tokens. D20 staff identity uses `CIVICSAFETY_D20_PRINCIPALS` bearer tokens (unset returns `503`, missing or unknown token returns `401`). D20 public routes (`GET /api/v1/civicsafety/d20/public`, `GET /api/v1/civicsafety/d20/public/{identifier}`) are public routes subject to the public policy and rate limit.\n"
            "- API docs (`/openapi.json`, `/docs`, `/redoc`, `/favicon.ico`, `/docs/oauth2-redirect`) are blocked for agent Bearer tokens.",
        )
        for route in _PUBLIC_POST_ROUTES:
            text = text.replace(f"- `{route}`\n", f"- POST `{route}`\n")
        if "## Operator Control Surface Status" not in text:
            status_block = _LLMS_STATUS_SECTION.lstrip("\n")
            if "## References" in text:
                text = text.replace("## References", status_block + "\n## References", 1)
            else:
                text = text.rstrip("\n") + "\n" + _LLMS_STATUS_SECTION
        if "- Agent API guide:" not in text:
            text = text.rstrip("\n") + (
                "\n- Agent API guide: https://github.com/townlight/safety/blob/main/docs/AGENT-API.md\n"
            )
        return PlainTextResponse(
            text,
            status_code=response.status_code,
            media_type=response.media_type,
        )

    _llms_with_status._civicsafety_llms_wrapped = True  # type: ignore[attr-defined]
    return _llms_with_status


def _wrap_llms_route(app: FastAPI) -> None:
    """Adjust core /llms.txt wording for Townlight Safety's API-only operator surface."""
    for route in app.router.routes:
        if not isinstance(route, APIRoute) or route.path != "/llms.txt":
            continue
        if "GET" not in route.methods:
            continue
        if getattr(route.endpoint, "_civicsafety_llms_wrapped", False):
            return
        wrapper = _make_llms_wrapper(route.endpoint)
        route.endpoint = wrapper
        route.dependant.call = wrapper
        route.app = request_response(route.get_route_handler())
        return


def mount_safety_agent_ready(app: FastAPI) -> AgentAccessStore:
    """Mount Level 0-3 Agent-Ready discovery, policy, MCP, and audit routes."""
    from civicsafety import __version__

    store = AgentAccessStore(
        resolve_agent_access_path(),
        valid_scopes=("read",),
        default_policy=load_policy_from_env(ENV_PREFIX),
    )
    app.state.agent_access_store = store
    public_limiter = _PublicRateLimiter()
    app.state.public_rate_limiter = public_limiter

    @app.middleware("http")
    async def _human_only_gate(request: Request, call_next: Any) -> Any:
        raw_path = request.scope.get("path") or request.url.path
        root_path = request.scope.get("root_path") or ""
        app_path = _resolve_app_path(raw_path, root_path)
        if not is_public_agent_read_path(app_path):
            try:
                assert_human_only_route(request)
            except HumanOnlyAccessError as exc:
                return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
        return await call_next(request)

    @app.middleware("http")
    async def _public_policy_and_rate_limit(request: Request, call_next: Any) -> Any:
        raw_path = request.scope.get("path") or request.url.path
        root_path = request.scope.get("root_path") or ""
        app_path = _resolve_app_path(raw_path, root_path)
        if not is_public_agent_read_path(app_path) or app_path in _SELF_HANDLED_PATHS:
            return await call_next(request)
        enforce_policy = app_path in _RATE_LIMITED_DISCOVERY_PATHS or matches_public_path(
            raw_path,
            allowed_exact=_ALLOWED_EXACT,
            allowed_prefixes=_ALLOWED_PREFIXES,
            denied_prefixes=_DENIED_PREFIXES,
            root_path=root_path,
        )
        if not enforce_policy:
            return await call_next(request)
        policy = await run_in_threadpool(store.policy)
        if not policy.public_agents_enabled:
            return JSONResponse(
                status_code=403,
                content={
                    "error": {
                        "code": "public_agents_disabled",
                        "message": "Public agent access is disabled by the operator.",
                    }
                },
            )
        client_key = request.client.host if request.client and request.client.host else "unknown"
        allowed, retry_after = public_limiter.check(
            client_key,
            limit_per_minute=policy.rate_limit_per_minute,
        )
        if not allowed:
            return JSONResponse(
                status_code=429,
                content={
                    "error": {
                        "code": "public_rate_limited",
                        "message": "Too many public agent requests. Please slow down.",
                    }
                },
                headers={"Retry-After": str(retry_after)},
            )
        return await call_next(request)

    mount_agent_ready(
        app,
        product_name="Townlight Safety",
        version=__version__,
        summary=(
            "Non-CJIS public-safety administrative support foundation for Townlight."
        ),
        store=store,
        require_operator=require_agent_operator,
        public_routes=PUBLIC_ROUTES,
        allow_robot_paths=(
            "/api/v1/public/",
            "/health",
            "/llms.txt",
            "/civicsafety",
            *_PUBLIC_POST_ROUTES,
            *_PUBLIC_PREFIXES,
            "/api/v1/civicsafety/d20/public",
        ),
        disallow_robot_paths=(
            "/api/v1/agent/",
            *_PERSISTED_PREFIXES,
            *_D20_STAFF_PREFIXES,
            "/openapi.json",
            "/docs",
            "/redoc",
        ),
        mcp_tools={
            "safety_health": (
                "read",
                "Return Townlight Safety health status and version.",
                _safety_health,
            ),
        },
        enforce_public_policy=False,
        public_rate_limit=False,
        openapi_denied_prefixes=(
            *_PERSISTED_PREFIXES,
            *_D20_STAFF_PREFIXES,
        ),
        docs_url="https://github.com/townlight/safety/blob/main/USER-MANUAL.md",
        repository_url="https://github.com/townlight/safety",
    )
    _wrap_llms_route(app)
    return store
