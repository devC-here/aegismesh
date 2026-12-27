# `archive/zyrelyx-agent/tests` — Backend Test Suite

## Purpose & Role

32 `pytest` tests covering DAG orchestration, circuit breakers, OCC rollback, SHA-256 integrity, and sandboxes.

## Core Files & Key Symbols

| File | Size | Lines | Key Symbols / Summary |
| :--- | ---: | ---: | :--- |
| `test_aegismesh.py` | 18.8 KB | 511 | Comprehensive test suite for AegisMesh backend runtime, sandboxes, chaos recovery, and API. · Funcs: `test_state_ledger_occ_conflict_blocks_stale_write`, `test_state_ledger_commit_with_merge_resolves_conflict`, `test_state_ledger_checkpoint_and_deterministic_rollback`, `test_state_ledger_detects_audit_chain_tampering`, `test_memory_compaction_saves_tokens_and_preserves_pinned_anchors`, `test_circuit_breaker_full_lifecycle_closed_open_half_open_closed`, `test_circuit_breaker_half_open_failure_reopens`, `test_token_bucket_rate_limiter_and_deterministic_backoff`, `test_schema_repair_recovers_malformed_json_envelope`, `test_schema_repair_fills_defaults_and_coerces_types`, `test_schema_repair_rejects_unrecoverable_garbage`, `test_ast_audit_blocks_dangerous_python_imports_and_calls`... |

## Governing `AGENTS.md` Rules

- See [`../../../AGENTS.md`](../../../AGENTS.md).
