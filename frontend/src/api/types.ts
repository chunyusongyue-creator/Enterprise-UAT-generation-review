export type Language = "zh" | "en";

export interface LocalizedLabel {
  zh: string;
  en: string;
}

export interface PromptVersionOption {
  id: string;
  label: LocalizedLabel;
}

export interface ModelOption {
  id: string;
  label: LocalizedLabel;
  prompt_versions: PromptVersionOption[];
}

export interface BackendOption {
  id: string;
  label_zh: string;
  label_en: string;
  bank_v1: boolean;
  react: boolean;
  issue_agent: boolean;
}

export interface ConfigResponse {
  app: { version: string; name: string; mode: string; api_port_default: number };
  project: {
    ai_main_exists: boolean;
    streamlit_app_exists: boolean;
    runs_dir: string;
    frontend_built: boolean;
  };
  backends: BackendOption[];
  models: ModelOption[];
  default_scoring_model?: string;
  scoring_models: {
    id: string;
    label: LocalizedLabel;
    backend: string;
    available: boolean;
    unavailable_reason: string;
  }[];
  upload: { suffixes: string[]; max_mb: number };
  language: { default: Language; supported: Language[] };
  demonstration: { supported: boolean; note_zh: string; note_en: string };
  features: Record<string, boolean>;
  secrets: Record<string, boolean>;
  permissions: Record<string, unknown>;
  limits: { page_size_max: number; log_tail_max: number; upload_max_mb: number };
}

export interface HealthResponse {
  status: string;
  checks: Record<string, string | boolean>;
  project_root: string;
}

export interface RunItem {
  run_id: string;
  display_name?: string;
  folder_name: string;
  generated_at: string;
  status: "completed" | "failed" | "incomplete";
  status_reason: string;
  has_final_excel: boolean;
  has_manifest: boolean;
  has_chat: boolean;
  demo: boolean;
  model: string;
  backend: string;
  prompt_version: string;
  input_file_name: string;
  started_at: string;
  resumable: boolean;
  task_stage: string;
  final_size: number;
}

export interface RunListResponse {
  items: RunItem[];
  total: number;
  page: number;
  page_size: number;
  data_version: string;
}

export interface RunSummary {
  pipeline_completed?: boolean;
  final_pipeline_status?: string;
  graph_status?: string;
  requirement_count?: number;
  requirement_ids?: string[];
  initial_test_case_count?: number;
  final_test_case_count?: number;
  reviewer_status?: string;
  repair_batch_count?: number;
  final_coverage_rate?: number;
  initial_coverage_rate?: number;
  [key: string]: unknown;
}

export interface RequirementItem {
  requirement_id: string;
  title: string;
  description: string;
  acceptance_criteria: string[];
  priority: string;
  source: string;
}

export interface FileItem {
  name: string;
  size: number;
  modified: string;
}

export interface TaskItem {
  run_id: string;
  task_kind?: "generation" | "scoring";
  scoring_job_id?: string;
  status: "running" | "completed" | "failed" | "waiting" | "incomplete" | "queued"
    | "stopping" | "paused" | "resuming";
  stage: string;
  stage_label: string;
  percent: number;
  model: string;
  backend: string;
  prompt_version: string;
  bank_v1: boolean;
  react: boolean;
  input_name: string;
  updated_at: string;
  job: JobInfo | null;
  run: RunItem | null;
  clarification_pending: boolean;
  resumable: boolean;
  queue_position?: number;
  has_final_excel: boolean;
  failure: string;
  display_name?: string;
  active_elapsed_seconds?: number | null;
  wall_clock_seconds?: number | null;
  estimate?: {
    requirement_count?: number;
    estimate_seconds?: number | null;
    lower_seconds?: number | null;
    upper_seconds?: number | null;
    range_low?: string;
    range_high?: string;
    estimate_mode?: string;
    profile?: string;
    initial?: boolean;
  };
  stop_requested_at?: string;
  stop_reason?: string;
  paused?: boolean;
  execution_attempt?: number;
  checkpoint_status?: string;
}

export interface JobInfo {
  job_id: string;
  status: string;
  pid?: number | null;
  run_id?: string;
  input_name?: string;
  log_file?: string;
  config_file?: string;
  started_at?: string;
  finished_at?: string;
  return_code?: number | null;
}

export interface TaskListResponse {
  items: TaskItem[];
  total: number;
  page: number;
  page_size: number;
}

