# Offline Fake CodeBuddy executable. It is only used by the test harness.
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from offline_ai_main_runner import FakeLLM
from barrier import record_test_request, test_request_barrier

test_request_barrier("codebuddy_cli")
record_test_request(event="codebuddy_start", prompt_chars=0)

schema = {}
for i, value in enumerate(sys.argv):
    if value == "--json-schema" and i + 1 < len(sys.argv):
        try:
            schema = json.loads(sys.argv[i + 1])
        except (TypeError, ValueError):
            schema = {}
prompt = sys.stdin.read() if not sys.stdin.isatty() else ""
data = FakeLLM().generate_structured(prompt, schema)
sys.stdout.write(json.dumps({"result": data}, ensure_ascii=False))
sys.stdout.flush()
sys.exit(0)
