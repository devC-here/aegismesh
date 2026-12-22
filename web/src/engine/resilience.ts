import { createSeededRng } from "./hash";
import type {
  CircuitBreakerSnapshot,
  CircuitState,
  CircuitTransition,
  FaultSpec,
  FaultType,
  SchemaRepairResult,
  ToolName,
} from "./types";

export class ToolError extends Error {
  readonly kind: "rate_limit_429" | "tool_timeout" | "corrupted_json" | "circuit_open" | "generic";
  readonly retryable: boolean;

  constructor(
    message: string,
    kind: ToolError["kind"] = "generic",
    retryable = true
  ) {
    super(message);
    this.name = "ToolError";
    this.kind = kind;
    this.retryable = retryable;
  }
}

export class CircuitBreaker {
  readonly tool: ToolName;
  readonly failureThreshold: number;
  readonly recoveryCooldownMs: number;
  readonly halfOpenThreshold: number;

  private state: CircuitState = "CLOSED";
  private consecutiveFailures = 0;
  private halfOpenSuccesses = 0;
  private openedAt: number | null = null;
  private totalCalls = 0;
  private totalFailures = 0;
  private totalRejected = 0;
  private lastError?: string;
  private transitions: CircuitTransition[] = [];

  constructor(
    tool: ToolName,
    options?: {
      failureThreshold?: number;
      recoveryCooldownMs?: number;
      halfOpenThreshold?: number;
    }
  ) {
    this.tool = tool;
    this.failureThreshold = options?.failureThreshold ?? 2;
    this.recoveryCooldownMs = options?.recoveryCooldownMs ?? 120;
    this.halfOpenThreshold = options?.halfOpenThreshold ?? 1;
  }

  private transition(to: CircuitState, reason: string): void {
    if (this.state === to) return;
    this.transitions.push({
      tool: this.tool,
      from: this.state,
      to,
      reason,
      timestamp: new Date().toISOString(),
    });
    this.state = to;
  }

  allowRequest(now = Date.now()): { allowed: boolean; transitionedToHalfOpen: boolean } {
    this.totalCalls += 1;
    if (this.state === "CLOSED") {
      return { allowed: true, transitionedToHalfOpen: false };
    }
    if (this.state === "OPEN") {
      const elapsed = this.openedAt !== null ? now - this.openedAt : 0;
      if (elapsed >= this.recoveryCooldownMs) {
        this.transition("HALF_OPEN", `Cooldown elapsed (${elapsed}ms >= ${this.recoveryCooldownMs}ms)`);
        this.halfOpenSuccesses = 0;
        return { allowed: true, transitionedToHalfOpen: true };
      }
      this.totalRejected += 1;
      return { allowed: false, transitionedToHalfOpen: false };
    }
    // HALF_OPEN allows probe call
    return { allowed: true, transitionedToHalfOpen: false };
  }

  recordSuccess(): CircuitTransition | null {
    const before = this.state;
    this.consecutiveFailures = 0;
    if (this.state === "HALF_OPEN") {
      this.halfOpenSuccesses += 1;
      if (this.halfOpenSuccesses >= this.halfOpenThreshold) {
        this.transition("CLOSED", "Probe call succeeded; circuit healed");
        this.openedAt = null;
      }
    }
    return before !== this.state ? this.transitions[this.transitions.length - 1] : null;
  }

  recordFailure(error: string, now = Date.now()): CircuitTransition | null {
    const before = this.state;
    this.totalFailures += 1;
    this.consecutiveFailures += 1;
    this.lastError = error;

    if (this.state === "HALF_OPEN") {
      this.openedAt = now;
      this.transition("OPEN", `Probe call failed: ${error}`);
    } else if (this.state === "CLOSED" && this.consecutiveFailures >= this.failureThreshold) {
      this.openedAt = now;
      this.transition(
        "OPEN",
        `Hit failure threshold (${this.consecutiveFailures}/${this.failureThreshold}): ${error}`
      );
    }
    return before !== this.state ? this.transitions[this.transitions.length - 1] : null;
  }

  reset(): void {
    this.state = "CLOSED";
    this.consecutiveFailures = 0;
    this.halfOpenSuccesses = 0;
    this.openedAt = null;
    this.lastError = undefined;
  }

  snapshot(): CircuitBreakerSnapshot {
    return {
      tool: this.tool,
      state: this.state,
      consecutiveFailures: this.consecutiveFailures,
      failureThreshold: this.failureThreshold,
      halfOpenSuccesses: this.halfOpenSuccesses,
      halfOpenThreshold: this.halfOpenThreshold,
      recoveryCooldownMs: this.recoveryCooldownMs,
      openedAt: this.openedAt,
      totalCalls: this.totalCalls,
      totalFailures: this.totalFailures,
      totalRejected: this.totalRejected,
      lastError: this.lastError,
      transitions: [...this.transitions],
    };
  }
}

