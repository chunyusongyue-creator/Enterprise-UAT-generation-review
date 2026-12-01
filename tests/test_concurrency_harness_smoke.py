# -*- coding: utf-8 -*-
"""Cross-process offline harness smoke: formal API -> Scheduler -> Worker."""
from __future__ import annotations

import json
import os
import zipfile
import shutil
import time
import unittest
import uuid
from ctypes import windll
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from unittest.mock import patch

from uat_services import scheduler as scheduler_service

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "tests" / "concurrency_harness"
DOCX_A = (ROOT / "data/output/runs/20261102_101332/input_document/"
          "AI_UAT_2_Complex_Requirements.docx")
FIXTURES = HARNESS / "fixtures"


class ConcurrencyHarnessSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old_env = dict(os.environ)
        cls.barrier_dir = ROOT / "test_artifacts/offline" / (
            "barrier_" + uuid.uuid4().hex[:8])
        cls.log = ROOT / "test_artifacts/offline" / (
            "requests_" + uuid.uuid4().hex[:8] + ".jsonl")
        cls.barrier_dir.mkdir(parents=True, exist_ok=True)
        cls.fail_closed_dir = ROOT / "test_artifacts/offline/fail_closed"
        cls.fail_closed_dir.mkdir(parents=True, exist_ok=True)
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
                                           "prompts_harness.log"),
        })
        cls.client = TestClient(__import__("api.main", fromlist=["create_app"]).create_app())
        # A live UI API process shares output/_web_scheduler.json and promotes
        # the same on-disk queue every few seconds.  If it sees these test Runs
        # it launches Workers from ITS environment, without the offline Fake
        # SDK/CLI (real model traffic) and without these barriers.  Keep the
        # offline queue private to this test process.
        cls.scheduler_state = ROOT / "test_artifacts/offline" / (
            "scheduler_" + uuid.uuid4().hex[:8] + ".json")
        cls._state_patch = patch.object(
            scheduler_service, "_state_path", lambda: cls.scheduler_state)
        cls._state_patch.start()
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
            shutil.rmtree(cls.barrier_dir, ignore_errors=True)
            cls.log.unlink(missing_ok=True)
            (ROOT / "test_artifacts/offline" / "prompts_harness.log").unlink(missing_ok=True)

    @staticmethod
    def _pid_alive(pid: int | None) -> bool:
        from uat_services import process_identity
        return process_identity.process_alive(pid)

    def _upload(self, docx: Path):
        unique = (ROOT / "test_artifacts/offline" /
                  f"harness_{uuid.uuid4().hex[:8]}.docx")
        unique.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(docx) as src, zipfile.ZipFile(unique, "w") as dst:
            for item in src.infolist():
                dst.writestr(item, src.read(item.filename))
            dst.comment = f"harness-{uuid.uuid4().hex}".encode()
        self.addCleanup(unique.unlink, missing_ok=True)
        with unique.open("rb") as handle:
            response = self.client.post("/api/uploads", files={
                "file": (unique.name, handle,
                         "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["upload_id"]

    def test_fail_closed_guard_and_no_api_test_config(self):
        from src.uat_chat import pipeline_worker
        from api.schemas import TaskCreateIn
        run_id = "guard" + uuid.uuid4().hex[:8]
        marker = self.fail_closed_dir / f"{run_id}.json"
        marker.write_text(json.dumps({
            "harness_dir": str(HARNESS.resolve()),
            "fixture": str(FIXTURES / "run_a_transfer.json"),
            "barrier_dir": str(self.barrier_dir.resolve()),
            "request_log": str(self.log.resolve()),
        }), encoding="utf-8")
        old = os.environ.pop("UAT_TEST_HARNESS", None)
        try:
            # A queued supervisor rebuilds its test environment from the
            # per-Run marker even if the parent environment was restored.
            pipeline_worker._offline_test_guard({"root": str(ROOT), "run_id": run_id})
            self.assertEqual(os.environ.get("UAT_TEST_HARNESS"), "1")
            marker.write_text(json.dumps({
                "harness_dir": str(HARNESS.resolve()),
                "fixture": str(FIXTURES / "missing.json"),
            }), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "OFFLINE_TEST_FIXTURE_MISSING"):
                pipeline_worker._offline_test_guard({"root": str(ROOT), "run_id": run_id})
            marker.write_text(json.dumps({
                "harness_dir": str(FIXTURES / "missing-harness"),
                "fixture": str(FIXTURES / "run_a_transfer.json"),
            }), encoding="utf-8")
            os.environ.pop("UAT_TEST_HARNESS", None)
            with self.assertRaisesRegex(RuntimeError, "OFFLINE_TEST_HARNESS_MISSING"):
                pipeline_worker._offline_test_guard({"root": str(ROOT), "run_id": run_id})
            marker.unlink()
            pipeline_worker._offline_test_guard({"root": str(ROOT), "run_id": run_id})
            self.assertFalse(any(name in TaskCreateIn.model_fields for name in
                                 ("harness", "fake_server", "test_config",
                                  "pythonpath", "executable")))
        finally:
            marker.unlink(missing_ok=True)
            if old is None:
                os.environ.pop("UAT_TEST_HARNESS", None)
            else:
                os.environ["UAT_TEST_HARNESS"] = old

    def _write_marker(self, run_id: str, fixture: str) -> None:
        payload = {
            "harness_dir": str(HARNESS.resolve()),
            "fixture": str((FIXTURES / fixture).resolve()),
            "barrier_dir": str(self.barrier_dir.resolve()),
            "request_log": str(self.log.resolve()),
        }
        path = self.fail_closed_dir / f"{run_id}.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        self.addCleanup(path.unlink, missing_ok=True)

    def _run(self, *, backend: str, model: str, prompt: str,
             language: str, fixture: str) -> tuple[str, Path, int]:
        os.environ["UAT_OFFLINE_BASE_FIXTURE"] = str(FIXTURES / fixture)
        docx = DOCX_A
        upload_id = self._upload(docx)
        response = self.client.post("/api/tasks", json={
            "upload_id": upload_id, "backend": backend, "model": model,
            "prompt_version": prompt, "bank_v1": False, "react": False,
            "issue_agent": False, "language": language,
            "preflight_confirmed": True,
        }, headers={"X-UAT-Client": "harness-smoke"})
        self.assertEqual(response.status_code, 201, response.text)
        run_id = response.json()["run_id"]
        self._write_marker(run_id, fixture)
        started = self.barrier_dir / f"{run_id}.started.json"
        deadline = time.time() + 60
        while time.time() < deadline and not started.is_file():
            time.sleep(0.2)
        self.assertTrue(started.is_file(), f"no model request barrier for {run_id}")
        info = json.loads(started.read_text(encoding="utf-8"))
        self.assertEqual(info["run_id"], run_id)
        self.assertEqual(info["backend"], backend)
        (self.barrier_dir / f"{run_id}.release").write_text("release", encoding="utf-8")
        task = None
        while time.time() < deadline:
            task = self.client.get(f"/api/tasks/{run_id}",
                                   headers={"X-UAT-Client": "harness-smoke"}).json()
            if task.get("status") in ("completed", "failed"):
                break
            time.sleep(1)
        self.assertIsNotNone(task)
        self.assertEqual(task.get("status"), "completed", task)
        from uat_services import paths
        folder = paths.run_folder(run_id)
        self.assertIsNotNone(folder)
        self.assertTrue((folder / "UAT_Final.xlsx").is_file())
        self.assertTrue((folder / "final_pipeline_status.json").is_file())
        workbook = load_workbook(folder / "UAT_Final.xlsx")
        sheet = workbook["UAT Test Cases"]
        text = "\n".join(str(cell.value or "") for row in sheet.iter_rows()
                         for cell in row)
        self.assertTrue(text)
        return run_id, folder, info["pid"], text

    def _create(self, *, backend: str, model: str, prompt: str,
                language: str, fixture: str) -> str:
        os.environ["UAT_OFFLINE_BASE_FIXTURE"] = str(FIXTURES / fixture)
        docx = DOCX_A
        upload_id = self._upload(docx)
        response = self.client.post("/api/tasks", json={
            "upload_id": upload_id, "backend": backend, "model": model,
            "prompt_version": prompt, "bank_v1": False, "react": False,
            "issue_agent": False, "language": language,
            "preflight_confirmed": True,
        }, headers={"X-UAT-Client": "harness-smoke"})
        self.assertEqual(response.status_code, 201, response.text)
        run_id = response.json()["run_id"]
        self._write_marker(run_id, fixture)
        return run_id

    def test_direct_and_codebuddy_overlap_with_isolated_fixtures(self):
        run_a = self._create(backend="direct_api", model="deepseek-v4.1-flash",
                             prompt="H0", language="en",
                             fixture="run_a_transfer.json")
        from uat_services import paths
        deadline = time.time() + 60
        while time.time() < deadline and paths.run_folder(run_a) is None:
            time.sleep(0.2)
        self.assertIsNotNone(paths.run_folder(run_a))
        run_b = self._create(backend="codebuddy_cli", model="deepseek-v4.1-flash",
                             prompt="H0", language="zh",
                             fixture="run_b_account.json")
        started_a = self.barrier_dir / f"{run_a}.started.json"
        started_b = self.barrier_dir / f"{run_b}.started.json"
        while time.time() < deadline and not (started_a.is_file() and started_b.is_file()):
            time.sleep(0.2)
        self.assertTrue(started_a.is_file())
        self.assertTrue(started_b.is_file())
        a_info = json.loads(started_a.read_text(encoding="utf-8"))
        b_info = json.loads(started_b.read_text(encoding="utf-8"))
        self.assertNotEqual(a_info["pid"], b_info["pid"])
        self.assertLessEqual(a_info["started_at"], b_info["started_at"])
        a_task = self.client.get(f"/api/tasks/{run_a}",
                                 headers={"X-UAT-Client": "harness-smoke"}).json()
        b_task = self.client.get(f"/api/tasks/{run_b}",
                                 headers={"X-UAT-Client": "harness-smoke"}).json()
        self.assertEqual(a_task["status"], "running")
        self.assertEqual(b_task["status"], "running")
        a_worker_pid = (a_task.get("job") or {}).get("pid")
        b_worker_pid = (b_task.get("job") or {}).get("pid")
        print("HARNESS_RUN_A_MODEL_PID", a_info["pid"])
        print("HARNESS_RUN_B_MODEL_PID", b_info["pid"])
        print("HARNESS_RUN_A_WORKER_PID", a_worker_pid)
        print("HARNESS_RUN_B_WORKER_PID", b_worker_pid)
        (self.barrier_dir / f"{run_a}.release").write_text("release", encoding="utf-8")
        (self.barrier_dir / f"{run_b}.release").write_text("release", encoding="utf-8")
        deadline = time.time() + 180
        runs = {}
        while time.time() < deadline:
            runs = {run: self.client.get(
                f"/api/tasks/{run}", headers={"X-UAT-Client": "harness-smoke"}).json()
                for run in (run_a, run_b)}
            if all(task.get("status") in ("completed", "failed")
                   for task in runs.values()):
                break
            time.sleep(1)
        self.assertEqual({task.get("status") for task in runs.values()}, {"completed"})
        pids = [a_info["pid"], b_info["pid"], a_worker_pid, b_worker_pid]
        exit_deadline = time.time() + 30
        while time.time() < exit_deadline and any(self._pid_alive(pid) for pid in pids):
            time.sleep(0.5)
        for pid in pids:
            self.assertFalse(self._pid_alive(pid), f"process still alive: {pid}")
        try:
            for run_id, sentinel, fixture in (
                    (run_a, "RUN_A_TRANSFER", "run_a_transfer.json"),
                    (run_b, "RUN_B_ACCOUNT", "run_b_account.json")):
                folder = paths.run_folder(run_id)
                self.assertIsNotNone(folder)
                workbook = load_workbook(folder / "UAT_Final.xlsx")
                text = "\n".join(str(cell.value or "") for row in
                                 workbook["UAT Test Cases"].iter_rows()
                                 for cell in row)
                self.assertIn(sentinel, text)
                meta = json.loads((folder / "experiment_config.json").read_text(
                    encoding="utf-8"))
                self.assertNotIn("RUN_B_ACCOUNT" if sentinel == "RUN_A_TRANSFER"
                                 else "RUN_A_TRANSFER", text)
                self.assertEqual(meta.get("run_id"), run_id)
            records = [json.loads(line) for line in
                       self.log.read_text(encoding="utf-8").splitlines()]
            self.assertTrue(any(row.get("run_id") == run_a and
                                row.get("backend") == "direct_api" for row in records))
            self.assertTrue(any(row.get("run_id") == run_b and
                                row.get("backend") == "codebuddy_cli" for row in records))
        finally:
            for run_id in (run_a, run_b):
                folder = paths.run_folder(run_id)
                if folder:
                    shutil.rmtree(folder, ignore_errors=True)



    def test_stop_a_does_not_stop_b_and_resume_a(self):
        from uat_services import paths
        a = self._create(backend="direct_api", model="deepseek-v4.1-flash",
                         prompt="H0", language="en", fixture="run_a_transfer.json")
        deadline = time.time() + 60
        while time.time() < deadline and paths.run_folder(a) is None:
            time.sleep(0.2)
        b = self._create(backend="codebuddy_cli", model="deepseek-v4.1-flash",
                         prompt="H0", language="zh", fixture="run_b_account.json")
        started_a = self.barrier_dir / f"{a}.started.json"
        started_b = self.barrier_dir / f"{b}.started.json"
        while time.time() < deadline and not (started_a.is_file() and started_b.is_file()):
            time.sleep(0.2)
        self.assertTrue(started_a.is_file() and started_b.is_file())
        stop = self.client.post(f"/api/tasks/{a}/stop",
                                headers={"X-UAT-Client": "harness-smoke"})
        self.assertEqual(stop.status_code, 200, stop.text)
        self.assertIn(stop.json().get("status"), ("stopping", "paused"))
        (self.barrier_dir / f"{a}.release").write_text("release", encoding="utf-8")
        deadline = time.time() + 180
        a_status = ""
        while time.time() < deadline:
            a_status = self.client.get(
                f"/api/tasks/{a}", headers={"X-UAT-Client": "harness-smoke"}).json().get("status")
            if a_status in ("paused", "failed", "completed"):
                break
            time.sleep(1)
        self.assertEqual(a_status, "paused")
        b_status = self.client.get(
            f"/api/tasks/{b}", headers={"X-UAT-Client": "harness-smoke"}).json().get("status")
        self.assertEqual(b_status, "running")
        (self.barrier_dir / f"{b}.release").write_text("release", encoding="utf-8")
        deadline = time.time() + 180
        while time.time() < deadline:
            b_status = self.client.get(
                f"/api/tasks/{b}", headers={"X-UAT-Client": "harness-smoke"}).json().get("status")
            if b_status in ("completed", "failed"):
                break
            time.sleep(1)
        self.assertEqual(b_status, "completed")
        resume = self.client.post(f"/api/tasks/{a}/resume",
                                  headers={"X-UAT-Client": "harness-smoke"})
        self.assertEqual(resume.status_code, 200, resume.text)
        # Resume may queue or launch depending on remaining B slot timing.
        deadline = time.time() + 180
        a_status = ""
        while time.time() < deadline:
            a_status = self.client.get(
                f"/api/tasks/{a}", headers={"X-UAT-Client": "harness-smoke"}).json().get("status")
            if a_status in ("completed", "failed"):
                break
            time.sleep(1)
        self.assertEqual(a_status, "completed")
        try:
            for run_id, sentinel in ((a, "RUN_A_TRANSFER"), (b, "RUN_B_ACCOUNT")):
                folder = paths.run_folder(run_id)
                self.assertIsNotNone(folder)
                text = "\n".join(str(cell.value or "") for row in
                                 load_workbook(folder / "UAT_Final.xlsx")["UAT Test Cases"].iter_rows()
                                 for cell in row)
                self.assertIn(sentinel, text)
        finally:
            for run_id in (a, b):
                folder = paths.run_folder(run_id)
                if folder:
                    shutil.rmtree(folder, ignore_errors=True)

    def test_two_direct_workers_overlap(self):
        from uat_services import paths
        a = self._create(backend="direct_api", model="deepseek-v4.1-flash",
                         prompt="H0", language="en", fixture="run_a_transfer.json")
        deadline = time.time() + 60
        while time.time() < deadline and paths.run_folder(a) is None:
            time.sleep(0.2)
        c = self._create(backend="direct_api", model="deepseek-v4.1-flash",
                         prompt="H2", language="zh", fixture="run_c_loan.json")
        started_a = self.barrier_dir / f"{a}.started.json"
        started_c = self.barrier_dir / f"{c}.started.json"
        while time.time() < deadline and not (started_a.is_file() and started_c.is_file()):
            time.sleep(0.2)
        self.assertTrue(started_a.is_file() and started_c.is_file())
        a_info = json.loads(started_a.read_text(encoding="utf-8"))
        c_info = json.loads(started_c.read_text(encoding="utf-8"))
        self.assertNotEqual(a_info["pid"], c_info["pid"])
        self.assertEqual(
            [self.client.get(f"/api/tasks/{run}",
                             headers={"X-UAT-Client": "harness-smoke"}).json().get("status")
             for run in (a, c)],
            ["running", "running"])
        print("DIRECT_A_MODEL_PID", a_info["pid"])
        print("DIRECT_C_MODEL_PID", c_info["pid"])
        (self.barrier_dir / f"{a}.release").write_text("release", encoding="utf-8")
        (self.barrier_dir / f"{c}.release").write_text("release", encoding="utf-8")
        deadline = time.time() + 180
        tasks = {}
        while time.time() < deadline:
            tasks = {run: self.client.get(
                f"/api/tasks/{run}", headers={"X-UAT-Client": "harness-smoke"}).json()
                for run in (a, c)}
            if all(task.get("status") in ("completed", "failed")
                   for task in tasks.values()):
                break
            time.sleep(1)
        self.assertEqual({task.get("status") for task in tasks.values()}, {"completed"})
        try:
            for run_id, sentinel in ((a, "RUN_A_TRANSFER"), (c, "RUN_C_LOAN")):
                folder = paths.run_folder(run_id)
                self.assertIsNotNone(folder)
                self.assertTrue((folder / "UAT_Final.xlsx").is_file())
                text = "\n".join(str(cell.value or "") for row in
                                 load_workbook(folder / "UAT_Final.xlsx")["UAT Test Cases"].iter_rows()
                                 for cell in row)
                self.assertIn(sentinel, text)
        finally:
            for run_id in (a, c):
                folder = paths.run_folder(run_id)
                if folder:
                    shutil.rmtree(folder, ignore_errors=True)

    def test_three_run_queue_and_direct_direct_overlap(self):
        from uat_services import paths
        a = self._create(backend="direct_api", model="deepseek-v4.1-flash",
                         prompt="H0", language="en", fixture="run_a_transfer.json")
        deadline = time.time() + 60
        while time.time() < deadline and paths.run_folder(a) is None:
            time.sleep(0.2)
        b = self._create(backend="codebuddy_cli", model="deepseek-v4.1-flash",
                         prompt="H0", language="zh", fixture="run_b_account.json")
        started_a = self.barrier_dir / f"{a}.started.json"
        started_b = self.barrier_dir / f"{b}.started.json"
        while time.time() < deadline and not (started_a.is_file() and started_b.is_file()):
            time.sleep(0.2)
        self.assertTrue(started_a.is_file() and started_b.is_file())
        c = self._create(backend="direct_api", model="deepseek-v4.1-flash",
                         prompt="H2", language="zh", fixture="run_c_loan.json")
        c_task = self.client.get(f"/api/tasks/{c}",
                                 headers={"X-UAT-Client": "harness-smoke"}).json()
        a_task = self.client.get(f"/api/tasks/{a}",
                                 headers={"X-UAT-Client": "harness-smoke"}).json()
        b_task = self.client.get(f"/api/tasks/{b}",
                                 headers={"X-UAT-Client": "harness-smoke"}).json()
        self.assertIn(c_task.get("status"), ("queued", "running", "waiting"), c_task)
        if c_task.get("status") == "queued":
            self.assertFalse((self.barrier_dir / f"{c}.started.json").exists())
        (self.barrier_dir / f"{b}.release").write_text("release", encoding="utf-8")
        started_c = self.barrier_dir / f"{c}.started.json"
        deadline = time.time() + 120
        while time.time() < deadline and not started_c.is_file():
            time.sleep(0.2)
        self.assertTrue(started_c.is_file(), "C did not start after B released")
        a_info = json.loads(started_a.read_text(encoding="utf-8"))
        c_info = json.loads(started_c.read_text(encoding="utf-8"))
        self.assertNotEqual(a_info["pid"], c_info["pid"])
        statuses_at_c_start = [
            self.client.get(f"/api/tasks/{run}",
                            headers={"X-UAT-Client": "harness-smoke"}).json().get("status")
            for run in (a, c)]
        # Dynamic queue: either A is still running (A+C overlap) or A already
        # completed and C runs with B.  Both are legal production outcomes.
        self.assertIn("running", statuses_at_c_start)
        print("HARNESS_A_MODEL_PID", a_info["pid"])
        print("HARNESS_B_MODEL_PID", json.loads(started_b.read_text(encoding="utf-8"))["pid"])
        print("HARNESS_C_MODEL_PID", c_info["pid"])
        print("HARNESS_A_C_STATUS_AT_C_START", statuses_at_c_start)
        (self.barrier_dir / f"{a}.release").write_text("release", encoding="utf-8")
        (self.barrier_dir / f"{c}.release").write_text("release", encoding="utf-8")
        deadline = time.time() + 180
        tasks = {}
        while time.time() < deadline:
            tasks = {run: self.client.get(
                f"/api/tasks/{run}", headers={"X-UAT-Client": "harness-smoke"}).json()
                for run in (a, b, c)}
            if all(task.get("status") in ("completed", "failed")
                   for task in tasks.values()):
                break
            time.sleep(1)
        self.assertEqual({task.get("status") for task in tasks.values()}, {"completed"})
        pids = [a_info["pid"], c_info["pid"],
                (a_task.get("job") or {}).get("pid"),
                (b_task.get("job") or {}).get("pid"),
                (c_task.get("job") or {}).get("pid")]
        exit_deadline = time.time() + 30
        while time.time() < exit_deadline and any(self._pid_alive(pid) for pid in pids):
            time.sleep(0.5)
        for pid in pids:
            self.assertFalse(self._pid_alive(pid), f"process still alive: {pid}")
        try:
            for run_id, sentinel in ((a, "RUN_A_TRANSFER"),
                                     (b, "RUN_B_ACCOUNT"),
                                     (c, "RUN_C_LOAN")):
                folder = paths.run_folder(run_id)
                self.assertIsNotNone(folder)
                self.assertTrue((folder / "UAT_Final.xlsx").is_file())
                text = "\n".join(str(cell.value or "") for row in
                                 load_workbook(folder / "UAT_Final.xlsx")["UAT Test Cases"].iter_rows()
                                 for cell in row)
                self.assertIn(sentinel, text)
                for other in ("RUN_A_TRANSFER", "RUN_B_ACCOUNT", "RUN_C_LOAN"):
                    if other != sentinel:
                        self.assertNotIn(other, text)
            records = [json.loads(line) for line in
                       self.log.read_text(encoding="utf-8").splitlines()]
            self.assertTrue(any(row.get("run_id") == a and
                                row.get("backend") == "direct_api" for row in records))
            self.assertTrue(any(row.get("run_id") == b and
                                row.get("backend") == "codebuddy_cli" for row in records))
            self.assertTrue(any(row.get("run_id") == c and
                                row.get("backend") == "direct_api" for row in records))
        finally:
            for run_id in (a, b, c):
                folder = paths.run_folder(run_id)
                if folder:
                    shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
