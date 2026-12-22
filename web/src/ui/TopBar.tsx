import {
  Activity,
  BarChart3,
  Cpu,
  Flame,
  Play,
  ShieldCheck,
  Square,
  Zap,
} from "lucide-react";
import type { RuntimeBackendMode } from "../engine/types";

interface TopBarProps {
  runtimeMode: RuntimeBackendMode;
  isWorkerActive: boolean;
  isRunning: boolean;
  isBenchmarking: boolean;
  onRunIncident: () => void;
  onRunChaosDemo: () => void;
  onRunBenchmark: () => void;
  onAbort: () => void;
}

export function TopBar({
  runtimeMode,
  isWorkerActive,
  isRunning,
  isBenchmarking,
  onRunIncident,
  onRunChaosDemo,
  onRunBenchmark,
  onAbort,
}: TopBarProps) {
  const pillLabel =
    runtimeMode === "bridge"
      ? "FastAPI Bridge"
      : runtimeMode === "byok"
      ? "BYOK LLM + Breaker Fallback"
      : isWorkerActive
      ? "In-Browser Autonomous Worker"
      : "In-Browser Direct Runtime";

  return (
    <header className="topbar">
      <div className="brand-group">
        <div className="brand-mark" aria-hidden="true">
          <ShieldCheck size={20} strokeWidth={2.2} />
        </div>
        <div style={{ minWidth: 0 }}>
          <div className="brand-title">
            <span>AegisMesh</span>
            <span className={`mode-pill ${runtimeMode}`}>
              <Cpu size={12} />
              {pillLabel}
            </span>
          </div>
          <div className="brand-subtitle">
            Autonomous Fault-Tolerant Multi-Agent SRE &amp; Data Remediation Runtime · Zero Cold-Start
          </div>
        </div>
      </div>

      <div className="topbar-actions">
        <button
          className="btn btn-primary"
          onClick={onRunIncident}
          disabled={isRunning || isBenchmarking}
          title="Execute selected scenario through 5-agent DAG with currently armed faults"
        >
          <Play size={14} />
          Run Incident
        </button>
        <button
          className="btn btn-chaos"
          onClick={onRunChaosDemo}
          disabled={isRunning || isBenchmarking}
          title="Pre-arms rate_limit_429 + bad_patch_regression + state_version_conflict + corrupted_json for live recovery demo"
        >
          <Flame size={14} />
          Run Fault-Injection Demo
        </button>
        <button
          className="btn"
          onClick={onRunBenchmark}
          disabled={isRunning || isBenchmarking}
          title="Compare Naive Sequential Agent vs AegisMesh Resilient DAG across all 5 scenarios under chaos faults"
        >
          <BarChart3 size={14} />
          {isBenchmarking ? "Benchmarking..." : "Run 5-Scenario Benchmark"}
        </button>
        {isRunning ? (
          <button className="btn btn-danger" onClick={onAbort}>
            <Square size={13} />
            Abort
          </button>
        ) : (
          <span
            className="badge badge-info"
            style={{ padding: "5px 8px" }}
            title="Live deterministic WebWorker sandbox active"
          >
            <Activity size={11} />
            <Zap size={10} />
            READY
          </span>
        )}
      </div>
    </header>
  );
}
