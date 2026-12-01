# -*- coding: utf-8 -*-
"""JSON repair utilities for fixing common LLM output issues.

LLM-generated JSON frequently has missing commas, trailing commas,
or conversational text mixed with JSON.  These helpers provide
progressively more aggressive repair attempts.
"""

import json
import re
from typing import Any


def parse_json_robust(raw: str) -> Any:
    """Parse JSON from LLM output with progressive repair attempts.

    Tries in order:
        1. Direct parse after stripping markdown fences
        2. Extract JSON array/object via regex, then parse
        3. Apply comprehensive repairs and parse

    Args:
        raw: Raw LLM response text.

    Returns:
        Parsed JSON data (list or dict).

    Raises:
        json.JSONDecodeError: If all attempts fail.
    """
    cleaned = _strip_code_fences(raw.strip())

    # 1. Direct parse
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass

    # 2. Extract JSON array or object via regex
    # Try array first, then object
    for pattern in (r'\[.*\]', r'\{.*\}'):
        match = re.search(pattern, cleaned, re.DOTALL)
        if match:
            json_str = match.group()
            try:
                return json.loads(json_str)
            except json.JSONDecodeError:
                repaired = repair_json(json_str)
                if repaired is not None:
                    try:
                        return json.loads(repaired)
                    except json.JSONDecodeError:
                        pass

    # 3. Try repairing the entire cleaned text
    repaired = repair_json(cleaned)
    if repaired is not None:
        return json.loads(repaired)

    # All attempts failed — raise the original error
    return json.loads(cleaned)


def repair_json(text: str) -> str | None:
    """Attempt to repair common JSON issues in LLM output.

    Handles:
        - Trailing commas before } or ]
        - Missing commas between objects in arrays (} { → }, {)
        - Missing commas between key-value pairs
        - Missing commas after string/number/bool/null values before next key
        - Trailing text after the JSON block

    Returns:
        Repaired JSON string, or None if repair failed.
    """
    text = text.strip()

    # Try parsing as-is first
    try:
        json.loads(text)
        return text
    except json.JSONDecodeError:
        pass

    repaired = text

    # 1. Remove trailing commas before } or ]
    repaired = re.sub(r',\s*([}\]])', r'\1', repaired)

    # 2. Add missing commas between } and { (array elements without comma)
    repaired = re.sub(r'(\})\s*(\{)', r'\1,\2', repaired)

    # 3. Add missing commas between } and "key" (missing comma after object value)
    repaired = re.sub(r'(\})\s*(")', r'\1,\2', repaired)

    # 4. Add missing commas between ] and { or " (missing comma after array close)
    repaired = re.sub(r'(\])\s*(\{|")', r'\1,\2', repaired)

    # 5. Add missing commas between string values and next key
    # Handles: "val1" "key2": → "val1","key2":
    # Also handles no-space: "val1""key2": → "val1","key2":
    repaired = re.sub(
        r'("(?:[^"\\]|\\.)*")(\s*)("(?:[^"\\]|\\.)*")(\s*:)',
        r'\1,\2\3\4',
        repaired,
    )

    # 6. Add missing commas after numeric/boolean/null values before next key
    # Handles: :123 "key2": → :123,"key2":
    repaired = re.sub(
        r'(\b(?:true|false|null|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?))(\s*)("(?:[^"\\]|\\.)*")(\s*:)',
        r'\1,\2\3\4',
        repaired,
    )

    # 7. Remove any text after the final closing bracket
    repaired = _truncate_to_json_boundary(repaired)

    try:
        json.loads(repaired)
        return repaired
    except json.JSONDecodeError:
        return None


def _strip_code_fences(text: str) -> str:
    """Remove markdown code fences from text."""
    if text.startswith("```"):
        lines = text.split("\n")
        lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return text


def _truncate_to_json_boundary(text: str) -> str:
    """Truncate text to the end of the first complete JSON structure."""
    if text.startswith('['):
        depth = 0
        in_str = False
        esc = False
        for i, ch in enumerate(text):
            if esc:
                esc = False
                continue
            if ch == '\\':
                esc = True
                continue
            if ch == '"':
                in_str = not in_str
                continue
            if in_str:
                continue
            if ch == '[':
                depth += 1
            elif ch == ']':
                depth -= 1
                if depth == 0:
                    return text[:i + 1]
    elif text.startswith('{'):
        depth = 0
        in_str = False
        esc = False
        for i, ch in enumerate(text):
            if esc:
                esc = False
                continue
            if ch == '\\':
                esc = True
                continue
            if ch == '"':
                in_str = not in_str
                continue
            if in_str:
                continue
            if ch == '{':
                depth += 1
            elif ch == '}':
                depth -= 1
                if depth == 0:
                    return text[:i + 1]
    return text
