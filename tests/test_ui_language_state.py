# -*- coding: utf-8 -*-
"""Language switching must not touch Drafts, Backend/Model/BANK_V1, or Runs."""
from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
RUNS = ROOT / "data" / "output" / "runs"


def _switch(at, language):
    for box in at.selectbox:
        if (getattr(box, "key", "") or "") == "ui_language":
            box.set_value(language)
            return True
    return False


def _by_key(elements, key):
    for element in elements:
        if (getattr(element, "key", "") or "") == key:
            return element
    return None


class LanguageStateTests(unittest.TestCase):
    def _app(self):
        from streamlit.testing.v1 import AppTest
        at = AppTest.from_file(str(APP), default_timeout=300)
        at.run()
        return at

    def test_draft_survives_english_and_back(self):
        at = self._app()
        at.session_state["uat_preflight_questions"] = {
            "questions": [{
                "gap_id": "G1", "requirement_id": "REQ-001",
                "question": "notification channel?", "gap_type": "TEST",
                "origin": "MANDATORY_GAP",
            }],
            "optional_suggestions": [],
            "blocking": True,
            "requirements": [{"requirement_id": "REQ-001",
                              "acceptance_criteria": ["AC1"]}],
        }
        at.run()
        field = _by_key(at.text_area, "uat_pre_ans_G1")
        self.assertIsNotNone(field, [getattr(e, "key", None) for e in at.text_area])
        field.set_value("DRAFT-CHANNEL-SMS")
        at.run()
        self.assertEqual(_by_key(at.text_area, "uat_pre_ans_G1").value,
                         "DRAFT-CHANNEL-SMS")

        self.assertTrue(_switch(at, "English"))
        at.run()
        self.assertEqual(at.session_state["ui_language"], "English")
        self.assertEqual(_by_key(at.text_area, "uat_pre_ans_G1").value,
                         "DRAFT-CHANNEL-SMS")

        self.assertTrue(_switch(at, "中文"))
        at.run()
        self.assertEqual(at.session_state["ui_language"], "中文")
        self.assertEqual(_by_key(at.text_area, "uat_pre_ans_G1").value,
                         "DRAFT-CHANNEL-SMS")
        self.assertEqual(at.session_state["uat_preflight_questions"]
                         ["questions"][0]["gap_id"], "G1")
        self.assertEqual(list(at.exception), [])

    def test_backend_model_bank_v1_survive_switch(self):
        at = self._app()
        # Establish a deterministic baseline language; the default can depend
        # on the last restored workspace / host locale.
        self.assertTrue(_switch(at, "中文"))
        at.run()

        def snapshot():
            data = {"ui_language": at.session_state["ui_language"]}
            for radio in at.radio:
                label = str(getattr(radio, "label", ""))
                if "Backend" in label or "模型调用方式" in label:
                    data["backend"] = radio.value
            for box in at.selectbox:
                if (getattr(box, "key", "") or "") == "uat_generation_model":
                    data["model"] = box.value
            for box in at.checkbox:
                if (getattr(box, "key", "") or "") == "uat_bank_v1_enabled":
                    data["bank_v1"] = box.value
            return data

        before = snapshot()
        self.assertTrue(_switch(at, "English"))
        at.run()
        middle = snapshot()
        self.assertTrue(_switch(at, "中文"))
        at.run()
        after = snapshot()
        for key in ("backend", "model", "bank_v1"):
            if key in before:
                self.assertEqual(before[key], middle.get(key), key)
                self.assertEqual(before[key], after.get(key), key)
        self.assertEqual(before["ui_language"], after["ui_language"])

    def test_language_switch_creates_no_run(self):
        before = {p.name for p in RUNS.iterdir() if p.is_dir()} if RUNS.is_dir() else set()
        at = self._app()
        self.assertTrue(_switch(at, "English"))
        at.run()
        self.assertTrue(_switch(at, "中文"))
        at.run()
        after = {p.name for p in RUNS.iterdir() if p.is_dir()} if RUNS.is_dir() else set()
        self.assertEqual(after - before, set())
        self.assertEqual(list(at.exception), [])
        try:
            self.assertIsNone(at.session_state["_uat_run_id"])
        except KeyError:
            pass


if __name__ == "__main__":
    unittest.main(verbosity=2)
