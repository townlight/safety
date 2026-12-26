"""SQLite store tests for the D20 Safety slice (made-up data only)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from civicsafety.d20 import (
    Conflict,
    InvalidInput,
    NotFound,
    SafetyD20SqliteRepository,
    SafetyPrincipal,
    SelfApprovalProhibited,
    Unauthorized,
)

STAFF = SafetyPrincipal("staff-1", "Staff One", {"city-staff"})
CLERK = SafetyPrincipal("clerk-1", "Clerk One", {"police-records-clerk"})
ADMIN = SafetyPrincipal("admin-1", "Admin One", {"local-admin"})
AUTHOR_CLERK = SafetyPrincipal("clerk-author", "Author Clerk", {"police-records-clerk"})
AUDITOR = SafetyPrincipal("auditor-1", "Auditor One", {"read-only-auditor"})
OUTSIDER = SafetyPrincipal("outsider-1", "Outsider One", {"sunshine-viewer"})

PUBLIC_INFORMATION = {
    "topic": "Library branch road closure",
    "facts": ["Made-up closure on Example Street from 9am to noon.", "Detour via Sample Ave."],
    "internal_notes": "SECRET-INTERNAL-NOTE: do not publish.",
}


def _repo(tmp_path: Path) -> SafetyD20SqliteRepository:
    return SafetyD20SqliteRepository(tmp_path / "d20.sqlite3")


def test_public_information_lifecycle_excludes_private_fields(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    created = repo.create(STAFF, "public_information", **PUBLIC_INFORMATION)
    identifier = created["id"]
    assert created["status"] == "draft"
    assert created["revision"] == 1
    assert len(created["sha256"]) == 64
    assert created["content"]["internal_notes"] == PUBLIC_INFORMATION["internal_notes"]
    assert created["content"]["draft"]
    assert created["content"]["citations"]
    assert "internal_notes" not in created["public"]
    assert set(created["public"]) == {
        "id",
        "kind",
        "revision",
        "topic",
        "draft",
        "citations",
        "public_information_officer_review_required",
        "boundary",
    }

    with pytest.raises(NotFound):
        repo.public_release(identifier)
    assert repo.list_public_releases() == []

    approved = repo.approve(CLERK, identifier, 1, created["sha256"])
    assert approved["status"] == "approved"
    assert approved["approval"]["actor_id"] == "clerk-1"
    assert approved["approval"]["name"] == "Clerk One"
    assert approved["approval"]["sha256"] == created["sha256"]
    with pytest.raises(NotFound):
        repo.public_release(identifier)

    published = repo.publish(ADMIN, identifier, 1, created["sha256"])
    assert published["status"] == "published"
    assert published["release"]["published_by"] == "admin-1"
    assert published["release"]["published_by_name"] == "Admin One"
    assert published["release"]["target_kind"] == "public_release"
    assert len(published["links"]) == 1

    snapshot = repo.public_release(identifier)
    assert snapshot["id"] == identifier
    assert snapshot["revision"] == 1
    assert snapshot["approval"]["name"] == "Clerk One"
    assert "SECRET-INTERNAL-NOTE" not in json.dumps(snapshot)
    assert set(snapshot["content"]) == set(created["public"])
    assert [release["id"] for release in repo.list_public_releases()] == [identifier]

    retracted = repo.retract(CLERK, identifier, 1, "Made-up correction notice.")
    assert retracted["status"] == "retracted"
    assert retracted["release"]["retracted_by"] == "clerk-1"
    assert retracted["release"]["retract_reason"] == "Made-up correction notice."
    with pytest.raises(NotFound):
        repo.public_release(identifier)
    assert repo.list_public_releases() == []

    trail = repo.audit_trail(AUDITOR, identifier)
    assert [event["action"] for event in trail] == ["create", "approve", "publish", "retract"]
    assert [event["actor"]["actor_id"] for event in trail] == [
        "staff-1",
        "clerk-1",
        "admin-1",
        "clerk-1",
    ]
    assert repo.verify_audit_chain() == (True, 4)


def test_self_approval_is_prohibited_and_roles_are_enforced(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    created = repo.create(AUTHOR_CLERK, "public_information", **PUBLIC_INFORMATION)
    identifier = created["id"]

    with pytest.raises(SelfApprovalProhibited):
        repo.approve(AUTHOR_CLERK, identifier, 1, created["sha256"])
    with pytest.raises(Unauthorized):
        repo.approve(STAFF, identifier, 1, created["sha256"])
    with pytest.raises(Unauthorized):
        repo.approve(AUDITOR, identifier, 1, created["sha256"])
    with pytest.raises(Unauthorized):
        repo.create(OUTSIDER, "public_information", **PUBLIC_INFORMATION)
    with pytest.raises(Unauthorized):
        repo.create(AUDITOR, "public_information", **PUBLIC_INFORMATION)
    with pytest.raises(Unauthorized):
        repo.list_items(OUTSIDER)
    with pytest.raises(Unauthorized):
        repo.list_items(AUDITOR)
    with pytest.raises(Unauthorized):
        repo.get(OUTSIDER, identifier)
    with pytest.raises(Unauthorized):
        repo.audit_trail(OUTSIDER)
    with pytest.raises(Unauthorized):
        repo.audit_trail("not-a-principal")  # type: ignore[arg-type]
    assert repo.audit_trail(AUDITOR, identifier)[0]["action"] == "create"
    assert repo.audit_trail(STAFF, identifier)[0]["action"] == "create"

    approved = repo.approve(CLERK, identifier, 1, created["sha256"])
    assert approved["status"] == "approved"
    with pytest.raises(Unauthorized):
        repo.publish(STAFF, identifier, 1, created["sha256"])
    with pytest.raises(Unauthorized):
        repo.retract(STAFF, identifier, 1, "not allowed")
    published = repo.publish(ADMIN, identifier, 1, created["sha256"])
    assert published["status"] == "published"
    # The author (who also holds an approver role) still cannot approve their own draft.
    second = repo.create(AUTHOR_CLERK, "public_information", **PUBLIC_INFORMATION)
    with pytest.raises(SelfApprovalProhibited):
        repo.approve(AUTHOR_CLERK, second["id"], 1, second["sha256"])
    assert repo.approve(CLERK, second["id"], 1, second["sha256"])["status"] == "approved"


def test_approval_requires_exact_revision_and_sha_and_releases_are_unique(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    created = repo.create(STAFF, "public_information", **PUBLIC_INFORMATION)
    identifier = created["id"]
    edited = repo.edit(
        STAFF, identifier, 1, topic="Updated made-up road closure"
    )
    assert edited["revision"] == 2
    assert edited["sha256"] != created["sha256"]
    assert edited["status"] == "draft"

    with pytest.raises(Conflict):
        repo.approve(CLERK, identifier, 1, created["sha256"])
    with pytest.raises(Conflict):
        repo.approve(CLERK, identifier, 2, created["sha256"])
    approved = repo.approve(CLERK, identifier, 2, edited["sha256"])
    assert approved["status"] == "approved"
    with pytest.raises(Conflict):
        repo.approve(ADMIN, identifier, 2, edited["sha256"])
    with pytest.raises(Conflict):
        repo.edit(STAFF, identifier, 1, topic="Stale edit")

    edited_again = repo.edit(STAFF, identifier, 2, facts=["Only one made-up fact."])
    assert edited_again["revision"] == 3
    assert edited_again["status"] == "draft"
    assert edited_again["approval"] is None
    with pytest.raises(Conflict):
        repo.publish(CLERK, identifier, 3, edited_again["sha256"])
    assert repo.get(STAFF, identifier, 2)["status"] == "approved"

    repo.approve(CLERK, identifier, 3, edited_again["sha256"])
    published = repo.publish(CLERK, identifier, 3, edited_again["sha256"])
    assert published["status"] == "published"
    with pytest.raises(NotFound):
        repo.public_release(identifier, 2)
    assert repo.public_release(identifier, 3)["revision"] == 3

    fourth = repo.edit(STAFF, identifier, 3, topic="Another made-up update")
    repo.approve(CLERK, identifier, 4, fourth["sha256"])
    with pytest.raises(Conflict):
        repo.publish(CLERK, identifier, 4, fourth["sha256"])

    with pytest.raises(NotFound):
        repo.retract(CLERK, identifier, 4, "nothing released here")
    with pytest.raises(InvalidInput):
        repo.retract(CLERK, identifier, 3, "   ")
    repo.retract(CLERK, identifier, 3, "Replaced by a correction.")
    with pytest.raises(Conflict):
        repo.retract(CLERK, identifier, 3, "Duplicate retraction.")
    with pytest.raises(Conflict):
        repo.publish(CLERK, identifier, 3, edited_again["sha256"])

    republished = repo.publish(ADMIN, identifier, 4, fourth["sha256"])
    assert republished["status"] == "published"
    assert repo.public_release(identifier)["revision"] == 4
    assert [snapshot["revision"] for snapshot in repo.list_public_releases()] == [4]
    assert repo.verify_audit_chain() == (True, 10)


def test_public_release_resolves_active_release_while_newer_draft_exists(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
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


def test_training_and_statistics_allowlists_and_input_validation(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    training = repo.create(
        STAFF,
        "training_record",
        staff_id="EMP-SECRET-7",
        topics=["Open records basics", "De-escalation refresher"],
        internal_notes="SECRET-TRAINING-NOTE",
    )
    training_id = training["id"]
    assert training["content"]["excludes_cji"] is True
    assert training["public"]["excludes_cji"] is True
    assert training["public"]["supervisor_review_required"] is True
    assert set(training["public"]) == {
        "id",
        "kind",
        "revision",
        "topics",
        "supervisor_review_required",
        "excludes_cji",
    }
    assert "EMP-SECRET-7" not in json.dumps(training["public"])

    stats = repo.create(
        STAFF,
        "aggregate_statistics",
        statistics=[
            {"label": "Made-up calls reviewed", "count": 12},
            {"label": "Made-up training sessions", "count": 3},
        ],
        internal_notes="SECRET-STATS-NOTE",
    )
    stats_id = stats["id"]
    assert stats["content"]["aggregate_only"] is True
    assert stats["content"]["cji_excluded"] is True
    assert stats["public"]["aggregate_only"] is True
    assert stats["public"]["cji_excluded"] is True
    assert stats["public"]["statistics"] == [
        {"label": "Made-up calls reviewed", "count": 12},
        {"label": "Made-up training sessions", "count": 3},
    ]
    assert "SECRET-STATS-NOTE" not in json.dumps(stats["public"])
    assert set(stats["public"]) == {
        "id",
        "kind",
        "revision",
        "statistics",
        "aggregate_only",
        "cji_excluded",
        "boundary",
    }

    for kind, public in (("training_record", training), ("aggregate_statistics", stats)):
        repo.approve(CLERK, public["id"], 1, public["sha256"])
        repo.publish(CLERK, public["id"], 1, public["sha256"])
    snapshot = repo.public_release(training_id)
    assert "SECRET-TRAINING-NOTE" not in json.dumps(snapshot)
    assert "EMP-SECRET-7" not in json.dumps(snapshot)
    assert "SECRET-STATS-NOTE" not in json.dumps(repo.public_release(stats_id))
    assert {release["id"] for release in repo.list_public_releases()} == {
        training_id,
        stats_id,
    }

    with pytest.raises(InvalidInput):
        repo.create(STAFF, "public_information", topic="x", facts=["y"], extra="nope")
    with pytest.raises(InvalidInput):
        repo.create(STAFF, "unknown_kind", topic="x")
    with pytest.raises(InvalidInput):
        repo.create(STAFF, "training_record", staff_id="emp", topics=[])
    with pytest.raises(InvalidInput):
        repo.create(
            STAFF,
            "aggregate_statistics",
            statistics=[{"label": "made-up", "count": -1}],
        )
    with pytest.raises(InvalidInput):
        repo.create(
            STAFF,
            "aggregate_statistics",
            statistics=[{"label": "made-up", "count": True}],
        )
    with pytest.raises(InvalidInput):
        repo.create(
            STAFF,
            "aggregate_statistics",
            statistics=[{"label": "made-up", "count": 1, "extra": 2}],
        )


def test_cji_like_content_is_refused_for_training_and_aggregate_statistics(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    refused_cases = [
        (
            "training_record",
            {
                "staff_id": "EMP-FICTIONAL-1",
                "topics": ["Made-up criminal-history note"],
            },
        ),
        (
            "training_record",
            {
                "staff_id": "CASE-2026-0142",
                "topics": ["Open records basics"],
            },
        ),
        (
            "training_record",
            {
                "staff_id": "EMP-FICTIONAL-2",
                "topics": ["De-escalation refresher"],
                "internal_notes": "Made-up case identifier ABC-123",
            },
        ),
        (
            "aggregate_statistics",
            {
                "statistics": [
                    {"label": "Made-up criminal-history checks", "count": 3},
                ],
            },
        ),
        (
            "aggregate_statistics",
            {
                "statistics": [{"label": "Made-up calls reviewed", "count": 4}],
                "internal_notes": "Made-up SSN 000-00-0000",
            },
        ),
    ]
    for kind, fields in refused_cases:
        with pytest.raises(InvalidInput) as caught:
            repo.create(STAFF, kind, **fields)
        assert str(caught.value).startswith("CJI is excluded:")
        assert "criminal-justice-information-like" in str(caught.value)
    assert repo.list_items(STAFF) == []
    assert repo.verify_audit_chain() == (True, 0)

    allowed_training = repo.create(
        STAFF,
        "training_record",
        staff_id="EMP-FICTIONAL-7",
        topics=["Open records basics", "De-escalation refresher"],
        internal_notes="Made-up internal note.",
    )
    allowed_stats = repo.create(
        STAFF,
        "aggregate_statistics",
        statistics=[
            {"label": "Made-up calls reviewed", "count": 12},
            {"label": "Made-up training sessions 2026", "count": 3},
        ],
        internal_notes="Made-up stats note.",
    )
    with pytest.raises(InvalidInput) as training_edit:
        repo.edit(
            STAFF,
            allowed_training["id"],
            1,
            topics=["Made-up case identifier ABC-123"],
        )
    assert "training record topic 1" in str(training_edit.value)
    with pytest.raises(InvalidInput) as stats_edit:
        repo.edit(
            STAFF,
            allowed_stats["id"],
            1,
            statistics=[{"label": "Case 2026-0142 arrests", "count": 2}],
        )
    assert "aggregate statistic label 1" in str(stats_edit.value)
    assert repo.get(STAFF, allowed_training["id"])["revision"] == 1
    assert repo.get(STAFF, allowed_stats["id"])["revision"] == 1
    assert len(repo.list_items(STAFF)) == 2
    assert repo.verify_audit_chain() == (True, 2)


def test_audit_tampering_is_detected_and_store_reopens(tmp_path: Path) -> None:
    db_path = tmp_path / "d20.sqlite3"
    repo = SafetyD20SqliteRepository(db_path)
    created = repo.create(STAFF, "public_information", **PUBLIC_INFORMATION)
    repo.approve(CLERK, created["id"], 1, created["sha256"])

    reopened = SafetyD20SqliteRepository(db_path)
    assert reopened.get(STAFF, created["id"])["status"] == "approved"
    assert reopened.verify_audit_chain() == (True, 2)

    connection = sqlite3.connect(db_path)
    try:
        connection.execute(
            "UPDATE audit_events SET metadata_json = ? WHERE sequence = 1",
            (json.dumps({"kind": "tampered"}),),
        )
        connection.commit()
    finally:
        connection.close()
    assert reopened.verify_audit_chain() == (False, 2)
