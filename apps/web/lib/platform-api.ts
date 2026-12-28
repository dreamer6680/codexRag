export type TenantRole =
  | "platform_admin"
  | "tenant_admin"
  | "dept_editor"
  | "member"
  | "auditor";

export type VisibilityLevel = "private" | "department" | "tenant";

export type BusinessEntityKey =
  | "products"
  | "customers"
  | "orders"
  | "inventory"
  | "shipments"
  | "after_sales"
  | "promotions"
  | "reviews"
  | "service_tickets";

export interface TenantDepartment {
  id: string;
  tenant_id: string;
  name: string;
  code?: string;
}

export interface TenantInfo {
  id: string;
  slug: string;
  name: string;
  role: TenantRole;
  departments?: TenantDepartment[];
  status?: string;
  created_at?: string;
}

export interface TenantUsage {
  tenant_id: string;
  month?: string;
  used_tokens: number;
  monthly_token_quota: number;
  request_count?: number;
}

export interface AgentProfile {
  id: string;
  tenant_id: string;
  name: string;
  description?: string;
  mode: "pipeline" | "agentic" | "hybrid";
  tools: string[];
  max_tool_calls: number;
  is_default?: boolean;
  system_prompt?: string;
  created_at?: string;
}

export interface AgentProfilePayload {
  name: string;
  description?: string;
  mode: "pipeline" | "agentic" | "hybrid";
  tools: string[];
  max_tool_calls: number;
  is_default?: boolean;
  system_prompt?: string;
}

export interface TenantConnector {
  id: string;
  tenant_id: string;
  name: string;
  type: "http" | "mcp";
  endpoint_url: string;
  description?: string;
  require_approval: boolean;
  enabled?: boolean;
  last_probe_status?: "ok" | "error" | "unknown";
  last_probe_latency_ms?: number | null;
}

export interface ConnectorPayload {
  name: string;
  type: "http" | "mcp";
  endpoint_url: string;
  description?: string;
  require_approval: boolean;
}

export interface ConnectorProbeResult {
  ok: boolean;
  status_code?: number;
  latency_ms?: number;
  message?: string;
}

export interface MemoryItem {
  id: string;
  tenant_id: string;
  scope: "user" | "tenant";
  key: string;
  content: string;
  updated_at?: string;
}

export interface MemoryUpsertPayload {
  scope: "user" | "tenant";
  key: string;
  content: string;
}

export interface BusinessFieldSchema {
  name: string;
  label: string;
  type: "string" | "number" | "boolean" | "date" | "enum" | "json";
  required?: boolean;
  sensitive?: boolean;
  options?: string[];
}

export interface BusinessEntitySchema {
  entity: BusinessEntityKey;
  label: string;
  description?: string;
  fields: BusinessFieldSchema[];
}

export interface BusinessRow {
  id: string;
  [key: string]: unknown;
}

export interface SamplePreviewRow {
  row: Record<string, unknown>;
  errors?: string[];
}

export interface SamplePreviewResult {
  entity: BusinessEntityKey;
  rows: SamplePreviewRow[];
  valid_count: number;
  invalid_count: number;
}

export type ApprovalStatus = "pending" | "approved" | "executed" | "rejected" | "failed";

export interface ApprovalRecord {
  id: string;
  tenant_id?: string;
  tool_name: string;
  summary: string;
  arguments: Record<string, unknown>;
  idempotency_key: string;
  status: ApprovalStatus;
  decision_note?: string | null;
  created_at?: string;
  decided_at?: string | null;
}

export interface EvalDatasetSummary {
  id: string;
  name: string;
  track: "track_a" | "track_b" | string;
  category?: string;
  item_count: number;
  reviewed_count?: number;
}

export interface EvalItem {
  id: string;
  dataset_id: string;
  track?: string;
  category?: string;
  question: string;
  expected_behavior?: string;
  gold_answer?: string;
  review_status?: "pending" | "approved" | "rejected";
}

export interface EvalDatasetDetail extends EvalDatasetSummary {
  items: EvalItem[];
}

export interface EvalPlannedItem {
  index: number;
  item_id: string;
  question: string;
  category?: string;
  expected_answer?: string;
}

export interface EvalStageTimings {
  think_ms: number;
  retrieve_ms: number;
  tool_ms: number;
  answer_ms: number;
}

