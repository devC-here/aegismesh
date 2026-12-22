"""Strict Pydantic v2 schemas for the AegisMesh multi-agent runtime."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str) -> str:
    """Generate a compact deterministic-prefix identifier."""
    return f"{prefix}_{uuid4().hex[:10]}"


class AgentRole(str, Enum):
    """Specialist roles in the 5-agent Supervisor/Specialist DAG."""

    SUPERVISOR = "SupervisorPlanner"
    ROOT_CAUSE = "TelemetryRootCauseAgent"
    SYNTHESIZER = "PatchSynthesizerAgent"
    VERIFIER = "SandboxVerifierAgent"
    AUDITOR = "GuardrailChaosAuditor"


class FaultMode(str, Enum):
    """Supported chaos fault injection modes."""

    RATE_LIMIT_429 = "rate_limit_429"
    TOOL_TIMEOUT = "tool_timeout"
    CORRUPTED_JSON = "corrupted_json"
    STATE_VERSION_CONFLICT = "state_version_conflict"
    BAD_PATCH_REGRESSION = "bad_patch_regression"


class CircuitState(str, Enum):
    """Circuit breaker lifecycle states."""

    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


class IncidentKind(str, Enum):
    """Executable artifact category for an incident."""

    SQL = "sql"
    PYTHON_ETL = "python_etl"
    JSON_CONFIG = "json_config"
    SQL_CONCURRENCY = "sql_concurrency"
    PYTHON_PAGINATION = "python_pagination"


class FaultSpec(BaseModel):
    """Configuration for a single injectable chaos fault."""

    model_config = ConfigDict(extra="forbid")

    mode: FaultMode
    enabled: bool = True
    target_tool: str | None = None
    probability: float = Field(default=1.0, ge=0.0, le=1.0)
    max_triggers: int = Field(default=1, ge=1, le=20)
    delay_ms: int = Field(default=0, ge=0, le=5000)


class Incident(BaseModel):
    """Full executable production incident specification."""

    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    service: str
    severity: Literal["SEV-1", "SEV-2", "SEV-3"] = "SEV-2"
    kind: IncidentKind
    summary: str
    symptom: str
    artifact_label: str
    broken_artifact: str
    expected_hints: list[str] = Field(default_factory=list)
    sla_latency_ms: int | None = None
    tags: list[str] = Field(default_factory=list)
    is_custom: bool = False


class ScenarioSummary(BaseModel):
    """Lightweight summary returned by GET /api/scenarios."""

    id: str
    title: str
    service: str
    severity: Literal["SEV-1", "SEV-2", "SEV-3"]
    kind: IncidentKind
    summary: str
    symptom: str
    artifact_label: str
    broken_artifact: str
    tags: list[str] = Field(default_factory=list)


class AgentMessage(BaseModel):
    """Structured message exchanged between DAG nodes."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: new_id("msg"))
    ts: str = Field(default_factory=utc_now_iso)
    sender: AgentRole
    recipient: AgentRole
    kind: Literal["plan", "diagnosis", "patch", "verification", "audit", "rollback", "repair"]
    summary: str
    payload: dict[str, Any] = Field(default_factory=dict)
    attempt: int = Field(default=1, ge=1)


