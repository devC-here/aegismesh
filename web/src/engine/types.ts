export type ScenarioId =
  | "sql-fanout-revenue"
  | "etl-nan-drift"
  | "retry-storm-config"
  | "inventory-occ-race"
  | "pagination-cursor-bug"
  | "custom-incident";

export type FaultType =
  | "rate_limit_429"
  | "tool_timeout"
  | "corrupted_json"
  | "state_version_conflict"
  | "bad_patch_regression";

export type AgentRole =
  | "SupervisorPlanner"
  | "TelemetryRootCauseAgent"
  | "PatchSynthesizerAgent"
  | "SandboxVerifierAgent"
  | "GuardrailChaosAuditor";

export type ToolName =
  | "sql_sandbox"
  | "etl_executor"
  | "config_simulator"
  | "occ_ledger_sim"
  | "pagination_runner"
  | "telemetry_inspector"
  | "github_diagnostics"
  | "llm_synthesizer";

export type CircuitState = "CLOSED" | "OPEN" | "HALF_OPEN";

export type RunMode = "resilient" | "baseline";

export type RuntimeBackendMode = "worker" | "bridge" | "byok";

export type Severity = "P0" | "P1" | "P2";

export interface FaultSpec {
  id: string;
  type: FaultType;
  targetTool?: ToolName;
  targetAgent?: AgentRole;
  remainingHits: number;
  label: string;
  description: string;
}

export interface IncidentArtifact {
  kind: "sql" | "json" | "transform" | "pipeline";
  filename: string;
  brokenCode: string;
  patchedCode: string;
  regressionCode: string;
  language: "sql" | "json" | "javascript";
}

export interface AssertionResult {
  id: string;
  name: string;
  expected: string;
  actual: string;
  passed: boolean;
  detail?: string;
}

export interface VerificationResult {
  passed: boolean;
  scenarioId: ScenarioId;
  summary: string;
  assertions: AssertionResult[];
  brokenMetrics: Record<string, number | string | boolean>;
  candidateMetrics: Record<string, number | string | boolean>;
  previewColumns?: string[];
  previewRows?: Array<Array<string | number | boolean | null>>;
  series?: Array<{ label: string; broken: number; patched: number }>;
  seriesLabel?: string;
  durationMs: number;
  error?: string;
}

export interface Incident {
  id: ScenarioId;
  title: string;
  shortTitle: string;
  severity: Severity;
  service: string;
  category: "Database / SQL" | "Data / ETL" | "SRE / Config" | "Concurrency / OCC" | "Pipeline / API" | "Custom";
  summary: string;
  symptom: string;
  slaTarget: string;
  rootCauseHint: string;
  primaryTool: ToolName;
  artifact: IncidentArtifact;
  tags: string[];
}

export interface AgentNode {
  id: AgentRole;
  label: string;
  subtitle: string;
  status: "idle" | "running" | "success" | "retrying" | "error" | "rolled_back";
  attempts: number;
  lastLatencyMs: number;
  tools: ToolName[];
  lastMessage: string;
}

export interface ToolCallRecord {
  id: string;
  tool: ToolName;
  agent: AgentRole;
  attempt: number;
  status: "ok" | "error" | "repaired" | "circuit_open" | "timeout" | "rate_limited";
  latencyMs: number;
  inputSummary: string;
  outputSummary: string;
  error?: string;
  repairDiff?: SchemaRepairResult;
  timestamp: string;
}

export interface SchemaRepairResult {
  repaired: boolean;
  appliedSteps: string[];
  beforeRaw: string;
  afterJson: string;
  attempts: number;
}

export interface StateEntry {
  key: string;
  value: unknown;
  version: number;
  updatedBy: AgentRole | "system";
  updatedAt: string;
  reason: string;
}

export interface Checkpoint {
  id: string;
  label: string;
  ledgerVersion: number;
  snapshot: Record<string, StateEntry>;
  createdAt: string;
  createdBy: AgentRole | "system";
  stateHash: string;
}

