/// <reference lib="webworker" />
import { runComparisonBenchmark } from "./benchmark";
import { executeAegisRun } from "./orchestrator";
import type { ChaosFaultInjector } from "./resilience";
import type { WorkerInboundMessage, WorkerOutboundMessage } from "./types";

let abortFlag = { aborted: false };
const faultQueueRef: { current: ChaosFaultInjector | null } = { current: null };

function post(msg: WorkerOutboundMessage): void {
  self.postMessage(msg);
}

self.onmessage = async (event: MessageEvent<WorkerInboundMessage>) => {
  const msg = event.data;
  try {
    if (msg.type === "ABORT_RUN") {
      abortFlag.aborted = true;
      return;
    }

    if (msg.type === "INJECT_FAULT") {
      if (faultQueueRef.current) {
        faultQueueRef.current.armFault(msg.payload.faultType, msg.payload.targetTool);
      }
      return;
    }

    if (msg.type === "START_RUN") {
      abortFlag = { aborted: false };
      const trace = await executeAegisRun({
        ...msg.payload,
        pacingMs: msg.payload.pacingMs ?? 150,
        abortSignal: abortFlag,
        faultQueueRef,
        onEvent: (snapshot, latestEvent) => {
          post({ type: "RUN_SNAPSHOT", trace: snapshot, latestEvent });
        },
      });
      post({ type: "RUN_DONE", trace });
      return;
    }

    if (msg.type === "START_BENCHMARK") {
      const report = await runComparisonBenchmark({
        seed: msg.payload.seed,
        faults: msg.payload.faults,
        onProgress: (completed, total, scenarioId) => {
          post({ type: "BENCHMARK_PROGRESS", completed, total, scenarioId });
        },
      });
      post({ type: "BENCHMARK_DONE", report });
      return;
    }
  } catch (err) {
    post({
      type: "ERROR",
      message: err instanceof Error ? err.message : "WebWorker execution failure",
    });
  }
};