export class TokenBucketRateLimiter {
  private tokens: number;
  private lastRefillMs: number;
  readonly capacity: number;
  readonly refillPerSec: number;

  constructor(capacity = 8, refillPerSec = 16) {
    this.capacity = capacity;
    this.refillPerSec = refillPerSec;
    this.tokens = capacity;
    this.lastRefillMs = Date.now();
  }

  tryConsume(cost = 1, now = Date.now()): boolean {
    const elapsedSec = Math.max(0, (now - this.lastRefillMs) / 1000);
    this.tokens = Math.min(this.capacity, this.tokens + elapsedSec * this.refillPerSec);
    this.lastRefillMs = now;
    if (this.tokens >= cost) {
      this.tokens -= cost;
      return true;
    }
    return false;
  }

  available(): number {
    return Number(this.tokens.toFixed(2));
  }
}

export function computeBackoffMs(
  attempt: number,
  seed: number,
  baseMs = 35,
  capMs = 240
): number {
  const rng = createSeededRng(seed + attempt * 97);
  const exp = Math.min(capMs, baseMs * Math.pow(2, Math.max(0, attempt - 1)));
  const jitter = Math.floor(rng() * Math.max(8, Math.floor(exp * 0.35)));
  return Math.min(capMs, exp + jitter);
}

export interface SchemaFieldRule {
  type: "string" | "number" | "boolean" | "array";
  required?: boolean;
  defaultValue?: unknown;
}

export type SchemaSpec = Record<string, SchemaFieldRule>;

/**
 * Validates raw text as strict JSON conforming to SchemaSpec and repairs common
 * LLM / tool corruption issues deterministically (markdown fences, NaN/Infinity tokens,
 * trailing commas, unquoted keys, single quotes, numeric string coercion, missing defaults).
 */
export function validateAndRepairJson<T extends Record<string, unknown>>(
  rawInput: string,
  schema: SchemaSpec
): { ok: boolean; value?: T; repair: SchemaRepairResult; error?: string } {
  const steps: string[] = [];
  let working = rawInput.trim();
  let parsed: Record<string, unknown> | null = null;
  let attempts = 1;

  const tryParse = (candidate: string): Record<string, unknown> => {
    const val = JSON.parse(candidate) as unknown;
    if (val === null || typeof val !== "object" || Array.isArray(val)) {
      throw new Error("Root JSON value must be an object");
    }
    return val as Record<string, unknown>;
  };

  try {
    parsed = tryParse(working);
  } catch {
    attempts = 2;
    // Step 1: Strip markdown fences
    if (/```/.test(working)) {
      working = working.replace(/```(?:json)?/gi, "").trim();
      steps.push("Stripped markdown code fences");
    }
    // Step 2: Slice outermost {...}
    const start = working.indexOf("{");
    const end = working.lastIndexOf("}");
    if (start >= 0 && end > start) {
      if (start > 0 || end < working.length - 1) {
        working = working.slice(start, end + 1);
        steps.push("Extracted outermost JSON object");
      }
    } else if (start >= 0 && end < start) {
      working = working + "}";
      steps.push("Closed truncated JSON object brace");
    }
    // Step 3: Replace non-JSON literals
    const beforeLit = working;
    working = working
      .replace(/\bNaN\b/g, "null")
      .replace(/\bInfinity\b/g, "null")
      .replace(/\bNone\b/g, "null")
      .replace(/\bTrue\b/g, "true")
      .replace(/\bFalse\b/g, "false");
    if (working !== beforeLit) {
      steps.push("Normalized non-JSON literals (NaN/None/True/False)");
    }
    // Step 4: Convert single-quoted keys/strings if needed
    if (/'/.test(working)) {
      working = working.replace(/'([^'\\]*(\\.[^'\\]*)*)'/g, '"$1"');
      steps.push("Converted single quotes to double quotes");
    }
    // Step 5: Quote unquoted keys
    const beforeKeys = working;
    working = working.replace(/([{,]\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:/g, '$1"$2":');
    if (working !== beforeKeys) {
      steps.push("Quoted bare object keys");
    }
    // Step 6: Remove trailing commas
    const beforeComma = working;
    working = working.replace(/,\s*([}\]])/g, "$1");
    if (working !== beforeComma) {
      steps.push("Removed trailing commas");
    }

    try {
      parsed = tryParse(working);
    } catch (err) {
      return {
        ok: false,
        error: err instanceof Error ? err.message : "Failed to parse repaired JSON",
        repair: {
          repaired: false,
          appliedSteps: steps,
          beforeRaw: rawInput,
          afterJson: working,
          attempts,
        },
      };
    }
  }

  if (!parsed) {
    return {
      ok: false,
      error: "JSON root payload parsed empty",
      repair: {
        repaired: false,
        appliedSteps: steps,
        beforeRaw: rawInput,
        afterJson: working,
        attempts,
      },
    };
  }

  // Enforce schema types and defaults
  for (const [key, rule] of Object.entries(schema)) {
    const val = parsed[key];
    if (val === undefined || val === null) {
      if (rule.defaultValue !== undefined) {
        parsed[key] = rule.defaultValue;
        steps.push(`Filled missing field "${key}" with default`);
      } else if (rule.required) {
        return {
          ok: false,
          error: `Missing required schema field "${key}"`,
          repair: {
            repaired: false,
            appliedSteps: steps,
            beforeRaw: rawInput,
            afterJson: JSON.stringify(parsed, null, 2),
            attempts,
          },
        };
      }
      continue;
    }

    if (rule.type === "number" && typeof val === "string" && !Number.isNaN(Number(val))) {
      parsed[key] = Number(val);
      steps.push(`Coerced "${key}" from string to number`);
    } else if (rule.type === "boolean" && typeof val === "string") {
      if (val.toLowerCase() === "true" || val.toLowerCase() === "false") {
        parsed[key] = val.toLowerCase() === "true";
        steps.push(`Coerced "${key}" from string to boolean`);
      }
    } else if (rule.type === "array" && !Array.isArray(val)) {
      parsed[key] = [val];
      steps.push(`Wrapped scalar "${key}" into array`);
    } else if (rule.type === "string" && typeof val !== "string") {
      parsed[key] = String(val);
      steps.push(`Coerced "${key}" to string`);
    }
  }

  return {
    ok: true,
    value: parsed as T,
    repair: {
      repaired: steps.length > 0,
      appliedSteps: steps,
      beforeRaw: rawInput,
      afterJson: JSON.stringify(parsed, null, 2),
      attempts,
    },
  };
}

