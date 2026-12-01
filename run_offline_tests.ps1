param(
    [ValidateSet('list', 'requirement', 'pipeline', 'bank', 'react', 'direct_api',
                 'codebuddy', 'ai_chat', 'v2', 'workspace', 'concurrency',
                 'scoring', 'all')]
    [string]$Group = 'list',
    [string]$File = '',
    [switch]$All,
    [switch]$ListOnly
)

$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$Python = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path $Python)) {
    throw "Python venv not found: $Python"
}

function Get-GroupNames([string]$Name) {
    switch ($Name) {
        'requirement' { return @('test_ac_*.py','test_ai_main_coverage_integration.py','test_ai_main_formal_ac_e2e.py','test_bank_ac_scope_context.py','test_clarification_*.py','test_coverage_feedback.py','test_dual_path_clarification.py','test_enhancement_integrity.py','test_formal_evidence.py','test_gap_kind_flow.py','test_generator_ac_scope.py','test_multi_requirement_extraction.py','test_optional_clarification_*.py','test_preflight_*.py','test_repair_ac_coverage.py') }
        'pipeline' { return @('test_ai_main_*.py','test_batch_scoped_context.py','test_budget_aware_batching.py','test_controlled_candidate_source_integrity.py','test_dual_path_pipeline_e2e.py','test_excel_baseline.py','test_fallback_pipeline_e2e.py','test_final_gate.py','test_generation_*.py','test_generator_*.py','test_governed_repair_*.py','test_graph_*.py','test_issue_repair_*.py','test_new_run_v1_acceptance.py','test_parent_checkpoint_compatibility.py','test_repair_history_escalation.py','test_repair_review_audit.py','test_resume_unfinished_task.py','test_safe_fallback_both_runs.py') }
        'bank' { return @('test_bank_ai_security_basics.py','test_bank_v1.py','test_bankv1_formal_ac_worker.py','test_repair_loop_controller.py','test_chat_review_replay_security.py','test_cross_run_and_claim_trace.py','test_early_issue_escalation.py','test_issue_controller_full_integration.py','test_issue_request_budget.py','test_language_wiring_local_reviewer.py','test_reviewer_issue_schema.py') }
        'react' { return @('test_react_beyond_three_tools.py','test_bank_v1.py','test_bank_ai_security_basics.py') }
        'direct_api' { return @('test_ai_main_direct_client_e2e.py','test_direct_api_budget.py','test_endpoint_fallback.py') }
        'codebuddy' { return @('test_ai_main_codebuddy_client_e2e.py','test_codebuddy_skill_wiring.py','test_skill_loader.py') }
        'ai_chat' { return @('test_chat_*.py','test_demo_assistant.py','test_language_wiring_*.py') }
        'v2' { return @('__TESTS_V2__') }
        'workspace' { return @('test_app_run_id_lifecycle.py','test_history_full_workspace.py','test_history_panel_state.py','test_human_supplement_auto_apply.py','test_workspace_persistence.py') }
        'concurrency' { return @('test_atomic_write.py','test_concurrency_identity_capacity.py','test_formal_stop_api.py','test_resume_unfinished_task.py','test_stop_all_resume_integration.py','__TESTS_V2__') }
        'scoring' { return @('test_scoring_worker_offline.py') }
        'all' { return @('*') }
        default { throw "Unknown group: $Name" }
    }
}

function Resolve-TestFiles([string]$Name) {
    $result = @()
    foreach ($pattern in (Get-GroupNames $Name)) {
        if ($pattern -eq '__TESTS_V2__') {
            $result += @(Get-ChildItem (Join-Path $Root 'tests_v2') -Filter 'test_*.py' -File)
        } elseif ($Name -eq 'all') {
            $result += @(Get-ChildItem (Join-Path $Root 'tests') -Filter 'test_*.py' -File |
                Where-Object { $_.Name -notmatch 'real_llm' })
        } else {
            $result += @(Get-ChildItem (Join-Path $Root 'tests') -Filter $pattern -File)
        }
    }
    $result | Sort-Object FullName -Unique
}

