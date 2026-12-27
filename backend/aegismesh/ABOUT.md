# `archive/zyrelyx-agent/backend/aegismesh` — AegisMesh Python Backend & Orchestrator

## Purpose & Role

FastAPI SSE bridge, CLI, 5-agent DAG orchestrator, resilience/circuit-breaker envelope, episodic+semantic memory, OCC SHA-256 ledger, and 5 executable incident sandboxes.

## Core Files & Key Symbols

| File | Size | Lines | Key Symbols / Summary |
| :--- | ---: | ---: | :--- |
| `__init__.py` | 1.4 KB | 66 | AegisMesh — Autonomous Fault-Tolerant Multi-Agent SRE & Data Remediation Runtime. |
| `agents.py` | 15.0 KB | 366 | 5-Agent Supervisor/Specialist DAG with real diagnostics and BYOK LLM + symbolic repair synthesis. · Classes: `DiagnosisSchema`, `PatchCandidateSchema`, `AuditVerdictSchema` · Funcs: `build_supervisor_plan`, `diagnose_from_telemetry`, `_repair_json_config_dynamically`, `_try_byok_llm_patch`, `synthesize_patch`, `audit_patch_and_run` |
| `app.py` | 7.2 KB | 235 | FastAPI REST + SSE streaming server for AegisMesh. · Funcs: `_store_run`, `_format_sse`, `health`, `get_scenarios`, `create_run`, `create_custom_run`, `trigger_benchmark`, `latest_benchmark`, `get_run`, `async stream_run`, `async stream_live_run` · Routes: `app.get('/api/health')`, `app.get('/api/scenarios', response_model=list[ScenarioSummary])`, `app.post('/api/runs', response_model=RunTrace)`, `app.post('/api/runs/custom', response_model=RunTrace)`, `app.post('/api/runs/benchmark', response_model=BenchmarkResult)` |
| `cli.py` | 5.1 KB | 116 | Command-line interface for AegisMesh runs and chaos benchmarks. · Funcs: `_parse_faults`, `main` · CLI: `--scenario`, `--faults`, `--mode`, `--seed`, `--json`, `--output` · `__main__` |
| `memory.py` | 6.7 KB | 166 | Dual Episodic + Semantic Memory store with token-budget context compaction. · Classes: `DualMemoryStore(add_episodic, add_semantic, active_items, active_tokens, semantic_anchors, compact...)` · Funcs: `estimate_tokens` |
| `models.py` | 13.0 KB | 435 | Strict Pydantic v2 schemas for the AegisMesh multi-agent runtime. · Classes: `AgentRole`, `FaultMode`, `CircuitState`, `IncidentKind`, `FaultSpec`, `Incident`, `ScenarioSummary`, `AgentMessage`... · Funcs: `utc_now_iso`, `new_id` |
| `orchestrator.py` | 42.5 KB | 998 | Async 5-Agent Supervisor/Specialist DAG orchestrator with live SSE streaming and benchmarking. · Classes: `AegisOrchestrator(_emit, _sleep_ms, _invoke_with_resilience, run_sync, stream_run)` · Funcs: `run_incident_sync`, `run_benchmark` |
| `resilience.py` | 16.1 KB | 421 | Production fault-tolerance primitives: circuit breaker, rate limiter, schema repair, chaos injector. · Classes: `CircuitOpenError`, `RateLimitError`, `ToolTimeoutError`, `SchemaRepairError`, `CircuitBreaker(_transition, allow_request, retry_after_ms, record_success, record_failure, snapshot)`, `TokenBucketRateLimiter(_refill, try_acquire)`, `ChaosFaultInjector(total_injected, triggered_count, should_inject)` · Funcs: `compute_backoff_ms`, `_extract_json_object`, `_quote_unquoted_keys`, `_normalize_single_quoted_tokens`, `validate_and_repair_json` |
| `scenarios.py` | 36.4 KB | 970 | Five real executable production incident scenarios + custom SQL/JSON incident builder. · Funcs: `build_revenue_db`, `_ground_truth_revenue`, `verify_sql_fanout_revenue`, `verify_etl_nan_drift`, `verify_retry_storm_config`, `verify_inventory_occ_race`, `verify_pagination_cursor_bug`, `list_scenarios`, `get_scenario`, `get_verifier`, `build_custom_incident` |
| `state_ledger.py` | 11.1 KB | 314 | Versioned OCC StateLedger with deterministic checkpointing and SHA-256 audit chain. · Classes: `VersionConflictError`, `StateLedger(ledger_version, conflict_count, rollback_count, audit_head_hash, _append_audit, get...)` · Funcs: `_canonical_json`, `compute_audit_hash` |
| `tools.py` | 16.3 KB | 435 | Real sandboxed executable tools: SQLite runner, AST/subprocess Python sandbox, config validator, GitHub probe. · Classes: `ASTAuditResult`, `CircuitBreakerCfg`, `GatewayConfig` · Funcs: `audit_python_ast`, `run_python_in_sandbox`, `inspect_sqlite_schema`, `run_sqlite_read_query`, `validate_retry_config`, `fetch_github_repo_diagnostics`, `is_finite_number` |

## Governing `AGENTS.md` Rules

- See [`../../../../AGENTS.md`](../../../../AGENTS.md).