class ToolCallRecord(BaseModel):
    """Observable execution record for a single tool invocation."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: new_id("tool"))
    ts: str = Field(default_factory=utc_now_iso)
    agent: AgentRole
    tool_name: str
    status: Literal["ok", "failed", "repaired", "circuit_open", "fault_injected", "timeout"]
    attempt: int = Field(default=1, ge=1)
    latency_ms: float = Field(default=0.0, ge=0.0)
    fault_injected: FaultMode | None = None
    schema_repaired: bool = False
    repair_steps: list[str] = Field(default_factory=list)
    error: str | None = None
    input_summary: str = ""
    output_summary: str = ""
    tokens_estimate: int = Field(default=0, ge=0)


class StateEntry(BaseModel):
    """Single versioned key-value entry stored in the OCC StateLedger."""

    model_config = ConfigDict(extra="forbid")

    key: str
    value: Any
    version: int = Field(ge=1)
    updated_by: str
    updated_at: str = Field(default_factory=utc_now_iso)


class AuditRecord(BaseModel):
    """Tamper-evident SHA-256 hash-chained ledger audit record."""

    model_config = ConfigDict(extra="forbid")

    seq: int = Field(ge=1)
    ts: str = Field(default_factory=utc_now_iso)
    action: Literal["commit", "conflict", "checkpoint", "rollback", "merge"]
    actor: str
    keys: list[str] = Field(default_factory=list)
    ledger_version: int = Field(ge=0)
    detail: str = ""
    prev_hash: str
    entry_hash: str


class Checkpoint(BaseModel):
    """Deterministic snapshot of the versioned StateLedger."""

    model_config = ConfigDict(extra="forbid")

    checkpoint_id: str
    label: str
    ledger_version: int = Field(ge=0)
    created_by: str
    created_at: str = Field(default_factory=utc_now_iso)
    snapshot: dict[str, StateEntry] = Field(default_factory=dict)
    audit_head_hash: str


class CircuitBreakerSnapshot(BaseModel):
    """Point-in-time snapshot of a per-tool circuit breaker."""

    model_config = ConfigDict(extra="forbid")

    tool_name: str
    state: CircuitState
    failure_count: int = Field(ge=0)
    success_count: int = Field(ge=0)
    failure_threshold: int = Field(ge=1)
    recovery_timeout_ms: int = Field(ge=0)
    transitions: list[str] = Field(default_factory=list)
    last_error: str | None = None
    opened_at_ms: float | None = None


class MemoryItem(BaseModel):
    """Item stored in Dual Episodic + Semantic Memory."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: new_id("mem"))
    store: Literal["episodic", "semantic"]
    kind: str
    content: str
    tokens: int = Field(ge=0)
    pinned: bool = False
    evicted: bool = False
    summary_ref: str | None = None
    ts: str = Field(default_factory=utc_now_iso)


class CompactionReport(BaseModel):
    """Measured token savings produced by context compaction."""

    model_config = ConfigDict(extra="forbid")

    budget_tokens: int = Field(ge=1)
    tokens_before: int = Field(ge=0)
    tokens_after: int = Field(ge=0)
    tokens_saved: int = Field(ge=0)
    savings_pct: float = Field(ge=0.0, le=100.0)
    items_evicted: int = Field(ge=0)
    pinned_preserved: int = Field(ge=0)
    semantic_anchors: list[str] = Field(default_factory=list)
    summary_text: str = ""


class VerificationAssertion(BaseModel):
    """Single deterministic sandbox verification assertion."""

    model_config = ConfigDict(extra="forbid")

    name: str
    passed: bool
    expected: Any = None
    actual: Any = None
    detail: str = ""


class VerificationResult(BaseModel):
    """Result from executing a candidate artifact inside the real sandbox."""

    model_config = ConfigDict(extra="forbid")

    passed: bool
    attempt: int = Field(ge=1)
    sandbox_kind: str
    assertions: list[VerificationAssertion] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)
    query_plan: list[str] = Field(default_factory=list)
    stdout: str = ""
    stderr: str = ""
    execution_ms: float = Field(default=0.0, ge=0.0)
    regression_detected: bool = False
    summary: str = ""


class TraceEvent(BaseModel):
    """Structured SSE streaming event emitted during DAG execution."""

    model_config = ConfigDict(extra="forbid")

    seq: int = Field(ge=1)
    ts: str = Field(default_factory=utc_now_iso)
    event_type: Literal[
        "run_started",
        "agent_started",
        "agent_completed",
        "message",
        "tool_call",
        "fault_injected",
        "circuit_transition",
        "schema_repaired",
        "state_commit",
        "state_conflict",
        "checkpoint_created",
        "rollback_executed",
        "memory_compacted",
        "verification",
        "patch_diff",
        "run_completed",
        "run_failed",
    ]
    agent: AgentRole | None = None
    title: str
    detail: str = ""
    latency_ms: float | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class RunMetrics(BaseModel):
    """Honest measured execution telemetry for a completed run."""

    model_config = ConfigDict(extra="forbid")

    elapsed_ms: float = Field(ge=0.0)
    resolved: bool
    attempts: int = Field(ge=0)
    total_tool_calls: int = Field(ge=0)
    faults_injected: int = Field(ge=0)
    faults_auto_healed: int = Field(ge=0)
    retries: int = Field(ge=0)
    schema_repairs: int = Field(ge=0)
    occ_conflicts: int = Field(ge=0)
    rollbacks: int = Field(ge=0)
    circuit_trips: int = Field(ge=0)
    circuit_recoveries: int = Field(ge=0)
    tokens_before_compaction: int = Field(ge=0)
    tokens_after_compaction: int = Field(ge=0)
    tokens_saved: int = Field(ge=0)
    token_savings_pct: float = Field(ge=0.0, le=100.0)
    ledger_version: int = Field(ge=0)
    audit_chain_valid: bool
    synthesizer_backend: Literal["deterministic_symbolic", "byok_gemini", "byok_openai", "byok_fallback_symbolic"] = (
        "deterministic_symbolic"
    )