export interface TaskDetail extends TaskItem {
  task_context: Record<string, unknown>;
  questions: PreflightQuestion[];
  optional_suggestions: PreflightQuestion[];
  preflight: Record<string, unknown>;
  preflight_job_id: string;
  clarification_approved: boolean;
  log: LogResponse;
}

export interface PreflightQuestion {
  gap_id?: string;
  question_id?: string;
  requirement_id?: string;
  gap_type?: string;
  question: string;
  source_quote?: string;
  blocking?: boolean;
  classification?: string;
  classification_reason?: string;
  [key: string]: unknown;
}

export interface PreflightStatus {
  status: string;
  stage: string;
  payload: null | {
    blocking?: boolean;
    questions?: PreflightQuestion[];
    optional_suggestions?: PreflightQuestion[];
    all_questions?: PreflightQuestion[];
    requirements?: RequirementItem[];
    model_used?: boolean;
    model_error?: string;
    classification_status?: string;
    counts?: Record<string, unknown>;
  };
  questions: PreflightQuestion[];
  drafts?: Record<string, string>;
  error?: string;
}

export interface ClarificationResult {
  ok: boolean;
  decision: string;
  message: string;
  question_id?: string;
  rejected?: Record<string, unknown>[];
  clarification_path?: string;
}

export interface LogResponse {
  lines: string[];
  total_lines: number;
  next_offset?: number;
  total_bytes?: number;
  next_line: number;
  truncated: boolean;
  job_id?: string;
  status?: string;
  percent?: number;
  stage?: string;
}

export interface WorkspaceInfo {
  run_id: string;
  folder_name: string;
  status: string;
  model: string;
  backend: string;
  prompt_version: string;
  input_file_name: string;
  demo: boolean;
  has_final_excel: boolean;
  resumable: boolean;
  task_stage: string;
}

export interface WorkspacesResponse {
  client_id: string;
  language: Language;
  preferences: {
    backend: string;
    model: string;
    prompt_version: string;
    bank_v1: boolean;
    react: boolean;
    issue_agent: boolean;
  };
  viewing: WorkspaceInfo | null;
  editing: WorkspaceInfo | null;
  active_job: { run_id: string; status: string; job_id: string } | null;
  scheduler?: SchedulerSnapshot;
  running_count?: number;
  queued_count?: number;
  concurrency_limit?: number;
  models_blocked?: boolean;
  block_reason?: string;
  updated_at: string;
}

export interface SchedulerTask {
  run_id: string;
  status?: string;
  backend?: string;
  model?: string;
  prompt_version?: string;
  job_id?: string;
  launched_at?: string;
  queued_at?: string;
  position?: number;
  input_name?: string;
}

export interface SchedulerSnapshot {
  running: SchedulerTask[];
  queued: SchedulerTask[];
  running_count: number;
  queued_count: number;
  concurrency_limit: number;
  codebuddy_limit: number;
  models_blocked: boolean;
  task_time_limit_minutes: number;
}

export interface SystemStatus {
  control: {
    models_blocked: boolean;
    block_reason: string;
    stopped_at: string;
    concurrency_limit: number;
    codebuddy_limit: number;
    task_time_limit_minutes: number;
  };
  scheduler: SchedulerSnapshot;
  running_count: number;
  queued_count: number;
  concurrency_limit: number;
  codebuddy_limit: number;
  preflight_jobs: { run_id: string; stage: string; job_id: string }[];
  updated_at: string;
}

export interface MonitorResponse {
  health: Record<string, string | boolean>;
  control: SystemStatus["control"];
  tasks: SchedulerSnapshot;
  workers: Record<string, unknown>;
  model_usage: Record<string, unknown>;
  agent_stages: { run_id: string; stage: string }[];
  api_timings: Record<string, unknown>;
  exceptions: Record<string, unknown>;
  limits: Record<string, unknown>;
  unavailable: string[];
  generated_at: string;
}

export interface EstimateResponse {
  requirement_count: number;
  test_case_count: number | null;
  estimate_seconds: number | null;
  estimate_mode: string;
  estimate_basis: string;
  lower_seconds: number | null;
  upper_seconds: number | null;
  range_low: string;
  range_high: string;
  source: string;
}

export interface HumanCandidate {
  candidate_key: string;
  source_path: string;
  label: string;
  text: string;
  original_list_marker: string;
  decision: string;
  review_note: string;
  reviewed_at: string;
}

export interface HumanCandidateCase {
  case_id: string;
  requirement_id: string;
  candidates: HumanCandidate[];
}

