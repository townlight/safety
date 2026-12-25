"""Copy a Safety D20 SQLite store into Core's shared PostgreSQL tables.

``migrate(sqlite_path, engine)`` reads the SQLite D20 store with a read-only
connection and writes every item, revision, approval, link, release receipt and
audit event into PostgreSQL.  Core's shared ``source_approval`` tables hold
items, revisions, approvals and links under ``scope_id="safety-d20"``; Safety's
companion tables (``civicsafety_d20_*``) hold the record kind, publication and
retraction receipts, and the hash-chained audit log.

Revision numbers, content, approvals, SHA-256 digests and audit hashes are
copied exactly; the migrator never recomputes a digest or a hash.  The copy is
idempotent: every row is inserted with ``ON CONFLICT DO NOTHING`` under its
natural key, so a second run adds nothing and reports zero inserts.  The
SQLite file is opened in read-only mode and is never written.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

from civicsafety.d20 import SCOPE_ID
from civicsafety.d20_pg import ensure_safety_schema


def _read(sqlite_path: Path, query: str) -> list[sqlite3.Row]:
    uri = sqlite_path.resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    connection.row_factory = sqlite3.Row
    try:
        return connection.execute(query).fetchall()
    finally:
        connection.close()


def migrate(sqlite_path: str | Path, engine: Engine) -> dict[str, Any]:
    """Copy one Safety D20 SQLite store into Core's PostgreSQL tables."""

    path = Path(sqlite_path)
    if not path.is_file():
        raise FileNotFoundError(f"SQLite D20 store not found: {path}")
    if not isinstance(engine, Engine):
        raise TypeError("engine must be a SQLAlchemy Engine")

    items = _read(path, "SELECT * FROM items ORDER BY created_at, identifier")
    revisions = _read(
        path, "SELECT * FROM revisions ORDER BY identifier, revision"
    )
    approvals = _read(
        path, "SELECT * FROM approvals ORDER BY identifier, revision"
    )
    links = _read(path, "SELECT * FROM links ORDER BY identifier, source_revision")
    releases = _read(
        path, "SELECT * FROM releases ORDER BY identifier, revision"
    )
    audit_events = _read(path, "SELECT * FROM audit_events ORDER BY sequence")

    ensure_safety_schema(engine)
    inserted = {
        "items": 0,
        "revisions": 0,
        "approvals": 0,
        "links": 0,
        "releases": 0,
        "audit_events": 0,
    }

    with engine.begin() as connection:
        for item in items:
            result = connection.execute(
                text(
                    "INSERT INTO townlight_core_source_items "
                    "(scope_id, identifier, current_revision, created_at) "
                    "VALUES (:scope_id, :identifier, :current_revision, :created_at) "
                    "ON CONFLICT (scope_id, identifier) DO NOTHING"
                ),
                {
                    "scope_id": SCOPE_ID,
                    "identifier": item["identifier"],
                    "current_revision": int(item["current_revision"]),
                    "created_at": item["created_at"],
                },
            )
            inserted["items"] += max(result.rowcount, 0)
            connection.execute(
                text(
                    "INSERT INTO civicsafety_d20_items "
                    "(scope_id, identifier, kind, created_at) "
                    "VALUES (:scope_id, :identifier, :kind, :created_at) "
                    "ON CONFLICT (scope_id, identifier) DO NOTHING"
                ),
                {
                    "scope_id": SCOPE_ID,
                    "identifier": item["identifier"],
                    "kind": item["kind"],
                    "created_at": item["created_at"],
                },
            )

        for revision in revisions:
            result = connection.execute(
                text(
                    "INSERT INTO townlight_core_source_revisions "
                    "(scope_id, identifier, revision, content_json, public_json, "
                    "sha256, author_id, author_name, created_at) "
                    "VALUES (:scope_id, :identifier, :revision, "
                    "CAST(:content AS jsonb), CAST(:public AS jsonb), :sha256, "
                    ":author_id, :author_name, :created_at) "
                    "ON CONFLICT (scope_id, identifier, revision) DO NOTHING"
                ),
                {
                    "scope_id": SCOPE_ID,
                    "identifier": revision["identifier"],
                    "revision": int(revision["revision"]),
                    "content": revision["content_json"],
                    "public": revision["public_json"],
                    "sha256": revision["sha256"],
                    "author_id": revision["author_id"],
                    "author_name": revision["author_name"],
                    "created_at": revision["created_at"],
                },
            )
            inserted["revisions"] += max(result.rowcount, 0)

        for approval in approvals:
            result = connection.execute(
                text(
                    "INSERT INTO townlight_core_source_approvals "
                    "(scope_id, identifier, revision, actor_id, actor_name, "
                    "approved_at, sha256, self_approved) "
                    "VALUES (:scope_id, :identifier, :revision, :actor_id, "
                    ":actor_name, :approved_at, :sha256, :self_approved) "
                    "ON CONFLICT (scope_id, identifier, revision) DO NOTHING"
                ),
                {
                    "scope_id": SCOPE_ID,
                    "identifier": approval["identifier"],
                    "revision": int(approval["revision"]),
                    "actor_id": approval["actor_id"],
                    "actor_name": approval["actor_name"],
                    "approved_at": approval["approved_at"],
                    "sha256": approval["sha256"],
                    "self_approved": bool(approval["self_approved"]),
                },
            )
            inserted["approvals"] += max(result.rowcount, 0)

        for link in links:
            result = connection.execute(
                text(
                    "INSERT INTO townlight_core_source_links "
                    "(scope_id, identifier, source_revision, target_kind, target_id, "
                    "created_at) "
                    "VALUES (:scope_id, :identifier, :source_revision, :target_kind, "
                    ":target_id, :created_at) "
                    "ON CONFLICT (scope_id, identifier, source_revision, "
                    "target_kind, target_id) DO NOTHING"
                ),
                {
                    "scope_id": SCOPE_ID,
                    "identifier": link["identifier"],
                    "source_revision": int(link["source_revision"]),
                    "target_kind": link["target_kind"],
                    "target_id": link["target_id"],
                    "created_at": link["created_at"],
                },
            )
            inserted["links"] += max(result.rowcount, 0)

        for release in releases:
            result = connection.execute(
                text(
                    "INSERT INTO civicsafety_d20_releases "
                    "(scope_id, identifier, revision, sha256, published_by, "
                    "published_by_name, published_at, target_kind, target_id, "
                    "retracted_by, retracted_by_name, retracted_at, retract_reason) "
                    "VALUES (:scope_id, :identifier, :revision, :sha256, "
                    ":published_by, :published_by_name, :published_at, :target_kind, "
                    ":target_id, :retracted_by, :retracted_by_name, :retracted_at, "
                    ":retract_reason) "
                    "ON CONFLICT (scope_id, identifier, revision) DO NOTHING"
                ),
                {
                    "scope_id": SCOPE_ID,
                    "identifier": release["identifier"],
                    "revision": int(release["revision"]),
                    "sha256": release["sha256"],
                    "published_by": release["published_by"],
                    "published_by_name": release["published_by_name"],
                    "published_at": release["published_at"],
                    "target_kind": release["target_kind"],
                    "target_id": release["target_id"],
                    "retracted_by": release["retracted_by"],
                    "retracted_by_name": release["retracted_by_name"],
                    "retracted_at": release["retracted_at"],
                    "retract_reason": release["retract_reason"],
                },
            )
            inserted["releases"] += max(result.rowcount, 0)

        for event in audit_events:
            result = connection.execute(
                text(
                    "INSERT INTO civicsafety_d20_audit_events "
                    "(sequence, event_id, scope_id, actor_id, actor_type, "
                    "actor_display_name, action, subject_type, subject_id, "
                    "subject_display_name, source_module, timestamp, metadata, "
                    "previous_hash, current_hash) "
                    "VALUES (:sequence, :event_id, :scope_id, :actor_id, :actor_type, "
                    ":actor_display_name, :action, :subject_type, :subject_id, "
                    ":subject_display_name, :source_module, :timestamp, "
                    "CAST(:metadata AS jsonb), :previous_hash, :current_hash) "
                    "ON CONFLICT DO NOTHING"
                ),
                {
                    "sequence": int(event["sequence"]),
                    "event_id": event["event_id"],
                    "scope_id": event["scope_id"],
                    "actor_id": event["actor_id"],
                    "actor_type": event["actor_type"],
                    "actor_display_name": event["actor_display_name"],
                    "action": event["action"],
                    "subject_type": event["subject_type"],
                    "subject_id": event["subject_id"],
                    "subject_display_name": event["subject_display_name"],
                    "source_module": event["source_module"],
                    "timestamp": event["timestamp"],
                    "metadata": event["metadata_json"],
                    "previous_hash": event["previous_hash"],
                    "current_hash": event["current_hash"],
                },
            )
            inserted["audit_events"] += max(result.rowcount, 0)

        max_sequence = connection.execute(
            text("SELECT COALESCE(MAX(sequence), 0) FROM civicsafety_d20_audit_events")
        ).scalar()
        if max_sequence:
            connection.execute(
                text(
                    "SELECT setval(pg_get_serial_sequence("
                    "'civicsafety_d20_audit_events', 'sequence'), :max_sequence, true)"
                ),
                {"max_sequence": int(max_sequence)},
            )

    found = {
        "items": len(items),
        "revisions": len(revisions),
        "approvals": len(approvals),
        "links": len(links),
        "releases": len(releases),
        "audit_events": len(audit_events),
    }
    return {
        "scope_id": SCOPE_ID,
        "sqlite_path": str(path),
        "found": found,
        "inserted": inserted,
        "skipped": {key: found[key] - inserted[key] for key in found},
    }


__all__ = ["migrate"]
