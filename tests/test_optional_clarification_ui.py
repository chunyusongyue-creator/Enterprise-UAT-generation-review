# -*- coding: utf-8 -*-
"""Optional risk suggestion selection + submission through the real apply gate.

Executes the real ``app.py::_uat_apply_preflight_answers`` with a fake
Streamlit object, a fake semantic-validation client and a project-local temp
root. Asserts the mandatory/optional permission difference end to end.
"""
from __future__ import annotations

import ast
import json
import re
import shutil
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
SOURCE = APP.read_text(encoding="utf-8-sig")
TREE = ast.parse(SOURCE)


class _FakeST:
    def __init__(self, state):
        self.session_state = state
        self.notices = []

    def _add(self, kind, text):
        self.notices.append((kind, str(text)))

    def error(self, text):
        self._add("error", text)

    def info(self, text):
        self._add("info", text)

    def warning(self, text):
        self._add("warning", text)

    def success(self, text):
        self._add("success", text)


class _FakeClient:
    def __init__(self, verdicts=None):
        self.verdicts = verdicts or {}

    def generate_structured(self, prompt, schema):
        ids = re.findall(r'"question_id": "([^"]+)"', prompt)
        return {"results": [
            {"question_id": qid,
             "status": self.verdicts.get(qid, "ANSWERED_VALID"),
             "reason": "test reason", "business_fact": "test fact"}
            for qid in ids]}


def _extract(name):
    for node in TREE.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"function {name} not found")


class OptionalClarificationApplyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = (ROOT / f"__opt_clar_{uuid.uuid4().hex[:8]}").resolve()
        self.tmp.mkdir()
        self.records = []
        self.addCleanup(shutil.rmtree, self.tmp, True)
        import src.llm.client_factory as cf
        self._original_create = cf.create_llm_client

    def tearDown(self):
        import src.llm.client_factory as cf
        cf.create_llm_client = self._original_create

    def _payload(self, *, mandatory=True, optional=True):
        payload = {
            "requirements": [{"requirement_id": "REQ-001",
                              "description": "d", "acceptance_criteria": []}],
            "questions": [], "optional_suggestions": [], "all_questions": [],
            "blocking": bool(mandatory),
        }
        if mandatory:
            q = {"gap_id": "GAP-1", "requirement_id": "REQ-001",
                 "gap_type": "MODEL_MISSING_TRANSACTION_STATUS",
                 "question": "What exact transaction status?", "source_quote": "",
                 "blocking": True}
            payload["questions"].append(q)
            payload["all_questions"].append(q)
        if optional:
            for i in (1, 2):
                q = {"gap_id": f"OPT-{i}", "requirement_id": "REQ-001",
                     "gap_type": f"NOTIFICATION_{i}",
                     "question": f"Notification detail {i}?", "source_quote": "",
                     "blocking": False}
                payload["optional_suggestions"].append(q)
                payload["all_questions"].append(q)
        return payload

    def _run(self, payload, answers, verdicts=None, language="中文"):
        import src.llm.client_factory as cf
        cf.create_llm_client = lambda **kw: _FakeClient(verdicts)
        st = _FakeST({
            "ui_language": language,
            "uat_preflight_questions": payload,
            "uat_llm_backend": "direct_api",
            "uat_generation_model": "deepseek-v4.1-flash",
            "_uat_clarifications_doc_sha": "sha-input",
            "_uat_clarifications_doc_name": "f.docx",
        })
        node = _extract("_uat_apply_preflight_answers")
        ns = {
            "st": st, "Path": Path, "json": json, "re": re,
            "PROJECT_ROOT": self.tmp,
            "ui_t": lambda value: value,
            "_uat_clarification_text": lambda zh, en: (
                en if language == "English" else zh),
            "_uat_write_preflight_record": lambda d, q, a: self.records.append(
                (d, q, a)),
        }
        exec(compile(ast.fix_missing_locations(
            ast.Module(body=[node], type_ignores=[])), str(APP), "exec"), ns)
        result = ns["_uat_apply_preflight_answers"](answers)
        return result, st

    def _pending(self):
        path = self.tmp / "data" / "output" / "_uat_clarifications_pending.json"
        if not path.is_file():
            return {}
        return json.loads(path.read_text(encoding="utf-8"))

    def test_mandatory_valid_confirms(self):
        result, st = self._run(self._payload(optional=False),
                               {"GAP-1": "REVERSED"})
        self.assertTrue(result)
        self.assertEqual(st.session_state.get("_uat_preflight_confirmed"), True)
        self.assertTrue(st.session_state.get("_uat_clarifications_path"))
        pending = self._pending()
        self.assertEqual(pending["by_requirement"]["REQ-001"][0]["origin"],
                         "MANDATORY_GAP")

    def test_mandatory_insufficient_blocks(self):
        result, st = self._run(self._payload(optional=False),
                               {"GAP-1": "maybe"},
                               {"GAP-1": "ANSWER_INSUFFICIENT"})
        self.assertFalse(result)
        self.assertNotEqual(st.session_state.get("_uat_preflight_confirmed"), True)
        self.assertFalse(st.session_state.get("_uat_clarifications_path"))

    def test_optional_valid_confirms_and_is_optional(self):
        result, st = self._run(self._payload(mandatory=False, optional=True),
                               {"OPT-1": "SMS"})
        self.assertTrue(result)
        self.assertTrue(st.session_state.get("_uat_clarifications_path"))
        pending = self._pending()
        self.assertEqual(pending["by_requirement"]["REQ-001"][0]["origin"],
                         "OPTIONAL_SUGGESTION")

    def test_optional_insufficient_does_not_block(self):
        result, st = self._run(self._payload(mandatory=False, optional=True),
                               {"OPT-1": "maybe"},
                               {"OPT-1": "ANSWER_INSUFFICIENT"})
        self.assertTrue(result)
        self.assertTrue(any(k == "warning" for k, _ in st.notices))
        pending = self._pending()
        self.assertEqual(pending.get("by_requirement"), {})
        self.assertFalse(pending.get("approved"))

    def test_unselected_optional_is_not_submitted(self):
        result, st = self._run(self._payload(mandatory=True, optional=True),
                               {"GAP-1": "REVERSED"})  # optional not in answers
        self.assertTrue(result)
        pending = self._pending()
        ids = [a["question_id"]
               for a in pending["by_requirement"].get("REQ-001", [])]
        self.assertEqual(ids, ["GAP-1"])

    def test_multiple_optional_keep_origins_and_ids(self):
        result, st = self._run(self._payload(mandatory=False, optional=True),
                               {"OPT-1": "SMS", "OPT-2": "within 1 minute"})
        self.assertTrue(result)
        pending = self._pending()
        items = {a["question_id"]: a["origin"]
                 for a in pending["by_requirement"]["REQ-001"]}
        self.assertEqual(items.get("OPT-1"), "OPTIONAL_SUGGESTION")
        self.assertEqual(items.get("OPT-2"), "OPTIONAL_SUGGESTION")

    def test_mandatory_insufficient_blocks_even_with_valid_optional(self):
        result, st = self._run(self._payload(mandatory=True, optional=True),
                               {"GAP-1": "maybe", "OPT-1": "SMS"},
                               {"GAP-1": "ANSWER_INSUFFICIENT"})
        self.assertFalse(result)

    def test_language_changes_only_notice_text_not_business(self):
        zh, zh_st = self._run(self._payload(mandatory=False, optional=True),
                              {"OPT-1": "maybe"},
                              {"OPT-1": "ANSWER_INSUFFICIENT"}, language="中文")
        en, en_st = self._run(self._payload(mandatory=False, optional=True),
                              {"OPT-1": "maybe"},
                              {"OPT-1": "ANSWER_INSUFFICIENT"},
                              language="English")
        self.assertTrue(zh)
        self.assertTrue(en)
        zh_text = " ".join(t for _, t in zh_st.notices)
        en_text = " ".join(t for _, t in en_st.notices)
        self.assertIn("可选补充", zh_text)
        self.assertIn("optional clarifications", en_text.lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
