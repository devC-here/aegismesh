# AegisMesh — Technical Architecture

> **Autonomous Fault-Tolerant Multi-Agent SRE & Data Remediation Runtime**
> Built for the **Zyrelyx Global AI Hackathon** (December 2026) — MIT License.

AegisMesh treats autonomous incident remediation as a **fault-tolerant distributed runtime problem**, not a fragile prompt chain. Every agent step executes against real sandboxed tools, versioned state protected by Optimistic Concurrency Control (OCC), a tamper-evident SHA-256 audit log, dual episodic/semantic memory with token-budget compaction, and a chaos-tested resilience layer.

---

## 1. Dual-Runtime Architecture Overview

AegisMesh ships **two architecturally symmetric runtimes** sharing the same schemas, 5-agent DAG topology, state-ledger invariants, resilience state machines, and 5 executable remediation scenarios:

| Layer | In-Browser Runtime (`web/src/engine/`) | Python Runtime (`backend/aegismesh/`) |
| :--- | :--- | :--- |
| **Execution Host** | Dedicated WebWorker (zero backend cold start on GitHub Pages) | FastAPI + async orchestrator + SSE streaming + CLI |
| **State Ledger** | OCC versioned store + checkpoint rollback + SHA-256 hash chain | OCC versioned store (`VersionConflictError`) + SHA-256 audit chain |
| **Memory** | Episodic + semantic store with pinned-anchor context compaction | Episodic + semantic store with pinned-anchor context compaction |
| **Resilience** | Per-tool Circuit Breaker, backoff, schema repair, chaos injector | Per-tool Circuit Breaker, token-bucket limiter, jittered backoff, schema repair, chaos injector |
| **Sandboxed Tools** | Relational join/CTE evaluator, ETL transform runner, retry-storm simulator, OCC checkout simulator, cursor pagination runner, live GitHub REST diagnostics | Real `sqlite3` executor + `EXPLAIN QUERY PLAN`, AST analyzer + isolated Python `-I -S` subprocess runner (scrubbed env, blocked socket), JSON config validator, optional HTTP/GitHub fetcher |
| **Patch Synthesis** | Deterministic symbolic repair engine + optional session-only BYOK LLM routing with circuit-breaker fallback | Deterministic symbolic SQL/AST/config repair engine + optional BYOK Gemini/OpenAI HTTP routing via `httpx` with circuit-breaker fallback |

An optional **FastAPI Bridge** in the web cockpit (`Settings / Bridge`) lets users stream traces from a local Python server (`http://localhost:8000`) via Server-Sent Events (SSE) while keeping the public GitHub Pages deployment 100% self-contained and incognito-safe.

---

## 2. Multi-Agent Supervisor/Specialist DAG

Five specialized agents coordinate through explicit versioned state handoffs rather than passing unbounded raw chat histories. When `SandboxVerifierAgent` catches a failing assertion or injected regression, control loops back through a checkpoint rollback to `PatchSynthesizerAgent` rather than committing a broken fix.

```mermaid
flowchart TD
    Incident["Incident Input (SQL / ETL / Config / OCC / Pagination / Custom)"]
    Sup["SupervisorPlanner (DAG Router & Budget Governor)"]
    RCA["TelemetryRootCauseAgent (Diagnostics & EXPLAIN / AST)"]
    Synth["PatchSynthesizerAgent (Symbolic Repair or BYOK LLM)"]
    Ver["SandboxVerifierAgent (Real Execution & Assertion Suite)"]
    Audit["GuardrailChaosAuditor (Circuit Breaker & Audit Chain Gate)"]
    Ledger[("OCC State Ledger & SHA-256 Audit Log")]
    Mem[("Episodic / Semantic Memory & Compactor")]
    Done["Verified Remediation & RunTrace"]

    Incident --> Sup
    Sup -->|"1. Dispatch diagnosis"| RCA
    RCA -->|"2. Pin causal anchors"| Mem
    RCA -->|"3. Commit RCA findings (OCC v+1)"| Ledger
    Sup -->|"4. Synthesize candidate patch"| Synth
    Mem -->|"Compacted causal context"| Synth
    Synth -->|"5. Stage patch + checkpoint"| Ledger
    Synth -->|"6. Execute in sandbox"| Ver
    Ver -->|"Pass: all assertions green"| Audit
    Ver -->|"Fail / Bad-patch regression: rollback checkpoint"| Ledger
    Ledger -.->|"Retry with failure feedback"| Synth
    Audit -->|"7. Verify SHA-256 chain & guardrails"| Ledger
    Audit -->|"Emit final RunMetrics + RunTrace"| Done
```

