import { useEffect, useState } from "react";
import { CheckCircle2, Play, RotateCcw, XCircle } from "lucide-react";
import { runScenarioVerification } from "../engine/executor";
import type { Incident, RunTrace, VerificationResult } from "../engine/types";

interface DiffVerifyTabProps {
  incident: Incident;
  trace: RunTrace | null;
}

export function DiffVerifyTab({ incident, trace }: DiffVerifyTabProps) {
  const brokenCode = trace?.brokenCode ?? incident.artifact.brokenCode;
  const patchedCode = trace?.patchedCode ?? incident.artifact.patchedCode;
  const [liveCode, setLiveCode] = useState<string>(patchedCode);
  const [manualResult, setManualResult] = useState<VerificationResult | null>(null);

  useEffect(() => {
    setLiveCode(trace?.activePatchCode ?? incident.artifact.patchedCode);
    setManualResult(null);
  }, [incident.id, trace?.runId, trace?.activePatchCode, incident.artifact.patchedCode]);

  const activeResult = manualResult ?? trace?.verification ?? runScenarioVerification(incident, patchedCode);

  const handleReverify = () => {
    const res = runScenarioVerification(incident, liveCode);
    setManualResult(res);
  };

  const brokenLines = brokenCode.split("\n");
  const patchedLines = patchedCode.split("\n");
  const maxVal = Math.max(
    1,
    ...(activeResult.series?.flatMap((s) => [Math.abs(s.broken), Math.abs(s.patched)]) ?? [1])
  );

  return (
    <div className="section-spacer">
      <div className="callout">
        <div>
          <strong style={{ color: "var(--text-primary)" }}>{incident.title}</strong>
          <div style={{ marginTop: 2 }}>{incident.symptom}</div>
          <div style={{ marginTop: 2, color: "var(--accent-teal)" }}>
            SLA Target: {incident.slaTarget}
          </div>
        </div>
      </div>

      {/* Side-by-side Diff */}
      <div className="two-col">
        <div className="code-box">
          <div className="code-box-head">
            <span>BROKEN · {incident.artifact.filename}</span>
            <span className="badge badge-error">BEFORE</span>
          </div>
          <div className="diff-lines">
            {brokenLines.map((line, i) => {
              const changed = patchedLines[i] !== line;
              return (
                <div key={i} className={`diff-line ${changed ? "removed" : "same"}`}>
                  {changed ? "- " : "  "}
                  {line}
                </div>
              );
            })}
          </div>
        </div>

        <div className="code-box">
          <div className="code-box-head">
            <span>SYNTHESIZED · {incident.artifact.filename}</span>
            <span className="badge badge-success">PATCHED</span>
          </div>
          <div className="diff-lines">
            {patchedLines.map((line, i) => {
              const changed = brokenLines[i] !== line;
              return (
                <div key={i} className={`diff-line ${changed ? "added" : "same"}`}>
                  {changed ? "+ " : "  "}
                  {line}
                </div>
              );
            })}
          </div>
        </div>
      </div>

      {/* Live Editable Sandbox */}
      <div className="panel" style={{ background: "var(--bg-panel)" }}>
        <div className="panel-header">
          <span className="panel-title">Interactive Sandbox Verifier (Edit &amp; Execute Live)</span>
          <div className="inline-flex">
            <button
              className="btn btn-sm"
              onClick={() => {
                setLiveCode(brokenCode);
                setManualResult(runScenarioVerification(incident, brokenCode));
              }}
            >
              <RotateCcw size={11} />
              Test Broken
            </button>
            <button
              className="btn btn-sm"
              onClick={() => {
                setLiveCode(patchedCode);
                setManualResult(runScenarioVerification(incident, patchedCode));
              }}
            >
              Load Fix
            </button>
            <button className="btn btn-sm btn-primary" onClick={handleReverify}>
              <Play size={11} />
              Re-run Sandbox Verify
            </button>
          </div>
        </div>
        <div className="panel-body">
          <textarea
            id="sandbox-patch-editor"
            name="sandboxPatchEditor"
            className="code-editor"
            value={liveCode}
            onChange={(e) => setLiveCode(e.target.value)}
            aria-label="Live sandbox patch editor"
          />
        </div>
      </div>

      {/* Assertions & SVG Comparison Chart */}
      <div className="two-col">
        <div className="section-spacer">
          <div className="panel-title">
            Executed Test Assertions ({activeResult.assertions.filter((a) => a.passed).length}/{activeResult.assertions.length} Passed · {activeResult.durationMs}ms)
          </div>
          <div className="assertion-list">
            {activeResult.assertions.map((a) => (
              <div key={a.id} className={`assertion-item ${a.passed ? "pass" : "fail"}`}>
                <div className="inline-flex" style={{ gap: 7, minWidth: 0 }}>
                  {a.passed ? (
                    <CheckCircle2 size={14} color="#34d399" style={{ flexShrink: 0 }} />
                  ) : (
                    <XCircle size={14} color="#fb7185" style={{ flexShrink: 0 }} />
                  )}
                  <div>
                    <div style={{ fontSize: 11.5, fontWeight: 600 }}>{a.name}</div>
                    <div className="mono" style={{ fontSize: 10, color: "var(--text-muted)" }}>
                      expected={a.expected} · actual={a.actual}
                    </div>
                  </div>
                </div>
                <span className={`badge ${a.passed ? "badge-ok" : "badge-error"}`}>
                  {a.passed ? "PASS" : "FAIL"}
                </span>
              </div>
            ))}
          </div>
        </div>

        <div className="section-spacer">
          <div className="panel-title">
            {activeResult.seriesLabel ?? "Before vs After Comparison"}
          </div>
          {activeResult.series && (
            <div className="code-box" style={{ padding: 12 }}>
              <svg viewBox="0 0 420 170" style={{ width: "100%", height: "auto" }} role="img" aria-label="Before vs after bar chart">
                <line x1="28" y1="138" x2="408" y2="138" stroke="#2c3e5b" strokeWidth="1" />
                {activeResult.series.map((pt, idx) => {
                  const slot = 380 / Math.max(1, activeResult.series!.length);
                  const cx = 28 + slot * idx + slot / 2;
                  const barW = Math.min(18, Math.max(8, slot * 0.28));
                  const bh = Math.round((Math.abs(pt.broken) / maxVal) * 108);
                  const ph = Math.round((Math.abs(pt.patched) / maxVal) * 108);
                  return (
                    <g key={pt.label}>
                      <rect x={cx - barW - 2} y={138 - bh} width={barW} height={Math.max(2, bh)} rx={2} fill="rgba(251,113,133,0.75)" />
                      <rect x={cx + 2} y={138 - ph} width={barW} height={Math.max(2, ph)} rx={2} fill="rgba(45,212,191,0.85)" />
                      <text x={cx} y="153" textAnchor="middle" fill="#8ba2c2" fontSize="9.5" fontFamily="var(--font-mono)">
                        {pt.label}
                      </text>
                      <text x={cx - barW / 2 - 2} y={134 - bh} textAnchor="middle" fill="#fda4af" fontSize="8" fontFamily="var(--font-mono)">
                        {pt.broken}
                      </text>
                      <text x={cx + barW / 2 + 2} y={134 - ph} textAnchor="middle" fill="#5eead4" fontSize="8" fontFamily="var(--font-mono)">
                        {pt.patched}
                      </text>
                    </g>
                  );
                })}
                <rect x="290" y="6" width="9" height="9" rx="2" fill="rgba(251,113,133,0.75)" />
                <text x="303" y="14" fill="#9cb0cc" fontSize="9.5">Broken</text>
                <rect x="348" y="6" width="9" height="9" rx="2" fill="rgba(45,212,191,0.85)" />
                <text x="361" y="14" fill="#9cb0cc" fontSize="9.5">Patched</text>
              </svg>
            </div>
          )}
        </div>
      </div>

      {/* Executed Row Preview Table */}
      {activeResult.previewColumns && activeResult.previewRows && (
        <div className="data-table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                {activeResult.previewColumns.map((col) => (
                  <th key={col}>{col}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {activeResult.previewRows.map((row, idx) => (
                <tr key={idx}>
                  {row.map((cell, ci) => (
                    <td key={ci}>{String(cell ?? "")}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
