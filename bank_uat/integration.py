"""Opt-in bridge for the user's existing Generator. Never touches H0-H5 by default."""
from __future__ import annotations
import json
import re
from pathlib import Path
from typing import Any
import hashlib
import dataclasses
from .planner import plan_requirements, select_generator_context
from .validation import validate_cases, extract_case_records

_TARGET_IDS_PATTERN = re.compile(r"TARGET_REQUIREMENT_IDS\s*=\s*(\[[^\n]*\])")


class BankV1RequiresSplit(RuntimeError):
    """Raised BEFORE an API call when the current Generator request cannot fit."""

    def __init__(self, reason: str, budget: dict):
        super().__init__("REQUIRES_SPLIT: " + str(reason))
        self.reason = str(reason)
        self.budget = dict(budget or {})


class BankV1BatchShouldSplit(RuntimeError):
    """The batch is safe to request but too coarse for BANK_V1 scenarios."""

    def __init__(self, reason: str, budget: dict):
        super().__init__("BANK_V1_BATCH_SHOULD_SPLIT: " + str(reason))
        self.reason = str(reason)
        self.budget = dict(budget or {})


class BankV1AcScopeError(RuntimeError):
    """Invalid AC scope, or base prompt still contains the full AC list."""

    def __init__(self, reason: str, detail: dict | None = None):
        super().__init__("BANK_V1_AC_SCOPE_ERROR: " + str(reason))
        self.reason = str(reason)
        self.detail = dict(detail or {})


def _generator_budget_limits() -> dict:
    """Reuse the existing AITestCaseGenerator prompt/workload constants."""
    from src.generation.ai_test_case_generator import AITestCaseGenerator
    return {
        "target_prompt_chars": int(AITestCaseGenerator.TARGET_PROMPT_CHARS),
        "hard_prompt_chars": int(AITestCaseGenerator.HARD_PROMPT_CHARS),
        "target_total_chars": int(AITestCaseGenerator.TARGET_TOTAL_WORKLOAD_CHARS),
        "chars_per_requirement": int(
            AITestCaseGenerator.ESTIMATED_OUTPUT_CHARS_PER_REQUIREMENT),
        "chars_per_ac": int(
            AITestCaseGenerator.ESTIMATED_OUTPUT_CHARS_PER_ACCEPTANCE_CRITERION),
    }


def _estimate_batch_output_chars(plan: dict, target_ids: list[str],
                                 limits: dict, ac_scope: dict | None = None) -> int:
    target_set = set(target_ids)
    total = 0
    for requirement in plan.get("requirements") or []:
        requirement_id = str(requirement.get("requirement_id") or "")
        if requirement_id not in target_set:
            continue
        if ac_scope and requirement_id in ac_scope:
            ac_count = len(ac_scope[requirement_id])
        else:
            ac_count = len(requirement.get("acceptance_criteria") or [])
        total += max(int(limits["chars_per_requirement"]),
                     ac_count * int(limits["chars_per_ac"]))
    return total


def _batch_target_ids(prompt: str):
    """Read the explicit target IDs already present in the Generator prompt.

    Returns None when the prompt has no batch metadata (legacy/direct callers),
    [] when metadata exists but is malformed, otherwise the deduplicated list.
    """
    match = _TARGET_IDS_PATTERN.search(str(prompt or ""))
    if not match:
        return None
    try:
        values = json.loads(match.group(1))
    except (ValueError, TypeError):
        return []
    if not isinstance(values, list):
        return []
    result = []
    seen = set()
    for value in values:
        requirement_id = str(value or "").strip()
        if requirement_id and requirement_id not in seen:
            seen.add(requirement_id)
            result.append(requirement_id)
    return result


def _json_after_marker(prompt: str, marker: str):
    """Decode the compact JSON value immediately following ``marker=``."""
    text = str(prompt or "")
    position = text.find(marker + "=")
    if position < 0:
        return None
    start = position + len(marker) + 1
    try:
        value, _ = json.JSONDecoder().raw_decode(text, start)
        return value
    except (ValueError, TypeError):
        return None


