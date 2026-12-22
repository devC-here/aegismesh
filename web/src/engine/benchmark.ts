import { executeAegisRun } from "./orchestrator";
import { SCENARIOS } from "./scenarios";
import type { BenchmarkReport, BenchmarkScenarioRow, FaultType, ScenarioId } from "./types";

export const DEFAULT_BENCHMARK_FAULTS: FaultType[] = [
  "rate_limit_429",
  "corrupted_json",
  "state_version_conflict",
  "bad_patch_regression",
];

export async function runComparisonBenchmark(options?: {
  seed?: number;
  faults?: FaultType[];
  onProgress?: (completed: number, total: number, scenarioId: ScenarioId) => void;
}): Promise<BenchmarkReport> {
  const seed = options?.seed ?? 20261231;
  const faultProfile = options?.faults ?? DEFAULT_BENCHMARK_FAULTS;
  const rows: BenchmarkScenarioRow[] = [];

  for (let i = 0; i < SCENARIOS.length; i++) {
    const scenario = SCENARIOS[i];
    // Rotate secondary chaos fault mix deterministically per scenario while keeping full stress
    const scenarioFaults: FaultType[] =
      i % 2 === 0
        ? faultProfile
        : ["tool_timeout", "rate_limit_429", "corrupted_json", "bad_patch_regression"];

    const baselineTrace = await executeAegisRun({
      scenarioId: scenario.id,
      mode: "baseline",
      enabledFaults: scenarioFaults,
      seed: seed + i * 101,
      pacingMs: 0,
    });

    const resilientTrace = await executeAegisRun({
      scenarioId: scenario.id,
      mode: "resilient",
      enabledFaults: scenarioFaults,
      seed: seed + i * 101,
      pacingMs: 0,
    });

    const lastFail = [...baselineTrace.events].reverse().find((e) => e.kind === "run_failed");

    rows.push({
      scenarioId: scenario.id,
      title: scenario.shortTitle,
      faults: scenarioFaults,
      baseline: {
        resolved: baselineTrace.metrics.status === "resolved",
        elapsedMs: baselineTrace.metrics.elapsedMs,
        faultsEncountered: baselineTrace.metrics.faultsInjected,
        autoHealed: baselineTrace.metrics.faultsAutoHealed,
        rollbacks: baselineTrace.metrics.rollbacks,
        schemaRepairs: baselineTrace.metrics.schemaRepairs,
        tokensSavedPct: baselineTrace.metrics.tokensSavedPct,
        failureReason: lastFail?.message,
      },
      resilient: {
        resolved: resilientTrace.metrics.status === "resolved",
        elapsedMs: resilientTrace.metrics.elapsedMs,
        faultsEncountered: resilientTrace.metrics.faultsInjected,
        autoHealed: resilientTrace.metrics.faultsAutoHealed,
        rollbacks: resilientTrace.metrics.rollbacks,
        schemaRepairs: resilientTrace.metrics.schemaRepairs,
        tokensSavedPct: resilientTrace.metrics.tokensSavedPct,
        circuitTrips: resilientTrace.metrics.circuitTrips,
        auditValid: resilientTrace.metrics.auditIntegrityValid,
      },
    });

    options?.onProgress?.(i + 1, SCENARIOS.length, scenario.id);
  }

  const total = rows.length || 1;
  const baselineWins = rows.filter((r) => r.baseline.resolved).length;
  const resilientWins = rows.filter((r) => r.resilient.resolved).length;

  return {
    executedAt: new Date().toISOString(),
    seed,
    faultProfile,
    rows,
    summary: {
      baselineSuccessRate: Number(((baselineWins / total) * 100).toFixed(1)),
      resilientSuccessRate: Number(((resilientWins / total) * 100).toFixed(1)),
      baselineAvgLatencyMs: Number((rows.reduce((s, r) => s + r.baseline.elapsedMs, 0) / total).toFixed(1)),
      resilientAvgLatencyMs: Number((rows.reduce((s, r) => s + r.resilient.elapsedMs, 0) / total).toFixed(1)),
      totalFaultsHealed: rows.reduce((s, r) => s + r.resilient.autoHealed, 0),
      totalRollbacks: rows.reduce((s, r) => s + r.resilient.rollbacks, 0),
      totalSchemaRepairs: rows.reduce((s, r) => s + r.resilient.schemaRepairs, 0),
      totalCircuitTrips: rows.reduce((s, r) => s + r.resilient.circuitTrips, 0),
      avgTokensSavedPct: Number((rows.reduce((s, r) => s + r.resilient.tokensSavedPct, 0) / total).toFixed(1)),
    },
  };
}
