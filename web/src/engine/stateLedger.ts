import { sha256Hex, stableStringify } from "./hash";
import type {
  AgentRole,
  AuditLogEntry,
  Checkpoint,
  LedgerVerificationReport,
  RollbackRecord,
  StateEntry,
} from "./types";

export class VersionConflictError extends Error {
  readonly key: string;
  readonly expectedVersion: number;
  readonly actualVersion: number;

  constructor(key: string, expectedVersion: number, actualVersion: number) {
    super(
      `OCC version conflict on "${key}": expected v${expectedVersion}, actual v${actualVersion}`
    );
    this.name = "VersionConflictError";
    this.key = key;
    this.expectedVersion = expectedVersion;
    this.actualVersion = actualVersion;
  }
}

const GENESIS_HASH = "0".repeat(64);

function deepClone<T>(value: T): T {
  return JSON.parse(stableStringify(value)) as T;
}

function summarizeVal(val: unknown): string {
  if (val === undefined) return "<absent>";
  const raw = stableStringify(val);
  return raw.length > 96 ? `${raw.slice(0, 93)}...` : raw;
}

export class StateLedger {
  private entries = new Map<string, StateEntry>();
  private checkpoints: Checkpoint[] = [];
  private auditLog: AuditLogEntry[] = [];
  private rollbacks: RollbackRecord[] = [];
  private globalVersion = 0;

  getVersion(): number {
    return this.globalVersion;
  }

  getEntry(key: string): StateEntry | undefined {
    const entry = this.entries.get(key);
    return entry ? deepClone(entry) : undefined;
  }

  getAllEntries(): StateEntry[] {
    return Array.from(this.entries.values())
      .sort((a, b) => a.key.localeCompare(b.key))
      .map((e) => deepClone(e));
  }

  getCheckpoints(): Checkpoint[] {
    return this.checkpoints.map((cp) => deepClone(cp));
  }

  getAuditLog(): AuditLogEntry[] {
    return this.auditLog.map((row) => ({ ...row }));
  }

  getRollbacks(): RollbackRecord[] {
    return this.rollbacks.map((r) => ({
      ...r,
      restoredKeys: [...r.restoredKeys],
      diff: r.diff.map((d) => ({ ...d })),
    }));
  }

  private computeEntryPayloadHash(entry: Omit<AuditLogEntry, "hash">): string {
    return sha256Hex(
      stableStringify({
        index: entry.index,
        timestamp: entry.timestamp,
        actor: entry.actor,
        action: entry.action,
        key: entry.key ?? null,
        versionBefore: entry.versionBefore,
        versionAfter: entry.versionAfter,
        detail: entry.detail,
        prevHash: entry.prevHash,
      })
    );
  }

  private appendAudit(
    actor: AgentRole | "system",
    action: AuditLogEntry["action"],
    versionBefore: number,
    versionAfter: number,
    detail: string,
    key?: string
  ): AuditLogEntry {
    const prevHash =
      this.auditLog.length > 0 ? this.auditLog[this.auditLog.length - 1].hash : GENESIS_HASH;
    const base: Omit<AuditLogEntry, "hash"> = {
      index: this.auditLog.length,
      timestamp: new Date().toISOString(),
      actor,
      action,
      key,
      versionBefore,
      versionAfter,
      detail,
      prevHash,
    };
    const record: AuditLogEntry = {
      ...base,
      hash: this.computeEntryPayloadHash(base),
    };
    this.auditLog.push(record);
    return record;
  }

  private computeStateHash(): string {
    const sorted = this.getAllEntries();
    return sha256Hex(stableStringify(sorted));
  }

  /**
   * Optimistic Concurrency Control write.
   * Passing `expectedVersion` enforces atomic compare-and-swap against the current global
   * or key version (using key-level version check when key exists, else 0).
   */
  commit(
    key: string,
    value: unknown,
    actor: AgentRole | "system",
    reason: string,
    options?: { expectedKeyVersion?: number; expectedGlobalVersion?: number }
  ): StateEntry {
    const existing = this.entries.get(key);
    const currentKeyVersion = existing?.version ?? 0;

    if (
      options?.expectedKeyVersion !== undefined &&
      options.expectedKeyVersion !== currentKeyVersion
    ) {
      this.appendAudit(
        actor,
        "CONFLICT",
        this.globalVersion,
        this.globalVersion,
        `Rejected write to ${key}: expected key v${options.expectedKeyVersion}, found v${currentKeyVersion}`,
        key
      );
      throw new VersionConflictError(key, options.expectedKeyVersion, currentKeyVersion);
    }

    if (
      options?.expectedGlobalVersion !== undefined &&
      options.expectedGlobalVersion !== this.globalVersion
    ) {
      this.appendAudit(
        actor,
        "CONFLICT",
        this.globalVersion,
        this.globalVersion,
        `Rejected write to ${key}: expected ledger v${options.expectedGlobalVersion}, found v${this.globalVersion}`,
        key
      );
      throw new VersionConflictError(key, options.expectedGlobalVersion, this.globalVersion);
    }

    const versionBefore = this.globalVersion;
    this.globalVersion += 1;
    const entry: StateEntry = {
      key,
      value: deepClone(value),
      version: currentKeyVersion + 1,
      updatedBy: actor,
      updatedAt: new Date().toISOString(),
      reason,
    };
    this.entries.set(key, entry);
    this.appendAudit(
      actor,
      existing ? "COMMIT" : "SET",
      versionBefore,
      this.globalVersion,
      `${key} -> v${entry.version} (${reason})`,
      key
    );
    return deepClone(entry);
  }