def _prompt_target_ac_count(prompt: str, parent_requirement_id: str):
    """Count ACs of the target Requirement in the actual base Prompt, if present."""
    target_requirements = _json_after_marker(prompt, "TARGET_REQUIREMENTS")
    if not isinstance(target_requirements, list):
        return None
    for item in target_requirements:
        if (isinstance(item, dict)
                and str(item.get("requirement_id") or "") == parent_requirement_id):
            acs = item.get("acceptance_criteria")
            return len(acs) if isinstance(acs, list) else 0
    return None


def _safe_save(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name("." + path.name + ".tmp")
    try:
        temp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def prepare_bank_v1(requirements: Any, *, run_dir: str | Path | None = None,
                    react_observations: list[dict] | None = None) -> dict:
    """Pure Python stage; no API call, no edits to original requirement data."""
    plan = plan_requirements(requirements, react_observations=react_observations)
    if run_dir is not None:
        _safe_save(Path(run_dir) / "bank_v1" / "scenario_plan.json", plan)
    # Per-scenario decision audit: output-only; no Generator prompt is edited.
    for req in plan.get("requirements", []):
        for item in req.get("scenario_candidates", []):
            source_excerpt = str(item.get('evidence_quote') or '').replace('\n', ' ')[:160]
            print(f"[BANK_V1][Planner][Scenario] {item.get('scenario_id')} "
                  f"| status={item.get('status')} | ac={item.get('acceptance_criterion_id') or 'UNLABELED'} "
                  f"| reason={item.get('status_reason', '')} | source_quote={source_excerpt or 'NONE'}", flush=True)
    return plan


def save_bank_v1_json(path: str | Path, payload: dict) -> None:
    """Save an independent sidecar; never overwrite original UAT JSON/Excel."""
    _safe_save(Path(path), payload)


def bank_v1_case_records(cases: Any) -> list[dict]:
    """Convert existing Case model instances for evidence checks without modifying them."""
    normalized = []
    for case in cases or []:
        if isinstance(case, dict):
            normalized.append(dict(case))
        elif dataclasses.is_dataclass(case) and not isinstance(case, type):
            normalized.append(dataclasses.asdict(case))
        elif callable(getattr(case, 'model_dump', None)):
            normalized.append(case.model_dump())
        elif callable(getattr(case, 'to_dict', None)):
            normalized.append(case.to_dict())
        else:
            fields = ('test_case_id', 'requirement_id', 'scenario', 'preconditions',
                      'test_data', 'test_steps', 'expected_result', 'test_type', 'priority',
                      'risk_id', 'evidence_quote')
            item = {k: getattr(case, k) for k in fields if hasattr(case, k)}
            if not item:
                raise ValueError('Unknown TestCase representation; cannot validate safely.')
            normalized.append(item)
    return normalized


class BankV1AuditClient:
    """Read-only runtime prompt provenance for Requirement Enhancement calls."""
    def __init__(self, client, stage):
        self._client = client
        self.stage = stage

    @property
    def timeout(self):
        return self._client.timeout

    @timeout.setter
    def timeout(self, value):
        self._client.timeout = value

    def generate_structured(self, prompt, schema):
        data = str(prompt)
        print(f'[Pipeline Prompts] {self.stage} actual generate_structured: '
              f'sha256[:16]={hashlib.sha256(data.encode("utf-8")).hexdigest()[:16]} '
              f'| chars={len(data)} | runtime request', flush=True)
        return self._client.generate_structured(prompt, schema)

    def __getattr__(self, name):
        return getattr(self._client, name)


class BankV1GeneratorClient:
    """Same generate_structured interface as the existing clients.

    Wrap ONLY Generator's client. Reviewer, extraction and original CLI stay
    unchanged. BANK_V1 is a *separate experiment*, never silently called H2.
    """
    def __init__(self, client: Any, plan: dict, run_dir: str | Path | None = None):
        self._client = client
        self.plan = plan
        self.run_dir = Path(run_dir) if run_dir else None
        self._batch_scope = None

    def set_batch_scope(self, scope: dict | None) -> None:
        """Set explicit AC scope for the NEXT generate_structured call."""
        if scope is None:
            self._batch_scope = None
            return
        if not isinstance(scope, dict):
            raise BankV1AcScopeError("scope_must_be_object")
        parent = str(scope.get("parent_requirement_id") or "").strip()
        batch_id = str(scope.get("batch_id") or "").strip()
        indices = scope.get("original_ac_indices")
        if not parent or not batch_id:
            raise BankV1AcScopeError(
                "scope_requires_parent_requirement_id_and_batch_id")
        if not isinstance(indices, list) or not indices:
            raise BankV1AcScopeError("original_ac_indices_must_be_non_empty_list")
        normalized = []
        for value in indices:
            if isinstance(value, bool) or not isinstance(value, int):
                raise BankV1AcScopeError("original_ac_indices_must_be_integers")
            if value < 1:
                raise BankV1AcScopeError("original_ac_indices_are_1_based")
            if value in normalized:
                raise BankV1AcScopeError("duplicate_original_ac_index")
            normalized.append(value)
        self._batch_scope = {
            "parent_requirement_id": parent,
            "batch_id": batch_id,
            "original_ac_indices": normalized,
        }

    def clear_batch_scope(self) -> None:
        self._batch_scope = None

    @property
    def batch_scope(self):
        return dict(self._batch_scope) if self._batch_scope else None

    def __copy__(self):
        """Per-call clone for AC scope; never share mutable scope state."""
        clone = type(self)(self._client, self.plan, run_dir=self.run_dir)
        clone._batch_scope = (dict(self._batch_scope)
                              if self._batch_scope else None)
        clone.last_context_stats = dict(
            getattr(self, "last_context_stats", {}) or {})
        return clone

    @property
    def timeout(self):
        return self._client.timeout

    @timeout.setter
    def timeout(self, value):
        self._client.timeout = value

    def generate_structured(self, prompt: str, schema: dict) -> dict:
        stats = {}
        budget = {}
        requires_split = False
        batch_should_split = False
        split_reason = ""
        batch_split_reason = ""
        target_ids = _batch_target_ids(prompt)
        scope = self._batch_scope
        scope_info = {}
        ac_scope_map = None
        ac_scope_blocked = False
        if scope:
            parent = scope["parent_requirement_id"]
            if target_ids is None:
                raise BankV1AcScopeError(
                    "TARGET_REQUIREMENT_IDS_MISSING_FOR_AC_SCOPE")
            if target_ids != [parent]:
                raise BankV1AcScopeError(
                    "AC_SCOPE_TARGET_REQUIREMENT_MISMATCH",
                    {"parent_requirement_id": parent,
                     "target_requirement_ids": target_ids})
            requirement = next(
                (item for item in (self.plan.get("requirements") or [])
                 if str(item.get("requirement_id") or "") == parent), None)
            if requirement is None:
                raise BankV1AcScopeError(
                    "AC_SCOPE_REQUIREMENT_NOT_IN_PLAN",
                    {"parent_requirement_id": parent})
            total_acs = len(requirement.get("acceptance_criteria") or [])
            indices = sorted(scope["original_ac_indices"])
            invalid = [value for value in indices
                       if value < 1 or value > total_acs]
            if invalid:
                raise BankV1AcScopeError(
                    "AC_SCOPE_INDEX_OUT_OF_RANGE",
                    {"parent_requirement_id": parent,
                     "original_ac_indices": indices,
                     "invalid_indices": invalid,
                     "acceptance_criteria_count": total_acs})
            base_count = _prompt_target_ac_count(prompt, parent)
            if base_count is not None and base_count != len(indices):
                raise BankV1AcScopeError(
                    "BASE_PROMPT_AC_COUNT_DOES_NOT_MATCH_AC_SCOPE",
                    {"parent_requirement_id": parent,
                     "base_prompt_ac_count": base_count,
                     "scope_ac_count": len(indices),
                     "note": ("Only the BANK context can be filtered by this "
                              "wrapper; the base Prompt still contains the full "
                              "AC list.")})
            scope_info = {
                "parent_requirement_id": parent,
                "batch_id": scope["batch_id"],
                "original_ac_indices": indices,
                "base_prompt_ac_count": base_count,
                "base_prompt_ac_scope_applied": (
                    True if base_count == len(indices) else None),
                "execution_scope_status": (
                    "FULL_AC_SUBBATCH"
                    if base_count == len(indices)
                    else "BASE_PROMPT_SCOPE_UNVERIFIED"),
            }
            ac_scope_map = {parent: indices}
        try:
            # A real Generator prompt carries TARGET_REQUIREMENT_IDS. Use that
            # explicit batch metadata; never infer batch scope from prose.
            if target_ids is None:
                # Backward-compatible direct callers/tests with no batch metadata.
                selection = select_generator_context(self.plan)
                enriched = str(prompt) + selection["text"]
                prompt_mode = 'original_prompt_plus_BANK_V1_context'
                stats = {key: selection.get(key) for key in
                         ('chars', 'max_chars', 'selected', 'dropped',
                          'out_of_scope', 'target_requirement_ids',
                          'dropped_ids', 'by_requirement')}
                stats['budget_status'] = 'LEGACY_GLOBAL_NO_BATCH_METADATA'
                budget = {'base_prompt_chars': len(str(prompt))}
            else:
                limits = _generator_budget_limits()
                base_prompt_chars = len(str(prompt))
                estimated_output_chars = _estimate_batch_output_chars(
                    self.plan, target_ids, limits, ac_scope=ac_scope_map)
                base_total_chars = base_prompt_chars + estimated_output_chars
                remaining_context_chars = max(0, min(
                    28000,
                    int(limits['target_prompt_chars']) - base_prompt_chars,
                    int(limits['hard_prompt_chars']) - base_prompt_chars,
                    int(limits['target_total_chars']) - base_total_chars,
                ))
                split_reasons = []
                if base_prompt_chars > int(limits['target_prompt_chars']):
                    split_reasons.append('BASE_PROMPT_EXCEEDS_TARGET_PROMPT')
                if base_prompt_chars > int(limits['hard_prompt_chars']):
                    split_reasons.append('BASE_PROMPT_EXCEEDS_HARD_LIMIT')
                if base_total_chars > int(limits['target_total_chars']):
                    split_reasons.append('BASE_PLUS_OUTPUT_EXCEEDS_TOTAL_WORKLOAD')
                budget = {
                    'base_prompt_chars': base_prompt_chars,
                    'estimated_output_chars': estimated_output_chars,
                    'base_total_chars': base_total_chars,
                    'target_prompt_chars': int(limits['target_prompt_chars']),
                    'hard_prompt_chars': int(limits['hard_prompt_chars']),
                    'target_total_chars': int(limits['target_total_chars']),
                    'remaining_context_chars': remaining_context_chars,
                    'requires_split': bool(split_reasons),
                    'split_reasons': split_reasons,
                }
                if split_reasons:
                    requires_split = True
                    split_reason = ','.join(split_reasons)
                    enriched = str(prompt)
                    prompt_mode = 'BANK_V1_REQUIRES_SPLIT'
                    target_set = set(target_ids)
                    dropped_ids = [
                        {'scenario_id': candidate.get('scenario_id', ''),
                         'requirement_id': req.get('requirement_id', ''),
                         'reason': 'REQUIRES_SPLIT_BUDGET'}
                        for req in self.plan.get('requirements') or []
                        if str(req.get('requirement_id') or '') in target_set
                        for candidate in req.get('scenario_candidates') or []
                    ]
                    out_of_scope = sum(
                        len(req.get('scenario_candidates') or [])
                        for req in self.plan.get('requirements') or []
                        if str(req.get('requirement_id') or '') not in target_set)
                    stats = {**budget,
                             'chars': 0,
                             'max_chars': remaining_context_chars,
                             'selected': 0,
                             'dropped': len(dropped_ids),
                             'out_of_scope': out_of_scope,
                             'target_requirement_ids': target_ids,
                             'too_large': True,
                             'too_large_reason': split_reason,
                             'dropped_ids': dropped_ids,
                             'budget_status': 'REQUIRES_SPLIT'}
                else:
                    selector_kwargs = {
                        "max_chars": remaining_context_chars,
                        "target_requirement_ids": target_ids,
                    }
                    if ac_scope_map:
                        selector_kwargs["target_ac_indices"] = ac_scope_map
                    selection = select_generator_context(
                        self.plan, **selector_kwargs)
                    stats = {key: selection.get(key) for key in
                             ('chars', 'max_chars', 'selected', 'dropped',
                              'out_of_scope', 'out_of_scope_ac',
                              'requirement_level_unassigned',
                              'requirement_level_unassigned_ids',
                              'ambiguous_ac_attribution', 'target_ac_scope',
                              'target_requirement_ids',
                              'unknown_target_requirement_ids', 'too_large',
                              'too_large_reason', 'dropped_ids', 'selected_ids',
                              'by_requirement')}
                    stats.update(budget)
                    if scope_info:
                        stats["ac_scope"] = scope_info
                        stats["execution_scope_status"] = scope_info[
                            "execution_scope_status"]
                        stats["base_prompt_ac_scope_applied"] = scope_info[
                            "base_prompt_ac_scope_applied"]
                    if selection.get('too_large'):
                        if scope_info:
                            ac_scope_blocked = True
                            enriched = str(prompt)
                            prompt_mode = 'BANK_V1_AC_SCOPE_TOO_LARGE'
                            stats['budget_status'] = 'AC_SCOPE_TOO_LARGE'
                            stats['too_large'] = True
                            stats['too_large_reason'] = (
                                "AC_SCOPE_CONTEXT_TOO_LARGE:"
                                + str(selection.get("too_large_reason") or ""))
                            stats['ac_scope'] = scope_info
                            stats['execution_scope_status'] = scope_info[
                                "execution_scope_status"]
                            print('[BANK_V1][Generator] AC-scoped BANK context '
                                  'does not fit; no API call: '
                                  f'{selection.get("too_large_reason")} | '
                                  f'scope={scope_info["original_ac_indices"]}',
                                  flush=True)
                        else:
                            # BANK target ACs do not fit the remaining budget.
                            # The original target Requirement/AC still exists in
                            # the base Generator prompt, so skip only the
                            # optional BANK context; do not call a truncated
                            # request.
                            enriched = str(prompt)
                            prompt_mode = 'BANK_V1_CONTEXT_SKIPPED_TOO_LARGE'
                            stats['chars'] = 0
                            stats['max_chars'] = remaining_context_chars
                            stats['budget_status'] = 'CONTEXT_SKIPPED_TOO_LARGE'
                            print('[BANK_V1][Generator] WARNING: BANK_V1 context '
                                  'skipped by total budget: '
                                  f'{selection.get("too_large_reason")} | '
                                  f'remaining={remaining_context_chars} | '
                                  f'targets={target_ids}', flush=True)
                    else:
                        enriched = str(prompt) + selection["text"]
                        prompt_mode = (
                            'original_prompt_plus_BANK_V1_AC_SCOPE_CONTEXT'
                            if scope_info else
                            'original_prompt_plus_BANK_V1_context')
                        stats['budget_status'] = 'OK'
                        stats['final_input_chars'] = len(enriched)
                        stats['final_total_chars'] = (
                            len(enriched) + estimated_output_chars)
                        if scope_info:
                            stats['ac_scope'] = scope_info
                            stats['execution_scope_status'] = scope_info[
                                "execution_scope_status"]
                            stats['base_prompt_ac_scope_applied'] = (
                                scope_info["base_prompt_ac_scope_applied"])
                        print('[BANK_V1][Generator] context attached: '
                              f'base={base_prompt_chars} + bank={selection["chars"]} '
                              f'= {len(enriched)} | output~{estimated_output_chars} '
                              f'| total~{len(enriched) + estimated_output_chars} '
                              f'| selected={selection["selected"]} '
                              f'| dropped={selection["dropped"]} '
                              f'| out_of_scope={selection.get("out_of_scope", 0)} '
                              f'| ac_out_of_scope={selection.get("out_of_scope_ac", 0)} '
                              f'| targets={target_ids}', flush=True)
                        # Defensive post-check: never send a request that
                        # exceeds the same budget used to size the context.
                        if (len(enriched) > int(limits['hard_prompt_chars'])
                                or len(enriched) > int(limits['target_prompt_chars'])
                                or len(enriched) + estimated_output_chars
                                > int(limits['target_total_chars'])):
                            requires_split = True
                            split_reason = 'BANK_CONTEXT_PUSHED_REQUEST_OVER_BUDGET'
                            enriched = str(prompt)
                            prompt_mode = 'BANK_V1_REQUIRES_SPLIT'
                            stats['budget_status'] = 'REQUIRES_SPLIT'
                            stats['chars'] = 0
                            stats['too_large'] = True
                            stats['too_large_reason'] = split_reason
        except ValueError as exc:
            # Only a policy violation (missing REQUIREMENT_WINS guarantee) can
            # reach here; the budget is enforced by selection, not by an
            # exception, so a large plan no longer loses the whole context.
            enriched = str(prompt)
            prompt_mode = 'BANK_V1_CONTEXT_SKIPPED_POLICY'
            stats['budget_status'] = 'CONTEXT_SKIPPED_POLICY'
            print('[BANK_V1][Generator] WARNING: risk context not attached:',
                  str(exc), flush=True)
        if scope_info:
            stats.setdefault('ac_scope', scope_info)
            stats.setdefault('execution_scope_status',
                             scope_info["execution_scope_status"])
            stats.setdefault('base_prompt_ac_scope_applied',
                             scope_info["base_prompt_ac_scope_applied"])
        if target_ids is not None and stats.get('estimated_output_chars') is not None:
            stats['final_input_chars'] = len(enriched)
            stats['final_total_chars'] = (len(enriched)
                                          + int(stats['estimated_output_chars']))
        if (target_ids is not None and not requires_split
                and len(target_ids) > 1):
            dropped_supported = [
                item for item in (stats.get('dropped_ids') or [])
                if str(item.get('status') or '').upper() == 'SUPPORTED'
            ]
            if dropped_supported:
                # The request itself is safe, but the batch is too coarse for
                # its SUPPORTED BANK_V1 scenarios. Let the existing Adaptive
                # Batch recursion halve it and re-estimate from scratch.
                batch_should_split = True
                batch_split_reason = (
                    'BANK_CONTEXT_SUPPORTED_SCENARIOS_DROPPED')
                target_set = set(target_ids)
                all_target_candidates = [
                    {'scenario_id': candidate.get('scenario_id', ''),
                     'requirement_id': req.get('requirement_id', ''),
                     'status': candidate.get('status', ''),
                     'reason': 'BATCH_SHOULD_SPLIT_NOT_SENT'}
                    for req in self.plan.get('requirements') or []
                    if str(req.get('requirement_id') or '') in target_set
                    for candidate in req.get('scenario_candidates') or []
                ]
                stats['selected'] = 0
                stats['selected_ids'] = []
                stats['dropped'] = len(all_target_candidates)
                stats['dropped_ids'] = all_target_candidates
                stats['dropped_supported'] = len(dropped_supported)
                stats['chars'] = 0
                stats['too_large'] = True
                stats['too_large_reason'] = batch_split_reason
                stats['budget_status'] = 'BATCH_SHOULD_SPLIT'
                stats['split_reason'] = batch_split_reason
                enriched = str(prompt)
                prompt_mode = 'BANK_V1_BATCH_SHOULD_SPLIT'
                stats['final_input_chars'] = len(enriched)
                stats['final_total_chars'] = (
                    len(enriched) + int(stats['estimated_output_chars']))
                print('[BANK_V1][Generator] batch requires split: '
                      f'{batch_split_reason} | supported_dropped='
                      f'{len(dropped_supported)} | targets={target_ids}',
                      flush=True)
        self.last_context_stats = dict(stats)
        request_sha = hashlib.sha256(enriched.encode('utf-8')).hexdigest()
        if requires_split or batch_should_split or ac_scope_blocked:
            print('[Pipeline Prompts] Generator request blocked before API: '
                  f'chars={len(enriched)} | {prompt_mode}', flush=True)
        else:
            print('[Pipeline Prompts] Generator actual request: '
                  f'sha256[:16]={request_sha[:16]} '
                  f'| chars={len(enriched)} | {prompt_mode}', flush=True)
        if self.run_dir is not None:
            try:
                audit_path = self.run_dir / 'bank_v1' / 'generator_context.json'
                audit = {}
                if audit_path.is_file():
                    try:
                        audit = json.loads(audit_path.read_text(encoding='utf-8'))
                    except (OSError, ValueError):
                        audit = {}
                batches = list(audit.get('batches') or [])
                batches.append({
                    'attached': prompt_mode in (
                        'original_prompt_plus_BANK_V1_context',
                        'original_prompt_plus_BANK_V1_AC_SCOPE_CONTEXT'),
                    'prompt_mode': prompt_mode,
                    'prompt_sha256': request_sha,
                    'request_chars': len(enriched),
                    'base_prompt_chars': len(str(prompt)),
                    'base_prompt_preserved': enriched.startswith(str(prompt)),
                    'target_requirement_ids': stats.get('target_requirement_ids'),
                    'ac_scope': stats.get('ac_scope'),
                    'execution_scope_status': stats.get(
                        'execution_scope_status'),
                    'base_prompt_ac_scope_applied': stats.get(
                        'base_prompt_ac_scope_applied'),
                    'selected': stats.get('selected'),
                    'dropped': stats.get('dropped'),
                    'out_of_scope': stats.get('out_of_scope'),
                    'out_of_scope_ac': stats.get('out_of_scope_ac'),
                    'requirement_level_unassigned': stats.get(
                        'requirement_level_unassigned'),
                    'unassigned_ids': stats.get(
                        'requirement_level_unassigned_ids'),
                    'too_large': stats.get('too_large'),
                    'too_large_reason': stats.get('too_large_reason'),
                    'dropped_ids': stats.get('dropped_ids'),
                    'selected_ids': stats.get('selected_ids'),
                    'budget_status': stats.get('budget_status'),
                    'base_prompt_chars': stats.get('base_prompt_chars'),
                    'bank_context_chars': stats.get('chars'),
                    'final_input_chars': len(enriched),
                    'estimated_output_chars': stats.get('estimated_output_chars'),
                    'estimated_total_chars': stats.get('final_total_chars'),
                    'remaining_context_chars': stats.get('remaining_context_chars'),
                    'requires_split': requires_split,
                    'split_reason': split_reason,
                    'batch_should_split': batch_should_split,
                    'batch_split_reason': batch_split_reason,
                    'ac_scope_blocked': ac_scope_blocked,
                    'api_precheck_blocked': bool(
                        requires_split or batch_should_split or ac_scope_blocked),
                    'context': stats,
                })
                _safe_save(audit_path, {
                    'schema_version': 'BANK_V1_GENERATOR_CONTEXT_V4',
                    'context_policy': 'PER_BATCH_TARGET_AND_AC_SCOPE_TOTAL_BUDGET',
                    'plan_candidates': sum(len(req.get('scenario_candidates') or [])
                                           for req in self.plan.get('requirements', [])),
                    'batches': batches[-50:],
                })
            except OSError as exc:
                print('[BANK_V1][Generator] context audit unavailable:',
                      type(exc).__name__, flush=True)
        if requires_split:
            raise BankV1RequiresSplit(split_reason, stats)
        if batch_should_split:
            raise BankV1BatchShouldSplit(batch_split_reason, stats)
        if ac_scope_blocked:
            raise BankV1RequiresSplit("AC_SCOPE_CONTEXT_TOO_LARGE", stats)
        result = self._client.generate_structured(enriched, schema)
        # Preserve the exact original Generator output, including Schema.
        # Report-only checks must never change a Case or retry it secretly.
        if self.run_dir is not None:
            try:
                raw_reqs = [{"requirement_id": item["requirement_id"],
                             "description": item["source_text"]}
                            for item in self.plan["requirements"]]
                report = validate_cases(raw_reqs, extract_case_records(result))
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                report = {"status": "NOT_APPLICABLE", "reason": str(exc)}
            try:
                # Independent, Run-local evidence sidecars; never change result.
                _safe_save(self.run_dir / "bank_v1" / "latest_generator_check.json", report)
                batch_key = hashlib.sha256(str(prompt).encode("utf-8")).hexdigest()[:16]
                _safe_save(self.run_dir / "bank_v1" / "generator_batch_checks" /
                           ("batch_" + batch_key + ".json"), report)
            except OSError as exc:
                print('[BANK_V1][Validator] Cannot save per-batch report:', type(exc).__name__, flush=True)
            print('[BANK_V1][Validator] Per-batch:', report.get('counts', report.get('status')), flush=True)
            for row in report.get('case_results', []):
                evidence = row.get('evidence') or {}
                source_excerpt = str(evidence.get('evidence_quote') or
                                     evidence.get('candidate_quote') or '').replace('\n', ' ')[:160]
                print(f"[BANK_V1][Evidence][Case] id={row.get('case_id')} "
                      f"| requirement={row.get('requirement_id')} "
                      f"| status={row.get('status')} "
                      f"| ac={row.get('acceptance_criterion_id') or 'UNLABELED'} "
                      f"| provenance={row.get('evidence_provenance') or 'UNKNOWN'} "
                      f"| reason={str(row.get('validation_reason', ''))[:230]} "
                      f"| source_quote={source_excerpt or 'NONE'}", flush=True)
        return result

    def __getattr__(self, name):
        return getattr(self._client, name)


class BankV1ReviewerClient:
    """Optional independent Reviewer context: use deterministic report as hints.

    The original Reviewer schema and repair policy stay unchanged.
    """
    def __init__(self, client: Any, run_dir: str | Path):
        self._client = client
        self.run_dir = Path(run_dir)

    @property
    def timeout(self):
        return self._client.timeout

    @timeout.setter
    def timeout(self, value):
        self._client.timeout = value

    def generate_structured(self, prompt: str, schema: dict) -> dict:
        report_path = self.run_dir / "bank_v1" / "latest_generator_check.json"
        if report_path.is_file():
            report = json.loads(report_path.read_text(encoding="utf-8"))
            # Reviewer still independently judges other business issues; these
            # reports are deterministic signals, not a replacement for review.
            # Keep the original Reviewer prompt contract despite the expanded
            # audit sidecar; new quotes/scores must NOT enter Reviewer prompts.
            legacy_report = {
                             "rule_engine": "BANK_V1_DETERMINISTIC_V1",
                             "disclaimer": "PASS 仅表示通过本模块已实现的确定性检查，并非中国银行业务验收通过。",
                             "counts": report.get("counts", {}),
                             "case_results": [
                                 {key: item.get(key) for key in
                                  ("case_id", "requirement_id", "status", "violations", "notes", "checked_amount")}
                                 for item in report.get("case_results", [])]}
            additions = json.dumps(legacy_report, ensure_ascii=False, separators=(",", ":"))
            if len(additions) > 15000:
                summary = {"counts": report.get("counts", {}),
                           "important_findings": [item for item in report.get("case_results", [])
                                                  if item.get("status") == "FAIL"][:30],
                           "truncated": True,
                           "message": "Detailed findings are saved in latest_generator_check.json"}
                additions = json.dumps(summary, ensure_ascii=False, separators=(",", ":"))
            prompt = (str(prompt) + "\n\nBANK_V1_DETERMINISTIC_VALIDATION=" + additions
                      + "\nThis report covers the most recent Generator batch, not necessarily every case in the Run. "
                      + "Check reported FAIL items. NEEDS_EVIDENCE is not an automatic reject; "
                        "request evidence or human review. Respect the original Reviewer Schema.")
            print('[BANK_V1][Reviewer] Deterministic report included in this Reviewer request', flush=True)
        print('[Pipeline Prompts] Reviewer actual request: '
              f'sha256[:16]={hashlib.sha256(str(prompt).encode("utf-8")).hexdigest()[:16]} '
              f'| chars={len(str(prompt))} | dynamic_review_prompt', flush=True)
        return self._client.generate_structured(prompt, schema)

    def __getattr__(self, name):
        return getattr(self._client, name)