### Agent Responsibilities

1. **`SupervisorPlanner`** — Validates the incoming `Incident`, allocates retry/token budgets, snapshots initial checkpoints, routes specialist stages, and decides termination vs bounded retry.
2. **`TelemetryRootCauseAgent`** — Executes real inspection tools (`sqlite3` schema + `EXPLAIN QUERY PLAN`, Python AST inspection, config bounds validation, or live GitHub repo/issue triage), pins root-cause facts into memory so compaction never evicts them, and records structured findings.
3. **`PatchSynthesizerAgent`** — Reads compacted context plus exact failure diagnostics to propose a minimal candidate patch. Uses optional BYOK Gemini/OpenAI routing when configured; seamlessly falls back to the deterministic symbolic repair synthesizer when no key is set or when the external LLM provider trips its circuit breaker.
4. **`SandboxVerifierAgent`** — Runs the candidate patch against real executable fixtures (SQLite DB rows, subprocess Python execution, config load-amplification math, concurrent inventory update simulation, or duplicate-timestamp cursor batches) and checks every ground-truth assertion.
5. **`GuardrailChaosAuditor`** — Verifies circuit-breaker health, schema-repair bounds, OCC conflict resolution, and full SHA-256 tamper-evident chain integrity before certifying the remediation trace.

---

## 3. OCC State Ledger & Memory Compaction Flow

Concurrent specialist updates and retry rollbacks rely on **Optimistic Concurrency Control (OCC)** rather than blind overwrites. Every mutation must present `expected_version`, forming an append-only hash-chained audit trail. Simultaneously, the **Memory Compactor** prevents context bloat during noisy tool retries while guaranteeing pinned causal facts survive verbatim.

```mermaid
flowchart LR
    subgraph WritePath["OCC State Ledger Write & Rollback Path"]
        W["Agent Write (key, value, expected_version)"]
        CHK{"expected_version == current_version?"}
        OK["Atomic Commit (version = v + 1)"]
        CON["VersionConflictError (conflict recorded)"]
        MRG["Reload Latest State / Conflict Merge"]
        HASH["SHA-256 Audit Entry (prev_hash + entry payload)"]
        CP[("Deterministic Checkpoint Snapshot")]
        RB["Atomic Rollback on Regression"]
    end

    W --> CHK
    CHK -->|"Yes"| OK
    CHK -->|"No (stale or injected conflict)"| CON
    CON --> MRG
    MRG -->|"Retry with fresh version"| W
    OK --> HASH
    OK -.->|"Snapshot before risky patch"| CP
    CP -.->|"Sandbox verify fails"| RB
    RB --> HASH

    subgraph MemoryPath["Dual Memory & Token-Budget Compaction"]
        EP["Episodic Events (raw tool logs & retries)"]
        SEM["Semantic Facts (pinned root-cause anchors)"]
        BUD{"Estimated Tokens > Budget?"}
        COMP["Summarize / Evict Stale Unpinned Payloads"]
        CTX["Compact Agent Prompt Context (exact tokens saved)"]
    end

    EP --> BUD
    SEM -->|"Pinned: exempt from eviction"| CTX
    BUD -->|"Yes"| COMP
    BUD -->|"No"| CTX
    COMP --> CTX
```

### Invariants Enforced

- **No silent lost updates**: Any stale write or injected `state_version_conflict` raises a typed `VersionConflictError`, logs the conflict, reloads the current version, and re-applies cleanly.
- **Tamper-evident audit chain**: Every ledger commit and rollback appends a SHA-256 digest linking `prev_hash`, sequence index, timestamp, actor, key, version, and serialized payload. Both UI (`Verify Integrity`) and tests validate the full chain from genesis to head.
- **Deterministic rollback**: Checkpoints capture exact versioned state before `SandboxVerifierAgent` executes a risky patch. A failed verification or `bad_patch_regression` fault restores the pre-patch checkpoint without losing the failure telemetry recorded in episodic memory.
- **Anchor-preserving compaction**: Raw tool payloads and superseded retries are compressed/evicted when estimated token usage crosses budget, while pinned root-cause anchors (e.g., detected fan-out join keys, NaN columns, missing jitter fields, or boundary timestamp ties) remain intact verbatim.

