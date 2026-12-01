"""Original app.py case-cell parsing/formatting (headless, verbatim).

Used by the V2 case editor so manual list/Test-Data cells keep the exact
Streamlit parsing behaviour.  No bank rule is implemented here.
"""
from __future__ import annotations

import ast
import json
import re




def _parse_list_cell(value):
    """
    把 Excel / data_editor 中的单元格内容恢复为 list[str]。
    """

    if value is None:
        return []

    if isinstance(value, list):
        return [
            str(item).strip()
            for item in value
            if str(item).strip()
        ]

    if isinstance(value, tuple):
        return [
            str(item).strip()
            for item in value
            if str(item).strip()
        ]

    text_value = str(value).strip()

    if not text_value:
        return []

    try:
        parsed = ast.literal_eval(text_value)
        if isinstance(parsed, (list, tuple)):
            return [
                str(item).strip()
                for item in parsed
                if str(item).strip()
            ]
    except Exception:
        pass

    lines = [
        re.sub(r"^\s*(?:\d+[.、)]|[-*•])\s*", "", line).strip()
        for line in text_value.splitlines()
        if line.strip()
    ]

    if len(lines) > 1:
        return lines

    return [text_value]


def _parse_test_data_cell(value):
    """
    把测试数据单元格恢复为 dict[str, str]。
    """

    if value is None:
        return {}

    if isinstance(value, dict):
        return {
            str(key): str(item)
            for key, item in value.items()
        }

    text_value = str(value).strip()

    if not text_value:
        return {}

    for parser in (json.loads, ast.literal_eval):
        try:
            parsed = parser(text_value)
            if isinstance(parsed, dict):
                return {
                    str(key): str(item)
                    for key, item in parsed.items()
                }
        except Exception:
            pass

    parsed_lines = {}

    for line in text_value.splitlines():
        stripped = line.strip()
        if not stripped:
            continue

        separator = None
        for candidate in (":", "：", "="):
            if candidate in stripped:
                separator = candidate
                break

        if separator is None:
            continue

        key, item = stripped.split(separator, 1)
        key = key.strip()
        item = item.strip()

        if key:
            parsed_lines[key] = item

    if parsed_lines:
        return parsed_lines

    # 无法识别键值结构时保留原内容，避免丢失人工编辑的数据。
    return {
        "value": text_value
    }


def _format_list_for_editor(values):
    """把 list[str] 转回适合 data_editor 展示的多行文本。"""

    if not values:
        return ""

    return "\n".join(
        str(item)
        for item in values
    )


def _format_test_data_for_editor(test_data):
    """把测试数据字典转成稳定、可读的 JSON 文本。"""

    if not test_data:
        return ""

    return json.dumps(
        test_data,
        ensure_ascii=False,
        indent=2
    )


__all__ = ['_parse_list_cell', '_parse_test_data_cell', '_format_list_for_editor', '_format_test_data_for_editor']
