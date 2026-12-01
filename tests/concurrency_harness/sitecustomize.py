# Offline cross-process harness. Only active inside a test Worker started by the
# project's own test process; normal production launch has UAT_TEST_HARNESS unset.
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

if os.getenv("UAT_TEST_HARNESS", "") == "1" and "ai_main.py" in " ".join(sys.argv):
    root = Path(os.environ.get("UAT_TEST_PROJECT_ROOT", "")).resolve()
    backend = os.environ.get("UAT_LLM_BACKEND", "")
    fixture = os.environ.get("UAT_OFFLINE_BASE_FIXTURE", "").strip()
    if not fixture or not Path(fixture).is_file():
        raise RuntimeError("OFFLINE_TEST_FIXTURE_MISSING")
    if root.is_dir():
        sys.path.insert(0, str(root))
        sys.path.insert(0, str(root / "tests"))
        if backend == "codebuddy_cli":
            fake = Path(__file__).with_name("fake_codebuddy.py")
            sentinel = str(fake.resolve())
            real_popen = subprocess.Popen

            def _which(name, *args, **kwargs):
                if str(name).lower() in ("codebuddy", "codebuddy.cmd", "cbc"):
                    return sentinel
                return shutil.which.__wrapped__(name, *args, **kwargs) \
                    if hasattr(shutil.which, "__wrapped__") else None

            def _popen(args, *popen_args, **popen_kwargs):
                argv = list(args) if isinstance(args, (list, tuple)) else [args]
                if argv and str(argv[0]) == sentinel:
                    argv = [sys.executable, sentinel, *argv[1:]]
                return real_popen(argv, *popen_args, **popen_kwargs)

            # Keep the original resolver for every non-CodeBuddy executable.
            original_which = shutil.which

            def _which_with_fallback(name, *args, **kwargs):
                if str(name).lower() in ("codebuddy", "codebuddy.cmd", "cbc"):
                    return sentinel
                return original_which(name, *args, **kwargs)

            class _HarnessPopen(real_popen):
                def __init__(self, args, *popen_args, **popen_kwargs):
                    argv = list(args) if isinstance(args, (list, tuple)) else [args]
                    if argv and str(argv[0]) == sentinel:
                        argv = [sys.executable, sentinel, *argv[1:]]
                    super().__init__(argv, *popen_args, **popen_kwargs)

            shutil.which = _which_with_fallback
            subprocess.Popen = _HarnessPopen
        else:
            os.environ.setdefault("UAT_OFFLINE_REAL_DIRECT", "1")
            import offline_ai_main_runner  # noqa: F401
