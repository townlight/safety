"""UTF-8 validation and JSON sanitization helpers for Townlight Safety."""

from __future__ import annotations

import math
from typing import Annotated, Any

from pydantic import AfterValidator


def require_utf8(value: str) -> str:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("Text must be valid UTF-8.") from exc
    if "\x00" in value:
        raise ValueError("Text must not contain NUL characters.")
    return value


Utf8Text = Annotated[str, AfterValidator(require_utf8)]


def validate_utf8_tree(value: Any) -> Any:
    if isinstance(value, str):
        require_utf8(value)
    elif isinstance(value, list):
        for item in value:
            validate_utf8_tree(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            validate_utf8_tree(key)
            validate_utf8_tree(item)
    return value


def sanitize_for_json(value: Any) -> Any:
    if isinstance(value, str):
        return value.encode("utf-8", errors="replace").decode("utf-8")
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, list):
        return [sanitize_for_json(item) for item in value]
    if isinstance(value, tuple):
        return [sanitize_for_json(item) for item in value]
    if isinstance(value, dict):
        return {
            sanitize_for_json(key) if isinstance(key, str) else str(key): sanitize_for_json(item)
            for key, item in value.items()
        }
    return value
