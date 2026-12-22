"""Comprehensive test suite for AegisMesh backend runtime, sandboxes, chaos recovery, and API."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict

# Ensure backend package is importable regardless of cwd.
BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from aegismesh.agents import DiagnosisSchema
from aegismesh.app import app
from aegismesh.memory import DualMemoryStore, estimate_tokens
from aegismesh.models import FaultMode, FaultSpec, IncidentKind
from aegismesh.orchestrator import AegisOrchestrator, run_benchmark, run_incident_sync
from aegismesh.resilience import (
    CircuitBreaker,
    CircuitState,
    SchemaRepairError,
    TokenBucketRateLimiter,
    compute_backoff_ms,
    validate_and_repair_json,
)
from aegismesh.scenarios import (
    SCENARIOS,
    build_custom_incident,
    get_scenario,
    verify_etl_nan_drift,
    verify_inventory_occ_race,
    verify_pagination_cursor_bug,
    verify_retry_storm_config,
    verify_sql_fanout_revenue,
)
from aegismesh.state_ledger import StateLedger, VersionConflictError
from aegismesh.tools import audit_python_ast, run_python_in_sandbox


client = TestClient(app)


# ---------------------------------------------------------------------------
# 1. StateLedger OCC, checkpoint rollback, merge & SHA-256 tamper-evident chain
# ---------------------------------------------------------------------------


def test_state_ledger_occ_conflict_blocks_stale_write() -> None:
    ledger = StateLedger()
    v1 = ledger.commit({"plan": {"step": 1}}, actor="Supervisor")
    assert v1 == 1
    assert ledger.version_of("plan") == 1

    # Concurrent writer advances 'plan' to v2.
    ledger.commit({"plan": {"step": 2}}, actor="Watcher")
    assert ledger.version_of("plan") == 2

    # Stale writer expecting v1 must raise VersionConflictError without mutating.
    with pytest.raises(VersionConflictError) as exc_info:
        ledger.commit({"plan": {"step": 99}}, actor="StaleAgent", expected_versions={"plan": 1})
    assert exc_info.value.expected_version == 1
    assert exc_info.value.actual_version == 2
    assert ledger.get_value("plan") == {"step": 2}
    assert ledger.conflict_count == 1
    assert ledger.verify_audit_chain() == (True, None)


def test_state_ledger_commit_with_merge_resolves_conflict() -> None:
    ledger = StateLedger()
    ledger.commit({"plan": {"a": 1, "b": 2}}, actor="Supervisor")
    ledger.commit({"plan": {"a": 1, "b": 2, "concurrent": True}}, actor="Watcher")

    _, merged = ledger.commit_with_merge(
        "plan",
        {"a": 1, "diagnosis": "fanout"},
        actor="RootCause",
        expected_version=1,
    )
    assert merged is True
    assert ledger.get_value("plan") == {"a": 1, "b": 2, "concurrent": True, "diagnosis": "fanout"}
    assert ledger.conflict_count == 1
    assert ledger.verify_audit_chain() == (True, None)


def test_state_ledger_checkpoint_and_deterministic_rollback() -> None:
    ledger = StateLedger()
    ledger.commit({"artifact": "SELECT 1;", "status": "baseline"}, actor="Supervisor")
    chk = ledger.create_checkpoint("safe_point", actor="Supervisor")
    ledger.commit({"artifact": "BROKEN SQL", "status": "staged"}, actor="Synthesizer")
    assert ledger.get_value("artifact") == "BROKEN SQL"

    ledger.rollback(chk.checkpoint_id, actor="Verifier", reason="regression caught")
    assert ledger.get_value("artifact") == "SELECT 1;"
    assert ledger.get_value("status") == "baseline"
    assert ledger.rollback_count == 1
    assert ledger.verify_audit_chain() == (True, None)


def test_state_ledger_detects_audit_chain_tampering() -> None:
    ledger = StateLedger()
    ledger.commit({"k": "v1"}, actor="A")
    ledger.commit({"k": "v2"}, actor="B")
    ok, err = ledger.verify_audit_chain()
    assert ok is True and err is None

    # Tamper directly with private audit log entry detail.
    ledger._audit_log[0].detail = "TAMPERED"
    ok_after, err_after = ledger.verify_audit_chain()
    assert ok_after is False
    assert err_after is not None and "hash mismatch" in err_after


# ---------------------------------------------------------------------------
# 2. Dual Episodic + Semantic Memory Compaction
# ---------------------------------------------------------------------------


def test_memory_compaction_saves_tokens_and_preserves_pinned_anchors() -> None:
    mem = DualMemoryStore(budget_tokens=140)
    mem.add_semantic("root_cause", "Many-to-many SQL join inflates revenue by 4x.", pinned=True)
    mem.add_semantic("strategy", "Pre-aggregate order_items and refunds in CTEs.", pinned=True)
    for i in range(6):
        mem.add_episodic(
            f"raw_tool_dump_{i}",
            " ".join([f"row_{i}_col_{j}=12345.67" for j in range(18)]),
            pinned=False,
        )

    before = mem.active_tokens()
    report = mem.compact(budget_tokens=140, keep_recent_episodic=1)
    assert report.tokens_before == before
    assert report.tokens_after < report.tokens_before
    assert report.tokens_saved > 0
    assert report.savings_pct > 20.0
    assert report.items_evicted >= 4
    assert report.pinned_preserved == 2

    ctx = mem.build_prompt_context()
    assert "Many-to-many SQL join inflates revenue by 4x." in ctx
    assert "Pre-aggregate order_items and refunds in CTEs." in ctx
    assert estimate_tokens(ctx) > 0


# ---------------------------------------------------------------------------
# 3. Resilience Primitives: CircuitBreaker, RateLimiter, Backoff, SchemaRepair
# ---------------------------------------------------------------------------


def test_circuit_breaker_full_lifecycle_closed_open_half_open_closed() -> None:
    now_ms = [0.0]
    cb = CircuitBreaker(
        "probe",
        failure_threshold=2,
        recovery_timeout_ms=50,
        clock_ms=lambda: now_ms[0],
    )
    assert cb.state == CircuitState.CLOSED
    assert cb.allow_request() == (True, None)

    assert cb.record_failure("429") is None
    assert cb.state == CircuitState.CLOSED
    t1 = cb.record_failure("timeout")
    assert cb.state == CircuitState.OPEN
    assert t1 is not None and "CLOSED->OPEN" in t1

    # Still within cooldown -> blocked.
    now_ms[0] = 20.0
    allowed, _ = cb.allow_request()
    assert allowed is False

    # Past cooldown -> HALF_OPEN probe allowed.
    now_ms[0] = 60.0
    allowed, t2 = cb.allow_request()
    assert allowed is True
    assert cb.state == CircuitState.HALF_OPEN
    assert t2 is not None and "OPEN->HALF_OPEN" in t2

    # Probe succeeds -> CLOSED.
    t3 = cb.record_success()
    assert cb.state == CircuitState.CLOSED
    assert t3 is not None and "HALF_OPEN->CLOSED" in t3
    assert cb.trip_count == 1
    assert cb.recovery_count == 1


def test_circuit_breaker_half_open_failure_reopens() -> None:
    now_ms = [0.0]
    cb = CircuitBreaker("probe", failure_threshold=1, recovery_timeout_ms=30, clock_ms=lambda: now_ms[0])
    cb.record_failure("err")
    assert cb.state == CircuitState.OPEN
    now_ms[0] = 40.0
    assert cb.allow_request()[0] is True
    assert cb.state == CircuitState.HALF_OPEN
    cb.record_failure("probe_err")
    assert cb.state == CircuitState.OPEN


def test_token_bucket_rate_limiter_and_deterministic_backoff() -> None:
    now = [0.0]
    limiter = TokenBucketRateLimiter(capacity=2.0, refill_per_sec=1.0, clock_sec=lambda: now[0])
    assert limiter.try_acquire(1.0) == (True, 0.0)
    assert limiter.try_acquire(1.0) == (True, 0.0)
    ok, wait_s = limiter.try_acquire(1.0)
    assert ok is False and wait_s == pytest.approx(1.0)
    now[0] = 1.5
    assert limiter.try_acquire(1.0)[0] is True

    b1 = compute_backoff_ms(2, base_ms=10.0, cap_ms=100.0, seed=42)
    b2 = compute_backoff_ms(2, base_ms=10.0, cap_ms=100.0, seed=42)
    assert b1 == b2
    assert 10.0 <= b1 <= 20.0


def test_schema_repair_recovers_malformed_json_envelope() -> None:
    malformed = (
        "Here is output:\n```json\n"
        "{root_cause: 'Join fanout doubles totals across items and refunds', "
        '"defect_class": "sql_fanout", '
        '"impact_summary": "Inflated revenue", '
        '"recommended_strategy": "Use separate CTEs", '
        '"evidence": ["delta=+200.0"], '
        "\n```"
    )
    model, steps = validate_and_repair_json(malformed, DiagnosisSchema, max_repairs=3)
    assert model.defect_class == "sql_fanout"
    assert len(steps) >= 2


def test_schema_repair_fills_defaults_and_coerces_types() -> None:
    class Sample(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)
        retries: int
        jitter: bool
        note: str

    model, steps = validate_and_repair_json(
        {"retries": "3", "jitter": "true", "rogue": 123},
        Sample,
        defaults={"note": "auto-filled"},
    )
    assert model.retries == 3
    assert model.jitter is True
    assert model.note == "auto-filled"
    assert any("coerced_int:retries" in s for s in steps)
    assert any("coerced_bool:jitter" in s for s in steps)
    assert any("filled_missing_field:note" in s for s in steps)
    assert any("stripped_extra_field:rogue" in s for s in steps)


def test_schema_repair_rejects_unrecoverable_garbage() -> None:
    with pytest.raises(SchemaRepairError):
        validate_and_repair_json("<<<not json at all>>>", DiagnosisSchema, max_repairs=2)


# ---------------------------------------------------------------------------
# 4. Sandbox Security (AST + SQLite Guardrails + No-Network Subprocess)
# ---------------------------------------------------------------------------


def test_ast_audit_blocks_dangerous_python_imports_and_calls() -> None:
    bad_code = "import os\nimport subprocess\ndef transform_transactions(rows):\n    return eval('1+1')\n"
    res = audit_python_ast(bad_code)
    assert res.safe is False
    assert any("os" in i for i in res.issues)
    assert any("eval" in i for i in res.issues)


def test_python_sandbox_executes_safe_code_in_isolated_subprocess() -> None:
    payload, _, stderr, _, ast_res = run_python_in_sandbox(
        "def add(a, b):\n    return a + b\n",
        "print('__AEGIS_JSON__:' + json.dumps({'sum': add(19, 23)}))",
    )
    assert ast_res.safe is True
    assert stderr == ""
    assert payload == {"sum": 42}


def test_all_five_broken_artifacts_genuinely_fail_sandboxes() -> None:
    assert verify_sql_fanout_revenue(get_scenario("sql-fanout-revenue").broken_artifact).passed is False
    assert verify_etl_nan_drift(get_scenario("etl-nan-drift").broken_artifact).passed is False
    assert verify_retry_storm_config(get_scenario("retry-storm-config").broken_artifact).passed is False
    assert verify_inventory_occ_race(get_scenario("inventory-occ-race").broken_artifact).passed is False
    assert verify_pagination_cursor_bug(get_scenario("pagination-cursor-bug").broken_artifact).passed is False


# ---------------------------------------------------------------------------
# 5. End-to-End 5-Scenario Execution (Clean + Every Individual Chaos Fault)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scenario_id", list(SCENARIOS.keys()))
def test_aegismesh_resolves_all_five_scenarios_cleanly(scenario_id: str) -> None:
    trace = run_incident_sync(scenario_id, fault_modes=[], mode="aegismesh")
    assert trace.status == "resolved"
    assert trace.metrics.resolved is True
    assert trace.baseline_verification is not None and trace.baseline_verification.passed is False
    assert trace.final_verification is not None and trace.final_verification.passed is True
    assert trace.metrics.audit_chain_valid is True
    assert trace.metrics.ledger_version >= 4
    assert trace.compaction_report is not None and trace.compaction_report.tokens_saved > 0


@pytest.mark.parametrize(
    "fault_mode",
    [
        FaultMode.RATE_LIMIT_429,
        FaultMode.TOOL_TIMEOUT,
        FaultMode.CORRUPTED_JSON,
        FaultMode.STATE_VERSION_CONFLICT,
        FaultMode.BAD_PATCH_REGRESSION,
    ],
)
def test_aegismesh_heals_each_individual_chaos_fault(fault_mode: FaultMode) -> None:
    trace = run_incident_sync("sql-fanout-revenue", fault_modes=[fault_mode], mode="aegismesh", seed=99)
    assert trace.status == "resolved"
    assert trace.metrics.faults_injected >= 1
    assert trace.metrics.faults_auto_healed >= 1
    assert trace.metrics.audit_chain_valid is True

    if fault_mode == FaultMode.RATE_LIMIT_429:
        assert trace.metrics.circuit_trips >= 1
        assert trace.metrics.circuit_recoveries >= 1
    elif fault_mode == FaultMode.CORRUPTED_JSON:
        assert trace.metrics.schema_repairs >= 1
    elif fault_mode == FaultMode.STATE_VERSION_CONFLICT:
        assert trace.metrics.occ_conflicts >= 1
    elif fault_mode == FaultMode.BAD_PATCH_REGRESSION:
        assert trace.metrics.rollbacks >= 1
        assert trace.metrics.attempts >= 2
        assert any(v.regression_detected for v in trace.verification_history)


def test_baseline_fails_when_chaos_faults_injected() -> None:
    for fault in (
        FaultMode.RATE_LIMIT_429,
        FaultMode.TOOL_TIMEOUT,
        FaultMode.CORRUPTED_JSON,
        FaultMode.STATE_VERSION_CONFLICT,
        FaultMode.BAD_PATCH_REGRESSION,
    ):
        trace = run_incident_sync("sql-fanout-revenue", fault_modes=[fault], mode="baseline", seed=42)
        assert trace.status == "failed"
        assert trace.metrics.resolved is False


def test_combined_all_five_faults_on_all_five_scenarios_benchmark() -> None:
    result = run_benchmark(seed=42)
    assert result.total_scenarios == 5
    assert result.baseline_resolved_count == 0
    assert result.aegismesh_resolved_count == 5
    assert result.aegismesh_success_rate_pct == 100.0
    assert result.total_faults_injected >= 25
    assert result.total_faults_healed >= 25
    assert result.total_rollbacks >= 5
    assert result.total_occ_conflicts >= 5
    assert result.total_schema_repairs >= 5
    assert result.total_circuit_trips >= 5
    assert result.all_audit_chains_valid is True
    assert result.avg_token_savings_pct > 0.0


def test_custom_json_config_incident_repairs_dynamically() -> None:
    custom_cfg = json.dumps(
        {
            "service": "checkout-edge",
            "timeout_ms": 9500,
            "max_retries": 7,
            "backoff_strategy": "none",
            "backoff_base_ms": 0,
            "backoff_cap_ms": 0,
            "jitter": False,
            "max_concurrency": 400,
            "retry_budget_pct": 95,
            "rate_limit_rps": 3000,
            "circuit_breaker": {"enabled": False, "failure_threshold": 40, "recovery_timeout_ms": 90000},
        }
    )
    inc = build_custom_incident(
        title="Custom checkout gateway retry storm",
        kind="json_config",
        artifact=custom_cfg,
        symptom="Severe downstream 503 storm",
        sla_latency_ms=1000,
    )
    assert inc.kind == IncidentKind.JSON_CONFIG
    trace = AegisOrchestrator().run_sync(
        inc,
        faults=[FaultSpec(mode=FaultMode.CORRUPTED_JSON, max_triggers=1)],
        mode="aegismesh",
    )
    assert trace.status == "resolved"
    repaired = json.loads(trace.final_artifact)
    assert repaired["timeout_ms"] <= 1000
    assert repaired["jitter"] is True
    assert repaired["circuit_breaker"]["enabled"] is True


def test_custom_sql_incident_repaired_and_verified() -> None:
    custom_sql = (
        "SELECT o.region, SUM(oi.qty * oi.unit_price) AS gross_revenue, "
        "SUM(r.amount) AS refund_total, 0 AS net_revenue "
        "FROM orders o JOIN order_items oi ON oi.order_id = o.order_id "
        "JOIN refunds r ON r.order_id = o.order_id GROUP BY o.region"
    )
    inc = build_custom_incident(
        title="Custom SQL revenue fanout",
        kind="sql",
        artifact=custom_sql,
        symptom="Gross doubled on orders with multiple refunds",
    )
    trace = AegisOrchestrator().run_sync(inc, mode="aegismesh")
    assert trace.status == "resolved"
    assert trace.final_verification is not None and trace.final_verification.passed is True


# ---------------------------------------------------------------------------
# 6. FastAPI REST & SSE Endpoints
# ---------------------------------------------------------------------------


def test_api_health_and_scenarios_endpoints() -> None:
    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    body = r_health.json()
    assert body["status"] == "ok"
    assert body["scenarios"] == 5

    r_scen = client.get("/api/scenarios")
    assert r_scen.status_code == 200
    scenarios = r_scen.json()
    assert len(scenarios) == 5
    ids = {s["id"] for s in scenarios}
    assert ids == set(SCENARIOS.keys())


def test_api_run_lifecycle_and_sse_stream() -> None:
    resp = client.post(
        "/api/runs",
        json={
            "scenario_id": "retry-storm-config",
            "mode": "aegismesh",
            "faults": [
                {"mode": "rate_limit_429", "max_triggers": 2},
                {"mode": "bad_patch_regression", "max_triggers": 1},
            ],
            "seed": 7,
        },
    )
    assert resp.status_code == 200
    trace = resp.json()
    assert trace["status"] == "resolved"
    run_id = trace["run_id"]

    r_get = client.get(f"/api/runs/{run_id}")
    assert r_get.status_code == 200
    assert r_get.json()["run_id"] == run_id

    r_sse = client.get(f"/api/runs/{run_id}/stream")
    assert r_sse.status_code == 200
    assert "text/event-stream" in r_sse.headers["content-type"]
    text = r_sse.text
    assert "event: run_started" in text
    assert "event: rollback_executed" in text
    assert "event: run_completed" in text
    assert "event: done" in text


def test_api_custom_run_and_benchmark_endpoints() -> None:
    r_custom = client.post(
        "/api/runs/custom",
        json={
            "title": "API Custom Config Check",
            "kind": "json_config",
            "artifact": json.dumps(
                {
                    "service": "api-gw",
                    "timeout_ms": 5000,
                    "max_retries": 6,
                    "backoff_strategy": "none",
                    "jitter": False,
                    "max_concurrency": 300,
                }
            ),
            "sla_latency_ms": 1200,
        },
    )
    assert r_custom.status_code == 200
    assert r_custom.json()["status"] == "resolved"

    r_bench = client.post("/api/runs/benchmark?seed=42")
    assert r_bench.status_code == 200
    bench = r_bench.json()
    assert bench["total_scenarios"] == 5
    assert bench["aegismesh_resolved_count"] == 5
    assert bench["baseline_resolved_count"] == 0


def test_api_live_sse_stream_endpoint() -> None:
    r_live = client.get(
        "/api/stream/live?scenario_id=etl-nan-drift&faults=corrupted_json,state_version_conflict"
    )
    assert r_live.status_code == 200
    assert "text/event-stream" in r_live.headers["content-type"]
    assert "event: schema_repaired" in r_live.text
    assert "event: state_conflict" in r_live.text
    assert "event: done" in r_live.text
