---
project_id: "aegismesh-zyrelyx"
name: "AegisMesh (Zyrelyx Global AI Hackathon)"
folder: "BROWSER/BROWSER-AUTO/archive/zyrelyx-agent"
category: "hackathon-submitted"
tags:
  - multi-agent
  - fastapi
  - react
  - webworker
  - chaos-testing
status: "deployed-submitted"
priority: "medium"
tech_stack:
  - Python 3.12
  - FastAPI
  - Pydantic v2
  - TypeScript
  - React 19
  - Vite 6
git_repo: true
git_remote: "git@github.com:devC-here/aegismesh.git"
related_or_duplicate_of: "https://github.com/devC-here/aegismesh (main @ aab94af); Devpost #1360137"
entrypoints:
  - "backend/aegismesh/cli.py"
  - "backend/aegismesh/app.py"
  - "web/src/App.tsx"
ports: []
last_modified: "2026-12-27"
---

# `zyrelyx-agent` — AegisMesh Fault-Tolerant Multi-Agent SRE Runtime

## Overview & Goal

Dual-runtime 5-agent supervisor/specialist DAG with OCC SHA-256 audit ledger, circuit breakers, context compaction (`55.49%` avg savings), and 5 executable chaos sandboxes (`0/5 -> 5/5`, `54/54` tests passing). Live: `https://devc-here.github.io/aegismesh/`. Git: `main` @ `aab94af`.

## Key Subfolders

| Subfolder | Role | Child Map |
| :--- | :--- | :--- |
| `backend/aegismesh/` | 11 Python backend/CLI/orchestrator/ledger/sandbox modules | [`backend/aegismesh/ABOUT.md`](backend/aegismesh/ABOUT.md) |
| `web/` | React 19 + Vite 6 + dedicated ES WebWorker runtime (`engine/`, `ui/`) | [`web/ABOUT.md`](web/ABOUT.md) |
| `scripts/` | Walkthrough MP4 generator | [`scripts/ABOUT.md`](scripts/ABOUT.md) |
| `tests/` | 32 Python `pytest` tests | [`tests/ABOUT.md`](tests/ABOUT.md) |
| `scratch/` | Submission zip, Devpost upload pack & gallery PNGs | [`scratch/ABOUT.md`](scratch/ABOUT.md) |

## Core Files & Key Symbols

| File | Size | Lines | Key Symbols / Summary |
| :--- | ---: | ---: | :--- |
| `.gitignore` | 531 B | 49 | 49 lines |
| `ARCHITECTURE.md` | 15.6 KB | 213 | H1: AegisMesh — Technical Architecture · Sections: 1. Dual-Runtime Architecture Overview; 2. Multi-Agent Supervisor/Specialist DAG; 3. OCC State Ledger & Memory Compaction Flow; 4. Circuit-Breaker & Chaos Recovery State Machine |
| `DEVPOST_SUBMISSION.md` | 14.9 KB | 132 | H1: AegisMesh — Devpost Submission Package · Sections: Links & Deliverables; Elevator Pitch; Judging Criteria Alignment; Devpost Story Fields |
| `LICENSE` | 1.0 KB | 21 | 21 lines |
| `README.md` | 11.7 KB | 170 | H1: AegisMesh · Sections: Instant Judge Quickstart (No Setup Required); 5 Built-In Executable Incident Scenarios; Verified Benchmark & Test Results; Local Setup & CLI Usage |
| `aegismesh_walkthrough.mp4` | 6.01 MB | — | Binary asset (6.01 MB) |
| `pyproject.toml` | 1.5 KB | 61 | `aegismesh` v0.1.0 — Autonomous Fault-Tolerant Multi-Agent SRE & Data Remediation Runtime |
