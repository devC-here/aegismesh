import { describe, expect, it } from "vitest";
import { runComparisonBenchmark } from "../benchmark";
import {
  runScenarioVerification,
  verifyEtlTransform,
  verifyInventoryOcc,
  verifyPaginationCursor,
  verifyRetryStormConfig,
  verifySqlFanout,
} from "../executor";
import { sha256Hex } from "../hash";
import { DualMemoryStore } from "../memory";
import { executeAegisRun } from "../orchestrator";
import {
  CircuitBreaker,
  computeBackoffMs,
  TokenBucketRateLimiter,
  validateAndRepairJson,
} from "../resilience";
import { buildIncident, DEFAULT_CUSTOM_SQL, SCENARIOS } from "../scenarios";
import { StateLedger, VersionConflictError } from "../stateLedger";

describe("SHA-256 deterministic hash primitive", () => {
  it("matches official FIPS 180-4 test vectors", () => {
    expect(sha256Hex("")).toBe(
      "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    );
    expect(sha256Hex("abc")).toBe(
      "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    );
  });

  it("matches native WebCrypto SHA-256 digest bit-for-bit", async () => {
    const sample = "AegisMesh tamper-evident audit chain entry #42";
    const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(sample));
    const nativeHex = Array.from(new Uint8Array(buf))
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("");
    expect(sha256Hex(sample)).toBe(nativeHex);
  });
});

describe("StateLedger OCC + Checkpoint Rollback + SHA-256 Chain", () => {
  it("enforces optimistic concurrency version checks and records conflict audit entry", () => {
    const ledger = new StateLedger();
    ledger.commit("artifact_code", "v1-code", "SupervisorPlanner", "init");
    ledger.simulateConcurrentWrite("artifact_code", "external deploy");

    expect(() =>
      ledger.commit("artifact_code", "stale-write", "PatchSynthesizerAgent", "overwrite", {
        expectedKeyVersion: 1,
      })
    ).toThrowError(VersionConflictError);

    const log = ledger.getAuditLog();
    expect(log.some((e) => e.action === "CONFLICT")).toBe(true);
    expect(ledger.verifyAuditChain().valid).toBe(true);
  });

  it("rolls back mutated keys atomically and records diff", () => {
    const ledger = new StateLedger();
    ledger.commit("artifact_code", "SELECT good", "SupervisorPlanner", "baseline");
    const cp = ledger.checkpoint("safe-cp", "SupervisorPlanner");
    ledger.commit("artifact_code", "SELECT broken_regression", "PatchSynthesizerAgent", "candidate");

    const rb = ledger.rollbackTo(cp.id, "SandboxVerifierAgent", "assertion failed");
    expect(rb.restoredKeys).toContain("artifact_code");
    expect(ledger.getEntry("artifact_code")?.value).toBe("SELECT good");
    expect(ledger.verifyAuditChain().valid).toBe(true);
  });

  it("detects single-byte payload tampering anywhere in the audit chain", () => {
    const ledger = new StateLedger();
    ledger.commit("a", 1, "system", "init");
    ledger.commit("b", 2, "SupervisorPlanner", "plan");
    ledger.commit("c", 3, "GuardrailChaosAuditor", "done");

    const clean = ledger.verifyAuditChain();
    expect(clean.valid).toBe(true);

    const tampered = ledger.getAuditLog();
    tampered[1] = { ...tampered[1], detail: "forged detail" };
    const bad = ledger.verifyAuditChain(tampered);
    expect(bad.valid).toBe(false);
    expect(bad.brokenAtIndex).toBe(1);
  });
});

describe("DualMemoryStore Context Compaction", () => {
  it("evicts unpinned episodic payloads while preserving all pinned root-cause anchors", () => {
    const mem = new DualMemoryStore(120);
    mem.add("semantic", "TelemetryRootCauseAgent", "Root Cause Anchor", "Join fan-out multiplies rows 3x.", true);
    mem.add("episodic", "system", "Log Dump 1", "token ".repeat(60), false);
    mem.add("episodic", "system", "Log Dump 2", "warning ".repeat(60), false);

    const before = mem.getActiveTokens();
    const report = mem.compact(false);
    expect(report.compacted).toBe(true);
    expect(report.tokensAfter).toBeLessThan(before);
    expect(report.savingsPct).toBeGreaterThan(25);
    expect(mem.getItems().find((i) => i.title === "Root Cause Anchor")?.evicted).toBe(false);
  });
});

describe("Resilience primitives: CircuitBreaker, RateLimiter, Backoff & Schema Repair", () => {
  it("transitions CLOSED -> OPEN -> HALF_OPEN -> CLOSED cleanly", async () => {
    const cb = new CircuitBreaker("sql_sandbox", {
      failureThreshold: 2,
      recoveryCooldownMs: 15,
      halfOpenThreshold: 1,
    });
    expect(cb.snapshot().state).toBe("CLOSED");
    cb.recordFailure("429 #1", 100);
    expect(cb.snapshot().state).toBe("CLOSED");
    cb.recordFailure("429 #2", 105);
    expect(cb.snapshot().state).toBe("OPEN");

    expect(cb.allowRequest(110).allowed).toBe(false);
    expect(cb.snapshot().totalRejected).toBe(1);

    const probe = cb.allowRequest(125);
    expect(probe.allowed).toBe(true);
    expect(probe.transitionedToHalfOpen).toBe(true);
    expect(cb.snapshot().state).toBe("HALF_OPEN");

    cb.recordSuccess();
    expect(cb.snapshot().state).toBe("CLOSED");
    expect(cb.snapshot().transitions.map((t) => t.to)).toEqual(["OPEN", "HALF_OPEN", "CLOSED"]);
  });

  it("enforces token bucket limits and deterministic seeded exponential backoff", () => {
    const rl = new TokenBucketRateLimiter(2, 0);
    expect(rl.tryConsume(1, 0)).toBe(true);
    expect(rl.tryConsume(1, 0)).toBe(true);
    expect(rl.tryConsume(1, 0)).toBe(false);

    const b1 = computeBackoffMs(1, 42);
    const b2 = computeBackoffMs(2, 42);
    expect(computeBackoffMs(1, 42)).toBe(b1); // deterministic
    expect(b2).toBeGreaterThanOrEqual(b1);
  });

  it("repairs malformed fenced JSON with bare keys, single quotes, NaN, trailing commas, and coerced types", () => {
    const dirty = "```json\n{ rootCause: 'fanout', confidence: \"0.93\", extra: NaN, }\n```";
    const res = validateAndRepairJson<{ rootCause: string; confidence: number; severity: string }>(dirty, {
      rootCause: { type: "string", required: true },
      confidence: { type: "number", defaultValue: 0.5 },
      severity: { type: "string", defaultValue: "P1" },
    });
    expect(res.ok).toBe(true);
    expect(res.repair.repaired).toBe(true);
    expect(res.value?.rootCause).toBe("fanout");
    expect(res.value?.confidence).toBe(0.93);
    expect(res.value?.severity).toBe("P1");
    expect(res.repair.appliedSteps.length).toBeGreaterThanOrEqual(3);
  });
});

describe("Real In-Browser Sandbox Verifiers (All 5 Scenarios + Custom)", () => {
  it("sql-fanout-revenue: detects Cartesian inflation & INNER JOIN drops, verifies CTE fix", () => {
    const sc = SCENARIOS[0];
    const brokenRes = verifySqlFanout(sc.artifact.brokenCode, sc.artifact.brokenCode, sc.id);
    expect(brokenRes.passed).toBe(false);
    expect(brokenRes.candidateMetrics.joinedRows).toBeGreaterThan(5);

    const regRes = verifySqlFanout(sc.artifact.brokenCode, sc.artifact.regressionCode, sc.id);
    expect(regRes.passed).toBe(false);
    expect(regRes.candidateMetrics.ordersReturned).toBe(3);

    const okRes = verifySqlFanout(sc.artifact.brokenCode, sc.artifact.patchedCode, sc.id);
    expect(okRes.passed).toBe(true);
    expect(okRes.candidateMetrics.net).toBe(268);
  });

  it("etl-nan-drift: catches NaN/negative qty/missing currency and validates sanitized batch", () => {
    const sc = SCENARIOS[1];
    expect(verifyEtlTransform(sc.artifact.brokenCode, sc.artifact.brokenCode).passed).toBe(false);
    const ok = verifyEtlTransform(sc.artifact.brokenCode, sc.artifact.patchedCode);
    expect(ok.passed).toBe(true);
    expect(ok.candidateMetrics.nanCount).toBe(0);
    expect(ok.candidateMetrics.sum).toBe(565.5);
  });

  it("retry-storm-config: models load amplification drop & SLA compliance", () => {
    const sc = SCENARIOS[2];
    const bad = verifyRetryStormConfig(sc.artifact.brokenCode, sc.artifact.brokenCode, sc.id);
    expect(bad.passed).toBe(false);
    expect(Number(bad.brokenMetrics.peakRps)).toBeGreaterThan(Number(verifyRetryStormConfig(sc.artifact.brokenCode, sc.artifact.patchedCode, sc.id).candidateMetrics.peakRps));

    const ok = verifyRetryStormConfig(sc.artifact.brokenCode, sc.artifact.patchedCode, sc.id);
    expect(ok.passed).toBe(true);
  });

  it("inventory-occ-race: exposes negative stock/lost writes vs atomic CAS conservation", () => {
    const sc = SCENARIOS[3];
    const bad = verifyInventoryOcc(sc.artifact.brokenCode, sc.artifact.brokenCode);
    expect(bad.passed).toBe(false);
    expect(Number(bad.candidateMetrics.lostUpdates)).toBeGreaterThan(0);

    const ok = verifyInventoryOcc(sc.artifact.brokenCode, sc.artifact.patchedCode);
    expect(ok.passed).toBe(true);
    expect(ok.candidateMetrics.lostUpdates).toBe(0);
    expect(Number(ok.candidateMetrics.finalStock)).toBeGreaterThanOrEqual(0);
  });

  it("pagination-cursor-bug: detects dropped duplicate timestamps vs composite (ts, id) cursor", () => {
    const sc = SCENARIOS[4];
    const bad = verifyPaginationCursor(sc.artifact.brokenCode, sc.artifact.brokenCode);
    expect(bad.passed).toBe(false);
    expect(Number(bad.candidateMetrics.dropped)).toBe(2);

    const ok = verifyPaginationCursor(sc.artifact.brokenCode, sc.artifact.patchedCode);
    expect(ok.passed).toBe(true);
    expect(ok.candidateMetrics.captured).toBe(10);
    expect(ok.candidateMetrics.dropped).toBe(0);
  });

  it("supports custom SQL incident execution end-to-end", () => {
    const inc = buildIncident("custom-incident", {
      mode: "sql",
      title: "Custom SQL check",
      code: DEFAULT_CUSTOM_SQL,
    });
    expect(runScenarioVerification(inc, inc.artifact.brokenCode).passed).toBe(false);
    expect(runScenarioVerification(inc, inc.artifact.patchedCode).passed).toBe(true);
  });
});

describe("End-to-End 5-Agent DAG Orchestrator & Chaos Recovery", () => {
  for (const scenario of SCENARIOS) {
    it(`resolves ${scenario.id} cleanly in resilient mode`, async () => {
      const trace = await executeAegisRun({
        scenarioId: scenario.id,
        mode: "resilient",
        pacingMs: 0,
      });
      expect(trace.metrics.status).toBe("resolved");
      expect(trace.metrics.verificationPassed).toBe(true);
      expect(trace.metrics.auditIntegrityValid).toBe(true);
      expect(trace.metrics.tokensSavedPct).toBeGreaterThan(0);
    });
  }

  it("auto-heals combined rate_limit_429 + corrupted_json + state_version_conflict + bad_patch_regression", async () => {
    const trace = await executeAegisRun({
      scenarioId: "sql-fanout-revenue",
      mode: "resilient",
      enabledFaults: [
        "rate_limit_429",
        "corrupted_json",
        "state_version_conflict",
        "bad_patch_regression",
      ],
      pacingMs: 0,
    });
    expect(trace.metrics.status).toBe("resolved");
    expect(trace.metrics.faultsInjected).toBeGreaterThanOrEqual(4);
    expect(trace.metrics.faultsAutoHealed).toBeGreaterThanOrEqual(4);
    expect(trace.metrics.schemaRepairs).toBe(1);
    expect(trace.metrics.occConflicts).toBe(1);
    expect(trace.metrics.rollbacks).toBe(1);
    expect(trace.metrics.auditIntegrityValid).toBe(true);
    expect(trace.metrics.circuitTrips).toBeGreaterThanOrEqual(1);
  });

  it("shows honest baseline failure vs 100% AegisMesh recovery in full 5-scenario benchmark", async () => {
    const report = await runComparisonBenchmark({ seed: 12345 });
    expect(report.rows.length).toBe(5);
    expect(report.summary.resilientSuccessRate).toBe(100);
    expect(report.summary.baselineSuccessRate).toBeLessThan(report.summary.resilientSuccessRate);
    expect(report.summary.totalFaultsHealed).toBeGreaterThan(0);
    expect(report.summary.totalRollbacks).toBeGreaterThan(0);
    expect(report.summary.totalSchemaRepairs).toBeGreaterThan(0);
  });
});