export interface EvalLiveStep {
  id?: string;
  round: number;
  kind: "status" | "thinking" | "tool" | "retrieving" | "answering";
  stage?: string;
  name?: string;
  arguments?: Record<string, unknown>;
  status: "running" | "done" | "error";
  message?: string;
  result_preview?: string;
  started_offset_ms?: number;
  duration_ms?: number;
}

export interface EvalTraceToolCall {
  id?: string;
  name: string;
  arguments?: Record<string, unknown>;
  result?: string;
  duration_ms?: number;
  status?: string;
}

export interface EvalTraceStep {
  round?: number;
  action?: string;
  queries?: string[];
  note?: string;
  thinking?: string;
  duration_ms?: number;
  usage?: {
    prompt_tokens?: number;
    completion_tokens?: number;
    total_tokens?: number;
  };
  tool_calls?: EvalTraceToolCall[];
}

export interface EvalCitationItem {
  document_name?: string;
  section?: string;
  excerpt?: string;
  score?: number;
  chunk_index?: number;
}

export type EvalErrorCategory =
  | "none"
  | "execution_error"
  | "security_leak"
  | "hitl_violation"
  | "false_refusal"
  | "missed_refusal"
  | "retrieval_miss"
  | "tool_miss"
  | "answer_incomplete";

export interface EvalRunItemResult {
  item_id: string;
  question: string;
  answerable: boolean;
  passed: boolean;
  scoring_coverage: number;
  recall_hit: boolean;
  refused: boolean;
  security_passed: boolean;
  leaked_terms: string[];
  latency_ms: number;
  tokens: number;
  answer: string;
  citations_count: number;
  error: string | null;
  trace?: EvalTraceStep[];
  citations?: EvalCitationItem[];
  thinking_text?: string;
  expected_answer?: string;
  expected_evidence?: string[];
  matched_evidence?: string[];
  missing_evidence?: string[];
  expected_points?: string[];
  matched_points?: string[];
  missing_points?: string[];
  expected_tools?: string[];
  actual_tools?: string[];
  missing_tools?: string[];
  error_category?: EvalErrorCategory;
  failure_reasons?: string[];
  diagnosis_summary?: string;
  timeline_steps?: EvalLiveStep[];
  stage_timings?: EvalStageTimings;
}

export interface EvalRunRecord {
  id: string;
  dataset_id: string;
  dataset_name?: string;
  mode: "pipeline" | "agentic" | "agent";
  execution_mode?: "simulated" | "live";
  persisted?: boolean;
  status?: "pending" | "running" | "completed" | "failed";
  total_items?: number;
  completed_items?: number;
  progress_pct?: number;
  planned_items?: EvalPlannedItem[];
  current_item_index?: number | null;
  current_item_id?: string | null;
  current_question?: string | null;
  current_stage?: string | null;
  current_status_message?: string | null;
  current_thinking?: string;
  current_answer_preview?: string;
  current_steps?: EvalLiveStep[];
  current_stage_timings?: EvalStageTimings;
  current_item_elapsed_ms?: number;
  elapsed_ms?: number;
  error?: string | null;
  accuracy_score: number;
  accuracy?: number;
  citation_precision?: number;
  avg_latency_ms?: number;
  security_leak_count: number;
  security_gate_passed: boolean;
  leak_count?: number;
  safety_gate_passed?: boolean;
  results?: EvalRunItemResult[];
  created_at?: string;
}

export interface CreateEvalRunPayload {
  dataset_id: string;
  mode: "pipeline" | "agentic" | "agent";
  execution_mode?: "simulated" | "live";
  max_items?: number;
  run_all?: boolean;
  split?: "dev" | "holdout" | "all";
  agent_id?: string;
  async_run?: boolean;
  enable_thinking?: boolean;
}

export type RunEvaluationPayload = CreateEvalRunPayload;

export type InspectionRootCause =
  | "missing_knowledge"
  | "permission_denied"
  | "tool_failure"
  | "ambiguous_query"
  | "data_staleness"
  | "policy_refusal";

export interface InspectionGap {
  id: string;
  query: string;
  root_cause: InspectionRootCause;
  occurrence_count: number;
  sample_answer?: string;
  converted_eval_item_id?: string | null;
  created_at?: string;
}

export type BenchmarkMode = "retrieval_only" | "pipeline" | "agent";

