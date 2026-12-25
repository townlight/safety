"""PostgreSQL D20 Safety store on Townlight Core's shared source-approval tables.

Records live in Core's append-only ``townlight_core_source_items``,
``townlight_core_source_revisions``, ``townlight_core_source_approvals`` and
``townlight_core_source_links`` tables under ``scope_id="safety-d20"``.  Safety
adds three companion tables, created by :func:`ensure_safety_schema`:

* ``civicsafety_d20_items`` - the record kind for each shared item.
* ``civicsafety_d20_releases`` - publication and retraction receipts.  Its
  foreign key to ``townlight_core_source_approvals`` and its unique partial
  index on active releases make "published requires a named approval" and "one
  active release per item" database facts, not just code checks.
* ``civicsafety_d20_audit_events`` - the Safety hash-chained audit log, with
  PostgreSQL refusing UPDATE and DELETE.

Core migrations (through ``townlight_core.migrations.runner.upgrade_to_head``)
must be applied before :func:`ensure_safety_schema`.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from townlight_core.source_approval import (
    Conflict,
    InvalidInput,
    NotFound,
    SelfApprovalPolicy,
    SourceApprovalRepository,
    canonical_json,
)

from civicsafety.d20 import (
    MAX_TEXT,
    SCOPE_ID,
    PUBLIC_RELEASE_TARGET_KIND,
    SafetyPrincipal,
    _identifier,
    _kind,
    _now,
    _positive_int,
    _text,
    approval_dict,
    audit_event_doc,
    audit_event_to_row,
    audit_row_to_event,
    build_audit_event,
    check_publishable_approval,
    extract_inputs,
    link_dict,
    normalize_fields,
    public_fields,
    public_snapshot_doc,
    release_dict,
    require_approver,
    require_audit_reader,
    require_staff,
    staff_item_doc,
    verify_event_list,
)

DDL_ITEMS = """
CREATE TABLE IF NOT EXISTS civicsafety_d20_items (
    scope_id varchar(64) NOT NULL CHECK (length(btrim(scope_id)) > 0),
    identifier varchar(200) NOT NULL CHECK (length(btrim(identifier)) > 0),
    kind varchar(40) NOT NULL CHECK (
        kind IN ('public_information', 'training_record', 'aggregate_statistics')
    ),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT civicsafety_d20_items_pkey PRIMARY KEY (scope_id, identifier),
    CONSTRAINT civicsafety_d20_items_core_fk FOREIGN KEY (scope_id, identifier)
        REFERENCES townlight_core_source_items (scope_id, identifier)
)
"""

DDL_RELEASES = """
CREATE TABLE IF NOT EXISTS civicsafety_d20_releases (
    scope_id varchar(64) NOT NULL CHECK (length(btrim(scope_id)) > 0),
    identifier varchar(200) NOT NULL CHECK (length(btrim(identifier)) > 0),
    revision integer NOT NULL CHECK (revision >= 1),
    sha256 char(64) NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    published_by varchar(128) NOT NULL CHECK (length(btrim(published_by)) > 0),
    published_by_name varchar(200) NOT NULL CHECK (length(btrim(published_by_name)) > 0),
    published_at timestamptz NOT NULL,
    target_kind varchar(40) NOT NULL CHECK (length(btrim(target_kind)) > 0),
    target_id varchar(200) NOT NULL CHECK (length(btrim(target_id)) > 0),
    retracted_by varchar(128),
    retracted_by_name varchar(200),
    retracted_at timestamptz,
    retract_reason text,
    CONSTRAINT civicsafety_d20_releases_pkey PRIMARY KEY (scope_id, identifier, revision),
    CONSTRAINT civicsafety_d20_releases_revision_fk
        FOREIGN KEY (scope_id, identifier, revision)
        REFERENCES townlight_core_source_revisions (scope_id, identifier, revision),
    CONSTRAINT civicsafety_d20_releases_approval_fk
        FOREIGN KEY (scope_id, identifier, revision)
        REFERENCES townlight_core_source_approvals (scope_id, identifier, revision),
    CONSTRAINT civicsafety_d20_releases_retract_shape CHECK (
        (retracted_at IS NULL AND retracted_by IS NULL AND retracted_by_name IS NULL
            AND retract_reason IS NULL)
        OR (retracted_at IS NOT NULL
            AND retracted_by IS NOT NULL AND length(btrim(retracted_by)) > 0
            AND retracted_by_name IS NOT NULL AND length(btrim(retracted_by_name)) > 0
            AND retract_reason IS NOT NULL AND length(btrim(retract_reason)) > 0)
    )
)
"""

DDL_RELEASES_ACTIVE_INDEX = """
CREATE UNIQUE INDEX IF NOT EXISTS ux_civicsafety_d20_releases_active
    ON civicsafety_d20_releases (scope_id, identifier)
    WHERE retracted_at IS NULL
