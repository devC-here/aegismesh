import type { AgentNode, AgentRole, CircuitBreakerSnapshot, RunTrace, ToolName } from "../engine/types";

interface AgentDagProps {
  trace: RunTrace | null;
  primaryTool: ToolName;
}

const NODE_POS: Record<AgentRole, { x: number; y: number; short: string; sub: string }> = {
  SupervisorPlanner: { x: 20, y: 54, short: "SupervisorPlanner", sub: "DAG & Checkpoint" },
  TelemetryRootCauseAgent: { x: 205, y: 54, short: "TelemetryRootCause", sub: "Schema & Root Cause" },
  PatchSynthesizerAgent: { x: 390, y: 54, short: "PatchSynthesizer", sub: "Patch & OCC Write" },
  SandboxVerifierAgent: { x: 575, y: 54, short: "SandboxVerifier", sub: "Real Verifier Gate" },
  GuardrailChaosAuditor: { x: 760, y: 54, short: "GuardrailAuditor", sub: "SHA-256 Chain Audit" },
};

const NODE_W = 152;
const NODE_H = 74;

function statusColors(status: AgentNode["status"]) {
  switch (status) {
    case "running":
      return { stroke: "#2dd4bf", fill: "rgba(45,212,191,0.12)", dot: "#2dd4bf" };
    case "success":
      return { stroke: "#34d399", fill: "rgba(52,211,153,0.09)", dot: "#34d399" };
    case "retrying":
      return { stroke: "#f59e0b", fill: "rgba(245,158,11,0.12)", dot: "#f59e0b" };
    case "rolled_back":
      return { stroke: "#f59e0b", fill: "rgba(245,158,11,0.14)", dot: "#f59e0b" };
    case "error":
      return { stroke: "#fb7185", fill: "rgba(251,113,133,0.12)", dot: "#fb7185" };
    default:
      return { stroke: "#2c3e5b", fill: "#111927", dot: "#667b99" };
  }
}

function breakerColor(state: CircuitBreakerSnapshot["state"] | undefined) {
  if (state === "OPEN") return { bg: "rgba(251,113,133,0.18)", text: "#fb7185", border: "rgba(251,113,133,0.5)" };
  if (state === "HALF_OPEN") return { bg: "rgba(245,158,11,0.18)", text: "#fbbf24", border: "rgba(245,158,11,0.5)" };
  return { bg: "rgba(52,211,153,0.14)", text: "#34d399", border: "rgba(52,211,153,0.4)" };
}