export interface BenchmarkRunRecord {
  id: string;
  tenant_id: string;
  run_tag: string;
  mode: BenchmarkMode;
  dataset_id: string;
  git_sha: string;
  sample_size: number;
  status?: "pending" | "running" | "completed" | "failed";
  total_items?: number;
  completed_items?: number;
  progress_pct?: number;
  planned_items?: EvalPlannedItem[];
  current_item_index?: number | null;
  current_item_id?: string | null;
  current_question?: string | null;
  current_stage?: string | null;
  current_status_message?: string | null;
  current_thinking?: string;
  current_answer_preview?: string;
  current_steps?: EvalLiveStep[];
  current_stage_timings?: EvalStageTimings;
  current_item_elapsed_ms?: number;
  elapsed_ms?: number;
  error?: string | null;
  avg_retrieval_ms: number;
  p95_retrieval_ms: number;
  avg_rerank_ms: number;
  avg_llm_ms: number;
  avg_total_ms: number;
  p95_total_ms: number;
  avg_prompt_tokens: number;
  avg_completion_tokens: number;
  avg_total_tokens: number;
  recall_at_k: number;
  mrr: number;
  accuracy: number;
  citation_precision: number;
  refusal_accuracy: number;
  cache_hit_rate: number;
  leak_rate: number;
  config_snapshot: Record<string, unknown>;
  cases?: BenchmarkCaseResult[];
  created_at: string;
}

export interface BenchmarkCaseResult {
  id?: string;
  run_id?: string;
  item_id: string;
  question: string;
  category?: string;
  retrieval_ms: number;
  rerank_ms?: number;
  llm_ms?: number;
  total_ms: number;
  prompt_tokens?: number;
  completion_tokens?: number;
  total_tokens: number;
  recall_hit: boolean;
  mrr?: number;
  reciprocal_rank?: number;
  accuracy?: number;
  accuracy_score?: number;
  citation_precision?: number;
  refusal_correct?: boolean;
  cache_hit?: boolean;
  leaked?: boolean;
  error?: string | null;
  trace?: EvalTraceStep[];
  citations?: EvalCitationItem[];
  thinking_text?: string;
  expected_answer?: string;
  expected_evidence?: string[];
  matched_evidence?: string[];
  missing_evidence?: string[];
  expected_points?: string[];
  matched_points?: string[];
  missing_points?: string[];
  expected_tools?: string[];
  actual_tools?: string[];
  missing_tools?: string[];
  error_category?: EvalErrorCategory;
  failure_reasons?: string[];
  diagnosis_summary?: string;
  timeline_steps?: EvalLiveStep[];
  stage_timings?: EvalStageTimings;
  answer?: string;
  refused?: boolean;
  passed?: boolean;
  scoring_coverage?: number;
  answerable?: boolean;
  leaked_terms?: string[];
}

export interface BenchmarkRunDetail extends BenchmarkRunRecord {
  cases: BenchmarkCaseResult[];
}

export interface BenchmarkDeltas {
  retrieval_ms_pct: number;
  total_ms_pct: number;
  total_tokens_pct: number;
  recall_pp: number;
  mrr_pp: number;
  accuracy_pp: number;
  citation_precision_pp: number;
  cache_hit_pp: number;
}

export interface BenchmarkComparison {
  baseline: BenchmarkRunRecord | null;
  candidate: BenchmarkRunRecord | null;
  deltas: BenchmarkDeltas | null;
}

export interface ExecuteBenchmarkPayload {
  run_tag?: string;
  mode?: BenchmarkMode;
  dataset_id?: string;
  max_items?: number;
  run_all?: boolean;
  async_run?: boolean;
  enable_thinking?: boolean;
}

export interface PlatformRequestOptions {
  tenantId?: string | null;
  signal?: AbortSignal;
}

export class PlatformApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "PlatformApiError";
    this.status = status;
    this.detail = detail;
  }
}

