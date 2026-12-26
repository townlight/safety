"""PostgreSQL D20 tests and SQLite-to-PostgreSQL migration tests.

Uses the ``engine`` fixture from ``tests/_pg.py``: a database migrated with
``townlight_core.migrations.runner.upgrade_to_head``, either from
``TOWNLIGHT_SAFETY_TEST_PG_URL`` or from a testcontainers PostgreSQL container,
or they skip when neither is available.  Made-up data only.
"""

from __future__ import annotations

import json

import pytest
import sqlalchemy as sa

from _pg import TABLES as _TABLES  # noqa: F401 - shared fixture table list
from _pg import engine, pg_database  # noqa: F401 - pytest fixtures
from civicsafety.d20 import (
    SCOPE_ID,
    Conflict,
    InvalidInput,
    NotFound,
    SafetyD20SqliteRepository,
    SafetyPrincipal,
    SelfApprovalProhibited,
    Unauthorized,
)
from civicsafety.d20_pg import SafetyD20PgRepository, ensure_safety_schema
from civicsafety.migrate_sqlite_to_pg import migrate

STAFF = SafetyPrincipal("staff-1", "Staff One", {"city-staff"})
CLERK = SafetyPrincipal("clerk-1", "Clerk One", {"police-records-clerk"})
ADMIN = SafetyPrincipal("admin-1", "Admin One", {"local-admin"})
AUTHOR_CLERK = SafetyPrincipal("clerk-author", "Author Clerk", {"police-records-clerk"})
AUDITOR = SafetyPrincipal("auditor-1", "Auditor One", {"read-only-auditor"})
OUTSIDER = SafetyPrincipal("outsider-1", "Outsider One", {"sunshine-viewer"})

SECRET = "SECRET-INTERNAL-NOTE: do not publish."
PUBLIC_INFORMATION = {
    "topic": "Library branch road closure",
    "facts": ["Made-up closure on Example Street from 9am to noon."],
    "internal_notes": SECRET,
}
PUBLIC_INFORMATION_KEYS = {
    "id",
    "kind",
    "revision",
    "topic",
    "draft",
    "citations",
    "public_information_officer_review_required",
    "boundary",
}


@pytest.fixture()
def repo(engine):  # noqa: F811 - pytest fixture
    return SafetyD20PgRepository(engine)


def test_pg_schema_is_idempotent_and_core_tables_required(engine) -> None:  # noqa: F811
    ensure_safety_schema(engine)
    ensure_safety_schema(engine)
    repository = SafetyD20PgRepository(engine)
    created = repository.create(STAFF, "public_information", **PUBLIC_INFORMATION)
    assert created["status"] == "draft"
    assert repository.verify_audit_chain() == (True, 1)


