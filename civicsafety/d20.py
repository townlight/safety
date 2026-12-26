"""D20 Safety slice: approved public information, non-sensitive training, reviewed stats.

This module holds the shared D20 record rules and the SQLite-backed store.  The
PostgreSQL store in :mod:`civicsafety.d20_pg` implements the same API on
Townlight Core's shared ``source_approval`` tables under ``scope_id="safety-d20"``.

Promise 5 ("People decide"): every record starts as a draft.  A named approver
must approve one exact revision and its SHA-256 before that revision can be
published, and a named person must retract a release.  Draft, approved-only and
retracted revisions never appear in the public output.  No AI role and no
auto-publish path exists here.

Every state change (create, edit, approve, publish, retract) appends one event
to a hash-chained audit log built with ``townlight_core.audit`` primitives.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from townlight_core.audit import AuditActor, AuditEvent, AuditSubject, record_event, verify_chain
from townlight_core.source_approval import (
    Conflict,
    InvalidInput,
    NotFound,
    SelfApprovalPolicy,
    SelfApprovalProhibited,
    SourceApprovalError,
    canonical_json,
    canonical_sha256,
    ensure_approval_allowed,
)

from civicsafety.cji import ensure_no_cji_like_content
from civicsafety.pio import draft_public_information_update
from civicsafety.stats import PublicSafetyStatistic, summarize_public_statistics
from civicsafety.training import build_training_checklist

SCOPE_ID = "safety-d20"
SOURCE_MODULE = "civicsafety"
PUBLIC_RELEASE_TARGET_KIND = "public_release"
KINDS = ("public_information", "training_record", "aggregate_statistics")

# Role ids are the Core registry ids (townlight_core.auth.roles); spine S1 wires
# the host-injected identity and department grants later.
STAFF_ROLES = frozenset({"city-staff", "police-records-clerk", "local-admin"})
APPROVER_ROLES = frozenset({"police-records-clerk", "local-admin"})
AUDITOR_ROLES = frozenset({"read-only-auditor"})
AUDIT_READ_ROLES = STAFF_ROLES | AUDITOR_ROLES

_ALLOWED_FIELDS: dict[str, tuple[str, ...]] = {
    "public_information": ("topic", "facts", "internal_notes"),
    "training_record": ("staff_id", "topics", "internal_notes"),
    "aggregate_statistics": ("statistics", "internal_notes"),
}

MAX_TEXT = 200
MAX_BODY = 5000
MAX_LIST_ITEMS = 200


class Unauthorized(PermissionError):
    """The principal may not perform the requested D20 operation."""


@dataclass(frozen=True)
class SafetyPrincipal:
    """Host-injected staff identity.  Never built from untrusted request JSON."""

    actor_id: str
    display_name: str
    roles: frozenset[str]

    def __post_init__(self) -> None:
        object.__setattr__(self, "roles", frozenset(self.roles))


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


def _text(value: Any, field: str, maximum: int, *, allow_blank: bool = False) -> str:
    if not isinstance(value, str):
        raise InvalidInput(f"{field} must be a string")
    stripped = value.strip()
    if not stripped and not allow_blank:
        raise InvalidInput(f"{field} must not be blank")
    if len(stripped) > maximum:
        raise InvalidInput(f"{field} is too long")
    return stripped


def _positive_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise InvalidInput(f"{field} must be a positive integer")
    return value


def _non_negative_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise InvalidInput(f"{field} must be a non-negative integer")
    return value


def _identifier(value: Any) -> str:
    return _text(value, "identifier", MAX_TEXT)


def _kind(value: Any) -> str:
    if not isinstance(value, str) or value not in KINDS:
        raise InvalidInput(f"kind must be one of: {', '.join(KINDS)}")
    return value


def _text_list(value: Any, field: str, *, item_max: int, max_items: int = 50) -> list[str]:
    if not isinstance(value, list) or not 1 <= len(value) <= max_items:
        raise InvalidInput(f"{field} must be a list of 1 to {max_items} strings")
    return [_text(item, field, item_max) for item in value]


def normalize_fields(kind: str, fields: dict[str, Any]) -> dict[str, Any]:
    """Validate the allowed D20 fields for ``kind`` and return the stored content."""

    kind = _kind(kind)
    if not isinstance(fields, dict):
        raise InvalidInput("fields must be an object")
    unknown = set(fields) - set(_ALLOWED_FIELDS[kind])
    if unknown:
        raise InvalidInput(f"unknown fields: {', '.join(sorted(unknown))}")
    internal_notes = _text(
        fields.get("internal_notes", ""), "internal_notes", MAX_BODY, allow_blank=True
    )
    if kind == "public_information":
        if "topic" not in fields:
            raise InvalidInput("topic is required")
        if "facts" not in fields:
            raise InvalidInput("facts is required")
        topic = _text(fields["topic"], "topic", MAX_TEXT)
        facts = _text_list(fields["facts"], "facts", item_max=500)
        draft = draft_public_information_update(topic, facts)
        return {
            "topic": topic,
            "facts": facts,
            "draft": draft.draft,
            "citations": list(draft.citations),
            "public_information_officer_review_required": (
                draft.public_information_officer_review_required
            ),
            "boundary": draft.boundary,
            "internal_notes": internal_notes,
        }
    if kind == "training_record":
        if "staff_id" not in fields:
            raise InvalidInput("staff_id is required")
        if "topics" not in fields:
            raise InvalidInput("topics is required")
        staff_id = _text(fields["staff_id"], "staff_id", 128)
        topics = _text_list(fields["topics"], "topics", item_max=MAX_TEXT)
        ensure_no_cji_like_content(staff_id, "training record staff_id")
        for index, topic in enumerate(topics, start=1):
            ensure_no_cji_like_content(topic, f"training record topic {index}")
        ensure_no_cji_like_content(internal_notes, "training record internal notes")
        checklist = build_training_checklist(staff_id, topics)
        return {
            "staff_id": staff_id,
            "topics": list(checklist.topics),
            "supervisor_review_required": checklist.supervisor_review_required,
            "excludes_cji": checklist.excludes_cji,
            "internal_notes": internal_notes,
        }
    if "statistics" not in fields:
        raise InvalidInput("statistics is required")
    raw_statistics = fields["statistics"]
    if not isinstance(raw_statistics, list) or not 1 <= len(raw_statistics) <= MAX_LIST_ITEMS:
        raise InvalidInput(f"statistics must be a list of 1 to {MAX_LIST_ITEMS} entries")
    statistics: list[PublicSafetyStatistic] = []
    for index, entry in enumerate(raw_statistics, start=1):
        if not isinstance(entry, dict):
            raise InvalidInput("each statistic must be an object with label and count")
        unknown_entry = set(entry) - {"label", "count"}
        if unknown_entry:
            raise InvalidInput(f"unknown statistic fields: {', '.join(sorted(unknown_entry))}")
        if "label" not in entry or "count" not in entry:
            raise InvalidInput("each statistic requires label and count")
        label = _text(entry["label"], "label", MAX_TEXT)
        ensure_no_cji_like_content(label, f"aggregate statistic label {index}")
        statistics.append(
            PublicSafetyStatistic(
                label=label,
                count=_non_negative_int(entry["count"], "count"),
            )
        )
    ensure_no_cji_like_content(internal_notes, "aggregate statistics internal notes")
    summary = summarize_public_statistics(statistics)
    return {
        "statistics": [{"label": item.label, "count": item.count} for item in summary.statistics],
        "aggregate_only": summary.aggregate_only,
        "cji_excluded": summary.cji_excluded,
        "boundary": summary.boundary,
        "internal_notes": internal_notes,
    }


def extract_inputs(kind: str, content: dict[str, Any]) -> dict[str, Any]:
    """Return the editable input fields of a stored revision's content."""

    if kind == "public_information":
        return {
            "topic": content["topic"],
            "facts": list(content["facts"]),
            "internal_notes": content.get("internal_notes", ""),
        }
    if kind == "training_record":
        return {
            "staff_id": content["staff_id"],
            "topics": list(content["topics"]),
            "internal_notes": content.get("internal_notes", ""),
        }
    return {
        "statistics": [
            {"label": entry["label"], "count": entry["count"]}
            for entry in content["statistics"]
        ],
        "internal_notes": content.get("internal_notes", ""),
    }


