# -*- coding: utf-8 -*-
"""把历史 Run 的 semantic_judge.json 转成新的 ac_ref.json 归属格式。

- 只写 bank_v1/ac_ref.json，不动 UAT Excel、不动评分、不删案例
- 已有 ac_ref.json 时默认跳过（--force 覆盖）
- 转换结果标记来源，不冒充"生成器同次产出"

用法：
    python backfill_ac_ref.py                       # 最近两个有语义判断的 Run
    python backfill_ac_ref.py <run1> <run2> ...
    python backfill_ac_ref.py --all
    python backfill_ac_ref.py <run> --force
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RUNS = ROOT / 'data' / 'output' / 'runs'

SCHEMA = 'BANK_V1_AC_ATTRIBUTION_V1'


def _atomic_write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name('.' + path.name + '.' + str(os.getpid()) + '.tmp')
    try:
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def ac_label(item: dict) -> str:
    """Prefer the original document numbering; fall back to the prompt handle."""
    marker = str(item.get('marker') or '').strip()
    if marker:
        return '原文第' + marker + '条'
    code = str(item.get('id') or '').strip()
    return code or ''


def convert(run_dir: Path) -> dict:
    folder = run_dir / 'bank_v1'
    source = folder / 'semantic_judge.json'
    if not source.is_file():
        raise FileNotFoundError('没有 semantic_judge.json')
    payload = json.loads(source.read_text(encoding='utf-8'))
    rows = payload.get('case_results')
    if not isinstance(rows, list):
        raise ValueError('semantic_judge.json 结构不正确')

    cases = {}
    filled = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        cid = str(row.get('case_id') or '').strip()
        if not cid:
            continue
        labels = []
        for item in (row.get('matched_ac_texts') or []):
            if isinstance(item, dict):
                label = ac_label(item)
                if label and label not in labels:
                    labels.append(label)
        ac_ref = '、'.join(labels[:3])
        if ac_ref:
            filled += 1
        cases[cid] = {
            'requirement_id': str(row.get('requirement_id') or ''),
            'ac_ref': ac_ref,
            'ac_reason': str(row.get('reason') or '').strip()[:300],
        }

    return {
        'schema_version': SCHEMA,
        'run_id': run_dir.name,
        'model': str(payload.get('judge_model') or ''),
        'source': 'BACKFILLED_FROM_SEMANTIC_JUDGE',
        'verified_by_independent_judge': True,
        'note': ('由历史语义判断回填，不是生成器同次产出；'
                 '请在案例编辑区逐条确认后才算有效归属。'),
        'cases': cases,
        '_filled': filled,
    }


def eligible_runs() -> list[Path]:
    found = []
    for run in sorted(RUNS.iterdir()):
        if not run.is_dir():
            continue
        if (run / 'bank_v1' / 'semantic_judge.json').is_file():
            found.append(run)
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description='回填 ac_ref.json')
    parser.add_argument('runs', nargs='*', help='Run 目录名；留空=最近两个')
    parser.add_argument('--all', action='store_true', help='所有有语义判断的 Run')
    parser.add_argument('--force', action='store_true', help='覆盖已存在的 ac_ref.json')
    parser.add_argument('--dry-run', action='store_true', help='只显示将写入什么')
    args = parser.parse_args()

    if args.all:
        targets = eligible_runs()
    elif args.runs:
        targets = [RUNS / name for name in args.runs]
    else:
        targets = eligible_runs()[-2:]

    if not targets:
        print('没有找到带 semantic_judge.json 的 Run。', file=sys.stderr)
        return 2

    failures = 0
    for run in targets:
        if not run.is_dir():
            print(f'[跳过] 目录不存在：{run.name}', file=sys.stderr)
            failures += 1
            continue
        destination = run / 'bank_v1' / 'ac_ref.json'
        try:
            converted = convert(run)
        except (OSError, ValueError, UnicodeError) as exc:
            print(f'[失败] {run.name}: {type(exc).__name__}: {exc}', file=sys.stderr)
            failures += 1
            continue
        filled = converted.pop('_filled')
        if destination.exists() and not args.force:
            print(f'[跳过] {run.name}: ac_ref.json 已存在（--force 可覆盖）')
            continue
        if args.dry_run:
            print(f'[预演] {run.name}: {len(converted["cases"])} 条案例，{filled} 条有归属')
            continue
        _atomic_write(destination, converted)
        print(f'[写入] {run.name}: {len(converted["cases"])} 条案例，{filled} 条有归属 '
              f'-> bank_v1/ac_ref.json')
    return 1 if failures else 0


if __name__ == '__main__':
    raise SystemExit(main())
