import { useState } from "react";
import { Download, KeyRound, Link2, ShieldAlert } from "lucide-react";
import { checkBackendBridgeHealth } from "../engine/workerClient";
import type { BridgeConfig, ByokConfig, RunTrace } from "../engine/types";

interface SettingsTabProps {
  bridge: BridgeConfig;
  onChangeBridge: (next: BridgeConfig) => void;
  byok: ByokConfig;
  onChangeByok: (next: ByokConfig) => void;
  trace: RunTrace | null;
}

export function SettingsTab({
  bridge,
  onChangeBridge,
  byok,
  onChangeByok,
  trace,
}: SettingsTabProps) {
  const [bridgeMsg, setBridgeMsg] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);

  const handleTestBridge = async () => {
    setChecking(true);
    try {
      const res = await checkBackendBridgeHealth(bridge);
      setBridgeMsg(res.ok ? `OK (${res.status}): ${res.message}` : res.message);
    } finally {
      setChecking(false);
    }
  };

  const handleExportTrace = () => {
    if (!trace) return;
    // Never include any secret/key fields — trace holds pure execution telemetry only
    const blob = new Blob([JSON.stringify(trace, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `aegismesh-trace-${trace.scenarioId}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="section-spacer">
      <div className="two-col">
        {/* Optional FastAPI Bridge */}
        <div className="panel" style={{ background: "var(--bg-panel)" }}>
          <div className="panel-header">
            <span className="panel-title inline-flex">
              <Link2 size={13} />
              Optional FastAPI Backend Bridge
            </span>
            <label className="inline-flex" style={{ fontSize: 11, cursor: "pointer" }}>
              <input
                id="bridge-enabled"
                name="bridgeEnabled"
                type="checkbox"
                checked={bridge.enabled}
                onChange={(e) => onChangeBridge({ ...bridge, enabled: e.target.checked })}
              />
              Enable
            </label>
          </div>
          <div className="panel-body section-spacer">
            <div className="field">
              <label className="field-label" htmlFor="bridge-url">
                Local Python SSE Backend URL
              </label>
              <input
                id="bridge-url"
                className="input mono"
                value={bridge.baseUrl}
                onChange={(e) => onChangeBridge({ ...bridge, baseUrl: e.target.value })}
                placeholder="http://localhost:8000"
              />
            </div>
            <button className="btn btn-sm" onClick={handleTestBridge} disabled={checking}>
              {checking ? "Checking /api/health..." : "Test /api/health"}
            </button>
            {bridgeMsg && <div className="callout mono" style={{ fontSize: 10.5 }}>{bridgeMsg}</div>}
          </div>
        </div>

        {/* Optional BYOK LLM */}
        <div className="panel" style={{ background: "var(--bg-panel)" }}>
          <div className="panel-header">
            <span className="panel-title inline-flex">
              <KeyRound size={13} />
              Optional BYOK LLM Synthesizer
            </span>
            <label className="inline-flex" style={{ fontSize: 11, cursor: "pointer" }}>
              <input
                id="byok-enabled"
                name="byokEnabled"
                type="checkbox"
                checked={byok.enabled}
                onChange={(e) => onChangeByok({ ...byok, enabled: e.target.checked })}
              />
              Enable
            </label>
          </div>
          <div className="panel-body section-spacer">
            <div className="callout warn" style={{ fontSize: 10.5 }}>
              <ShieldAlert size={13} style={{ flexShrink: 0 }} />
              <span>
                Session-memory only — NEVER stored in localStorage, cookies, logs, or exported trace JSON. Automatic circuit-breaker fallback to deterministic engine if offline or 429.
              </span>
            </div>
            <div className="two-col">
              <div className="field">
                <label className="field-label" htmlFor="byok-provider">Provider</label>
                <select
                  id="byok-provider"
                  className="select"
                  value={byok.provider}
                  onChange={(e) => {
                    const provider = e.target.value as "gemini" | "openai";
                    onChangeByok({
                      ...byok,
                      provider,
                      model: provider === "gemini" ? "gemini-2.0-flash" : "gpt-4o-mini",
                    });
                  }}
                >
                  <option value="gemini">Google Gemini</option>
                  <option value="openai">OpenAI</option>
                </select>
              </div>
              <div className="field">
                <label className="field-label" htmlFor="byok-model">Model</label>
                <input
                  id="byok-model"
                  className="input mono"
                  value={byok.model}
                  onChange={(e) => onChangeByok({ ...byok, model: e.target.value })}
                />
              </div>
            </div>
            <div className="field">
              <label className="field-label" htmlFor="byok-key">API Key (in-memory only)</label>
              <input
                id="byok-key"
                type="password"
                className="input mono"
                autoComplete="off"
                value={byok.apiKey}
                onChange={(e) => onChangeByok({ ...byok, apiKey: e.target.value })}
                placeholder="Paste key or leave blank for deterministic synthesizer"
              />
            </div>
          </div>
        </div>
      </div>

      {/* Export Trace */}
      <div className="panel" style={{ background: "var(--bg-panel)" }}>
        <div className="panel-header">
          <span className="panel-title">Export Audit &amp; Execution Trace</span>
          <button className="btn btn-sm btn-primary" onClick={handleExportTrace} disabled={!trace}>
            <Download size={12} />
            Download Trace JSON
          </button>
        </div>
        <div className="panel-body" style={{ fontSize: 11.5, color: "var(--text-secondary)" }}>
          Exports the full structured <span className="mono">RunTrace</span> (agent steps, tool calls, circuit-breaker transitions, OCC version history, checkpoint rollback diffs, SHA-256 audit hash chain, and memory compaction metrics). Zero secrets included.
        </div>
      </div>
    </div>
  );
}
