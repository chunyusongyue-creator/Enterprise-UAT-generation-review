# -*- coding: utf-8 -*-
"""V2 Preflight clarification retry / optional-gate regression.

Uses the production FastAPI routers, Task Context, Clarification service and
the real start gate.  Only the semantic-validation LLM client is faked.
Scenarios A-I from the retry bug are kept in one fixture-driven suite.
"""
from __future__ import annotations

import json
import re
import shutil
import unittest
import uuid
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]


class _FakeValidator:
    def __init__(self, verdicts=None):
        self.verdicts = verdicts or {}

    def generate_structured(self, prompt, schema):
        ids = re.findall(r'"question_id": "([^"]+)"', prompt)
        return {"results": [
            {"question_id": qid,
             "status": self.verdicts.get(qid, "ANSWERED_VALID"),
             "reason": "fixture verdict", "business_fact": "fixture fact"}
            for qid in ids]}


class PreflightRetryRecoveryTests(unittest.TestCase):
    def setUp(self):
        from uat_services import paths, task_context

        self.run_id = "pref" + uuid.uuid4().hex[:10]
        self.tmp = ROOT / f"__preflight_retry_{uuid.uuid4().hex[:8]}"
        self.tmp.mkdir()
        self.patch = mock.patch.multiple(
            paths,
            TASK_CONTEXT_DIR=self.tmp / "context",
            CLARIFICATION_DIR=self.tmp / "clarifications",
            PREFLIGHT_RECORD_DIR=self.tmp / "preflight_records",
            OUTPUT_DIR=self.tmp / "output",
        )
        self.patch.start()
        for folder in (self.tmp / "context", self.tmp / "clarifications",
                       self.tmp / "preflight_records", self.tmp / "output"):
            folder.mkdir(parents=True, exist_ok=True)
        from api import main as api_main
        self.client = TestClient(api_main.create_app())
        self.headers = {"X-UAT-Client": "preflight-retry-test"}

    def tearDown(self):
        self.patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _payload(self, *, mandatory=True, optional=True):
        payload = {
            "requirements": [{"requirement_id": "REQ-001",
                              "description": "source", "acceptance_criteria": []}],
            "questions": [], "optional_suggestions": [], "all_questions": [],
            "blocking": bool(mandatory),
        }
        if mandatory:
            question = {
                "gap_id": "GAP-REQ", "requirement_id": "REQ-001",
                "gap_type": "MODEL_INCOMPLETE_STATUS_DEFINITION",
                "question": "What exact status should the customer see?",
                "source_quote": "customer should see the updated status",
                "blocking": True,
            }
            payload["questions"].append(question)
            payload["all_questions"].append(question)
        if optional:
            question = {
                "gap_id": "GAP-OPT", "requirement_id": "REQ-001",
                "gap_type": "NOTIFICATION_CHANNEL_UNDEFINED",
                "question": "Which notification channel should be used?",
                "source_quote": "receive transaction notification",
                "blocking": False,
                "classification": "OPTIONAL_RISK_SUGGESTION",
            }
            payload["optional_suggestions"].append(question)
            payload["all_questions"].append(question)
        return payload

    def _context(self, payload, *, stage=None, confirmed=False):
        from uat_services import task_context
        task_context.save_task_context(
            self.run_id, input_path="source.docx", input_name="source.docx",
            input_sha256="f" * 64,
            stage=stage or (task_context.STAGE_WAITING if payload["blocking"]
                            else task_context.STAGE_PREFLIGHT_CONFIRMED),
            payload=payload, preflight_payload=payload,
            preflight_confirmed=confirmed,
            run_config={"backend": "direct_api", "model": "deepseek-v4.1-flash",
                        "prompt_version": "H2", "bank_v1": False,
                        "react": False, "issue_agent": False, "language": "en"})
        return task_context.load_task_context(self.run_id)

    def _answers(self, answers, verdicts=None):
        with mock.patch("src.llm.client_factory.create_llm_client",
                        return_value=_FakeValidator(verdicts)):
            return self.client.post(
                f"/api/tasks/{self.run_id}/clarification/answers",
                headers=self.headers, json={"answers": answers})

    def _skip(self):
        return self.client.post(
            f"/api/tasks/{self.run_id}/clarification/skip",
            headers=self.headers)

    def _start(self):
        from api.routers import tasks as tasks_router
        with mock.patch.object(tasks_router.deps, "require_models_allowed",
                               return_value=None), \
                mock.patch.object(tasks_router.task_manager, "job_for_run",
                                  return_value=None), \
                mock.patch.object(tasks_router.scheduler, "enqueue",
                                  return_value={"status": "queued"}):
            return self.client.post(
                f"/api/tasks/{self.run_id}/start", headers=self.headers)

    def test_A_optional_only_unanswered_can_start(self):
        self._context(self._payload(mandatory=False, optional=True))
        with mock.patch("src.llm.client_factory.create_llm_client",
                        side_effect=AssertionError("must not validate empty optional")):
            response = self.client.post(
                f"/api/tasks/{self.run_id}/clarification/answers",
                headers=self.headers, json={"answers": {}})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["ok"])
        self.assertEqual(self._start().status_code, 200)

    def test_B_mandatory_valid_optional_empty_can_start(self):
        self._context(self._payload(mandatory=True, optional=True))
        result = self._answers({"GAP-REQ": "REVERSED"},
                               {"GAP-REQ": "ANSWERED_VALID"}).json()
        self.assertTrue(result["ok"], result)
        context = json.loads(
            (self.tmp / "context" / f"{self.run_id}.json").read_text("utf-8"))
        self.assertTrue(context["preflight_confirmed"])
        self.assertEqual(self._start().status_code, 200)
        refresh = self.client.get(
            f"/api/tasks/{self.run_id}/preflight", headers=self.headers).json()
        self.assertEqual(refresh["status"], "done")
        context = json.loads(
            (self.tmp / "context" / f"{self.run_id}.json").read_text("utf-8"))
        self.assertTrue(context["preflight_confirmed"])
        self.assertEqual(context["stage"],
                         "CLARIFICATION_APPROVED")

    def test_C_invalid_optional_can_be_ignored_and_start(self):
        from uat_services import clarification
        self._context(self._payload(mandatory=False, optional=True))
        response = self._answers({"GAP-OPT": "maybe"},
                                 {"GAP-OPT": "ANSWER_INSUFFICIENT"})
        result = response.json()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["rejected"][0]["origin"], "OPTIONAL_SUGGESTION")
        approved = clarification.approved_payload(self.run_id)
        self.assertNotIn("maybe", json.dumps(
            approved.get("by_requirement") or {}, ensure_ascii=False))
        self.assertEqual(self._start().status_code, 200)

    def test_D_E_F_required_error_keeps_form_and_retry_until_valid(self):
        self._context(self._payload(mandatory=True, optional=True))
        first = self._answers({"GAP-REQ": "wrong"},
                              {"GAP-REQ": "ANSWER_INSUFFICIENT"}).json()
        self.assertFalse(first["ok"])
        self.assertEqual(first["decision"], "mandatory_rejected")
        context = json.loads(
            (self.tmp / "context" / f"{self.run_id}.json").read_text("utf-8"))
        self.assertFalse(context["preflight_confirmed"])
        self.assertEqual(context["drafts"]["GAP-REQ"], "wrong")
        preflight = self.client.get(
            f"/api/tasks/{self.run_id}/preflight", headers=self.headers).json()
        self.assertEqual(preflight["status"], "done")
        self.assertEqual([q["gap_id"] for q in preflight["questions"]],
                         ["GAP-REQ"])
        self.assertEqual(self._start().status_code, 409)
        second = self._answers({"GAP-REQ": "still wrong"},
                               {"GAP-REQ": "ANSWER_INSUFFICIENT"}).json()
        self.assertFalse(second["ok"])
        context = json.loads(
            (self.tmp / "context" / f"{self.run_id}.json").read_text("utf-8"))
        self.assertEqual(context["drafts"]["GAP-REQ"], "still wrong")
        self.assertEqual(self._start().status_code, 409)
        valid = self._answers({"GAP-REQ": "REVERSED"},
                              {"GAP-REQ": "ANSWERED_VALID"}).json()
        self.assertTrue(valid["ok"], valid)
        self.assertEqual(self._start().status_code, 200)

    def test_G_required_error_then_explicit_source_generation(self):
        self._context(self._payload(mandatory=True, optional=True))
        failed = self._answers({"GAP-REQ": "wrong"},
                               {"GAP-REQ": "ANSWER_INSUFFICIENT"}).json()
        self.assertFalse(failed["ok"])
        skipped = self._skip().json()
        self.assertTrue(skipped["ok"], skipped)
        self.assertEqual(skipped["decision"], "skipped")
        context = json.loads(
            (self.tmp / "context" / f"{self.run_id}.json").read_text("utf-8"))
        self.assertTrue(context["preflight_confirmed"])
        self.assertEqual(context["clarification_path"], "")
        self.client.get(
            f"/api/tasks/{self.run_id}/preflight", headers=self.headers)
        context = json.loads(
            (self.tmp / "context" / f"{self.run_id}.json").read_text("utf-8"))
        self.assertTrue(context["preflight_confirmed"])
        self.assertEqual(context["clarification_path"], "")
        self.assertEqual(self._start().status_code, 200)
        record = json.loads(
            (self.tmp / "preflight_records" / f"{self.run_id}.json").read_text("utf-8"))
        self.assertEqual(record["decision"], "skipped")

    def test_H_missing_required_without_choice_is_rejected_by_api(self):
        self._context(self._payload(mandatory=True, optional=True))
        bad = self._answers({"GAP-REQ": "wrong"},
                            {"GAP-REQ": "ANSWER_INSUFFICIENT"}).json()
        self.assertFalse(bad["ok"])
        response = self._start()
        self.assertEqual(response.status_code, 409, response.text)
        self.assertTrue(
            "CLARIFICATION_PENDING" in response.text
            or "BLOCKING_CLARIFICATION" in response.text)

    def test_I_reread_restores_required_question_and_draft(self):
        self._context(self._payload(mandatory=True, optional=True))
        self._answers({"GAP-REQ": "draft answer"},
                      {"GAP-REQ": "ANSWER_INSUFFICIENT"})
        detail = self.client.get(
            f"/api/tasks/{self.run_id}", headers=self.headers).json()
        self.assertEqual(detail["questions"][0]["gap_id"], "GAP-REQ")
        self.assertEqual(detail["task_context"]["drafts"]["GAP-REQ"],
                         "draft answer")
        self.assertFalse(detail["task_context"]["preflight_confirmed"])
        preflight = self.client.get(
            f"/api/tasks/{self.run_id}/preflight", headers=self.headers).json()
        self.assertEqual(preflight["drafts"]["GAP-REQ"], "draft answer")

    def test_legacy_all_questions_only_payload_keeps_gate(self):
        # The real failing Run persisted only all_questions (no questions and
        # no optional_suggestions in preflight_payload).  It must still be
        # recognized as a blocking required question.
        base = self._payload(mandatory=True, optional=True)
        legacy = {
            "requirements": base["requirements"],
            "questions": [],
            "optional_suggestions": [],
            "all_questions": base["all_questions"],
            "blocking": True,
        }
        self._context(legacy)
        preflight = self.client.get(
            f"/api/tasks/{self.run_id}/preflight", headers=self.headers).json()
        self.assertEqual(preflight["status"], "done")
        self.assertEqual([q["gap_id"] for q in preflight["questions"]],
                         ["GAP-REQ"])
        result = self._answers({"GAP-REQ": "wrong"},
                               {"GAP-REQ": "ANSWER_INSUFFICIENT"}).json()
        self.assertFalse(result["ok"])
        self.assertEqual(self._start().status_code, 409)
        valid = self._answers({"GAP-REQ": "REVERSED"},
                              {"GAP-REQ": "ANSWERED_VALID"}).json()
        self.assertTrue(valid["ok"], valid)
        self.assertEqual(self._start().status_code, 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
