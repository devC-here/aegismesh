# `archive/zyrelyx-agent/web` — AegisMesh React/Vite/WebWorker Frontend

## Purpose & Role

Zero-cold-start browser cockpit mirroring the Python DAG engine in a dedicated ES module WebWorker (`22` Vitest tests).

## Key Subfolders

| Subfolder | Role / Contents |
| :--- | :--- |
| `src/` | `App.tsx`, `main.tsx`, `styles.css`, `vite-env.d.ts` |
| `src/engine/` | 11 TS engine modules (`orchestrator`, `resilience`, `stateLedger`, `memory`, `scenarios`, `runtimeWorker`, etc.) + `__tests__/aegismesh.test.ts` |
| `src/ui/` | 10 cockpit UI components (`AgentDag`, `BenchmarkTab`, `DiffVerifyTab`, `GitHubDiagTab`, `LedgerMemoryTab`, etc.) |

## Core Files & Key Symbols

| File | Size | Lines | Key Symbols / Summary |
| :--- | ---: | ---: | :--- |
| `index.html` | 1.0 KB | 21 | Title: AegisMesh — Fault-Tolerant Multi-Agent SRE Control Plane |
| `package-lock.json` | 76.1 KB | 2337 | Keys: `name`, `version`, `lockfileVersion`, `requires`, `packages` |
| `package.json` | 710 B | 27 | pkg `aegismesh-web@1.0.0` · scripts: `dev`, `build`, `preview`, `test`, `test:watch` · deps: `lucide-react`, `react`, `react-dom` |
| `tsconfig.json` | 539 B | 20 | Keys: `compilerOptions`, `include` |
| `vite.config.ts` | 365 B | 20 | .ts (365 B) |

## Governing `AGENTS.md` Rules

- See [`../../../AGENTS.md`](../../../AGENTS.md).
