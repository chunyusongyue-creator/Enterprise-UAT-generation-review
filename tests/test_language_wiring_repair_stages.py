# -*- coding: utf-8 -*-
"""Language wiring #2 + #3: Selective Repair / Extra Repair and stage attribution.

Two real production entries are used with the real client factory,
``_LanguageConstrainedClient``, DirectAPIClient and the existing Fake OpenAI SDK
boundary:
- ``ai_main.py`` pipeline for Selective Repair + stage attribution;
- ``repair_issue_for_controller`` (the IssueController bridge) for a
  deterministic Extra Repair + Reviewer recheck.

The test attributes every captured SDK request from the *live call stack*
(Enhancement / Generator / Reviewer / Selective Repair / Extra Repair), pairs it
with the exact prompt handed to the Language wrapper, and proves the wrapper
only appended the Requirement-language clause.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import runpy
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

from src.generation.ai_test_case_generator_h2_DeepSeek import (
    AITestCaseGeneratorH2DeepSeek)
from src.graph.uat_workflow import build_uat_workflow
from src.models.requirement import Requirement
from src.models.test_case import TestCase
from src.review.ai_test_case_reviewer import AITestCaseReviewer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

DOCX = (ROOT / "data/output/runs/20261102_101332/"
        "input_document/AI_UAT_2_Complex_Requirements.docx")
BASE = (ROOT / "data/output/runs/20261102_101332/"
        "Requirements_Base.json")


def _frames():
    import sys as _sys
    frames = []
    frame = _sys._getframe(1)
    while frame is not None:
        frames.append((frame.f_code.co_filename.replace("\\", "/"),
                       frame.f_code.co_name))
        frame = frame.f_back
    return frames


def _classify(frames, prompt, schema, joined_text=""):
    names = [name for _path, name in frames]
    paths = "/".join(path for path, _name in frames)
    props = (schema or {}).get("properties") or {}
    if "review_chat_draft" in names:
        return "Local Reviewer"
    if "repair_issue_for_controller" in names:
        if "_review_once" in names:
            return "Reviewer (Extra Repair recheck)"
        if "_repair_test_case_batch" in names:
            return "Extra Repair"
    if "selective_repair_node" in names and "_repair_test_case_batch" in names:
        return "Selective Repair"
    if "_review_once" in names:
        return "Reviewer"
    if "ai_test_case_generator.py" in paths and (
            "generate" in names
            or "regenerate_selected_test_case" in names):
        return "Generator"
    if "ai_requirement_extractor.py" in paths:
        return "Enhancement"
    if "evidence-first banking UAT risk planner" in str(joined_text):
        return "BANK_V1 ReAct tool loop (not business content)"
    if "passed" in props:
        return "Reviewer"
    return "UNATTRIBUTED"


def _joined_sha16(messages):
    return hashlib.sha256("\n".join(
        str(m.get("content") or "") for m in messages
        if isinstance(m, dict)).encode("utf-8")).hexdigest()[:16]


@unittest.skip(
    "LEGACY_EXTRA_REPAIR_RETIRED: this file exercises the removed post-batch "
    "Extra Repair/IssueController bridge prompt path.  Repair prompt language "
    "is now covered by the unified graph worker tests and the existing "
    "generator language-map tests.")
class RepairLanguageStageTests(unittest.TestCase):
    def setUp(self):
        self._env_backup = dict(os.environ)
        self._tmp = (ROOT / ".pw_tmp" /
                     ("lang_repair_stage_" + __import__("uuid").uuid4().hex[:8]))
        self._tmp.mkdir(parents=True)
        self._log = self._tmp / "prompts.log"
        self._log.write_text("", encoding="utf-8")
        self._events = []
        self._new_run_dirs = []
        self._run_id_base = (
            "offline_lang_repair_" + __import__("uuid").uuid4().hex[:8])
        os.environ.update({
            "UAT_LLM_BACKEND": "direct_api",
            "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
            "UAT_BANK_V1_ENABLED": "0",
            "UAT_ISSUE_REACT_ENABLED": "1",
            "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "1",
            "UAT_ISSUE_MODEL_BUDGET": "8",
            "UAT_OFFLINE_BASE_FIXTURE": str(BASE),
            "UAT_OFFLINE_REAL_DIRECT": "1",
            "UAT_OFFLINE_REAL_FACTORY": "1",
            "UAT_OFFLINE_REVIEW_FAIL": "1",
            "UAT_OFFLINE_REVIEW_FAIL_UNTIL": "6",
            "UAT_OFFLINE_PROMPT_LOG": str(self._log),
            "UAT_UI_LANG": "zh",
            "UAT_APP_RUN_ID": "offline_lang_repair_" + __import__("uuid").uuid4().hex[:8],
            "DEEPSEEK_API_KEY": "offline-test-key",
        })

        import offline_ai_main_runner as runner
        import src.llm.client_factory as client_factory
        import src.graph.uat_workflow as workflow
        self._runner = runner
        self._client_factory = client_factory
        self._workflow = workflow

        # --- stage-aware fake Reviewer response for the Extra Repair recheck ---
        original_generate = runner.FakeLLM.generate_structured
        stage = {"extra_repair": False}

        def reviewed(self_, prompt, schema):
            if (stage["extra_repair"]
                    and "repaired request entry page" in str(prompt)
                    and "passed" in (schema or {}).get("properties", {})):
                return {
                    "passed": True,
                    "issues": [],
                    "uncovered_requirement_ids": [],
                    "summary": "offline extra repair recheck pass",
                    "case_semantics": [],
                }
            return original_generate(self_, prompt, schema)

        fake_patcher = mock.patch.object(
            runner.FakeLLM, "generate_structured", reviewed)
        fake_patcher.start()
        self.addCleanup(fake_patcher.stop)

        # --- mark the Extra Repair call context (test-only marker) ---
        original_build = workflow.build_uat_workflow

        def build_with_capture(*args, **kwargs):
            graph = original_build(*args, **kwargs)
            original_bridge = graph.repair_issue_for_controller

            def bridge(*a, **k):
                stage["extra_repair"] = True
                try:
                    return original_bridge(*a, **k)
                finally:
                    stage["extra_repair"] = False

            graph.repair_issue_for_controller = bridge
            return graph

        build_patcher = mock.patch.object(
            workflow, "build_uat_workflow", build_with_capture)
        build_patcher.start()
        self.addCleanup(build_patcher.stop)

        # --- capture the exact pre-wrapper prompt, clause and call stack ---
        events = self._events
        original_language = (
            client_factory._LanguageConstrainedClient.generate_structured)

        def language_generate(client, prompt, schema):
            events.append({
                "kind": "wrapper",
                "prompt": str(prompt),
                "prompt_sha16": hashlib.sha256(
                    str(prompt).encode("utf-8")).hexdigest()[:16],
                "clause": client._clause,
                "stack": _frames(),
            })
            return original_language(client, prompt, schema)

        lang_patcher = mock.patch.object(
            client_factory._LanguageConstrainedClient,
            "generate_structured", language_generate)
        lang_patcher.start()
        self.addCleanup(lang_patcher.stop)

        # --- capture the already-established Fake SDK boundary ---
        original_create = runner._FakeOpenAI._create

        def create_boundary(inner_self, **params):
            messages = params.get("messages") or []
            events.append({
                "kind": "sdk",
                "messages": messages,
                "joined_sha16": _joined_sha16(messages),
                "joined_text": "\n".join(
                    str(m.get("content") or "") for m in messages
                    if isinstance(m, dict)),
                "user_content": str(
                    (messages[1] or {}).get("content") or "") if len(messages) > 1 else "",
                "stack": _frames(),
            })
            return original_create(inner_self, **params)

        create_patcher = mock.patch.object(
            runner._FakeOpenAI, "_create", create_boundary)
        create_patcher.start()
        self.addCleanup(create_patcher.stop)

        self._runs_root = ROOT / "data" / "output" / "runs"
        self._before = ({p.name for p in self._runs_root.iterdir() if p.is_dir()}
                        if self._runs_root.is_dir() else set())
        self._stdout = io.StringIO()

    def tearDown(self):
        for path in self._new_run_dirs:
            shutil.rmtree(path, ignore_errors=True)
        os.environ.clear()
        os.environ.update(self._env_backup)
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _run_pipeline_once(self, attempt):
        os.environ["UAT_APP_RUN_ID"] = f"{self._run_id_base}_{attempt}"
        self._events.clear()
        self._stdout = io.StringIO()
        before = ({p.name for p in self._runs_root.iterdir() if p.is_dir()}
                  if self._runs_root.is_dir() else set())
        sys.argv = ["ai_main.py", str(DOCX)]
        try:
            with contextlib.redirect_stdout(self._stdout):
                runpy.run_path(str(ROOT / "ai_main.py"), run_name="__main__")
        except SystemExit:
            pass
        after = sorted(
            (p for p in self._runs_root.iterdir()
             if p.is_dir() and p.name not in before),
            key=lambda p: p.stat().st_mtime)
        self._new_run_dirs.extend(after)
        return after[-1] if after else None

    def _stages(self):
        pairs = self._pair_events()
        result = {}
        for pair in pairs:
            sdk = pair["sdk"]
            prompt = (pair["wrapper"]["prompt"] if pair["wrapper"]
                      else sdk["user_content"])
            pair["stage"] = _classify(
                sdk["stack"], prompt, None, sdk.get("joined_text", ""))
            result.setdefault(pair["stage"], []).append(pair)
        return result

    def _run_pipeline(self):
        run_dir = self._run_pipeline_once(1)
        self.assertTrue(run_dir is not None, "no isolated Run produced")
        return run_dir

    def test_extra_repair_bridge_language_deterministic(self):
        """Extra Repair through the real IssueController bridge entry.

        The bridge is the production function the IssueController calls.  It
        exercises the same ``_repair_test_case_batch`` and Reviewer recheck as
        the pipeline, without depending on the pipeline's Windows atomic-write
        timing.
        """
        ac = ("Given the sender has sufficient balance, when they submit, "
              "then the transfer is created.")
        requirement = Requirement(
            requirement_id="REQ-001", title="Transfer", description=ac,
            acceptance_criteria=[ac])
        case = TestCase(
            test_case_id="AI-TC-001", requirement_id="REQ-001",
            scenario="valid transfer", preconditions=["active account"],
            test_data={"amount": "100"}, test_steps=["open page", "submit"],
            expected_result=ac, test_type="Positive", priority="High",
            ac_ref="1", ac_reason="AC1")

        generator_client = self._client_factory.create_llm_client(
            backend="direct_api", model="deepseek-v4.1-flash",
            language_map={"REQ-001": "English"},
            system_prompt=AITestCaseGeneratorH2DeepSeek.SYSTEM_PROMPT,
            setting_sources="local",
            skill_names=["uat-case-generation"])
        reviewer_client = self._client_factory.create_llm_client(
            backend="direct_api", model="deepseek-v4.1-flash",
            language_map={"REQ-001": "English"},
            setting_sources="project",
            skill_names=["uat-quality-review", "banking-requirement-guard"])
        bridge_run_id = (
            "offline_extra_bridge_" + __import__("uuid").uuid4().hex[:8])
        bridge_dir = self._runs_root / bridge_run_id
        self.addCleanup(shutil.rmtree, bridge_dir, True)
        generator = AITestCaseGeneratorH2DeepSeek(client=generator_client)
        reviewer = AITestCaseReviewer(
            reviewer_client, batch_size=1, max_batch_retries=0, run_id="")
        graph = build_uat_workflow(
            generator, reviewer, run_id=bridge_run_id,
            formal_run=False)

        def focused_generate(self_, prompt, schema):
            props = (schema or {}).get("properties") or {}
            if "repaired_test_cases" in props:
                return {"repaired_test_cases": [{
                    "test_case_id": "AI-TC-001",
                    "repair_status": "repaired",
                    "requirement_id": "REQ-001",
                    "scenario": case.scenario,
                    "preconditions": list(case.preconditions),
                    "test_data": dict(case.test_data),
                    "test_steps": [
                        "open the request entry page",
                        "submit the request with all required fields"],
                    "expected_result": case.expected_result,
                    "test_type": case.test_type,
                    "priority": case.priority,
                    "ac_ref": "1", "ac_reason": "AC1",
                    "ac_intent_changed": False,
                }]}
            if "passed" in props:
                return {"passed": True, "issues": [],
                        "uncovered_requirement_ids": [],
                        "summary": "offline extra repair bridge pass",
                        "case_semantics": []}
            return self._original_generate(self_, prompt, schema)

        issue = {
            "requirement_id": "REQ-001", "test_case_id": "AI-TC-001",
            "issue_type": "Vague Test Design",
            "description": "offline controlled Extra Repair",
            "suggestion": "make steps concrete",
            "recommended_action": "rewrite",
            "target_fields": ["test_steps"],
            "uncertainty_kind": "FORMAL_CONSTRAINT_INTERPRETATION",
        }
        self._events.clear()
        self._stdout = io.StringIO()
        original_review_method = AITestCaseReviewer.review

        def review_with_traceback(self_, *a, **k):
            try:
                return original_review_method(self_, *a, **k)
            except Exception:
                import traceback
                traceback.print_exc()
                raise

        with mock.patch.object(
                self._runner.FakeLLM, "generate_structured",
                focused_generate), \
                mock.patch.object(AITestCaseReviewer, "review",
                                  review_with_traceback), \
                contextlib.redirect_stdout(self._stdout):
            result = graph.repair_issue_for_controller(
                issue, None, [requirement], [case])

        if result.get("action_status") != "OBSERVED_PASS":
            print("BRIDGE_TRACEBACK", self._stdout.getvalue()[-4000:])
        self.assertEqual(result.get("action_status"), "OBSERVED_PASS", result)
        self.assertTrue((result.get("reviewer") or {}).get("passed"), result)
        stages = self._stages()
        extra = stages.get("Extra Repair") or []
        recheck = stages.get("Reviewer (Extra Repair recheck)") or []
        self.assertEqual(len(extra), 1, stages)
        self.assertEqual(len(recheck), 1, stages)
        from src.uat_chat.prompts import language_constraint
        clause = language_constraint({"REQ-001": "English"})
        for pair in extra + recheck:
            self.assertIsNotNone(pair["wrapper"])
            self.assertEqual(pair["wrapper"]["clause"], clause)
            self.assertTrue(pair["sdk"]["user_content"].startswith(
                pair["wrapper"]["prompt"] + "\n\n" + clause))
            self.assertIn("REQ-001: English", pair["sdk"]["user_content"])
            self.assertNotIn("REQ-001: Chinese", pair["sdk"]["user_content"])
        print("EXTRA_REPAIR_BRIDGE", {
            "action_status": result.get("action_status"),
            "extra_repair_calls": len(extra),
            "reviewer_recheck_calls": len(recheck),
            "ui_lang": os.environ.get("UAT_UI_LANG"),
            "clause": "REQ-001: English",
        })

    def test_bank_v1_repair_language_and_safety(self):
        """BANK_V1 run: real Selective/Extra Repair + unchanged safety artifacts."""
        os.environ.update({
            "UAT_BANK_V1_ENABLED": "1",
            "UAT_BANK_V1_REACT_ENABLED": "0",
        })
        self._run_id_base = (
            "offline_bank_v1_repair_" + __import__("uuid").uuid4().hex[:8])
        run_dir = self._run_pipeline()
        manifest = json.loads(
            (run_dir / "experiment_config.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest.get("bank_v1_enabled"), manifest)
        self.assertFalse(manifest.get("bank_v1_react_enabled"), manifest)
        self.assertEqual(manifest.get("requirement_languages"),
                         {"REQ-001": "English", "REQ-002": "English"})
        stages = self._stages()
        selective = stages.get("Selective Repair") or []
        extra = stages.get("Extra Repair") or []
        self.assertGreaterEqual(len(selective), 1, stages)
        self.assertGreaterEqual(len(extra), 1, stages)
        self.assertGreaterEqual(
            len(stages.get("Reviewer (Extra Repair recheck)") or []), 1, stages)

        from src.uat_chat.prompts import language_constraint
        clause = language_constraint({"REQ-001": "English",
                                      "REQ-002": "English"})
        for pair in selective + extra:
            text = pair["sdk"]["user_content"]
            self.assertIsNotNone(pair["wrapper"])
            self.assertEqual(pair["wrapper"]["clause"], clause)
            self.assertTrue(text.startswith(
                pair["wrapper"]["prompt"] + "\n\n" + clause))
            self.assertIn("REQ-001: English", text)
            self.assertNotIn("REQ-001: Chinese", text)
            self.assertIn("### BANK_V1 RISK SCENARIO PLAN", text)
            self.assertIn("SIMULATED NON-AUTHORITATIVE", text)
        self.assertTrue(any("Verified ReAct Evidence" in p["sdk"]["user_content"]
                            for p in extra),
                        "BANK_V1 Extra Repair lost ReAct evidence")

        base = run_dir / "bank_v1"
        ac_ref = json.loads((base / "ac_ref.json").read_text(encoding="utf-8"))
        self.assertTrue(ac_ref.get("cases"), ac_ref)
        for case_id, entry in ac_ref["cases"].items():
            self.assertIn(entry.get("requirement_id"),
                          {"REQ-001", "REQ-002"}, (case_id, entry))
            self.assertTrue(str(entry.get("ac_ref") or "").strip(),
                            (case_id, entry))
        identity = json.loads(
            (base / "ac_identity_check.json").read_text(encoding="utf-8"))
        self.assertEqual(identity.get("overall_status"), "AC_SOURCE_ALIGNED")
        self.assertFalse(identity.get("blocking"), identity)
        integrity = json.loads(
            (base / "enhancement_integrity_report.json").read_text(
                encoding="utf-8"))
        self.assertEqual(integrity.get("overall_status"), "PASS", integrity)
        validation = json.loads(
            (base / "final_validation.json").read_text(encoding="utf-8"))
        self.assertEqual(int((validation.get("counts") or {}).get("FAIL") or 0),
                         0, validation.get("counts"))
        self.assertEqual(validation.get("evidence_authority"),
                         "UPLOADED_REQUIREMENT_ONLY")
        coverage = json.loads(
            (base / "final_ac_coverage.json").read_text(encoding="utf-8"))
        for requirement in coverage.get("requirements") or []:
            self.assertTrue(requirement.get("formal_identity_valid"),
                            (requirement.get("requirement_id"), requirement))
            self.assertEqual(requirement.get("invalid_case_references"), [])
        context = json.loads(
            (base / "generator_context.json").read_text(encoding="utf-8"))
        attached = [b for b in (context.get("batches") or [])
                    if b.get("attached")]
        self.assertTrue(attached, context)
        self.assertTrue(any(int(b.get("bank_context_chars") or 0) > 0
                            for b in attached), attached)

        gate = json.loads(
            (run_dir / "final_pipeline_status.json").read_text(
                encoding="utf-8"))
        self.assertTrue(gate.get("pipeline_completed"), gate)
        self.assertFalse(gate.get("official_pass"), gate)
        self.assertIn(gate.get("gate_status"),
                      {"PASS", "NEEDS_REVIEW", "COMPLETED_WITH_GAPS",
                       "COMPLETED_WITH_REVIEW"}, gate)
        self.assertIn("validator", gate.get("checks") or {})
        self.assertIn("reviewer", gate.get("checks") or {})
        self.assertTrue(gate.get("blocking_reasons") is not None, gate)
        self.assertTrue((run_dir / "UAT_Final.xlsx").is_file())
        print("BANK_V1_REPAIR", {
            "selective_calls": len(selective),
            "extra_calls": len(extra),
            "rechecks": len(stages.get("Reviewer (Extra Repair recheck)") or []),
            "clause": "REQ-001: English",
            "bank_context": True,
            "react_evidence": True,
            "gate": gate.get("gate_status"),
            "pipeline_completed": gate.get("pipeline_completed"),
        })

    def _pair_events(self):
        """Pair each SDK call with the immediately preceding wrapper call."""
        pairs, pending = [], None
        for event in self._events:
            if event["kind"] == "wrapper":
                pending = event
            elif event["kind"] == "sdk":
                pairs.append({"wrapper": pending, "sdk": event})
                pending = None
        return pairs

    def test_selective_and_extra_repair_language_and_stage_attribution(self):
        run_dir = self._run_pipeline()
        manifest = json.loads(
            (run_dir / "experiment_config.json").read_text(encoding="utf-8"))
        languages = manifest.get("requirement_languages") or {}
        self.assertEqual(languages, {"REQ-001": "English", "REQ-002": "English"},
                         languages)
        from src.uat_chat.prompts import language_constraint
        clause = language_constraint(languages)

        pairs = self._pair_events()
        for pair in pairs:
            sdk = pair["sdk"]
            stack_prompt = pair["wrapper"]["prompt"] if pair["wrapper"] else sdk["user_content"]
            pair["stage"] = _classify(
                sdk["stack"], stack_prompt, None, sdk.get("joined_text", ""))
        by_stage = {}
        for pair in pairs:
            by_stage.setdefault(pair["stage"], []).append(pair)
        print("RAW_STAGE_COUNTS", {k: len(v) for k, v in sorted(by_stage.items())})
        for line in self._stdout.getvalue().splitlines():
            if ("Issue Escalation" in line or "IssueController" in line
                    or "OBSERVED_PASS" in line or "EARLY" in line):
                print("ESCALATION_TRACE", line[:400])

        # Selective Repair is exercised by the real pipeline here.  The
        # Extra Repair request is asserted deterministically by the dedicated
        # bridge test above (the production IssueController entry).
        selective = by_stage.get("Selective Repair") or []
        extra = by_stage.get("Extra Repair") or []
        self.assertGreaterEqual(len(selective), 1, by_stage)
        if not extra:
            print("PIPELINE_EXTRA_REPAIR_NOT_OBSERVED_THIS_RUN",
                  "| deterministic bridge test covers it")
        self.assertGreaterEqual(len(by_stage.get("Enhancement") or []), 1)
        self.assertGreaterEqual(len(by_stage.get("Generator") or []), 1)
        self.assertGreaterEqual(len(by_stage.get("Reviewer") or []), 2)
        self.assertNotIn("UNATTRIBUTED", by_stage, by_stage)
        # The two deterministic ReAct risk-planner calls are a tool loop, not
        # business case content; they are recorded but not language-wrapped.
        react = by_stage.get(
            "BANK_V1 ReAct tool loop (not business content)") or []
        for pair in react:
            self.assertIsNone(pair["wrapper"], "ReAct must not be language-wrapped")

        # Every business request passed through the wrapper and carries the
        # exact Requirement-language clause; UI language is never used.
        for pair in pairs:
            if pair["stage"] in (
                    "BANK_V1 ReAct tool loop (not business content)",
                    "UNATTRIBUTED"):
                continue
            wrapper = pair["wrapper"]
            self.assertIsNotNone(wrapper, pair["stage"])
            self.assertTrue(
                pair["sdk"]["user_content"].startswith(
                    wrapper["prompt"] + "\n\n" + wrapper["clause"]),
                f"{pair['stage']}: SDK request is not the language-wrapper output")
            self.assertEqual(wrapper["clause"], clause)
            self.assertIn("REQ-001: English", pair["sdk"]["user_content"])
            self.assertNotIn("REQ-001: Chinese", pair["sdk"]["user_content"])

        # Repair prompts are the same builder; assert the repair clause too.
        for pair in selective + extra:
            self.assertIn(clause, pair["sdk"]["user_content"])
            self.assertIn("UAT Selective Repair Batch",
                          pair["sdk"]["user_content"])
        if extra:
            self.assertTrue(
                any("Verified ReAct Evidence" in p["sdk"]["user_content"]
                    for p in extra),
                "Extra Repair did not receive ReAct evidence")

        # --- stage attribution against the pipeline audit log ---
        stdout = self._stdout.getvalue()
        audit_lines = re.findall(
            r"\[Pipeline Prompts\] ([^|\n]+?) actual request[^\n]*?"
            r"sha256\[:16\]=([0-9a-f]{16})[^\n]*?chars=(\d+)", stdout)
        audit_by_sha = {}
        for stage_name, sha16, chars in audit_lines:
            audit_by_sha.setdefault(sha16, []).append(
                (stage_name.strip(), int(chars)))
        # Every wrapper input is the audit client's input (audit wraps language).
        for pair in pairs:
            wrapper = pair["wrapper"]
            if wrapper is None:
                continue
            self.assertIn(wrapper["prompt_sha16"], audit_by_sha,
                          f"no pipeline audit line for {pair['stage']}")
            self.assertEqual(
                audit_by_sha[wrapper["prompt_sha16"]][0][1],
                len(wrapper["prompt"]))
        # The pipeline prints "Generator" for repair requests too: the audit
        # stage label alone cannot distinguish Selective/Extra Repair.
        for pair in selective + extra:
            audit_stage = audit_by_sha[pair["wrapper"]["prompt_sha16"]][0][0]
            self.assertEqual(audit_stage, "Generator")
        # The SDK log hash is over the joined system+user text, not the
        # pre-wrapper prompt hash; verify the exact relationship.
        log_text = self._log.read_text(encoding="utf-8")
        for pair in pairs:
            self.assertIn("SHA16=" + pair["sdk"]["joined_sha16"], log_text)
            if pair["wrapper"] is not None:
                self.assertNotEqual(pair["wrapper"]["prompt_sha16"],
                                    pair["sdk"]["joined_sha16"])
                # Audit hash = pre-wrapper prompt; SDK hash = system+skill+
                # schema+user, so they are expected to differ.

        # The Run still produced the real final Excel and gate.
        self.assertTrue((run_dir / "UAT_Final.xlsx").is_file())
        gate = json.loads((run_dir / "final_pipeline_status.json").read_text(
            encoding="utf-8"))
        self.assertIn(gate.get("gate_status"),
                      {"PASS", "NEEDS_REVIEW", "COMPLETED_WITH_GAPS",
                       "COMPLETED_WITH_REVIEW"}, gate)
        print("STAGE_ATTRIBUTION", {
            stage: len(items) for stage, items in sorted(by_stage.items())})
        print("SELECTIVE_CALLS", len(selective),
              "EXTRA_CALLS", len(extra),
              "UI_LANG", os.environ.get("UAT_UI_LANG"),
              "REQ_LANGS", languages)
        print("REPAIR_RUN_GATE", gate.get("gate_status"),
              "| UAT_Final.xlsx", (run_dir / "UAT_Final.xlsx").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