export const FAULT_CATALOG: Record<
  FaultType,
  { label: string; shortLabel: string; description: string; defaultHits: number }
> = {
  rate_limit_429: {
    label: "HTTP 429 Rate Limit",
    shortLabel: "429 Limit",
    description: "Downstream tool rejects calls with 429 until breaker opens & cools down with backoff.",
    defaultHits: 2,
  },
  tool_timeout: {
    label: "Tool Timeout Spike",
    shortLabel: "Timeout",
    description: "Primary diagnostic/execution tool hangs past SLA timeout and triggers retry.",
    defaultHits: 1,
  },
  corrupted_json: {
    label: "Corrupted JSON Payload",
    shortLabel: "Bad JSON",
    description: "Tool returns malformed JSON (fences, bare keys, NaN, trailing comma) requiring repair.",
    defaultHits: 1,
  },
  state_version_conflict: {
    label: "OCC Version Conflict",
    shortLabel: "OCC Race",
    description: "External writer bumps state ledger version mid-turn, forcing conflict detection & rebase.",
    defaultHits: 1,
  },
  bad_patch_regression: {
    label: "Bad Patch Regression",
    shortLabel: "Regression",
    description: "First synthesized patch regresses sandbox assertions, triggering checkpoint rollback & retry.",
    defaultHits: 1,
  },
};

export class ChaosFaultInjector {
  private queue: FaultSpec[] = [];
  private seq = 0;

  constructor(initialFaults: FaultType[] = [], primaryTool?: ToolName) {
    for (const type of initialFaults) {
      this.armFault(type, type === "rate_limit_429" || type === "tool_timeout" ? primaryTool : undefined);
    }
  }

  armFault(type: FaultType, targetTool?: ToolName, hits?: number): FaultSpec {
    const meta = FAULT_CATALOG[type];
    this.seq += 1;
    const spec: FaultSpec = {
      id: `fault-${this.seq}-${type}`,
      type,
      targetTool,
      remainingHits: hits ?? meta.defaultHits,
      label: meta.label,
      description: meta.description,
    };
    this.queue.push(spec);
    return spec;
  }

  consume(type: FaultType, tool?: ToolName): FaultSpec | null {
    const idx = this.queue.findIndex((f) => {
      if (f.type !== type || f.remainingHits <= 0) return false;
      if (f.targetTool && tool && f.targetTool !== tool) return false;
      return true;
    });
    if (idx === -1) return null;
    const found = this.queue[idx];
    found.remainingHits -= 1;
    return { ...found };
  }

  hasPending(type: FaultType): boolean {
    return this.queue.some((f) => f.type === type && f.remainingHits > 0);
  }

  list(): FaultSpec[] {
    return this.queue.map((f) => ({ ...f }));
  }
}
