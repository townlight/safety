from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa
from fastapi.testclient import TestClient

from civicsafety.main import app, _dispose_workpaper_repository
from civicsafety.persistence import SafetyWorkpaperRepository


client = TestClient(app)
STAFF_HEADERS = {
    "X-CivicSafety-Staff-Key": "test-only-key",
    "X-CivicSafety-Role": "staff",
}


def test_repository_persists_training_and_pio(tmp_path: Path) -> None:
    db_path = tmp_path / "civicsafety.db"
    repo = SafetyWorkpaperRepository(db_url=f"sqlite+pysqlite:///{db_path.as_posix()}")
    checklist = repo.create_training(staff_id="staff-1", topics=["PIO protocol"])
    draft = repo.create_pio(topic="road closure", facts=["main street closed"])
    repo.engine.dispose()

    reloaded = SafetyWorkpaperRepository(db_url=f"sqlite+pysqlite:///{db_path.as_posix()}")
    assert reloaded.get_training(checklist.checklist_id).excludes_cji is True
    assert reloaded.get_pio(draft.draft_id).topic == "road closure"
    reloaded.engine.dispose()
    db_path.unlink()


def test_safety_persistence_api_round_trip(monkeypatch, tmp_path: Path) -> None:
    db_path = tmp_path / "civicsafety-api.db"
    monkeypatch.setenv("CIVICSAFETY_WORKPAPER_DB_URL", f"sqlite+pysqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("CIVICSAFETY_STAFF_API_KEY", "test-only-key")
    _dispose_workpaper_repository()
    checklist = client.post(
        "/api/v1/civicsafety/training-checklist",
        headers=STAFF_HEADERS,
        json={"staff_id": "staff-1", "topics": ["SOP"]},
    )
    fetched_checklist = client.get(
        f"/api/v1/civicsafety/training-checklist/{checklist.json()['checklist_id']}",
        headers=STAFF_HEADERS,
    )
    draft = client.post(
        "/api/v1/civicsafety/pio-draft",
        headers=STAFF_HEADERS,
        json={"topic": "road closure", "facts": ["main street closed"]},
    )
    fetched_draft = client.get(
        f"/api/v1/civicsafety/pio-draft/{draft.json()['draft_id']}",
        headers=STAFF_HEADERS,
    )
    _dispose_workpaper_repository()
    monkeypatch.delenv("CIVICSAFETY_WORKPAPER_DB_URL")
    monkeypatch.delenv("CIVICSAFETY_STAFF_API_KEY")

    assert fetched_checklist.status_code == 200
    assert fetched_checklist.json()["excludes_cji"] is True
    assert fetched_draft.status_code == 200
    assert fetched_draft.json()["public_information_officer_review_required"] is True
    db_path.unlink()


def test_get_training_without_persistence_returns_actionable_503(monkeypatch) -> None:
    monkeypatch.delenv("CIVICSAFETY_WORKPAPER_DB_URL", raising=False)
    _dispose_workpaper_repository()
    response = client.get("/api/v1/civicsafety/training-checklist/example")
    assert response.status_code == 503
    assert "Set CIVICSAFETY_WORKPAPER_DB_URL" in response.json()["detail"]["fix"]


def test_get_pio_missing_id_returns_actionable_404(monkeypatch, tmp_path: Path) -> None:
    db_path = tmp_path / "civicsafety-missing.db"
    monkeypatch.setenv("CIVICSAFETY_WORKPAPER_DB_URL", f"sqlite+pysqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("CIVICSAFETY_STAFF_API_KEY", "test-only-key")
    _dispose_workpaper_repository()
    response = client.get("/api/v1/civicsafety/pio-draft/missing", headers=STAFF_HEADERS)
    _dispose_workpaper_repository()
    monkeypatch.delenv("CIVICSAFETY_WORKPAPER_DB_URL")
    monkeypatch.delenv("CIVICSAFETY_STAFF_API_KEY")

    assert response.status_code == 404
    assert "POST /api/v1/civicsafety/pio-draft" in response.json()["detail"]["fix"]
    db_path.unlink()


def test_empty_workpaper_db_url_is_treated_as_unset(monkeypatch) -> None:
    monkeypatch.setenv("CIVICSAFETY_WORKPAPER_DB_URL", "")
    monkeypatch.setenv("CIVICSAFETY_STAFF_API_KEY", "test-only-key")
    _dispose_workpaper_repository()

    stateless = client.post(
        "/api/v1/civicsafety/training-checklist",
        json={"staff_id": "staff-1", "topics": ["SOP"]},
    )
    training_get = client.get("/api/v1/civicsafety/training-checklist/example")
    pio_get = client.get("/api/v1/civicsafety/pio-draft/example")

    _dispose_workpaper_repository()
    monkeypatch.delenv("CIVICSAFETY_WORKPAPER_DB_URL")
    monkeypatch.delenv("CIVICSAFETY_STAFF_API_KEY")

    assert stateless.status_code == 200
    assert stateless.json()["checklist_id"] is None
    for response in (training_get, pio_get):
        assert response.status_code == 503
        detail = response.json()["detail"]
        assert detail["message"] == "Townlight Safety workpaper persistence is not configured."
        assert "Set CIVICSAFETY_WORKPAPER_DB_URL" in detail["fix"]


def test_bad_workpaper_db_url_returns_actionable_503(monkeypatch) -> None:
    monkeypatch.setenv("CIVICSAFETY_WORKPAPER_DB_URL", "not-a-valid-database-url")
    monkeypatch.setenv("CIVICSAFETY_STAFF_API_KEY", "test-only-key")
    _dispose_workpaper_repository()

    try:
        post_training = client.post(
            "/api/v1/civicsafety/training-checklist",
            headers=STAFF_HEADERS,
            json={"staff_id": "staff-1", "topics": ["SOP"]},
        )
        get_training = client.get(
            "/api/v1/civicsafety/training-checklist/example",
            headers=STAFF_HEADERS,
        )
        post_pio = client.post(
            "/api/v1/civicsafety/pio-draft",
            headers=STAFF_HEADERS,
            json={"topic": "road closure", "facts": ["main street closed"]},
        )
        get_pio = client.get(
            "/api/v1/civicsafety/pio-draft/example",
            headers=STAFF_HEADERS,
        )
    finally:
        _dispose_workpaper_repository()
        monkeypatch.delenv("CIVICSAFETY_WORKPAPER_DB_URL")
        monkeypatch.delenv("CIVICSAFETY_STAFF_API_KEY")

    for response in (post_training, get_training, post_pio, get_pio):
        assert response.status_code == 503
        detail = response.json()["detail"]
        assert detail["message"] == "Townlight Safety workpaper persistence is unavailable."
        assert "CIVICSAFETY_WORKPAPER_DB_URL" in detail["fix"]


def test_workpaper_database_failure_after_startup_returns_actionable_503(
    monkeypatch, tmp_path: Path
) -> None:
    db_path = tmp_path / "civicsafety-failure.db"
    monkeypatch.setenv("CIVICSAFETY_WORKPAPER_DB_URL", f"sqlite+pysqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("CIVICSAFETY_STAFF_API_KEY", "test-only-key")
    _dispose_workpaper_repository()
    started = client.post(
        "/api/v1/civicsafety/training-checklist",
        headers=STAFF_HEADERS,
        json={"staff_id": "staff-1", "topics": ["SOP"]},
    )
    assert started.status_code == 200

    def _fail_operational(*_args, **_kwargs):
        raise sa.exc.OperationalError("SELECT 1", {}, Exception("database unavailable"))

    def _fail_os(*_args, **_kwargs):
        raise OSError("database file is unavailable")

    monkeypatch.setattr(SafetyWorkpaperRepository, "create_training", _fail_operational)
    monkeypatch.setattr(SafetyWorkpaperRepository, "get_training", _fail_os)
    monkeypatch.setattr(SafetyWorkpaperRepository, "create_pio", _fail_operational)
    monkeypatch.setattr(SafetyWorkpaperRepository, "get_pio", _fail_os)
    try:
        post_training = client.post(
            "/api/v1/civicsafety/training-checklist",
            headers=STAFF_HEADERS,
            json={"staff_id": "staff-1", "topics": ["SOP"]},
        )
        get_training = client.get(
            "/api/v1/civicsafety/training-checklist/example",
            headers=STAFF_HEADERS,
        )
        post_pio = client.post(
            "/api/v1/civicsafety/pio-draft",
            headers=STAFF_HEADERS,
            json={"topic": "road closure", "facts": ["main street closed"]},
        )
        get_pio = client.get(
            "/api/v1/civicsafety/pio-draft/example",
            headers=STAFF_HEADERS,
        )
    finally:
        _dispose_workpaper_repository()
        monkeypatch.delenv("CIVICSAFETY_WORKPAPER_DB_URL")
        monkeypatch.delenv("CIVICSAFETY_STAFF_API_KEY")

    for response in (post_training, get_training, post_pio, get_pio):
        assert response.status_code == 503
        detail = response.json()["detail"]
        assert detail["message"] == "Townlight Safety workpaper persistence is unavailable."
        assert "CIVICSAFETY_WORKPAPER_DB_URL" in detail["fix"]


def test_persisted_workpaper_text_over_255_characters_returns_422(
    monkeypatch, tmp_path: Path
) -> None:
    db_path = tmp_path / "civicsafety-long-text.db"
    monkeypatch.setenv(
        "CIVICSAFETY_WORKPAPER_DB_URL", f"sqlite+pysqlite:///{db_path.as_posix()}"
    )
    monkeypatch.setenv("CIVICSAFETY_STAFF_API_KEY", "test-only-key")
    _dispose_workpaper_repository()
    try:
        long_text = "x" * 300
        training = client.post(
            "/api/v1/civicsafety/training-checklist",
            headers=STAFF_HEADERS,
            json={"staff_id": long_text, "topics": ["SOP"]},
        )
        assert training.status_code == 422, training.text
        draft = client.post(
            "/api/v1/civicsafety/pio-draft",
            headers=STAFF_HEADERS,
            json={"topic": long_text, "facts": ["main street closed"]},
        )
        assert draft.status_code == 422, draft.text
        assert not db_path.exists()
    finally:
        _dispose_workpaper_repository()
        monkeypatch.delenv("CIVICSAFETY_WORKPAPER_DB_URL")
        monkeypatch.delenv("CIVICSAFETY_STAFF_API_KEY")
