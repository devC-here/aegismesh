# AegisMesh

**Autonomous Fault-Tolerant Multi-Agent SRE & Data Remediation Runtime**

[![CI & Deploy Pages](https://github.com/devC-here/aegismesh/actions/workflows/deploy.yml/badge.svg)](https://github.com/devC-here/aegismesh/actions/workflows/deploy.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-teal.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](pyproject.toml)

> **Live Demo (Zero Cold Start):** [https://devc-here.github.io/aegismesh/](https://devc-here.github.io/aegismesh/)
> **Source Repository:** [https://github.com/devC-here/aegismesh](https://github.com/devC-here/aegismesh)
> **Hackathon:** Zyrelyx Global AI Hackathon (December 2026)

AegisMesh is a dual-runtime, fault-tolerant multi-agent system built to diagnose, patch, and **deterministically verify** production data and SRE incidents under real injected failures — 429 rate-limit storms, tool timeouts, corrupted JSON payloads, concurrent state version conflicts, and regressing candidate patches.

Instead of wrapping an LLM in a fragile prompt loop, AegisMesh implements the distributed-systems primitives required for trustworthy autonomy:

- **5-Agent Supervisor/Specialist DAG** (`SupervisorPlanner` → `TelemetryRootCauseAgent` → `PatchSynthesizerAgent` → `SandboxVerifierAgent` → `GuardrailChaosAuditor`) with bounded rollback loops.
- **Optimistic Concurrency Control (OCC) State Ledger** with `expected_version` conflict detection, deterministic checkpoint rollback, and a **SHA-256 tamper-evident audit hash chain**.
- **Dual Episodic + Semantic Memory** with token-budget **context compaction** that preserves pinned root-cause anchors while reporting exact token savings.
- **Chaos-Tested Resilience Envelope** featuring per-tool Circuit Breakers (`CLOSED → OPEN → HALF_OPEN → CLOSED`), token-bucket pacing / exponential backoff with jitter, strict Pydantic/TypeScript schema validation with auto-repair loops, and 5 live injectable fault modes.
- **Real Executable Sandboxes** (no mocked outcomes): real SQLite/relational queries + `EXPLAIN QUERY PLAN`, Python AST + isolated subprocess checks, gateway retry-storm load math, concurrent inventory OCC races, duplicate-timestamp cursor pagination, plus live public GitHub repo diagnostics.

---

## Instant Judge Quickstart (No Setup Required)

Open **[https://devc-here.github.io/aegismesh/](https://devc-here.github.io/aegismesh/)** in any browser (incognito-safe, no sign-in, no API key required):

1. Click **`Run Fault-Injection Demo`** — pre-enables `rate_limit_429`, `bad_patch_regression`, and `state_version_conflict` so you can watch live circuit-breaker transitions, checkpoint rollback, OCC conflict resolution, and sandbox verification in the animated SVG DAG.
2. Open **`Diff & Sandbox Verify`** — inspect the exact broken vs synthesized patch alongside real executed assertion outputs and expected vs actual data rows.
3. Open **`State Ledger & Memory`** — click **`Verify Integrity`** to re-validate every SHA-256 link in the audit chain (or **`Simulate Tamper`** to prove detection), inspect OCC checkpoints, and view context compaction savings.
4. Click **`Run 5-Scenario Benchmark`** — executes a live head-to-head comparison (`Naive Sequential Agent` vs `AegisMesh Resilient DAG`) across all 5 incident scenarios under injected faults.
5. *(Optional)* Try **`Custom Incident Editor`**, **`Live GitHub Repo Diagnostics`**, or connect the local Python FastAPI SSE bridge in **`Settings / Bridge`**.

---

## 5 Built-In Executable Incident Scenarios

| Scenario ID | Production Incident | Verification Fixture |
| :--- | :--- | :--- |
| `sql-fanout-revenue` | Multi-table join multiplies order revenue (double-counting) | Real SQLite DB (`orders` / `items` / `refunds`) + `EXPLAIN QUERY PLAN` & aggregation assertions |
| `etl-nan-drift` | NaN/null-poisoned rows & schema drift corrupt ETL totals | Sandboxed transform execution asserting finite outputs & strict schema conformance |
| `retry-storm-config` | Gateway JSON config causes cascading retry amplification | Bounds validator + downstream peak RPS / timeout-cascade simulator |
| `inventory-occ-race` | Concurrent checkout deductions lose updates / go negative | Simulated concurrent workers verified with atomic conditional update + OCC check |
| `pagination-cursor-bug` | Single-column timestamp cursor drops boundary tie rows | Duplicate-timestamp batch pagination asserting zero dropped or duplicated IDs |

---

## Verified Benchmark & Test Results

All figures below are **exact measured outputs** from the committed test suites and [`backend/benchmark_results.json`](backend/benchmark_results.json) (CPython `3.12.15`, `seed=42`, generated `2026-12-22T06:39:49Z`):

### Automated Test & Build Verification

- **Total passing tests:** **`54 / 54`** (`32` Python `pytest` + `22` TypeScript `Vitest`)
- **Backend (`pytest tests/ -v`):** **`32 passed`**, `1 warning` (Starlette `TestClient` deprecation notice) in `11.32s`
- **Web (`npm run test`):** **`22 passed (22)`** in `598ms` (`0` errors)
- **Web Production Build (`tsc --noEmit && vite build`, Vite `6.4.6`, `base: "./"`):** `0` errors, `1648` modules transformed — `index.html` (`0.74 kB`), `runtimeWorker-*.js` (`72.42 kB` dedicated ES module WebWorker), `index-*.css` (`13.35 kB`, gzip `3.22 kB`), `index-*.js` (`361.90 kB`, gzip `110.21 kB`)
- **CLI Smoke Run (`sql-fanout-revenue`, `--faults rate_limit_429,bad_patch_regression`):** `RESOLVED` in `35.24 ms` (`attempts=2`, `healed=3/3`, `rollbacks=1`, `cb_trips=1`, `cb_recoveries=1`, `audit_chain_valid=True`, memory `894 → 231` tokens / `74.16%` saved, verified exact net revenue `$1075.00` across 3 regions)

### Head-to-Head Chaos Benchmark (`backend/benchmark_results.json`)

Every scenario ran **both** a naive sequential baseline and AegisMesh under **all 5 fault modes** (`rate_limit_429`, `tool_timeout`, `corrupted_json`, `state_version_conflict`, `bad_patch_regression`):

| Metric | Naive Baseline | AegisMesh Resilient DAG |
| :--- | :---: | :---: |
| **Resolution Rate** | `0 / 5 (0.0%)` | **`5 / 5 (100.0%)`** |
| **Faults Injected / Auto-Healed** | `—` (crashed on 1st `429`) | **`30 / 30`** |
| **Checkpoint Rollbacks / OCC Conflicts / Schema Repairs** | `0 / 0 / 0` | **`5 / 5 / 5`** |
| **Circuit-Breaker Trips** | `0` | **`10`** |
| **Avg Context Compaction Token Savings** | `0.0%` | **`55.49%`** |
| **SHA-256 Audit Chains Valid** | `—` | **`5 / 5 (true)`** |
| **Total Wall Time (5 Scenarios)** | `6.471 ms` *(early crash)* | **`2456.275 ms`** *(includes isolated Python `-I -S` subprocess runs)* |

| Scenario | Baseline | AegisMesh | Faults Healed | Retries | Rollbacks | OCC | Schema Repairs | CB Trips | Tokens Saved |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `sql-fanout-revenue` | FAIL (`2.873 ms`) | PASS (`50.549 ms`) | `6 / 6` | `4` | `1` | `1` | `1` | `2` | `663` (`74.16%`) |
| `etl-nan-drift` | FAIL (`0.767 ms`) | PASS (`1080.059 ms`) | `6 / 6` | `4` | `1` | `1` | `1` | `2` | `122` (`32.62%`) |
| `retry-storm-config` | FAIL (`0.996 ms`) | PASS (`54.852 ms`) | `6 / 6` | `4` | `1` | `1` | `1` | `2` | `472` (`65.46%`) |
| `inventory-occ-race` | FAIL (`0.851 ms`) | PASS (`58.787 ms`) | `6 / 6` | `4` | `1` | `1` | `1` | `2` | `180` (`47.49%`) |
| `pagination-cursor-bug` | FAIL (`0.984 ms`) | PASS (`1212.028 ms`) | `6 / 6` | `4` | `1` | `1` | `1` | `2` | `250` (`57.74%`) |

> *Note:* All 5 baselines failed immediately with `HTTP 429 Too Many Requests from telemetry_probe`. Higher AegisMesh latency on `etl-nan-drift` and `pagination-cursor-bug` reflects real isolated Python (`-I -S`) subprocess sandbox launches.

---

## Local Setup & CLI Usage

### 1. Python Backend & CLI

```bash
cd zyrelyx-agent
python -m venv .venv

# Windows PowerShell
.venv\Scripts\Activate.ps1
# macOS / Linux
# source .venv/bin/activate

pip install -e ".[dev]"

# Run the test suite
pytest tests/ -v

# Run a single incident with chaos faults
PYTHONPATH=backend python -m aegismesh.cli run \
  --scenario sql-fanout-revenue \
  --faults rate_limit_429,bad_patch_regression

# Run the real baseline vs AegisMesh benchmark across all 5 scenarios
PYTHONPATH=backend python -m aegismesh.cli benchmark

# Start the FastAPI REST + SSE server (optional bridge for the web cockpit)
PYTHONPATH=backend uvicorn aegismesh.app:app --reload --port 8000
```

#### Key REST & SSE Endpoints

| Endpoint | Method | Purpose |
| :--- | :--- | :--- |
| `/api/health` | `GET` | Liveness and runtime capabilities |
| `/api/scenarios` | `GET` | Metadata for the 5 executable incident scenarios |
| `/api/runs` | `POST` | Launch an autonomous remediation run (supports injected faults) |
| `/api/runs/custom` | `POST` | Launch a remediation run on a custom SQL or JSON config incident |
| `/api/runs/{id}` | `GET` | Retrieve the full persisted `RunTrace` and `RunMetrics` for a run |
| `/api/runs/{id}/stream` | `GET` | Server-Sent Events (SSE) stream for a specific run's events |
| `/api/stream/live` | `GET` | Live streaming SSE endpoint executing a run in real time |
| `/api/runs/benchmark` | `POST` | Execute headless baseline vs AegisMesh comparison across all 5 scenarios |
| `/api/benchmark/latest` | `GET` | Retrieve the latest measured benchmark report |

### 2. Web Cockpit (In-Browser WebWorker Runtime)

```bash
cd web
npm ci
npm run test      # Vitest unit & chaos-recovery suite
npm run build     # TypeScript check + Vite static bundle (dist/) with base: "./"
npm run dev       # Local dev server
```

### 3. Walkthrough Video Generator (Optional)

The repository stays lean by excluding rendered MP4 binaries from Git. To regenerate a 1080p H.264 walkthrough video (`< 50 MB`, ready for YouTube/Vimeo Unlisted upload) from captured PNG screenshots and a JSON storyboard manifest:

```bash
python scripts/generate_walkthrough_video.py --write-sample-manifest scratch/manifest.json
python scripts/generate_walkthrough_video.py --manifest scratch/manifest.json --dry-run
python scripts/generate_walkthrough_video.py --manifest scratch/manifest.json --output scratch/aegismesh_walkthrough.mp4
```

Requires Python 3.10+ stdlib and `ffmpeg` on `PATH` (or `--ffmpeg <path>`).

---

## Documentation

- **[ARCHITECTURE.md](ARCHITECTURE.md)** — Mermaid diagrams for the 5-agent DAG, OCC state ledger + memory compaction flow, circuit-breaker state machine, security guardrails, and repository layout.
- **[DEVPOST_SUBMISSION.md](DEVPOST_SUBMISSION.md)** — Hackathon submission copy, judging-criteria alignment, OSS disclosures, and 2:30 walkthrough video storyboard.
- **[LICENSE](LICENSE)** — MIT License (Copyright 2026 Dev Chaudhary).

## Optional BYOK LLM Routing

AegisMesh runs **100% deterministically out of the box** using its symbolic SQL/AST/config repair engine so zero API keys are required for reproducible testing or judging. If you optionally supply a Gemini or OpenAI API key (browser session-only memory or local environment variable/header on the Python server), `PatchSynthesizerAgent` routes synthesis through that provider behind the same schema-repair loop and circuit breaker — falling back cleanly to the deterministic engine on timeouts, `429` bursts, or invalid payloads.

## Open-Source & Third-Party Disclosures

- **Backend (Python):** FastAPI (`0.168.4`), Uvicorn (`0.58.0`), Pydantic v2 (`2.14.4`), httpx (`0.29.0`), pytest (`9.2.0`), Python stdlib (`sqlite3`, `ast`, `hashlib`, `subprocess`, `asyncio`, `json`).
- **Frontend (TypeScript/Web):** React (`19.1`), TypeScript (`5.8`), Vite (`6.4.6`), Vitest (`3`), Lucide icons, native WebWorker API, plus deterministic FIPS 180-4 SHA-256 (`web/src/engine/hash.ts`) cross-verified against WebCrypto.
- **Media tooling (local dev script only):** FFmpeg (external CLI).
- **External public API (optional, user-triggered):** GitHub REST API (`api.github.com`) for live public repository diagnostics.