export interface HumanCandidatesResponse {
  run_id: string;
  available: boolean;
  cases: HumanCandidateCase[];
  decisions: Record<string, unknown>[];
  source: string;
}

export interface AcAttributionItem {
  case_id: string;
  requirement_id: string;
  ac_ref: string;
  ac_reason: string;
  decision: string;
  review_note: string;
  reviewed_at: string;
}

export interface ReviewAnalysis {
  run_id: string;
  candidate_coverage: Record<string, unknown>;
  traceability: {
    requirement_id: string;
    title: string;
    acceptance_criteria: string[];
    case_ids: string[];
    confirmed_case_ids: string[];
    covered: boolean;
    confirmed_covered: boolean;
    human_ac_decisions?: Record<string, number>;
  }[];
  requirement_count: number;
  covered_requirements: number;
  confirmed_requirements: number;
  ac_effective_counts: Record<string, number>;
  human_decisions?: Record<string, number>;
  workspace_source: string;
  rows: number;
  review_status: string;
  validation_status: string;
}

export interface ScoringUpload {
  upload_id: string;
  kind: string;
  name: string;
  size: number;
  sha256: string;
  created_at: string;
}

export interface UploadOut {
  upload_id: string;
  name: string;
  size: number;
  sha256: string;
  created_at: string;
}

export interface CaseOperation {
  operation_id: string;
  seq?: number;
  run_id: string;
  case_id: string;
  requirement_id?: string;
  source: string;
  action: string;
  before_version?: number;
  after_version?: number;
  changed_fields: string[];
  before: Record<string, string>;
  after: Record<string, string>;
  at: string;
  undone: boolean;
  undone_at?: string;
  undo_operation_id?: string;
  undo_of?: string;
  revision_id?: number | null;
  legacy?: boolean;
  undoable?: boolean;
  detail?: string;
  user_input?: string;
  result_status?: string;
  proposal_id?: string;
}

export interface CaseItem {
  index: number;
  case_id: string;
  requirement_id: string;
  requirement_title: string;
  requirement_acs: string[];
  ac_ref: string;
  ac_reason: string;
  scenario: string;
  preconditions: string;
  test_data: string;
  steps: string;
  expected: string;
  test_type: string;
  priority: string;
  review_status: string;
  original_origin?: string;
  provenance?: string[];
  provenance_counts?: Record<string, number>;
  last_content_operation?: string;
  content_version?: number;
  ai_review_status?: string;
  ai_review_result?: string;
  human_review_status?: string;
  ai_review_version?: number;
  human_review_version?: number;
  ai_edit_allowed?: boolean;
  governed_classification?: "PASS" | "FALSE" | "NEED_HUMAN" | string;
  governed_classification_reason?: string;
  governed_rounds?: GovernedRepairCaseRound[];
  governed_not_run_rounds?: number[];
  final_case_version?: string;
  legal_version?: string;
  locked_pass_version?: string;
  governed_manual_review?: boolean;
  fields: Record<string, unknown>;
}

export interface CaseListResponse {
  run_id: string;
  items: CaseItem[];
  total: number;
  page: number;
  page_size: number;
  source: string;
  columns: string[];
  rows_hash: string;
  data_version: string;
  review: { latest_version: string; versions: number; editable: boolean };
}

export interface ReviewVersion {
  version: number;
  file: string;
  size: number;
  saved_at: string;
  changed_case_ids: string[];
  change_types: string[];
  parent_version: string;
  has_audit: boolean;
}

export interface Proposal {
  id: string;
  request_id: string;
  question: string;
  action: "add" | "edit" | "delete" | string;
  target_case_id: string;
  case: Record<string, unknown>;
  before: Record<string, unknown> | null;
  status: string;
  saved_case_id: string;
  saved_row: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
  _local_review: LocalReview | null;
  _review_trusted?: boolean;
  _review_trust_error?: string;
}

export interface LocalReview {
  decision?: string;
  python_status?: string;
  reasons?: string[];
  source_status?: string;
  official_pass?: boolean;
  reviewer?: { summary?: string; issues?: unknown } | null;
  validator?: Record<string, unknown> | null;
  draft_sha256?: string;
  repair_attempts?: number;
  repair_history?: Record<string, unknown>[];
  [key: string]: unknown;
}