if ($ListOnly -or ($Group -eq 'list' -and -not $File)) {
    Write-Host 'Offline test groups (no test is started by this listing):'
    foreach ($name in @('requirement','pipeline','bank','react','direct_api','codebuddy',
                        'ai_chat','v2','workspace','concurrency','scoring')) {
        $files = @(Resolve-TestFiles $name)
        Write-Host ("  {0,-12} {1,3} file(s)" -f $name, $files.Count)
    }
    Write-Host ''
    Write-Host 'Run one group:  .\run_offline_tests.ps1 -Group react'
    Write-Host 'Run one file:   .\run_offline_tests.ps1 -File tests/test_react_beyond_three_tools.py'
    Write-Host 'Run all:        .\run_offline_tests.ps1 -All'
    Write-Host 'Default is list-only; no complete pipeline or model call is started.'
    exit 0
}

if ($Group -eq 'all' -and -not $All) {
    throw 'Running all tests requires the explicit -All switch.'
}

$files = @()
if ($File) {
    $candidate = [System.IO.Path]::GetFullPath((Join-Path $Root $File))
    $testsRoot = [System.IO.Path]::GetFullPath((Join-Path $Root 'tests'))
    $testsV2Root = [System.IO.Path]::GetFullPath((Join-Path $Root 'tests_v2'))
    if (-not ($candidate.StartsWith($testsRoot) -or $candidate.StartsWith($testsV2Root)) -or
        -not (Test-Path $candidate)) {
        throw "Test file must exist under tests/ or tests_v2/: $File"
    }
    if ((Split-Path $candidate -Leaf) -match 'real_llm') {
        throw 'Real-LLM tests are excluded from the offline runner.'
    }
    $files = @(Get-Item $candidate)
} else {
    $files = @(Resolve-TestFiles $Group)
}
if ($files.Count -eq 0) {
    throw "No tests matched the requested group/file."
}

# Clean-clone support: materialize only small, synthetic Run fixtures derived
# from the retained two-requirement document. Historical archives are untouched.
$fixtureScript = Join-Path $Root 'tests\prepare_offline_fixtures.py'
if (Test-Path $fixtureScript) {
    & $Python $fixtureScript | Out-Null
}

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$resultDir = Join-Path $Root "test_artifacts\offline\run_$stamp"
New-Item -ItemType Directory -Force -Path $resultDir | Out-Null
$summary = Join-Path $resultDir 'summary.txt'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:UAT_OFFLINE_TESTS = '1'
$failures = 0
"Offline test run $stamp" | Tee-Object -FilePath $summary
"Python: $Python" | Tee-Object -FilePath $summary -Append
"Files: $($files.Count)" | Tee-Object -FilePath $summary -Append

foreach ($testFile in $files) {
    $relative = Resolve-Path -Relative $testFile.FullName
    "`n=== $relative" | Tee-Object -FilePath $summary -Append
    $isV2 = $testFile.FullName.StartsWith((Join-Path $Root 'tests_v2'))
    $start = if ($isV2) { Join-Path $Root 'tests_v2' } else { Join-Path $Root 'tests' }
    $name = $testFile.Name
    if ($testFile.Extension -eq '.mjs') {
        $node = Get-Command node -ErrorAction SilentlyContinue
        if (-not $node) { throw 'Node.js is required for frontend .mjs tests.' }
        $output = & node --experimental-strip-types $testFile.FullName 2>&1
        $code = $LASTEXITCODE
    } else {
        $output = & $Python -B -m unittest discover -s $start -p $name -v 2>&1
        $code = $LASTEXITCODE
    }
    $output | Tee-Object -FilePath $summary -Append
    if ($code -ne 0) { $failures++ }
}
"`nRESULT: $($files.Count - $failures)/$($files.Count) files exited 0" | Tee-Object -FilePath $summary -Append
Write-Host "Saved result: $summary"
if ($failures -gt 0) { exit 1 }
exit 0