export interface AuditLogEntry {
  index: number;
  timestamp: string;
  actor: AgentRole | "system";
  action: "SET" | "COMMIT" | "CONFLICT" | "CHECKPOINT" | "ROLLBACK" | "TAMPER_TEST";
  key?: string;
  versionBefore: number;
  versionAfter: number;
  detail: string;
  prevHash: string;
  hash: string;
}

export interface LedgerVerificationReport {
  valid: boolean;
  checkedEntries: number;
  brokenAtIndex?: number;
  reason?: string;
}

export interface RollbackRecord {
  checkpointId: string;
  checkpointLabel: string;
  fromVersion: number;
  toVersion: number;
  restoredKeys: string[];
  diff: Array<{ key: string; before: string; after: string }>;
  reason: string;
  timestamp: string;
}

export interface MemoryItem {
  id: string;
  kind: "episodic" | "semantic";
  agent: AgentRole | "system";
  title: string;
  content: string;
  tokens: number;
  pinned: boolean;
  timestamp: string;
  evicted?: boolean;
}

export interface CompactionReport {
  compacted: boolean;
  budgetTokens: number;
  tokensBefore: number;
  tokensAfter: number;
  tokensSaved: number;
  savingsPct: number;
  evictedCount: number;
  pinnedRetained: number;
  summaryNote: string;
  timestamp: string;
}

export interface CircuitTransition {
  tool: ToolName;
  from: CircuitState;
  to: CircuitState;
  reason: string;
  timestamp: string;
}

export interface CircuitBreakerSnapshot {
  tool: ToolName;
  state: CircuitState;
  consecutiveFailures: number;
  failureThreshold: number;
  halfOpenSuccesses: number;
  halfOpenThreshold: number;
  recoveryCooldownMs: number;
  openedAt: number | null;
  totalCalls: number;
  totalFailures: number;
  totalRejected: number;
  lastError?: string;
  transitions: CircuitTransition[];
}

export type TraceEventKind =
  | "run_start"
  | "agent_start"
  | "agent_done"
  | "agent_retry"
  | "edge_active"
  | "tool_call"
  | "fault_injected"
  | "schema_repair"
  | "circuit_transition"
  | "state_commit"
  | "state_conflict"
  | "checkpoint_saved"
  | "rollback"
  | "memory_compaction"
  | "verify_result"
  | "run_complete"
  | "run_failed"
  | "bridge_info";

export interface TraceEvent {
  id: string;
  seq: number;
  timestamp: string;
  elapsedMs: number;
  kind: TraceEventKind;
  level: "info" | "warn" | "error" | "success";
  agent?: AgentRole;
  targetAgent?: AgentRole;
  tool?: ToolName;
  message: string;
  latencyMs?: number;
  payload?: Record<string, unknown>;
  repairDiff?: SchemaRepairResult;
}

export interface RunMetrics {
  elapsedMs: number;
  status: "idle" | "running" | "resolved" | "failed" | "aborted";
  mode: RunMode;
  faultsInjected: number;
  faultsAutoHealed: number;
  retriesExecuted: number;
  schemaRepairs: number;
  circuitTrips: number;
  occConflicts: number;
  occVersion: number;
  rollbacks: number;
  tokensBeforeCompaction: number;
  tokensAfterCompaction: number;
  tokensSaved: number;
  tokensSavedPct: number;
  verificationPassed: boolean;
  assertionsPassed: number;
  assertionsTotal: number;
  auditEntries: number;
  auditIntegrityValid: boolean;
  attemptCount: number;
  runtimeSource: RuntimeBackendMode;
  llmFallbackUsed: boolean;
}

