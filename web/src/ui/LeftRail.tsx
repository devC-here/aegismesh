import {
  AlertTriangle,
  Code2,
  Database,
  Flame,
  GitBranch,
  Zap,
} from "lucide-react";
import { FAULT_CATALOG } from "../engine/resilience";
import { SCENARIOS } from "../engine/scenarios";
import type { CustomIncidentInput, FaultType, ScenarioId } from "../engine/types";

const FAULT_ORDER: FaultType[] = [
  "rate_limit_429",
  "tool_timeout",
  "corrupted_json",
  "state_version_conflict",
  "bad_patch_regression",
];

interface LeftRailProps {
  selectedScenarioId: ScenarioId;
  onSelectScenario: (id: ScenarioId) => void;
  armedFaults: Record<FaultType, boolean>;
  onToggleFault: (fault: FaultType) => void;
  onInjectLiveFault: (fault: FaultType) => void;
  isRunning: boolean;
  customInput: CustomIncidentInput;
  onChangeCustomInput: (next: CustomIncidentInput) => void;
  onOpenGitHubTab: () => void;
}

export function LeftRail({
  selectedScenarioId,
  onSelectScenario,
  armedFaults,
  onToggleFault,
  onInjectLiveFault,
  isRunning,
  customInput,
  onChangeCustomInput,
  onOpenGitHubTab,
}: LeftRailProps) {
  return (
    <aside className="left-rail" aria-label="Scenarios and Chaos Controls">
      <div className="panel">
        <div className="panel-header">
          <div className="panel-title">
            <Database size={13} />
            Incidents (5 + Custom)
          </div>
          <span className="badge badge-teal">Live Sandbox</span>
        </div>
        <div className="panel-body">
          <div className="scenario-list">
            {SCENARIOS.map((s) => {
              const active = selectedScenarioId === s.id;
              return (
                <button
                  key={s.id}
                  className={`scenario-card ${active ? "active" : ""}`}
                  onClick={() => onSelectScenario(s.id)}
                >
                  <div className="scenario-card-top">
                    <span className="scenario-name">{s.shortTitle}</span>
                    <span className={`badge ${s.severity === "P0" ? "badge-p0" : "badge-p1"}`}>
                      {s.severity}
                    </span>
                  </div>
                  <div className="scenario-meta">
                    {s.category} · {s.primaryTool}
                  </div>
                </button>
              );
            })}

            <button
              className={`scenario-card ${selectedScenarioId === "custom-incident" ? "active" : ""}`}
              onClick={() => onSelectScenario("custom-incident")}
            >
              <div className="scenario-card-top">
                <span className="scenario-name inline-flex">
                  <Code2 size={13} />
                  Custom Incident Mode
                </span>
                <span className="badge badge-info">EDIT</span>
              </div>
              <div className="scenario-meta">Paste SQL query or JSON retry policy</div>
            </button>

            <button className="scenario-card" onClick={onOpenGitHubTab}>
              <div className="scenario-card-top">
                <span className="scenario-name inline-flex">
                  <GitBranch size={13} />
                  Live GitHub Repo Diagnostics
                </span>
                <span className="badge badge-ok">API</span>
              </div>
              <div className="scenario-meta">Real api.github.com fetch + breaker triage</div>
            </button>
          </div>

          {selectedScenarioId === "custom-incident" && (
            <div className="section-spacer" style={{ marginTop: 10 }}>
              <div className="field">
                <label className="field-label" htmlFor="custom-mode">
                  Custom Sandbox Kind
                </label>
                <select
                  id="custom-mode"
                  className="select"
                  value={customInput.mode}
                  onChange={(e) =>
                    onChangeCustomInput({
                      ...customInput,
                      mode: e.target.value as "sql" | "json",
                    })
                  }
                >
                  <option value="json">Gateway JSON Retry Policy</option>
                  <option value="sql">SQL Revenue Join Query</option>
                </select>
              </div>
              <div className="field">
                <label className="field-label" htmlFor="custom-code">
                  Broken Artifact Snippet
                </label>
                <textarea
                  id="custom-code"
                  className="code-editor"
                  style={{ minHeight: 118 }}
                  value={customInput.code}
                  onChange={(e) =>
                    onChangeCustomInput({ ...customInput, code: e.target.value })
                  }
                />
              </div>
            </div>
          )}
        </div>
      </div>

      <div className="panel">
        <div className="panel-header">
          <div className="panel-title">
            <Flame size={13} />
            Chaos Fault Injection
          </div>
          <span className="badge badge-warn">
            {FAULT_ORDER.filter((f) => armedFaults[f]).length} Armed
          </span>
        </div>
        <div className="panel-body">
          <div className="fault-list">
            {FAULT_ORDER.map((fault) => {
              const meta = FAULT_CATALOG[fault];
              const checked = armedFaults[fault];
              return (
                <div key={fault} className={`fault-row ${checked ? "armed" : ""}`}>
                  <label className="fault-label-wrap">
                    <input
                      id={`fault-toggle-${fault}`}
                      name={`fault-${fault}`}
                      type="checkbox"
                      checked={checked}
                      onChange={() => onToggleFault(fault)}
                      style={{ marginTop: 2 }}
                    />
                    <div>
                      <div className="fault-title">{meta.label}</div>
                      <div className="fault-desc">{meta.description}</div>
                    </div>
                  </label>
                  {isRunning && (
                    <button
                      className="btn btn-sm btn-chaos"
                      onClick={() => onInjectLiveFault(fault)}
                      title={`Trigger ${meta.shortLabel} mid-run right now`}
                    >
                      <Zap size={11} />
                      Fire
                    </button>
                  )}
                </div>
              );
            })}
          </div>
          <div className="callout warn" style={{ marginTop: 9, fontSize: 10.5 }}>
            <AlertTriangle size={13} style={{ flexShrink: 0, marginTop: 1 }} />
            <span>
              Toggled faults arm before execution. While running, click <strong>Fire</strong> to inject live mid-run faults directly into the WebWorker queue.
            </span>
          </div>
        </div>
      </div>
    </aside>
  );
}