def public_fields(kind: str, content: dict[str, Any]) -> dict[str, Any]:
    """Return the allowlisted public fields for one kind; private fields never appear."""

    if kind == "public_information":
        return {
            "topic": content["topic"],
            "draft": content["draft"],
            "citations": list(content["citations"]),
            "public_information_officer_review_required": content[
                "public_information_officer_review_required"
            ],
            "boundary": content["boundary"],
        }
    if kind == "training_record":
        return {
            "topics": list(content["topics"]),
            "supervisor_review_required": content["supervisor_review_required"],
            "excludes_cji": content["excludes_cji"],
        }
    return {
        "statistics": [
            {"label": entry["label"], "count": entry["count"]}
            for entry in content["statistics"]
        ],
        "aggregate_only": content["aggregate_only"],
        "cji_excluded": content["cji_excluded"],
        "boundary": content["boundary"],
    }


def public_projection(
    identifier: str, revision: int, kind: str, content: dict[str, Any]
) -> dict[str, Any]:
    """Return the public view of one revision built only from the allowlist."""

    return {
        "id": identifier,
        "kind": kind,
        "revision": revision,
        **public_fields(kind, content),
    }


def item_status(approval: dict[str, Any] | None, release: dict[str, Any] | None) -> str:
    """Derive the visible state of one revision from its approval and release rows."""

    if release is not None:
        return "retracted" if release.get("retracted_at") is not None else "published"
    if approval is not None:
        return "approved"
    return "draft"


