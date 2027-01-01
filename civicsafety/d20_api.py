"""HTTP surface for the D20 Safety slice (approved public information only).

This router is the module-side staff API and public output for D20.  The
Windows 1.13.0.3 installer build wires this slice into the host as an
unpublished ``inspections-preview`` candidate (pinned ``townlight/safety`` at
``ddd525604f1a345eeb11911f142894b25efb62fd``); spine S1 will supply
host-injected identity and role grants.  Until then the module reads principal
records from the
``CIVICSAFETY_D20_PRINCIPALS`` JSON environment variable (bearer token ->
``{"actor_id", "display_name", "roles"}``); tokens are never logged or echoed.

Storage is chosen by environment variable:

* ``CIVICSAFETY_D20_DB_URL`` - PostgreSQL URL (preferred; requires migrated
  Townlight Core tables).
* ``CIVICSAFETY_D20_SQLITE_PATH`` - path to a local SQLite D20 store.

With neither set, D20 routes return an actionable 503.  No route accepts or
returns CJI, police records, CAD/RMS data, dispatch data or case notes.
"""

from __future__ import annotations

import json
import os
import sqlite3
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.engine import Engine

from townlight_core.source_approval import (
    Conflict,
    InvalidInput,
    NotFound,
    SelfApprovalProhibited,
    SourceApprovalError,
)

from civicsafety.d20 import (
    SafetyD20SqliteRepository,
    SafetyPrincipal,
    Unauthorized,
    require_audit_reader,
)
from civicsafety.d20_pg import SafetyD20PgRepository
from civicsafety.validation import Utf8Text, validate_utf8_tree

router = APIRouter(prefix="/api/v1/civicsafety/d20", tags=["d20"])

_d20_repository: Any = None
_d20_key: tuple[str, str] | None = None
_d20_engine: Engine | None = None


def _dispose_d20_repository() -> None:
    global _d20_repository, _d20_key, _d20_engine
    if _d20_engine is not None:
        _d20_engine.dispose()
    _d20_repository = None
    _d20_key = None
    _d20_engine = None


def _d20_storage() -> Any:
    global _d20_repository, _d20_key, _d20_engine
    db_url = (os.environ.get("CIVICSAFETY_D20_DB_URL") or "").strip()
    sqlite_path = (os.environ.get("CIVICSAFETY_D20_SQLITE_PATH") or "").strip()
    if not db_url and not sqlite_path:
        raise HTTPException(
            status_code=503,
            detail={
                "message": "Townlight Safety D20 storage is not configured.",
                "fix": (
                    "Set CIVICSAFETY_D20_DB_URL to a migrated PostgreSQL database, or "
                    "CIVICSAFETY_D20_SQLITE_PATH to a local SQLite D20 store."
                ),
            },
        )
    key = ("pg", db_url) if db_url else ("sqlite", sqlite_path)
    if _d20_repository is not None and _d20_key == key:
        return _d20_repository
    _dispose_d20_repository()
    if db_url:
        engine = None
        try:
            engine = sa.create_engine(db_url, future=True)
            repository = SafetyD20PgRepository(engine)
        except RuntimeError as exc:
            if engine is not None:
                engine.dispose()
            raise HTTPException(
                status_code=503,
                detail={
                    "message": "Townlight Safety D20 PostgreSQL storage is not ready.",
                    "fix": (
                        "Set DATABASE_URL and run "
                        "townlight_core.migrations.runner.upgrade_to_head(), then retry."
                    ),
                    "error": str(exc),
                },
            ) from exc
        except (sa.exc.SQLAlchemyError, ValueError, ImportError, OSError) as exc:
            if engine is not None:
                engine.dispose()
            raise _d20_storage_unavailable_503() from exc
        _d20_engine = engine
        _d20_repository = repository
    else:
        try:
            _d20_repository = SafetyD20SqliteRepository(sqlite_path)
        except (sqlite3.Error, OSError, ValueError) as exc:
            raise _d20_storage_unavailable_503() from exc
    _d20_key = key
    return _d20_repository


def _d20_storage_unavailable_503() -> HTTPException:
    return HTTPException(
        status_code=503,
        detail={
            "message": "Townlight Safety D20 storage is unavailable.",
            "fix": (
                "Check CIVICSAFETY_D20_DB_URL or CIVICSAFETY_D20_SQLITE_PATH and "
                "database connectivity, then retry."
            ),
        },
    )


