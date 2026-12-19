/**
 * Typed /api/v1/ai/* client contracts covering Phase 1 (RAG), Phase 2 (Tools),
 * Phase 3 (Agent Workflows), and Phase 4 (LLM Evaluation & Observability).
 * Contracts align directly with backend Pydantic v2 schemas.
 */

import {
  ApiEnvelope,
  PaginatedResponse,
  requestJson,
} from './api';

// ============================================================================
// Phase 1: Hybrid RAG & Document-Level ABAC
// ============================================================================

export type RagSourceType =
  | 'invoice'
  | 'document'
  | 'vendor_customer'
  | 'accounting_policy'
  | 'reconciliation_case'
  | 'exception'
  | 'close_record'
  | 'audit_event';

export type PolicyCategory =
  | 'revenue_recognition'
  | 'expense_classification'
  | 'reconciliation_threshold'
  | 'close_procedure'
  | 'approval_matrix'
  | 'tax_compliance'
  | 'general';

export type SensitivityLevel = 'standard' | 'restricted' | 'confidential';

export interface RagCitationResponse {
  citation_id: string;
  chunk_id: string;
  rag_document_id: string;
  source_type: string;
  source_id: string;
  client_id: string | null;
  period_id: string | null;
  title: string;
  chunk_index: number;
  page_number: number | null;
  excerpt: string;
  sensitivity_level: string;
  lexical_score: number;
  dense_score: number;
  rrf_score: number;
  confidence_score: number;
  metadata: Record<string, unknown>;
}

export interface RagRetrieveResponse {
  query_hash: string;
  top_k: number;
  min_confidence: number;
  confidence_passed: boolean;
  top_score: number;
  citations: RagCitationResponse[];
  assembled_context: string;
  injection_signals: string[];
  latency_ms: number;
}

export interface RagAnswerResponse {
  insufficient_evidence: boolean;
  answer: string;
  verified_facts: string[];
  retrieved_evidence_citations: RagCitationResponse[];
  model_hypotheses: string[];
  provider_name: string;
  model_name: string;
  confidence_passed: boolean;
  top_score: number;
  injection_signals: string[];
}