def _check_principal(principal: Any) -> SafetyPrincipal:
    if not isinstance(principal, SafetyPrincipal):
        raise Unauthorized("trusted principal required")
    if not isinstance(principal.actor_id, str) or not principal.actor_id.strip():
        raise Unauthorized("actor_id must be nonblank")
    if len(principal.actor_id.strip()) > 128:
        raise Unauthorized("actor_id is too long")
    if not isinstance(principal.display_name, str) or not principal.display_name.strip():
        raise Unauthorized("display_name must be nonblank")
    if len(principal.display_name.strip()) > 200:
        raise Unauthorized("display_name is too long")
    return principal


def _require_role(principal: Any, roles: frozenset[str], label: str) -> SafetyPrincipal:
    checked = _check_principal(principal)
    if not (checked.roles & roles):
        raise Unauthorized(f"{label} role required")
    return checked


def require_staff(principal: Any) -> SafetyPrincipal:
    return _require_role(principal, STAFF_ROLES, "staff")


def require_approver(principal: Any) -> SafetyPrincipal:
    return _require_role(principal, APPROVER_ROLES, "police-records-clerk or local-admin")


def require_audit_reader(principal: Any) -> SafetyPrincipal:
    return _require_role(principal, AUDIT_READ_ROLES, "staff or read-only-auditor")


def check_publishable_approval(
    *,
    approval: dict[str, Any] | None,
    revision_sha256: str,
    expected_sha256: str,
) -> None:
    """Refuse publication unless the exact revision carries a matching approval."""

    if approval is None:
        raise Conflict("revision must be approved before publishing")
    if approval.get("sha256") != revision_sha256 or approval.get("sha256") != expected_sha256:
        raise Conflict("approval does not match the revision sha256")


def approval_dict(
    *,
    actor_id: str,
    actor_name: str,
    approved_at: Any,
    revision: int,
    sha256: str,
) -> dict[str, Any]:
    return {
        "actor_id": actor_id,
        "name": actor_name,
        "approved_at": _iso(approved_at),
        "revision": revision,
        "sha256": sha256,
    }


def release_dict(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "revision": row["revision"],
        "sha256": row["sha256"],
        "published_by": row["published_by"],
        "published_by_name": row["published_by_name"],
        "published_at": _iso(row["published_at"]),
        "target_kind": row["target_kind"],
        "target_id": row["target_id"],
        "retracted_by": row["retracted_by"],
        "retracted_by_name": row["retracted_by_name"],
        "retracted_at": _iso(row["retracted_at"]),
        "retract_reason": row["retract_reason"],
    }


def published_dict(release: dict[str, Any]) -> dict[str, Any]:
    return {
        "published_by": release["published_by"],
        "published_by_name": release["published_by_name"],
        "published_at": release["published_at"],
        "target_kind": release["target_kind"],
        "target_id": release["target_id"],
    }


def public_snapshot_doc(
    *,
    identifier: str,
    revision: int,
    kind: str,
    sha256: str,
    content: dict[str, Any],
    approval: dict[str, Any],
    release: dict[str, Any],
) -> dict[str, Any]:
    return {
        "id": identifier,
        "kind": kind,
        "revision": revision,
        "sha256": sha256,
        "content": public_projection(identifier, revision, kind, content),
        "approval": approval,
        "published": published_dict(release),
    }


def staff_item_doc(
    *,
    identifier: str,
    revision: int,
    kind: str,
    sha256: str,
    content: dict[str, Any],
    approval: dict[str, Any] | None,
    release: dict[str, Any] | None,
    links: list[dict[str, Any]],
    author: dict[str, str],
    created_at: Any,
) -> dict[str, Any]:
    return {
        "id": identifier,
        "kind": kind,
        "revision": revision,
        "sha256": sha256,
        "status": item_status(approval, release),
        "content": content,
        "public": public_projection(identifier, revision, kind, content),
        "approval": approval,
        "release": release,
        "links": links,
        "author": author,
        "created_at": _iso(created_at),
    }


def link_dict(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "identifier": row["identifier"],
        "source_revision": row["source_revision"],
        "target_kind": row["target_kind"],
        "target_id": row["target_id"],
        "created_at": _iso(row["created_at"]),
    }


# --------------------------------------------------------------------- audit


