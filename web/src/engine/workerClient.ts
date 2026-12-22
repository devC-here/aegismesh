import { runComparisonBenchmark } from "./benchmark";
import { executeAegisRun } from "./orchestrator";
import type { ChaosFaultInjector } from "./resilience";
import type {
  BenchmarkReport,
  BridgeConfig,
  ByokConfig,
  CustomIncidentInput,
  FaultType,
  RunMode,
  RunTrace,
  ScenarioId,
  ToolName,
  TraceEvent,
  WorkerOutboundMessage,
} from "./types";

export interface RuntimeClientCallbacks {
  onSnapshot: (trace: RunTrace, latestEvent?: TraceEvent) => void;
  onDone: (trace: RunTrace) => void;
  onBenchmarkProgress?: (completed: number, total: number, scenarioId: ScenarioId) => void;
  onBenchmarkDone?: (report: BenchmarkReport) => void;
  onError: (message: string) => void;
}

export class AegisRuntimeClient {
  private worker: Worker | null = null;
  private callbacks: RuntimeClientCallbacks;
  private fallbackAbort = { aborted: false };
  private fallbackFaultRef: { current: ChaosFaultInjector | null } = { current: null };

  constructor(callbacks: RuntimeClientCallbacks) {
    this.callbacks = callbacks;
    if (typeof Worker !== "undefined") {
      try {
        this.worker = new Worker(new URL("./runtimeWorker.ts", import.meta.url), {
          type: "module",
        });
        this.worker.onmessage = (ev: MessageEvent<WorkerOutboundMessage>) => {
          const msg = ev.data;
          if (msg.type === "RUN_SNAPSHOT") this.callbacks.onSnapshot(msg.trace, msg.latestEvent);
          else if (msg.type === "RUN_DONE") this.callbacks.onDone(msg.trace);
          else if (msg.type === "BENCHMARK_PROGRESS") {
            this.callbacks.onBenchmarkProgress?.(msg.completed, msg.total, msg.scenarioId);
          } else if (msg.type === "BENCHMARK_DONE") {
            this.callbacks.onBenchmarkDone?.(msg.report);
          } else if (msg.type === "ERROR") {
            this.callbacks.onError(msg.message);
          }
        };
        this.worker.onerror = (err) => {
          this.callbacks.onError(err.message || "WebWorker encountered an error");
        };
      } catch {
        this.worker = null;
      }
    }
  }

  isUsingWorker(): boolean {
    return this.worker !== null;
  }

  startRun(payload: {
    scenarioId: ScenarioId;
    mode: RunMode;
    enabledFaults: FaultType[];
    seed?: number;
    pacingMs?: number;
    customInput?: CustomIncidentInput;
    byok?: ByokConfig;
    overridePatchCode?: string;
  }): void {
    if (this.worker) {
      this.worker.postMessage({ type: "START_RUN", payload });
      return;
    }
    this.fallbackAbort = { aborted: false };
    void executeAegisRun({
      ...payload,
      abortSignal: this.fallbackAbort,
      faultQueueRef: this.fallbackFaultRef,
      onEvent: (trace, latest) => this.callbacks.onSnapshot(trace, latest),
    })
      .then((trace) => this.callbacks.onDone(trace))
      .catch((err) => this.callbacks.onError(err instanceof Error ? err.message : String(err)));
  }

  injectFault(faultType: FaultType, targetTool?: ToolName): void {
    if (this.worker) {
      this.worker.postMessage({ type: "INJECT_FAULT", payload: { faultType, targetTool } });
      return;
    }
    this.fallbackFaultRef.current?.armFault(faultType, targetTool);
  }

  startBenchmark(payload?: { seed?: number; faults?: FaultType[] }): void {
    if (this.worker) {
      this.worker.postMessage({ type: "START_BENCHMARK", payload: payload ?? {} });
      return;
    }
    void runComparisonBenchmark({
      seed: payload?.seed,
      faults: payload?.faults,
      onProgress: (c, t, id) => this.callbacks.onBenchmarkProgress?.(c, t, id),
    })
      .then((report) => this.callbacks.onBenchmarkDone?.(report))
      .catch((err) => this.callbacks.onError(err instanceof Error ? err.message : String(err)));
  }

  abort(): void {
    if (this.worker) {
      this.worker.postMessage({ type: "ABORT_RUN" });
    }
    this.fallbackAbort.aborted = true;
  }

  dispose(): void {
    this.worker?.terminate();
    this.worker = null;
  }
}

export async function checkBackendBridgeHealth(bridge: BridgeConfig): Promise<{
  ok: boolean;
  status?: number;
  message: string;
}> {
  const url = `${bridge.baseUrl.replace(/\/+$/, "")}/api/health`;
  try {
    const res = await fetch(url, { method: "GET" });
    if (!res.ok) {
      return { ok: false, status: res.status, message: `Bridge returned HTTP ${res.status}` };
    }
    return { ok: true, status: res.status, message: "FastAPI backend bridge healthy" };
  } catch (err) {
    return {
      ok: false,
      message: `Unable to reach ${url} (${err instanceof Error ? err.message : "network error"}). In-browser WebWorker remains active.`,
    };
  }
}