def _principal_map() -> dict[str, SafetyPrincipal]:
    raw = os.environ.get("CIVICSAFETY_D20_PRINCIPALS")
    fix = (
        "Set CIVICSAFETY_D20_PRINCIPALS to a JSON object mapping bearer tokens to "
        '{"actor_id", "display_name", "roles"} records.'
    )
    if not raw or not raw.strip():
        raise HTTPException(
            status_code=503,
            detail={
                "message": "Townlight Safety D20 staff identity is not configured.",
                "fix": fix,
            },
        )
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "message": "Townlight Safety D20 staff identity configuration is invalid.",
                "fix": fix,
            },
        ) from exc
    if not isinstance(parsed, dict) or not parsed:
        raise HTTPException(
            status_code=503,
            detail={
                "message": "Townlight Safety D20 staff identity configuration is invalid.",
                "fix": fix,
            },
        )
    principals: dict[str, SafetyPrincipal] = {}
    for token, record in parsed.items():
        if not isinstance(token, str) or not token.strip() or not isinstance(record, dict):
            raise HTTPException(
                status_code=503,
                detail={
                    "message": "Townlight Safety D20 staff identity configuration is invalid.",
                    "fix": fix,
                },
            )
        actor_id = record.get("actor_id")
        display_name = record.get("display_name")
        roles = record.get("roles")
        if (
            not isinstance(actor_id, str)
            or not actor_id.strip()
            or not isinstance(display_name, str)
            or not display_name.strip()
            or not isinstance(roles, list)
            or not roles
            or not all(isinstance(role, str) and role.strip() for role in roles)
        ):
            raise HTTPException(
                status_code=503,
                detail={
                    "message": "Townlight Safety D20 staff identity configuration is invalid.",
                    "fix": fix,
                },
            )
        principals[token] = SafetyPrincipal(
            actor_id=actor_id.strip(),
            display_name=display_name.strip(),
            roles=frozenset(role.strip().lower() for role in roles),
        )
    return principals


def _principal(
    authorization: Annotated[str | None, Header()] = None,
) -> SafetyPrincipal:
    principals = _principal_map()
    if not authorization:
        raise HTTPException(
            status_code=401,
            detail={
                "message": "Bearer token required.",
                "fix": "Send Authorization: Bearer <token> for a configured D20 staff principal.",
            },
            headers={"WWW-Authenticate": "Bearer"},
        )
    scheme, _, token = authorization.partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(
            status_code=401,
            detail={
                "message": "Bearer token required.",
                "fix": "Send Authorization: Bearer <token> for a configured D20 staff principal.",
            },
            headers={"WWW-Authenticate": "Bearer"},
        )
    principal = principals.get(token)
    if principal is None:
        raise HTTPException(
            status_code=401,
            detail={
                "message": "Bearer token not recognized.",
                "fix": "Use a token configured in CIVICSAFETY_D20_PRINCIPALS.",
            },
            headers={"WWW-Authenticate": "Bearer"},
        )
    return principal


MAX_REVISION = 2_147_483_647  # PostgreSQL integer ceiling; SQLite stores signed 64-bit integers.


class CreateItemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Utf8Text
    topic: Utf8Text | None = None
    facts: list[Utf8Text] | None = None
    staff_id: Utf8Text | None = None
    topics: list[Utf8Text] | None = None
    statistics: list[dict[str, Any]] | None = None
    internal_notes: Utf8Text | None = None

    @field_validator("statistics")
    @classmethod
    def _validate_statistics_utf8(
        cls, value: list[dict[str, Any]] | None
    ) -> list[dict[str, Any]] | None:
        if value is not None:
            validate_utf8_tree(value)
        return value

    def fields(self) -> dict[str, Any]:
        excluded = {"kind"}
        return {
            key: value
            for key, value in self.model_dump(exclude_unset=True).items()
            if key not in excluded and value is not None
        }


class EditItemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(le=MAX_REVISION)
    topic: Utf8Text | None = None
    facts: list[Utf8Text] | None = None
    staff_id: Utf8Text | None = None
    topics: list[Utf8Text] | None = None
    statistics: list[dict[str, Any]] | None = None
    internal_notes: Utf8Text | None = None

    @field_validator("statistics")
    @classmethod
    def _validate_statistics_utf8(
        cls, value: list[dict[str, Any]] | None
    ) -> list[dict[str, Any]] | None:
        if value is not None:
            validate_utf8_tree(value)
        return value

    def fields(self) -> dict[str, Any]:
        excluded = {"expected_revision"}
        return {
            key: value
            for key, value in self.model_dump(exclude_unset=True).items()
            if key not in excluded and value is not None
        }


class ApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(le=MAX_REVISION)
    expected_sha256: Utf8Text


class PublishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(le=MAX_REVISION)
    expected_sha256: Utf8Text
    target_kind: Utf8Text = "public_release"
    target_id: Utf8Text | None = None


class RetractRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: int = Field(le=MAX_REVISION)
    reason: Utf8Text


