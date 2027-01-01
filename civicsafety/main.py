"""FastAPI runtime foundation for Townlight Safety."""

import os

from townlight_core import __version__ as CIVICCORE_VERSION
from townlight_core.auth import AuthenticatedPrincipal, staff_key_gate
from sqlalchemy.exc import SQLAlchemyError
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field, field_validator

from civicsafety import __version__
from civicsafety.agent_ready import mount_safety_agent_ready
from civicsafety.d20_api import router as d20_router
from civicsafety.persistence import SafetyWorkpaperRepository, StoredPioDraft, StoredTrainingChecklist
from civicsafety.pio import draft_public_information_update
from civicsafety.policy import SafetyPolicySource, answer_policy_question
from civicsafety.public_ui import render_public_lookup_page
from civicsafety.stats import PublicSafetyStatistic, summarize_public_statistics
from civicsafety.training import build_training_checklist
from civicsafety.validation import Utf8Text, require_utf8, sanitize_for_json

app = FastAPI(
    title='Townlight Safety',
    version=__version__,
    description='Non-CJIS public-safety administrative support foundation for Townlight.',
)


@app.exception_handler(RequestValidationError)
async def _validation_error_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    encoded = jsonable_encoder(
        exc.errors(),
        custom_encoder={bytes: lambda value: value.decode("utf-8", errors="replace")},
    )
    return JSONResponse(
        status_code=422,
        content={"detail": sanitize_for_json(encoded)},
    )

_workpaper_repository: SafetyWorkpaperRepository | None = None
_workpaper_db_url: str | None = None
_require_staff_key = staff_key_gate("CIVICSAFETY_STAFF_API_KEY", "X-CivicSafety-Staff-Key")


def _require_workpaper_staff(
    role: str | None = Header(default=None, alias="X-CivicSafety-Role"),
    staff_key: str | None = Header(default=None, alias="X-CivicSafety-Staff-Key"),
) -> AuthenticatedPrincipal | None:
    if _workpaper_database_url() is None:
        return None
    return _require_staff_key(role=role, staff_key=staff_key)


app.include_router(d20_router)

@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> Response:
    """Return an empty favicon response so browser QA has a clean console."""

    return Response(status_code=204)

POLICY_SOURCES = [
    SafetyPolicySource(
        "sop-1",
        "General Order 100",
        "PIO releases, SOP summaries, and training reminders must avoid CJI.",
        "General Order 100",
    )
]


class PolicyQuestionRequest(BaseModel):
    question: Utf8Text
    includes_cji: bool = False


class TrainingChecklistRequest(BaseModel):
    staff_id: Utf8Text = Field(max_length=255)
    topics: list[Utf8Text]


class PioDraftRequest(BaseModel):
    topic: Utf8Text = Field(max_length=255)
    facts: list[Utf8Text]


class PublicStatsRequest(BaseModel):
    statistics: list[PublicSafetyStatistic]

    @field_validator("statistics")
    @classmethod
    def _validate_utf8_labels(
        cls, value: list[PublicSafetyStatistic]
    ) -> list[PublicSafetyStatistic]:
        for statistic in value:
            require_utf8(statistic.label)
        return value


@app.get("/")
def root() -> dict[str, str]:
    return {
        "name": "CivicSafety",
        "version": __version__,
        "status": "non-CJIS public-safety admin foundation",
        "message": (
            "Townlight Safety policy/SOP Q&A, non-CJI training checklists, PIO draft support, "
            "aggregate public statistics, optional database-backed training/PIO workpapers, "
            "and public UI foundation are online; CJI ingestion, "
            "CAD/RMS integration, dispatch, enforcement, investigations, evidence workflows, "
            "legal advice, live LLM calls, and connector runtime are not implemented yet."
        ),
        "next_step": "Post-v0.1.1 roadmap: isolated deployment profile and CJIS-gated adapter design",
    }


@app.get("/health")
def health() -> dict[str, str]:
    return {
        "status": "ok",
        "service": "civicsafety",
        "version": __version__,
        "civiccore_version": CIVICCORE_VERSION,
    }


@app.get("/civicsafety", response_class=HTMLResponse)
def public_page() -> str:
    return render_public_lookup_page()


@app.post("/api/v1/civicsafety/policy-answer")
def policy_answer(request: PolicyQuestionRequest) -> dict[str, object]:
    sources = list(POLICY_SOURCES)
    if request.includes_cji:
        sources.append(
            SafetyPolicySource("blocked", "CJI-marked material", "restricted", "CJI", True)
        )
    return answer_policy_question(request.question, sources).__dict__


