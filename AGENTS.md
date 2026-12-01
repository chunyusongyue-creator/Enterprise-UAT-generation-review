# Bank AI UAT V2 — Project Rules

## Offline test retention (permanent policy)

This rule applies to every future task in this repository, not only the current
Session.

1. Any test created with real business, security, integration, concurrency,
   production-path or regression value MUST be saved under `tests/` or
   `tests_v2/` before the task ends.
2. Do not leave important tests only in `.tmp_test_*.py`, `tmp_test_*.py`,
   one-off shell commands, Python REPL or chat output.
3. Before deleting a temporary test, confirm:
   - the final test logic and all independent assertions are saved;
   - required fixtures/Fake SDK/Fake CLI are saved;
   - the exact run command is recorded;
   - the test index is updated.
4. Keep only the latest effective version of a test. Merge exact duplicates.
   Do not merge tests with different evidence layers or independent scenarios.
5. Update `docs/OFFLINE_TEST_INDEX.md` and
   `docs/OFFLINE_TEST_RECOVERY_REPORT.md` when tests are added, recovered or
   consolidated.
6. Record whether a result is PASS, PARTIAL, FAIL, NOT_TESTED or BLOCKED.
   Never turn an old PASS into a PASS for changed test code.
7. Tests that touch external models must use Fake SDK/Fake CLI and temporary
   directories. Never call real DeepSeek/Kimi/CodeBuddy from offline tests.
8. Never modify real Run history, real Excel/workspace, real `.env`, CodeBuddy
   configuration, bank knowledge or Skill source in tests.
9. Do not run the full regression by default. Use
   `run_offline_tests.ps1 -List`, then a specific group/file, or explicitly
   `-All`.
10. Do not delete formal tests merely because a refactor is inconvenient.
    Update only assertions that are genuinely obsolete and record why.

## Canonical test entry points

- Windows runner: `run_offline_tests.ps1`
- Test index: `docs/OFFLINE_TEST_INDEX.md`
- Recovery report: `docs/OFFLINE_TEST_RECOVERY_REPORT.md`
- Production parity report: `docs/V2_PRODUCTION_PARITY_REPORT.md`
- UI/test path parity matrix: `docs/PRODUCTION_TEST_PATH_PARITY.md`
- Unified acceptance ledger: `docs/OFFLINE_ACCEPTANCE_MASTER.md` (read before any test task; update after changes)

## UI / test path parity (permanent policy)

Any feature change or acceptance item MUST check the real React V2 operation
path, not only the Python backend/offline test:

1. UI control/event handler → API client → HTTP method/path/params →
   FastAPI router → production function → Scheduler/Worker/Agent → response
   fields → TypeScript type → UI state/display.
2. Offline tests must use the same production routers, functions, Task Context,
   Scheduler, Worker, Checkpoint and history readers; only the external model
   service and test directories may be replaced.
3. Record the parity result in `docs/PRODUCTION_TEST_PATH_PARITY.md` using:
   CODE_PATH_MATCH + OFFLINE_PASS / CODE_PATH_MATCH + NOT_TESTED / PARTIAL /
   MISMATCH / ONLINE_ACCEPTANCE_REQUIRED / USER_INTERACTION_REQUIRED /
   NOT_APPLICABLE.
4. If the backend response/state/parameter changes, check the React types,
   button conditions, error messages and download/export paths in the same task.
5. Backend PASS, API 200, TypeScript/Vite build PASS do not equal browser
   business PASS; mark browser results separately (`BROWSER_NOT_TESTED` when no
   isolated browser run was executed).
6. Do not add test-only business logic to production paths; every fix must be
   on the same code path used by normal production.

## Governed Repair Agent (permanent policy)

- Automatic Repair is owned by ONE unified three-round agent inside
  `src/graph/uat_workflow.py`; the deterministic authority is
  `bank_uat/governed_repair.py`.
- Never add a second automatic repair loop, a fourth business round, or an
  independent post-batch Extra Repair.  `UAT_ISSUE_REPAIR_EXECUTION_ENABLED`
  must never start automatic Repair outside the agent.
- Gate 1 / Gate 2 are Python.  No new gate LLM call may be introduced.  Reviewer
  prose is not authoritative business evidence; only uploaded Requirements,
  approved Clarifications/Formal AC and verified read-only tool observations can
  authorize a change.
- Do not fabricate `ORDINARY_REPAIR_EXHAUSTED`, `repair_executed`,
  `reviewer_rechecked`, Case versions or Formal Evidence.  A Case that was not
  authorized/repaired stays NOT_RUN.
- Any change to Gate/Reviewer/Repair/classification/artifacts must update
  `docs/GOVERNED_REPAIR_AGENT.md`, the Offline Acceptance Master Ledger and the
  real-Worker/API tests in the same task.

## Unified acceptance ledger (permanent policy)

- Read `docs/OFFLINE_ACCEPTANCE_MASTER.md` before starting any test/acceptance
  task.  Do not re-run items already marked PASS + CODE_PATH_MATCH when their
  production code, dependencies, config, API contract and frontend wiring are
  unchanged.
- If any of those changed, mark the affected ledger rows `RETEST_REQUIRED` and
  run only the necessary targeted regression.
- After any new feature, fix or test, update the master ledger together with
  `docs/OFFLINE_TEST_INDEX.md` and `docs/OFFLINE_TEST_RECOVERY_REPORT.md`.
- The master ledger is the unified acceptance entry point; the other documents
  remain the detailed evidence sources.

## Safety baseline

Offline tests must be safe by default: no real credentials, no real model
requests, no real history writes, no real worker concurrency, no browser E2E
unless explicitly requested and isolated.

## Token Efficiency Policy

These rules apply to all future development tasks in this repository. They do
not reduce production safety, Run isolation, checkpoint reliability or test
truthfulness.

1. Locate code primarily through filenames, ripgrep, function names and targeted
   line ranges. Do not read whole files or the whole repository without need.
2. Do not re-analyze, redevelop or re-test completed functionality that is not
   affected by the current change.
3. Prefer existing tests, Fixtures, Fake SDK and Fake CLI from
   `docs/OFFLINE_TEST_INDEX.md` instead of creating parallel test assets.
4. Do not re-read complete historical reports. Read only the sections relevant
   to the current task.
5. Save test output to local files; read only failures, key assertions and the
   result summary.
6. Share fixtures across related tests. Do not repeatedly execute a complete
   Pipeline when a smaller production-path scenario proves the change.
7. Do not run TypeScript checks or Vite builds when no frontend file changed.
8. Do not run unrelated tests. Never run the complete offline suite by default.
9. Implement actual production code first. Minimize repeated architecture
   analysis and long planning documents.
10. Final reports must contain only new changes, actual test results, evidence
    paths and remaining gaps.
11. Do not repeat already completed features or historical PASS results.
12. Permanently save tests with regression value; do not create equivalent
    duplicate tests for the same scenario.
13. Token optimization must never weaken production safety, Run isolation,
    checkpoint recovery reliability or test authenticity. Unverified work must
    remain `NOT_TESTED`, `BLOCKED` or `FAIL`; never mark it PASS.


