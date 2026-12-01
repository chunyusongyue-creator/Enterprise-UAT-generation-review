"""V2 Run isolation, dual concurrency, queue and global-stop tests (A-I).

Uses temporary directories and a fake pipeline worker.  It never calls a model,
never starts ai_main.py and never touches real history data.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_ROOT = ROOT / ".v2_test_tmp" / uuid.uuid4().hex

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import uat_services.paths as paths  # noqa: E402
import uat_services.control as control  # noqa: E402
import uat_services.scheduler as scheduler  # noqa: E402
import uat_services.task_context as task_context  # noqa: E402
import uat_services.task_manager as task_manager  # noqa: E402
import uat_services.case_store as case_store  # noqa: E402

ORIGINAL = {
    "OUTPUT_DIR": paths.OUTPUT_DIR,
    "RUNS_DIR": paths.RUNS_DIR,
    "TASK_CONTEXT_DIR": paths.TASK_CONTEXT_DIR,
    "PIPELINE_JOBS_DIR": paths.PIPELINE_JOBS_DIR,
    "UPLOAD_DIR": paths.UPLOAD_DIR,
    "PREFLIGHT_DIR": paths.PREFLIGHT_DIR,
    "PREFLIGHT_RECORD_DIR": paths.PREFLIGHT_RECORD_DIR,
    "CLARIFICATION_DIR": paths.CLARIFICATION_DIR,
    "DATA_DIR": paths.DATA_DIR,
}
CASE_HEADERS = {
    "tests_v2": True,
}


def _sha(path: Path) -> str:
    if not path.is_file():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_run(run_id: str, *, demo: bool = False, with_final: bool = True) -> Path:
    folder = paths.RUNS_DIR / run_id
    folder.mkdir(parents=True, exist_ok=True)
    manifest = {
        "run_id": run_id, "model": "deepseek-v4.1-flash",
        "generator_prompt_version": "H2", "llm_backend": "direct_api",
        "demo_mode": demo, "input_file_name": "req_%s.docx" % run_id,
    }
    (folder / "experiment_config.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    rows = [{
        "Test Case ID": "AI-TC-001", "Requirement ID": "REQ-001",
        "Scenario": "scenario " + run_id, "Preconditions": "",
        "Test Data": "", "Steps": "step", "Expected Result": "expected",
        "Test Type": "positive", "Priority": "P1", "Review Status": "待审核",
    }]
    if with_final:
        (folder / "UAT_Final.xlsx").write_bytes(case_store.workbook_bytes(rows))
        (folder / "UAT_Initial.xlsx").write_bytes(case_store.workbook_bytes(rows))
        # Original per-case audit evidence used by the current-workspace layer.
        (folder / "bank_v1").mkdir(exist_ok=True)
        (folder / "bank_v1" / "final_validation.json").write_text(json.dumps({
            "counts": {"PASS": 1, "FAIL": 0, "NEEDS_EVIDENCE": 0},
            "case_results": [{"case_id": "AI-TC-001", "status": "PASS"}],
        }, ensure_ascii=False), encoding="utf-8")
    return folder


def _make_context(run_id: str, *, model: str = "deepseek-v4.1-flash",
                  backend: str = "direct_api", language: str = "zh") -> None:
    folder = paths.RUNS_DIR / run_id
    input_file = paths.UPLOAD_DIR / ("req_%s.docx" % run_id)
    input_file.parent.mkdir(parents=True, exist_ok=True)
    input_file.write_bytes(b"fake requirement")
    task_context.save_task_context(
        run_id, input_path=str(input_file), input_name=input_file.name,
        input_sha256="a" * 64, stage=task_context.STAGE_CLARIFICATION_APPROVED,
        preflight_confirmed=True,
        run_config={"backend": backend, "model": model, "prompt_version": "H2",
                    "bank_v1": backend == "direct_api", "react": False,
                    "issue_agent": False, "language": language})


def _job_dir(job_id: str) -> Path:
    return paths.PIPELINE_JOBS_DIR / job_id




def _fake_job(run_id: str, log_lines: list[str], *, status: str = "completed") -> str:
    job_id = uuid.uuid4().hex
    job_dir = paths.ensure_dir(_job_dir(job_id))
    log_file = job_dir / "pipeline.log"
    log_file.write_text("\n".join(log_lines) + "\n", encoding="utf-8")
    (job_dir / "config.json").write_text(json.dumps({
        "job_id": job_id, "run_id": run_id, "input_name": "req.docx",
        "log_path": str(log_file)}), encoding="utf-8")
    (job_dir / "status.json").write_text(json.dumps({
        "job_id": job_id, "status": status, "pid": os.getpid(),
        "return_code": 0}), encoding="utf-8")
    return job_id

class FakeHarness:
    def __init__(self):
        self.launches: list[dict] = []
        self.processes: list[subprocess.Popen] = []

    def launcher(self, **kwargs):
        job_id = uuid.uuid4().hex
        job_dir = paths.ensure_dir(_job_dir(job_id))
        config = {
            "job_id": job_id, "run_id": kwargs["run_id"],
            "input_name": kwargs["input_name"], "log_path": str(job_dir / "pipeline.log"),
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "request_gate": kwargs.get("request_gate"),
            "extra_env": kwargs.get("extra_env"),
            "ui_language": kwargs.get("ui_language"),
            "model": kwargs.get("model"),
        }
        (job_dir / "config.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
        (job_dir / "status.json").write_text(json.dumps({
            "job_id": job_id, "status": "starting",
            "started_at": config["started_at"]}), encoding="utf-8")
        run_dir = paths.RUNS_DIR / kwargs["run_id"]
        worker = ROOT / "tests_v2" / "fake_pipeline_worker.py"
        process = subprocess.Popen(
            [sys.executable, "-B", str(worker), "--job-dir", str(job_dir),
             "--run-dir", str(run_dir), "--run-id", kwargs["run_id"],
             "--seconds", "20"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL, close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.processes.append(process)
        self.launches.append({"kwargs": kwargs, "job_id": job_id, "pid": process.pid})
        # Mark running immediately for deterministic queue tests.
        (job_dir / "status.json").write_text(json.dumps({
            "job_id": job_id, "status": "running", "pid": process.pid,
            "started_at": config["started_at"]}), encoding="utf-8")
        return {"job_id": job_id, "run_id": kwargs["run_id"],
                "log_file": str(job_dir / "pipeline.log"), "status": "running"}

    def stopper(self, run_id):
        context = task_context.load_task_context(run_id)
        job_id = str(context.get("job_id") or "")
        job = task_manager.job_status(job_id) if job_id else None
        pid = int((job or {}).get("pid") or 0)
        if pid:
            try:
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                               capture_output=True, timeout=10, check=False)
            except (OSError, subprocess.SubprocessError):
                pass
        if job_id:
            status_file = _job_dir(job_id) / "status.json"
            try:
                data = json.loads(status_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {"job_id": job_id}
            data.update({"status": "failed", "stopped": True})
            status_file.write_text(json.dumps(data), encoding="utf-8")
        return {"stopped": True, "pid": pid}

    def cleanup(self):
        for process in self.processes:
            try:
                if process.poll() is None:
                    process.terminate()
            except (OSError, subprocess.SubprocessError):
                pass
        for process in self.processes:
            try:
                process.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    process.kill()
                except OSError:
                    pass


class V2IsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        TEST_ROOT.mkdir(parents=True, exist_ok=True)
        cls.temp = TEST_ROOT
        for name in ("runs", "output", "task_context", "pipeline_jobs", "uploads",
                     "preflight_jobs", "preflight_records", "clarifications", "data"):
            (cls.temp / name).mkdir(parents=True, exist_ok=True)
        paths.DATA_DIR = cls.temp / "data"
        paths.OUTPUT_DIR = cls.temp / "output"
        paths.RUNS_DIR = cls.temp / "runs"
        paths.TASK_CONTEXT_DIR = cls.temp / "task_context"
        paths.PIPELINE_JOBS_DIR = cls.temp / "pipeline_jobs"
        paths.UPLOAD_DIR = cls.temp / "uploads"
        paths.PREFLIGHT_DIR = cls.temp / "preflight_jobs"
        paths.PREFLIGHT_RECORD_DIR = cls.temp / "preflight_records"
        paths.CLARIFICATION_DIR = cls.temp / "clarifications"
        paths.ensure_runtime_dirs()
        # Session store path is derived at import time.
        import api.session as api_session
        api_session._DIR = paths.OUTPUT_DIR / "_web_sessions"
        import api.main as api_main
        api_main._TIMING_FILE = paths.OUTPUT_DIR / "_web_api_timing.jsonl"
        cls.harness = FakeHarness()
        cls.original_launcher = scheduler.LAUNCHER
        cls.original_stopper = scheduler.STOPPER
        scheduler.LAUNCHER = cls.harness.launcher
        scheduler.STOPPER = cls.harness.stopper

    @classmethod
    def tearDownClass(cls):
        scheduler.LAUNCHER = cls.original_launcher
        scheduler.STOPPER = cls.original_stopper
        scheduler.stop_worker()
        cls.harness.cleanup()
        for key, value in ORIGINAL.items():
            setattr(paths, key, value)
        time.sleep(0.2)
        shutil.rmtree(cls.temp, ignore_errors=True)

    def setUp(self):
        control.allow()
        control.set_limits(concurrency_limit=2, codebuddy_limit=1,
                           task_time_limit_minutes=0)
        # Remove scheduler state between tests without touching runs.
        try:
            (paths.OUTPUT_DIR / "_web_scheduler.json").unlink()
        except OSError:
            pass

    def tearDown(self):
        try:
            scheduler.stop_all("test teardown")
        except Exception:  # noqa: BLE001
            pass
        self.harness.cleanup()

    # ------------------------------------------------------------ A/B/C
    def test_A_run_b_editable_while_a_runs(self):
        from fastapi.testclient import TestClient
        from api.main import create_app
        a, b = "runA" + uuid.uuid4().hex[:8], "runB" + uuid.uuid4().hex[:8]
        _make_run(a)
        _make_run(b)
        _make_context(a)
        _make_context(b)
        # Mark A as a real running job (current test process is alive).
        job_id = uuid.uuid4().hex
        job_dir = paths.ensure_dir(_job_dir(job_id))
        (job_dir / "config.json").write_text(json.dumps({
            "job_id": job_id, "run_id": a, "input_name": "req.docx",
            "log_path": str(job_dir / "pipeline.log")}), encoding="utf-8")
        (job_dir / "status.json").write_text(json.dumps({
            "job_id": job_id, "status": "running", "pid": os.getpid()}), encoding="utf-8")
        (job_dir / "pipeline.log").write_text("running\n", encoding="utf-8")
        task_context.update_stage(a, task_context.STAGE_RUNNING, job_id=job_id)
        client = TestClient(create_app())
        headers = {"X-UAT-Client": "test-a"}
        # Targeting the running Run A and writing must be refused by the Run guard.
        switch_a = client.post("/api/workspaces/switch",
                               json={"run_id": a, "mode": "edit"}, headers=headers)
        self.assertEqual(switch_a.status_code, 200, switch_a.text)
        r = client.patch("/api/runs/%s/cases/AI-TC-001" % a,
                         json={"scenario": "edited A"}, headers=headers)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["error"]["code"], "TASK_RUNNING")
        switch = client.post("/api/workspaces/switch",
                             json={"run_id": b, "mode": "edit"}, headers=headers)
        self.assertEqual(switch.status_code, 200, switch.text)
        b_before = _sha(paths.RUNS_DIR / b / "UAT_Final.xlsx")
        a_before = _sha(paths.RUNS_DIR / a / "UAT_Final.xlsx")
        # B is editable.
        r = client.patch("/api/runs/%s/cases/AI-TC-001" % b,
                         json={"scenario": "edited B"}, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        # C: B's edit did not modify A (or B's Final baseline).
        self.assertEqual(a_before, _sha(paths.RUNS_DIR / a / "UAT_Final.xlsx"))
        self.assertEqual(b_before, _sha(paths.RUNS_DIR / b / "UAT_Final.xlsx"))
        workspace = json.loads((paths.RUNS_DIR / b / "uat_chat" / "case_workspace.json")
                               .read_text(encoding="utf-8"))
        self.assertEqual(workspace["rows"][0]["Scenario"], "edited B")

    # ------------------------------------------------------------ D/E/F/H/I
    def test_D_E_F_H_I_concurrency_queue_isolation(self):
        run_ids = ["conc%d%s" % (index, uuid.uuid4().hex[:6]) for index in range(3)]
        for run_id in run_ids:
            _make_run(run_id, with_final=False)
            _make_context(run_id)
        first = scheduler.enqueue(run_ids[0])
        second = scheduler.enqueue(run_ids[1])
        third = scheduler.enqueue(run_ids[2])
        self.assertEqual(first["state"], "launched", first)
        self.assertEqual(second["state"], "launched", second)
        self.assertEqual(third["state"], "queued", third)
        # I: duplicate start is refused.
        with self.assertRaises(scheduler.SchedulerError):
            scheduler.enqueue(run_ids[0])
        snap = scheduler.snapshot()
        self.assertEqual(snap["running_count"], 2)
        self.assertEqual(snap["queued_count"], 1)
        # D: the two launched tasks really have two different worker processes.
        running_jobs = {entry["job_id"] for entry in snap["running"]}
        self.assertEqual(len(running_jobs), 2)
        # H: each run has its own log/checkpoint/model/language environment.
        launches = {item["kwargs"]["run_id"]: item for item in self.harness.launches}
        self.assertEqual(launches[run_ids[0]]["kwargs"]["model"], "deepseek-v4.1-flash")
        for run_id in run_ids[:2]:
            log_file = Path(_job_dir(launches[run_id]["job_id"]) / "pipeline.log")
            self.assertTrue(log_file.is_file())
            self.assertIn(run_id, log_file.read_text(encoding="utf-8"))
            checkpoint = paths.RUNS_DIR / run_id / "fake_checkpoint.json"
            self.assertTrue(checkpoint.is_file())
            self.assertEqual(json.loads(checkpoint.read_text(encoding="utf-8"))["run_id"], run_id)
        # F: stopping one task leaves the other running.
        scheduler.stop(run_ids[0])
        snap = scheduler.snapshot()
        remaining = {entry["run_id"] for entry in snap["running"]}
        self.assertNotIn(run_ids[0], remaining)
        # E: the queued third task starts once a slot is free.
        self.assertIn(run_ids[2], remaining)
        self.assertEqual(snap["running_count"], 2)
        # stop the rest
        for run_id in run_ids[1:]:
            try:
                scheduler.stop(run_id)
            except scheduler.SchedulerError:
                pass

    def test_G_global_stop_blocks_new_requests(self):
        run_id = "stopA" + uuid.uuid4().hex[:6]
        _make_run(run_id, with_final=False)
        _make_context(run_id)
        scheduler.enqueue(run_id)
        result = scheduler.stop_all("test stop")
        self.assertTrue(result["blocked"])
        self.assertTrue(control.load()["models_blocked"])
        self.assertFalse(scheduler.snapshot()["running_count"])
        new_run = "stopB" + uuid.uuid4().hex[:6]
        _make_run(new_run, with_final=False)
        _make_context(new_run)
        with self.assertRaises(control.ModelBlockedError):
            scheduler.enqueue(new_run)
        # A gate check must reject before a model call.
        os.environ["UAT_REQUEST_GATE"] = "1"
        os.environ["UAT_MODEL_ADMISSION_FILE"] = str(control.control_path())
        from src.llm.request_gate import ModelRequestsBlocked, ensure_request_allowed
        with self.assertRaises(ModelRequestsBlocked):
            ensure_request_allowed()
        scheduler.allow_models()
        control.set_limits(concurrency_limit=2)
        enqueued = scheduler.enqueue(new_run)
        self.assertIn(enqueued["state"], ("launched", "queued"))
        try:
            scheduler.stop(new_run)
        except scheduler.SchedulerError:
            pass



    # ------------------------------------------------------------ J: CodeBuddy limit
    def test_J_codebuddy_limit_and_direct_api_combination(self):
        cb1, cb2, api1 = ("cb1" + uuid.uuid4().hex[:6], "cb2" + uuid.uuid4().hex[:6],
                          "api1" + uuid.uuid4().hex[:6])
        for run_id, backend, model in ((cb1, "codebuddy_cli", "glm-5.3"),
                                       (cb2, "codebuddy_cli", "glm-5.3"),
                                       (api1, "direct_api", "deepseek-v4.1-flash")):
            _make_run(run_id, with_final=False)
            _make_context(run_id, backend=backend, model=model,
                          language="en" if backend == "direct_api" else "zh")
        first = scheduler.enqueue(cb1)
        second = scheduler.enqueue(cb2)
        third = scheduler.enqueue(api1)
        self.assertEqual(first["state"], "launched")
        # CLI isolation is not guaranteed: only one CodeBuddy task runs.
        self.assertEqual(second["state"], "queued")
        # Direct API fills the second slot.
        self.assertEqual(third["state"], "launched")
        by_run = {item["kwargs"]["run_id"]: item["kwargs"] for item in self.harness.launches}
        self.assertEqual(by_run[cb1]["backend"], "codebuddy_cli")
        self.assertEqual(by_run[api1]["backend"], "direct_api")
        self.assertEqual(by_run[api1]["ui_language"], "en")
        self.assertEqual(by_run[cb1]["ui_language"], "zh")
        for run_id in (cb1, cb2, api1):
            try:
                scheduler.stop(run_id)
            except scheduler.SchedulerError:
                pass

    # ------------------------------------------------------------ human AC write
    def test_K_human_review_write_schema(self):
        import uat_services.human_review as human_review
        run_id = "human" + uuid.uuid4().hex[:6]
        folder = _make_run(run_id)
        (folder / "bank_v1").mkdir(exist_ok=True)
        (folder / "Requirements_Base.json").write_text(json.dumps({
            "requirements": [{"requirement_id": "REQ-001", "title": "t",
                              "description": "d", "acceptance_criteria": ["AC text"]}]
        }, ensure_ascii=False), encoding="utf-8")
        candidate = {"source_path": "requirements[0].acceptance_criteria[0]",
                     "label": "AC1", "text": "AC text",
                     "original_list_marker": "原文第1条"}
        original = human_review.build_audit

        def fake_audit(_run_id):
            return {"case_results": [{
                "case_id": "AI-TC-001", "requirement_id": "REQ-001",
                "candidate_acceptance_criteria": [candidate]}]}
        human_review.build_audit = fake_audit
        try:
            listed = human_review.candidates(run_id)
            self.assertTrue(listed["available"])
            self.assertEqual(len(listed["cases"][0]["candidates"]), 1)
            item = human_review.write_human_decision(
                run_id=run_id, case_id="AI-TC-001", requirement_id="REQ-001",
                candidate=candidate, decision="CONFIRMED", note="checked")
            self.assertEqual(item["decision"], "CONFIRMED")
            record = json.loads((folder / "bank_v1" / "human_evidence_review.json")
                                .read_text(encoding="utf-8"))
            self.assertEqual(record["schema_version"], "BANK_V1_HUMAN_EVIDENCE_REVIEW_V1")
            self.assertEqual(record["run_id"], run_id)
            self.assertEqual(record["decisions"][0]["decision"], "CONFIRMED")
            self.assertEqual(record["events"][0]["event"], "HUMAN_AC_DECISION")
            self.assertEqual(record["decisions"][0]["ac_text_sha256"],
                             __import__("hashlib").sha256(b"AC text").hexdigest())
        finally:
            human_review.build_audit = original

    # ------------------------------------------------------------ N: one writer per Run
    def test_N_single_writer_per_run(self):
        from fastapi.testclient import TestClient
        from api.main import create_app
        from uat_services import run_lock
        run_id = "lock" + uuid.uuid4().hex[:6]
        _make_run(run_id)
        _make_context(run_id)
        client = TestClient(create_app())
        headers = {"X-UAT-Client": "test-lock"}
        client.post("/api/workspaces/switch",
                    json={"run_id": run_id, "mode": "edit"}, headers=headers)
        with run_lock.run_lock(run_id, purpose="test"):
            r = client.patch("/api/runs/%s/cases/AI-TC-001" % run_id,
                             json={"scenario": "blocked"}, headers=headers)
            self.assertEqual(r.status_code, 409, r.text)
            self.assertEqual(r.json()["error"]["code"], "RUN_WRITE_BUSY")
        r = client.patch("/api/runs/%s/cases/AI-TC-001" % run_id,
                         json={"scenario": "after lock"}, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)

    # ------------------------------------------------------------ O: original cell parsing
    def test_O_original_case_cell_parsing(self):
        from fastapi.testclient import TestClient
        from api.main import create_app
        run_id = "cell" + uuid.uuid4().hex[:6]
        _make_run(run_id)
        _make_context(run_id)
        client = TestClient(create_app())
        headers = {"X-UAT-Client": "test-cell"}
        client.post("/api/workspaces/switch",
                    json={"run_id": run_id, "mode": "edit"}, headers=headers)
        r = client.patch("/api/runs/%s/cases/AI-TC-001" % run_id, json={
            "preconditions": "user logged in\naccount active",
            "test_data": '{"amount": 100}',
            "test_steps": "open page\nsubmit form",
        }, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        workspace = json.loads((paths.RUNS_DIR / run_id / "uat_chat" / "case_workspace.json")
                               .read_text(encoding="utf-8"))
        row = workspace["rows"][0]
        self.assertEqual(row["Preconditions"], "user logged in\naccount active")
        self.assertEqual(row["Steps"], "open page\nsubmit form")
        self.assertIn('"amount"', row["Test Data"])

    # ------------------------------------------------------------ P: execution logs
    def test_P_execution_log_persistence_and_incremental_read(self):
        from uat_services import execution_logs, run_index, task_manager
        run_id = "logs" + uuid.uuid4().hex[:6]
        folder = _make_run(run_id)
        job_id = _fake_job(run_id, ["line one", "line two", "line three"])
        result = execution_logs.persist_run_log(run_id)
        self.assertTrue(result["persisted"], result)
        target = folder / "logs" / "execution.log"
        self.assertTrue(target.is_file())
        data = run_index.run_log(run_id, max_lines=10)
        self.assertEqual(data["source"], "run_execution_log")
        self.assertIn("line three", "\n".join(data["lines"]))
        self.assertEqual(data["total_bytes"], target.stat().st_size)
        job = task_manager.job_status(job_id)
        first = task_manager.read_log_bytes(job["log_file"], tail_bytes=1024)
        self.assertEqual(len(first["lines"]), 3)
        second = task_manager.read_log_bytes(job["log_file"],
                                             after_bytes=first["next_offset"])
        self.assertEqual(second["lines"], [])

    # ------------------------------------------------------------ Q: display-only rename
    def test_Q_display_name_does_not_change_run_identity(self):
        from fastapi.testclient import TestClient
        from api.main import create_app
        run_id = "name" + uuid.uuid4().hex[:6]
        folder = _make_run(run_id)
        manifest_before = (folder / "experiment_config.json").read_bytes()
        client = TestClient(create_app())
        headers = {"X-UAT-Client": "test-name"}
        r = client.post(f"/api/runs/{run_id}/rename",
                        json={"new_name": "User Facing Label 004"}, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["run_id"], run_id)
        self.assertEqual(body["display_name"], "User Facing Label 004")
        self.assertFalse(body["physical_move"])
        self.assertTrue(folder.is_dir())
        self.assertEqual((folder / "experiment_config.json").read_bytes(), manifest_before)
        self.assertEqual(_sha(folder / "UAT_Final.xlsx"),
                         _sha(paths.RUNS_DIR / folder.name / "UAT_Final.xlsx"))
        detail = client.get(f"/api/runs/{run_id}", headers=headers).json()
        self.assertEqual(detail["run_id"], run_id)
        self.assertEqual(detail["display_name"], "User Facing Label 004")
        self.assertEqual(detail["folder_name"], folder.name)
        found = client.get("/api/runs?search=User%20Facing%20Label", headers=headers).json()
        self.assertTrue(any(item["run_id"] == run_id for item in found["items"]))
        found_id = client.get(f"/api/runs?search={run_id}", headers=headers).json()
        self.assertTrue(any(item["run_id"] == run_id for item in found_id["items"]))

    # ------------------------------------------------------------ S: human provenance/audit
    def test_S_human_added_provenance_and_audit_separation(self):
        from fastapi.testclient import TestClient
        from api.main import create_app
        run_id = "human" + uuid.uuid4().hex[:6]
        folder = _make_run(run_id)
        original_sha = _sha(folder / "UAT_Final.xlsx")
        client = TestClient(create_app())
        headers = {"X-UAT-Client": "test-human"}
        switch = client.post("/api/workspaces/switch",
                             json={"run_id": run_id, "mode": "edit"}, headers=headers)
        self.assertEqual(switch.status_code, 200, switch.text)
        added = client.post(f"/api/runs/{run_id}/cases", headers=headers, json={
            "requirement_id": "REQ-001", "scenario": "human scenario",
            "preconditions": ["p"], "test_data": "", "test_steps": ["1. do"],
            "expected_result": "ok", "test_type": "positive", "priority": "P2",
            "review_status": "待审核"})
        self.assertEqual(added.status_code, 201, added.text)
        case_id = added.json()["case_id"]
        item = client.get(f"/api/runs/{run_id}/cases/{case_id}", headers=headers).json()
        self.assertEqual(item["original_origin"], "Human Added")
        self.assertEqual(item["ai_review_status"], "Unreviewed")
        self.assertFalse(item["ai_edit_allowed"])
        blocked = client.post(f"/api/runs/{run_id}/cases/{case_id}/regenerate",
                              json={"instruction": "rewrite"}, headers=headers)
        self.assertEqual(blocked.status_code, 409, blocked.text)
        self.assertEqual(blocked.json()["error"]["code"], "HUMAN_ADDED_AI_PROHIBITED")
        confirmed = client.patch(f"/api/runs/{run_id}/cases/{case_id}", headers=headers,
                                 json={"review_status": "已确认"})
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertFalse(confirmed.json()["content_changed"])
        item = client.get(f"/api/runs/{run_id}/cases/{case_id}", headers=headers).json()
        self.assertNotIn("Human Modified", item["provenance"])
        self.assertEqual(item["human_review_status"], "已确认")
        self.assertEqual(item["ai_review_status"], "Unreviewed")
        edited = client.patch(f"/api/runs/{run_id}/cases/{case_id}", headers=headers,
                              json={"scenario": "human scenario changed"})
        self.assertTrue(edited.json()["content_changed"])
        item = client.get(f"/api/runs/{run_id}/cases/{case_id}", headers=headers).json()
        self.assertIn("Human Modified", item["provenance"])
        self.assertEqual(item["human_review_status"], "待审核")
        self.assertEqual(item["original_origin"], "Human Added")
        revisions = client.get(f"/api/runs/{run_id}/cases/{case_id}/revisions",
                               headers=headers).json()["items"]
        edit_revision = next(rev for rev in revisions if rev["action"] == "edit")
        rolled = client.post(f"/api/runs/{run_id}/cases/{case_id}/rollback"
                             f"?revision_id={edit_revision['id']}", headers=headers)
        self.assertEqual(rolled.status_code, 200, rolled.text)
        item = client.get(f"/api/runs/{run_id}/cases/{case_id}", headers=headers).json()
        self.assertEqual(item["scenario"], "human scenario")
        self.assertIn("Human Modified", item["provenance"])
        deleted = client.delete(f"/api/runs/{run_id}/cases/{case_id}", headers=headers)
        self.assertEqual(deleted.status_code, 200, deleted.text)
        restored = client.post(f"/api/runs/{run_id}/cases/{case_id}/restore", headers=headers)
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertEqual(restored.json()["case_id"], case_id)
        item = client.get(f"/api/runs/{run_id}/cases/{case_id}", headers=headers).json()
        self.assertEqual(item["original_origin"], "Human Added")
        quality = client.get(f"/api/runs/{run_id}/quality/workspace", headers=headers).json()
        self.assertGreaterEqual(quality["case_count"], 2)
        self.assertEqual(quality["ai_review"]["valid_samples"], 1)
        self.assertEqual(quality["ai_review"]["pass_rate"], 100.0)
        self.assertLess(quality["ai_review"]["coverage"], 100.0)
        self.assertEqual(_sha(folder / "UAT_Final.xlsx"), original_sha)

    # ------------------------------------------------------------ R: draft restore identity
    def test_R_discarded_draft_restores_same_id_and_audit(self):
        from src.uat_chat import memory
        from src.uat_chat.local_review import draft_sha256
        run_id = "draft" + uuid.uuid4().hex[:6]
        folder = _make_run(run_id)
        case = {
            "requirement_id": "REQ-001", "scenario": "s", "preconditions": "p",
            "test_data": "d", "test_steps": "1. do", "expected_result": "ok",
            "test_type": "positive", "priority": "P1",
        }
        review = {
            "decision": "LOCAL_REVIEW_PASSED", "python_status": "PYTHON_PASS",
            "draft_sha256": draft_sha256(case), "validator": {},
            "reviewer": {"case_semantics": [{"test_case_id": "AI-TC-001",
                                               "review_status": "CONFORMS"}],
                         "issues": []},
            "model": "deepseek-v4.1-flash", "generator_prompt_version": "H2",
            "run_id": run_id,
        }
        execution_id = memory.record_review_execution(
            folder, review=review, action="edit", target_case_id="AI-TC-001",
            requirement_id="REQ-001")
        review["review_execution_id"] = execution_id
        pending = {"action": "edit", "target_case_id": "AI-TC-001", "case": case,
                   "before": None, "base_target_hash": "", "_local_review": review}
        proposal_id = memory.create_proposal(
            folder, request_id=uuid.uuid4().hex, question="regenerate", pending=pending)
        memory.set_proposal_status(folder, proposal_id, expected="draft", status="discarded")
        count_before = len(memory.list_proposals(folder, limit=100))
        restored = memory.restore_proposal(folder, proposal_id)
        self.assertEqual(restored["id"], proposal_id)
        self.assertEqual(restored["status"], "draft")
        self.assertTrue(restored["_review_trusted"], restored.get("_review_trust_error"))
        execution = memory.get_review_execution(folder, execution_id)
        self.assertEqual(execution["proposal_id"], proposal_id)
        again = memory.restore_proposal(folder, proposal_id)
        self.assertEqual(again["id"], proposal_id)
        self.assertEqual(len(memory.list_proposals(folder, limit=100)), count_before)
        memory.set_proposal_status(folder, proposal_id, expected="draft", status="discarded")
        invalid = memory.restore_proposal(folder, proposal_id)
        self.assertTrue(invalid["_review_trusted"])

    # ------------------------------------------------------------ T: AI validity after human edit
    def test_T_human_edit_invalidates_ai_review_not_original_quality(self):
        from fastapi.testclient import TestClient
        from api.main import create_app
        run_id = "valid" + uuid.uuid4().hex[:6]
        folder = _make_run(run_id)
        original_sha = _sha(folder / "UAT_Final.xlsx")
        client = TestClient(create_app())
        headers = {"X-UAT-Client": "test-valid"}
        client.post("/api/workspaces/switch",
                    json={"run_id": run_id, "mode": "edit"}, headers=headers)
        before = client.get(f"/api/runs/{run_id}/cases/AI-TC-001", headers=headers).json()
        self.assertEqual(before["ai_review_status"], "Verified")
        quality = client.get(f"/api/runs/{run_id}/quality/workspace", headers=headers).json()
        self.assertEqual(quality["ai_review"]["valid_samples"], 1)
        edited = client.patch(f"/api/runs/{run_id}/cases/AI-TC-001", headers=headers,
                              json={"scenario": "human changed scenario"})
        self.assertTrue(edited.json()["content_changed"])
        item = client.get(f"/api/runs/{run_id}/cases/AI-TC-001", headers=headers).json()
        self.assertEqual(item["ai_review_status"], "Not Re-reviewed")
        self.assertIn("Human Modified", item["provenance"])
        self.assertIn("AI Generated", item["provenance"])
        quality = client.get(f"/api/runs/{run_id}/quality/workspace", headers=headers).json()
        self.assertEqual(quality["ai_review"]["valid_samples"], 0)
        self.assertIsNone(quality["ai_review"]["pass_rate"])
        self.assertEqual(quality["ai_review"]["coverage"], 0.0)
        confirmed = client.patch(f"/api/runs/{run_id}/cases/AI-TC-001", headers=headers,
                                  json={"review_status": "已确认"})
        self.assertFalse(confirmed.json()["content_changed"])
        item = client.get(f"/api/runs/{run_id}/cases/AI-TC-001", headers=headers).json()
        self.assertEqual(item["ai_review_status"], "Not Re-reviewed")
        self.assertEqual(item["human_review_status"], "已确认")
        self.assertEqual(_sha(folder / "UAT_Final.xlsx"), original_sha)

    # ------------------------------------------------------------ U: trusted PASS save
    def test_U_trusted_pass_draft_saves_and_updates_provenance(self):
        from src.uat_chat import actions, chat_service, memory
        from src.uat_chat.local_review import draft_sha256
        run_id = "save" + uuid.uuid4().hex[:6]
        folder = _make_run(run_id)
        _, rows = case_store.read_workbook(folder / "UAT_Final.xlsx")
        rows = case_store.ensure_review_fields(rows)
        columns = case_store.review_columns(rows)
        case = {"requirement_id": "REQ-001", "scenario": "AI changed",
                "preconditions": [], "test_data": "{}", "test_steps": ["1. do"],
                "expected_result": "expected", "test_type": "positive", "priority": "P1"}
        review = {"decision": "LOCAL_REVIEW_PASSED", "python_status": "PYTHON_PASS",
                  "draft_sha256": draft_sha256(case), "validator": {},
                  "reviewer": {"case_semantics": [{"test_case_id": "AI-TC-001"}],
                               "issues": []},
                  "model": "deepseek-v4.1-flash", "generator_prompt_version": "H2",
                  "run_id": run_id}
        execution = memory.record_review_execution(
            folder, review=review, action="edit", target_case_id="AI-TC-001",
            requirement_id="REQ-001")
        review["review_execution_id"] = execution
        result = {"action": "edit", "target_case_id": "AI-TC-001", "case": case,
                  "_local_review": review}
        pending = actions.pending_for_persistent_proposal(
            actions.make_pending(result, rows, columns, ["REQ-001"]))
        pid = memory.create_proposal(folder, request_id=uuid.uuid4().hex,
                                     question="edit", pending=pending)
        saved = chat_service.save_proposal(
            run_dir=folder, proposal_id=pid, current_rows=rows, columns=columns,
            ui_language="en")
        self.assertEqual(saved["status"], "saved")
        workspace = memory.load_case_workspace(folder)
        self.assertEqual(workspace[0]["Scenario"], "AI changed")
        from uat_services import case_meta
        item = case_meta.get(run_id, "AI-TC-001")
        self.assertEqual(item["original_origin"], "AI Generated")
        self.assertIn("AI Modified", item["provenance"])
        self.assertEqual(item["ai_review_status"], "Verified")
        self.assertEqual(item["human_review_status"], "待审核")

    # ------------------------------------------------------------ V: delete all cases
    def test_V_empty_workspace_does_not_resurrect_final(self):
        from fastapi.testclient import TestClient
        from api.main import create_app
        run_id = "empty" + uuid.uuid4().hex[:6]
        folder = _make_run(run_id)
        original_sha = _sha(folder / "UAT_Final.xlsx")
        client = TestClient(create_app())
        headers = {"X-UAT-Client": "test-empty"}
        client.post("/api/workspaces/switch",
                    json={"run_id": run_id, "mode": "edit"}, headers=headers)
        deleted = client.delete(f"/api/runs/{run_id}/cases/AI-TC-001", headers=headers)
        self.assertEqual(deleted.status_code, 200, deleted.text)
        listed = client.get(f"/api/runs/{run_id}/cases", headers=headers).json()
        self.assertEqual(listed["total"], 0)
        self.assertEqual(listed["items"], [])
        quality = client.get(f"/api/runs/{run_id}/quality/workspace", headers=headers).json()
        self.assertEqual(quality["case_count"], 0)
        self.assertIsNone(quality["ai_review"]["pass_rate"])
        self.assertIsNone(quality["ai_review"]["coverage"])
        self.assertTrue((folder / "uat_chat" / "case_workspace.json").is_file())
        self.assertEqual(_sha(folder / "UAT_Final.xlsx"), original_sha)
        restored = client.post(f"/api/runs/{run_id}/cases/AI-TC-001/restore", headers=headers)
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertEqual(client.get(f"/api/runs/{run_id}/cases", headers=headers).json()["total"], 1)

    # ------------------------------------------------------------ W: NEED HUMAN save
    def test_W_need_human_requires_explicit_risk_save(self):
        from src.uat_chat import actions, chat_service, memory
        from src.uat_chat.local_review import draft_sha256
        run_id = "need" + uuid.uuid4().hex[:6]
        folder = _make_run(run_id)
        _, rows = case_store.read_workbook(folder / "UAT_Final.xlsx")
        rows = case_store.ensure_review_fields(rows)
        columns = case_store.review_columns(rows)
        case = {"requirement_id": "REQ-001", "scenario": "needs human",
                "preconditions": [], "test_data": "{}", "test_steps": ["1. do"],
                "expected_result": "needs confirmation", "test_type": "positive",
                "priority": "P1"}
        review = {"decision": "LOCAL_REVIEW_NEEDS_EVIDENCE",
                  "candidate_class": "NEED_HUMAN", "python_status": "PYTHON_NEEDS_EVIDENCE",
                  "draft_sha256": draft_sha256(case), "validator": {"counts": {"NEEDS_EVIDENCE": 1}},
                  "reviewer": {"case_semantics": [{"test_case_id": "AI-TC-001"}], "issues": []},
                  "reasons": ["evidence requires human confirmation"],
                  "model": "deepseek-v4.1-flash", "generator_prompt_version": "H2",
                  "run_id": run_id}
        execution = memory.record_review_execution(
            folder, review=review, action="edit", target_case_id="AI-TC-001",
            requirement_id="REQ-001")
        review["review_execution_id"] = execution
        pending = actions.pending_for_persistent_proposal(actions.make_pending(
            {"action": "edit", "target_case_id": "AI-TC-001", "case": case,
             "_local_review": review}, rows, columns, ["REQ-001"]))
        pid = memory.create_proposal(folder, request_id=uuid.uuid4().hex,
                                     question="need", pending=pending)
        with self.assertRaises(Exception):
            chat_service.save_proposal(run_dir=folder, proposal_id=pid,
                                       current_rows=rows, columns=columns,
                                       ui_language="en")
        saved = chat_service.save_proposal(
            run_dir=folder, proposal_id=pid, current_rows=rows, columns=columns,
            ui_language="en", allow_human_review=True)
        self.assertEqual(saved["save_mode"], "NEED_HUMAN_ACCEPTED")
        workspace = memory.load_case_workspace(folder)
        self.assertEqual(workspace[0]["Scenario"], "needs human")
        from uat_services import case_meta
        item = case_meta.get(run_id, "AI-TC-001")
        self.assertEqual(item["ai_review_status"], "Verified")
        self.assertNotEqual(item["ai_review_result"], "LOCAL_REVIEW_PASSED")
        self.assertEqual(item["human_review_status"], "待审核")
        self.assertEqual(item["risk_acceptance"]["mode"], "NEED_HUMAN_ACCEPTED")

    # ------------------------------------------------------------ X: clarification gate
    def test_X_blocking_clarification_requires_explicit_source_choice(self):
        from uat_services import clarification
        payload = {"questions": [
            {"gap_id": "Q-REQ", "requirement_id": "REQ-001", "blocking": True,
             "question": "What is the required result?"},
            {"gap_id": "Q-OPT", "requirement_id": "REQ-001", "blocking": False,
             "classification": "OPTIONAL_RISK_SUGGESTION"}],
            "optional_suggestions": [{"gap_id": "Q-OPT"}]}
        required = clarification.required_questions(payload)
        self.assertEqual([item["gap_id"] for item in required], ["Q-REQ"])
        self.assertTrue(clarification.has_required_unresolved(payload))
        run_id = "clar" + uuid.uuid4().hex[:6]
        _make_run(run_id, with_final=False)
        result = clarification.skip_clarification(
            run_id=run_id, payload=payload, ui_language="en")
        self.assertTrue(result["ok"])
        self.assertEqual(result["decision"], "skipped")
        context = task_context.load_task_context(run_id)
        self.assertEqual(str((context or {}).get("stage") or ""),
                         task_context.STAGE_CLARIFICATION_APPROVED)
        self.assertTrue((context or {}).get("preflight_confirmed"))
        record = clarification.paths.read_json(
            clarification._record_path(run_id), {})
        self.assertEqual(record.get("decision"), "skipped")
        self.assertTrue(all(row.get("validation_status") == "SKIPPED"
                            for row in record.get("questions") or []))
        optional = {"questions": [], "optional_suggestions": [
            {"gap_id": "Q-OPT", "blocking": False}]}
        self.assertFalse(clarification.has_required_unresolved(optional))

    # ------------------------------------------------------------ Y: round selection
    def test_Y_three_round_selection_prefers_pass_then_latest_need(self):
        from src.uat_chat.assistant import _candidate_class, _choose_candidate
        pass_review = {"decision": "LOCAL_REVIEW_PASSED", "validator": {"counts": {}}}
        need_review = {"decision": "LOCAL_REVIEW_NEEDS_EVIDENCE",
                       "validator": {"counts": {"NEEDS_EVIDENCE": 1}}}
        wrong_review = {"decision": "LOCAL_REVIEW_REJECTED",
                        "validator": {"counts": {"FAIL": 1}}}
        self.assertEqual(_candidate_class(pass_review), "PASS")
        self.assertEqual(_candidate_class(need_review), "NEED_HUMAN")
        self.assertEqual(_candidate_class(wrong_review), "WRONG")
        rounds = [
            {"round": 1, "candidate_class": "NEED_HUMAN", "review": need_review},
            {"round": 2, "candidate_class": "PASS", "review": pass_review},
            {"round": 3, "candidate_class": "WRONG", "review": wrong_review},
        ]
        self.assertEqual(_choose_candidate(rounds)["round"], 2)
        rounds[1] = {"round": 2, "candidate_class": "NEED_HUMAN",
                     "review": need_review}
        self.assertEqual(_choose_candidate(rounds)["round"], 2)
        all_wrong = [{"round": i, "candidate_class": "WRONG", "review": wrong_review}
                     for i in (1, 2, 3)]
        self.assertIsNone(_choose_candidate(all_wrong))

    # ------------------------------------------------------------ summary capture
    def test_L_summary_capture_once(self):
        from uat_services import run_summary_service
        # generation_archive derives RUNS_DIR from PROJECT_ROOT; build a
        # production-shaped temporary project for this test only.
        project = paths.DATA_DIR / "summary_project"
        project_runs = project / "data" / "output" / "runs"
        project_output = project / "data" / "output"
        project_runs.mkdir(parents=True, exist_ok=True)
        project_output.mkdir(parents=True, exist_ok=True)
        saved = (paths.PROJECT_ROOT, paths.RUNS_DIR, paths.OUTPUT_DIR)
        paths.PROJECT_ROOT = project
        paths.RUNS_DIR = project_runs
        paths.OUTPUT_DIR = project_output
        try:
            run_id = "summary" + uuid.uuid4().hex[:6]
            folder = project_runs / run_id
            folder.mkdir(parents=True)
            (folder / "experiment_config.json").write_text(json.dumps({
                "run_id": run_id, "model": "fake", "generator_prompt_version": "H2",
                "llm_backend": "direct_api"}), encoding="utf-8")
            rows = [{"Test Case ID": "AI-TC-001", "Requirement ID": "REQ-001",
                     "Scenario": "s", "Expected Result": "e"}]
            (folder / "UAT_Final.xlsx").write_bytes(case_store.workbook_bytes(rows))
            (folder / "UAT_Initial.xlsx").write_bytes(case_store.workbook_bytes(rows))
            lines = [
                "文档解析成功",
                "处理 Requirement 数量：2",
                "本次 Requirement：REQ-001,REQ-002",
                "Initial UAT 数量：2",
                "Final UAT 数量：2",
                "Final Excel 导出成功",
                "Final Pipeline Status：COMPLETED",
            ]
            job_id = _fake_job(run_id, lines)
            task_context.update_stage(run_id, task_context.STAGE_RUNNING, job_id=job_id)
            result = run_summary_service.capture_if_needed(run_id)
            self.assertTrue(result["captured"], result)
            archive = folder / "generation_history" / "completion_summary.json"
            self.assertTrue(archive.is_file())
            again = run_summary_service.capture_if_needed(run_id)
            self.assertFalse(again["captured"])
            self.assertEqual(again["reason"], "ALREADY_ARCHIVED")
        finally:
            paths.PROJECT_ROOT, paths.RUNS_DIR, paths.OUTPUT_DIR = saved

    # ------------------------------------------------------------ Demo fixture Run
    def test_M_demo_run_no_model(self):
        from fastapi.testclient import TestClient
        from api.main import create_app
        client = TestClient(create_app())
        r = client.post("/api/tools/demo/run", params={"language": "en"},
                        headers={"X-UAT-Client": "test-demo"})
        self.assertEqual(r.status_code, 201, r.text)
        data = r.json()
        self.assertTrue(data["demo"])
        folder = paths.RUNS_DIR / data["run_id"]
        self.assertTrue((folder / "experiment_config.json").is_file())
        manifest = json.loads((folder / "experiment_config.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest["demo_mode"])
        self.assertEqual(manifest["model"], "demo-local")
        from uat_services import case_store
        _, rows = case_store.read_workbook(folder / "UAT_Final.xlsx")
        self.assertGreaterEqual(len(rows), 6)


if __name__ == "__main__":
    unittest.main(verbosity=2)
