# -*- coding: utf-8 -*-
"""Minimal contracts for bilingual clarification and task control routes."""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from bank_uat.clarifications import validate_answers
from api.main import create_app
from api.routers import scoring as scoring_router
from api.schemas import ScoringCompareUploadsIn
from src.uat_chat.actions import validate_task_result
from src.uat_chat.chat_service import _reply_language


class _FakeValidator:
    def __init__(self):
        self.calls = 0

    def generate_structured(self, prompt, schema):
        self.calls += 1
        assert "reason_zh" in schema["properties"]["results"]["items"]["properties"]
        return {"results": [{
            "question_id": "q1",
            "status": "ANSWERED_VALID",
            "reason": "Answer gives the required notification channel.",
            "reason_zh": "回答给出了所需的通知渠道。",
            "reason_en": "The answer gives the required notification channel.",
            "business_fact": "SMS and App Push",
        }]}


class FinalUIContractTests(unittest.TestCase):
    def test_answer_validation_returns_bilingual_reason_in_one_call(self):
        client = _FakeValidator()
        validation = validate_answers(
            [{"gap_id": "q1", "question": "Which notification channel?",
              "answer": "SMS and App Push", "requirement_id": "REQ-001",
              "origin": "MANDATORY_GAP"}],
            [{"requirement_id": "REQ-001",
              "description": "Notify the customer after reversal.",
              "acceptance_criteria": ["Notify the customer."]}],
            client=client)
        self.assertEqual(client.calls, 1)
        row = validation["items"][0]
        self.assertEqual(row["reason_zh"], "回答给出了所需的通知渠道。")
        self.assertEqual(row["reason_en"], "The answer gives the required notification channel.")
        self.assertEqual(row["reason"], "Answer gives the required notification channel.")

    def test_compare_upload_groups_allow_two_or_three_but_not_four(self):
        group = {"label": "A", "evaluation_upload": "e1", "uat_upload": "u1"}
        two = ScoringCompareUploadsIn(groups=[group, {**group, "label": "B"}])
        self.assertEqual(len(two.groups), 2)
        three = ScoringCompareUploadsIn(
            groups=[group, {**group, "label": "B"}, {**group, "label": "C"}])
        self.assertEqual(len(three.groups), 3)
        with self.assertRaises(ValueError):
            ScoringCompareUploadsIn(groups=[group])
        with self.assertRaises(ValueError):
            ScoringCompareUploadsIn(
                groups=[group, {**group, "label": "B"},
                        {**group, "label": "C"}, {**group, "label": "D"}])

    def test_compare_uploads_route_runs_two_and_three_groups(self):
        class FakeEngine:
            def __init__(self, requirement_count=20):
                self.requirement_count = requirement_count

            def evaluate_run(self, files):
                return {"final_score": 80, "scored_weight": 100,
                        "case_count": 1, "weighted_scores": {},
                        "requirement_count": self.requirement_count,
                        "label": files["model"]}

        group = {"label": "A", "evaluation_upload": "e1", "uat_upload": "u1"}
        with mock.patch(
                "src.model_evaluation.model_evaluation_engine.ModelEvaluationEngine",
                FakeEngine), \
                mock.patch.object(scoring_router.scoring_uploads, "handle",
                                  return_value=object()):
            two = scoring_router.compare_uploads(ScoringCompareUploadsIn(
                groups=[group, {**group, "label": "B"}],
                requirement_count=7))
            three = scoring_router.compare_uploads(ScoringCompareUploadsIn(
                groups=[group, {**group, "label": "B"},
                        {**group, "label": "C"}],
                requirement_count=7))
        self.assertEqual(len(two["outcomes"]), 2)
        self.assertEqual(len(three["outcomes"]), 3)
        self.assertEqual(three["requirement_count"], 7)
        self.assertEqual(three["model_calls_performed"], 0)
        self.assertEqual([row["label"] for row in three["outcomes"]],
                         ["A", "B", "C"])

    def test_chat_reply_language_follows_user_message_not_ui(self):
        self.assertEqual(_reply_language("请修改这个案例", "en"), "zh")
        self.assertEqual(_reply_language("Please edit this case", "zh"), "en")
        self.assertEqual(_reply_language("AI-TC-001", "en"), "en")
        self.assertEqual(_reply_language("AI-TC-001", "zh"), "zh")
        with self.assertRaisesRegex(ValueError, "did not return an edit draft"):
            validate_task_result(
                {"action": "edit", "target_case_id": "AI-TC-001"},
                {"action": "edit", "target_case_id": "AI-TC-002"},
                "en")

    def test_task_row_controls_bind_the_row_run_id_and_one_operation_log(self):
        root = Path(__file__).resolve().parents[1]
        tasks = (root / "frontend/src/pages/Tasks.tsx").read_text(encoding="utf-8")
        workbench = (root / "frontend/src/pages/Workbench.tsx").read_text(encoding="utf-8")
        chat = (root / "frontend/src/components/ChatPanel.tsx").read_text(encoding="utf-8")
        self.assertIn("stopMutation.mutateAsync(record.run_id)", tasks)
        self.assertIn("resumeMutation.mutateAsync(record.run_id)", tasks)
        self.assertIn("startMutation.mutateAsync(record.run_id)", tasks)
        self.assertNotIn("stopMutation.mutateAsync()", tasks)
        self.assertNotIn("resumeMutation.mutateAsync()", tasks)
        self.assertNotIn("startMutation.mutate()", tasks)
        assistant = (root / "src/uat_chat/assistant.py").read_text(encoding="utf-8")
        self.assertIn("target_case_id'] = str(target_id).strip().upper()", assistant)
        self.assertIn("setClockNow(Date.now()), 1000", tasks)
        self.assertIn("(clockNow - listQuery.dataUpdatedAt) / 1000", tasks)
        self.assertNotIn("range_low} ~ {estimateQuery.data.range_high", workbench)
        self.assertIn("lower_seconds", workbench)
        self.assertEqual(chat.count('t("assistant.operationLog")'), 1)
        self.assertNotIn('t("assistant.events")', chat)

    def test_task_control_routes_are_post_and_never_405(self):
        client = TestClient(create_app())
        for path in (
            "/api/tasks/__missing__/stop",
            "/api/tasks/__missing__/resume",
            "/api/tasks/__missing__/start",
            "/api/tasks/__missing__/preflight/stop",
        ):
            response = client.post(path)
            self.assertNotEqual(response.status_code, 405, path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