export interface AccountingPolicyResponse {
  id: string;
  firm_id: string;
  client_id: string | null;
  policy_code: string;
  title: string;
  category: string;
  content_text: string;
  effective_from: string | null;
  effective_to: string | null;
  version: number;
  status: string;
  sensitivity_level: string;
  allowed_roles: string[];
  created_by_membership_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface RagIndexSyncResponse {
  indexed_count: number;
  skipped_unchanged_count: number;
  deleted_count: number;
  chunk_count: number;
  source_types_synced: string[];
}

export async function retrieveRagContext(payload: {
  query: string;
  top_k?: number;
  client_id?: string | null;
  period_id?: string | null;
  source_types?: RagSourceType[];
  min_confidence?: number;
  max_sensitivity?: SensitivityLevel;
}): Promise<RagRetrieveResponse> {
  const res = await requestJson<ApiEnvelope<RagRetrieveResponse>>('/ai/rag/retrieve', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  return res.data;
}

export async function answerRagQuery(payload: {
  query: string;
  top_k?: number;
  client_id?: string | null;
  period_id?: string | null;
  source_types?: RagSourceType[];
  min_confidence?: number;
}): Promise<RagAnswerResponse> {
  const res = await requestJson<ApiEnvelope<RagAnswerResponse>>('/ai/rag/answer', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  return res.data;
}

export async function fetchAccountingPolicies(params?: {
  client_id?: string;
  status?: string;
}): Promise<AccountingPolicyResponse[]> {
  const sp = new URLSearchParams();
  if (params?.client_id) sp.set('client_id', params.client_id);
  if (params?.status) sp.set('status', params.status);
  const qs = sp.toString();
  const res = await requestJson<ApiEnvelope<AccountingPolicyResponse[]>>(
    `/ai/rag/policies${qs ? `?${qs}` : ''}`
  );
  return res.data;
}

export async function createAccountingPolicy(payload: {
  client_id?: string | null;
  policy_code: string;
  title: string;
  category: PolicyCategory;
  content_text: string;
  sensitivity_level?: SensitivityLevel;
  allowed_roles?: string[];
}): Promise<AccountingPolicyResponse> {
  const res = await requestJson<ApiEnvelope<AccountingPolicyResponse>>('/ai/rag/policies', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  return res.data;
}

export async function syncRagIndex(payload?: {
  source_types?: RagSourceType[];
  client_id?: string | null;
  force?: boolean;
}): Promise<RagIndexSyncResponse> {
  const res = await requestJson<ApiEnvelope<RagIndexSyncResponse>>('/ai/rag/index/sync', {
    method: 'POST',
    body: JSON.stringify(payload ?? {}),
  });
  return res.data;
}

// ============================================================================
// Phase 2: Secure Tool Calling & HITL Approvals
// ============================================================================

export interface ToolDefinitionResponse {
  name: string;
  version: string;
  category: string;
  description: string;
  access_mode: 'read_only' | 'state_changing' | string;
  requires_human_approval: boolean;
  required_permissions: string[];
  approval_permissions: string[];
  timeout_seconds: number;
  max_retries: number;
  idempotent: boolean;
  actor_authorized: boolean;
  input_json_schema: Record<string, unknown>;
  output_json_schema: Record<string, unknown>;
}

export interface ToolInvokeResponse {
  execution_id: string;
  tool_name: string;
  tool_version: string;
  access_mode: string;
  status: string;
  output: Record<string, unknown>;
  approval_request_id: string | null;
  idempotent_replay: boolean;
  latency_ms: number;
  attempt_count: number;
}

export interface ValidatedToolProposalResponse {
  tool_name: string;
  tool_version: string;
  access_mode: string;
  requires_human_approval: boolean;
  validated_arguments: Record<string, unknown>;
  rationale: string;
}

export interface ToolProposeResponse {
  provider_name: string;
  model_name: string;
  proposals: ValidatedToolProposalResponse[];
  injection_signals: string[];
  latency_ms: number;
}

export interface ToolExecutionRecordResponse {
  id: string;
  firm_id: string;
  client_id: string | null;
  actor_membership_id: string | null;
  actor_user_id: string | null;
  tool_name: string;
  tool_version: string;
  access_mode: string;
  idempotency_key: string | null;
  request_hash: string;
  approval_request_id: string | null;
  proposal_source: string;
  input_summary: Record<string, unknown>;
  output_summary: Record<string, unknown>;
  status: string;
  error_code: string | null;
  error_detail: string | null;
  latency_ms: number;
  attempt_count: number;
  created_at: string;
}

export interface ToolApprovalRequestResponse {
  id: string;
  firm_id: string;
  client_id: string | null;
  requested_by_membership_id: string;
  tool_name: string;
  tool_version: string;
  action_payload: Record<string, unknown>;
  request_hash: string;
  rationale: string;
  evidence_refs: Array<Record<string, unknown>>;
  status: string;
  decided_by_membership_id: string | null;
  decision_notes: string | null;
  decided_at: string | null;
  executed_at: string | null;
  executed_tool_execution_id: string | null;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface ToolApprovalDecisionResponse {
  approval: ToolApprovalRequestResponse;
  execution: ToolInvokeResponse | null;
}

export async function fetchToolCatalog(): Promise<ToolDefinitionResponse[]> {
  const res = await requestJson<ApiEnvelope<ToolDefinitionResponse[]>>('/ai/tools');
  return res.data;
}

export async function proposeTools(payload: {
  objective: string;
  context_text?: string;
  client_id?: string | null;
}): Promise<ToolProposeResponse> {
  const res = await requestJson<ApiEnvelope<ToolProposeResponse>>('/ai/tools/propose', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  return res.data;
}

export async function invokeTool(
  toolName: string,
  payload: {
    tool_version?: string | null;
    arguments: Record<string, unknown>;
    approval_request_id?: string | null;
    rationale?: string | null;
  },
  idempotencyKey?: string
): Promise<ToolInvokeResponse & { idempotent_replay?: boolean }> {
  const headers: Record<string, string> = {};
  if (idempotencyKey) {
    headers['Idempotency-Key'] = idempotencyKey;
  }
  const res = await requestJson<ApiEnvelope<ToolInvokeResponse>>(
    `/ai/tools/${encodeURIComponent(toolName)}/invoke`,
    {
      method: 'POST',
      headers,
      body: JSON.stringify(payload),
    }
  );
  return {
    ...res.data,
    idempotent_replay: Boolean(res.meta?.idempotent_replay ?? res.data.idempotent_replay),
  };
}

export async function fetchToolExecutions(params?: {
  page?: number;
  page_size?: number;
  tool_name?: string;
  status?: string;
}): Promise<PaginatedResponse<ToolExecutionRecordResponse>> {
  const sp = new URLSearchParams();
  sp.set('page', String(params?.page ?? 1));
  sp.set('page_size', String(params?.page_size ?? 25));
  if (params?.tool_name) sp.set('tool_name', params.tool_name);
  if (params?.status) sp.set('status', params.status);
  return requestJson<PaginatedResponse<ToolExecutionRecordResponse>>(
    `/ai/tools/executions?${sp.toString()}`
  );
}

export async function fetchToolApprovals(params?: {
  page?: number;
  page_size?: number;
  status?: string;
}): Promise<PaginatedResponse<ToolApprovalRequestResponse>> {
  const sp = new URLSearchParams();
  sp.set('page', String(params?.page ?? 1));
  sp.set('page_size', String(params?.page_size ?? 25));
  if (params?.status) sp.set('status', params.status);
  return requestJson<PaginatedResponse<ToolApprovalRequestResponse>>(
    `/ai/tools/approvals?${sp.toString()}`
  );
}

export async function decideToolApproval(
  approvalId: string,
  payload: {
    decision: 'approved' | 'rejected';
    decision_notes?: string;
    execute_immediately?: boolean;
  }
): Promise<ToolApprovalDecisionResponse> {
  const res = await requestJson<ApiEnvelope<ToolApprovalDecisionResponse>>(
    `/ai/tools/approvals/${encodeURIComponent(approvalId)}/decide`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    }
  );
  return res.data;
}

// ============================================================================
// Phase 3: Agentic Workflows & Orchestration
// ============================================================================

export type WorkflowType =
  | 'financial_investigation'
  | 'reconciliation_investigation'
  | 'document_intelligence'
  | 'close_coordination';

export type WorkflowState =
  | 'queued'
  | 'gathering_evidence'
  | 'retrieving_knowledge'
  | 'analyzing'
  | 'recommending'
  | 'awaiting_approval'
  | 'executing_approved_action'
  | 'paused'
  | 'completed'
  | 'failed'
  | 'cancelled';

export interface AgentWorkflowStepResponse {
  id: string;
  firm_id: string;
  workflow_run_id: string;
  step_order: number;
  agent_name: string;
  from_state: string;
  to_state: string;
  status: string;
  tool_execution_ids: string[];
  model_provider: string | null;
  model_name: string | null;
  prompt_version: string | null;
  input_summary: Record<string, unknown>;
  output_summary: Record<string, unknown>;
  citations: Array<Record<string, unknown>>;
  token_usage: Record<string, unknown>;
  latency_ms: number;
  attempt_number: number;
  error_code: string | null;
  error_detail: string | null;
  created_at: string;
}

export interface AgentWorkflowRunResponse {
  id: string;
  firm_id: string;
  client_id: string;
  period_id: string | null;
  exception_id: string | null;
  document_id: string | null;
  reconciliation_run_id: string | null;
  workflow_type: WorkflowType;
  current_state: WorkflowState;
  idempotency_key: string;
  request_hash: string;
  initiated_by_membership_id: string;
  pending_approval_request_id: string | null;
  checkpoint_data: Record<string, unknown>;
  evidence_bundle: Record<string, unknown>;
  final_report: Record<string, unknown> | null;
  requires_human_approval: boolean;
  attempt_count: number;
  max_attempts: number;
  step_timeout_seconds: number;
  failure_code: string | NoneOrString;
  failure_reason: string | NoneOrString;
  version: number;
  started_at: string | null;
  paused_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

type NoneOrString = string | null;

export interface AgentWorkflowDetailResponse {
  workflow: AgentWorkflowRunResponse;
  steps: AgentWorkflowStepResponse[];
}

export async function createWorkflowRun(
  payload: {
    workflow_type: WorkflowType;
    client_id: string;
    period_id?: string | null;
    exception_id?: string | null;
    document_id?: string | null;
    reconciliation_run_id?: string | null;
    input_parameters?: Record<string, unknown>;
    execute_synchronously?: boolean;
  },
  idempotencyKey: string
): Promise<{ workflow: AgentWorkflowRunResponse; idempotentReplay: boolean }> {
  const res = await requestJson<ApiEnvelope<AgentWorkflowRunResponse>>('/ai/workflows', {
    method: 'POST',
    headers: { 'Idempotency-Key': idempotencyKey },
    body: JSON.stringify(payload),
  });
  return {
    workflow: res.data,
    idempotentReplay: Boolean(res.meta?.idempotent_replay),
  };
}

export async function fetchWorkflowRuns(params?: {
  page?: number;
  page_size?: number;
  client_id?: string;
  workflow_type?: WorkflowType;
  current_state?: WorkflowState;
}): Promise<PaginatedResponse<AgentWorkflowRunResponse>> {
  const sp = new URLSearchParams();
  sp.set('page', String(params?.page ?? 1));
  sp.set('page_size', String(params?.page_size ?? 25));
  if (params?.client_id) sp.set('client_id', params.client_id);
  if (params?.workflow_type) sp.set('workflow_type', params.workflow_type);
  if (params?.current_state) sp.set('current_state', params.current_state);
  return requestJson<PaginatedResponse<AgentWorkflowRunResponse>>(
    `/ai/workflows?${sp.toString()}`
  );
}

export async function fetchWorkflowDetail(
  workflowId: string
): Promise<AgentWorkflowDetailResponse> {
  const res = await requestJson<ApiEnvelope<AgentWorkflowDetailResponse>>(
    `/ai/workflows/${encodeURIComponent(workflowId)}`
  );
  return res.data;
}

export async function pauseWorkflow(
  workflowId: string,
  version: number,
  reason?: string
): Promise<AgentWorkflowRunResponse> {
  const res = await requestJson<ApiEnvelope<AgentWorkflowRunResponse>>(
    `/ai/workflows/${encodeURIComponent(workflowId)}/pause`,
    {
      method: 'POST',
      body: JSON.stringify({ version, reason }),
    }
  );
  return res.data;
}

export async function resumeWorkflow(
  workflowId: string,
  version?: number
): Promise<AgentWorkflowDetailResponse> {
  const res = await requestJson<ApiEnvelope<AgentWorkflowDetailResponse>>(
    `/ai/workflows/${encodeURIComponent(workflowId)}/resume`,
    {
      method: 'POST',
      body: JSON.stringify(version ? { version } : {}),
    }
  );
  return res.data;
}

export async function cancelWorkflow(
  workflowId: string,
  version: number,
  reason: string
): Promise<AgentWorkflowRunResponse> {
  const res = await requestJson<ApiEnvelope<AgentWorkflowRunResponse>>(
    `/ai/workflows/${encodeURIComponent(workflowId)}/cancel`,
    {
      method: 'POST',
      body: JSON.stringify({ version, reason }),
    }
  );
  return res.data;
}

export async function decideWorkflowApproval(
  workflowId: string,
  approvalId: string,
  payload: {
    decision: 'approved' | 'rejected';
    decision_notes?: string;
    resume_immediately?: boolean;
  }
): Promise<AgentWorkflowDetailResponse> {
  const res = await requestJson<ApiEnvelope<AgentWorkflowDetailResponse>>(
    `/ai/workflows/${encodeURIComponent(workflowId)}/approvals/${encodeURIComponent(approvalId)}/decide`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    }
  );
  return res.data;
}

// ============================================================================
// Phase 4: LLM Evaluation & Observability
// ============================================================================

export type EvalDimension = 'extraction' | 'rag' | 'tool_calling' | 'agent';

export interface EvaluationDatasetResponse {
  id: string;
  firm_id: string;
  dataset_key: string;
  version: number;
  dimension: EvalDimension;
  title: string;
  description: string | null;
  status: string;
  metadata_json: Record<string, unknown>;
  created_by_membership_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface EvaluationCaseResponse {
  id: string;
  firm_id: string;
  dataset_id: string;
  case_key: string;
  dimension: EvalDimension;
  title: string;
  input_payload: Record<string, unknown>;
  expected_output: Record<string, unknown>;
  grading_mode: string;
  tags: string[];
  created_at: string;
}

export interface EvaluationDatasetDetailResponse {
  dataset: EvaluationDatasetResponse;
  cases: EvaluationCaseResponse[];
}

export interface EvaluationCaseResultResponse {
  id: string;
  firm_id: string;
  evaluation_run_id: string;
  case_id: string;
  case_key: string;
  dimension: EvalDimension;
  passed: boolean;
  score: string | number;
  metrics: Record<string, number>;
  deterministic_checks: Record<string, boolean>;
  model_grade: Record<string, unknown> | null;
  actual_summary: Record<string, unknown>;
  failure_reason: string | null;
  tokens_used: number;
  estimated_cost_usd: string | number;
  latency_ms: number;
  created_at: string;
}

export interface EvaluationRunResponse {
  id: string;
  firm_id: string;
  dataset_id: string;
  dataset_version: number;
  dimension: EvalDimension;
  baseline_run_id: string | null;
  provider_name: string;
  model_name: string;
  model_version: string;
  prompt_version: string;
  tool_version: string | null;
  evaluator_version: string;
  methodology: string;
  reproducible_config: Record<string, unknown>;
  status: string;
  total_cases: number;
  passed_cases: number;
  failed_cases: number;
  summary_metrics: Record<string, number>;
  regression_detected: boolean;
  regression_summary: {
    evaluator_version?: string;
    evaluated_at?: string;
    tolerance?: number;
    min_pass_rate?: number;
    max_hallucination_rate?: number;
    metric_deltas?: Record<string, { current: number; baseline: number; delta: number }>;
    breached_gates?: string[];
  };
  total_tokens: number;
  estimated_cost_usd: string | number;
  total_latency_ms: number;
  initiated_by_membership_id: string | null;
  started_at: string;
  completed_at: string | null;
  created_at: string;
}

export interface EvaluationRunDetailResponse {
  run: EvaluationRunResponse;
  results: EvaluationCaseResultResponse[];
}

export interface EvaluationRunCompareResponse {
  current_run_id: string;
  baseline_run_id: string;
  dimension: EvalDimension;
  current_model: string;
  baseline_model: string;
  regression_detected: boolean;
  evaluator_version: string;
  evaluated_at: string;
  tolerance: number;
  min_pass_rate: number;
  max_hallucination_rate: number;
  metric_deltas: Record<string, { current: number; baseline: number; delta: number }>;
  breached_gates: string[];
}

export interface AiExecutionTraceResponse {
  id: string;
  firm_id: string;
  actor_membership_id: string | null;
  correlation_id: string | null;
  request_id: string | null;
  workflow_run_id: string | null;
  workflow_step_id: string | null;
  tool_execution_id: string | null;
  rag_retrieval_log_id: string | null;
  operation_type: string;
  provider_name: string;
  model_name: string;
  model_version: string;
  prompt_version: string;
  tool_version: string | null;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  estimated_cost_usd: string | number;
  latency_ms: number;
  retry_count: number;
  status: string;
  error_category: string | null;
  error_code: string | null;
  rag_metadata: Record<string, unknown>;
  sanitized_metadata: Record<string, unknown>;
  created_at: string;
}

export interface ObservabilityMetricsResponse {
  total_traces: number;
  failed_traces: number;
  failure_rate: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  estimated_cost_usd: string | number;
  avg_latency_ms: number;
  total_retries: number;
  by_operation: Array<{
    operation_type: string;
    count: number;
    total_tokens: number;
    estimated_cost_usd: number;
    avg_latency_ms: number;
  }>;
  by_model: Array<{
    provider_name: string;
    model_name: string;
    count: number;
    total_tokens: number;
    estimated_cost_usd: number;
  }>;
  in_process_counters: Record<string, number>;
}

export async function fetchEvaluationDatasets(params?: {
  dimension?: EvalDimension;
  page?: number;
  page_size?: number;
}): Promise<PaginatedResponse<EvaluationDatasetResponse>> {
  const sp = new URLSearchParams();
  sp.set('page', String(params?.page ?? 1));
  sp.set('page_size', String(params?.page_size ?? 25));
  if (params?.dimension) sp.set('dimension', params.dimension);
  return requestJson<PaginatedResponse<EvaluationDatasetResponse>>(
    `/ai/evaluations/datasets?${sp.toString()}`
  );
}

export async function fetchEvaluationDatasetDetail(
  datasetId: string
): Promise<EvaluationDatasetDetailResponse> {
  const res = await requestJson<ApiEnvelope<EvaluationDatasetDetailResponse>>(
    `/ai/evaluations/datasets/${encodeURIComponent(datasetId)}`
  );
  return res.data;
}

export async function seedBuiltinEvaluationDataset(payload: {
  dimension: EvalDimension;
  dataset_key?: string;
}): Promise<EvaluationDatasetDetailResponse> {
  const res = await requestJson<ApiEnvelope<EvaluationDatasetDetailResponse>>(
    '/ai/evaluations/datasets/seed',
    {
      method: 'POST',
      body: JSON.stringify(payload),
    }
  );
  return res.data;
}

export async function createEvaluationDataset(payload: {
  dataset_key: string;
  dimension: EvalDimension;
  title: string;
  description?: string;
}): Promise<EvaluationDatasetDetailResponse> {
  const res = await requestJson<ApiEnvelope<EvaluationDatasetDetailResponse>>(
    '/ai/evaluations/datasets',
    {
      method: 'POST',
      body: JSON.stringify(payload),
    }
  );
  return res.data;
}

export async function addEvaluationCase(
  datasetId: string,
  payload: {
    case_key: string;
    title: string;
    input_payload: Record<string, unknown>;
    expected_output: Record<string, unknown>;
    grading_mode?: 'deterministic' | 'hybrid';
    tags?: string[];
  }
): Promise<EvaluationCaseResponse> {
  const res = await requestJson<ApiEnvelope<EvaluationCaseResponse>>(
    `/ai/evaluations/datasets/${encodeURIComponent(datasetId)}/cases`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    }
  );
  return res.data;
}

export async function startEvaluationRun(payload: {
  dataset_id: string;
  provider_name?: string;
  model_name?: string;
  model_version?: string;
  prompt_version?: string;
  tool_version?: string | null;
  methodology?: string;
  baseline_run_id?: string | null;
}): Promise<EvaluationRunDetailResponse> {
  const res = await requestJson<ApiEnvelope<EvaluationRunDetailResponse>>(
    '/ai/evaluations/runs',
    {
      method: 'POST',
      body: JSON.stringify(payload),
    }
  );
  return res.data;
}

export async function fetchEvaluationRuns(params?: {
  dimension?: EvalDimension;
  dataset_id?: string;
  regression_detected?: boolean;
  page?: number;
  page_size?: number;
}): Promise<PaginatedResponse<EvaluationRunResponse>> {
  const sp = new URLSearchParams();
  sp.set('page', String(params?.page ?? 1));
  sp.set('page_size', String(params?.page_size ?? 25));
  if (params?.dimension) sp.set('dimension', params.dimension);
  if (params?.dataset_id) sp.set('dataset_id', params.dataset_id);
  if (params?.regression_detected !== undefined) {
    sp.set('regression_detected', String(params.regression_detected));
  }
  return requestJson<PaginatedResponse<EvaluationRunResponse>>(
    `/ai/evaluations/runs?${sp.toString()}`
  );
}

export async function fetchEvaluationRunDetail(
  runId: string
): Promise<EvaluationRunDetailResponse> {
  const res = await requestJson<ApiEnvelope<EvaluationRunDetailResponse>>(
    `/ai/evaluations/runs/${encodeURIComponent(runId)}`
  );
  return res.data;
}

export async function compareEvaluationRunsApi(
  currentRunId: string,
  baselineRunId: string,
  tolerance?: number
): Promise<EvaluationRunCompareResponse> {
  const sp = new URLSearchParams({
    current_run_id: currentRunId,
    baseline_run_id: baselineRunId,
  });
  if (tolerance !== undefined) sp.set('tolerance', String(tolerance));
  const res = await requestJson<ApiEnvelope<EvaluationRunCompareResponse>>(
    `/ai/evaluations/compare?${sp.toString()}`
  );
  return res.data;
}

export async function fetchEvaluationRegressions(params?: {
  dimension?: EvalDimension;
  page?: number;
  page_size?: number;
}): Promise<PaginatedResponse<EvaluationRunResponse>> {
  const sp = new URLSearchParams();
  sp.set('page', String(params?.page ?? 1));
  sp.set('page_size', String(params?.page_size ?? 25));
  if (params?.dimension) sp.set('dimension', params.dimension);
  return requestJson<PaginatedResponse<EvaluationRunResponse>>(
    `/ai/evaluations/regressions?${sp.toString()}`
  );
}

export async function fetchExecutionTraces(params?: {
  operation_type?: string;
  status?: string;
  workflow_run_id?: string;
  correlation_id?: string;
  model_name?: string;
  page?: number;
  page_size?: number;
}): Promise<PaginatedResponse<AiExecutionTraceResponse>> {
  const sp = new URLSearchParams();
  sp.set('page', String(params?.page ?? 1));
  sp.set('page_size', String(params?.page_size ?? 25));
  if (params?.operation_type) sp.set('operation_type', params.operation_type);
  if (params?.status) sp.set('status', params.status);
  if (params?.workflow_run_id) sp.set('workflow_run_id', params.workflow_run_id);
  if (params?.correlation_id) sp.set('correlation_id', params.correlation_id);
  if (params?.model_name) sp.set('model_name', params.model_name);
  return requestJson<PaginatedResponse<AiExecutionTraceResponse>>(
    `/ai/observability/traces?${sp.toString()}`
  );
}

export async function fetchObservabilityMetrics(
  operationType?: string
): Promise<ObservabilityMetricsResponse> {
  const qs = operationType ? `?operation_type=${encodeURIComponent(operationType)}` : '';
  const res = await requestJson<ApiEnvelope<ObservabilityMetricsResponse>>(
    `/ai/observability/metrics${qs}`
  );
  return res.data;
}
