import { useEffect, useMemo, useRef, useState } from "react";
import {
  BarChart3,
  FileDiff,
  GitBranch,
  Layers,
  Settings,
  Terminal,
} from "lucide-react";
import { buildIncident, DEFAULT_CUSTOM_INCIDENT } from "./engine/scenarios";
import { AegisRuntimeClient } from "./engine/workerClient";
import type {
  BenchmarkReport,
  BridgeConfig,
  ByokConfig,
  CustomIncidentInput,
  FaultType,
  RunTrace,
  RuntimeBackendMode,
  ScenarioId,
  ToolName,
} from "./engine/types";
import { AgentDag } from "./ui/AgentDag";
import { BenchmarkTab } from "./ui/BenchmarkTab";
import { DiffVerifyTab } from "./ui/DiffVerifyTab";
import { GitHubDiagTab } from "./ui/GitHubDiagTab";
import { LedgerMemoryTab } from "./ui/LedgerMemoryTab";
import { LeftRail } from "./ui/LeftRail";
import { LiveTraceTab } from "./ui/LiveTraceTab";
import { MetricsStrip } from "./ui/MetricsStrip";
import { SettingsTab } from "./ui/SettingsTab";
import { TopBar } from "./ui/TopBar";

type CenterTab = "trace" | "diff" | "ledger" | "benchmark" | "github" | "settings";

const INITIAL_FAULTS: Record<FaultType, boolean> = {
  rate_limit_429: false,
  tool_timeout: false,
  corrupted_json: false,
  state_version_conflict: false,
  bad_patch_regression: false,
};