def test_pg_lifecycle_public_release_retraction_and_audit(repo) -> None:
    created = repo.create(STAFF, "public_information", **PUBLIC_INFORMATION)
    identifier = created["id"]
    assert created["revision"] == 1
    assert created["status"] == "draft"
    assert created["content"]["internal_notes"] == SECRET
    assert len(created["sha256"]) == 64
    assert set(created["public"]) == PUBLIC_INFORMATION_KEYS
    assert SECRET not in json.dumps(created["public"])

    with pytest.raises(NotFound):
        repo.public_release(identifier)
    assert repo.list_public_releases() == []

    with pytest.raises(Unauthorized):
        repo.approve(STAFF, identifier, 1, created["sha256"])
    with pytest.raises(Unauthorized):
        repo.create(OUTSIDER, "public_information", **PUBLIC_INFORMATION)
    with pytest.raises(Unauthorized):
        repo.list_items(AUDITOR)
    with pytest.raises(Unauthorized):
        repo.audit_trail(OUTSIDER)
    assert repo.audit_trail(AUDITOR, identifier)[0]["action"] == "create"

    with pytest.raises(SelfApprovalProhibited):
        own = repo.create(AUTHOR_CLERK, "public_information", **PUBLIC_INFORMATION)
        repo.approve(AUTHOR_CLERK, own["id"], 1, own["sha256"])
    assert repo.approve(CLERK, own["id"], 1, own["sha256"])["status"] == "approved"

    edited = repo.edit(STAFF, identifier, 1, topic="Updated made-up road closure")
    assert edited["revision"] == 2
    assert edited["status"] == "draft"
    assert edited["sha256"] != created["sha256"]
    with pytest.raises(Conflict):
        repo.approve(CLERK, identifier, 1, created["sha256"])
    with pytest.raises(Conflict):
        repo.approve(CLERK, identifier, 2, created["sha256"])
    with pytest.raises(Conflict):
        repo.edit(STAFF, identifier, 1, topic="Stale edit")
    with pytest.raises(Conflict):
        repo.publish(CLERK, identifier, 2, edited["sha256"])

    approved = repo.approve(CLERK, identifier, 2, edited["sha256"])
    assert approved["status"] == "approved"
    assert approved["approval"]["name"] == "Clerk One"
    with pytest.raises(Conflict):
        repo.approve(ADMIN, identifier, 2, edited["sha256"])
    with pytest.raises(Unauthorized):
        repo.publish(STAFF, identifier, 2, edited["sha256"])

    published = repo.publish(ADMIN, identifier, 2, edited["sha256"])
    assert published["status"] == "published"
    assert published["release"]["published_by"] == "admin-1"
    assert published["release"]["published_by_name"] == "Admin One"
    assert len(published["links"]) == 1
    snapshot = repo.public_release(identifier)
    assert snapshot["revision"] == 2
    assert snapshot["approval"]["name"] == "Clerk One"
    assert set(snapshot["content"]) == PUBLIC_INFORMATION_KEYS
    assert SECRET not in json.dumps(snapshot)
    assert [release["id"] for release in repo.list_public_releases()] == [identifier]

    third = repo.edit(STAFF, identifier, 2, facts=["Only one made-up fact."])
    assert third["revision"] == 3
    repo.approve(CLERK, identifier, 3, third["sha256"])
    with pytest.raises(Conflict):
        repo.publish(CLERK, identifier, 3, third["sha256"])
    with pytest.raises(NotFound):
        repo.retract(CLERK, identifier, 3, "nothing released here")
    with pytest.raises(InvalidInput):
        repo.retract(CLERK, identifier, 2, "   ")
    retracted = repo.retract(CLERK, identifier, 2, "Replaced by a correction.")
    assert retracted["status"] == "retracted"
    assert retracted["release"]["retract_reason"] == "Replaced by a correction."
    with pytest.raises(Conflict):
        repo.retract(CLERK, identifier, 2, "Duplicate retraction.")
    with pytest.raises(NotFound):
        repo.public_release(identifier, 2)
    republished = repo.publish(CLERK, identifier, 3, third["sha256"])
    assert republished["status"] == "published"
    assert [snap["revision"] for snap in repo.list_public_releases()] == [3]

    trail = repo.audit_trail(AUDITOR, identifier)
    assert [event["action"] for event in trail] == [
        "create",
        "edit",
        "approve",
        "publish",
        "edit",
        "approve",
        "retract",
        "publish",
    ]
    assert [event["actor"]["actor_id"] for event in trail] == [
        "staff-1",
        "staff-1",
        "clerk-1",
        "admin-1",
        "staff-1",
        "clerk-1",
        "clerk-1",
        "clerk-1",
    ]
    # One extra event: the self-approval test item was created and approved.
    assert repo.verify_audit_chain() == (True, 10)


def test_pg_public_release_resolves_active_release_while_newer_draft_exists(repo) -> None:
    created = repo.create(STAFF, "public_information", **PUBLIC_INFORMATION)
    identifier = created["id"]
    repo.approve(CLERK, identifier, 1, created["sha256"])
    repo.publish(CLERK, identifier, 1, created["sha256"])
    edited = repo.edit(STAFF, identifier, 1, topic="Updated made-up road closure")
    assert edited["revision"] == 2
    assert edited["status"] == "draft"

    assert [release["id"] for release in repo.list_public_releases()] == [identifier]
    snapshot = repo.public_release(identifier)
    assert snapshot["revision"] == 1
    assert snapshot["sha256"] == created["sha256"]
    assert snapshot["content"]["topic"] == PUBLIC_INFORMATION["topic"]
    with pytest.raises(NotFound):
        repo.public_release(identifier, 2)

    repo.retract(CLERK, identifier, 1, "Retracting the published revision.")
    with pytest.raises(NotFound):
        repo.public_release(identifier)
    assert repo.list_public_releases() == []


