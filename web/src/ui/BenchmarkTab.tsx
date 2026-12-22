import { BarChart3, Play } from "lucide-react";
import type { BenchmarkReport } from "../engine/types";

interface BenchmarkTabProps {
  report: BenchmarkReport | null;
  progress: { completed: number; total: number; scenarioId: string } | null;
  isBenchmarking: boolean;
  onRunBenchmark: () => void;
}

export function BenchmarkTab({
  report,
  progress,
  isBenchmarking,
  onRunBenchmark,
}: BenchmarkTabProps) {
  return (
    <div className="section-spacer">
      <div className="callout">
        <div style={{ flex: 1 }}>
          <strong>Live In-Browser Benchmark (Real Execution — Zero Hardcoded Numbers)</strong>
          <div style={{ marginTop: 2 }}>
            Runs all 5 executable incidents through <strong>Naive Sequential Agent</strong> vs <strong>AegisMesh Resilient DAG</strong> inside the WebWorker under identical injected chaos fault mixes.
          </div>
        </div>
        <button className="btn btn-primary btn-sm" onClick={onRunBenchmark} disabled={isBenchmarking}>
          <Play size={12} />
          {isBenchmarking
            ? `Running ${progress?.completed ?? 0}/${progress?.total ?? 5}...`
            : "Run Benchmark"}
        </button>
      </div>

      {!report ? (
        <div className="empty-state">
          <BarChart3 size={22} style={{ marginBottom: 6, opacity: 0.7 }} />
          <div>Click <strong>Run Benchmark</strong> to measure live success rate, fault auto-healing, rollbacks, schema repairs, and context token savings across all 5 scenarios.</div>
        </div>
      ) : (
        <>
          <div className="two-col">
            <div className="kpi-card bad">
              <div className="kpi-label">Naive Sequential Baseline</div>
              <div className="kpi-value">{report.summary.baselineSuccessRate}% Resolved</div>
              <div className="kpi-sub">Avg {report.summary.baselineAvgLatencyMs}ms · 0 rollbacks · 0 repairs</div>
              <div className="bar-track" style={{ marginTop: 6 }}>
                <div
                  className="bar-fill"
                  style={{ width: `${Math.max(3, report.summary.baselineSuccessRate)}%`, background: "#fb7185" }}
                />
              </div>
            </div>
            <div className="kpi-card good">
              <div className="kpi-label">AegisMesh Resilient DAG</div>
              <div className="kpi-value">{report.summary.resilientSuccessRate}% Resolved</div>
              <div className="kpi-sub">
                {report.summary.totalFaultsHealed} healed · {report.summary.totalRollbacks} rollbacks · {report.summary.totalSchemaRepairs} repairs · avg {report.summary.avgTokensSavedPct}% tokens saved
              </div>
              <div className="bar-track" style={{ marginTop: 6 }}>
                <div
                  className="bar-fill"
                  style={{ width: `${Math.max(3, report.summary.resilientSuccessRate)}%`, background: "#2dd4bf" }}
                />
              </div>
            </div>
          </div>

          <div className="data-table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Scenario</th>
                  <th>Chaos Fault Mix</th>
                  <th>Baseline</th>
                  <th>AegisMesh</th>
                  <th>Auto-Healed</th>
                  <th>Rollbacks</th>
                  <th>Repairs</th>
                  <th>CB Trips</th>
                  <th>Tokens Saved</th>
                  <th>Latency</th>
                </tr>
              </thead>
              <tbody>
                {report.rows.map((row) => (
                  <tr key={row.scenarioId}>
                    <td style={{ fontWeight: 700 }}>{row.title}</td>
                    <td style={{ fontSize: 10, color: "var(--text-muted)" }}>
                      {row.faults.join(", ")}
                    </td>
                    <td>
                      <span className={`badge ${row.baseline.resolved ? "badge-ok" : "badge-error"}`}>
                        {row.baseline.resolved ? "PASS" : "CRASH"}
                      </span>
                    </td>
                    <td>
                      <span className={`badge ${row.resilient.resolved ? "badge-ok" : "badge-error"}`}>
                        {row.resilient.resolved ? "RESOLVED" : "FAIL"}
                      </span>
                    </td>
                    <td>{row.resilient.autoHealed}</td>
                    <td>{row.resilient.rollbacks}</td>
                    <td>{row.resilient.schemaRepairs}</td>
                    <td>{row.resilient.circuitTrips}</td>
                    <td>{row.resilient.tokensSavedPct}%</td>
                    <td>{row.resilient.elapsedMs}ms</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div style={{ fontSize: 10.5, color: "var(--text-muted)" }} className="mono">
            Measured live at {report.executedAt} · seed={report.seed} · all SHA-256 audit chains valid: {String(report.rows.every((r) => r.resilient.auditValid))}
          </div>
        </>
      )}
    </div>
  );
}
