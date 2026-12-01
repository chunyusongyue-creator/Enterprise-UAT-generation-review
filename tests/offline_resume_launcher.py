# -*- coding: utf-8 -*-
"""Test-only offline launcher for a fresh or resumed Run.

It reuses the established ``tests/offline_ai_main_runner.py`` boundary (real
``ai_main.py`` + real client factory + Fake OpenAI SDK).  It only adds:
- an optional ``--resume-run`` argument, and
- an optional simulated interruption after N fake model calls.
"""
from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import offline_ai_main_runner as runner  # noqa: E402

if len(sys.argv) < 2:
    raise SystemExit("document path missing")
doc = str(Path(sys.argv[1]).resolve())
resume_run = os.environ.get("UAT_TEST_RESUME_RUN", "").strip()
interrupt_after = int(os.environ.get("UAT_TEST_INTERRUPT_AFTER", "0") or 0)

if interrupt_after:
    original_generate = runner.FakeLLM.generate_structured
    counter = {"n": 0}

    def interrupted(self, prompt, schema):
        counter["n"] += 1
        if counter["n"] >= interrupt_after:
            raise KeyboardInterrupt("offline simulated interruption")
        return original_generate(self, prompt, schema)

    runner.FakeLLM.generate_structured = interrupted

sys.argv = ["ai_main.py", doc]
if resume_run:
    sys.argv.extend(["--resume-run", resume_run])
try:
    runpy.run_path(str(ROOT / "ai_main.py"), run_name="__main__")
except SystemExit as exc:
    print("HELPER_SYSTEM_EXIT", exc.code, flush=True)