def test_pg_training_and_statistics_public_allowlist(repo) -> None:
    with pytest.raises(InvalidInput) as training_refusal:
        repo.create(
            STAFF,
            "training_record",
            staff_id="EMP-FICTIONAL-1",
            topics=["Made-up criminal-history note"],
        )
    assert str(training_refusal.value).startswith("CJI is excluded:")
    with pytest.raises(InvalidInput) as stats_refusal:
        repo.create(
            STAFF,
            "aggregate_statistics",
            statistics=[{"label": "Made-up case identifier ABC-123", "count": 2}],
        )
    assert str(stats_refusal.value).startswith("CJI is excluded:")
    assert repo.list_items(STAFF) == []

    training = repo.create(
        STAFF,
        "training_record",
        staff_id="EMP-SECRET-7",
        topics=["Open records basics", "De-escalation refresher"],
        internal_notes="SECRET-TRAINING-NOTE",
    )
    assert training["content"]["excludes_cji"] is True
    assert set(training["public"]) == {
        "id",
        "kind",
        "revision",
        "topics",
        "supervisor_review_required",
        "excludes_cji",
    }
    stats = repo.create(
        STAFF,
        "aggregate_statistics",
        statistics=[{"label": "Made-up reviewed calls", "count": 12}],
        internal_notes="SECRET-STATS-NOTE",
    )
    assert set(stats["public"]) == {
        "id",
        "kind",
        "revision",
        "statistics",
        "aggregate_only",
        "cji_excluded",
        "boundary",
    }
    for item in (training, stats):
        repo.approve(CLERK, item["id"], 1, item["sha256"])
        repo.publish(CLERK, item["id"], 1, item["sha256"])
    training_snapshot = repo.public_release(training["id"])
    assert "EMP-SECRET-7" not in json.dumps(training_snapshot)
    assert "SECRET-TRAINING-NOTE" not in json.dumps(training_snapshot)
    stats_snapshot = repo.public_release(stats["id"])
    assert "SECRET-STATS-NOTE" not in json.dumps(stats_snapshot)
    assert stats_snapshot["content"]["aggregate_only"] is True
    assert stats_snapshot["content"]["cji_excluded"] is True
    assert {release["id"] for release in repo.list_public_releases()} == {
        training["id"],
        stats["id"],
    }


def test_pg_database_enforces_append_only_audit_and_approval_fk(engine, repo) -> None:  # noqa: F811
    created = repo.create(STAFF, "public_information", **PUBLIC_INFORMATION)
    identifier = created["id"]
    with engine.connect() as connection:
        event_id = connection.execute(
            sa.text("SELECT event_id FROM civicsafety_d20_audit_events LIMIT 1")
        ).scalar_one()
    with pytest.raises(sa.exc.DBAPIError):
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "UPDATE civicsafety_d20_audit_events SET action = 'tampered' "
                    "WHERE event_id = :event_id"
                ),
                {"event_id": event_id},
            )
    with pytest.raises(sa.exc.DBAPIError):
        with engine.begin() as connection:
            connection.execute(
                sa.text("DELETE FROM civicsafety_d20_audit_events WHERE event_id = :event_id"),
                {"event_id": event_id},
            )
    assert repo.verify_audit_chain() == (True, 1)

    edited = repo.edit(STAFF, identifier, 1, topic="Updated made-up road closure")
    with pytest.raises(sa.exc.IntegrityError):
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "INSERT INTO civicsafety_d20_releases "
                    "(scope_id, identifier, revision, sha256, published_by, "
                    "published_by_name, published_at, target_kind, target_id) "
                    "VALUES (:scope_id, :identifier, :revision, :sha256, "
                    "'clerk-1', 'Clerk One', now(), 'public_release', :identifier)"
                ),
                {
                    "scope_id": SCOPE_ID,
                    "identifier": identifier,
                    "revision": 2,
                    "sha256": edited["sha256"],
                },
            )

    repo.approve(CLERK, identifier, 2, edited["sha256"])
    repo.publish(CLERK, identifier, 2, edited["sha256"])
    third = repo.edit(STAFF, identifier, 2, topic="Third made-up topic")
    repo.approve(CLERK, identifier, 3, third["sha256"])
    with pytest.raises(sa.exc.IntegrityError):
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "INSERT INTO civicsafety_d20_releases "
                    "(scope_id, identifier, revision, sha256, published_by, "
                    "published_by_name, published_at, target_kind, target_id) "
                    "VALUES (:scope_id, :identifier, 3, :sha256, "
                    "'clerk-1', 'Clerk One', now(), 'public_release', :identifier)"
                ),
                {
                    "scope_id": SCOPE_ID,
                    "identifier": identifier,
                    "sha256": third["sha256"],
                },
            )