---

## 4. Circuit-Breaker & Chaos Recovery State Machine

Every tool call traverses a resilience envelope combining a **per-tool Circuit Breaker**, rate limiting / backoff with deterministic jitter, and a **strict schema validator + automatic repair loop**. The Chaos Fault Injector can inject faults deterministically (`rate_limit_429`, `tool_timeout`, `corrupted_json`, `state_version_conflict`, `bad_patch_regression`) to prove recovery rather than assume happy-path reliability.

```mermaid
stateDiagram-v2
    [*] --> CLOSED
    CLOSED --> CLOSED : "Call succeeds (reset failure streak)"
    CLOSED --> RETRY_BACKOFF : "429 / tool_timeout (below threshold)"
    RETRY_BACKOFF --> CLOSED : "Retry succeeds with jittered backoff"
    RETRY_BACKOFF --> OPEN : "Failure count >= threshold"
    CLOSED --> OPEN : "Consecutive failures >= threshold"
    OPEN --> OPEN : "Fast-fail / fallback route (cooldown active)"
    OPEN --> HALF_OPEN : "Cooldown elapsed (single probe allowed)"
    HALF_OPEN --> CLOSED : "Probe succeeds (circuit recovered)"
    HALF_OPEN --> OPEN : "Probe fails (re-enter cooldown)"

    state SchemaRepair {
        [*] --> ValidatePayload
        ValidatePayload --> Valid : "Matches Pydantic / TS schema"
        ValidatePayload --> RepairAttempt : "corrupted_json detected"
        RepairAttempt --> ValidatePayload : "Strip fences / coerce / repair (<= max_repairs)"
        RepairAttempt --> Rejected : "Max repairs exhausted"
    }
```

### Injectable Chaos Fault Modes

| Fault ID | Simulated Failure | Autonomous Recovery Mechanism |
| :--- | :--- | :--- |
| `rate_limit_429` | Upstream HTTP/tool throttling burst | Token-bucket pacing + exponential backoff with deterministic jitter + circuit-breaker transition |
| `tool_timeout` | Hung diagnostic or sandbox invocation | Bounded timeout cancellation, failure streak tracking, circuit-breaker `OPEN -> HALF_OPEN -> CLOSED` probe |
| `corrupted_json` | Malformed / truncated / fenced tool payload | Strict schema validator catches violation and triggers bounded automatic repair loop |
| `state_version_conflict` | Concurrent writer bumps ledger version mid-step | `VersionConflictError` triggers state reload, version refresh, and atomic OCC recommit |
| `bad_patch_regression` | First candidate patch fails verification or regresses | `SandboxVerifierAgent` rejects patch, rolls back to checkpoint, feeds assertion diff back to `PatchSynthesizerAgent` |

---

## 5. Executable Remediation Scenarios

All 5 built-in scenarios execute **real fixtures and deterministic assertions** (no mocked pass/fail outcomes):

1. **`sql-fanout-revenue`** — Multi-table `orders × items × refunds` join multiplies order totals (fan-out double-counting). Verified via real aggregation pre/post patch (`EXPLAIN QUERY PLAN` + SQLite in Python; relational query engine in browser).
2. **`etl-nan-drift`** — NaN/null-poisoned records and schema-drifted numeric strings corrupt downstream pipeline aggregates. Verified by executing transform logic against poisoned rows and asserting clean finite totals and valid schemas.
3. **`retry-storm-config`** — Gateway JSON config omits backoff jitter, sets timeouts exceeding SLA, and leaves concurrency unbounded. Verified by schema/bounds validation and load-amplification simulation comparing peak downstream RPS before vs after repair.
4. **`inventory-occ-race`** — Concurrent checkout deductions race without conditional updates, causing lost updates and negative stock. Verified via atomic conditional update + OCC version checking across simulated concurrent workers.
5. **`pagination-cursor-bug`** — Single-column timestamp cursor pagination drops boundary records sharing identical timestamps. Verified by executing batch pagination across duplicate-timestamp datasets and asserting zero dropped/duplicated IDs.