class RunTrace(BaseModel):
    """Complete serializable audit and observability trace for one run."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    mode: Literal["aegismesh", "baseline"] = "aegismesh"
    status: Literal["resolved", "failed"]
    incident: Incident
    fault_specs: list[FaultSpec] = Field(default_factory=list)
    started_at: str = Field(default_factory=utc_now_iso)
    finished_at: str = Field(default_factory=utc_now_iso)
    original_artifact: str = ""
    final_artifact: str = ""
    root_cause: str = ""
    baseline_verification: VerificationResult | None = None
    final_verification: VerificationResult | None = None
    verification_history: list[VerificationResult] = Field(default_factory=list)
    messages: list[AgentMessage] = Field(default_factory=list)
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)
    events: list[TraceEvent] = Field(default_factory=list)
    state_snapshot: dict[str, StateEntry] = Field(default_factory=dict)
    checkpoints: list[Checkpoint] = Field(default_factory=list)
    audit_log: list[AuditRecord] = Field(default_factory=list)
    circuit_breakers: list[CircuitBreakerSnapshot] = Field(default_factory=list)
    compaction_report: CompactionReport | None = None
    metrics: RunMetrics


class RunRequest(BaseModel):
    """Payload accepted by POST /api/runs."""

    model_config = ConfigDict(extra="forbid")

    scenario_id: str = "sql-fanout-revenue"
    faults: list[FaultSpec] = Field(default_factory=list)
    mode: Literal["aegismesh", "baseline"] = "aegismesh"
    max_attempts: int = Field(default=4, ge=1, le=8)
    memory_budget_tokens: int = Field(default=220, ge=80, le=8000)
    seed: int = Field(default=42, ge=0)
    custom_artifact: str | None = None
    github_repo: str | None = None
    enable_github_diagnostics: bool = False


class CustomIncidentRequest(BaseModel):
    """Payload for submitting a custom SQL or JSON gateway config incident."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=3, max_length=120)
    kind: Literal["sql", "json_config"]
    artifact: str = Field(min_length=5, max_length=16000)
    symptom: str = Field(default="Custom incident submitted for autonomous diagnosis & repair.")
    sla_latency_ms: int = Field(default=1500, ge=50, le=60000)
    faults: list[FaultSpec] = Field(default_factory=list)
    mode: Literal["aegismesh", "baseline"] = "aegismesh"
    seed: int = Field(default=42, ge=0)


class BenchmarkScenarioRow(BaseModel):
    """Paired measured comparison between baseline and AegisMesh for one scenario."""

    model_config = ConfigDict(extra="forbid")

    scenario_id: str
    title: str
    fault_modes: list[str]
    baseline_resolved: bool
    aegismesh_resolved: bool
    baseline_elapsed_ms: float
    aegismesh_elapsed_ms: float
    baseline_error: str | None = None
    aegismesh_faults_injected: int
    aegismesh_faults_healed: int
    aegismesh_retries: int
    aegismesh_rollbacks: int
    aegismesh_occ_conflicts: int
    aegismesh_schema_repairs: int
    aegismesh_circuit_trips: int
    aegismesh_tokens_saved: int
    aegismesh_token_savings_pct: float
    audit_chain_valid: bool


class BenchmarkResult(BaseModel):
    """Measured headless benchmark report comparing baseline vs AegisMesh."""

    model_config = ConfigDict(extra="forbid")

    generated_at: str = Field(default_factory=utc_now_iso)
    python_version: str
    seed: int
    fault_modes: list[str]
    total_scenarios: int
    baseline_resolved_count: int
    aegismesh_resolved_count: int
    baseline_success_rate_pct: float
    aegismesh_success_rate_pct: float
    total_faults_injected: int
    total_faults_healed: int
    total_rollbacks: int
    total_occ_conflicts: int
    total_schema_repairs: int
    total_circuit_trips: int
    avg_token_savings_pct: float
    baseline_total_ms: float
    aegismesh_total_ms: float
    all_audit_chains_valid: bool
    rows: list[BenchmarkScenarioRow]
