# AegisMesh — Devpost Submission Package

> **Status:** **OFFICIALLY SUBMITTED & VERIFIED (`#1360137`)** — [devpost.com/software/aegismesh-dlar13](https://devpost.com/software/aegismesh-dlar13) *(editable until Dec 31, 2026 @ 8:45 PM IST / 10:15 AM EST)*
> **Hackathon:** Zyrelyx Global AI Hackathon (`$15,000` cash: `$7K / $5K / $3K` + Adaption Labs credits)
> **Deadline:** December 31, 2026 @ 8:45 PM IST (`15:15 UTC`) · **Winners:** January 9, 2027 @ 9:00 AM IST (`03:30 UTC`)
> **Author:** Dev Chaudhary (`devC-here`)

---

## Links & Deliverables

| Deliverable | URL / Location |
| :--- | :--- |
| **Live Deployment (Zero Cold Start, Incognito-Safe)** | `https://devc-here.github.io/aegismesh/` |
| **Public GitHub Repository + README** | `https://github.com/devC-here/aegismesh` |
| **Architecture Deep Dive** | [`ARCHITECTURE.md`](ARCHITECTURE.md) |
| **Walkthrough Video (2–4 min target, Unlisted)** | https://youtu.be/4EKPwiW0f7k (`Unlisted`, `2:22`, `Checks complete. No issues found.`) |
| **License** | MIT (`LICENSE`) |

---

## Elevator Pitch

**AegisMesh is a fault-tolerant, dual-runtime multi-agent SRE and data remediation engine that diagnoses, patches, and deterministically verifies production incidents — surviving 429 storms, tool timeouts, corrupted JSON, state races, and bad-patch regressions without human babysitting.**

---

## Judging Criteria Alignment

| Criterion | Weight | How AegisMesh Delivers |
| :--- | :---: | :--- |
| **Technical Architecture & Engineering Depth** | **35%** | Dual symmetric runtimes (Python FastAPI/SSE + dedicated in-browser WebWorker), 5-agent Supervisor/Specialist DAG, OCC versioned state ledger (`expected_version` + rollback), SHA-256 tamper-evident audit chain, episodic/semantic memory compaction, per-tool Circuit Breaker (`CLOSED -> OPEN -> HALF_OPEN -> CLOSED`), token-bucket backoff, schema auto-repair, and real executable sandboxes (SQLite, Python AST/subprocess, config math, OCC/cursor simulators). |
| **Innovation & Originality** | **25%** | Built-in **live Chaos Fault Injector** directly inside the agent control plane proves fault tolerance on demand rather than assuming happy-path tool calls. Combines **pinned causal-anchor context compaction** with **checkpointed rollback loops** and **deterministic symbolic fallback** behind a BYOK LLM circuit breaker. |
| **Real-World Utility & Scalability** | **25%** | Targets five concrete, high-cost data & SRE failure modes (SQL fan-out double-counting, ETL NaN/schema drift, retry storms, inventory OCC races, cursor pagination drops) plus custom incidents and live public GitHub issue triage. Zero hardcoded secrets, session-only BYOK keys, isolated subprocess execution, and zero-cold-start static deployment. |
| **Execution & Demo Clarity** | **15%** | One-click **`Run Fault-Injection Demo`**, animated SVG DAG with live circuit-breaker badges, side-by-side patch diff + real assertion output, clickable SHA-256 `Verify Integrity` auditor, live baseline-vs-AegisMesh benchmark table, clean CI/CD (`deploy.yml`), MIT license, and a tight 2:26 walkthrough script. |

---

## Devpost Story Fields

### Inspiration

Most "autonomous agent" demos look impressive until the real world shows up: an upstream tool returns `HTTP 429`, a JSON payload gets truncated, two specialist steps overwrite each other's state, or a candidate fix silently breaks an edge case. In real SRE and data engineering pipelines, a thin prompt-chaining wrapper does not fail gracefully — it corrupts production tables or loops forever burning tokens.

We built **AegisMesh** to answer a simple engineering question: *what does a multi-agent remediation runtime look like if you build it with the same rigor as a distributed systems control plane?*

### What It Does

AegisMesh orchestrates a **5-agent Supervisor/Specialist DAG** (`SupervisorPlanner`, `TelemetryRootCauseAgent`, `PatchSynthesizerAgent`, `SandboxVerifierAgent`, `GuardrailChaosAuditor`) across **5 real executable production incidents** plus custom user-submitted SQL/JSON incidents and live public GitHub repository diagnostics:

1. **`sql-fanout-revenue`** — Detects and fixes multi-table join fan-out double-counting against real orders/items/refunds data (`EXPLAIN QUERY PLAN` + SQLite assertions).
2. **`etl-nan-drift`** — Isolates NaN/null-poisoned records and schema drift in ETL transforms, validating clean finite aggregates in a sandbox.
3. **`retry-storm-config`** — Repairs gateway JSON configs missing jitter, safe timeouts, and concurrency caps, proving load-amplification reduction via simulation.
4. **`inventory-occ-race`** — Eliminates concurrent checkout lost updates and negative inventory using atomic conditional updates and OCC checks.
5. **`pagination-cursor-bug`** — Fixes single-column timestamp cursor pagination that silently drops duplicate-timestamp boundary rows.

Under the hood, judges can toggle **5 live chaos faults** (`rate_limit_429`, `tool_timeout`, `corrupted_json`, `state_version_conflict`, `bad_patch_regression`) and watch AegisMesh detect, isolate, repair, roll back, and re-verify in real time.

### How We Built It

- **Backend Runtime (`backend/aegismesh/`):** Typed Python package (`v0.1.0`) built on Pydantic v2 (`2.14.4`), FastAPI (`0.168.4`), Uvicorn (`0.58.0`), httpx (`0.29.0`), and stdlib `sqlite3` / `ast` / `hashlib` / `subprocess` (isolated `-I -S` sandbox). Exposes REST + SSE streaming (`/api/health`, `/api/scenarios`, `/api/runs`, `/api/runs/custom`, `/api/runs/{id}`, `/api/runs/{id}/stream`, `/api/stream/live`, `/api/runs/benchmark`, `/api/benchmark/latest`) and a headless CLI (`aegismesh`).
- **In-Browser Runtime (`web/src/engine/`):** TypeScript mirror (React `19.1`, TypeScript `5.8`, Vite `6.4.6` with `base: "./"`, Vitest `3`) running inside a dedicated ES module WebWorker (`runtimeWorker-*.js`), eliminating cold starts, backend downtime, and CORS barriers during asynchronous judging. Includes live editable sandbox verification (`Re-run Sandbox Verify`), mid-run fault `Fire` controls, `Simulate Tamper` SHA-256 auditor, optional FastAPI SSE bridge, and session-only BYOK Gemini/OpenAI routing.
- **Reliability Primitives:**
  - **OCC State Ledger:** Every write enforces `expected_version`, logs `VersionConflictError` recoveries, supports deterministic checkpoint rollbacks, and seals every entry into a SHA-256 tamper-evident hash chain.
  - **Dual Memory + Context Compaction:** Separates noisy episodic tool logs from pinned semantic root-cause anchors, trimming stale payloads over token budget while measuring exact tokens saved.
  - **Resilience Layer:** Per-tool Circuit Breakers (`CLOSED → OPEN → HALF_OPEN → CLOSED`), token-bucket pacing / exponential backoff with deterministic jitter, and bounded JSON schema auto-repair loops.
- **Verification & CI:** Automated GitHub Actions workflow (`.github/workflows/deploy.yml`) runs `pytest` on Python 3.12, runs Vitest + `tsc` + `vite build` on Node 22, and deploys `web/dist` to GitHub Pages.

### Verified Results (Real Measured Outputs)

- **Automated Tests:** **`54 / 54` passing** (`32` Python `pytest` tests in `11.32s` + `22` TypeScript `Vitest` tests in `598ms`, `0` errors).
- **Web Build:** `tsc --noEmit && vite build` (`vite v6.4.6`, `base: "./"`, `1648` modules) succeeded with `0` errors (`runtimeWorker` `72.42 kB`, `index.js` `361.90 kB` / `110.21 kB` gzip, `index.css` `13.35 kB` / `3.22 kB` gzip, `index.html` `0.74 kB`).
- **5-Scenario Chaos Benchmark (`backend/benchmark_results.json`, CPython `3.12.15`, `seed=42`):** Under all 5 injected faults per scenario (`rate_limit_429`, `tool_timeout`, `corrupted_json`, `state_version_conflict`, `bad_patch_regression`), the naive sequential baseline resolved **`0 / 5 (0.0%)`** (crashing on `HTTP 429` in `6.471 ms`), whereas AegisMesh resolved **`5 / 5 (100.0%)`** in `2456.275 ms` total (including isolated Python `-I -S` subprocess runs for ETL and pagination), auto-healing **`30 / 30`** injected faults with **`5`** checkpoint rollbacks, **`5`** OCC conflict recoveries, **`5`** JSON schema repairs, **`10`** circuit-breaker trips, **`55.49%`** average context compaction token savings (up to **`74.16%`** on `sql-fanout-revenue`), and **`5 / 5`** valid SHA-256 audit chains.
- **CLI Smoke Verification (`sql-fanout-revenue`, `rate_limit_429,bad_patch_regression`):** Resolved in `35.24 ms` (`894 → 231` tokens, `74.16%` saved; verified exact net revenue `$1075.00` across 3 regions).

### Challenges We Ran Into

- **Guaranteeing real verification without heavy infrastructure:** Packaging a believable SRE demo without Docker, paid cloud databases, or brittle external services required building authentic `sqlite3` / AST / subprocess sandboxes in Python and mathematically faithful relational/load/concurrency executors in the browser WebWorker.
- **Preventing context compaction from forgetting the bug:** Naive sliding-window truncation drops early diagnostic anchors (like which join key caused fan-out). Separating pinned semantic facts from evictable episodic payloads solved token bloat without losing root-cause fidelity.
- **Handling regression rollbacks cleanly across OCC versions:** When `SandboxVerifierAgent` rejects a bad patch, rolling back the state ledger must restore pre-patch config/code while *retaining* the failure telemetry in episodic memory so `PatchSynthesizerAgent` does not repeat the same broken patch.
- **Keeping public judging 100% immune to API outages and cold starts:** Building symmetric in-browser execution with optional BYOK/FastAPI bridges guarantees the live URL works instantaneously in an incognito window even offline from LLM providers.

### Accomplishments That We're Proud Of

- Dual symmetric Python + TypeScript runtimes with identical 5-agent DAG, OCC, compaction, and circuit-breaker contracts.
- Live, one-click chaos fault injection demonstrating autonomous recovery *during* execution — not slideware.
- Real SHA-256 audit-chain verification directly inspectable in the UI.
- Head-to-head measured benchmarking comparing a naive sequential agent against AegisMesh on identical fault-injected scenarios.
- Zero hardcoded secrets, clean MIT licensing, and CI-gated GitHub Pages deployment.

### What's Next

- **Pluggable production adapters:** Read-only connectors for Postgres (`EXPLAIN ANALYZE`), Prometheus/OpenTelemetry alert streams, and Kubernetes dry-run patch diffs with mandatory human-approval gates for high-blast-radius changes.
- **Multi-tenant persistent ledger:** Backing the OCC ledger and SHA-256 audit chain with append-only WAL storage for enterprise compliance exports.
- **Evaluative LLM benchmark harness:** Running pluggable frontier and open-weight models through the exact same 5-scenario chaos suite to score tool-use reliability, schema-repair rates, and compaction efficiency per model.

---

## Built With (Tags)

`python`, `typescript`, `react`, `vite`, `fastapi`, `pydantic`, `sqlite`, `web-workers`, `sse`, `vitest`, `pytest`, `github-actions`, `github-pages`, `multi-agent`, `chaos-engineering`, `circuit-breaker`, `optimistic-concurrency-control`, `sre`

---

## Open-Source & Compliance Disclosures

- **Original Work:** Designed and implemented during the active Zyrelyx Global AI Hackathon build window ending December 31, 2026.
- **Libraries & Frameworks:**
  - Python: `fastapi 0.168.4`, `uvicorn 0.58.0`, `pydantic 2.14.4`, `httpx 0.29.0`, `pytest 9.2.0`, Python standard library (`sqlite3`, `ast`, `hashlib`, `subprocess`, `asyncio`, `json`).
  - Web: `react 19.1`, `react-dom 19.1`, `typescript 5.8`, `vite 6.4.6`, `vitest 3`, `lucide-react`, browser WebWorker API, deterministic FIPS 180-4 SHA-256 (`web/src/engine/hash.ts`) verified against FIPS vectors & WebCrypto.
  - Local video script (`scripts/generate_walkthrough_video.py`): Python stdlib + `ffmpeg` (not bundled in the repo).
- **External APIs:** Optional user-triggered read-only calls to public GitHub REST API (`api.github.com`) for live repo diagnostics; optional session-only BYOK calls to Gemini/OpenAI HTTP APIs if supplied by the user. No private API dependencies or bundled secrets.
- **Metrics Integrity:** Zero fabricated benchmarks or claims. All cited pass counts and benchmark metrics come directly from committed/executed test suites and `backend/benchmark_results.json`.

---

## Walkthrough Video Storyboard & Script (`~2:26`, 1080p H.264)

Prepared for `scripts/generate_walkthrough_video.py` (8 scenes, `0.6s` crossfades, `1920x1080 @ 30fps`, target `< 50 MB`):

| # | Duration | Visual Scene | Narration / Key Points |
| :-: | :-: | :--- | :--- |
| 0 | `7s` | Dark-slate title card (`AegisMesh`) | "Welcome to AegisMesh — an autonomous, fault-tolerant multi-agent SRE and data remediation runtime built for the Zyrelyx Global AI Hackathon." |
| 1 | `20s` | `01_cockpit_overview.png` — Live cockpit | "Most agent demos break the moment a tool throws 429 or returns bad JSON. AegisMesh runs a full 5-agent Supervisor/Specialist DAG directly inside a browser WebWorker — zero cold start, zero API keys required — with an optional FastAPI SSE bridge to the symmetric Python runtime." |
| 2 | `24s` | `02_fault_injection_dag.png` — Chaos demo running | "With one click on Run Fault-Injection Demo, we inject 429 rate limits, state version conflicts, and a bad-patch regression mid-run. Watch the live SVG DAG light up as per-tool circuit breakers transition through OPEN and HALF_OPEN back to CLOSED, while retries use bounded backoff." |
| 3 | `26s` | `03_diff_sandbox_verify.png` — Diff & Verify tab | "Verification is real, not mocked. Here, sql-fanout-revenue double-counted revenue through a multi-table join. SandboxVerifierAgent caught the injected regression, rolled back, and after PatchSynthesizerAgent corrected the aggregation, every real row and assertion turned green." |
| 4 | `24s` | `04_ledger_memory.png` — State Ledger & Memory | "Every agent mutation goes through an Optimistic Concurrency Control ledger checking expected_version and sealing commits into a SHA-256 tamper-evident hash chain. Click Verify Integrity to confirm zero tampering. Meanwhile, dual episodic/semantic memory compacts stale tool logs while preserving pinned root-cause anchors." |
| 5 | `22s` | `05_benchmark_matrix.png` — Benchmark tab | "In the live Benchmark tab, we run a naive sequential agent head-to-head against AegisMesh across all five executable scenarios under identical injected faults — measuring real recovery, rollbacks, compaction token savings, and remediation latency." |
| 6 | `18s` | `06_github_diagnostics.png` — GitHub / Bridge | "Engineers can also submit custom SQL or JSON incidents, triage live public GitHub repos with automatic 403/429 circuit-breaker fallback, connect the local Python FastAPI SSE backend, or supply a session-only BYOK LLM key." |
| 7 | `9s` | Dark-slate closing card + links | "Try AegisMesh live at devc-here.github.io/aegismesh and explore the MIT-licensed source and tests at github.com/devC-here/aegismesh. Thanks for watching." |

> *Estimated stitched runtime:* `150.0s − (7 × 0.6s) = 145.8s` (**2:25.8** — squarely inside the 2–4 minute judging window).