**Custom Incident Mode** lets engineers/judges submit custom SQL or JSON config payloads directly through the same diagnostic, repair, and verification pipeline.

---

## 6. Security, Guardrails & Operational Design

- **Zero hardcoded secrets**: No API keys, tokens, or private endpoints ship in the repository or frontend bundle.
- **Session-only BYOK**: Optional Gemini/OpenAI keys remain strictly in browser memory (or request headers/env vars locally) — never persisted to `localStorage`, URL params, or trace exports.
- **Isolated Python execution**: Sandbox Python checks run in an isolated `-I -S` subprocess with scrubbed environment variables, blocked socket access, and strict timeouts; AST checks screen candidate code prior to execution.
- **Zero-downtime public demo**: GitHub Pages hosts the complete in-browser runtime with Vite `base: "./"` relative paths, eliminating backend cold starts, CORS blockers, and auth gates for asynchronous judges.
- **Transparent benchmark methodology**: Both `backend/benchmark_results.json` and the in-browser Benchmark tab run naive sequential execution (no resilience/rollback/compaction) head-to-head against AegisMesh on identical fault-injected workloads. No numbers are hardcoded or synthesized.

---

## 7. Repository Layout

```text
zyrelyx-agent/
├── .github/workflows/deploy.yml   # CI (pytest + vitest + vite build) & GitHub Pages deploy
├── backend/
│   ├── aegismesh/                 # Python runtime package (models, state_ledger, memory, resilience, tools, scenarios, agents, orchestrator, app, cli)
│   └── benchmark_results.json     # Measured CLI baseline vs AegisMesh benchmark output
├── tests/
│   └── test_aegismesh.py          # Pytest integration, chaos, OCC, compaction, and API tests
├── web/                           # React + TypeScript + Vite + Vitest cockpit & WebWorker runtime
├── scripts/
│   └── generate_walkthrough_video.py  # FFmpeg 1080p H.264 walkthrough encoder
├── ARCHITECTURE.md
├── DEVPOST_SUBMISSION.md
├── LICENSE                        # MIT (2026 Dev Chaudhary)
├── pyproject.toml
└── README.md
```

---

## 8. Verified Metrics Snapshot

Measured on CPython `3.12.15` (`seed=42`, `backend/benchmark_results.json`, `2026-12-22T06:39:49Z`) and Node/Vite (`vite v6.4.6`, `base: "./"`):

- **Automated Test Suites:** `32 / 32` Python `pytest` tests passed (`11.32s`, 1 Starlette `TestClient` deprecation warning) + `22 / 22` TypeScript `Vitest` tests passed (`598ms`) = **`54 / 54` passing tests**.
- **Static Build (`web/dist`):** `tsc --noEmit && vite build` passed with `0` errors (`1648` modules; `index.html` `0.74 kB`, `runtimeWorker-*.js` `72.42 kB`, `index-*.css` `13.35 kB`, `index-*.js` `361.90 kB`).
- **5-Scenario Chaos Benchmark** (`rate_limit_429`, `tool_timeout`, `corrupted_json`, `state_version_conflict`, `bad_patch_regression` injected on every scenario):
  - **Success rate:** Naive baseline `0 / 5 (0.0%)` vs AegisMesh **`5 / 5 (100.0%)`** (baselines crashed immediately on `HTTP 429 Too Many Requests from telemetry_probe`).
  - **Recovery totals:** `30 / 30` injected faults auto-healed, `5` checkpoint rollbacks, `5` OCC conflicts resolved, `5` schema repairs, `10` circuit-breaker trips, **`55.49%`** average context compaction token savings (`74.16%` peak on `sql-fanout-revenue`), `5 / 5` valid SHA-256 audit chains.
  - **Measured wall time:** Baseline `6.471 ms` (early crash) vs AegisMesh `2456.275 ms` total (`50.549 ms` SQL, `1080.059 ms` ETL subprocess, `54.852 ms` config, `58.787 ms` OCC, `1212.028 ms` pagination subprocess).
- **CLI Single-Run Check** (`sql-fanout-revenue`, `rate_limit_429,bad_patch_regression`): `RESOLVED` in `35.24 ms`, `attempts=2`, `healed=3/3`, `rollbacks=1`, `cb_trips=1`, `cb_recoveries=1`, `894 → 231` tokens (`74.16%` saved), verified net revenue `$1075.00` across 3 regions.