export interface ChatData {
  run_id: string;
  available: boolean;
  messages: { role: string; content: string; created_at: string }[];
  proposals: Proposal[];
  events: { event_type: string; case_id: string; detail: string; created_at: string; proposal_id: string }[];
  intent_confirmation: null | { reason?: string; tasks?: ChatTask[]; user_text?: string };
  scope: Record<string, unknown>;
  manifest: {
    model: string;
    generator_prompt_version: string;
    llm_backend: string;
    demo_mode: boolean;
    available: boolean;
  };
  manifest_error?: string;
  workspace: { source: string; rows: number; rows_hash: string };
  read_only: boolean;
}

export interface ChatTask {
  action: string;
  target_case_id?: string;
  requirement_id?: string;
  text?: string;
}

export interface ChatOutcome {
  messages: string[];
  drafts: {
    proposal_id: string;
    action: string;
    target_case_id: string;
    case: Record<string, unknown>;
    local_review?: LocalReview | null;
  }[];
  completed: string[];
  failed: string[];
  needs_confirmation: null | { reason?: string; tasks?: ChatTask[] };
  rejected: unknown[];
}

export interface GovernedRepairCaseRound {
  round: number;
  status: string;
  validator_passed: boolean | null;
  validator_score?: number | null;
  reviewer_case_passed: boolean | null;
  version: string;
  reviewer_issue_count?: number | null;
}

export interface GovernedRepairCaseResult {
  case_id: string;
  requirement_id: string;
  classification: "PASS" | "FALSE" | "NEED_HUMAN" | string;
  classification_reason: string;
  rounds: GovernedRepairCaseRound[];
  repair_rounds_executed: number;
  max_rounds: number;
  locked_version: string;
  legal_version: string;
  final_version: string;
  final_case_version: string;
  manual_review: boolean;
  not_run_rounds: number[];
}

export interface GovernedRepairRound {
  round: number;
  status: string;
  batch_count: number;
  batch_size_config: number;
  batches: string[][];
  authorized_case_ids: string[];
  gates: Record<string, unknown>;
  repairs: Record<string, unknown>[];
}

export interface GovernedRepairClassification {
  schema_version?: string | null;
  counts: Record<string, number>;
  cases: GovernedRepairCaseResult[];
  excluded_cases: Record<string, unknown>[];
  rollbacks: Record<string, unknown>[];
  max_rounds: number;
}

export interface QualityResponse {
  run_id: string;
  pipeline_status: string;
  gate_status: string;
  pipeline_completed: boolean;
  disclaimer: string;
  blocking_reasons: Record<string, unknown>[];
  counts_v2: Record<string, number>;
  counts_v1: Record<string, number>;
  counts_evidence_v1: Record<string, number>;
  counts_v1_source: string;
  counts_evidence_v1_source: string;
  counts_v2_source: string;
  counts_v2_count_unit: string;
  counts_v2_evidence_layer: string;
  counts_initial: Record<string, number>;
  validator_cases: Record<string, unknown>[];
  validator_cases_initial: Record<string, unknown>[];
  coverage: {
    total_formal_acs: number | null;
    candidate_covered: number | null;
    candidate_uncovered: number | null;
    candidate_coverage_status: string | null;
    invalid_case_reference_count: number | null;
    technical_failure_ac_count: number | null;
    requirements: Record<string, unknown>[];
    raw_available: boolean;
  };
  reviewer: Record<string, unknown> & { available: boolean; counts: Record<string, unknown>; summary: string };
  evidence: { available: boolean; counts: Record<string, unknown>; items: unknown[] };
  repair: {
    available: boolean;
    records: unknown[];
    events?: unknown[];
    governed_repair_available?: boolean;
    classification?: GovernedRepairClassification;
    rounds?: GovernedRepairRound[];
    max_rounds?: number;
  };
  gaps: { available: boolean; counts: Record<string, unknown>; items: unknown[] };
  human_review: { available: boolean; data: Record<string, unknown> };
  integrity: { available: boolean; status: string };
  artifacts: Record<string, { available: boolean; file: string; truncated: boolean; size: number }>;
  raw: Record<string, unknown>;
  sources_read_only: boolean;
  model_calls_performed: number;
}

export interface ScoringOptions {
  independent: boolean;
  model_calls_performed: number;
  engine: string;
  dimensions: string[];
  note_zh: string;
  note_en: string;
  requirements: Record<string, boolean>;
}

export interface ScoringArtifact {
  name: string;
  size: number;
  modified: string;
}

export interface ScoringOutcome {
  run_id: string;
  score: Record<string, unknown>;
}
