# -*- coding: utf-8 -*-
"""Real-Worker Stop/Stop-All/Resume integration (offline Fake SDK/CLI).

One file, two continuous scenarios (no full regeneration beyond them):
1. CodeBuddy single Stop: CLI request in flight -> graceful stop -> checkpoint,
   CLI/worker exit, slot release starts the queued Run, Resume uses the same
   backend/model/prompt and does not re-execute saved batches.
2. Three Runs (Direct, CodeBuddy, Direct) with limit=2 (configured value, not a
   constant): one queued, Stop All, both active Runs finish their current group,
   checkpoints saved, queued stays paused, no auto-start, each Run resumed
   separately to Final Excel; Formal AC identity and artifacts stay Run-scoped.

Offline safety: private scheduler state file (the live UI server cannot see or
promote these Runs), Fake SDK/Fake CLI only, no real credentials.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import time
import unittest
import uuid
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from uat_services import paths, pipeline_launch, scheduler, task_manager  # noqa: E402

HARNESS = ROOT / "tests" / "concurrency_harness"
FIXTURES = HARNESS / "fixtures"
DOCX = (ROOT / "data/output/runs/20261102_101332/input_document/"
        "AI_UAT_2_Complex_Requirements.docx")
RUNS = {"A": "run_a_transfer.json", "B": "run_b_account.json",
        "C": "run_c_loan.json"}
SENTINELS = {"A": "RUN_A_TRANSFER", "B": "RUN_B_ACCOUNT", "C": "RUN_C_LOAN"}


class StopAllResumeIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from api import main as api_main
        cls.old_env = dict(os.environ)
        cls.barrier_dir = ROOT / "test_artifacts/offline" / (
            "barrier_" + uuid.uuid4().hex[:8])
        cls.log = ROOT / "test_artifacts/offline" / (
            "requests_" + uuid.uuid4().hex[:8] + ".jsonl")
        cls.barrier_dir.mkdir(parents=True, exist_ok=True)
        (ROOT / "test_artifacts/offline/fail_closed").mkdir(parents=True, exist_ok=True)
        os.environ.update({
            "DEEPSEEK_API_KEY": "offline-test-key",
            "GLM_API_KEY": "offline-test-key",
            "ZAI_API_KEY": "offline-test-key",
            "UAT_TEST_HARNESS": "1",
            "UAT_TEST_HARNESS_DIR": str(HARNESS),
            "UAT_TEST_BARRIER_DIR": str(cls.barrier_dir),
            "UAT_TEST_REQUEST_LOG": str(cls.log),
            "UAT_TEST_BARRIER_TIMEOUT": "180",
            "UAT_OFFLINE_PROMPT_LOG": str(ROOT / "test_artifacts/offline" /
                                           "prompts_stopall.log"),
        })
        cls.scheduler_state = ROOT / "test_artifacts/offline" / (
            "scheduler_" + uuid.uuid4().hex[:8] + ".json")
        cls._state_patch = patch.object(
            scheduler, "_state_path", lambda: cls.scheduler_state)
        cls._state_patch.start()
        cls.client = TestClient(api_main.create_app())
        cls._client_cm = cls.client.__enter__()

    @classmethod
    def tearDownClass(cls):
        client_cm = getattr(cls, "_client_cm", None)
        try:
            if client_cm is not None:
                client_cm.__exit__(None, None, None)
        finally:
            state_patch = getattr(cls, "_state_patch", None)
            if state_patch is not None:
                state_patch.stop()
            state_file = getattr(cls, "scheduler_state", None)
            if state_file is not None:
                state_file.unlink(missing_ok=True)
            os.environ.clear()
            os.environ.update(cls.old_env)
            shutil.rmtree(getattr(cls, "barrier_dir", ROOT), ignore_errors=True)
            if getattr(cls, "log", None) is not None:
                cls.log.unlink(missing_ok=True)
            (ROOT / "test_artifacts/offline/prompts_stopall.log").unlink(
                missing_ok=True)

    def setUp(self):
        self.scheduler_state.unlink(missing_ok=True)
        self.run_ids: dict[str, str] = {}
        self.addCleanup(self._cleanup_runs)

    def _cleanup_runs(self):
        for run_id in list(self.run_ids.values()):
            folder = paths.run_folder(run_id)
            if folder is not None:
                shutil.rmtree(folder, ignore_errors=True)

    # ------------------------------------------------------------- helpers
    def _upload(self) -> str:
        unique = (ROOT / "test_artifacts/offline" /
                  f"stopall_{uuid.uuid4().hex[:8]}.docx")
        unique.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(DOCX) as src, zipfile.ZipFile(unique, "w") as dst:
            for item in src.infolist():
                dst.writestr(item, src.read(item.filename))
            dst.comment = f"stopall-{uuid.uuid4().hex}".encode()
        self.addCleanup(unique.unlink, missing_ok=True)
        with unique.open("rb") as handle:
            response = self.client.post("/api/uploads", files={
                "file": (unique.name, handle,
                         "application/vnd.openxmlformats-officedocument."
                         "wordprocessingml.document")})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["upload_id"]

    def _create(self, label: str, backend: str, prompt: str, language: str) -> str:
        os.environ["UAT_OFFLINE_BASE_FIXTURE"] = str(FIXTURES / RUNS[label])
        upload_id = self._upload()
        response = self.client.post("/api/tasks", json={
            "upload_id": upload_id, "backend": backend,
            "model": "deepseek-v4.1-flash", "prompt_version": prompt,
            "bank_v1": False, "react": False, "issue_agent": False,
            "language": language, "preflight_confirmed": True,
        }, headers={"X-UAT-Client": "stopall-test"})
        self.assertEqual(response.status_code, 201, response.text)
        run_id = response.json()["run_id"]
        self.run_ids[label] = run_id
        marker = (ROOT / "test_artifacts/offline/fail_closed" /
                  f"{run_id}.json")
        marker.write_text(json.dumps({
            "harness_dir": str(HARNESS.resolve()),
            "fixture": str((FIXTURES / RUNS[label]).resolve()),
            "barrier_dir": str(self.barrier_dir.resolve()),
            "request_log": str(self.log.resolve()),
        }), encoding="utf-8")
        self.addCleanup(marker.unlink, missing_ok=True)
        return run_id

    def _started(self, label: str) -> Path:
        return self.barrier_dir / f"{self.run_ids[label]}.started.json"

    def _release(self, label: str) -> None:
        (self.barrier_dir / f"{self.run_ids[label]}.release").write_text(
            "release", encoding="utf-8")

    def _wait_barrier(self, label: str, timeout: float = 60) -> dict:
        path = self._started(label)
        deadline = time.time() + timeout
        while time.time() < deadline and not path.is_file():
            time.sleep(0.2)
        self.assertTrue(path.is_file(), f"no barrier for {label}")
        return json.loads(path.read_text(encoding="utf-8"))

    def _task(self, label: str) -> dict:
        response = self.client.get(
            f"/api/tasks/{self.run_ids[label]}",
            headers={"X-UAT-Client": "stopall-test"})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _wait_status(self, label: str, statuses: tuple[str, ...],
                     timeout: float = 180) -> str:
        deadline = time.time() + timeout
        status = ""
        while time.time() < deadline:
            status = self._task(label).get("status", "")
            if status in statuses:
                return status
            time.sleep(1)
        return status

    def _requests_for(self, label: str) -> list[dict]:
        if not self.log.is_file():
            return []
        rows = [json.loads(line) for line in
                self.log.read_text(encoding="utf-8").splitlines() if line.strip()]
        return [row for row in rows if row.get("run_id") == self.run_ids[label]]

    def _alive(self, pid) -> bool:
        from uat_services import process_identity
        return bool(pid) and process_identity.process_alive(pid)

    def _folder(self, label: str) -> Path:
        deadline = time.time() + 60
        while time.time() < deadline:
            folder = paths.run_folder(self.run_ids[label])
            if folder is not None:
                return folder
            time.sleep(0.2)
        self.fail(f"no run folder for {label}")

    def _excel_text(self, label: str) -> str:
        folder = self._folder(label)
        excel = folder / "UAT_Final.xlsx"
        self.assertTrue(excel.is_file(), f"no final excel for {label}")
        workbook = load_workbook(excel)
        return "\n".join(str(cell.value or "") for row in
                         workbook["UAT Test Cases"].iter_rows() for cell in row)

    def _job_pids(self, job_id: str) -> list[int]:
        registry = paths.PIPELINE_JOBS_DIR / str(job_id) / "processes.json"
        if not registry.is_file():
            return []
        rows = json.loads(registry.read_text(encoding="utf-8"))
        return [int(row["pid"]) for row in rows
                if isinstance(row, dict) and row.get("pid")]

    def _saved_batches(self, label: str) -> dict[str, str]:
        folder = self._folder(label)
        result = {}
        for path in sorted((folder / "generation_batches").glob("*.json")):
            result[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
        return result

    def _formal_ac_ids(self, label: str) -> set[str]:
        folder = self._folder(label)
        ids: set[str] = set()
        pattern = re.compile(r"REQ-\d+::AC:\d+")
        for path in folder.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in (".json", ".txt"):
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            ids.update(pattern.findall(text))
        return ids

    # ------------------------------------------------------------- tests
    def test_missing_harness_dir_refuses_worker_launch(self):
        from uat_services.pipeline_launch import LaunchError
        with patch.dict(os.environ, {"UAT_TEST_HARNESS": "1",
                                     "UAT_TEST_HARNESS_DIR": ""}):
            with self.assertRaisesRegex(LaunchError, "OFFLINE_TEST_HARNESS_MISSING"):
                pipeline_launch.build_env(
                    run_id="r1", backend="direct_api", model="deepseek-v4.1-flash",
                    prompt_version="H0", bank_v1=False, react=False,
                    issue_agent=False)
        # Independent boundary: test facilities but the harness switch is gone.
        with patch.dict(os.environ, {"UAT_TEST_REQUEST_LOG": "x.jsonl",
                                     "UAT_TEST_HARNESS": ""}, clear=False):
            with self.assertRaisesRegex(LaunchError, "OFFLINE_TEST_HARNESS_MISSING"):
                pipeline_launch.build_env(
                    run_id="r2", backend="direct_api", model="deepseek-v4.1-flash",
                    prompt_version="H0", bank_v1=False, react=False,
                    issue_agent=False)

    def test_codebuddy_stop_frees_slot_and_resume_skips_saved_batches(self):
        a = self._create("A", "direct_api", "H0", "en")
        self._wait_barrier("A")
        b = self._create("B", "codebuddy_cli", "H0", "zh")
        b_started = self._wait_barrier("B")
        c = self._create("C", "direct_api", "H2", "zh")
        self.assertEqual(self._task("C").get("status"), "queued")
        self.assertFalse(self._started("C").exists(), "C started while 2 slots busy")

        stop = self.client.post(f"/api/tasks/{b}/stop",
                                headers={"X-UAT-Client": "stopall-test"})
        self.assertEqual(stop.status_code, 200, stop.text)
        self.assertIn(stop.json().get("status"), ("stopping", "paused"))
        self._release("B")
        self.assertEqual(self._wait_status("B", ("paused",)), "paused")

        b_folder = self._folder("B")
        paused = json.loads((b_folder / "final_pipeline_status.json").read_text(
            encoding="utf-8"))
        self.assertEqual(paused.get("pipeline_status"), "PAUSED_RESUMABLE")
        saved_batches = self._saved_batches("B")
        b_requests = len(self._requests_for("B"))
        self.assertEqual(self._task("A").get("status"), "running")

        # Slot release: the queued C starts by itself, B stays paused.
        self._wait_barrier("C", timeout=120)
        self.assertEqual(self._task("C").get("status"), "running")
        self.assertEqual(self._task("B").get("status"), "paused")

        # No further model/CLI request for B after the stop.
        time.sleep(2)
        self.assertEqual(len(self._requests_for("B")), b_requests)

        # CLI, ai_main and supervisor all exited.
        b_job = task_manager.job_for_run(b)
        self.assertEqual(b_job.get("status"), "completed", b_job)
        self.assertFalse(self._alive(b_job.get("pid")), "B ai_main still alive")
        self.assertFalse(self._alive(b_started.get("pid")), "B worker still alive")
        cli_pids = [row.get("pid") for row in self._requests_for("B")
                    if row.get("event") == "codebuddy_start"]
        self.assertTrue(cli_pids, "no fake CLI pid recorded")
        for pid in cli_pids + self._job_pids(b_job.get("job_id")):
            self.assertFalse(self._alive(pid), f"B process still alive: {pid}")

        # Finish A and C, then resume B in the freed slot.
        self._release("A")
        self._release("C")
        self._wait_status("A", ("completed",), 240)
        self._wait_status("C", ("completed",), 240)
        resume = self.client.post(f"/api/tasks/{b}/resume",
                                  headers={"X-UAT-Client": "stopall-test"})
        self.assertEqual(resume.status_code, 200, resume.text)
        self.assertEqual(self._wait_status("B", ("completed",), 240), "completed")
        after_resume = self._saved_batches("B")
        for name, digest in saved_batches.items():
            self.assertEqual(after_resume.get(name), digest,
                             f"saved batch rewritten on Resume: {name}")

        for label in ("A", "B", "C"):
            text = self._excel_text(label)
            self.assertIn(SENTINELS[label], text)
            for other, sentinel in SENTINELS.items():
                if other != label:
                    self.assertNotIn(sentinel, text)
            config = json.loads((self._folder(label) / "experiment_config.json")
                                .read_text(encoding="utf-8"))
            self.assertEqual(config.get("run_id"), self.run_ids[label])
        self.assertEqual(self._task("B").get("task_context", {}).get("run_config", {})
                         .get("backend"), "codebuddy_cli")

    def test_stop_all_pauses_two_active_and_one_queued_then_resume_each(self):
        a = self._create("A", "direct_api", "H0", "en")
        a_started = self._wait_barrier("A")
        b = self._create("B", "codebuddy_cli", "H0", "zh")
        b_started = self._wait_barrier("B")
        c = self._create("C", "direct_api", "H2", "zh")
        self.assertEqual(self._task("C").get("status"), "queued")

        quota_before = self.client.get("/api/system/queue").json()
        self.assertEqual(quota_before["concurrency_limit"], 2)
        ac_before = {"A": self._formal_ac_ids("A"), "B": self._formal_ac_ids("B")}

        from uat_services import task_context
        with patch.object(task_context, "list_task_contexts", return_value=[]):
            stopped = self.client.post("/api/system/stop-all",
                                       json={"reason": "integration stop all"},
                                       headers={"X-UAT-Client": "stopall-test"})
        self.assertEqual(stopped.status_code, 200, stopped.text)
        body = stopped.json()
        self.assertTrue(body.get("graceful"), body)
        self.assertEqual(set(body.get("stopping") or []), {a, b})
        self.assertIn(c, body.get("paused") or [])

        self._release("A")
        self._release("B")
        for label in ("A", "B"):
            self.assertEqual(self._wait_status(label, ("paused",), 240), "paused")
            status = json.loads((self._folder(label) / "final_pipeline_status.json")
                                .read_text(encoding="utf-8"))
            self.assertEqual(status.get("pipeline_status"), "PAUSED_RESUMABLE")

        # Queued C stays paused and never started; no auto-start after slots free.
        self.assertEqual(self._wait_status("C", ("paused",), 120), "paused")
        time.sleep(4)
        self.assertFalse(self._started("C").exists(), "paused C auto-started")
        queue = self.client.get("/api/system/queue").json()
        self.assertEqual(queue["running"], [])
        self.assertEqual(queue["queued"], [])
        for label in ("A", "B", "C"):
            context = self._task(label).get("task_context", {})
            self.assertTrue(context.get("paused"), f"{label} not paused")
        for label, started in (("A", a_started), ("B", b_started)):
            job = task_manager.job_for_run(self.run_ids[label])
            self.assertEqual(job.get("status"), "completed", (label, job))
            pids = [job.get("pid"), started.get("pid")] + self._job_pids(job.get("job_id"))
            deadline = time.time() + 15
            while time.time() < deadline and any(self._alive(pid) for pid in pids):
                time.sleep(0.25)
            for pid in pids:
                self.assertFalse(self._alive(pid), f"{label} process alive: {pid}")

        saved = {label: self._saved_batches(label) for label in ("A", "B")}

        order = ["A", "B", "C"]
        for index, label in enumerate(order):
            if label == "C":
                # C never started, so it has no checkpoint/manifest: production
                # Resume must refuse; Start is the legal path for a paused
                # queued Run (no fake resume, no new feature).
                refused = self.client.post(
                    f"/api/tasks/{self.run_ids[label]}/resume",
                    headers={"X-UAT-Client": "stopall-test"})
                self.assertEqual(refused.status_code, 409, refused.text)
                self.assertEqual(refused.json()["error"]["code"], "RESUME_REFUSED")
                started = self.client.post(
                    f"/api/tasks/{self.run_ids[label]}/start",
                    headers={"X-UAT-Client": "stopall-test"})
                self.assertEqual(started.status_code, 200, started.text)
                self._wait_barrier("C", 120)
                self._release("C")
            else:
                resume = self.client.post(
                    f"/api/tasks/{self.run_ids[label]}/resume",
                    headers={"X-UAT-Client": "stopall-test"})
                self.assertEqual(resume.status_code, 200, resume.text)
            self.assertEqual(self._wait_status(label, ("completed",), 300), "completed")
            for other in order[index + 1:]:
                self.assertEqual(self._task(other).get("status"), "paused",
                                 f"{other} started during {label} Recovery")

        for label in ("A", "B"):
            after_batches = self._saved_batches(label)
            for name, digest in saved[label].items():
                self.assertEqual(after_batches.get(name), digest,
                                 f"{label} saved batch re-executed: {name}")
            ac_after = self._formal_ac_ids(label)
            self.assertTrue(ac_before[label].issubset(ac_after),
                            f"{label} lost Formal AC IDs after Resume")

        for label in ("A", "B", "C"):
            text = self._excel_text(label)
            self.assertIn(SENTINELS[label], text)
            for other, sentinel in SENTINELS.items():
                if other != label:
                    self.assertNotIn(sentinel, text)
            config = json.loads((self._folder(label) / "experiment_config.json")
                                .read_text(encoding="utf-8"))
            self.assertEqual(config.get("run_id"), self.run_ids[label])
            self.assertEqual(config.get("llm_backend"),
                             {"A": "direct_api", "B": "codebuddy_cli",
                              "C": "direct_api"}[label])
        # History: new Runs must list/read/export/download; old Runs must not crash.
        legacy = self.client.get("/api/runs", params={"page_size": 25})
        self.assertEqual(legacy.status_code, 200, legacy.text)
        self.assertTrue(all("display_name" in item for item in
                            legacy.json().get("items", [])))
        for label in ("A", "B", "C"):
            run = self.run_ids[label]
            listing = self.client.get("/api/runs", params={"search": run})
            self.assertEqual(listing.status_code, 200, listing.text)
            self.assertIn(run, [item["run_id"] for item in
                                listing.json().get("items", [])])
            detail = self.client.get(f"/api/runs/{run}")
            self.assertEqual(detail.status_code, 200, detail.text)
            files = self.client.get(f"/api/runs/{run}/files")
            self.assertEqual(files.status_code, 200, files.text)
            names = [item.get("name") for item in files.json().get("items", [])]
            self.assertIn("UAT_Final.xlsx", names)
            requirements = self.client.get(f"/api/runs/{run}/requirements")
            self.assertEqual(requirements.status_code, 200, requirements.text)
            self.assertTrue(requirements.json().get("items"))
            export = self.client.get(f"/api/runs/{run}/export")
            self.assertEqual(export.status_code, 200, export.text)
            self.assertGreater(len(export.content), 1000)
            log = self.client.get(f"/api/runs/{run}/export/log")
            self.assertEqual(log.status_code, 200, log.text)
        final_queue = self.client.get("/api/system/queue").json()
        self.assertEqual(final_queue["running"], [])
        self.assertEqual(final_queue["queued"], [])

        # Old attempts are terminal and per-job; config/counters are not reused.
        for label in ("A", "B"):
            job = task_manager.job_for_run(self.run_ids[label])
            self.assertIn(job.get("status"), ("completed", "failed"), job)
            job_dir = paths.PIPELINE_JOBS_DIR / str(job.get("job_id"))
            self.assertTrue((job_dir / "processes.json").is_file())
            self.assertEqual(json.loads((job_dir / "config.json").read_text(
                encoding="utf-8")).get("run_id"), self.run_ids[label])



if __name__ == "__main__":
    unittest.main(verbosity=2)