def _error(exc: Exception) -> HTTPException:
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, SelfApprovalProhibited):
        return HTTPException(
            status_code=409,
            detail={
                "message": "Self-approval is prohibited; a different named approver is required.",
                "fix": "Ask another police records clerk or local admin to approve this revision.",
            },
        )
    if isinstance(exc, Unauthorized):
        return HTTPException(
            status_code=403,
            detail={
                "message": str(exc) or "Principal lacks the required D20 role.",
                "fix": "Use a principal with the required Townlight Core role for this action.",
            },
        )
    if isinstance(exc, InvalidInput):
        return HTTPException(
            status_code=422,
            detail={
                "message": str(exc),
                "fix": "Send only the documented D20 fields for the record kind.",
            },
        )
    if isinstance(exc, Conflict):
        return HTTPException(
            status_code=409,
            detail={
                "message": str(exc),
                "fix": "Reload the item, check its current revision and approval state.",
            },
        )
    if isinstance(exc, NotFound):
        return HTTPException(
            status_code=404,
            detail={
                "message": str(exc),
                "fix": "Use an identifier and revision returned by the D20 staff API.",
            },
        )
    if isinstance(exc, SourceApprovalError):
        return HTTPException(
            status_code=409,
            detail={
                "message": str(exc),
                "fix": "Check the exact revision and SHA-256 before retrying.",
            },
        )
    return HTTPException(
        status_code=500,
        detail={"message": "Townlight Safety D20 request failed.", "fix": "Check server logs."},
    )


def _call(fn: Any) -> Any:
    try:
        return fn()
    except HTTPException:
        raise
    except (
        SelfApprovalProhibited,
        Unauthorized,
        InvalidInput,
        Conflict,
        NotFound,
        SourceApprovalError,
    ) as exc:
        raise _error(exc) from exc
    except (sa.exc.SQLAlchemyError, sqlite3.Error, OSError) as exc:
        raise _d20_storage_unavailable_503() from exc


@router.post("/items", status_code=201)
def create_item(
    body: CreateItemRequest,
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    principal = _principal(authorization)
    repository = _d20_storage()
    return _call(lambda: repository.create(principal, body.kind, **body.fields()))


@router.get("/items")
def list_items(
    authorization: Annotated[str | None, Header()] = None,
) -> list[dict[str, Any]]:
    principal = _principal(authorization)
    repository = _d20_storage()
    return _call(lambda: repository.list_items(principal))


@router.get("/items/{identifier}")
def get_item(
    identifier: Utf8Text,
    revision: int | None = Query(default=None, le=MAX_REVISION),
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    principal = _principal(authorization)
    repository = _d20_storage()
    return _call(lambda: repository.get(principal, identifier, revision))


@router.post("/items/{identifier}/edit")
def edit_item(
    identifier: Utf8Text,
    body: EditItemRequest,
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    principal = _principal(authorization)
    repository = _d20_storage()
    return _call(
        lambda: repository.edit(
            principal, identifier, body.expected_revision, **body.fields()
        )
    )


@router.post("/items/{identifier}/approve")
def approve_item(
    identifier: Utf8Text,
    body: ApproveRequest,
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    principal = _principal(authorization)
    repository = _d20_storage()
    return _call(
        lambda: repository.approve(
            principal,
            identifier,
            body.expected_revision,
            body.expected_sha256,
        )
    )


@router.post("/items/{identifier}/publish")
def publish_item(
    identifier: Utf8Text,
    body: PublishRequest,
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    principal = _principal(authorization)
    repository = _d20_storage()
    return _call(
        lambda: repository.publish(
            principal,
            identifier,
            body.expected_revision,
            body.expected_sha256,
            target_kind=body.target_kind,
            target_id=body.target_id,
        )
    )


@router.post("/items/{identifier}/retract")
def retract_item(
    identifier: Utf8Text,
    body: RetractRequest,
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    principal = _principal(authorization)
    repository = _d20_storage()
    return _call(
        lambda: repository.retract(principal, identifier, body.revision, body.reason)
    )


@router.get("/items/{identifier}/audit")
def item_audit_trail(
    identifier: Utf8Text,
    authorization: Annotated[str | None, Header()] = None,
) -> list[dict[str, Any]]:
    principal = _principal(authorization)
    repository = _d20_storage()
    return _call(lambda: repository.audit_trail(principal, identifier))


@router.get("/audit/verify")
def verify_audit(
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    principal = _principal(authorization)
    repository = _d20_storage()

    def run() -> tuple[bool, int]:
        require_audit_reader(principal)
        return repository.verify_audit_chain()

    valid, events = _call(run)
    return {"valid": valid, "events": events}


@router.get("/public")
def list_public_releases() -> list[dict[str, Any]]:
    repository = _d20_storage()
    return _call(lambda: repository.list_public_releases())


@router.get("/public/{identifier}")
def public_release(
    identifier: Utf8Text,
    revision: int | None = Query(default=None, le=MAX_REVISION),
) -> dict[str, Any]:
    repository = _d20_storage()
    return _call(lambda: repository.public_release(identifier, revision))


__all__ = ["router"]
