import { useMemo, useState } from "react";
import { ChevronDown, ChevronRight, Terminal } from "lucide-react";
import type { TraceEvent } from "../engine/types";

type FilterKey = "all" | "agent" | "tool" | "fault" | "repair" | "state" | "verify";

const FILTER_MAP: Record<FilterKey, (ev: TraceEvent) => boolean> = {
  all: () => true,
  agent: (e) => e.kind === "agent_start" || e.kind === "agent_done" || e.kind === "agent_retry" || e.kind === "edge_active",
  tool: (e) => e.kind === "tool_call" || Boolean(e.tool),
  fault: (e) => e.kind === "fault_injected" || e.kind === "circuit_transition" || e.kind === "run_failed",
  repair: (e) => e.kind === "schema_repair" || e.kind === "rollback" || e.kind === "agent_retry",
  state: (e) => e.kind === "state_commit" || e.kind === "state_conflict" || e.kind === "checkpoint_saved" || e.kind === "memory_compaction",
  verify: (e) => e.kind === "verify_result" || e.kind === "run_complete",
};

interface LiveTraceTabProps {
  events: TraceEvent[];
}

export function LiveTraceTab({ events }: LiveTraceTabProps) {
  const [filter, setFilter] = useState<FilterKey>("all");
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});

  const visible = useMemo(
    () => events.filter(FILTER_MAP[filter]),
    [events, filter]
  );

  const toggle = (id: string) =>
    setExpanded((prev) => ({ ...prev, [id]: !prev[id] }));

  return (
    <div className="section-spacer">
      <div className="filter-bar">
        {(
          [
            ["all", `All (${events.length})`],
            ["agent", "Agent"],
            ["tool", "Tool"],
            ["fault", "Fault & CB"],
            ["repair", "Repair / RB"],
            ["state", "State & Mem"],
            ["verify", "Verify"],
          ] as Array<[FilterKey, string]>
        ).map(([key, label]) => (
          <button
            key={key}
            className={`filter-pill ${filter === key ? "active" : ""}`}
            onClick={() => setFilter(key)}
          >
            {label}
          </button>
        ))}
      </div>

      {visible.length === 0 ? (
        <div className="empty-state">
          <Terminal size={20} style={{ marginBottom: 6, opacity: 0.7 }} />
          <div>No trace events yet. Click <strong>Run Incident</strong> or <strong>Run Fault-Injection Demo</strong> to stream real WebWorker execution events.</div>
        </div>
      ) : (
        <div className="trace-list">
          {visible.map((ev) => {
            const hasDetails = Boolean(ev.payload || ev.repairDiff);
            const isOpen = Boolean(expanded[ev.id]);
            return (
              <div key={ev.id} className={`trace-row level-${ev.level}`}>
                <div
                  className="trace-row-head"
                  onClick={() => hasDetails && toggle(ev.id)}
                >
                  <div className="inline-flex" style={{ gap: 6, flex: 1, minWidth: 0 }}>
                    {hasDetails ? (
                      isOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />
                    ) : (
                      <span style={{ width: 13 }} />
                    )}
                    <span className="badge badge-info" style={{ flexShrink: 0 }}>
                      {ev.kind}
                    </span>
                    <span className="trace-msg">{ev.message}</span>
                  </div>
                  <div className="trace-meta">
                    {ev.agent && <span>{ev.agent.replace("Agent", "")}</span>}
                    {ev.latencyMs !== undefined && <span>{ev.latencyMs}ms</span>}
                    <span>+{ev.elapsedMs}ms</span>
                  </div>
                </div>

                {isOpen && ev.repairDiff && (
                  <div className="trace-payload">
                    <div style={{ color: "#fbbf24", marginBottom: 4 }}>
                      Schema Repair Steps ({ev.repairDiff.attempts} pass): {ev.repairDiff.appliedSteps.join(" · ")}
                    </div>
                    <div className="two-col">
                      <div>
                        <div style={{ color: "#fb7185", marginBottom: 2 }}>BEFORE (Malformed):</div>
                        {ev.repairDiff.beforeRaw}
                      </div>
                      <div>
                        <div style={{ color: "#34d399", marginBottom: 2 }}>AFTER (Strict JSON):</div>
                        {ev.repairDiff.afterJson}
                      </div>
                    </div>
                  </div>
                )}

                {isOpen && ev.payload && !ev.repairDiff && (
                  <pre className="trace-payload">{JSON.stringify(ev.payload, null, 2)}</pre>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
