"""HTTP API tests for the D20 Safety slice (made-up data only)."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from civicsafety.d20_api import _dispose_d20_repository
from civicsafety.main import app

client = TestClient(app)

PRINCIPALS = {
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
    "tok-admin": {
        "actor_id": "admin-1",
        "display_name": "Admin One",
        "roles": ["local-admin"],
    },
    "tok-author-clerk": {
        "actor_id": "clerk-author",
        "display_name": "Author Clerk",
        "roles": ["police-records-clerk"],
    },
    "tok-auditor": {
        "actor_id": "auditor-1",
        "display_name": "Auditor One",
        "roles": ["read-only-auditor"],
    },
    "tok-outsider": {
        "actor_id": "outsider-1",
        "display_name": "Outsider One",
        "roles": ["sunshine-viewer"],
    },
}

PUBLIC_INFORMATION = {
    "kind": "public_information",
    "topic": "Library branch road closure",
    "facts": ["Made-up closure on Example Street from 9am to noon."],
    "internal_notes": "SECRET-INTERNAL-NOTE: do not publish.",
}


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def d20_env(monkeypatch, tmp_path):
    db_path = tmp_path / "d20.sqlite3"
    monkeypatch.delenv("CIVICSAFETY_D20_DB_URL", raising=False)
    monkeypatch.setenv("CIVICSAFETY_D20_SQLITE_PATH", str(db_path))
    monkeypatch.setenv("CIVICSAFETY_D20_PRINCIPALS", json.dumps(PRINCIPALS))
    _dispose_d20_repository()
    try:
        yield db_path
    finally:
        _dispose_d20_repository()


def test_d20_storage_and_identity_must_be_configured(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("CIVICSAFETY_D20_DB_URL", raising=False)
    monkeypatch.delenv("CIVICSAFETY_D20_SQLITE_PATH", raising=False)
    _dispose_d20_repository()
    response = client.get("/api/v1/civicsafety/d20/public")
    assert response.status_code == 503
    assert "CIVICSAFETY_D20_DB_URL" in response.json()["detail"]["fix"]

    monkeypatch.setenv("CIVICSAFETY_D20_PRINCIPALS", json.dumps(PRINCIPALS))
    monkeypatch.setenv("CIVICSAFETY_D20_SQLITE_PATH", str(tmp_path / "d20.sqlite3"))
    try:
        monkeypatch.delenv("CIVICSAFETY_D20_PRINCIPALS", raising=False)
        response = client.get(
            "/api/v1/civicsafety/d20/items", headers=_auth("tok-staff")
        )
        assert response.status_code == 503
        assert "CIVICSAFETY_D20_PRINCIPALS" in response.json()["detail"]["fix"]

        monkeypatch.setenv("CIVICSAFETY_D20_PRINCIPALS", "{not-json")
        response = client.get(
            "/api/v1/civicsafety/d20/items", headers=_auth("tok-staff")
        )
        assert response.status_code == 503

        monkeypatch.setenv("CIVICSAFETY_D20_PRINCIPALS", json.dumps(PRINCIPALS))
        assert client.get("/api/v1/civicsafety/d20/items").status_code == 401
        assert (
            client.get(
                "/api/v1/civicsafety/d20/items",
                headers=_auth("not-a-token"),
            ).status_code
            == 401
        )
        unknown = client.get(
            "/api/v1/civicsafety/d20/items", headers=_auth("not-a-token")
        )
        assert unknown.status_code == 401
        assert unknown.json()["detail"]["message"] == "Bearer token not recognized."
        basic = client.get(
            "/api/v1/civicsafety/d20/items",
            headers={"Authorization": "Basic dG9rLXN0YWZm"},
        )
        assert basic.status_code == 401
    finally:
        _dispose_d20_repository()


def test_d20_cji_like_training_and_aggregate_are_refused(d20_env) -> None:
    training = client.post(
        "/api/v1/civicsafety/d20/items",
        json={
            "kind": "training_record",
            "staff_id": "EMP-FICTIONAL-1",
            "topics": ["Made-up criminal-history note"],
        },
        headers=_auth("tok-staff"),
    )
    assert training.status_code == 422
    assert training.json()["detail"]["message"].startswith("CJI is excluded:")
    assert "training record topic 1" in training.json()["detail"]["message"]

    stats = client.post(
        "/api/v1/civicsafety/d20/items",
        json={
            "kind": "aggregate_statistics",
            "statistics": [{"label": "Made-up case identifier ABC-123", "count": 2}],
        },
        headers=_auth("tok-staff"),
    )
    assert stats.status_code == 422
    assert stats.json()["detail"]["message"].startswith("CJI is excluded:")
    assert "aggregate statistic label 1" in stats.json()["detail"]["message"]

    assert (
        client.get("/api/v1/civicsafety/d20/items", headers=_auth("tok-staff")).json()
        == []
    )
    verify = client.get(
        "/api/v1/civicsafety/d20/audit/verify", headers=_auth("tok-staff")
    )
    assert verify.json() == {"valid": True, "events": 0}


def test_d20_staff_and_public_flow(d20_env) -> None:
    created = client.post(
        "/api/v1/civicsafety/d20/items",
        json=PUBLIC_INFORMATION,
        headers=_auth("tok-staff"),
    )
    assert created.status_code == 201
    item = created.json()
    identifier = item["id"]
    assert item["status"] == "draft"
    assert item["content"]["internal_notes"] == PUBLIC_INFORMATION["internal_notes"]
    assert client.get("/api/v1/civicsafety/d20/public").json() == []
    assert (
        client.get(f"/api/v1/civicsafety/d20/public/{identifier}").status_code == 404
    )

    forbidden = client.post(
        f"/api/v1/civicsafety/d20/items/{identifier}/approve",
        json={"expected_revision": 1, "expected_sha256": item["sha256"]},
        headers=_auth("tok-staff"),
    )
    assert forbidden.status_code == 403

    approved = client.post(
        f"/api/v1/civicsafety/d20/items/{identifier}/approve",
        json={"expected_revision": 1, "expected_sha256": item["sha256"]},
        headers=_auth("tok-clerk"),
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["approval"]["name"] == "Clerk One"
    assert (
        client.get(f"/api/v1/civicsafety/d20/public/{identifier}").status_code == 404
    )

    published = client.post(
        f"/api/v1/civicsafety/d20/items/{identifier}/publish",
        json={"expected_revision": 1, "expected_sha256": item["sha256"]},
        headers=_auth("tok-admin"),
    )
    assert published.status_code == 200
    assert published.json()["status"] == "published"
    assert len(published.json()["links"]) == 1

    public_list = client.get("/api/v1/civicsafety/d20/public")
    assert public_list.status_code == 200
    assert [release["id"] for release in public_list.json()] == [identifier]
    public = client.get(f"/api/v1/civicsafety/d20/public/{identifier}")
    assert public.status_code == 200
    assert public.json()["approval"]["name"] == "Clerk One"
    assert "SECRET-INTERNAL-NOTE" not in json.dumps(public.json())
    assert set(public.json()["content"]) == {
        "id",
        "kind",
        "revision",
        "topic",
        "draft",
        "citations",
        "public_information_officer_review_required",
        "boundary",
    }

    staff_view = client.get(
        f"/api/v1/civicsafety/d20/items/{identifier}", headers=_auth("tok-staff")
    )
    assert staff_view.status_code == 200
    assert staff_view.json()["status"] == "published"

    trail = client.get(
        f"/api/v1/civicsafety/d20/items/{identifier}/audit",
        headers=_auth("tok-auditor"),
    )
    assert trail.status_code == 200
    assert [event["action"] for event in trail.json()] == [
        "create",
        "approve",
        "publish",
    ]
    verify = client.get(
        "/api/v1/civicsafety/d20/audit/verify", headers=_auth("tok-auditor")
    )
    assert verify.status_code == 200
    assert verify.json() == {"valid": True, "events": 3}

    retracted = client.post(
        f"/api/v1/civicsafety/d20/items/{identifier}/retract",
        json={"revision": 1, "reason": "Made-up correction notice."},
        headers=_auth("tok-clerk"),
    )
    assert retracted.status_code == 200
    assert retracted.json()["status"] == "retracted"
    assert (
        client.get(f"/api/v1/civicsafety/d20/public/{identifier}").status_code == 404
    )
    assert client.get("/api/v1/civicsafety/d20/public").json() == []
    assert (
        client.get(
            "/api/v1/civicsafety/d20/audit/verify", headers=_auth("tok-auditor")
        ).json()
        == {"valid": True, "events": 4}
    )


def test_d20_self_approval_stale_updates_and_active_release_conflict(d20_env) -> None:
    created = client.post(
        "/api/v1/civicsafety/d20/items",
        json=PUBLIC_INFORMATION,
        headers=_auth("tok-author-clerk"),
    ).json()
    identifier = created["id"]
    self_approval = client.post(
        f"/api/v1/civicsafety/d20/items/{identifier}/approve",
        json={"expected_revision": 1, "expected_sha256": created["sha256"]},
        headers=_auth("tok-author-clerk"),
    )
    assert self_approval.status_code == 409
    assert "Self-approval" in self_approval.json()["detail"]["message"]

    assert (
        client.post(
            f"/api/v1/civicsafety/d20/items/{identifier}/approve",
            json={"expected_revision": 1, "expected_sha256": "0" * 64},
            headers=_auth("tok-clerk"),
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/v1/civicsafety/d20/items/{identifier}/approve",
            json={"expected_revision": 1, "expected_sha256": created["sha256"]},
            headers=_auth("tok-clerk"),
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/civicsafety/d20/items/{identifier}/publish",
            json={"expected_revision": 1, "expected_sha256": created["sha256"]},
            headers=_auth("tok-clerk"),
        ).status_code
        == 200
    )

    stale_edit = client.post(
        f"/api/v1/civicsafety/d20/items/{identifier}/edit",
        json={"expected_revision": 99, "topic": "Stale made-up edit"},
        headers=_auth("tok-staff"),
    )
    assert stale_edit.status_code == 409
    edited = client.post(
        f"/api/v1/civicsafety/d20/items/{identifier}/edit",
        json={"expected_revision": 1, "topic": "Updated made-up road closure"},
        headers=_auth("tok-staff"),
    ).json()
    assert edited["revision"] == 2
    assert edited["status"] == "draft"
    assert (
        client.post(
            f"/api/v1/civicsafety/d20/items/{identifier}/publish",
            json={"expected_revision": 2, "expected_sha256": edited["sha256"]},
            headers=_auth("tok-clerk"),
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/v1/civicsafety/d20/items/{identifier}/approve",
            json={"expected_revision": 2, "expected_sha256": edited["sha256"]},
            headers=_auth("tok-clerk"),
        ).status_code
        == 200
    )
    active_conflict = client.post(
        f"/api/v1/civicsafety/d20/items/{identifier}/publish",
        json={"expected_revision": 2, "expected_sha256": edited["sha256"]},
        headers=_auth("tok-clerk"),
    )
    assert active_conflict.status_code == 409
    assert (
        client.post(
            f"/api/v1/civicsafety/d20/items/{identifier}/retract",
            json={"revision": 1, "reason": "Replaced by a correction."},
            headers=_auth("tok-clerk"),
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/civicsafety/d20/items/{identifier}/publish",
            json={"expected_revision": 2, "expected_sha256": edited["sha256"]},
            headers=_auth("tok-clerk"),
        ).status_code
        == 200
    )
    assert client.get(f"/api/v1/civicsafety/d20/public/{identifier}").json()[
        "revision"
    ] == 2


def test_d20_public_item_stays_available_while_newer_draft_exists(d20_env) -> None:
    created = client.post(
        "/api/v1/civicsafety/d20/items",
        json=PUBLIC_INFORMATION,
        headers=_auth("tok-staff"),
    ).json()
    identifier = created["id"]
    assert (
        client.post(
            f"/api/v1/civicsafety/d20/items/{identifier}/approve",
            json={"expected_revision": 1, "expected_sha256": created["sha256"]},
            headers=_auth("tok-clerk"),
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/civicsafety/d20/items/{identifier}/publish",
            json={"expected_revision": 1, "expected_sha256": created["sha256"]},
            headers=_auth("tok-clerk"),
        ).status_code
        == 200
    )
    edited = client.post(
        f"/api/v1/civicsafety/d20/items/{identifier}/edit",
        json={"expected_revision": 1, "topic": "Updated made-up road closure"},
        headers=_auth("tok-staff"),
    ).json()
    assert edited["revision"] == 2
    assert edited["status"] == "draft"

    public_list = client.get("/api/v1/civicsafety/d20/public")
    assert public_list.status_code == 200
    assert [release["id"] for release in public_list.json()] == [identifier]
    public = client.get(f"/api/v1/civicsafety/d20/public/{identifier}")
    assert public.status_code == 200
    assert public.json()["revision"] == 1
    assert public.json()["content"]["topic"] == PUBLIC_INFORMATION["topic"]
    assert (
        client.get(
            f"/api/v1/civicsafety/d20/public/{identifier}", params={"revision": 1}
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/v1/civicsafety/d20/public/{identifier}", params={"revision": 2}
        ).status_code
        == 404
    )

    assert (
        client.post(
            f"/api/v1/civicsafety/d20/items/{identifier}/retract",
            json={"revision": 1, "reason": "Retracting the published revision."},
            headers=_auth("tok-clerk"),
        ).status_code
        == 200
    )
    assert (
        client.get(f"/api/v1/civicsafety/d20/public/{identifier}").status_code == 404
    )
    assert client.get("/api/v1/civicsafety/d20/public").json() == []


def test_d20_validation_and_role_errors(d20_env) -> None:
    assert (
        client.get(
            "/api/v1/civicsafety/d20/audit/verify", headers=_auth("tok-outsider")
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/v1/civicsafety/d20/audit/verify", headers=_auth("tok-staff")
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/v1/civicsafety/d20/items",
            json={**PUBLIC_INFORMATION, "extra_field": "nope"},
            headers=_auth("tok-staff"),
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/civicsafety/d20/items",
            json={"kind": "unknown_kind", "topic": "x"},
            headers=_auth("tok-staff"),
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/civicsafety/d20/items",
            json=PUBLIC_INFORMATION,
            headers=_auth("tok-outsider"),
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/v1/civicsafety/d20/items/does-not-exist", headers=_auth("tok-staff")
        ).status_code
        == 404
    )
    assert (
        client.get(
            "/api/v1/civicsafety/d20/public/does-not-exist"
        ).status_code
        == 404
    )
    stats = client.post(
        "/api/v1/civicsafety/d20/items",
        json={
            "kind": "aggregate_statistics",
            "statistics": [{"label": "Made-up reviewed calls", "count": 4}],
            "internal_notes": "SECRET-STATS-NOTE",
        },
        headers=_auth("tok-staff"),
    ).json()
    assert stats["status"] == "draft"
    assert "SECRET-STATS-NOTE" not in json.dumps(stats["public"])


def test_d20_oversized_revision_returns_422(d20_env) -> None:
    huge = 10**25
    created = client.post(
        "/api/v1/civicsafety/d20/items",
        json=PUBLIC_INFORMATION,
        headers=_auth("tok-staff"),
    )
    assert created.status_code == 201, created.text
    identifier = created.json()["id"]

    public = client.get(
        f"/api/v1/civicsafety/d20/public/{identifier}", params={"revision": huge}
    )
    assert public.status_code == 422, public.text
    staff = client.get(
        f"/api/v1/civicsafety/d20/items/{identifier}",
        params={"revision": huge},
        headers=_auth("tok-staff"),
    )
    assert staff.status_code == 422, staff.text
    for path, payload, token in (
        (
            f"/api/v1/civicsafety/d20/items/{identifier}/edit",
            {"expected_revision": huge, "topic": "Updated"},
            "tok-staff",
        ),
        (
            f"/api/v1/civicsafety/d20/items/{identifier}/approve",
            {"expected_revision": huge, "expected_sha256": "0" * 64},
            "tok-clerk",
        ),
        (
            f"/api/v1/civicsafety/d20/items/{identifier}/publish",
            {"expected_revision": huge, "expected_sha256": "0" * 64},
            "tok-clerk",
        ),
        (
            f"/api/v1/civicsafety/d20/items/{identifier}/retract",
            {"revision": huge, "reason": "test"},
            "tok-clerk",
        ),
    ):
        response = client.post(path, json=payload, headers=_auth(token))
        assert response.status_code == 422, (path, response.text)
