"""Unambiguous UTF-8 JSON for request bodies, completions and translated content."""

import json
import math
import re

from scisvc.errors import ServiceError


def _unique(items):
    fields = dict(items)
    if len(fields) != len(items):
        raise ValueError("Duplicate JSON member")
    return fields


def _check(value):
    if isinstance(value, str):
        value.encode("utf-8")  # reject unpaired surrogates introduced by JSON escapes
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Nonfinite number")
    elif isinstance(value, dict):
        for key, item in value.items():
            key.encode("utf-8")
            _check(item)
    elif isinstance(value, list):
        for item in value:
            _check(item)


def strict_json(text: str):
    try:
        value = json.loads(text, object_pairs_hook=_unique)
        _check(value)
        return value
    except RecursionError:
        raise ValueError("JSON nesting is too deep") from None


def model_json(text: str):
    """Only the model content may be enclosed in one Markdown JSON fence."""
    candidate = text.strip()
    if candidate.startswith("```"):
        fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", candidate, re.I | re.S)
        if fence is None:
            raise ServiceError("MODEL_OUTPUT_INVALID", "Malformed JSON fence.", 422)
        candidate = fence[1]
    try:
        return strict_json(candidate)
    except ValueError:
        raise ServiceError(
            "MODEL_OUTPUT_INVALID", "The model did not return unambiguous UTF-8 JSON.", 422
        ) from None
