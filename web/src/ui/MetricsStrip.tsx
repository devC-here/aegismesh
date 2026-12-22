import {
  CheckCircle2,
  Clock,
  GitCommitHorizontal,
  ShieldAlert,
  Sparkles,
  Wrench,
} from "lucide-react";
import type { RunTrace } from "../engine/types";

interface MetricsStripProps {
  trace: RunTrace | null;
}

export function MetricsStrip({ trace }: MetricsStripProps) {
  const m = trace?.metrics;
  const openCount = trace
    ? trace.circuitBreakers.filter((c) => c.state === "OPEN").length
    : 0;
  const halfOpenCount = trace
    ? trace.circuitBreakers.filter((c) => c.state === "HALF_OPEN").length
    : 0;
  const totalBreakers = trace?.circuitBreakers.length ?? 4;

  const cbTone = openCount > 0 ? "bad" : halfOpenCount > 0 ? "warn" : "good";
  const statusTone =
    !m || m.status === "idle"
      ? ""
      : m.status === "resolved"
      ? "good"
      : m.status === "running"
      ? "accent"
      : "bad";

  return (
    <section className="metrics-strip" aria-label="Live Runtime Telemetry">
      <div className="kpi-card accent">
        <div className="kpi-label">
          <span>MTTR / Elapsed</span>
          <Clock size={12} />
        </div>
        <div className="kpi-value">{m ? `${m.elapsedMs} ms` : "—"}</div>
        <div className="kpi-sub">
          {m ? `${m.attemptCount} remediation pass(es) · ${m.retriesExecuted} retries` : "Awaiting run"}
        </div>
      </div>

      <div className={`kpi-card ${m && m.faultsAutoHealed > 0 ? "good" : ""}`}>
        <div className="kpi-label">
          <span>Faults Auto-Healed</span>
          <Wrench size={12} />
        </div>
        <div className="kpi-value">
          {m ? `${m.faultsAutoHealed} / ${m.faultsInjected}` : "0 / 0"}
        </div>
        <div className="kpi-sub">
          {m ? `${m.schemaRepairs} JSON repair(s) · ${m.occConflicts} OCC rebase` : "Chaos recovery ready"}
        </div>
      </div>

      <div className={`kpi-card ${cbTone}`}>
        <div className="kpi-label">
          <span>Circuit Breakers</span>
          <ShieldAlert size={12} />
        </div>
        <div className="kpi-value">
          {openCount > 0
            ? `${openCount} OPEN`
            : halfOpenCount > 0
            ? `${halfOpenCount} HALF_OPEN`
            : `${totalBreakers}/${totalBreakers} CLOSED`}
        </div>
        <div className="kpi-sub">
          {m ? `${m.circuitTrips} trip transition(s) recorded` : "Per-tool isolation armed"}
        </div>
      </div>

      <div className={`kpi-card ${m && m.rollbacks > 0 ? "warn" : ""}`}>
        <div className="kpi-label">
          <span>OCC Version / Rollbacks</span>
          <GitCommitHorizontal size={12} />
        </div>
        <div className="kpi-value">
          {m ? `v${m.occVersion} · ${m.rollbacks} rb` : "v0 · 0 rb"}
        </div>
        <div className="kpi-sub">
          {m
            ? `SHA-256 chain: ${m.auditEntries} links (${m.auditIntegrityValid ? "valid" : "tampered"})`
            : "Tamper-evident ledger"}
        </div>
      </div>

      <div className={`kpi-card ${m && m.tokensSavedPct > 0 ? "accent" : ""}`}>
        <div className="kpi-label">
          <span>Context Tokens Saved</span>
          <Sparkles size={12} />
        </div>
        <div className="kpi-value">
          {m && m.tokensSaved > 0 ? `${m.tokensSavedPct}%` : "0%"}
        </div>
        <div className="kpi-sub">
          {m && m.tokensBeforeCompaction > 0
            ? `${m.tokensBeforeCompaction} -> ${m.tokensAfterCompaction} tokens`
            : "Dual Episodic + Semantic"}
        </div>
      </div>

      <div className={`kpi-card ${statusTone}`}>
        <div className="kpi-label">
          <span>Verification Status</span>
          <CheckCircle2 size={12} />
        </div>
        <div className="kpi-value">
          {!m
            ? "IDLE"
            : m.status === "resolved"
            ? "VERIFIED"
            : m.status.toUpperCase()}
        </div>
        <div className="kpi-sub">
          {m && m.assertionsTotal > 0
            ? `${m.assertionsPassed}/${m.assertionsTotal} assertions passed`
            : "Real sandbox execution"}
        </div>
      </div>
    </section>
  );
}
