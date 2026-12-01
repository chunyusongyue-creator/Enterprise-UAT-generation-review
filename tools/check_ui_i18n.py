# -*- coding: utf-8 -*-
"""Static i18n contract check: fails (non-zero exit) on a missing UI translation.

Checks, in order:
1. Every ``ui_t(<CJK literal>)`` in app.py has a deterministic English entry.
2. ``src/ui/locales/{zh,en}.json`` match the runtime dictionaries (no drift).
3. No empty translation value.
4. No English value contains developer CJK, except an explicit allowlist of
   identity/mixed labels.

    python -m tools.check_ui_i18n
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
LOCALES = ROOT / "src" / "ui" / "locales"
CJK = re.compile(r"[\u3400-\u9fff]")

# Labels that intentionally keep a CJK term in both languages (identity or
# mixed brand terms). Keep this list short and reviewed.
CJK_EN_ALLOWLIST = {
    "🌐 Language / 语言",
    "语言",
    "中文",
    "English",
}

REQUIRED_PROGRESS = [
    "准备检查需求…", "正在启动需求检查…", "读取文档并解析需求",
    "合并两层结果并整理澄清问题", "完成", "失败",
]


def _merge(node, target):
    if isinstance(node, ast.Dict):
        for key, value in zip(node.keys, node.values):
            if isinstance(key, ast.Constant) and isinstance(value, ast.Constant):
                if isinstance(key.value, str) and isinstance(value.value, str):
                    target[key.value] = value.value


def extract(tree, name):
    result = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    _merge(node.value, result)
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
              and isinstance(node.func.value, ast.Name)
              and node.func.value.id == name and node.func.attr == "update"
              and node.args):
            _merge(node.args[0], result)
    return result


def ui_t_literals(tree):
    out = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "ui_t" and node.args):
            arg = node.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                out.append((node.lineno, arg.value))
    return out


def collect():
    tree = ast.parse(APP.read_text(encoding="utf-8-sig"))
    zh = extract(tree, "_UI_ZH")
    en = extract(tree, "_UI_EN")
    return tree, zh, en


def localized_ui_literals(tree):
    return [t for _, t in ui_t_literals(tree) if CJK.search(t)]


def locale_drift(zh, en):
    problems = []
    for code, expected in (("zh", zh), ("en", en)):
        path = LOCALES / f"{code}.json"
        if not path.is_file():
            problems.append(f"missing locale file: {path}")
            continue
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            problems.append(f"unreadable locale file {path}: {exc}")
            continue
        if set(loaded) != set(expected):
            only_file = set(loaded) - set(expected)
            only_code = set(expected) - set(loaded)
            problems.append(
                f"{code}.json drift: only_in_file={len(only_file)} "
                f"only_in_code={len(only_code)}")
    return problems


def cjk_english_values(en):
    return [k for k, v in en.items()
            if CJK.search(v) and k not in CJK_EN_ALLOWLIST]


def check(verbose=True):
    tree, zh, en = collect()
    literal = localized_ui_literals(tree)
    missing = [t for t in literal if t not in en]
    empty = sorted({k for k, v in {**en, **zh}.items() if not str(v).strip()})
    cjk_values = cjk_english_values(en)
    drift = locale_drift(zh, en)
    progress_missing = [s for s in REQUIRED_PROGRESS if s not in en]

    if verbose:
        print(f"ui_t CJK literals : {len(literal)}")
        print(f"en keys           : {len(en)}")
        print(f"missing en        : {len(missing)}")
        print(f"empty values      : {len(empty)}")
        print(f"cjk in en values  : {len(cjk_values)}")
        print(f"progress missing  : {len(progress_missing)}")
        print(f"locale drift      : {len(drift)}")
        for item in missing[:10]:
            print("  MISSING", repr(item[:80]))
        for item in cjk_values[:10]:
            print("  CJK_EN ", repr(item[:80]))
        for item in drift[:4]:
            print("  DRIFT  ", item)

    ok = not (missing or empty or cjk_values or drift or progress_missing)
    return ok, {
        "literal": len(literal),
        "missing": missing,
        "empty": empty,
        "cjk_values": cjk_values,
        "drift": drift,
        "progress_missing": progress_missing,
    }


def main():
    ok, report = check()
    print("UI_I18N_CONTRACT", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