export function App() {
  const [selectedScenarioId, setSelectedScenarioId] = useState<ScenarioId>("sql-fanout-revenue");
  const [customInput, setCustomInput] = useState<CustomIncidentInput>(DEFAULT_CUSTOM_INCIDENT);
  const [armedFaults, setArmedFaults] = useState<Record<FaultType, boolean>>(INITIAL_FAULTS);
  const [activeTab, setActiveTab] = useState<CenterTab>("trace");
  const [trace, setTrace] = useState<RunTrace | null>(null);
  const [isRunning, setIsRunning] = useState(false);
  const [isBenchmarking, setIsBenchmarking] = useState(false);
  const [benchProgress, setBenchProgress] = useState<{ completed: number; total: number; scenarioId: string } | null>(null);
  const [benchmarkReport, setBenchmarkReport] = useState<BenchmarkReport | null>(null);
  const [runtimeError, setRuntimeError] = useState<string | null>(null);
  const [isWorkerActive, setIsWorkerActive] = useState(true);

  const [bridge, setBridge] = useState<BridgeConfig>({
    enabled: false,
    baseUrl: "http://localhost:8000",
  });
  const [byok, setByok] = useState<ByokConfig>({
    enabled: false,
    provider: "gemini",
    apiKey: "",
    model: "gemini-2.0-flash",
  });

  const clientRef = useRef<AegisRuntimeClient | null>(null);

  useEffect(() => {
    const client = new AegisRuntimeClient({
      onSnapshot: (snapshot) => {
        setTrace(snapshot);
      },
      onDone: (finalTrace) => {
        setTrace(finalTrace);
        setIsRunning(false);
      },
      onBenchmarkProgress: (completed, total, scenarioId) => {
        setBenchProgress({ completed, total, scenarioId });
      },
      onBenchmarkDone: (report) => {
        setBenchmarkReport(report);
        setIsBenchmarking(false);
        setActiveTab("benchmark");
      },
      onError: (msg) => {
        setRuntimeError(msg);
        setIsRunning(false);
        setIsBenchmarking(false);
      },
    });
    clientRef.current = client;
    setIsWorkerActive(client.isUsingWorker());
    return () => {
      client.dispose();
      clientRef.current = null;
    };
  }, []);

  const currentIncident = useMemo(
    () => buildIncident(selectedScenarioId, customInput),
    [selectedScenarioId, customInput]
  );

  const runtimeMode: RuntimeBackendMode = bridge.enabled
    ? "bridge"
    : byok.enabled && byok.apiKey.trim()
    ? "byok"
    : "worker";

  const launchRun = (faultsOverride?: FaultType[]) => {
    if (!clientRef.current) return;
    setRuntimeError(null);
    const enabledFaults =
      faultsOverride ??
      (Object.entries(armedFaults)
        .filter(([, on]) => on)
        .map(([k]) => k) as FaultType[]);
    setIsRunning(true);
    setActiveTab("trace");
    clientRef.current.startRun({
      scenarioId: selectedScenarioId,
      mode: "resilient",
      enabledFaults,
      pacingMs: 145,
      customInput: selectedScenarioId === "custom-incident" ? customInput : undefined,
      byok: byok.enabled ? byok : undefined,
    });
  };

  const handleRunChaosDemo = () => {
    const demoFaults: FaultType[] = [
      "rate_limit_429",
      "corrupted_json",
      "state_version_conflict",
      "bad_patch_regression",
    ];
    setArmedFaults({
      rate_limit_429: true,
      tool_timeout: false,
      corrupted_json: true,
      state_version_conflict: true,
      bad_patch_regression: true,
    });
    launchRun(demoFaults);
  };

  const handleRunBenchmark = () => {
    if (!clientRef.current) return;
    setRuntimeError(null);
    setIsBenchmarking(true);
    setBenchProgress({ completed: 0, total: 5, scenarioId: "" });
    setActiveTab("benchmark");
    clientRef.current.startBenchmark({});
  };

  const handleInjectLiveFault = (fault: FaultType) => {
    const targetTool: ToolName | undefined =
      fault === "rate_limit_429" || fault === "tool_timeout"
        ? currentIncident.primaryTool
        : undefined;
    clientRef.current?.injectFault(fault, targetTool);
  };

  return (
    <div className="app-shell">
      <TopBar
        runtimeMode={runtimeMode}
        isWorkerActive={isWorkerActive}
        isRunning={isRunning}
        isBenchmarking={isBenchmarking}
        onRunIncident={() => launchRun()}
        onRunChaosDemo={handleRunChaosDemo}
        onRunBenchmark={handleRunBenchmark}
        onAbort={() => clientRef.current?.abort()}
      />

      <MetricsStrip trace={trace} />

      {runtimeError && (
        <div style={{ padding: "0 18px 8px" }}>
          <div className="callout bad">{runtimeError}</div>
        </div>
      )}

      <main className="workspace-grid">
        <LeftRail
          selectedScenarioId={selectedScenarioId}
          onSelectScenario={setSelectedScenarioId}
          armedFaults={armedFaults}
          onToggleFault={(f) => setArmedFaults((prev) => ({ ...prev, [f]: !prev[f] }))}
          onInjectLiveFault={handleInjectLiveFault}
          isRunning={isRunning}
          customInput={customInput}
          onChangeCustomInput={setCustomInput}
          onOpenGitHubTab={() => setActiveTab("github")}
        />

        <section className="center-stage">
          <AgentDag trace={trace} primaryTool={currentIncident.primaryTool} />

          <div className="panel">
            <div className="tabs-bar">
              <div className="tabs-group" role="tablist">
                <button
                  role="tab"
                  aria-selected={activeTab === "trace"}
                  className={`tab-btn ${activeTab === "trace" ? "active" : ""}`}
                  onClick={() => setActiveTab("trace")}
                >
                  <Terminal size={13} />
                  Live Trace
                </button>
                <button
                  role="tab"
                  aria-selected={activeTab === "diff"}
                  className={`tab-btn ${activeTab === "diff" ? "active" : ""}`}
                  onClick={() => setActiveTab("diff")}
                >
                  <FileDiff size={13} />
                  Diff &amp; Sandbox Verify
                </button>
                <button
                  role="tab"
                  aria-selected={activeTab === "ledger"}
                  className={`tab-btn ${activeTab === "ledger" ? "active" : ""}`}
                  onClick={() => setActiveTab("ledger")}
                >
                  <Layers size={13} />
                  State Ledger &amp; Memory
                </button>
                <button
                  role="tab"
                  aria-selected={activeTab === "benchmark"}
                  className={`tab-btn ${activeTab === "benchmark" ? "active" : ""}`}
                  onClick={() => setActiveTab("benchmark")}
                >
                  <BarChart3 size={13} />
                  Benchmark
                </button>
                <button
                  role="tab"
                  aria-selected={activeTab === "github"}
                  className={`tab-btn ${activeTab === "github" ? "active" : ""}`}
                  onClick={() => setActiveTab("github")}
                >
                  <GitBranch size={13} />
                  GitHub Diagnostics
                </button>
                <button
                  role="tab"
                  aria-selected={activeTab === "settings"}
                  className={`tab-btn ${activeTab === "settings" ? "active" : ""}`}
                  onClick={() => setActiveTab("settings")}
                >
                  <Settings size={13} />
                  Settings / Bridge
                </button>
              </div>
              <span className="mono" style={{ fontSize: 10.5, color: "var(--text-muted)", paddingRight: 4 }}>
                {currentIncident.service}
              </span>
            </div>

            <div className="panel-body">
              {activeTab === "trace" && <LiveTraceTab events={trace?.events ?? []} />}
              {activeTab === "diff" && <DiffVerifyTab incident={currentIncident} trace={trace} />}
              {activeTab === "ledger" && <LedgerMemoryTab trace={trace} />}
              {activeTab === "benchmark" && (
                <BenchmarkTab
                  report={benchmarkReport}
                  progress={benchProgress}
                  isBenchmarking={isBenchmarking}
                  onRunBenchmark={handleRunBenchmark}
                />
              )}
              {activeTab === "github" && <GitHubDiagTab />}
              {activeTab === "settings" && (
                <SettingsTab
                  bridge={bridge}
                  onChangeBridge={setBridge}
                  byok={byok}
                  onChangeByok={setByok}
                  trace={trace}
                />
              )}
            </div>
          </div>
        </section>
      </main>
    </div>
  );
}

export default App;