export interface RunTrace {
  runId: string;
  scenarioId: ScenarioId;
  scenarioTitle: string;
  mode: RunMode;
  startedAt: string;
  completedAt?: string;
  activePatchCode: string;
  brokenCode: string;
  patchedCode: string;
  rootCauseSummary: string;
  agents: AgentNode[];
  events: TraceEvent[];
  toolCalls: ToolCallRecord[];
  circuitBreakers: CircuitBreakerSnapshot[];
  ledgerEntries: StateEntry[];
  checkpoints: Checkpoint[];
  auditLog: AuditLogEntry[];
  auditReport: LedgerVerificationReport;
  rollbacks: RollbackRecord[];
  memoryItems: MemoryItem[];
  compactionReport: CompactionReport;
  verification: VerificationResult | null;
  metrics: RunMetrics;
  activeFaults: FaultSpec[];
  activeEdge: { from: AgentRole; to: AgentRole; style: "normal" | "retry" | "rollback" | "fault" } | null;
}

export interface BenchmarkScenarioRow {
  scenarioId: ScenarioId;
  title: string;
  faults: FaultType[];
  baseline: {
    resolved: boolean;
    elapsedMs: number;
    faultsEncountered: number;
    autoHealed: number;
    rollbacks: number;
    schemaRepairs: number;
    tokensSavedPct: number;
    failureReason?: string;
  };
  resilient: {
    resolved: boolean;
    elapsedMs: number;
    faultsEncountered: number;
    autoHealed: number;
    rollbacks: number;
    schemaRepairs: number;
    tokensSavedPct: number;
    circuitTrips: number;
    auditValid: boolean;
  };
}

export interface BenchmarkReport {
  executedAt: string;
  seed: number;
  faultProfile: FaultType[];
  rows: BenchmarkScenarioRow[];
  summary: {
    baselineSuccessRate: number;
    resilientSuccessRate: number;
    baselineAvgLatencyMs: number;
    resilientAvgLatencyMs: number;
    totalFaultsHealed: number;
    totalRollbacks: number;
    totalSchemaRepairs: number;
    totalCircuitTrips: number;
    avgTokensSavedPct: number;
  };
}

export interface ByokConfig {
  enabled: boolean;
  provider: "gemini" | "openai";
  apiKey: string;
  model: string;
}

export interface BridgeConfig {
  enabled: boolean;
  baseUrl: string;
}

export interface GitHubDiagnosticIssue {
  number: number;
  title: string;
  state: string;
  labels: string[];
  comments: number;
  createdAt: string;
  url: string;
  isPullRequest: boolean;
  triageCategory: "bug/reliability" | "performance" | "security/auth" | "docs/dx" | "feature/other";
  severityScore: number;
  recommendedAction: string;
}

export interface GitHubDiagnosticReport {
  repo: string;
  fetchedAt: string;
  source: "live_github_api" | "circuit_fallback_cached";
  httpStatus?: number;
  error?: string;
  stars?: number;
  openIssuesCount?: number;
  forks?: number;
  language?: string;
  defaultBranch?: string;
  license?: string;
  issues: GitHubDiagnosticIssue[];
  summary: string;
  circuitSnapshot: CircuitBreakerSnapshot;
  agentNotes: string[];
}

export interface CustomIncidentInput {
  mode: "sql" | "json";
  title: string;
  code: string;
}

export type WorkerInboundMessage =
  | {
      type: "START_RUN";
      payload: {
        scenarioId: ScenarioId;
        mode: RunMode;
        enabledFaults: FaultType[];
        seed?: number;
        pacingMs?: number;
        customInput?: CustomIncidentInput;
        byok?: ByokConfig;
        overridePatchCode?: string;
      };
    }
  | {
      type: "INJECT_FAULT";
      payload: { faultType: FaultType; targetTool?: ToolName };
    }
  | {
      type: "START_BENCHMARK";
      payload: { seed?: number; faults?: FaultType[] };
    }
  | { type: "ABORT_RUN" };

export type WorkerOutboundMessage =
  | { type: "RUN_SNAPSHOT"; trace: RunTrace; latestEvent?: TraceEvent }
  | { type: "RUN_DONE"; trace: RunTrace }
  | { type: "BENCHMARK_PROGRESS"; completed: number; total: number; scenarioId: ScenarioId }
  | { type: "BENCHMARK_DONE"; report: BenchmarkReport }
  | { type: "ERROR"; message: string };
