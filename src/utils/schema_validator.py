# -*- coding: utf-8 -*-
"""Schema validation utilities for LLM outputs."""

import json
from typing import Any

from pydantic import BaseModel, ValidationError

from src.utils.logger import StructuredLogger

logger = StructuredLogger("schema_validator")


def validate_llm_output(
    raw_json: str,
    model_class: type[BaseModel],
) -> list[BaseModel] | BaseModel | None:
    """Validate an LLM JSON response against a Pydantic model.

    Supports both single-object and list-of-objects responses.
    Returns a list of model instances (or a single instance) or ``None``
    on validation failure.
    """
    if not raw_json or not raw_json.strip():
        logger.warning("Empty LLM response received")
        return None

    # Strip markdown code fences if present
    cleaned = raw_json.strip()
    if cleaned.startswith("```"):
        lines = cleaned.split("\n")
        # Remove first and last line (fences)
        lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines)

    try:
        data: Any = json.loads(cleaned)
    except json.JSONDecodeError as e:
        logger.error("JSON parse error: %s", e)
        logger.debug("Raw output (first 500 chars): %s", cleaned[:500])
        return None

    try:
        if isinstance(data, list):
            return [model_class(**item) for item in data]
        else:
            return model_class(**data)
    except ValidationError as e:
        logger.error("Schema validation error: %s", e)
        logger.debug("Raw output (first 500 chars): %s", cleaned[:500])
        return None


def validate_dict_list(
    data: list[dict],
    model_class: type[BaseModel],
) -> list[dict]:
    """Validate a list of dicts against a Pydantic model, return validated dicts."""
    validated: list[dict] = []
    for item in data:
        try:
            obj = model_class(**item)
            validated.append(obj.model_dump())
        except ValidationError as e:
            logger.warning("Skipping invalid item: %s", e)
    return validated
