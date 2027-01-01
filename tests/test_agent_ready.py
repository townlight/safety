"""Agent-Ready Standard v1.0 regression tests for Townlight Safety."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from urllib import robotparser

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from townlight_core import __version__ as CORE_VERSION
from townlight_core.agent_ready import load_policy_from_env

from civicsafety import __version__
from civicsafety.agent_ready import (
    _DENIED_PREFIXES,
    ENV_PREFIX,
    PUBLIC_ROUTES,
    mount_safety_agent_ready,
    require_agent_operator,
    resolve_agent_access_path,
)
from civicsafety.d20_api import _dispose_d20_repository
from civicsafety.main import _dispose_workpaper_repository, app
from civicsafety.persistence import SafetyWorkpaperRepository, training_records, pio_records

REPO_ROOT = Path(__file__).resolve().parents[1]
STAFF_HEADERS = {
    "X-CivicSafety-Staff-Key": "test-only-key",
    "X-CivicSafety-Role": "staff",
}
PUBLIC_POST_ROUTES = {
    "/api/v1/civicsafety/policy-answer": {
        "question": "release policy",
        "includes_cji": True,
    },
    "/api/v1/civicsafety/public-stats": {"statistics": [{"label": "calls", "count": 5}]},
}
TRAINING_PAYLOAD = {"staff_id": "staff-1", "topics": ["SOP"]}
PIO_PAYLOAD = {"topic": "road closure", "facts": ["main street closed"]}
PUBLIC_GET_ROUTES = (
    "/health",
    "/",
    "/civicsafety",
    "/api/v1/civicsafety/d20/public",
    "/api/v1/civicsafety/d20/public/{identifier}",
)


@pytest.fixture(autouse=True)
def _configured_operator_auth(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("CIVICSAFETY_STAFF_API_KEY", "test-only-key")
    monkeypatch.delenv("CIVICSAFETY_WORKPAPER_DB_URL", raising=False)
    yield


@pytest.fixture(autouse=True)
def _reset_agent_policy() -> Any:
    store = app.state.agent_access_store
    store.update_policy(
        public_agents_enabled=True,
        ai_training_allowed=False,
        delegated_agents_enabled=False,
        rate_limit_per_minute=60,
    )
    yield
    store.update_policy(
        public_agents_enabled=True,
        ai_training_allowed=False,
        delegated_agents_enabled=False,
        rate_limit_per_minute=60,
    )


def _client(ip: str = "198.51.100.20") -> TestClient:
    return TestClient(app, client=(ip, 50000))


def _operator_client() -> TestClient:
    return TestClient(app, client=("127.0.0.1", 50000))


class _UvicornRootPath:
    """Simulate uvicorn setting scope['path'] = root_path + request path."""

    def __init__(self, app: Any, root_path: str) -> None:
        self.app = app
        self.root_path = root_path

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            scope = dict(scope)
            scope["root_path"] = self.root_path
            scope["path"] = self.root_path + scope["path"]
        await self.app(scope, receive, send)


def test_discovery_endpoints_and_public_openapi() -> None:
    client = _client("198.51.100.21")
    health = client.get("/health")
    assert health.status_code == 200
    payload = health.json()
    assert payload["status"] == "ok"
    assert payload["service"] == "civicsafety"
    assert payload["version"] == __version__
    assert payload["civiccore_version"] == CORE_VERSION

    robots = client.get("/robots.txt")
    assert robots.status_code == 200
    robots_text = robots.text
    assert "# ForkCommons Agent-Ready Standard v1.0" in robots_text
    assert "Content-Signal: search=yes, ai-input=yes, ai-train=no" in robots_text
    assert robots_text.index("Allow:") < robots_text.index("Disallow:")
    for route in PUBLIC_POST_ROUTES:
        assert f"Allow: {route}" in robots_text, route

    parser = robotparser.RobotFileParser()
    parser.parse(robots_text.splitlines())
    assert parser.can_fetch("*", "/health")
    assert parser.can_fetch("*", "/llms.txt")
    assert parser.can_fetch("*", "/civicsafety")
    assert parser.can_fetch("*", "/api/v1/public/openapi.json")
    for route in PUBLIC_POST_ROUTES:
        assert parser.can_fetch("*", route), route
    assert parser.can_fetch("*", "/api/v1/civicsafety/d20/public")
    assert parser.can_fetch("*", "/api/v1/civicsafety/d20/public/example")
    assert not parser.can_fetch("*", "/api/v1/civicsafety/d20/items")
    assert not parser.can_fetch("*", "/api/v1/civicsafety/d20/items/example")
    assert not parser.can_fetch("*", "/api/v1/civicsafety/d20/audit/verify")
    assert not parser.can_fetch("*", "/api/v1/civicsafety/training-checklist")
    assert not parser.can_fetch("*", "/api/v1/civicsafety/training-checklist/example")
    assert not parser.can_fetch("*", "/api/v1/civicsafety/pio-draft")
    assert not parser.can_fetch("*", "/api/v1/civicsafety/pio-draft/example")
    assert not parser.can_fetch("*", "/api/v1/agent/mcp")
    assert not parser.can_fetch("*", "/openapi.json")
    assert not parser.can_fetch("*", "/docs")
    assert not parser.can_fetch("*", "/redoc")

    llms = client.get("/llms.txt")
    assert llms.status_code == 200
    assert "Townlight Safety" in llms.text
    assert __version__ in llms.text
    for route in PUBLIC_ROUTES:
        assert route in llms.text
    for route in PUBLIC_POST_ROUTES:
        assert f"- POST `{route}`\n" in llms.text, route
        assert f"- `{route}`\n" not in llms.text, route
    assert "operator controls are API-only on unreleased `main`, dedicated UI/CLI pending" in llms.text
    assert "Policy changes and token administration" in llms.text
    assert "Municipal publication windows" not in llms.text
    assert "host module supplies operator UI controls" not in llms.text
    assert "## Operator Control Surface Status" in llms.text
    assert "Turning public agent access off also returns 403" in llms.text
    assert "Persisted safety workpaper routes" in llms.text
    assert "API docs (`/openapi.json`, `/docs`, `/redoc`, `/favicon.ico`, `/docs/oauth2-redirect`) are blocked for agent Bearer tokens." in llms.text
    assert "agent tokens are blocked on all four" in llms.text
    assert "CIVICSAFETY_STAFF_API_KEY" in llms.text
    assert "D20 staff routes" in llms.text
    assert "CIVICSAFETY_D20_PRINCIPALS" in llms.text
    assert "- `/api/v1/civicsafety/training-checklist`\n" not in llms.text
    assert "- `/api/v1/civicsafety/pio-draft`\n" not in llms.text

    public_openapi = client.get("/api/v1/public/openapi.json")
    assert public_openapi.status_code == 200
    schema = public_openapi.json()
    assert set(schema["paths"]) == set(PUBLIC_GET_ROUTES)
    assert "securitySchemes" not in schema.get("components", {})
    for item in schema["paths"].values():
        for operation in item.values():
            assert "security" not in operation
    for denied in (
        "/api/v1/civicsafety/training-checklist",
        "/api/v1/civicsafety/pio-draft",
        "/api/v1/civicsafety/d20/items",
        "/api/v1/civicsafety/d20/audit",
    ):
        assert denied in _DENIED_PREFIXES, denied
    for private_path in (
        "/api/v1/civicsafety/training-checklist",
        "/api/v1/civicsafety/training-checklist/{checklist_id}",
        "/api/v1/civicsafety/pio-draft",
        "/api/v1/civicsafety/pio-draft/{draft_id}",
        "/api/v1/civicsafety/d20/items",
        "/api/v1/civicsafety/d20/items/{identifier}",
        "/api/v1/civicsafety/d20/audit/verify",
        "/api/v1/agent/policy",
        "/api/v1/agent/tokens",
        "/api/v1/agent/audit",
        "/api/v1/agent/mcp",
    ):
        assert private_path not in schema["paths"], private_path
    for post_only_public in PUBLIC_POST_ROUTES:
        assert post_only_public not in schema["paths"], post_only_public

    full_paths = app.openapi()["paths"]
    for route in PUBLIC_ROUTES:
        assert route in full_paths, f"runtime app missing public route {route}"

    static_llms = (REPO_ROOT / "docs" / "llms.txt").read_text(encoding="utf-8")
    assert llms.text.splitlines() == static_llms.splitlines()
    static_api = (REPO_ROOT / "docs" / "AGENT-API.md").read_text(encoding="utf-8")
    for route in PUBLIC_ROUTES:
        assert route in static_llms
        assert route in static_api
    for route in PUBLIC_POST_ROUTES:
        assert f"- POST `{route}`\n" in static_llms, route
        assert f"- `{route}`\n" not in static_llms, route
    assert "Municipal publication windows" not in static_llms
    assert "Policy changes and token administration" in static_llms
    assert "## Operator Control Surface Status" in static_llms
    assert "civiccore_version" in static_api
    assert "1.3.0.dev7" in static_api
    assert "CIVICSAFETY_STAFF_API_KEY" in static_api
    assert "civicsafety.json" in static_api
    assert "CIVICSAFETY_D20_PRINCIPALS" in static_api
    assert "/api/v1/civicsafety/d20/public" in static_api

    manifest = json.loads((REPO_ROOT / "install-manifest.json").read_text(encoding="utf-8"))
    assert manifest["product"] == "Townlight Safety"
    assert manifest["version"] == "0.1.1"
    assert manifest["agent_readiness_level"] == 0
    assert manifest["unreleased_main_level"] == 3
    assert manifest["public_endpoints"]["api_base"] == "/api/v1/public"
    platform = manifest["platforms"][0]
    assert platform["install_kind"] == "source"
    assert platform["download_url"] == (
        "https://github.com/townlight/safety/releases/download/v0.1.1/"
        "civicsafety-0.1.1-py3-none-any.whl"
    )
    assert platform["checksums_url"] == (
        "https://github.com/townlight/safety/releases/download/v0.1.1/SHA256SUMS.txt"
    )
    assert "GitHub release v0.1.1" in platform["signature_note"]
    assert (
        "a1666d0aee64f6fcb264eb58ea7258f07e95424dcbc811de624554faf5eae7d5"
        in platform["signature_note"]
    )
    assert "Windows 1.13.0.3" in platform["signature_note"]
    assert "no standalone installer" in platform["signature_note"]
    assert "Unreleased main" in platform["signature_note"]
    assert "(this PR)" not in platform["signature_note"]
    assert "civiccore==0.3.0" in platform["signature_note"]
    assert "source checkout" in platform["signature_note"]
    assert "townlight-core @ git+https://github.com/townlight/core.git@" in platform[
        "silent_install"
    ]
    assert platform["silent_install"].startswith("python -m pip install")
    assert platform["headless_bootstrap"].startswith("python -m pip install")
    assert platform["silent_install"] == platform["headless_bootstrap"]
    assert "API docs (/openapi.json, /docs, /redoc, /favicon.ico, /docs/oauth2-redirect); agent tokens blocked" in manifest[
        "human_only_gates"
    ]
    assert any("X-CivicSafety-Staff-Key" in gate for gate in manifest["human_only_gates"])
    assert any("CIVICSAFETY_D20_PRINCIPALS" in gate for gate in manifest["human_only_gates"])


def test_public_agents_off_switch_and_persisted_routes_still_work() -> None:
    public_client = _client("198.51.100.22")
    operator_client = _operator_client()
    assert public_client.get("/").status_code == 200
    assert public_client.get("/civicsafety").status_code == 200
    assert public_client.get("/health").status_code == 200
    assert public_client.get("/robots.txt").status_code == 200
    assert public_client.get("/favicon.ico").status_code == 204

    policy = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"public_agents_enabled": False},
    )
    assert policy.status_code == 200, policy.text
    assert policy.json()["public_agents_enabled"] is False

    robots = public_client.get("/robots.txt")
    assert robots.status_code == 200
    assert "Content-Signal: search=no, ai-input=no, ai-train=no" in robots.text
    assert "Disallow: /" in robots.text

    for path in (
        "/llms.txt",
        "/api/v1/public/openapi.json",
        "/",
        "/civicsafety",
        "/api/v1/civicsafety/d20/public",
        "/api/v1/civicsafety/d20/public/example",
    ):
        response = public_client.get(path)
        assert response.status_code == 403, path
        assert response.json()["error"]["code"] == "public_agents_disabled"

    for path, payload in PUBLIC_POST_ROUTES.items():
        response = public_client.post(path, json=payload)
        assert response.status_code == 403, path
        assert response.json()["error"]["code"] == "public_agents_disabled"

    assert public_client.get("/health").status_code == 200
    assert public_client.get("/robots.txt").status_code == 200
    assert public_client.get("/favicon.ico").status_code == 204

    # Persisted safety workpaper routes remain reachable when public agents are off.
    form = public_client.post("/api/v1/civicsafety/training-checklist", json=TRAINING_PAYLOAD)
    assert form.status_code == 200, form.text
    assert form.json()["checklist_id"] is None
    prep = public_client.post("/api/v1/civicsafety/pio-draft", json=PIO_PAYLOAD)
    assert prep.status_code == 200, prep.text
    assert prep.json()["draft_id"] is None
    assert public_client.get("/api/v1/civicsafety/training-checklist/example").status_code == 503
    assert public_client.get("/api/v1/civicsafety/pio-draft/example").status_code == 503


def test_public_rate_limit_and_health_exemption() -> None:
    operator_client = _operator_client()
    policy = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"rate_limit_per_minute": 1},
    )
    assert policy.status_code == 200

    client = _client("198.51.100.23")
    first = client.get("/civicsafety")
    assert first.status_code == 200
    second = client.get("/civicsafety")
    assert second.status_code == 429
    assert int(second.headers["retry-after"]) >= 1
    assert second.json()["error"]["code"] == "public_rate_limited"
    assert client.get("/health").status_code == 200
    assert client.get("/robots.txt").status_code == 200

    # Discovery and public routes (including public compute POST routes) share one bucket.
    for path in (
        "/llms.txt",
        "/api/v1/public/openapi.json",
        "/",
        "/api/v1/civicsafety/d20/public",
        "/api/v1/civicsafety/d20/public/example",
    ):
        limited = client.get(path)
        assert limited.status_code == 429, path
        assert int(limited.headers["retry-after"]) >= 1
        assert limited.json()["error"]["code"] == "public_rate_limited"
    for path, payload in PUBLIC_POST_ROUTES.items():
        limited_post = client.post(path, json=payload)
        assert limited_post.status_code == 429, path
        assert int(limited_post.headers["retry-after"]) >= 1
        assert limited_post.json()["error"]["code"] == "public_rate_limited"

    # Persisted safety workpaper routes are not subject to the public bucket.
    form = client.post("/api/v1/civicsafety/training-checklist", json=TRAINING_PAYLOAD)
    assert form.status_code == 200

    # A different client address gets its own bucket.
    other = _client("198.51.100.29")
    assert other.get("/").status_code == 200
    other_limited = other.get("/")
    assert other_limited.status_code == 429
    assert other_limited.json()["error"]["code"] == "public_rate_limited"


def test_delegated_mcp_lifecycle_audit_and_revocation() -> None:
    operator_client = _operator_client()
    minted = operator_client.post(
        "/api/v1/agent/tokens",
        headers=STAFF_HEADERS,
        json={"name": "safety-test-agent", "scopes": ["read"]},
    )
    assert minted.status_code == 201, minted.text
    token = minted.json()["bearer_token"]
    token_id = minted.json()["token"]["id"]
    agent_headers = {"Authorization": f"Bearer {token}"}
    agent_client = _client("198.51.100.24")

    disabled = agent_client.post(
        "/api/v1/agent/mcp",
        headers=agent_headers,
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert disabled.status_code == 403
    assert disabled.json()["error"]["code"] == "delegated_agents_disabled"

    enabled = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"delegated_agents_enabled": True},
    )
    assert enabled.status_code == 200

    init = agent_client.post(
        "/api/v1/agent/mcp",
        headers=agent_headers,
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    )
    assert init.status_code == 200
    assert init.json()["result"]["serverInfo"]["name"] == "Townlight Safety"

    notified = agent_client.post(
        "/api/v1/agent/mcp",
        headers=agent_headers,
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    assert notified.status_code == 202

    tools = agent_client.post(
        "/api/v1/agent/mcp",
        headers=agent_headers,
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    )
    tool_names = {tool["name"] for tool in tools.json()["result"]["tools"]}
    assert tool_names == {"safety_health"}

    call_health = agent_client.post(
        "/api/v1/agent/mcp",
        headers=agent_headers,
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "safety_health", "arguments": {}},
        },
    )
    assert call_health.status_code == 200
    health_payload = json.loads(call_health.json()["result"]["content"][0]["text"])
    assert health_payload["status"] == "ok"
    assert health_payload["service"] == "civicsafety"
    assert health_payload["version"] == __version__
    assert health_payload["civiccore_version"] == CORE_VERSION

    for _ in range(5):
        ping = agent_client.post(
            "/api/v1/agent/mcp",
            headers=agent_headers,
            json={"jsonrpc": "2.0", "id": 5, "method": "ping"},
        )
        assert ping.status_code == 200

    audit = operator_client.get("/api/v1/agent/audit", headers=STAFF_HEADERS)
    assert audit.status_code == 200
    audit_payload = audit.json()
    assert audit_payload["ping_count"] >= 5
    entries = audit_payload["entries"]
    assert any(entry["path_or_tool"] == "mcp:tool:safety_health" for entry in entries)
    for entry in entries:
        assert {"token_id", "token_name", "method", "path_or_tool", "outcome", "status_code"} <= set(
            entry
        )

    tokens = operator_client.get("/api/v1/agent/tokens", headers=STAFF_HEADERS)
    assert tokens.status_code == 200
    assert token not in tokens.text

    revoked = operator_client.delete(
        f"/api/v1/agent/tokens/{token_id}",
        headers=STAFF_HEADERS,
    )
    assert revoked.status_code == 200
    after_revoke = agent_client.post(
        "/api/v1/agent/mcp",
        headers=agent_headers,
        json={"jsonrpc": "2.0", "id": 6, "method": "tools/list"},
    )
    assert after_revoke.status_code == 401
    assert after_revoke.json()["error"]["code"] == "agent_token_revoked"


def test_human_only_gate_blocks_agent_tokens_on_persisted_and_control_routes() -> None:
    operator_client = _operator_client()
    minted = operator_client.post(
        "/api/v1/agent/tokens",
        headers=STAFF_HEADERS,
        json={"name": "human-gate-agent", "scopes": ["read"]},
    )
    assert minted.status_code == 201
    agent_headers = {"Authorization": f"Bearer {minted.json()['bearer_token']}"}
    agent_client = _client("198.51.100.25")

    for method, path, payload in (
        ("POST", "/api/v1/civicsafety/training-checklist", TRAINING_PAYLOAD),
        ("GET", "/api/v1/civicsafety/training-checklist/example", None),
        ("POST", "/api/v1/civicsafety/pio-draft", PIO_PAYLOAD),
        ("GET", "/api/v1/civicsafety/pio-draft/example", None),
        ("GET", "/api/v1/agent/policy", None),
        ("PUT", "/api/v1/agent/policy", {}),
        ("GET", "/api/v1/agent/tokens", None),
        ("POST", "/api/v1/agent/tokens", {"name": "x", "scopes": ["read"]}),
        ("DELETE", "/api/v1/agent/tokens/tok-001", None),
        ("GET", "/api/v1/agent/audit", None),
        ("GET", "/openapi.json", None),
        ("GET", "/docs", None),
        ("GET", "/redoc", None),
        ("GET", "/favicon.ico", None),
        ("GET", "/docs/oauth2-redirect", None),
    ):
        response = agent_client.request(method, path, headers=agent_headers, json=payload)
        assert response.status_code == 403, f"{method} {path} returned {response.status_code}"
        assert response.json()["detail"] == "This operation requires a human operator session."

    # Discovery and public routes remain reachable with an agent Bearer token.
    for path in (
        "/health",
        "/robots.txt",
        "/llms.txt",
        "/api/v1/public/openapi.json",
        "/",
        "/civicsafety",
    ):
        assert agent_client.get(path, headers=agent_headers).status_code == 200, path
    for path, payload in PUBLIC_POST_ROUTES.items():
        response = agent_client.post(path, headers=agent_headers, json=payload)
        assert response.status_code == 200, f"{path} returned {response.status_code}: {response.text}"


def test_persisted_workpaper_routes_require_staff_key_with_database_configured(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db_path = tmp_path / "civicsafety-agent-ready.db"
    db_url = f"sqlite+pysqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("CIVICSAFETY_WORKPAPER_DB_URL", db_url)
    _dispose_workpaper_repository()
    try:
        operator_client = _operator_client()
        minted = operator_client.post(
            "/api/v1/agent/tokens",
            headers=STAFF_HEADERS,
            json={"name": "persistence-gate-agent", "scopes": ["read"]},
        )
        assert minted.status_code == 201, minted.text
        agent_headers = {"Authorization": f"Bearer {minted.json()['bearer_token']}"}
        agent_client = _client("198.51.100.27")

        for method, path, payload in (
            ("POST", "/api/v1/civicsafety/training-checklist", TRAINING_PAYLOAD),
            ("GET", "/api/v1/civicsafety/training-checklist/example", None),
            ("POST", "/api/v1/civicsafety/pio-draft", PIO_PAYLOAD),
            ("GET", "/api/v1/civicsafety/pio-draft/example", None),
        ):
            blocked = agent_client.request(method, path, headers=agent_headers, json=payload)
            assert blocked.status_code == 403, path
            assert blocked.json()["detail"] == (
                "This operation requires a human operator session."
            )

        # Public compute POST routes stay stateless even with a database configured.
        for path, payload in PUBLIC_POST_ROUTES.items():
            public_response = agent_client.post(path, headers=agent_headers, json=payload)
            assert public_response.status_code == 200, f"{path}: {public_response.text}"
        assert not db_path.exists()

        # All four persisted routes require the staff key when the database is configured.
        persisted_routes = (
            ("POST", "/api/v1/civicsafety/training-checklist", TRAINING_PAYLOAD),
            ("GET", "/api/v1/civicsafety/training-checklist/example", None),
            ("POST", "/api/v1/civicsafety/pio-draft", PIO_PAYLOAD),
            ("GET", "/api/v1/civicsafety/pio-draft/example", None),
        )
        for method, path, payload in persisted_routes:
            missing_role = operator_client.request(
                method,
                path,
                headers={"X-CivicSafety-Staff-Key": "test-only-key"},
                json=payload,
            )
            assert missing_role.status_code == 403, path
            assert missing_role.json()["detail"]["message"] == "Staff role required."
            wrong_role = operator_client.request(
                method,
                path,
                headers={"X-CivicSafety-Staff-Key": "test-only-key", "X-CivicSafety-Role": "viewer"},
                json=payload,
            )
            assert wrong_role.status_code == 403, path
            assert wrong_role.json()["detail"]["message"] == "Staff role required."
            wrong_key = operator_client.request(
                method,
                path,
                headers={"X-CivicSafety-Staff-Key": "not-the-key", "X-CivicSafety-Role": "staff"},
                json=payload,
            )
            assert wrong_key.status_code == 403, path
            assert wrong_key.json()["detail"]["message"] == "Staff API key is missing or invalid."
        assert not db_path.exists()

        repository = SafetyWorkpaperRepository(db_url=db_url)
        try:
            with repository.engine.begin() as connection:
                training_count = connection.execute(
                    sa.select(sa.func.count()).select_from(training_records)
                ).scalar_one()
                pio_count = connection.execute(
                    sa.select(sa.func.count()).select_from(pio_records)
                ).scalar_one()
            assert training_count == 0
            assert pio_count == 0

            # A human staff-key POST writes training and PIO workpaper rows.
            saved_training = operator_client.post(
                "/api/v1/civicsafety/training-checklist",
                headers=STAFF_HEADERS,
                json=TRAINING_PAYLOAD,
            )
            assert saved_training.status_code == 200, saved_training.text
            checklist_id = saved_training.json()["checklist_id"]
            assert checklist_id
            fetched_training = operator_client.get(
                f"/api/v1/civicsafety/training-checklist/{checklist_id}",
                headers=STAFF_HEADERS,
            )
            assert fetched_training.status_code == 200
            assert fetched_training.json()["excludes_cji"] is True
            assert (
                operator_client.get(f"/api/v1/civicsafety/training-checklist/{checklist_id}").status_code
                == 403
            )

            saved_pio = operator_client.post(
                "/api/v1/civicsafety/pio-draft",
                headers=STAFF_HEADERS,
                json=PIO_PAYLOAD,
            )
            assert saved_pio.status_code == 200, saved_pio.text
            draft_id = saved_pio.json()["draft_id"]
            assert draft_id
            fetched_pio = operator_client.get(
                f"/api/v1/civicsafety/pio-draft/{draft_id}",
                headers=STAFF_HEADERS,
            )
            assert fetched_pio.status_code == 200
            assert fetched_pio.json()["public_information_officer_review_required"] is True

            with repository.engine.begin() as connection:
                training_count = connection.execute(
                    sa.select(sa.func.count()).select_from(training_records)
                ).scalar_one()
                pio_count = connection.execute(
                    sa.select(sa.func.count()).select_from(pio_records)
                ).scalar_one()
            assert training_count == 1
            assert pio_count == 1

            # With public agents OFF, human staff-key POSTs to persisted routes still succeed.
            off = operator_client.put(
                "/api/v1/agent/policy",
                headers=STAFF_HEADERS,
                json={"public_agents_enabled": False},
            )
            assert off.status_code == 200
            for path, payload, id_field in (
                ("/api/v1/civicsafety/training-checklist", TRAINING_PAYLOAD, "checklist_id"),
                ("/api/v1/civicsafety/pio-draft", PIO_PAYLOAD, "draft_id"),
            ):
                still_saved = operator_client.post(
                    path,
                    headers=STAFF_HEADERS,
                    json=payload,
                )
                assert still_saved.status_code == 200, (path, still_saved.text)
                assert still_saved.json()[id_field]

            # With the staff key unconfigured, all four persisted routes return 503.
            monkeypatch.delenv("CIVICSAFETY_STAFF_API_KEY", raising=False)
            for method, path, payload in (
                ("POST", "/api/v1/civicsafety/training-checklist", TRAINING_PAYLOAD),
                ("GET", f"/api/v1/civicsafety/training-checklist/{checklist_id}", None),
                ("POST", "/api/v1/civicsafety/pio-draft", PIO_PAYLOAD),
                ("GET", f"/api/v1/civicsafety/pio-draft/{draft_id}", None),
            ):
                unconfigured = operator_client.request(
                    method,
                    path,
                    headers=STAFF_HEADERS,
                    json=payload,
                )
                assert unconfigured.status_code == 503, path
                assert "Staff API key auth is not configured." in unconfigured.text
                assert "CIVICSAFETY_STAFF_API_KEY" in unconfigured.text
        finally:
            repository.engine.dispose()
    finally:
        _dispose_workpaper_repository()


def test_operator_requires_human_staff_session_in_default_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _client("198.51.100.26")
    monkeypatch.delenv("CIVICSAFETY_STAFF_API_KEY", raising=False)
    unconfigured = client.get("/api/v1/agent/policy")
    assert unconfigured.status_code == 503
    assert "Staff API key auth is not configured." in unconfigured.text
    assert "CIVICSAFETY_STAFF_API_KEY" in unconfigured.text

    monkeypatch.setenv("CIVICSAFETY_STAFF_API_KEY", "test-only-key")
    missing = client.get("/api/v1/agent/policy")
    assert missing.status_code == 403
    assert missing.json()["detail"]["message"] == "Staff role required."

    wrong_role = client.get(
        "/api/v1/agent/policy",
        headers={
            "X-CivicSafety-Staff-Key": "test-only-key",
            "X-CivicSafety-Role": "viewer",
        },
    )
    assert wrong_role.status_code == 403
    assert wrong_role.json()["detail"]["message"] == "Staff role required."

    wrong_key = client.get(
        "/api/v1/agent/policy",
        headers={
            "X-CivicSafety-Staff-Key": "not-the-key",
            "X-CivicSafety-Role": "staff",
        },
    )
    assert wrong_key.status_code == 403
    assert wrong_key.json()["detail"]["message"] == "Staff API key is missing or invalid."

    # An agent Bearer token cannot administer Agent Access.
    agent_token_headers = {"Authorization": "Bearer tl_agent_not-a-real-token"}
    agent_policy = client.get("/api/v1/agent/policy", headers=agent_token_headers)
    assert agent_policy.status_code == 403
    assert agent_policy.json()["detail"] == "This operation requires a human operator session."

    allowed = client.get("/api/v1/agent/policy", headers=STAFF_HEADERS)
    assert allowed.status_code == 200
    assert allowed.json()["public_agents_enabled"] is True

    app.dependency_overrides[require_agent_operator] = lambda: "override-operator"
    try:
        overridden = client.get("/api/v1/agent/policy")
        assert overridden.status_code == 200
    finally:
        app.dependency_overrides.pop(require_agent_operator, None)


def test_env_policy_typo_fails_closed_and_sidecar_precedence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    policy = load_policy_from_env("CIVICSAFETY")
    assert policy.public_agents_enabled is True
    assert policy.ai_training_allowed is False
    assert policy.delegated_agents_enabled is False
    assert policy.rate_limit_per_minute == 60

    monkeypatch.setenv("CIVICSAFETY_PUBLIC_AGENTS_ENABLED", "tru")
    typo_policy = load_policy_from_env("CIVICSAFETY")
    assert typo_policy.public_agents_enabled is False

    override = tmp_path / "override.json"
    profile_root = tmp_path / "profile"
    monkeypatch.setenv("CIVICSAFETY_AGENT_ACCESS_PATH", str(override))
    monkeypatch.setenv("TOWNLIGHT_PROFILE_ROOT", str(profile_root))
    # When both are set, the explicit agent-access override wins.
    assert resolve_agent_access_path() == override

    monkeypatch.delenv("CIVICSAFETY_AGENT_ACCESS_PATH")
    assert (
        resolve_agent_access_path()
        == profile_root / "agent-access" / "civicsafety.json"
    )

    monkeypatch.delenv("TOWNLIGHT_PROFILE_ROOT")
    monkeypatch.setenv("CIVICSAFETY_TESTING", "1")
    testing_path = resolve_agent_access_path()
    assert testing_path.parent.name == "townlight-agent-access"
    assert testing_path.name.startswith("civicsafety-")

    monkeypatch.delenv("CIVICSAFETY_TESTING")
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    if os.name == "nt":
        assert resolve_agent_access_path().name == "civicsafety.json"


def test_mount_uses_civicsafety_env_prefix_for_default_policy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert ENV_PREFIX == "CIVICSAFETY"
    monkeypatch.setenv(
        "CIVICSAFETY_AGENT_ACCESS_PATH", str(tmp_path / "agent-access.json")
    )
    monkeypatch.setenv("CIVICSAFETY_PUBLIC_AGENTS_ENABLED", "false")
    monkeypatch.setenv("CIVICSAFETY_AI_TRAINING_ALLOWED", "true")
    monkeypatch.setenv("CIVICSAFETY_DELEGATED_AGENTS_ENABLED", "true")
    monkeypatch.setenv("CIVICSAFETY_AGENT_RATE_LIMIT_PER_MINUTE", "17")

    fresh_app = FastAPI()
    store = mount_safety_agent_ready(fresh_app)
    policy = store.policy()
    assert policy.public_agents_enabled is False
    assert policy.ai_training_allowed is True
    assert policy.delegated_agents_enabled is True
    assert policy.rate_limit_per_minute == 17

    # A different prefix must not pick up CIVICSAFETY_* values.
    other = load_policy_from_env("OTHER_MODULE")
    assert other.public_agents_enabled is True
    assert other.ai_training_allowed is False
    assert other.delegated_agents_enabled is False
    assert other.rate_limit_per_minute == 60


def test_root_path_prefix_enforces_public_policy_and_mcp() -> None:
    operator_client = _operator_client()
    minted = operator_client.post(
        "/api/v1/agent/tokens",
        headers=STAFF_HEADERS,
        json={"name": "root-path-agent", "scopes": ["read"]},
    )
    assert minted.status_code == 201, minted.text
    token = minted.json()["bearer_token"]
    enabled = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"delegated_agents_enabled": True, "public_agents_enabled": False},
    )
    assert enabled.status_code == 200

    prefixed = TestClient(app, client=("198.51.100.30", 50000), root_path="/safety")
    off_page = prefixed.get("/safety/civicsafety")
    assert off_page.status_code == 403
    assert off_page.json()["error"]["code"] == "public_agents_disabled"

    mcp = prefixed.post(
        "/safety/api/v1/agent/mcp",
        headers={"Authorization": f"Bearer {token}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert mcp.status_code == 200, mcp.text
    assert {tool["name"] for tool in mcp.json()["result"]["tools"]} == {"safety_health"}


def test_trusted_proxy_isolates_resident_public_rate_limit_buckets() -> None:
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    operator_client = _operator_client()
    policy = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"rate_limit_per_minute": 1},
    )
    assert policy.status_code == 200

    proxied = ProxyHeadersMiddleware(app, trusted_hosts=["172.30.0.1"])
    gateway_client = TestClient(proxied, client=("172.30.0.1", 50000))
    resident_a = gateway_client.get(
        "/civicsafety",
        headers={"X-Forwarded-For": "203.0.113.10"},
    )
    assert resident_a.status_code == 200
    resident_b = gateway_client.get(
        "/civicsafety",
        headers={"X-Forwarded-For": "203.0.113.11"},
    )
    assert resident_b.status_code == 200
    resident_a_again = gateway_client.get(
        "/civicsafety",
        headers={"X-Forwarded-For": "203.0.113.10"},
    )
    assert resident_a_again.status_code == 429
    assert resident_a_again.json()["error"]["code"] == "public_rate_limited"

    # An untrusted peer cannot rotate X-Forwarded-For to get fresh buckets.
    untrusted = TestClient(proxied, client=("198.51.100.40", 50000))
    first = untrusted.get(
        "/civicsafety",
        headers={"X-Forwarded-For": "203.0.113.20"},
    )
    assert first.status_code == 200
    second = untrusted.get(
        "/civicsafety",
        headers={"X-Forwarded-For": "203.0.113.21"},
    )
    assert second.status_code == 429
    assert second.json()["error"]["code"] == "public_rate_limited"


def test_trailing_newline_path_cannot_bypass_public_policy_or_rate_limit() -> None:
    # Older Starlette releases route ``%0A`` (trailing newline) to the public
    # handler while the middleware sees a different path string. The middleware
    # must normalize the trailing newline so the OFF switch and rate limit still
    # apply on both old and new Starlette.
    operator_client = _operator_client()
    off = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"public_agents_enabled": False},
    )
    assert off.status_code == 200

    client = _client("198.51.100.41")
    for path in (
        "/civicsafety%0A",
        "/llms.txt%0A",
        "/api/v1/public/openapi.json%0A",
    ):
        response = client.get(path)
        assert response.status_code == 403, path
        assert response.json()["error"]["code"] == "public_agents_disabled"
    for path, payload in PUBLIC_POST_ROUTES.items():
        response = client.post(path + "%0A", json=payload)
        assert response.status_code == 403, path
        assert response.json()["error"]["code"] == "public_agents_disabled"

    enabled = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"public_agents_enabled": True, "rate_limit_per_minute": 1},
    )
    assert enabled.status_code == 200
    app.state.public_rate_limiter.reset()

    limited_client = _client("198.51.100.42")
    # First request consumes the single-request bucket (200 on old Starlette, 404 on
    # new Starlette where the router no longer matches the newline-suffixed path).
    first = limited_client.post(
        "/api/v1/civicsafety/policy-answer%0A",
        json=PUBLIC_POST_ROUTES["/api/v1/civicsafety/policy-answer"],
    )
    assert first.status_code in {200, 404}, first.text
    for _ in range(2):
        limited = limited_client.post(
            "/api/v1/civicsafety/policy-answer%0A",
            json=PUBLIC_POST_ROUTES["/api/v1/civicsafety/policy-answer"],
        )
        assert limited.status_code == 429, limited.text
        assert limited.json()["error"]["code"] == "public_rate_limited"

    # The newline trick also cannot bypass the rate limit on the public page.
    other = _client("198.51.100.43")
    first_page = other.get("/civicsafety%0A")
    assert first_page.status_code in {200, 404}, first_page.text
    second_page = other.get("/civicsafety%0A")
    assert second_page.status_code == 429
    assert second_page.json()["error"]["code"] == "public_rate_limited"


def test_trailing_slash_root_path_enforces_public_policy_rate_limit_and_mcp() -> None:
    # Real uvicorn builds scope['path'] as root_path + request path. With a
    # trailing-slash root_path ("--root-path /legal/") that yields a
    # double slash ("//civicsafety"), which must still normalize to
    # the public app path so the OFF switch, rate limit, and MCP gate hold.
    operator_client = _operator_client()
    minted = operator_client.post(
        "/api/v1/agent/tokens",
        headers=STAFF_HEADERS,
        json={"name": "trailing-slash-root-agent", "scopes": ["read"]},
    )
    assert minted.status_code == 201, minted.text
    token = minted.json()["bearer_token"]
    off = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"delegated_agents_enabled": True, "public_agents_enabled": False},
    )
    assert off.status_code == 200

    prefixed = TestClient(app, client=("198.51.100.31", 50000), root_path="/safety/")
    for path in (
        "/safety//civicsafety",
        "/safety//llms.txt",
        "/safety//api/v1/public/openapi.json",
    ):
        response = prefixed.get(path)
        assert response.status_code == 403, (path, response.text)
        assert response.json()["error"]["code"] == "public_agents_disabled"
    for path, payload in PUBLIC_POST_ROUTES.items():
        response = prefixed.post("/safety" + path, json=payload)
        assert response.status_code == 403, (path, response.text)
        assert response.json()["error"]["code"] == "public_agents_disabled"

    mcp = prefixed.post(
        "/safety//api/v1/agent/mcp",
        headers={"Authorization": f"Bearer {token}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert mcp.status_code == 200, mcp.text
    assert {tool["name"] for tool in mcp.json()["result"]["tools"]} == {"safety_health"}

    enabled = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"public_agents_enabled": True, "rate_limit_per_minute": 1},
    )
    assert enabled.status_code == 200
    app.state.public_rate_limiter.reset()
    limited = TestClient(app, client=("198.51.100.32", 50000), root_path="/safety/")
    first = limited.post(
        "/safety//api/v1/civicsafety/policy-answer",
        json=PUBLIC_POST_ROUTES["/api/v1/civicsafety/policy-answer"],
    )
    assert first.status_code == 200, first.text
    for _ in range(2):
        blocked = limited.post(
            "/safety//api/v1/civicsafety/policy-answer",
            json=PUBLIC_POST_ROUTES["/api/v1/civicsafety/policy-answer"],
        )
        assert blocked.status_code == 429, blocked.text
        assert blocked.json()["error"]["code"] == "public_rate_limited"


def test_odd_root_path_values_enforce_public_policy_and_rate_limit() -> None:
    operator_client = _operator_client()
    off = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"public_agents_enabled": False},
    )
    assert off.status_code == 200

    for index, root_path in enumerate(("safety", "safety/", "//safety", "/a//b")):
        wrapped = _UvicornRootPath(app, root_path)
        client = TestClient(wrapped, client=(f"198.51.100.{60 + index}", 50000))
        for path in ("/", "/civicsafety", "/api/v1/civicsafety/policy-answer"):
            if path.endswith("policy-answer"):
                response = client.post(
                    path,
                    json=PUBLIC_POST_ROUTES["/api/v1/civicsafety/policy-answer"],
                )
            else:
                response = client.get(path)
            assert response.status_code == 403, (root_path, path, response.text)
            assert response.json()["error"]["code"] == "public_agents_disabled"

    enabled = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"public_agents_enabled": True, "rate_limit_per_minute": 1},
    )
    assert enabled.status_code == 200
    for index, root_path in enumerate(("safety", "safety/", "//safety", "/a//b")):
        app.state.public_rate_limiter.reset()
        wrapped = _UvicornRootPath(app, root_path)
        client = TestClient(wrapped, client=(f"198.51.100.{70 + index}", 50000))
        first = client.get("/civicsafety")
        assert first.status_code == 200, (root_path, first.text)
        second = client.get("/civicsafety")
        assert second.status_code == 429, (root_path, second.text)
        assert second.json()["error"]["code"] == "public_rate_limited"


def test_d20_staff_routes_block_agent_tokens_and_public_routes_follow_policy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sqlite_path = tmp_path / "d20-agent-ready.sqlite3"
    monkeypatch.delenv("CIVICSAFETY_D20_DB_URL", raising=False)
    monkeypatch.setenv("CIVICSAFETY_D20_SQLITE_PATH", str(sqlite_path))
    monkeypatch.setenv(
        "CIVICSAFETY_D20_PRINCIPALS",
        json.dumps(
            {
                "tok-staff": {
                    "actor_id": "staff-1",
                    "display_name": "Staff One",
                    "roles": ["city-staff"],
                },
                "tok-clerk": {
                    "actor_id": "clerk-1",
                    "display_name": "Clerk One",
                    "roles": ["police-records-clerk"],
                },
            }
        ),
    )
    _dispose_d20_repository()
    try:
        operator_client = _operator_client()
        minted = operator_client.post(
            "/api/v1/agent/tokens",
            headers=STAFF_HEADERS,
            json={"name": "d20-gate-agent", "scopes": ["read"]},
        )
        assert minted.status_code == 201, minted.text
        agent_headers = {"Authorization": f"Bearer {minted.json()['bearer_token']}"}
        agent_client = _client("198.51.100.28")

        # D20 staff routes are human-only: delegated agent tokens are blocked.
        for method, path, payload in (
            (
                "POST",
                "/api/v1/civicsafety/d20/items",
                {
                    "kind": "public_information",
                    "topic": "Road closure",
                    "facts": ["Example Street closed."],
                },
            ),
            ("GET", "/api/v1/civicsafety/d20/items", None),
            ("GET", "/api/v1/civicsafety/d20/items/example", None),
            (
                "POST",
                "/api/v1/civicsafety/d20/items/example/edit",
                {"expected_revision": 1, "topic": "Updated"},
            ),
            (
                "POST",
                "/api/v1/civicsafety/d20/items/example/approve",
                {"expected_revision": 1, "expected_sha256": "0" * 64},
            ),
            (
                "POST",
                "/api/v1/civicsafety/d20/items/example/publish",
                {"expected_revision": 1, "expected_sha256": "0" * 64},
            ),
            (
                "POST",
                "/api/v1/civicsafety/d20/items/example/retract",
                {"revision": 1, "reason": "test"},
            ),
            ("GET", "/api/v1/civicsafety/d20/items/example/audit", None),
            ("GET", "/api/v1/civicsafety/d20/audit/verify", None),
        ):
            response = agent_client.request(method, path, headers=agent_headers, json=payload)
            assert response.status_code == 403, f"{method} {path} returned {response.status_code}"
            assert response.json()["detail"] == "This operation requires a human operator session."

        # D20 public routes are reachable with an agent Bearer token (no auth required).
        public_list = agent_client.get("/api/v1/civicsafety/d20/public", headers=agent_headers)
        assert public_list.status_code == 200, public_list.text
        assert public_list.json() == []
        missing = agent_client.get(
            "/api/v1/civicsafety/d20/public/example", headers=agent_headers
        )
        assert missing.status_code == 404, missing.text

        # D20 staff bearer principals still work on staff routes.
        staff_create = operator_client.post(
            "/api/v1/civicsafety/d20/items",
            headers={"Authorization": "Bearer tok-staff"},
            json={
                "kind": "public_information",
                "topic": "Road closure",
                "facts": ["Example Street closed."],
            },
        )
        assert staff_create.status_code == 201, staff_create.text
        staff_list = operator_client.get(
            "/api/v1/civicsafety/d20/items",
            headers={"Authorization": "Bearer tok-staff"},
        )
        assert staff_list.status_code == 200, staff_list.text
        assert len(staff_list.json()) == 1

        # Turning public agents off blocks human visitors on the D20 public routes too.
        off = operator_client.put(
            "/api/v1/agent/policy",
            headers=STAFF_HEADERS,
            json={"public_agents_enabled": False},
        )
        assert off.status_code == 200
        for path in (
            "/api/v1/civicsafety/d20/public",
            "/api/v1/civicsafety/d20/public/example",
        ):
            blocked = agent_client.get(path, headers=agent_headers)
            assert blocked.status_code == 403, path
            assert blocked.json()["error"]["code"] == "public_agents_disabled"
        # D20 staff routes keep working when public agents are off.
        still_staff = operator_client.get(
            "/api/v1/civicsafety/d20/items",
            headers={"Authorization": "Bearer tok-staff"},
        )
        assert still_staff.status_code == 200
    finally:
        _dispose_d20_repository()


def test_newline_root_path_cannot_bypass_public_policy() -> None:
    operator_client = _operator_client()
    off = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"public_agents_enabled": False},
    )
    assert off.status_code == 200

    for index, root_path in enumerate(("/safety\n", "/safety\r\n")):
        wrapped = _UvicornRootPath(app, root_path)
        client = TestClient(wrapped, client=(f"198.51.100.{80 + index}", 50000))
        for path in (
            "/civicsafety",
            "/api/v1/civicsafety/policy-answer",
            "/api/v1/civicsafety/d20/public",
        ):
            if path == "/api/v1/civicsafety/policy-answer":
                response = client.post(path, json=PUBLIC_POST_ROUTES[path])
            else:
                response = client.get(path)
            assert response.status_code == 403, (root_path, path, response.text)
            assert response.json()["error"]["code"] == "public_agents_disabled"


def test_broken_utf8_text_returns_422_on_post_routes() -> None:
    client = _client("198.51.100.90")
    payloads = (
        ("/api/v1/civicsafety/policy-answer", {"question": "\ud800"}),
        (
            "/api/v1/civicsafety/training-checklist",
            {"staff_id": "\ud800", "topics": ["SOP"]},
        ),
        (
            "/api/v1/civicsafety/training-checklist",
            {"staff_id": "staff-1", "topics": ["\ud800"]},
        ),
        ("/api/v1/civicsafety/pio-draft", {"topic": "\ud800", "facts": ["x"]}),
        ("/api/v1/civicsafety/pio-draft", {"topic": "road closure", "facts": ["\ud800"]}),
        (
            "/api/v1/civicsafety/public-stats",
            {"statistics": [{"label": "\ud800", "count": 1}]},
        ),
        (
            "/api/v1/civicsafety/d20/items",
            {"kind": "public_information", "topic": "\ud800", "facts": ["x"]},
        ),
        (
            "/api/v1/civicsafety/d20/items",
            {
                "kind": "aggregate_statistics",
                "statistics": [{"label": "\ud800", "count": 1}],
            },
        ),
        (
            "/api/v1/civicsafety/d20/items/example/edit",
            {
                "expected_revision": 1,
                "statistics": [{"label": "\ud800", "count": 1}],
            },
        ),
        (
            "/api/v1/civicsafety/d20/items/example/retract",
            {"revision": 1, "reason": "\ud800"},
        ),
    )
    for path, payload in payloads:
        response = client.post(
            path,
            content=json.dumps(payload).encode("ascii"),
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == 422, (path, response.text)


def test_malformed_json_keys_non_finite_numbers_and_raw_bytes() -> None:
    client = _client("198.51.100.92")
    malformed = (
        ("/api/v1/civicsafety/policy-answer", b'{"\\ud800": 1}'),
        ("/api/v1/civicsafety/policy-answer", b'{"question": NaN}'),
        ("/api/v1/civicsafety/policy-answer", b'{"question": Infinity}'),
        ("/api/v1/civicsafety/policy-answer", b'{"question": -Infinity}'),
        ("/api/v1/civicsafety/policy-answer", b'{"question": "x", "includes_cji": NaN}'),
        ("/api/v1/civicsafety/public-stats", b'{"statistics": NaN}'),
    )
    for path, body in malformed:
        response = client.post(
            path,
            content=body,
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == 422, (path, body, response.text)
        assert response.json()["detail"]

    raw_invalid_utf8 = client.post(
        "/api/v1/civicsafety/policy-answer",
        content=b'{"question": "\xff"}',
        headers={"Content-Type": "application/json"},
    )
    assert raw_invalid_utf8.status_code == 400, raw_invalid_utf8.text


def test_nul_text_and_path_ids_return_422() -> None:
    client = _client("198.51.100.93")
    payloads = (
        ("/api/v1/civicsafety/policy-answer", {"question": "release\x00policy"}),
        (
            "/api/v1/civicsafety/training-checklist",
            {"staff_id": "staff\x001", "topics": ["SOP"]},
        ),
        (
            "/api/v1/civicsafety/training-checklist",
            {"staff_id": "staff-1", "topics": ["SOP\x00"]},
        ),
        ("/api/v1/civicsafety/pio-draft", {"topic": "road\x00closure", "facts": ["x"]}),
        ("/api/v1/civicsafety/pio-draft", {"topic": "road closure", "facts": ["x\x00"]}),
        (
            "/api/v1/civicsafety/public-stats",
            {"statistics": [{"label": "calls\x00", "count": 1}]},
        ),
        (
            "/api/v1/civicsafety/d20/items",
            {"kind": "public_information", "topic": "road\x00closure", "facts": ["x"]},
        ),
        (
            "/api/v1/civicsafety/d20/items",
            {
                "kind": "aggregate_statistics",
                "statistics": [{"label": "calls\x00", "count": 1}],
            },
        ),
        (
            "/api/v1/civicsafety/d20/items/example/edit",
            {
                "expected_revision": 1,
                "statistics": [{"label": "calls\x00", "count": 1}],
            },
        ),
        (
            "/api/v1/civicsafety/d20/items/example/retract",
            {"revision": 1, "reason": "bad\x00reason"},
        ),
    )
    for path, payload in payloads:
        response = client.post(
            path,
            content=json.dumps(payload).encode("ascii"),
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == 422, (path, response.text)

    for path in (
        "/api/v1/civicsafety/training-checklist/bad%00id",
        "/api/v1/civicsafety/pio-draft/bad%00id",
        "/api/v1/civicsafety/d20/items/bad%00id",
        "/api/v1/civicsafety/d20/public/bad%00id",
    ):
        response = client.get(path)
        assert response.status_code == 422, (path, response.text)


def test_d20_bad_database_url_and_unreachable_postgres_return_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("CIVICSAFETY_D20_SQLITE_PATH", raising=False)
    monkeypatch.delenv("CIVICSAFETY_D20_PRINCIPALS", raising=False)
    _dispose_d20_repository()
    try:
        for url in ("not-a-valid-database-url", "postgresql://u:p@127.0.0.1:1/db"):
            monkeypatch.setenv("CIVICSAFETY_D20_DB_URL", url)
            _dispose_d20_repository()
            response = _client("198.51.100.94").get("/api/v1/civicsafety/d20/public")
            assert response.status_code == 503, (url, response.text)
            detail = response.json()["detail"]
            assert detail["message"] == "Townlight Safety D20 storage is unavailable."
            assert "CIVICSAFETY_D20_DB_URL" in detail["fix"]
    finally:
        _dispose_d20_repository()
        monkeypatch.delenv("CIVICSAFETY_D20_DB_URL", raising=False)


def test_d20_sqlite_failure_after_startup_returns_503(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import sqlite3

    from civicsafety.d20 import SafetyD20SqliteRepository

    sqlite_path = tmp_path / "d20-failure.sqlite3"
    monkeypatch.delenv("CIVICSAFETY_D20_DB_URL", raising=False)
    monkeypatch.setenv("CIVICSAFETY_D20_SQLITE_PATH", str(sqlite_path))
    _dispose_d20_repository()
    try:
        client = _client("198.51.100.95")
        assert client.get("/api/v1/civicsafety/d20/public").status_code == 200

        def _fail(*_args: Any, **_kwargs: Any) -> Any:
            raise sqlite3.OperationalError("disk I/O error")

        monkeypatch.setattr(SafetyD20SqliteRepository, "list_public_releases", _fail)
        response = client.get("/api/v1/civicsafety/d20/public")
        assert response.status_code == 503, response.text
        assert (
            response.json()["detail"]["message"]
            == "Townlight Safety D20 storage is unavailable."
        )
    finally:
        _dispose_d20_repository()