"""

DDL_AUDIT = """
CREATE TABLE IF NOT EXISTS civicsafety_d20_audit_events (
    event_id varchar(36) NOT NULL,
    scope_id varchar(64) NOT NULL CHECK (length(btrim(scope_id)) > 0),
    sequence bigserial NOT NULL,
    actor_id varchar(128) NOT NULL CHECK (length(btrim(actor_id)) > 0),
    actor_type varchar(40) NOT NULL CHECK (length(btrim(actor_type)) > 0),
    actor_display_name varchar(200),
    action varchar(100) NOT NULL CHECK (length(btrim(action)) > 0),
    subject_type varchar(40) NOT NULL CHECK (length(btrim(subject_type)) > 0),
    subject_id varchar(200) NOT NULL CHECK (length(btrim(subject_id)) > 0),
    subject_display_name varchar(200),
    source_module varchar(64) NOT NULL CHECK (length(btrim(source_module)) > 0),
    timestamp timestamptz NOT NULL,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    previous_hash char(64),
    current_hash char(64) NOT NULL CHECK (current_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT civicsafety_d20_audit_events_pkey PRIMARY KEY (event_id),
    CONSTRAINT civicsafety_d20_audit_events_sequence_key UNIQUE (sequence),
    CONSTRAINT civicsafety_d20_audit_events_hash_key UNIQUE (current_hash)
)
"""

DDL_AUDIT_SEQUENCE_INDEX = """
CREATE INDEX IF NOT EXISTS ix_civicsafety_d20_audit_scope_sequence
    ON civicsafety_d20_audit_events (scope_id, sequence)
"""

DDL_AUDIT_SUBJECT_INDEX = """
CREATE INDEX IF NOT EXISTS ix_civicsafety_d20_audit_subject
    ON civicsafety_d20_audit_events (scope_id, subject_id, sequence)
"""

DDL_AUDIT_FUNCTION = """
CREATE OR REPLACE FUNCTION civicsafety_d20_audit_append_only()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'civicsafety d20 audit events are append-only'
        USING ERRCODE = 'restrict_violation';
END;
$$
"""

DDL_AUDIT_TRIGGER_DROP = (
    "DROP TRIGGER IF EXISTS trg_civicsafety_d20_audit_append_only "
    "ON civicsafety_d20_audit_events"
)

DDL_AUDIT_TRIGGER = """
CREATE TRIGGER trg_civicsafety_d20_audit_append_only
BEFORE UPDATE OR DELETE ON civicsafety_d20_audit_events
FOR EACH ROW EXECUTE FUNCTION civicsafety_d20_audit_append_only()
"""

_SAFETY_DDL = (
    DDL_ITEMS,
    DDL_RELEASES,
    DDL_RELEASES_ACTIVE_INDEX,
    DDL_AUDIT,
    DDL_AUDIT_SEQUENCE_INDEX,
    DDL_AUDIT_SUBJECT_INDEX,
    DDL_AUDIT_FUNCTION,
    DDL_AUDIT_TRIGGER_DROP,
    DDL_AUDIT_TRIGGER,
)


def _check_core_migrated(connection: Connection) -> None:
    present = connection.execute(
        text("SELECT to_regclass('townlight_core_source_revisions')")
    ).scalar()
    if present is None:
        raise RuntimeError(
            "Townlight Core shared tables are not migrated. Set DATABASE_URL and run "
            "townlight_core.migrations.runner.upgrade_to_head(), then ensure the "
            "Safety schema."
        )
    has_self_approved = connection.execute(
        text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() "
            "AND table_name = 'townlight_core_source_approvals' "
            "AND column_name = 'self_approved'"
        )
    ).scalar()
    if has_self_approved is None:
        raise RuntimeError(
            "Townlight Core migrations are behind head "
            "(townlight_core_source_approvals.self_approved is missing). Set DATABASE_URL "
            "and run townlight_core.migrations.runner.upgrade_to_head()."
        )


def ensure_safety_schema(engine: Engine | Connection) -> None:
    """Create the D20 Safety companion tables beside the migrated Core tables."""

    if isinstance(engine, Engine):
        with engine.begin() as connection:
            _ensure(connection)
    else:
        _ensure(engine)


def _ensure(connection: Connection) -> None:
    _check_core_migrated(connection)
    for statement in _SAFETY_DDL:
        connection.execute(text(statement))


def _doc(value: Any) -> dict[str, Any]:
    return json.loads(value) if isinstance(value, str) else value


class SafetyD20PgRepository:
    """PostgreSQL D20 store on Core's shared source-approval tables."""

    def __init__(
        self,
        engine: Engine,
        *,
        scope_id: str = SCOPE_ID,
        self_approval_policy: SelfApprovalPolicy | str = SelfApprovalPolicy.PROHIBIT,
    ) -> None:
        if not isinstance(engine, Engine):
            raise TypeError("engine must be a SQLAlchemy Engine")
        self.engine = engine
        self.scope_id = scope_id
        self.self_approval_policy = SelfApprovalPolicy(self_approval_policy)
        ensure_safety_schema(engine)

    def _repository_for(self, connection: Connection) -> SourceApprovalRepository:
        """Bind the Core repository to the transaction we already own."""

        return SourceApprovalRepository(
            connection,
            self_approval_policy=self.self_approval_policy,
        )

    # -------------------------------------------------------------- helpers
    def _item(
        self, conn: Connection, identifier: str, *, lock: bool = False
    ) -> Any:
        sql = (
            "SELECT i.kind AS kind, i.created_at AS item_created_at, "
            "c.current_revision AS current_revision "
            "FROM civicsafety_d20_items AS i "
            "JOIN townlight_core_source_items AS c "
            "ON c.scope_id = i.scope_id AND c.identifier = i.identifier "
            "WHERE i.scope_id = :scope_id AND i.identifier = :identifier"
        )
        if lock:
            sql += " FOR UPDATE OF c"
        return (
            conn.execute(
                text(sql), {"scope_id": self.scope_id, "identifier": identifier}
            )
            .mappings()
            .first()
        )

    def _revision_row(
        self, conn: Connection, identifier: str, revision: int
    ) -> Any:
        return (
            conn.execute(
                text(
                    "SELECT identifier, revision, content_json, public_json, sha256, "
                    "author_id, author_name, created_at "
                    "FROM townlight_core_source_revisions "
                    "WHERE scope_id = :scope_id AND identifier = :identifier "
                    "AND revision = :revision"
                ),
                {
                    "scope_id": self.scope_id,
                    "identifier": identifier,
                    "revision": revision,
                },
            )
            .mappings()
            .first()
        )

    def _approval_row(
        self, conn: Connection, identifier: str, revision: int
    ) -> Any:
        return (
            conn.execute(
                text(
                    "SELECT revision, actor_id, actor_name, approved_at, sha256 "
                    "FROM townlight_core_source_approvals "
                    "WHERE scope_id = :scope_id AND identifier = :identifier "
                    "AND revision = :revision"
                ),
                {
                    "scope_id": self.scope_id,
                    "identifier": identifier,
                    "revision": revision,
                },
            )
            .mappings()
            .first()
        )

    def _release_row(
        self, conn: Connection, identifier: str, revision: int
    ) -> Any:
        return (
            conn.execute(
                text(
                    "SELECT revision, sha256, published_by, published_by_name, "
                    "published_at, target_kind, target_id, retracted_by, "
                    "retracted_by_name, retracted_at, retract_reason "
                    "FROM civicsafety_d20_releases "
                    "WHERE scope_id = :scope_id AND identifier = :identifier "
                    "AND revision = :revision"
                ),
                {
                    "scope_id": self.scope_id,
                    "identifier": identifier,
                    "revision": revision,
                },
            )
            .mappings()
            .first()
        )

    @staticmethod
    def _approval_dict(row: Any) -> dict[str, Any] | None:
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
    def _release_dict(row: Any) -> dict[str, Any] | None:
        if row is None:
            return None
        return release_dict(dict(row))

    def _links(
        self, conn: Connection, identifier: str, revision: int
    ) -> list[dict[str, Any]]:
        rows = (
            conn.execute(
                text(
                    "SELECT identifier, source_revision, target_kind, target_id, created_at "
                    "FROM townlight_core_source_links "
                    "WHERE scope_id = :scope_id AND identifier = :identifier "
                    "AND source_revision = :revision "
                    "ORDER BY created_at, target_kind, target_id"
                ),
                {
                    "scope_id": self.scope_id,
                    "identifier": identifier,
                    "revision": revision,
                },
            )
            .mappings()
            .all()
        )
        return [link_dict(dict(row)) for row in rows]

    def _assemble(
        self, conn: Connection, identifier: str, revision: int | None
    ) -> dict[str, Any]:
        item = self._item(conn, identifier)
        if item is None:
            raise NotFound("item not found")
        if revision is None:
            revision = int(item["current_revision"])
        row = self._revision_row(conn, identifier, revision)
        if row is None:
            raise NotFound("revision not found")
        return staff_item_doc(
            identifier=identifier,
            revision=revision,
            kind=item["kind"],
            sha256=row["sha256"],
            content=_doc(row["content_json"]),
            approval=self._approval_dict(self._approval_row(conn, identifier, revision)),
            release=self._release_dict(self._release_row(conn, identifier, revision)),
            links=self._links(conn, identifier, revision),
            author={"actor_id": row["author_id"], "display_name": row["author_name"]},
            created_at=row["created_at"],
        )

    # ---------------------------------------------------------------- audit
    def _append_audit(
        self,
        conn: Connection,
        *,
        principal: SafetyPrincipal,
        action: str,
        subject_type: str,
        subject_id: str,
        metadata: dict[str, Any],
    ) -> None:
        conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('civicsafety_d20_audit'))")
        )
        last = (
            conn.execute(
                text(
                    "SELECT event_id, scope_id, actor_id, actor_type, actor_display_name, "
                    "action, subject_type, subject_id, subject_display_name, "
                    "source_module, timestamp, metadata, previous_hash, current_hash "
                    "FROM civicsafety_d20_audit_events ORDER BY sequence DESC LIMIT 1"
                )
            )
            .mappings()
            .first()
        )
        last_event = audit_row_to_event(dict(last)) if last is not None else None
        event = build_audit_event(
            last_event,
            actor_id=principal.actor_id.strip(),
            actor_display_name=principal.display_name.strip(),
            action=action,
            subject_type=subject_type,
            subject_id=subject_id,
            metadata=metadata,
        )
        row = audit_event_to_row(event, scope_id=self.scope_id)
        conn.execute(
            text(
                "INSERT INTO civicsafety_d20_audit_events "
                "(event_id, scope_id, actor_id, actor_type, actor_display_name, action, "
                "subject_type, subject_id, subject_display_name, source_module, timestamp, "
                "metadata, previous_hash, current_hash) "
                "VALUES (:event_id, :scope_id, :actor_id, :actor_type, "
                ":actor_display_name, :action, :subject_type, :subject_id, "
                ":subject_display_name, :source_module, :timestamp, "
                "CAST(:metadata AS jsonb), :previous_hash, :current_hash)"
            ),
            {
                "event_id": row["event_id"],
                "scope_id": row["scope_id"],
                "actor_id": row["actor_id"],
                "actor_type": row["actor_type"],
                "actor_display_name": row["actor_display_name"],
                "action": row["action"],
                "subject_type": row["subject_type"],
                "subject_id": row["subject_id"],
                "subject_display_name": row["subject_display_name"],
                "source_module": row["source_module"],
                "timestamp": row["timestamp"],
                "metadata": canonical_json(row["metadata"]),
                "previous_hash": row["previous_hash"],
                "current_hash": row["current_hash"],
            },
        )

    # ------------------------------------------------------------------ API
    def create(self, principal: Any, kind: str, **fields: Any) -> dict[str, Any]:
        who = require_staff(principal)
        kind = _kind(kind)
        content = normalize_fields(kind, fields)
        identifier = str(uuid.uuid4())
        with self.engine.begin() as conn:
            saved = self._repository_for(conn).save_revision(
                self.scope_id,
                identifier,
                content,
                author_id=who.actor_id.strip(),
                author_name=who.display_name.strip(),
                public=public_fields(kind, content),
            )
            conn.execute(
                text(
                    "INSERT INTO civicsafety_d20_items "
                    "(scope_id, identifier, kind, created_at) "
                    "VALUES (:scope_id, :identifier, :kind, :created_at)"
                ),
                {
                    "scope_id": self.scope_id,
                    "identifier": identifier,
                    "kind": kind,
                    "created_at": saved["created_at"],
                },
            )
            self._append_audit(
                conn,
                principal=who,
                action="create",
                subject_type=kind,
                subject_id=identifier,
                metadata={
                    "kind": kind,
                    "revision": int(saved["revision"]),
                    "sha256": saved["sha256"],
                },
            )
            return self._assemble(conn, identifier, int(saved["revision"]))

    def list_items(self, principal: Any) -> list[dict[str, Any]]:
        require_staff(principal)
        with self.engine.begin() as conn:
            rows = (
                conn.execute(
                    text(
                        "SELECT identifier FROM civicsafety_d20_items "
                        "WHERE scope_id = :scope_id ORDER BY created_at, identifier"
                    ),
                    {"scope_id": self.scope_id},
                )
                .mappings()
                .all()
            )
            return [self._assemble(conn, row["identifier"], None) for row in rows]

    def get(
        self, principal: Any, identifier: str, revision: int | None = None
    ) -> dict[str, Any]:
        require_staff(principal)
        identifier = _identifier(identifier)
        if revision is not None:
            revision = _positive_int(revision, "revision")
        with self.engine.begin() as conn:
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
        with self.engine.begin() as conn:
            item = self._item(conn, identifier, lock=True)
            if item is None:
                raise NotFound("item not found")
            current = int(item["current_revision"])
            if expected_revision != current:
                raise Conflict("expected_revision does not match current revision")
            row = self._revision_row(conn, identifier, current)
            if row is None:
                raise NotFound("revision not found")
            merged = extract_inputs(item["kind"], _doc(row["content_json"]))
            merged.update(fields)
            content = normalize_fields(item["kind"], merged)
            saved = self._repository_for(conn).save_revision(
                self.scope_id,
                identifier,
                content,
                author_id=who.actor_id.strip(),
                author_name=who.display_name.strip(),
                public=public_fields(item["kind"], content),
            )
            self._append_audit(
                conn,
                principal=who,
                action="edit",
                subject_type=item["kind"],
                subject_id=identifier,
                metadata={
                    "kind": item["kind"],
                    "revision": int(saved["revision"]),
                    "previous_revision": current,
                    "sha256": saved["sha256"],
                },
            )
            return self._assemble(conn, identifier, int(saved["revision"]))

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
        with self.engine.begin() as conn:
            item = self._item(conn, identifier, lock=True)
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
            self._repository_for(conn).approve(
                self.scope_id,
                identifier,
                current,
                actor_id=who.actor_id.strip(),
                actor_name=who.display_name.strip(),
                sha256=expected_sha256,
            )
            self._append_audit(
                conn,
                principal=who,
                action="approve",
                subject_type=item["kind"],
                subject_id=identifier,
                metadata={
                    "kind": item["kind"],
                    "revision": current,
                    "sha256": row["sha256"],
                },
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
        target_id = _text(
            target_id if target_id is not None else identifier, "target_id", MAX_TEXT
        )
        with self.engine.begin() as conn:
            item = self._item(conn, identifier, lock=True)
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
                text(
                    "SELECT revision FROM civicsafety_d20_releases "
                    "WHERE scope_id = :scope_id AND identifier = :identifier "
                    "AND retracted_at IS NULL"
                ),
                {"scope_id": self.scope_id, "identifier": identifier},
            ).first()
            if active is not None:
                raise Conflict(
                    "an active release of this item exists; retract it before publishing "
                    "another revision"
                )
            published_at = _now()
            conn.execute(
                text(
                    "INSERT INTO civicsafety_d20_releases "
                    "(scope_id, identifier, revision, sha256, published_by, "
                    "published_by_name, published_at, target_kind, target_id) "
                    "VALUES (:scope_id, :identifier, :revision, :sha256, :published_by, "
                    ":published_by_name, :published_at, :target_kind, :target_id)"
                ),
                {
                    "scope_id": self.scope_id,
                    "identifier": identifier,
                    "revision": current,
                    "sha256": row["sha256"],
                    "published_by": who.actor_id.strip(),
                    "published_by_name": who.display_name.strip(),
                    "published_at": published_at,
                    "target_kind": target_kind,
                    "target_id": target_id,
                },
            )
            self._repository_for(conn).link(
                self.scope_id,
                identifier,
                current,
                target_kind=target_kind,
                target_id=target_id,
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
        with self.engine.begin() as conn:
            item = self._item(conn, identifier, lock=True)
            if item is None:
                raise NotFound("item not found")
            release = self._release_row(conn, identifier, revision)
            if release is None:
                raise NotFound("no release found for this revision")
            if release["retracted_at"] is not None:
                raise Conflict("release is already retracted")
            conn.execute(
                text(
                    "UPDATE civicsafety_d20_releases "
                    "SET retracted_by = :retracted_by, retracted_by_name = :retracted_by_name, "
                    "retracted_at = :retracted_at, retract_reason = :retract_reason "
                    "WHERE scope_id = :scope_id AND identifier = :identifier "
                    "AND revision = :revision"
                ),
                {
                    "retracted_by": who.actor_id.strip(),
                    "retracted_by_name": who.display_name.strip(),
                    "retracted_at": _now(),
                    "retract_reason": reason,
                    "scope_id": self.scope_id,
                    "identifier": identifier,
                    "revision": revision,
                },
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

    # --------------------------------------------------------------- public
    def _snapshot_doc(
        self,
        kind: str,
        revision_row: Any,
        approval_row: Any,
        release_row: Any,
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
            content=_doc(revision_row["content_json"]),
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
        with self.engine.begin() as conn:
            item = self._item(conn, identifier)
            if item is None:
                raise NotFound("no approved published public snapshot for this revision")
            if revision is None:
                active = conn.execute(
                    text(
                        "SELECT revision FROM civicsafety_d20_releases "
                        "WHERE scope_id = :scope_id AND identifier = :identifier "
                        "AND retracted_at IS NULL "
                        "ORDER BY published_at DESC, revision DESC LIMIT 1"
                    ),
                    {"scope_id": self.scope_id, "identifier": identifier},
                ).first()
                if active is None:
                    raise NotFound(
                        "no approved published public snapshot for this revision"
                    )
                revision = int(active[0])
            row = self._revision_row(conn, identifier, revision)
            if row is None:
                raise NotFound("no approved published public snapshot for this revision")
            return self._snapshot_doc(
                item["kind"],
                row,
                self._approval_row(conn, identifier, revision),
                self._release_row(conn, identifier, revision),
            )

    def list_public_releases(self) -> list[dict[str, Any]]:
        with self.engine.begin() as conn:
            rows = (
                conn.execute(
                    text(
                        "SELECT r.identifier, r.revision, r.sha256, r.published_by, "
                        "r.published_by_name, r.published_at, r.target_kind, r.target_id, "
                        "r.retracted_by, r.retracted_by_name, r.retracted_at, "
                        "r.retract_reason, i.kind AS item_kind, "
                        "rev.content_json AS content_json, a.actor_id AS actor_id, "
                        "a.actor_name AS actor_name, a.approved_at AS approved_at, "
                        "a.sha256 AS approval_sha256 "
                        "FROM civicsafety_d20_releases AS r "
                        "JOIN civicsafety_d20_items AS i "
                        "ON i.scope_id = r.scope_id AND i.identifier = r.identifier "
                        "JOIN townlight_core_source_revisions AS rev "
                        "ON rev.scope_id = r.scope_id AND rev.identifier = r.identifier "
                        "AND rev.revision = r.revision "
                        "JOIN townlight_core_source_approvals AS a "
                        "ON a.scope_id = r.scope_id AND a.identifier = r.identifier "
                        "AND a.revision = r.revision "
                        "WHERE r.scope_id = :scope_id AND r.retracted_at IS NULL "
                        "AND a.sha256 = rev.sha256 AND a.sha256 = r.sha256 "
                        "ORDER BY r.published_at, r.identifier, r.revision"
                    ),
                    {"scope_id": self.scope_id},
                )
                .mappings()
                .all()
            )
            snapshots = []
            for row in rows:
                revision_row = {
                    "identifier": row["identifier"],
                    "revision": row["revision"],
                    "content_json": row["content_json"],
                    "sha256": row["sha256"],
                }
                approval_row = {
                    "revision": row["revision"],
                    "actor_id": row["actor_id"],
                    "actor_name": row["actor_name"],
                    "approved_at": row["approved_at"],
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
                    self._snapshot_doc(row["item_kind"], revision_row, approval_row, release_row)
                )
            return snapshots

    # ---------------------------------------------------------------- audit
    def _audit_events(
        self, conn: Connection, *, identifier: str | None = None
    ) -> list[Any]:
        base = (
            "SELECT event_id, scope_id, actor_id, actor_type, actor_display_name, action, "
            "subject_type, subject_id, subject_display_name, source_module, timestamp, "
            "metadata, previous_hash, current_hash FROM civicsafety_d20_audit_events"
        )
        if identifier is None:
            rows = conn.execute(text(base + " ORDER BY sequence")).mappings().all()
        else:
            rows = (
                conn.execute(
                    text(
                        base
                        + " WHERE scope_id = :scope_id AND subject_id = :subject_id "
                        "ORDER BY sequence"
                    ),
                    {"scope_id": self.scope_id, "subject_id": identifier},
                )
                .mappings()
                .all()
            )
        return [audit_row_to_event(dict(row)) for row in rows]

    def audit_trail(self, principal: Any, identifier: str | None = None) -> list[dict[str, Any]]:
        require_audit_reader(principal)
        if identifier is not None:
            identifier = _identifier(identifier)
        with self.engine.begin() as conn:
            return [
                audit_event_doc(event)
                for event in self._audit_events(conn, identifier=identifier)
            ]

    def verify_audit_chain(self) -> tuple[bool, int]:
        with self.engine.begin() as conn:
            return verify_event_list(self._audit_events(conn))


__all__ = [
    "SafetyD20PgRepository",
    "ensure_safety_schema",
]
