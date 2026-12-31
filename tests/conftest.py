"""Configure test isolation for Townlight Safety tests."""

import os
import tempfile
from pathlib import Path

import pytest

os.environ.pop("TOWNLIGHT_PROFILE_ROOT", None)
os.environ.pop("CIVICSAFETY_WORKPAPER_DB_URL", None)
os.environ.pop("CIVICSAFETY_STAFF_API_KEY", None)
os.environ.pop("CIVICSAFETY_PUBLIC_AGENTS_ENABLED", None)
os.environ.pop("CIVICSAFETY_AI_TRAINING_ALLOWED", None)
os.environ.pop("CIVICSAFETY_DELEGATED_AGENTS_ENABLED", None)
os.environ.pop("CIVICSAFETY_AGENT_RATE_LIMIT_PER_MINUTE", None)
os.environ.pop("CIVICSAFETY_D20_DB_URL", None)
os.environ.pop("CIVICSAFETY_D20_SQLITE_PATH", None)
os.environ.pop("CIVICSAFETY_D20_PRINCIPALS", None)
os.environ["CIVICSAFETY_AGENT_ACCESS_PATH"] = str(
    Path(tempfile.gettempdir())
    / "townlight-agent-access"
    / f"civicsafety-test-{os.getpid()}.json"
)
os.environ["CIVICSAFETY_TESTING"] = "1"

import civicsafety.main as main_module
from civicsafety.d20_api import _dispose_d20_repository


@pytest.fixture(autouse=True)
def _reset_public_rate_limiter():
    limiter = getattr(main_module.app.state, "public_rate_limiter", None)
    if limiter is not None:
        limiter.reset()
    main_module._dispose_workpaper_repository()
    _dispose_d20_repository()
    yield
    main_module._dispose_workpaper_repository()
    _dispose_d20_repository()
