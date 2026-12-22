import { useEffect, useState } from "react";
import { AlertOctagon, CheckCircle2, Lock, RotateCcw, ShieldCheck } from "lucide-react";
import { verifyAuditLogStandalone } from "../engine/stateLedger";
import type { AuditLogEntry, LedgerVerificationReport, RunTrace } from "../engine/types";

interface LedgerMemoryTabProps {
  trace: RunTrace | null;
}

export function LedgerMemoryTab({ trace }: LedgerMemoryTabProps) {
  const [tamperedLog, setTamperedLog] = useState<AuditLogEntry[] | null>(null);
  const [report, setReport] = useState<LedgerVerificationReport | null>(null);

  useEffect(() => {
    setTamperedLog(null);
    setReport(trace?.auditReport ?? null);
  }, [trace?.runId, trace?.auditReport]);

  if (!trace) {
    return (
      <div className="empty-state">
        Run any incident first to inspect the OCC versioned state ledger, checkpoint rollback diffs, SHA-256 tamper-evident audit chain, and Episodic/Semantic memory compaction.
      </div>
    );
  }

  const activeAuditLog = tamperedLog ?? trace.auditLog;
  const currentReport = report ?? verifyAuditLogStandalone(activeAuditLog);
  const comp = trace.compactionReport;
  const beforeBar = 100;
  const afterBar =
    comp.tokensBefore > 0
      ? Math.max(8, Math.round((comp.tokensAfter / comp.tokensBefore) * 100))
      : 100;

  const handleVerify = () => {
    setReport(verifyAuditLogStandalone(activeAuditLog));
  };

  const handleSimulateTamper = () => {
    if (trace.auditLog.length === 0) return;
    const copy = trace.auditLog.map((e) => ({ ...e }));
    const idx = Math.min(copy.length - 1, Math.floor(copy.length / 2));
    copy[idx] = { ...copy[idx], detail: `${copy[idx].detail} [ALTERED_BY_ATTACKER]` };
    setTamperedLog(copy);
    setReport(verifyAuditLogStandalone(copy));
  };

  return (
    <div className="section-spacer">
      {/* Dual Memory Compaction Card */}
      <div className="panel" style={{ background: "var(--bg-panel)" }}>
        <div className="panel-header">
          <span className="panel-title">Dual Episodic + Semantic Memory Compaction</span>
          <span className="badge badge-teal">
            {comp.savingsPct}% Saved ({comp.tokensSaved} tokens)
          </span>
        </div>
        <div className="panel-body section-spacer">
          <div className="two-col">
            <div>
              <div className="inline-flex" style={{ justifyContent: "space-between", width: "100%", marginBottom: 4, fontSize: 11 }}>
                <span>Before Compaction</span>
                <span className="mono">{comp.tokensBefore} tokens</span>
              </div>
              <div className="bar-track">
                <div className="bar-fill" style={{ width: `${beforeBar}%`, background: "#f59e0b" }} />
              </div>
            </div>
            <div>
              <div className="inline-flex" style={{ justifyContent: "space-between", width: "100%", marginBottom: 4, fontSize: 11 }}>
                <span>After Compaction ({comp.pinnedRetained} pinned anchors kept)</span>
                <span className="mono">{comp.tokensAfter} tokens</span>
              </div>
              <div className="bar-track">
                <div className="bar-fill" style={{ width: `${afterBar}%`, background: "#2dd4bf" }} />
              </div>
            </div>
          </div>
          <div style={{ fontSize: 11, color: "var(--text-secondary)" }}>{comp.summaryNote}</div>
          <div className="data-table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Kind</th>
                  <th>Title</th>
                  <th>Anchor</th>
                  <th>Tokens</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {trace.memoryItems.map((m) => (
                  <tr key={m.id} style={{ opacity: m.evicted ? 0.52 : 1 }}>
                    <td>
                      <span className={`badge ${m.kind === "semantic" ? "badge-teal" : "badge-info"}`}>
                        {m.kind}
                      </span>
                    </td>
                    <td>{m.title}</td>
                    <td>{m.pinned ? "PINNED" : "ephemeral"}</td>
                    <td>{m.tokens}</td>
                    <td>{m.evicted ? "EVICTED -> DIGEST" : "RETAINED"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {/* Checkpoint Rollbacks */}
      {trace.rollbacks.length > 0 && (
        <div className="panel" style={{ background: "var(--bg-panel)" }}>
          <div className="panel-header">
            <span className="panel-title">Checkpoint Rollback Diffs ({trace.rollbacks.length})</span>
            <span className="badge badge-warn">Atomic Revert</span>
          </div>
          <div className="panel-body section-spacer">
            {trace.rollbacks.map((rb, idx) => (
              <div key={idx} className="callout warn" style={{ flexDirection: "column", gap: 6 }}>
                <div className="mono" style={{ fontSize: 11 }}>
                  <strong>{rb.checkpointId}</strong> ({rb.checkpointLabel}): v{rb.fromVersion} -&gt; v{rb.toVersion} · {rb.reason}
                </div>
                {rb.diff.map((d) => (
                  <div key={d.key} className="mono" style={{ fontSize: 10.5 }}>
                    <span style={{ color: "#fb7185" }}>- {d.key}: {d.before}</span>
                    <br />
                    <span style={{ color: "#34d399" }}>+ {d.key}: {d.after}</span>
                  </div>
                ))}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Tamper-Evident SHA-256 Audit Chain */}
      <div className="panel" style={{ background: "var(--bg-panel)" }}>
        <div className="panel-header">
          <span className="panel-title inline-flex">
            <Lock size={13} />
            SHA-256 Tamper-Evident Audit Hash Chain ({activeAuditLog.length} links)
          </span>
          <div className="inline-flex">
            <button className="btn btn-sm btn-danger" onClick={handleSimulateTamper}>
              <AlertOctagon size={11} />
              Simulate Tamper
            </button>
            {tamperedLog && (
              <button
                className="btn btn-sm"
                onClick={() => {
                  setTamperedLog(null);
                  setReport(verifyAuditLogStandalone(trace.auditLog));
                }}
              >
                <RotateCcw size={11} />
                Restore Log
              </button>
            )}
            <button className="btn btn-sm btn-primary" onClick={handleVerify}>
              <ShieldCheck size={11} />
              Verify Integrity
            </button>
          </div>
        </div>
        <div className="panel-body section-spacer">
          <div className={`callout ${currentReport.valid ? "good" : "bad"}`}>
            {currentReport.valid ? (
              <CheckCircle2 size={15} style={{ flexShrink: 0 }} />
            ) : (
              <AlertOctagon size={15} style={{ flexShrink: 0 }} />
            )}
            <span>
              {currentReport.valid
                ? `Integrity VERIFIED: All ${currentReport.checkedEntries} SHA-256 chained ledger entries match genesis-to-head recomputation.`
                : `TAMPER DETECTED at entry #${currentReport.brokenAtIndex}: ${currentReport.reason}`}
            </span>
          </div>

          <div className="data-table-wrap" style={{ maxHeight: 260, overflowY: "auto" }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Action</th>
                  <th>Actor</th>
                  <th>Ver</th>
                  <th>Detail</th>
                  <th>SHA-256</th>
                </tr>
              </thead>
              <tbody>
                {activeAuditLog.map((e) => (
                  <tr
                    key={e.index}
                    style={
                      !currentReport.valid && currentReport.brokenAtIndex === e.index
                        ? { background: "rgba(251,113,133,0.14)" }
                        : undefined
                    }
                  >
                    <td>{e.index}</td>
                    <td>
                      <span
                        className={`badge ${
                          e.action === "CONFLICT" || e.action === "ROLLBACK"
                            ? "badge-warn"
                            : e.action === "CHECKPOINT"
                            ? "badge-info"
                            : "badge-ok"
                        }`}
                      >
                        {e.action}
                      </span>
                    </td>
                    <td>{String(e.actor).replace("Agent", "")}</td>
                    <td>v{e.versionAfter}</td>
                    <td style={{ maxWidth: 320, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {e.detail}
                    </td>
                    <td title={e.hash}>{e.hash.slice(0, 12)}…</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
}