  /** Simulates a competing writer advancing the key version behind an agent's back. */
  simulateConcurrentWrite(key: string, externalNote: string): StateEntry {
    const prev = this.entries.get(key);
    const val =
      prev && typeof prev.value === "object" && prev.value !== null
        ? { ...(prev.value as Record<string, unknown>), externalConflictNote: externalNote }
        : { note: externalNote };
    return this.commit(key, val, "system", `external concurrent writer: ${externalNote}`);
  }

  checkpoint(label: string, actor: AgentRole | "system"): Checkpoint {
    const snapshot: Record<string, StateEntry> = {};
    for (const [key, entry] of this.entries.entries()) {
      snapshot[key] = deepClone(entry);
    }
    const cp: Checkpoint = {
      id: `cp-${this.checkpoints.length + 1}-v${this.globalVersion}`,
      label,
      ledgerVersion: this.globalVersion,
      snapshot,
      createdAt: new Date().toISOString(),
      createdBy: actor,
      stateHash: this.computeStateHash(),
    };
    this.checkpoints.push(cp);
    this.appendAudit(
      actor,
      "CHECKPOINT",
      this.globalVersion,
      this.globalVersion,
      `Saved checkpoint ${cp.id} (${label}) hash=${cp.stateHash.slice(0, 12)}`
    );
    return deepClone(cp);
  }

  rollbackTo(checkpointId: string, actor: AgentRole | "system", reason: string): RollbackRecord {
    const target = this.checkpoints.find((c) => c.id === checkpointId);
    if (!target) {
      throw new Error(`Checkpoint "${checkpointId}" not found`);
    }

    const fromVersion = this.globalVersion;
    const allKeys = new Set<string>([
      ...this.entries.keys(),
      ...Object.keys(target.snapshot),
    ]);
    const diff: Array<{ key: string; before: string; after: string }> = [];
    const restoredKeys: string[] = [];

    for (const key of Array.from(allKeys).sort()) {
      const before = this.entries.get(key)?.value;
      const after = target.snapshot[key]?.value;
      const beforeStr = summarizeVal(before);
      const afterStr = summarizeVal(after);
      if (stableStringify(before) !== stableStringify(after)) {
        diff.push({ key, before: beforeStr, after: afterStr });
        restoredKeys.push(key);
      }
    }

    this.entries.clear();
    for (const [key, entry] of Object.entries(target.snapshot)) {
      this.entries.set(key, deepClone(entry));
    }
    this.globalVersion += 1;

    const record: RollbackRecord = {
      checkpointId: target.id,
      checkpointLabel: target.label,
      fromVersion,
      toVersion: this.globalVersion,
      restoredKeys,
      diff,
      reason,
      timestamp: new Date().toISOString(),
    };
    this.rollbacks.push(record);
    this.appendAudit(
      actor,
      "ROLLBACK",
      fromVersion,
      this.globalVersion,
      `Rolled back to ${target.id} (${restoredKeys.length} key(s) reverted): ${reason}`
    );
    return record;
  }

  verifyAuditChain(customLog?: AuditLogEntry[]): LedgerVerificationReport {
    const log = customLog ?? this.auditLog;
    let expectedPrev = GENESIS_HASH;
    for (let i = 0; i < log.length; i++) {
      const entry = log[i];
      if (entry.index !== i) {
        return {
          valid: false,
          checkedEntries: i,
          brokenAtIndex: i,
          reason: `Sequence index mismatch at slot ${i} (found ${entry.index})`,
        };
      }
      if (entry.prevHash !== expectedPrev) {
        return {
          valid: false,
          checkedEntries: i,
          brokenAtIndex: i,
          reason: `Broken prevHash link at entry #${i}: expected ${expectedPrev.slice(0, 12)}, got ${entry.prevHash.slice(0, 12)}`,
        };
      }
      const recomputed = this.computeEntryPayloadHash({
        index: entry.index,
        timestamp: entry.timestamp,
        actor: entry.actor,
        action: entry.action,
        key: entry.key,
        versionBefore: entry.versionBefore,
        versionAfter: entry.versionAfter,
        detail: entry.detail,
        prevHash: entry.prevHash,
      });
      if (entry.hash !== recomputed) {
        return {
          valid: false,
          checkedEntries: i,
          brokenAtIndex: i,
          reason: `SHA-256 digest mismatch at entry #${i}: payload was tampered (expected ${recomputed.slice(0, 12)}, got ${entry.hash.slice(0, 12)})`,
        };
      }
      expectedPrev = entry.hash;
    }
    return {
      valid: true,
      checkedEntries: log.length,
    };
  }
}

export function verifyAuditLogStandalone(log: AuditLogEntry[]): LedgerVerificationReport {
  const temp = new StateLedger();
  return temp.verifyAuditChain(log);
}