def _build_sqlite_store(path):
    repository = SafetyD20SqliteRepository(path)
    first = repository.create(STAFF, "public_information", **PUBLIC_INFORMATION)
    first = repository.edit(STAFF, first["id"], 1, topic="Updated made-up road closure")
    repository.approve(CLERK, first["id"], 2, first["sha256"])
    repository.publish(CLERK, first["id"], 2, first["sha256"])
    repository.retract(CLERK, first["id"], 2, "Replaced by a correction.")
    second = repository.create(
        STAFF,
        "training_record",
        staff_id="EMP-SECRET-7",
        topics=["Open records basics"],
        internal_notes="SECRET-TRAINING-NOTE",
    )
    repository.approve(CLERK, second["id"], 1, second["sha256"])
    repository.publish(CLERK, second["id"], 1, second["sha256"])
    return repository, first["id"], second["id"]


def test_pg_migration_copies_exactly_verifies_and_is_idempotent(tmp_path, engine) -> None:  # noqa: F811
    sqlite_path = tmp_path / "d20.sqlite3"
    sqlite_repo, first_id, second_id = _build_sqlite_store(sqlite_path)
    sqlite_trail = sqlite_repo.audit_trail(AUDITOR)
    assert len(sqlite_trail) == 8
    before_bytes = sqlite_path.read_bytes()

    report = migrate(sqlite_path, engine)
    expected = {
        "items": 2,
        "revisions": 3,
        "approvals": 2,
        "links": 2,
        "releases": 2,
        "audit_events": 8,
    }
    assert report["scope_id"] == SCOPE_ID
    assert report["found"] == expected
    assert report["inserted"] == expected
    assert report["skipped"] == {key: 0 for key in expected}
    assert sqlite_path.read_bytes() == before_bytes

    pg_repo = SafetyD20PgRepository(engine)
    for identifier, revisions in ((first_id, (1, 2)), (second_id, (1,))):
        for revision in revisions:
            old = sqlite_repo.get(STAFF, identifier, revision)
            new = pg_repo.get(STAFF, identifier, revision)
            assert new["sha256"] == old["sha256"]
            assert new["content"] == old["content"]
            assert new["status"] == old["status"]
            assert new["author"] == old["author"]
            assert len(new["links"]) == len(old["links"])
            if old["links"]:
                assert new["links"][0]["target_kind"] == old["links"][0]["target_kind"]
                assert new["links"][0]["target_id"] == old["links"][0]["target_id"]
            if old["approval"] is not None:
                assert new["approval"]["actor_id"] == old["approval"]["actor_id"]
                assert new["approval"]["name"] == old["approval"]["name"]
                assert new["approval"]["sha256"] == old["approval"]["sha256"]
            if old["release"] is not None:
                assert new["release"]["published_by"] == old["release"]["published_by"]
                assert new["release"]["published_by_name"] == old["release"]["published_by_name"]
                assert new["release"]["retract_reason"] == old["release"]["retract_reason"]
                assert new["release"]["retracted_by"] == old["release"]["retracted_by"]

    pg_trail = pg_repo.audit_trail(AUDITOR)
    assert [event["event_id"] for event in pg_trail] == [
        event["event_id"] for event in sqlite_trail
    ]
    assert [event["current_hash"] for event in pg_trail] == [
        event["current_hash"] for event in sqlite_trail
    ]
    assert [event["action"] for event in pg_trail] == [
        event["action"] for event in sqlite_trail
    ]
    assert pg_repo.verify_audit_chain() == (True, 8)

    releases = pg_repo.list_public_releases()
    assert [release["id"] for release in releases] == [second_id]
    assert "SECRET-TRAINING-NOTE" not in json.dumps(releases[0])
    assert "EMP-SECRET-7" not in json.dumps(releases[0])

    second_report = migrate(sqlite_path, engine)
    assert second_report["inserted"] == {key: 0 for key in expected}
    assert second_report["skipped"] == expected
    assert sqlite_path.read_bytes() == before_bytes

    # The PostgreSQL audit sequence continues after the migrated rows.
    fresh = pg_repo.create(
        STAFF,
        "aggregate_statistics",
        statistics=[{"label": "Made-up reviewed calls", "count": 4}],
    )
    assert fresh["status"] == "draft"
    assert pg_repo.verify_audit_chain() == (True, 9)
    assert pg_repo.audit_trail(AUDITOR)[-1]["action"] == "create"
