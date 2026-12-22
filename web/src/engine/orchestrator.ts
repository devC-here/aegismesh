import { callByokPatchSynthesizer, runScenarioVerification } from "./executor";
import { DualMemoryStore } from "./memory";
import {
  ChaosFaultInjector,
  CircuitBreaker,
  computeBackoffMs,
  TokenBucketRateLimiter,
  ToolError,
  validateAndRepairJson,
} from "./resilience";
import { buildIncident } from "./scenarios";
import { StateLedger, VersionConflictError } from "./stateLedger";
import type {
  AgentNode,
  AgentRole,
  ByokConfig,
  CustomIncidentInput,
  FaultType,
  Incident,
  RunMode,
  RunTrace,
  ScenarioId,
  ToolCallRecord,
  ToolName,
  TraceEvent,
  VerificationResult,
} from "./types";

const AGENT_DEFS: Array<{ id: AgentRole; label: string; subtitle: string; tools: ToolName[] }> = [
  {
    id: "SupervisorPlanner",
    label: "SupervisorPlanner",
    subtitle: "DAG router · Checkpoints · Budget",
    tools: ["telemetry_inspector"],
  },
  {
    id: "TelemetryRootCauseAgent",
    label: "TelemetryRootCause",
    subtitle: "Schema triage · Root-cause pin",
    tools: ["telemetry_inspector", "github_diagnostics"],
  },
  {
    id: "PatchSynthesizerAgent",
    label: "PatchSynthesizer",
    subtitle: "Symbolic/BYOK patch · OCC write",
    tools: ["llm_synthesizer"],
  },
  {
    id: "SandboxVerifierAgent",
    label: "SandboxVerifier",
    subtitle: "Live executor · Regression gate",
    tools: ["sql_sandbox", "etl_executor", "config_simulator", "occ_ledger_sim", "pagination_runner"],
  },
  {
    id: "GuardrailChaosAuditor",
    label: "GuardrailAuditor",
    subtitle: "SHA-256 chain · Breaker health",
    tools: ["telemetry_inspector"],
  },
];

const TELEMETRY_DIAG_SCHEMA = {
  rootCause: { type: "string" as const, required: true },
  confidence: { type: "number" as const, defaultValue: 0.92 },
  severity: { type: "string" as const, defaultValue: "P1" },
  suspectComponent: { type: "string" as const, required: true },
  pinnedFacts: { type: "array" as const, defaultValue: [] },
};