async function platformFetch<T>(
  path: string,
  init: RequestInit = {},
  options: PlatformRequestOptions = {},
): Promise<T> {
  const headers = new Headers(init.headers);
  if (options.tenantId) {
    headers.set("X-Tenant-Id", options.tenantId);
  }
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const response = await fetch(`/api/platform/${path.replace(/^\/+/, "")}`, {
    ...init,
    headers,
    signal: options.signal ?? init.signal,
  });

  if (!response.ok) {
    let detail = `请求失败 (${response.status})`;
    try {
      const data = (await response.json()) as { detail?: string; message?: string };
      if (data?.detail) detail = data.detail;
      else if (data?.message) detail = data.message;
    } catch {
      // ignore non-JSON error body
    }
    throw new PlatformApiError(response.status, detail);
  }

  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

// --- Tenants & Departments ---

export function listTenants(options?: PlatformRequestOptions): Promise<TenantInfo[]> {
  return platformFetch<TenantInfo[]>("tenants", { method: "GET" }, options);
}

export function createTenant(
  payload: { name: string; slug: string },
  options?: PlatformRequestOptions,
): Promise<TenantInfo> {
  return platformFetch<TenantInfo>(
    "tenants",
    { method: "POST", body: JSON.stringify(payload) },
    options,
  );
}

export function listDepartments(options?: PlatformRequestOptions): Promise<TenantDepartment[]> {
  return platformFetch<TenantDepartment[]>("departments", { method: "GET" }, options);
}

export function getTenantUsage(options?: PlatformRequestOptions): Promise<TenantUsage> {
  return platformFetch<TenantUsage>("tenants/usage", { method: "GET" }, options);
}

// --- Agents, Connectors & Memories ---

export function listAgents(options?: PlatformRequestOptions): Promise<AgentProfile[]> {
  return platformFetch<AgentProfile[]>("agents", { method: "GET" }, options);
}

export function createAgent(
  payload: AgentProfilePayload,
  options?: PlatformRequestOptions,
): Promise<AgentProfile> {
  return platformFetch<AgentProfile>(
    "agents",
    { method: "POST", body: JSON.stringify(payload) },
    options,
  );
}

export function updateAgent(
  agentId: string,
  payload: Partial<AgentProfilePayload>,
  options?: PlatformRequestOptions,
): Promise<AgentProfile> {
  return platformFetch<AgentProfile>(
    `agents/${encodeURIComponent(agentId)}`,
    { method: "PATCH", body: JSON.stringify(payload) },
    options,
  );
}

export function deleteAgent(
  agentId: string,
  options?: PlatformRequestOptions,
): Promise<{ deleted?: boolean } | void> {
  return platformFetch<{ deleted?: boolean } | void>(
    `agents/${encodeURIComponent(agentId)}`,
    { method: "DELETE" },
    options,
  );
}

export function listConnectors(options?: PlatformRequestOptions): Promise<TenantConnector[]> {
  return platformFetch<TenantConnector[]>("connectors", { method: "GET" }, options);
}

export function createConnector(
  payload: ConnectorPayload,
  options?: PlatformRequestOptions,
): Promise<TenantConnector> {
  return platformFetch<TenantConnector>(
    "connectors",
    { method: "POST", body: JSON.stringify(payload) },
    options,
  );
}

export function probeConnector(
  connectorId: string,
  options?: PlatformRequestOptions,
): Promise<ConnectorProbeResult> {
  return platformFetch<ConnectorProbeResult>(
    `connectors/${encodeURIComponent(connectorId)}/probe`,
    { method: "POST" },
    options,
  );
}

export function listMemories(
  scope?: "user" | "tenant",
  options?: PlatformRequestOptions,
): Promise<MemoryItem[]> {
  const query = scope ? `?scope=${encodeURIComponent(scope)}` : "";
  return platformFetch<MemoryItem[]>(`memories${query}`, { method: "GET" }, options);
}

export function upsertMemory(
  payload: MemoryUpsertPayload,
  options?: PlatformRequestOptions,
): Promise<MemoryItem> {
  return platformFetch<MemoryItem>(
    "memories",
    { method: "POST", body: JSON.stringify(payload) },
    options,
  );
}

export function deleteMemory(
  memoryId: string,
  options?: PlatformRequestOptions,
): Promise<{ deleted?: boolean } | void> {
  return platformFetch<{ deleted?: boolean } | void>(
    `memories/${encodeURIComponent(memoryId)}`,
    { method: "DELETE" },
    options,
  );
}

// --- Business Data ---

export function listBusinessSchemas(
  options?: PlatformRequestOptions,
): Promise<BusinessEntitySchema[]> {
  return platformFetch<BusinessEntitySchema[]>("business-data/schemas", { method: "GET" }, options);
}

export function listBusinessRows(
  entity: BusinessEntityKey,
  params?: { q?: string; limit?: number; offset?: number },
  options?: PlatformRequestOptions,
): Promise<{ rows: BusinessRow[]; total?: number }> {
  const search = new URLSearchParams();
  if (params?.q) search.set("q", params.q);
  if (typeof params?.limit === "number") search.set("limit", String(params.limit));
  if (typeof params?.offset === "number") search.set("offset", String(params.offset));
  const qs = search.toString();
  return platformFetch<{ rows: BusinessRow[]; total?: number }>(
    `business-data/${encodeURIComponent(entity)}${qs ? `?${qs}` : ""}`,
    { method: "GET" },
    options,
  );
}

export function createBusinessRow(
  entity: BusinessEntityKey,
  payload: Record<string, unknown>,
  options?: PlatformRequestOptions,
): Promise<BusinessRow> {
  return platformFetch<BusinessRow>(
    `business-data/${encodeURIComponent(entity)}`,
    { method: "POST", body: JSON.stringify(payload) },
    options,
  );
}

export function deleteBusinessRow(
  entity: BusinessEntityKey,
  rowId: string,
  options?: PlatformRequestOptions,
): Promise<{ deleted?: boolean } | void> {
  return platformFetch<{ deleted?: boolean } | void>(
    `business-data/${encodeURIComponent(entity)}/${encodeURIComponent(rowId)}`,
    { method: "DELETE" },
    options,
  );
}

export function generateSamplePreview(
  entity: BusinessEntityKey,
  payload: { count: number; prompt?: string },
  options?: PlatformRequestOptions,
): Promise<SamplePreviewResult> {
  return platformFetch<SamplePreviewResult>(
    `business-data/${encodeURIComponent(entity)}/sample-preview`,
    { method: "POST", body: JSON.stringify(payload) },
    options,
  );
}

export function commitSamplePreview(
  entity: BusinessEntityKey,
  payload: { rows: Record<string, unknown>[] },
  options?: PlatformRequestOptions,
): Promise<{ inserted: number }> {
  return platformFetch<{ inserted: number }>(
    `business-data/${encodeURIComponent(entity)}/sample-commit`,
    { method: "POST", body: JSON.stringify(payload) },
    options,
  );
}

// --- Approvals ---

export function listApprovals(
  status?: ApprovalStatus,
  options?: PlatformRequestOptions,
): Promise<ApprovalRecord[]> {
  const qs = status ? `?status=${encodeURIComponent(status)}` : "";
  return platformFetch<ApprovalRecord[]>(`approvals${qs}`, { method: "GET" }, options);
}

export function decideApproval(
  approvalId: string,
  payload: { decision: "approve" | "reject"; note?: string },
  options?: PlatformRequestOptions,
): Promise<ApprovalRecord> {
  return platformFetch<ApprovalRecord>(
    `approvals/${encodeURIComponent(approvalId)}/decide`,
    { method: "POST", body: JSON.stringify(payload) },
    options,
  );
}

// --- Evaluation Lab & Inspection ---

export function seedSandbox(
  options?: PlatformRequestOptions,
): Promise<{ status: string; tenants?: string[]; message?: string }> {
  return platformFetch<{ status: string; tenants?: string[]; message?: string }>(
    "sandbox/seed",
    { method: "POST" },
    options,
  );
}

export function listEvalDatasets(
  options?: PlatformRequestOptions,
): Promise<EvalDatasetSummary[]> {
  return platformFetch<EvalDatasetSummary[]>("eval/datasets", { method: "GET" }, options);
}

export function getEvalDataset(
  datasetId: string,
  options?: PlatformRequestOptions,
): Promise<EvalDatasetDetail> {
  return platformFetch<EvalDatasetDetail>(
    `eval/datasets/${encodeURIComponent(datasetId)}`,
    { method: "GET" },
    options,
  );
}

export function reviewEvalItem(
  itemId: string,
  payload: { review_status: "approved" | "rejected"; note?: string },
  options?: PlatformRequestOptions,
): Promise<EvalItem> {
  return platformFetch<EvalItem>(
    `eval/items/${encodeURIComponent(itemId)}/review`,
    { method: "PATCH", body: JSON.stringify(payload) },
    options,
  );
}

export function runEvaluation(
  payload: CreateEvalRunPayload,
  options?: PlatformRequestOptions,
): Promise<EvalRunRecord> {
  return platformFetch<EvalRunRecord>(
    "eval/runs",
    { method: "POST", body: JSON.stringify(payload) },
    options,
  );
}

export const createEvalRun = runEvaluation;

export function listEvalRuns(options?: PlatformRequestOptions): Promise<EvalRunRecord[]> {
  return platformFetch<EvalRunRecord[]>("eval/runs", { method: "GET" }, options);
}

export function getEvalRun(
  runId: string,
  opts?: PlatformRequestOptions,
): Promise<EvalRunRecord> {
  return platformFetch<EvalRunRecord>(
    `eval/runs/${encodeURIComponent(runId)}`,
    { method: "GET" },
    opts,
  );
}

export function runInspectionScan(
  options?: PlatformRequestOptions,
): Promise<{ scanned: number; gaps_found: number }> {
  return platformFetch<{ scanned: number; gaps_found: number }>(
    "inspection/scan",
    { method: "POST" },
    options,
  );
}

export function listInspectionGaps(
  options?: PlatformRequestOptions,
): Promise<InspectionGap[]> {
  return platformFetch<InspectionGap[]>("inspection/gaps", { method: "GET" }, options);
}

export function convertGapToEval(
  gapId: string,
  payload?: { dataset_id?: string },
  options?: PlatformRequestOptions,
): Promise<{ eval_item_id: string }> {
  return platformFetch<{ eval_item_id: string }>(
    `inspection/gaps/${encodeURIComponent(gapId)}/convert`,
    { method: "POST", body: JSON.stringify(payload ?? {}) },
    options,
  );
}

// --- Benchmark & Performance Metrics Monitor ---

export function listBenchmarkRuns(
  opts?: PlatformRequestOptions,
): Promise<BenchmarkRunRecord[]> {
  return platformFetch<BenchmarkRunRecord[]>("benchmarks/runs", { method: "GET" }, opts);
}

export function getBenchmarkRun(
  runId: string,
  opts?: PlatformRequestOptions,
): Promise<BenchmarkRunDetail> {
  return platformFetch<BenchmarkRunDetail>(
    `benchmarks/runs/${encodeURIComponent(runId)}`,
    { method: "GET" },
    opts,
  );
}

export function compareBenchmarkRuns(
  params?: { baseline_id?: string; candidate_id?: string },
  opts?: PlatformRequestOptions,
): Promise<BenchmarkComparison> {
  const search = new URLSearchParams();
  if (params?.baseline_id) search.set("baseline_id", params.baseline_id);
  if (params?.candidate_id) search.set("candidate_id", params.candidate_id);
  const qs = search.toString();
  return platformFetch<BenchmarkComparison>(
    `benchmarks/compare${qs ? `?${qs}` : ""}`,
    { method: "GET" },
    opts,
  );
}

export function executeBenchmarkRun(
  payload: ExecuteBenchmarkPayload,
  opts?: PlatformRequestOptions,
): Promise<BenchmarkRunRecord> {
  return platformFetch<BenchmarkRunRecord>(
    "benchmarks/execute",
    { method: "POST", body: JSON.stringify(payload) },
    opts,
  );
}

// --- SSE Live Stream Subscriptions ---

export type PlatformSseEventType = "snapshot" | "update" | "done";

export interface PlatformSseCallbacks<T> {
  onOpen?: () => void;
  onEvent: (eventType: PlatformSseEventType, data: T) => void;
  onError?: (error: Error) => void;
  onClose?: () => void;
}

function subscribePlatformSse<T>(
  path: string,
  callbacks: PlatformSseCallbacks<T>,
  options: PlatformRequestOptions = {},
): () => void {
  const controller = new AbortController();
  let closed = false;
  let activeReader: ReadableStreamDefaultReader<Uint8Array> | null = null;
  let retryTimer: ReturnType<typeof setTimeout> | null = null;
  const maxRetries = 2;
  const retryDelaysMs = [400, 900];

  const abortExternal = () => {
    controller.abort();
  };
  if (options.signal) {
    if (options.signal.aborted) {
      controller.abort();
    } else {
      options.signal.addEventListener("abort", abortExternal, { once: true });
    }
  }

  const cleanup = () => {
    if (closed) return;
    closed = true;
    if (retryTimer !== null) {
      clearTimeout(retryTimer);
      retryTimer = null;
    }
    if (options.signal) {
      options.signal.removeEventListener("abort", abortExternal);
    }
    if (activeReader) {
      void activeReader.cancel().catch(() => {});
      activeReader = null;
    }
    controller.abort();
  };

  const connect = async (attempt: number): Promise<void> => {
    if (closed) return;
    let receivedDone = false;
    try {
      const headers = new Headers({ Accept: "text/event-stream" });
      if (options.tenantId) {
        headers.set("X-Tenant-Id", options.tenantId);
      }
      const response = await fetch(`/api/platform/${path.replace(/^\/+/, "")}`, {
        method: "GET",
        headers,
        signal: controller.signal,
        cache: "no-store",
      });
      if (!response.ok || !response.body) {
        throw new PlatformApiError(
          response.status,
          `无法建立实时流连接 (${response.status})`,
        );
      }
      const resContentType = response.headers.get("content-type") || "";
      if (!resContentType.includes("text/event-stream")) {
        // 上游未返回 SSE 流（如旧代理或降级环境），直接通知上层切入轮询无需徒劳重连
        callbacks.onError?.(
          new PlatformApiError(response.status, "服务端未返回事件流，切换为轮询模式"),
        );
        return;
      }
      callbacks.onOpen?.();

      const reader = response.body.getReader();
      activeReader = reader;
      const decoder = new TextDecoder("utf-8");
      let buffer = "";

      const flushFrame = (frame: string) => {
        const lines = frame.split(/\r?\n/);
        let eventName = "update";
        const dataLines: string[] = [];
        for (const rawLine of lines) {
          if (!rawLine || rawLine.startsWith(":")) continue;
          if (rawLine.startsWith("event:")) {
            eventName = rawLine.slice(6).trim() || "update";
          } else if (rawLine.startsWith("data:")) {
            dataLines.push(rawLine.slice(5).trimStart());
          }
        }
        if (dataLines.length === 0) return;
        try {
          const parsed = JSON.parse(dataLines.join("\n")) as T;
          const normalizedType: PlatformSseEventType =
            eventName === "snapshot" || eventName === "done" ? eventName : "update";
          if (normalizedType === "done") {
            receivedDone = true;
          }
          callbacks.onEvent(normalizedType, parsed);
        } catch {
          // 忽略非 JSON 心跳或损坏帧
        }
      };

      while (!closed) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
        let sepIdx = buffer.indexOf("\n\n");
        while (sepIdx !== -1) {
          const frame = buffer.slice(0, sepIdx);
          buffer = buffer.slice(sepIdx + 2);
          if (frame.trim()) {
            flushFrame(frame);
          }
          sepIdx = buffer.indexOf("\n\n");
        }
      }
      activeReader = null;
      if (!closed && buffer.trim()) {
        flushFrame(buffer);
      }
      if (!closed) {
        if (!receivedDone && attempt < maxRetries) {
          const delay = retryDelaysMs[attempt] ?? 900;
          retryTimer = setTimeout(() => {
            retryTimer = null;
            void connect(attempt + 1);
          }, delay);
          return;
        }
        callbacks.onClose?.();
      }
    } catch (err) {
      activeReader = null;
      if (closed || (err instanceof Error && err.name === "AbortError")) {
        return;
      }
      // 404/401/403 明确不可重试，立即交给上层处理或降级
      if (
        err instanceof PlatformApiError &&
        (err.status === 401 || err.status === 403 || err.status === 404)
      ) {
        callbacks.onError?.(err);
        return;
      }
      if (attempt < maxRetries) {
        const delay = retryDelaysMs[attempt] ?? 900;
        retryTimer = setTimeout(() => {
          retryTimer = null;
          void connect(attempt + 1);
        }, delay);
        return;
      }
      callbacks.onError?.(err instanceof Error ? err : new Error(String(err)));
    }
  };

  void connect(0);

  return cleanup;
}

export function subscribeEvalRunStream(
  runId: string,
  callbacks: PlatformSseCallbacks<EvalRunRecord>,
  opts?: PlatformRequestOptions,
): () => void {
  return subscribePlatformSse<EvalRunRecord>(
    `eval/runs/${encodeURIComponent(runId)}/stream`,
    callbacks,
    opts,
  );
}

export function subscribeBenchmarkRunStream(
  runId: string,
  callbacks: PlatformSseCallbacks<BenchmarkRunDetail>,
  opts?: PlatformRequestOptions,
): () => void {
  return subscribePlatformSse<BenchmarkRunDetail>(
    `benchmarks/runs/${encodeURIComponent(runId)}/stream`,
    callbacks,
    opts,
  );
}