def build_audit_event(
    last_event: AuditEvent | None,
    *,
    actor_id: str,
    actor_display_name: str,
    action: str,
    subject_type: str,
    subject_id: str,
    metadata: dict[str, Any] | None = None,
    timestamp: datetime | None = None,
) -> AuditEvent:
    """Chain and seal one audit event with the Townlight Core audit primitives."""

    return record_event(
        [last_event] if last_event is not None else None,
        actor=AuditActor(
            actor_id=actor_id,
            actor_type="staff",
            display_name=actor_display_name,
        ),
        action=action,
        subject=AuditSubject(subject_id=subject_id, subject_type=subject_type),
        source_module=SOURCE_MODULE,
        timestamp=timestamp or _now(),
        metadata=metadata or {},
    )


def audit_event_to_row(event: AuditEvent, *, scope_id: str = SCOPE_ID) -> dict[str, Any]:
    return {
        "event_id": event.event_id,
        "scope_id": scope_id,
        "actor_id": event.actor.actor_id,
        "actor_type": event.actor.actor_type,
        "actor_display_name": event.actor.display_name,
        "action": event.action,
        "subject_type": event.subject.subject_type,
        "subject_id": event.subject.subject_id,
        "subject_display_name": event.subject.display_name,
        "source_module": event.source_module,
        "timestamp": event.timestamp,
        "metadata": event.metadata,
        "previous_hash": event.previous_hash,
        "current_hash": event.current_hash,
    }


def audit_row_to_event(row: dict[str, Any]) -> AuditEvent:
    timestamp = row["timestamp"]
    if isinstance(timestamp, str):
        timestamp = datetime.fromisoformat(timestamp)
    metadata = row["metadata"] if "metadata" in row else row.get("metadata_json")
    if isinstance(metadata, str):
        metadata = json.loads(metadata)
    return AuditEvent(
        event_id=row["event_id"],
        actor=AuditActor(
            actor_id=row["actor_id"],
            actor_type=row["actor_type"],
            display_name=row["actor_display_name"],
        ),
        action=row["action"],
        subject=AuditSubject(
            subject_id=row["subject_id"],
            subject_type=row["subject_type"],
            display_name=row["subject_display_name"],
        ),
        source_module=row["source_module"],
        timestamp=timestamp,
        metadata=metadata or {},
        previous_hash=row["previous_hash"],
        current_hash=row["current_hash"],
    )


def audit_event_doc(event: AuditEvent) -> dict[str, Any]:
    return event.model_dump(mode="json")


def verify_event_list(events: list[AuditEvent]) -> tuple[bool, int]:
    """Verify a full ordered chain with the Townlight Core verifier."""

    return verify_chain(events), len(events)


# -------------------------------------------------------------------- SQLite

_SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    identifier TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    current_revision INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS revisions (
    identifier TEXT NOT NULL,
    revision INTEGER NOT NULL,
    content_json TEXT NOT NULL,
    public_json TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    author_id TEXT NOT NULL,
    author_name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (identifier, revision)
);
CREATE TABLE IF NOT EXISTS approvals (
    identifier TEXT NOT NULL,
    revision INTEGER NOT NULL,
    actor_id TEXT NOT NULL,
    actor_name TEXT NOT NULL,
    approved_at TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    self_approved INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (identifier, revision)
);
CREATE TABLE IF NOT EXISTS links (
    identifier TEXT NOT NULL,
    source_revision INTEGER NOT NULL,
    target_kind TEXT NOT NULL,
    target_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (identifier, source_revision, target_kind, target_id)
);
CREATE TABLE IF NOT EXISTS releases (
    identifier TEXT NOT NULL,
    revision INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    published_by TEXT NOT NULL,
    published_by_name TEXT NOT NULL,
    published_at TEXT NOT NULL,
    target_kind TEXT NOT NULL,
    target_id TEXT NOT NULL,
    retracted_by TEXT,
    retracted_by_name TEXT,
    retracted_at TEXT,
    retract_reason TEXT,
    PRIMARY KEY (identifier, revision)
);
CREATE TABLE IF NOT EXISTS audit_events (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    scope_id TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    actor_type TEXT NOT NULL,
    actor_display_name TEXT,
    action TEXT NOT NULL,
    subject_type TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    subject_display_name TEXT,
    source_module TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    previous_hash TEXT,
    current_hash TEXT NOT NULL UNIQUE
);
"""


class SafetyD20SqliteRepository:
    """SQLite-backed D20 store with the same contract as the PostgreSQL store."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        try:
            conn.executescript(_SQLITE_SCHEMA)
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), isolation_level=None, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    # ---------------------------------------------------------------- audit
    @staticmethod
    def _append_audit(
        conn: sqlite3.Connection,
        *,
        principal: SafetyPrincipal,
        action: str,
        subject_type: str,
        subject_id: str,
        metadata: dict[str, Any],
    ) -> AuditEvent:
        last_row = conn.execute(
            "SELECT * FROM audit_events ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
        last_event = audit_row_to_event(dict(last_row)) if last_row is not None else None
        event = build_audit_event(
            last_event,
            actor_id=principal.actor_id.strip(),
            actor_display_name=principal.display_name.strip(),
            action=action,
            subject_type=subject_type,
            subject_id=subject_id,
            metadata=metadata,
        )
        row = audit_event_to_row(event)
        conn.execute(
            "INSERT INTO audit_events "
            "(event_id, scope_id, actor_id, actor_type, actor_display_name, action, "
            "subject_type, subject_id, subject_display_name, source_module, timestamp, "
            "metadata_json, previous_hash, current_hash) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                row["event_id"],
                row["scope_id"],
                row["actor_id"],
                row["actor_type"],
                row["actor_display_name"],
                row["action"],
                row["subject_type"],
                row["subject_id"],
                row["subject_display_name"],
                row["source_module"],
                row["timestamp"].isoformat(),
                canonical_json(row["metadata"]),
                row["previous_hash"],
                row["current_hash"],
            ),
        )
        return event

    # -------------------------------------------------------------- helpers
    @staticmethod
    def _item(conn: sqlite3.Connection, identifier: str) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT * FROM items WHERE identifier = ?", (identifier,)
        ).fetchone()

    @staticmethod
    def _revision_row(
        conn: sqlite3.Connection, identifier: str, revision: int
    ) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT * FROM revisions WHERE identifier = ? AND revision = ?",
            (identifier, revision),
        ).fetchone()

    @staticmethod
    def _approval_row(
        conn: sqlite3.Connection, identifier: str, revision: int
    ) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT * FROM approvals WHERE identifier = ? AND revision = ?",
            (identifier, revision),
        ).fetchone()

    @staticmethod
    def _release_row(
        conn: sqlite3.Connection, identifier: str, revision: int
    ) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT * FROM releases WHERE identifier = ? AND revision = ?",
            (identifier, revision),
        ).fetchone()

    @staticmethod
    def _approval_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        return approval_dict(
            actor_id=row["actor_id"],
            actor_name=row["actor_name"],
            approved_at=row["approved_at"],
            revision=int(row["revision"]),
            sha256=row["sha256"],
        )

    @staticmethod
    def _release_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        return release_dict(dict(row))

    @staticmethod
    def _links(conn: sqlite3.Connection, identifier: str, revision: int) -> list[dict[str, Any]]:
        rows = conn.execute(
            "SELECT * FROM links WHERE identifier = ? AND source_revision = ? "
            "ORDER BY created_at, target_kind, target_id",
            (identifier, revision),
        ).fetchall()
        return [link_dict(dict(row)) for row in rows]

    def _assemble(
        self,
        conn: sqlite3.Connection,
        identifier: str,
        revision: int | None,
    ) -> dict[str, Any]:
        item = self._item(conn, identifier)
        if item is None:
            raise NotFound("item not found")
        if revision is None:
            revision = int(item["current_revision"])
        row = self._revision_row(conn, identifier, revision)
        if row is None:
            raise NotFound("revision not found")
        content = json.loads(row["content_json"])
        approval = self._approval_dict(self._approval_row(conn, identifier, revision))
        release = self._release_dict(self._release_row(conn, identifier, revision))
        return staff_item_doc(
            identifier=identifier,
            revision=revision,
            kind=item["kind"],
            sha256=row["sha256"],
            content=content,
            approval=approval,
            release=release,
            links=self._links(conn, identifier, revision),
            author={"actor_id": row["author_id"], "display_name": row["author_name"]},
            created_at=row["created_at"],
        )

    @staticmethod
    def _insert_revision(
        conn: sqlite3.Connection,
        *,
        identifier: str,
        revision: int,
        kind: str,
        content: dict[str, Any],
        principal: SafetyPrincipal,
        created_at: str,
    ) -> str:
        digest = canonical_sha256(content)
        conn.execute(
            "INSERT INTO revisions "
            "(identifier, revision, content_json, public_json, sha256, author_id, "
            "author_name, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                identifier,
                revision,
                canonical_json(content),
                canonical_json(public_fields(kind, content)),
                digest,
                principal.actor_id.strip(),
                principal.display_name.strip(),
                created_at,
            ),
        )
        return digest

    # ----------------------------------------------------------------- API
    def create(self, principal: Any, kind: str, **fields: Any) -> dict[str, Any]:
        who = require_staff(principal)
        kind = _kind(kind)
        content = normalize_fields(kind, fields)
        identifier = str(uuid.uuid4())
        created_at = _now().isoformat()
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO items (identifier, kind, current_revision, created_at) "
                "VALUES (?, ?, 1, ?)",
                (identifier, kind, created_at),
            )
            digest = self._insert_revision(
                conn,
                identifier=identifier,
                revision=1,
                kind=kind,
                content=content,
                principal=who,
                created_at=created_at,
            )
            self._append_audit(
                conn,
                principal=who,
                action="create",
                subject_type=kind,
                subject_id=identifier,
                metadata={"kind": kind, "revision": 1, "sha256": digest},
            )
            return self._assemble(conn, identifier, 1)

    def list_items(self, principal: Any) -> list[dict[str, Any]]:
        require_staff(principal)
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT identifier FROM items ORDER BY created_at, identifier"
            ).fetchall()
            return [self._assemble(conn, row["identifier"], None) for row in rows]

    def get(self, principal: Any, identifier: str, revision: int | None = None) -> dict[str, Any]:
        require_staff(principal)
        identifier = _identifier(identifier)
        if revision is not None:
            revision = _positive_int(revision, "revision")
        with self._tx() as conn:
            return self._assemble(conn, identifier, revision)

    def edit(
        self,
        principal: Any,
        identifier: str,
        expected_revision: int,
        **fields: Any,
    ) -> dict[str, Any]:
        who = require_staff(principal)
        identifier = _identifier(identifier)
        expected_revision = _positive_int(expected_revision, "expected_revision")
        with self._tx() as conn:
            item = self._item(conn, identifier)
            if item is None:
                raise NotFound("item not found")
            current = int(item["current_revision"])
            if expected_revision != current:
                raise Conflict("expected_revision does not match current revision")
            row = self._revision_row(conn, identifier, current)
            if row is None:
                raise NotFound("revision not found")
            merged = extract_inputs(item["kind"], json.loads(row["content_json"]))
            merged.update(fields)
            content = normalize_fields(item["kind"], merged)
            new_revision = current + 1
            created_at = _now().isoformat()
            digest = self._insert_revision(
                conn,
                identifier=identifier,
                revision=new_revision,
                kind=item["kind"],
                content=content,
                principal=who,
                created_at=created_at,
            )
            conn.execute(
                "UPDATE items SET current_revision = ? WHERE identifier = ?",
                (new_revision, identifier),
            )
            self._append_audit(
                conn,
                principal=who,
                action="edit",
                subject_type=item["kind"],
                subject_id=identifier,
                metadata={
                    "kind": item["kind"],
                    "revision": new_revision,
                    "previous_revision": current,
                    "sha256": digest,
                },
            )
            return self._assemble(conn, identifier, new_revision)

    def approve(
        self,
        principal: Any,
        identifier: str,
        expected_revision: int,
        expected_sha256: str,
    ) -> dict[str, Any]:
        who = require_approver(principal)
        identifier = _identifier(identifier)
        expected_revision = _positive_int(expected_revision, "expected_revision")
        if not isinstance(expected_sha256, str) or not expected_sha256.strip():
            raise InvalidInput("expected_sha256 must be nonblank")
        expected_sha256 = expected_sha256.strip()
        with self._tx() as conn:
            item = self._item(conn, identifier)
            if item is None:
                raise NotFound("item not found")
            current = int(item["current_revision"])
            if expected_revision != current:
                raise Conflict("expected_revision is not the latest revision")
            row = self._revision_row(conn, identifier, current)
            if row is None:
                raise NotFound("revision not found")
            if row["sha256"] != expected_sha256:
                raise Conflict("expected_sha256 does not match the revision")
            if self._approval_row(conn, identifier, current) is not None:
                raise Conflict(f"revision {current} of {identifier!r} is already approved")
            ensure_approval_allowed(
                SelfApprovalPolicy.PROHIBIT,
                author_id=row["author_id"],
                actor_id=who.actor_id.strip(),
                scope_id=SCOPE_ID,
                identifier=identifier,
                revision=current,
            )
            self_approved = 1 if who.actor_id.strip() == row["author_id"] else 0
            conn.execute(
                "INSERT INTO approvals "
                "(identifier, revision, actor_id, actor_name, approved_at, sha256, self_approved) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    identifier,
                    current,
                    who.actor_id.strip(),
                    who.display_name.strip(),
                    _now().isoformat(),
                    row["sha256"],
                    self_approved,
                ),
            )
            self._append_audit(
                conn,
                principal=who,
                action="approve",
                subject_type=item["kind"],
                subject_id=identifier,
                metadata={"kind": item["kind"], "revision": current, "sha256": row["sha256"]},
            )
            return self._assemble(conn, identifier, current)

    def publish(
        self,
        principal: Any,
        identifier: str,
        expected_revision: int,
        expected_sha256: str,
        *,
        target_kind: str = PUBLIC_RELEASE_TARGET_KIND,
        target_id: str | None = None,
    ) -> dict[str, Any]:
        who = require_approver(principal)
        identifier = _identifier(identifier)
        expected_revision = _positive_int(expected_revision, "expected_revision")
        if not isinstance(expected_sha256, str) or not expected_sha256.strip():
            raise InvalidInput("expected_sha256 must be nonblank")
        expected_sha256 = expected_sha256.strip()
        target_kind = _text(target_kind, "target_kind", 40)
        target_id = _text(target_id if target_id is not None else identifier, "target_id", MAX_TEXT)
        with self._tx() as conn:
            item = self._item(conn, identifier)
            if item is None:
                raise NotFound("item not found")
            current = int(item["current_revision"])
            if expected_revision != current:
                raise Conflict("expected_revision is not the latest revision")
            row = self._revision_row(conn, identifier, current)
            if row is None:
                raise NotFound("revision not found")
            if row["sha256"] != expected_sha256:
                raise Conflict("expected_sha256 does not match the revision")
            approval = self._approval_dict(self._approval_row(conn, identifier, current))
            check_publishable_approval(
                approval=approval,
                revision_sha256=row["sha256"],
                expected_sha256=expected_sha256,
            )
            if self._release_row(conn, identifier, current) is not None:
                raise Conflict("this revision already has a publication record")
            active = conn.execute(
                "SELECT revision FROM releases WHERE identifier = ? AND retracted_at IS NULL",
                (identifier,),
            ).fetchone()
            if active is not None:
                raise Conflict(
                    "an active release of this item exists; retract it before publishing "
                    "another revision"
                )
            published_at = _now().isoformat()
            conn.execute(
                "INSERT INTO releases "
                "(identifier, revision, sha256, published_by, published_by_name, published_at, "
                "target_kind, target_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    identifier,
                    current,
                    row["sha256"],
                    who.actor_id.strip(),
                    who.display_name.strip(),
                    published_at,
                    target_kind,
                    target_id,
                ),
            )
            conn.execute(
                "INSERT INTO links "
                "(identifier, source_revision, target_kind, target_id, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (identifier, current, target_kind, target_id, published_at),
            )
            self._append_audit(
                conn,
                principal=who,
                action="publish",
                subject_type=item["kind"],
                subject_id=identifier,
                metadata={
                    "kind": item["kind"],
                    "revision": current,
                    "sha256": row["sha256"],
                    "target_kind": target_kind,
                    "target_id": target_id,
                },
            )
            return self._assemble(conn, identifier, current)

    def retract(
        self,
        principal: Any,
        identifier: str,
        revision: int,
        reason: str,
    ) -> dict[str, Any]:
        who = require_approver(principal)
        identifier = _identifier(identifier)
        revision = _positive_int(revision, "revision")
        reason = _text(reason, "reason", 1000)
        with self._tx() as conn:
            item = self._item(conn, identifier)
            if item is None:
                raise NotFound("item not found")
            release = self._release_row(conn, identifier, revision)
            if release is None:
                raise NotFound("no release found for this revision")
            if release["retracted_at"] is not None:
                raise Conflict("release is already retracted")
            conn.execute(
                "UPDATE releases SET retracted_by = ?, retracted_by_name = ?, "
                "retracted_at = ?, retract_reason = ? WHERE identifier = ? AND revision = ?",
                (
                    who.actor_id.strip(),
                    who.display_name.strip(),
                    _now().isoformat(),
                    reason,
                    identifier,
                    revision,
                ),
            )
            self._append_audit(
                conn,
                principal=who,
                action="retract",
                subject_type=item["kind"],
                subject_id=identifier,
                metadata={
                    "kind": item["kind"],
                    "revision": revision,
                    "sha256": release["sha256"],
                    "reason": reason,
                },
            )
            return self._assemble(conn, identifier, revision)

    # ------------------------------------------------------------- public
    @staticmethod
    def _snapshot_from_rows(
        *,
        kind: str,
        revision_row: sqlite3.Row,
        approval_row: sqlite3.Row | None,
        release_row: sqlite3.Row | None,
    ) -> dict[str, Any]:
        if approval_row is None or release_row is None or release_row["retracted_at"] is not None:
            raise NotFound("no approved published public snapshot for this revision")
        sha256 = revision_row["sha256"]
        if approval_row["sha256"] != sha256 or release_row["sha256"] != sha256:
            raise NotFound("no approved published public snapshot for this revision")
        return public_snapshot_doc(
            identifier=revision_row["identifier"],
            revision=int(revision_row["revision"]),
            kind=kind,
            sha256=sha256,
            content=json.loads(revision_row["content_json"]),
            approval=approval_dict(
                actor_id=approval_row["actor_id"],
                actor_name=approval_row["actor_name"],
                approved_at=approval_row["approved_at"],
                revision=int(approval_row["revision"]),
                sha256=approval_row["sha256"],
            ),
            release=release_dict(dict(release_row)),
        )

    def public_release(self, identifier: str, revision: int | None = None) -> dict[str, Any]:
        identifier = _identifier(identifier)
        if revision is not None:
            revision = _positive_int(revision, "revision")
        with self._tx() as conn:
            item = self._item(conn, identifier)
            if item is None:
                raise NotFound("no approved published public snapshot for this revision")
            if revision is None:
                active = conn.execute(
                    "SELECT revision FROM releases WHERE identifier = ? "
                    "AND retracted_at IS NULL "
                    "ORDER BY published_at DESC, revision DESC LIMIT 1",
                    (identifier,),
                ).fetchone()
                if active is None:
                    raise NotFound(
                        "no approved published public snapshot for this revision"
                    )
                revision = int(active["revision"])
            row = self._revision_row(conn, identifier, revision)
            if row is None:
                raise NotFound("no approved published public snapshot for this revision")
            return self._snapshot_from_rows(
                kind=item["kind"],
                revision_row=row,
                approval_row=self._approval_row(conn, identifier, revision),
                release_row=self._release_row(conn, identifier, revision),
            )

    def list_public_releases(self) -> list[dict[str, Any]]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT r.identifier, r.revision, r.sha256, r.published_by, r.published_by_name, "
                "r.published_at, r.target_kind, r.target_id, r.retracted_by, "
                "r.retracted_by_name, r.retracted_at, r.retract_reason, i.kind AS item_kind, "
                "rev.content_json AS content_json, a.actor_id AS actor_id, "
                "a.actor_name AS actor_name, a.approved_at AS approved_at, "
                "a.sha256 AS approval_sha256 "
                "FROM releases AS r "
                "JOIN items AS i ON i.identifier = r.identifier "
                "JOIN revisions AS rev ON rev.identifier = r.identifier "
                "AND rev.revision = r.revision "
                "JOIN approvals AS a ON a.identifier = r.identifier AND a.revision = r.revision "
                "WHERE r.retracted_at IS NULL AND a.sha256 = rev.sha256 AND a.sha256 = r.sha256 "
                "ORDER BY r.published_at, r.identifier, r.revision"
            ).fetchall()
            snapshots = []
            for row in rows:
                revision_row = {
                    "identifier": row["identifier"],
                    "revision": row["revision"],
                    "content_json": row["content_json"],
                    "sha256": row["sha256"],
                }
                approval_row = {
                    "actor_id": row["actor_id"],
                    "actor_name": row["actor_name"],
                    "approved_at": row["approved_at"],
                    "revision": row["revision"],
                    "sha256": row["approval_sha256"],
                }
                release_row = {
                    "revision": row["revision"],
                    "sha256": row["sha256"],
                    "published_by": row["published_by"],
                    "published_by_name": row["published_by_name"],
                    "published_at": row["published_at"],
                    "target_kind": row["target_kind"],
                    "target_id": row["target_id"],
                    "retracted_by": row["retracted_by"],
                    "retracted_by_name": row["retracted_by_name"],
                    "retracted_at": row["retracted_at"],
                    "retract_reason": row["retract_reason"],
                }
                snapshots.append(
                    self._snapshot_from_rows(
                        kind=row["item_kind"],
                        revision_row=revision_row,
                        approval_row=approval_row,
                        release_row=release_row,
                    )
                )
            return snapshots

    # -------------------------------------------------------------- audit
    def _audit_events(
        self, conn: sqlite3.Connection, *, identifier: str | None = None
    ) -> list[AuditEvent]:
        if identifier is None:
            rows = conn.execute("SELECT * FROM audit_events ORDER BY sequence").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM audit_events WHERE subject_id = ? ORDER BY sequence",
                (identifier,),
            ).fetchall()
        return [audit_row_to_event(dict(row)) for row in rows]

    def audit_trail(self, principal: Any, identifier: str | None = None) -> list[dict[str, Any]]:
        require_audit_reader(principal)
        if identifier is not None:
            identifier = _identifier(identifier)
        with self._tx() as conn:
            return [audit_event_doc(event) for event in self._audit_events(conn, identifier=identifier)]

    def verify_audit_chain(self) -> tuple[bool, int]:
        with self._tx() as conn:
            return verify_event_list(self._audit_events(conn))


__all__ = [
    "APPROVER_ROLES",
    "AUDIT_READ_ROLES",
    "AUDITOR_ROLES",
    "Conflict",
    "InvalidInput",
    "KINDS",
    "NotFound",
    "PUBLIC_RELEASE_TARGET_KIND",
    "SCOPE_ID",
    "SOURCE_MODULE",
    "STAFF_ROLES",
    "SafetyD20SqliteRepository",
    "SafetyPrincipal",
    "SelfApprovalProhibited",
    "SourceApprovalError",
    "Unauthorized",
]