export function AgentDag({ trace, primaryTool }: AgentDagProps) {
  const agentsMap = new Map<AgentRole, AgentNode>();
  for (const a of trace?.agents ?? []) agentsMap.set(a.id, a);

  const breakerMap = new Map<ToolName, CircuitBreakerSnapshot>();
  for (const cb of trace?.circuitBreakers ?? []) breakerMap.set(cb.tool, cb);

  const activeEdge = trace?.activeEdge;
  const hasRollback = (trace?.rollbacks.length ?? 0) > 0;

  const forwardEdges: Array<{ from: AgentRole; to: AgentRole }> = [
    { from: "SupervisorPlanner", to: "TelemetryRootCauseAgent" },
    { from: "TelemetryRootCauseAgent", to: "PatchSynthesizerAgent" },
    { from: "PatchSynthesizerAgent", to: "SandboxVerifierAgent" },
    { from: "SandboxVerifierAgent", to: "GuardrailChaosAuditor" },
  ];

  const badgeTools: Array<{ tool: ToolName; label: string; cx: number }> = [
    { tool: "telemetry_inspector", label: "telemetry_inspector", cx: 281 },
    { tool: "llm_synthesizer", label: "llm_synthesizer", cx: 466 },
    { tool: primaryTool, label: primaryTool, cx: 651 },
    { tool: "github_diagnostics", label: "github_diagnostics", cx: 836 },
  ];

  return (
    <div className="panel">
      <div className="panel-header">
        <div className="panel-title">5-Agent Supervisor / Specialist Orchestration DAG</div>
        <div className="inline-flex" style={{ gap: 8 }}>
          {hasRollback && (
            <span className="badge badge-warn">
              {trace?.rollbacks.length} Rollback Loop(s) Triggered
            </span>
          )}
          <span className="badge badge-info">
            {trace ? trace.scenarioId : "Standby"}
          </span>
        </div>
      </div>
      <div className="dag-wrap">
        <svg viewBox="0 0 932 212" className="dag-svg" role="img" aria-label="AegisMesh 5-agent execution DAG">
          <defs>
            <marker id="arrow-idle" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
              <path d="M0,1 L7,4 L0,7 Z" fill="#3b5070" />
            </marker>
            <marker id="arrow-active" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
              <path d="M0,1 L7,4 L0,7 Z" fill="#2dd4bf" />
            </marker>
            <marker id="arrow-rollback" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
              <path d="M0,1 L7,4 L0,7 Z" fill="#f59e0b" />
            </marker>
            <marker id="arrow-done" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
              <path d="M0,1 L7,4 L0,7 Z" fill="#34d399" />
            </marker>
          </defs>

          {/* Forward edges */}
          {forwardEdges.map(({ from, to }) => {
            const p1 = NODE_POS[from];
            const p2 = NODE_POS[to];
            const x1 = p1.x + NODE_W;
            const x2 = p2.x - 2;
            const y = p1.y + NODE_H / 2;
            const isActive = activeEdge?.from === from && activeEdge?.to === to;
            const isDone = agentsMap.get(from)?.status === "success" && agentsMap.get(to)?.status !== "idle";
            const stroke = isActive ? "#2dd4bf" : isDone ? "#34d399" : "#2f4362";
            const marker = isActive ? "url(#arrow-active)" : isDone ? "url(#arrow-done)" : "url(#arrow-idle)";
            return (
              <line
                key={`${from}-${to}`}
                x1={x1}
                y1={y}
                x2={x2}
                y2={y}
                stroke={stroke}
                strokeWidth={isActive ? 2.6 : 1.7}
                className={isActive ? "edge-animated" : undefined}
                markerEnd={marker}
              />
            );
          })}

          {/* Curved Rollback / Re-synthesis Edge: SandboxVerifier -> PatchSynthesizer */}
          <path
            d="M 651 54 C 651 12, 466 12, 466 52"
            fill="none"
            stroke={activeEdge?.style === "rollback" || hasRollback ? "#f59e0b" : "#24344d"}
            strokeWidth={activeEdge?.style === "rollback" ? 2.6 : hasRollback ? 1.8 : 1.2}
            strokeDasharray={activeEdge?.style === "rollback" ? "6 5" : "4 4"}
            className={activeEdge?.style === "rollback" ? "edge-animated" : undefined}
            markerEnd={activeEdge?.style === "rollback" || hasRollback ? "url(#arrow-rollback)" : "url(#arrow-idle)"}
          />
          <text
            x={558}
            y={20}
            textAnchor="middle"
            fontSize="9.5"
            fontFamily="var(--font-mono)"
            fill={activeEdge?.style === "rollback" || hasRollback ? "#fbbf24" : "#5e7494"}
          >
            {hasRollback
              ? `OCC CHECKPOINT ROLLBACK (${trace?.rollbacks.length}x)`
              : "regression rollback / retry loop"}
          </text>

          {/* 5 Agent Nodes */}
          {(Object.keys(NODE_POS) as AgentRole[]).map((role) => {
            const pos = NODE_POS[role];
            const node = agentsMap.get(role);
            const st = node?.status ?? "idle";
            const col = statusColors(st);
            return (
              <g key={role}>
                {st === "running" && (
                  <rect
                    x={pos.x - 4}
                    y={pos.y - 4}
                    width={NODE_W + 8}
                    height={NODE_H + 8}
                    rx={12}
                    fill="none"
                    stroke={col.stroke}
                    strokeWidth={1.6}
                    className="pulse-ring"
                  />
                )}
                <rect
                  x={pos.x}
                  y={pos.y}
                  width={NODE_W}
                  height={NODE_H}
                  rx={9}
                  fill={col.fill}
                  stroke={col.stroke}
                  strokeWidth={st === "running" ? 2 : 1.3}
                />
                <circle cx={pos.x + 14} cy={pos.y + 18} r={4.2} fill={col.dot} />
                <text
                  x={pos.x + 24}
                  y={pos.y + 22}
                  fill="#e7eef8"
                  fontSize="11.2"
                  fontWeight="700"
                  fontFamily="var(--font-sans)"
                >
                  {pos.short}
                </text>
                <text
                  x={pos.x + 12}
                  y={pos.y + 40}
                  fill="#8ba2c2"
                  fontSize="9.8"
                  fontFamily="var(--font-sans)"
                >
                  {pos.sub}
                </text>
                <text
                  x={pos.x + 12}
                  y={pos.y + 60}
                  fill="#6e85a6"
                  fontSize="9.5"
                  fontFamily="var(--font-mono)"
                >
                  {node && node.attempts > 0
                    ? `${st.toUpperCase()} · ${node.attempts}x · ${node.lastLatencyMs}ms`
                    : "IDLE · ready"}
                </text>
              </g>
            );
          })}

          {/* Tool Circuit Breaker Badges */}
          <line x1={20} y1={154} x2={912} y2={154} stroke="#1a273c" strokeDasharray="3 3" />
          <text
            x={22}
            y={179}
            fill="#667b99"
            fontSize="9.5"
            fontWeight="700"
            fontFamily="var(--font-mono)"
          >
            TOOL BREAKERS:
          </text>
          {badgeTools.map(({ tool, label, cx }) => {
            const cb = breakerMap.get(tool);
            const state = cb?.state ?? "CLOSED";
            const style = breakerColor(state);
            const width = 166;
            const x = cx - width / 2;
            const clampedX = Math.max(122, Math.min(912 - width, x));
            return (
              <g key={tool}>
                <line
                  x1={clampedX + width / 2}
                  y1={128}
                  x2={clampedX + width / 2}
                  y2={162}
                  stroke="#22324a"
                  strokeWidth={1}
                />
                <rect
                  x={clampedX}
                  y={162}
                  width={width}
                  height={32}
                  rx={6}
                  fill={style.bg}
                  stroke={style.border}
                  strokeWidth={1}
                />
                <text
                  x={clampedX + width / 2}
                  y={175}
                  textAnchor="middle"
                  fill="#cbd8eb"
                  fontSize="9.1"
                  fontFamily="var(--font-mono)"
                >
                  {label}
                </text>
                <text
                  x={clampedX + width / 2}
                  y={188}
                  textAnchor="middle"
                  fill={style.text}
                  fontSize="9.2"
                  fontWeight="700"
                  fontFamily="var(--font-mono)"
                >
                  {state}
                  {cb && cb.totalFailures > 0 ? ` (${cb.totalFailures} err)` : ""}
                </text>
              </g>
            );
          })}
        </svg>
      </div>
    </div>
  );
}