function sleep(ms: number): Promise<void> {
  if (ms <= 0) return Promise.resolve();
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function makeCorruptedTelemetryPayload(incident: Incident): string {
  return [
    "```json",
    "{",
    `  rootCause: '${incident.rootCauseHint.replace(/'/g, "")}',`,
    `  confidence: "0.94",`,
    `  severity: "${incident.severity}",`,
    `  suspectComponent: "${incident.service}",`,
    `  extraNoise: NaN,`,
    `  pinnedFacts: "causal-anchor:${incident.id}",`,
    "}",
    "```",
  ].join("\n");
}

function makeValidTelemetryPayload(incident: Incident): string {
  return JSON.stringify({
    rootCause: incident.rootCauseHint,
    confidence: 0.95,
    severity: incident.severity,
    suspectComponent: incident.service,
    pinnedFacts: [
      `service=${incident.service}`,
      `symptom=${incident.symptom}`,
      `sla=${incident.slaTarget}`,
    ],
  });
}

export interface RunOptions {
  scenarioId: ScenarioId;
  mode?: RunMode;
  enabledFaults?: FaultType[];
  seed?: number;
  pacingMs?: number;
  customInput?: CustomIncidentInput;
  byok?: ByokConfig;
  overridePatchCode?: string;
  onEvent?: (trace: RunTrace, latestEvent?: TraceEvent) => void;
  abortSignal?: { aborted: boolean };
  faultQueueRef?: { current: ChaosFaultInjector | null };
}

export async function executeAegisRun(options: RunOptions): Promise<RunTrace> {
  const mode: RunMode = options.mode ?? "resilient";
  const seed = options.seed ?? 20261231;
  const pacingMs = options.pacingMs ?? 0;
  const startedAtMs = performance.now();
  const startedAt = new Date().toISOString();
  const incident = buildIncident(options.scenarioId, options.customInput);
  const runId = `run-${incident.id}-${mode}-${Date.now().toString(36)}`;

  const ledger = new StateLedger();
  const memory = new DualMemoryStore(420);
  const rateLimiter = new TokenBucketRateLimiter(12, 24);
  const injector = new ChaosFaultInjector(options.enabledFaults ?? [], incident.primaryTool);
  if (options.faultQueueRef) {
    options.faultQueueRef.current = injector;
  }

  const breakers = new Map<ToolName, CircuitBreaker>();
  const allTools: ToolName[] = [
    "telemetry_inspector",
    incident.primaryTool,
    "llm_synthesizer",
    "github_diagnostics",
  ];
  const uniqueTools = Array.from(new Set(allTools));
  for (const t of uniqueTools) {
    breakers.set(
      t,
      new CircuitBreaker(t, {
        failureThreshold: 2,
        recoveryCooldownMs: pacingMs > 0 ? 180 : 12,
        halfOpenThreshold: 1,
      })
    );
  }

  const agents: AgentNode[] = AGENT_DEFS.map((def) => ({
    id: def.id,
    label: def.label,
    subtitle: def.subtitle,
    status: "idle",
    attempts: 0,
    lastLatencyMs: 0,
    tools: def.tools.filter((t) => t === "telemetry_inspector" || t === "llm_synthesizer" || t === "github_diagnostics" || t === incident.primaryTool),
    lastMessage: "Standing by",
  }));

  const events: TraceEvent[] = [];
  const toolCalls: ToolCallRecord[] = [];
  let seq = 0;
  let faultsInjected = 0;
  let faultsAutoHealed = 0;
  let retriesExecuted = 0;
  let schemaRepairs = 0;
  let circuitTrips = 0;
  let occConflicts = 0;
  let attemptCount = 0;
  let llmFallbackUsed = false;
  let activePatchCode = options.overridePatchCode ?? incident.artifact.brokenCode;
  let verification: VerificationResult | null = null;
  let rootCauseSummary = "";
  let activeEdge: RunTrace["activeEdge"] = null;
  let status: RunTrace["metrics"]["status"] = "running";
  let completedAt: string | undefined;

  const getAgent = (id: AgentRole) => agents.find((a) => a.id === id)!;

  const snapshotTrace = (latestEvent?: TraceEvent): RunTrace => {
    const compaction = memory.getCompactionReport();
    const auditLog = ledger.getAuditLog();
    const auditReport = ledger.verifyAuditChain();
    const elapsedMs = Math.max(1, Math.round(performance.now() - startedAtMs));
    const assertionsTotal = verification?.assertions.length ?? 0;
    const assertionsPassed = verification?.assertions.filter((a) => a.passed).length ?? 0;
    const trace: RunTrace = {
      runId,
      scenarioId: incident.id,
      scenarioTitle: incident.title,
      mode,
      startedAt,
      completedAt,
      activePatchCode,
      brokenCode: incident.artifact.brokenCode,
      patchedCode: incident.artifact.patchedCode,
      rootCauseSummary: rootCauseSummary || incident.rootCauseHint,
      agents: agents.map((a) => ({ ...a, tools: [...a.tools] })),
      events: [...events],
      toolCalls: [...toolCalls],
      circuitBreakers: Array.from(breakers.values()).map((b) => b.snapshot()),
      ledgerEntries: ledger.getAllEntries(),
      checkpoints: ledger.getCheckpoints(),
      auditLog,
      auditReport,
      rollbacks: ledger.getRollbacks(),
      memoryItems: memory.getItems(),
      compactionReport: compaction,
      verification,
      activeFaults: injector.list(),
      activeEdge,
      metrics: {
        elapsedMs,
        status,
        mode,
        faultsInjected,
        faultsAutoHealed,
        retriesExecuted,
        schemaRepairs,
        circuitTrips,
        occConflicts,
        occVersion: ledger.getVersion(),
        rollbacks: ledger.getRollbacks().length,
        tokensBeforeCompaction: compaction.tokensBefore || memory.getTotalRecordedTokens(),
        tokensAfterCompaction: compaction.tokensAfter || memory.getActiveTokens(),
        tokensSaved: compaction.tokensSaved,
        tokensSavedPct: compaction.savingsPct,
        verificationPassed: Boolean(verification?.passed),
        assertionsPassed,
        assertionsTotal,
        auditEntries: auditLog.length,
        auditIntegrityValid: auditReport.valid,
        attemptCount,
        runtimeSource: options.byok?.enabled && options.byok.apiKey.trim() ? "byok" : "worker",
        llmFallbackUsed,
      },
    };
    if (options.onEvent) {
      options.onEvent(trace, latestEvent);
    }
    return trace;
  };

  const emit = (
    kind: TraceEvent["kind"],
    level: TraceEvent["level"],
    message: string,
    extra?: Partial<Omit<TraceEvent, "id" | "seq" | "timestamp" | "elapsedMs" | "kind" | "level" | "message">>
  ): TraceEvent => {
    seq += 1;
    const ev: TraceEvent = {
      id: `ev-${seq}`,
      seq,
      timestamp: new Date().toISOString(),
      elapsedMs: Math.round(performance.now() - startedAtMs),
      kind,
      level,
      message,
      ...extra,
    };
    events.push(ev);
    snapshotTrace(ev);
    return ev;
  };

  const checkAbort = () => {
    if (options.abortSignal?.aborted) {
      status = "aborted";
      completedAt = new Date().toISOString();
      emit("run_failed", "warn", "Run aborted by operator.");
      throw new Error("RUN_ABORTED");
    }
  };

  const setEdge = (
    from: AgentRole,
    to: AgentRole,
    style: NonNullable<RunTrace["activeEdge"]>["style"],
    label: string
  ) => {
    activeEdge = { from, to, style };
    emit("edge_active", style === "fault" ? "error" : style === "rollback" || style === "retry" ? "warn" : "info", label, {
      agent: from,
      targetAgent: to,
    });
  };

  const recordToolCall = (rec: Omit<ToolCallRecord, "id" | "timestamp">) => {
    toolCalls.push({
      ...rec,
      id: `tc-${toolCalls.length + 1}`,
      timestamp: new Date().toISOString(),
    });
  };

  const failRun = (reason: string, agent?: AgentRole) => {
    if (agent) {
      const node = getAgent(agent);
      node.status = "error";
      node.lastMessage = reason;
    }
    status = "failed";
    completedAt = new Date().toISOString();
    activeEdge = null;
    emit("run_failed", "error", reason, { agent });
    return snapshotTrace();
  };

  try {
    emit(
      "run_start",
      "info",
      `Started ${mode === "resilient" ? "AegisMesh Resilient DAG" : "Naive Baseline Sequential"} on ${incident.id} (armed faults: ${(options.enabledFaults ?? []).join(", ") || "none"}).`,
      {
        payload: {
          scenarioId: incident.id,
          mode,
          seed,
          faults: options.enabledFaults ?? [],
        },
      }
    );

    // Seed initial state + pinned causal memory
    ledger.commit("incident_id", incident.id, "system", "Initialize incident envelope");
    ledger.commit("artifact_code", incident.artifact.brokenCode, "system", "Store original broken artifact");
    ledger.commit("status", "TRIAGING", "system", "Begin autonomous triage");
    memory.add("semantic", "system", `Incident: ${incident.id}`, `${incident.title}. SLA: ${incident.slaTarget}. Symptom: ${incident.symptom}`, true);
    memory.add("episodic", "system", "Raw Artifact Dump", incident.artifact.brokenCode + "\n" + " ".repeat(2) + "/* historical deploy metadata: shard=us-east-1, owner=platform-sre, runbook=RB-409, previous_deploys=[d-901, d-902, d-903, d-904, d-905] */", false);
    // Add realistic historical episodic log chatter to trigger genuine context compaction
    memory.add(
      "episodic",
      "system",
      "Recent Alert History (12m)",
      "06:12:04Z WARN collector lag=410ms queue=128; 06:13:19Z WARN upstream jitter p95=890ms; 06:14:44Z ERROR metric divergence threshold exceeded on dashboard panel rev_net_v2; 06:15:10Z INFO pager escalated to on-call SRE automation; 06:15:22Z WARN downstream retry queue climbing across pods edge-a, edge-b, edge-c, edge-d; 06:16:01Z INFO snapshot archived to cold store with checksum pending; 06:16:33Z WARN cardinality spike on label region=AP-SOUTH; 06:17:12Z INFO auto-triage worker claimed lease #88412.",
      false
    );

    // =========================================================================
    // PHASE 1: SupervisorPlanner
    // =========================================================================
    checkAbort();
    const supStart = performance.now();
    const sup = getAgent("SupervisorPlanner");
    sup.status = "running";
    sup.attempts += 1;
    sup.lastMessage = "Building DAG plan & saving baseline checkpoint";
    emit("agent_start", "info", "SupervisorPlanner initializing 5-agent execution graph & OCC checkpoint.", {
      agent: "SupervisorPlanner",
    });

    const cpInit = ledger.checkpoint("pre-remediation-baseline", "SupervisorPlanner");
    emit("checkpoint_saved", "info", `Saved baseline checkpoint ${cpInit.id} (stateHash=${cpInit.stateHash.slice(0, 12)}).`, {
      agent: "SupervisorPlanner",
      payload: { checkpointId: cpInit.id, ledgerVersion: cpInit.ledgerVersion, stateHash: cpInit.stateHash },
    });

    ledger.commit("dag_plan", ["TelemetryRootCauseAgent", "PatchSynthesizerAgent", "SandboxVerifierAgent", "GuardrailChaosAuditor"], "SupervisorPlanner", "Persist DAG execution plan");
    sup.lastLatencyMs = Math.max(1, Math.round(performance.now() - supStart));
    sup.status = "success";
    sup.lastMessage = `Planned 4 specialist stages (checkpoint ${cpInit.id})`;
    emit("agent_done", "success", `SupervisorPlanner committed plan & checkpoint ${cpInit.id}.`, {
      agent: "SupervisorPlanner",
      latencyMs: sup.lastLatencyMs,
    });
    await sleep(pacingMs);

    // =========================================================================
    // PHASE 2: TelemetryRootCauseAgent (with schema repair + timeout/429 check)
    // =========================================================================
    checkAbort();
    setEdge("SupervisorPlanner", "TelemetryRootCauseAgent", "normal", "Dispatch telemetry root-cause analysis");
    const telStart = performance.now();
    const tel = getAgent("TelemetryRootCauseAgent");
    tel.status = "running";
    tel.attempts += 1;
    tel.lastMessage = "Inspecting incident telemetry & schema";
    emit("agent_start", "info", `TelemetryRootCauseAgent probing ${incident.service} via telemetry_inspector.`, {
      agent: "TelemetryRootCauseAgent",
      tool: "telemetry_inspector",
    });

    const telBreaker = breakers.get("telemetry_inspector")!;
    let rawPayload = makeValidTelemetryPayload(incident);

    // Check tool timeout on telemetry inspector
    if (injector.consume("tool_timeout", incident.primaryTool) || injector.consume("tool_timeout")) {
      faultsInjected += 1;
      emit("fault_injected", "warn", `Chaos fault [tool_timeout] triggered on telemetry_inspector!`, {
        agent: "TelemetryRootCauseAgent",
        tool: "telemetry_inspector",
      });
      if (mode === "baseline") {
        recordToolCall({
          tool: "telemetry_inspector",
          agent: "TelemetryRootCauseAgent",
          attempt: 1,
          status: "timeout",
          latencyMs: 320,
          inputSummary: `diagnose(${incident.id})`,
          outputSummary: "Timed out after SLA deadline",
          error: "ToolTimeoutError: deadline exceeded (no retry configured)",
        });
        return failRun("Baseline failed: unhandled tool_timeout on telemetry_inspector.", "TelemetryRootCauseAgent");
      }
      retriesExecuted += 1;
      const tr = telBreaker.recordFailure("tool_timeout");
      if (tr) {
        circuitTrips += 1;
        emit("circuit_transition", "error", `CircuitBreaker[telemetry_inspector] ${tr.from} -> ${tr.to}: ${tr.reason}`, {
          tool: "telemetry_inspector",
        });
      }
      const delay = computeBackoffMs(1, seed, pacingMs > 0 ? 45 : 4, pacingMs > 0 ? 180 : 12);
      recordToolCall({
        tool: "telemetry_inspector",
        agent: "TelemetryRootCauseAgent",
        attempt: 1,
        status: "timeout",
        latencyMs: delay,
        inputSummary: `diagnose(${incident.id})`,
        outputSummary: `Backing off ${delay}ms with seeded jitter`,
        error: "ToolTimeoutError (retrying)",
      });
      tel.status = "retrying";
      emit("agent_retry", "warn", `Retrying telemetry_inspector after ${delay}ms exponential backoff + jitter.`, {
        agent: "TelemetryRootCauseAgent",
        tool: "telemetry_inspector",
        latencyMs: delay,
      });
      await sleep(delay);
      faultsAutoHealed += 1;
      telBreaker.recordSuccess();
    }

    // Check corrupted JSON fault
    if (injector.consume("corrupted_json")) {
      faultsInjected += 1;
      rawPayload = makeCorruptedTelemetryPayload(incident);
      emit("fault_injected", "warn", `Chaos fault [corrupted_json] injected malformed markdown/bare-key/NaN payload.`, {
        agent: "TelemetryRootCauseAgent",
        tool: "telemetry_inspector",
        payload: { rawPreview: rawPayload.slice(0, 180) },
      });
      if (mode === "baseline") {
        try {
          JSON.parse(rawPayload);
        } catch (err) {
          recordToolCall({
            tool: "telemetry_inspector",
            agent: "TelemetryRootCauseAgent",
            attempt: 1,
            status: "error",
            latencyMs: 6,
            inputSummary: `parse_telemetry(${incident.id})`,
            outputSummary: "JSON.parse crashed",
            error: err instanceof Error ? err.message : "Invalid JSON",
          });
          return failRun(
            `Baseline crashed: strict JSON.parse failed on corrupted_json (${err instanceof Error ? err.message : "syntax error"}).`,
            "TelemetryRootCauseAgent"
          );
        }
      }
    }

    const validated = validateAndRepairJson<{
      rootCause: string;
      confidence: number;
      severity: string;
      suspectComponent: string;
      pinnedFacts: string[];
    }>(rawPayload, TELEMETRY_DIAG_SCHEMA);

    if (!validated.ok || !validated.value) {
      return failRun(`Schema validator rejected payload: ${validated.error}`, "TelemetryRootCauseAgent");
    }

    if (validated.repair.repaired) {
      schemaRepairs += 1;
      faultsAutoHealed += 1;
      emit(
        "schema_repair",
        "warn",
        `Schema repair loop healed corrupted JSON in ${validated.repair.attempts} pass(es): ${validated.repair.appliedSteps.join("; ")}.`,
        {
          agent: "TelemetryRootCauseAgent",
          tool: "telemetry_inspector",
          repairDiff: validated.repair,
        }
      );
    }

    recordToolCall({
      tool: "telemetry_inspector",
      agent: "TelemetryRootCauseAgent",
      attempt: tel.attempts,
      status: validated.repair.repaired ? "repaired" : "ok",
      latencyMs: Math.max(2, Math.round(performance.now() - telStart)),
      inputSummary: `diagnose(${incident.service})`,
      outputSummary: `confidence=${validated.value.confidence}, repaired=${validated.repair.repaired}`,
      repairDiff: validated.repair.repaired ? validated.repair : undefined,
    });

    rootCauseSummary = validated.value.rootCause;
    ledger.commit("root_cause", rootCauseSummary, "TelemetryRootCauseAgent", "Pin diagnosed root cause");
    memory.add("semantic", "TelemetryRootCauseAgent", "Pinned Root Cause Anchor", rootCauseSummary, true);
    memory.add(
      "episodic",
      "TelemetryRootCauseAgent",
      "Verbose Telemetry Explain Dump",
      `Query/Config AST trace dump: nodes=[root_scan, join_hash, filter_pred, agg_rollup, emitter] warnings=[fanout_risk, missing_guard, uncompacted_context, schema_drift_detected] metrics={rows_in:18420, rows_out:41908, cpu_ms:412, mem_mb:286, p99_ms:4910, cache_hit:0.31, dropped_frames:12, retries_seen:94}.`,
      false
    );

    // Compact context in resilient mode
    if (mode === "resilient") {
      const compaction = memory.compact(true);
      emit(
        "memory_compaction",
        "info",
        `Compacted memory context: ${compaction.tokensBefore} -> ${compaction.tokensAfter} tokens (saved ${compaction.tokensSaved} / ${compaction.savingsPct}%, retained ${compaction.pinnedRetained} pinned anchors).`,
        { agent: "TelemetryRootCauseAgent", payload: { ...compaction } }
      );
    }

    tel.lastLatencyMs = Math.max(1, Math.round(performance.now() - telStart));
    tel.status = "success";
    tel.lastMessage = validated.repair.repaired ? "Root cause pinned (JSON auto-repaired)" : "Root cause pinned";
    emit("agent_done", "success", `TelemetryRootCauseAgent isolated root cause (${incident.service}).`, {
      agent: "TelemetryRootCauseAgent",
      latencyMs: tel.lastLatencyMs,
    });
    await sleep(pacingMs);

    // =========================================================================
    // PHASE 3 & 4: PatchSynthesizerAgent <-> SandboxVerifierAgent Loop
    // =========================================================================
    const maxAttempts = mode === "resilient" ? 3 : 1;
    let resolved = false;

    for (let attempt = 1; attempt <= maxAttempts; attempt++) {
      checkAbort();
      attemptCount = attempt;

      const prevAgent: AgentRole = attempt === 1 ? "TelemetryRootCauseAgent" : "SandboxVerifierAgent";
      setEdge(
        prevAgent,
        "PatchSynthesizerAgent",
        attempt === 1 ? "normal" : "rollback",
        attempt === 1 ? "Hand off pinned root cause for patch synthesis" : `Re-synthesizing patch after verification failure (attempt ${attempt})`
      );

      const synStart = performance.now();
      const syn = getAgent("PatchSynthesizerAgent");
      syn.status = attempt === 1 ? "running" : "retrying";
      syn.attempts += 1;
      syn.lastMessage = `Synthesizing candidate patch (attempt ${attempt})`;
      emit("agent_start", "info", `PatchSynthesizerAgent generating candidate patch (attempt ${attempt}/${maxAttempts}).`, {
        agent: "PatchSynthesizerAgent",
        tool: "llm_synthesizer",
      });

      // Save pre-mutation checkpoint so bad patch rollback is deterministic & atomic
      const cpPrePatch = ledger.checkpoint(`pre-patch-attempt-${attempt}`, "PatchSynthesizerAgent");
      emit("checkpoint_saved", "info", `Checkpoint ${cpPrePatch.id} captured before candidate commit.`, {
        agent: "PatchSynthesizerAgent",
        payload: { checkpointId: cpPrePatch.id, ledgerVersion: cpPrePatch.ledgerVersion },
      });

      // Choose candidate patch: inject bad_patch_regression on first attempt if armed
      const injectRegression = attempt === 1 && Boolean(injector.consume("bad_patch_regression"));
      let candidateCode: string;
      let synthNote: string;

      if (options.overridePatchCode && attempt === 1 && !injectRegression) {
        candidateCode = options.overridePatchCode;
        synthNote = "Using user-edited live sandbox patch.";
      } else if (injectRegression) {
        faultsInjected += 1;
        candidateCode = incident.artifact.regressionCode;
        synthNote = "Injected regression candidate patch (fails safety assertions).";
        emit("fault_injected", "warn", `Chaos fault [bad_patch_regression] injected flawed patch on attempt #${attempt}.`, {
          agent: "PatchSynthesizerAgent",
        });
      } else if (options.byok?.enabled && options.byok.apiKey.trim()) {
        const llmRes = await callByokPatchSynthesizer(
          incident,
          options.byok,
          breakers.get("llm_synthesizer")!
        );
        candidateCode = llmRes.patchCode ?? incident.artifact.patchedCode;
        synthNote = llmRes.note;
        if (llmRes.usedFallback) llmFallbackUsed = true;
      } else {
        candidateCode = incident.artifact.patchedCode;
        synthNote = "Deterministic symbolic repair synthesized canonical patch.";
      }

      activePatchCode = candidateCode;
      recordToolCall({
        tool: "llm_synthesizer",
        agent: "PatchSynthesizerAgent",
        attempt,
        status: llmFallbackUsed ? "error" : "ok",
        latencyMs: Math.max(2, Math.round(performance.now() - synStart)),
        inputSummary: `synthesize(${incident.id}, attempt=${attempt})`,
        outputSummary: synthNote,
      });

      // Test OCC Version Conflict handling on ledger commit
      const expectedKeyVersion = ledger.getEntry("artifact_code")?.version ?? 0;
      const shouldInjectOcc = attempt === 1 && Boolean(injector.consume("state_version_conflict"));
      if (shouldInjectOcc) {
        faultsInjected += 1;
        ledger.simulateConcurrentWrite("artifact_code", "parallel deploy bot bumped artifact");
        emit("fault_injected", "warn", `Chaos fault [state_version_conflict] bumped artifact_code to v${ledger.getEntry("artifact_code")?.version}.`, {
          agent: "PatchSynthesizerAgent",
        });
      }

      try {
        ledger.commit("artifact_code", candidateCode, "PatchSynthesizerAgent", `Commit candidate patch attempt ${attempt}`, {
          expectedKeyVersion,
        });
        emit("state_commit", "info", `OCC commit accepted for artifact_code v${ledger.getEntry("artifact_code")?.version}.`, {
          agent: "PatchSynthesizerAgent",
        });
      } catch (err) {
        if (err instanceof VersionConflictError) {
          occConflicts += 1;
          emit("state_conflict", "warn", `${err.message}`, {
            agent: "PatchSynthesizerAgent",
            payload: { key: err.key, expected: err.expectedVersion, actual: err.actualVersion },
          });
          if (mode === "baseline") {
            return failRun(`Baseline aborted: unhandled ${err.message}`, "PatchSynthesizerAgent");
          }
          // Rebase & retry CAS with refreshed version
          const latestVersion = ledger.getEntry("artifact_code")?.version ?? 0;
          retriesExecuted += 1;
          faultsAutoHealed += 1;
          ledger.commit("artifact_code", candidateCode, "PatchSynthesizerAgent", `Rebased OCC retry attempt ${attempt}`, {
            expectedKeyVersion: latestVersion,
          });
          emit("state_commit", "success", `Rebased OCC commit succeeded at key v${latestVersion + 1} (conflict auto-healed).`, {
            agent: "PatchSynthesizerAgent",
          });
        } else {
          throw err;
        }
      }

      syn.lastLatencyMs = Math.max(1, Math.round(performance.now() - synStart));
      syn.status = "success";
      syn.lastMessage = injectRegression ? "Candidate committed (flawed regression)" : `Candidate v${ledger.getEntry("artifact_code")?.version} committed`;
      emit("agent_done", "success", `PatchSynthesizerAgent committed candidate (${synthNote}).`, {
        agent: "PatchSynthesizerAgent",
        latencyMs: syn.lastLatencyMs,
      });
      await sleep(pacingMs);

      // =======================================================================
      // PHASE 4: SandboxVerifierAgent with Circuit Breaker + 429 Handling
      // =======================================================================
      checkAbort();
      setEdge("PatchSynthesizerAgent", "SandboxVerifierAgent", "normal", `Run real ${incident.primaryTool} verification`);
      const verStart = performance.now();
      const ver = getAgent("SandboxVerifierAgent");
      ver.status = "running";
      ver.attempts += 1;
      ver.lastMessage = `Executing ${incident.primaryTool}`;
      emit("agent_start", "info", `SandboxVerifierAgent executing real verifier ${incident.primaryTool}.`, {
        agent: "SandboxVerifierAgent",
        tool: incident.primaryTool,
      });

      const primaryBreaker = breakers.get(incident.primaryTool)!;
      let toolCallCompleted = false;
      let toolAttempt = 0;

      while (!toolCallCompleted && toolAttempt < 4) {
        toolAttempt += 1;
        rateLimiter.tryConsume(1);

        const gate = mode === "resilient" ? primaryBreaker.allowRequest() : { allowed: true, transitionedToHalfOpen: false };
        if (gate.transitionedToHalfOpen) {
          emit(
            "circuit_transition",
            "warn",
            `CircuitBreaker[${incident.primaryTool}] OPEN -> HALF_OPEN (probing recovery after cooldown).`,
            { tool: incident.primaryTool }
          );
        }

        if (!gate.allowed) {
          const waitMs = Math.max(15, primaryBreaker.recoveryCooldownMs + (pacingMs > 0 ? 40 : 6));
          recordToolCall({
            tool: incident.primaryTool,
            agent: "SandboxVerifierAgent",
            attempt: toolAttempt,
            status: "circuit_open",
            latencyMs: 1,
            inputSummary: `verify(${incident.id})`,
            outputSummary: `Fail-fast shed; cooling ${waitMs}ms`,
          });
          emit("agent_retry", "warn", `CircuitBreaker[${incident.primaryTool}] OPEN — shedding traffic and waiting ${waitMs}ms cooldown.`, {
            agent: "SandboxVerifierAgent",
            tool: incident.primaryTool,
          });
          await sleep(waitMs);
          continue;
        }

        // Check rate_limit_429 fault
        const rlFault = injector.consume("rate_limit_429", incident.primaryTool) ?? injector.consume("rate_limit_429");
        if (rlFault) {
          faultsInjected += 1;
          emit("fault_injected", "error", `Chaos fault [rate_limit_429] hit ${incident.primaryTool} (attempt ${toolAttempt}).`, {
            agent: "SandboxVerifierAgent",
            tool: incident.primaryTool,
          });
          if (mode === "baseline") {
            recordToolCall({
              tool: incident.primaryTool,
              agent: "SandboxVerifierAgent",
              attempt: toolAttempt,
              status: "rate_limited",
              latencyMs: 4,
              inputSummary: `verify(${incident.id})`,
              outputSummary: "HTTP 429 unhandled",
              error: "RateLimitError: 429 Too Many Requests (no backoff/circuit breaker)",
            });
            return failRun(`Baseline failed: HTTP 429 rate limit on ${incident.primaryTool}.`, "SandboxVerifierAgent");
          }

          const tr = primaryBreaker.recordFailure("HTTP 429 Too Many Requests");
          if (tr) {
            circuitTrips += 1;
            emit("circuit_transition", "error", `CircuitBreaker[${incident.primaryTool}] ${tr.from} -> ${tr.to}: ${tr.reason}`, {
              tool: incident.primaryTool,
            });
          }
          retriesExecuted += 1;
          const backoff = computeBackoffMs(toolAttempt, seed + attempt * 13, pacingMs > 0 ? 45 : 4, pacingMs > 0 ? 180 : 12);
          recordToolCall({
            tool: incident.primaryTool,
            agent: "SandboxVerifierAgent",
            attempt: toolAttempt,
            status: "rate_limited",
            latencyMs: backoff,
            inputSummary: `verify(${incident.id})`,
            outputSummary: `Retrying with ${backoff}ms backoff`,
            error: new ToolError("HTTP 429 Too Many Requests", "rate_limit_429").message,
          });
          ver.status = "retrying";
          await sleep(backoff);
          continue;
        }

        // Real sandboxed execution!
        verification = runScenarioVerification(incident, candidateCode);
        const recovered = primaryBreaker.recordSuccess();
        if (recovered) {
          faultsAutoHealed += 1;
          emit("circuit_transition", "success", `CircuitBreaker[${incident.primaryTool}] ${recovered.from} -> ${recovered.to}: ${recovered.reason}`, {
            tool: incident.primaryTool,
          });
        } else if (primaryBreaker.snapshot().totalFailures > 0 && toolAttempt > 1) {
          faultsAutoHealed += 1;
        }

        recordToolCall({
          tool: incident.primaryTool,
          agent: "SandboxVerifierAgent",
          attempt: toolAttempt,
          status: verification.passed ? "ok" : "error",
          latencyMs: Math.max(1, verification.durationMs),
          inputSummary: `verify(${incident.id}, ${incident.artifact.filename})`,
          outputSummary: verification.summary,
          error: verification.passed ? undefined : "Assertion failure detected",
        });
        toolCallCompleted = true;
      }

      if (!verification) {
        return failRun(`SandboxVerifierAgent exhausted retries on ${incident.primaryTool}.`, "SandboxVerifierAgent");
      }

      emit(
        "verify_result",
        verification.passed ? "success" : "error",
        `${verification.passed ? "PASS" : "FAIL"} (${verification.assertions.filter((a) => a.passed).length}/${verification.assertions.length} assertions): ${verification.summary}`,
        {
          agent: "SandboxVerifierAgent",
          tool: incident.primaryTool,
          latencyMs: verification.durationMs,
          payload: {
            passed: verification.passed,
            assertions: verification.assertions,
            brokenMetrics: verification.brokenMetrics,
            candidateMetrics: verification.candidateMetrics,
          },
        }
      );

      ver.lastLatencyMs = Math.max(1, Math.round(performance.now() - verStart));

      if (verification.passed) {
        ver.status = "success";
        ver.lastMessage = `${verification.assertions.length}/${verification.assertions.length} assertions passed`;
        ledger.commit("status", "VERIFIED", "SandboxVerifierAgent", "All sandbox assertions passed");
        emit("agent_done", "success", `SandboxVerifierAgent approved patch on attempt #${attempt}.`, {
          agent: "SandboxVerifierAgent",
          latencyMs: ver.lastLatencyMs,
        });
        resolved = true;
        break;
      }

      // Failed verification!
      if (mode === "baseline") {
        ver.status = "error";
        ver.lastMessage = "Verification failed (no rollback)";
        return failRun(`Baseline failed: sandbox assertions failed with no rollback loop (${verification.summary}).`, "SandboxVerifierAgent");
      }

      // Autonomous checkpoint rollback & retry
      ver.status = "rolled_back";
      ver.lastMessage = "Regression caught — rolling back state";
      const rb = ledger.rollbackTo(
        cpPrePatch.id,
        "SandboxVerifierAgent",
        `Sandbox assertions failed on attempt #${attempt}`
      );
      retriesExecuted += 1;
      faultsAutoHealed += 1;
      memory.add(
        "semantic",
        "SandboxVerifierAgent",
        `Regression Guardrail (Attempt ${attempt})`,
        `Rejected bad patch: ${verification.summary}`,
        true
      );
      emit(
        "rollback",
        "warn",
        `Rolled back ledger v${rb.fromVersion} -> v${rb.toVersion} via ${rb.checkpointId} (${rb.restoredKeys.join(", ") || "artifact_code"} reverted).`,
        {
          agent: "SandboxVerifierAgent",
          targetAgent: "PatchSynthesizerAgent",
          payload: { ...rb },
        }
      );
      setEdge("SandboxVerifierAgent", "PatchSynthesizerAgent", "rollback", "Rollback & trigger patch re-synthesis");
      await sleep(pacingMs);
    }

    if (!resolved) {
      return failRun("Exhausted maximum autonomous remediation attempts.", "SandboxVerifierAgent");
    }

    // =========================================================================
    // PHASE 5: GuardrailChaosAuditor (SHA-256 Chain & Breaker Audit)
    // =========================================================================
    checkAbort();
    setEdge("SandboxVerifierAgent", "GuardrailChaosAuditor", "normal", "Submit trace for SHA-256 integrity audit");
    const audStart = performance.now();
    const aud = getAgent("GuardrailChaosAuditor");
    aud.status = "running";
    aud.attempts += 1;
    aud.lastMessage = "Verifying SHA-256 audit hash chain & circuit breakers";
    emit("agent_start", "info", "GuardrailChaosAuditor auditing SHA-256 ledger chain & resilience posture.", {
      agent: "GuardrailChaosAuditor",
    });

    const auditCheck = ledger.verifyAuditChain();
    ledger.commit("audit_verified", auditCheck.valid, "GuardrailChaosAuditor", `Verified ${auditCheck.checkedEntries} hash-chained entries`);
    ledger.commit("status", "RESOLVED", "GuardrailChaosAuditor", "Incident resolved and certified");

    aud.lastLatencyMs = Math.max(1, Math.round(performance.now() - audStart));
    aud.status = auditCheck.valid ? "success" : "error";
    aud.lastMessage = auditCheck.valid
      ? `SHA-256 chain valid (${ledger.getAuditLog().length} entries)`
      : `Chain broken at #${auditCheck.brokenAtIndex}`;
    emit("agent_done", auditCheck.valid ? "success" : "error", `GuardrailChaosAuditor verified ${auditCheck.checkedEntries} SHA-256 chain links (valid=${auditCheck.valid}).`, {
      agent: "GuardrailChaosAuditor",
      latencyMs: aud.lastLatencyMs,
    });

    await sleep(Math.min(80, pacingMs));
    status = "resolved";
    completedAt = new Date().toISOString();
    activeEdge = null;
    emit(
      "run_complete",
      "success",
      `Incident ${incident.id} RESOLVED in ${Math.round(performance.now() - startedAtMs)}ms — auto-healed=${faultsAutoHealed}/${faultsInjected}, rollbacks=${ledger.getRollbacks().length}, schemaRepairs=${schemaRepairs}, tokensSaved=${memory.getCompactionReport().savingsPct}%.`
    );

    return snapshotTrace();
  } catch (err) {
    if (err instanceof Error && err.message === "RUN_ABORTED") {
      return snapshotTrace();
    }
    return failRun(err instanceof Error ? err.message : "Unexpected runtime error");
  }
}