@app.post("/api/v1/civicsafety/training-checklist")
def training_checklist(
    request: TrainingChecklistRequest,
    _staff: AuthenticatedPrincipal | None = Depends(_require_workpaper_staff),
) -> dict[str, object]:
    if _workpaper_database_url() is not None:
        try:
            stored = _get_workpaper_repository().create_training(
                staff_id=request.staff_id,
                topics=request.topics,
            )
        except (SQLAlchemyError, OSError) as exc:
            raise _workpaper_unavailable_503() from exc
        return _stored_training_response(stored)
    payload = build_training_checklist(request.staff_id, request.topics).__dict__
    payload["checklist_id"] = None
    return payload


@app.get("/api/v1/civicsafety/training-checklist/{checklist_id}")
def get_training_checklist(
    checklist_id: Utf8Text,
    _staff: AuthenticatedPrincipal | None = Depends(_require_workpaper_staff),
) -> dict[str, object]:
    if _workpaper_database_url() is None:
        raise HTTPException(
            status_code=503,
            detail={
                "message": "Townlight Safety workpaper persistence is not configured.",
                "fix": "Set CIVICSAFETY_WORKPAPER_DB_URL to retrieve persisted training checklists.",
            },
        )
    try:
        stored = _get_workpaper_repository().get_training(checklist_id)
    except (SQLAlchemyError, OSError) as exc:
        raise _workpaper_unavailable_503() from exc
    if stored is None:
        raise HTTPException(
            status_code=404,
            detail={
                "message": "Training checklist record not found.",
                "fix": "Use a checklist_id returned by POST /api/v1/civicsafety/training-checklist.",
            },
        )
    return _stored_training_response(stored)


@app.post("/api/v1/civicsafety/pio-draft")
def pio_draft(
    request: PioDraftRequest,
    _staff: AuthenticatedPrincipal | None = Depends(_require_workpaper_staff),
) -> dict[str, object]:
    if _workpaper_database_url() is not None:
        try:
            stored = _get_workpaper_repository().create_pio(
                topic=request.topic, facts=request.facts
            )
        except (SQLAlchemyError, OSError) as exc:
            raise _workpaper_unavailable_503() from exc
        return _stored_pio_response(stored)
    payload = draft_public_information_update(request.topic, request.facts).__dict__
    payload["draft_id"] = None
    return payload


@app.get("/api/v1/civicsafety/pio-draft/{draft_id}")
def get_pio_draft(
    draft_id: Utf8Text,
    _staff: AuthenticatedPrincipal | None = Depends(_require_workpaper_staff),
) -> dict[str, object]:
    if _workpaper_database_url() is None:
        raise HTTPException(
            status_code=503,
            detail={
                "message": "Townlight Safety workpaper persistence is not configured.",
                "fix": "Set CIVICSAFETY_WORKPAPER_DB_URL to retrieve persisted PIO drafts.",
            },
        )
    try:
        stored = _get_workpaper_repository().get_pio(draft_id)
    except (SQLAlchemyError, OSError) as exc:
        raise _workpaper_unavailable_503() from exc
    if stored is None:
        raise HTTPException(
            status_code=404,
            detail={
                "message": "PIO draft record not found.",
                "fix": "Use a draft_id returned by POST /api/v1/civicsafety/pio-draft.",
            },
        )
    return _stored_pio_response(stored)


@app.post("/api/v1/civicsafety/public-stats")
def public_stats(request: PublicStatsRequest) -> dict[str, object]:
    return summarize_public_statistics(request.statistics).__dict__


def _workpaper_database_url() -> str | None:
    return os.environ.get("CIVICSAFETY_WORKPAPER_DB_URL", "").strip() or None


def _workpaper_unavailable_503() -> HTTPException:
    return HTTPException(
        status_code=503,
        detail={
            "message": "Townlight Safety workpaper persistence is unavailable.",
            "fix": "Check CIVICSAFETY_WORKPAPER_DB_URL and database connectivity, then retry.",
        },
    )


def _get_workpaper_repository() -> SafetyWorkpaperRepository:
    global _workpaper_db_url, _workpaper_repository
    db_url = _workpaper_database_url()
    if db_url is None:
        raise RuntimeError("CIVICSAFETY_WORKPAPER_DB_URL is not configured.")
    if _workpaper_repository is None or db_url != _workpaper_db_url:
        _dispose_workpaper_repository()
        try:
            repository = SafetyWorkpaperRepository(db_url=db_url)
        except (SQLAlchemyError, ImportError, ValueError, OSError) as exc:
            raise _workpaper_unavailable_503() from exc
        _workpaper_repository = repository
        _workpaper_db_url = db_url
    return _workpaper_repository


def _dispose_workpaper_repository() -> None:
    global _workpaper_repository
    if _workpaper_repository is not None:
        _workpaper_repository.engine.dispose()
        _workpaper_repository = None


def _stored_training_response(stored: StoredTrainingChecklist) -> dict[str, object]:
    return {**stored.__dict__, "created_at": stored.created_at.isoformat()}


def _stored_pio_response(stored: StoredPioDraft) -> dict[str, object]:
    return {**stored.__dict__, "created_at": stored.created_at.isoformat()}


mount_safety_agent_ready(app)
