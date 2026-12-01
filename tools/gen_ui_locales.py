# -*- coding: utf-8 -*-
"""Regenerate src/ui/locales/{zh,en}.json from app.py's legacy dictionaries.

The runtime still merges app.py's ``_UI_EN`` / ``_UI_ZH`` over these files, so
the JSON is the canonical snapshot for review/parity checks. Run this after
adding a real translation, then run ``python -m tools.check_ui_i18n``.

    python -m tools.gen_ui_locales
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
OUT_DIR = ROOT / "src" / "ui" / "locales"
CJK = re.compile(r"[\u3400-\u9fff]")


def _merge(node, target):
    if isinstance(node, ast.Dict):
        for key, value in zip(node.keys, node.values):
            if isinstance(key, ast.Constant) and isinstance(value, ast.Constant):
                if isinstance(key.value, str) and isinstance(value.value, str):
                    target[key.value] = value.value


def extract(target_name: str, tree) -> dict:
    result = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == target_name:
                    _merge(node.value, result)
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
              and isinstance(node.func.value, ast.Name)
              and node.func.value.id == target_name
              and node.func.attr == "update" and node.args):
            _merge(node.args[0], result)
    return result


def main() -> int:
    tree = ast.parse(APP.read_text(encoding="utf-8-sig"))
    zh = extract("_UI_ZH", tree)
    en = extract("_UI_EN", tree)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for code, data in (("zh", zh), ("en", en)):
        (OUT_DIR / f"{code}.json").write_text(
            json.dumps(dict(sorted(data.items())), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
    print(f"zh={len(zh)} en={len(en)} -> {OUT_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
