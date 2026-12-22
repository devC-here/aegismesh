"""FastAPI REST + SSE streaming server for AegisMesh."""

from __future__ import annotations

import asyncio
import json
from collections import OrderedDict
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from .models import (
    BenchmarkResult,
    CustomIncidentRequest,
    FaultMode,
    FaultSpec,
    RunRequest,
    RunTrace,
    ScenarioSummary,
)
from .orchestrator import AegisOrchestrator, DEFAULT_BENCHMARK_FAULTS, run_benchmark
from .scenarios import build_custom_incident, get_scenario, list_scenarios

MAX_STORED_RUNS = 64
BENCHMARK_CACHE_PATH = Path(__file__).resolve().parent.parent / "benchmark_results.json"

app = FastAPI(
    title="AegisMesh API",
    version="0.1.0",
    description="Autonomous Fault-Tolerant Multi-Agent SRE & Data Remediation Runtime",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

_RUN_STORE: OrderedDict[str, RunTrace] = OrderedDict()


def _store_run(trace: RunTrace) -> None:
    _RUN_STORE[trace.run_id] = trace
    while len(_RUN_STORE) > MAX_STORED_RUNS:
        _RUN_STORE.popitem(last=False)


def _format_sse(event_name: str, payload: dict) -> str:
    return f"event: {event_name}\ndata: {json.dumps(payload, default=str)}\n\n"


@app.get("/api/health")
def health() -> dict:
    return {
        "status": "ok",
        "service": "aegismesh-backend",
        "version": "0.1.0",
        "stored_runs": len(_RUN_STORE),
        "scenarios": len(list_scenarios()),
    }


@app.get("/api/scenarios", response_model=list[ScenarioSummary])
def get_scenarios() -> list[ScenarioSummary]:
    return list_scenarios()


@app.post("/api/runs", response_model=RunTrace)
def create_run(
    req: RunRequest,
    x_aegis_api_key: str | None = Header(default=None),
    x_aegis_provider: str | None = Header(default=None),
) -> RunTrace:
    try:
        incident = get_scenario(req.scenario_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if req.custom_artifact:
        incident.broken_artifact = req.custom_artifact

    orchestrator = AegisOrchestrator(
        api_key=x_aegis_api_key,
        provider=x_aegis_provider,
    )
    trace = orchestrator.run_sync(
        incident,
        faults=req.faults,
        mode=req.mode,
        max_attempts=req.max_attempts,
        memory_budget_tokens=req.memory_budget_tokens,
        seed=req.seed,
        github_repo=req.github_repo,
        enable_github_diagnostics=req.enable_github_diagnostics,
    )
    _store_run(trace)
    return trace


@app.post("/api/runs/custom", response_model=RunTrace)
def create_custom_run(
    req: CustomIncidentRequest,
    x_aegis_api_key: str | None = Header(default=None),
    x_aegis_provider: str | None = Header(default=None),
) -> RunTrace:
    incident = build_custom_incident(
        title=req.title,
        kind=req.kind,
        artifact=req.artifact,
        symptom=req.symptom,
        sla_latency_ms=req.sla_latency_ms,
    )
    orchestrator = AegisOrchestrator(
        api_key=x_aegis_api_key,
        provider=x_aegis_provider,
    )
    trace = orchestrator.run_sync(
        incident,
        faults=req.faults,
        mode=req.mode,
        seed=req.seed,
    )
    _store_run(trace)
    return trace


@app.post("/api/runs/benchmark", response_model=BenchmarkResult)
def trigger_benchmark(
    seed: int = Query(default=42, ge=0),
    faults: str | None = Query(
        default=None,
        description="Comma-separated FaultMode values; defaults to all 5 chaos fault modes.",
    ),
) -> BenchmarkResult:
    modes: list[FaultMode] = list(DEFAULT_BENCHMARK_FAULTS)
    if faults:
        try:
            modes = [FaultMode(item.strip()) for item in faults.split(",") if item.strip()]
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid fault mode: {exc}") from exc
    return run_benchmark(fault_modes=modes, seed=seed)


@app.get("/api/benchmark/latest", response_model=BenchmarkResult)
def latest_benchmark() -> BenchmarkResult:
    if not BENCHMARK_CACHE_PATH.exists():
        raise HTTPException(status_code=404, detail="No cached benchmark_results.json yet.")
    return BenchmarkResult.model_validate_json(BENCHMARK_CACHE_PATH.read_text(encoding="utf-8"))


@app.get("/api/runs/{run_id}", response_model=RunTrace)
def get_run(run_id: str) -> RunTrace:
    trace = _RUN_STORE.get(run_id)
    if trace is None:
        raise HTTPException(status_code=404, detail=f"Unknown run_id: {run_id}")
    return trace


@app.get("/api/runs/{run_id}/stream")
async def stream_run(run_id: str) -> StreamingResponse:
    """Stream structured TraceEvents for a run over Server-Sent Events (SSE)."""
    trace = _RUN_STORE.get(run_id)
    if trace is None:
        raise HTTPException(status_code=404, detail=f"Unknown run_id: {run_id}")

    async def _gen() -> AsyncIterator[str]:
        for evt in trace.events:
            yield _format_sse(evt.event_type, evt.model_dump())
            await asyncio.sleep(0)
        yield _format_sse("done", {"run_id": trace.run_id, "status": trace.status})

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/stream/live")
async def stream_live_run(
    scenario_id: str = Query(default="sql-fanout-revenue"),
    faults: str = Query(default="rate_limit_429,bad_patch_regression,state_version_conflict"),
    mode: str = Query(default="aegismesh"),
    seed: int = Query(default=42, ge=0),
) -> StreamingResponse:
    """Execute a live incident and stream each TraceEvent in real time over SSE."""
    try:
        incident = get_scenario(scenario_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if mode not in ("aegismesh", "baseline"):
        raise HTTPException(status_code=400, detail="mode must be 'aegismesh' or 'baseline'")

    specs: list[FaultSpec] = []
    if faults.strip():
        try:
            for item in faults.split(","):
                m = FaultMode(item.strip())
                specs.append(
                    FaultSpec(mode=m, enabled=True, max_triggers=2 if m == FaultMode.RATE_LIMIT_429 else 1)
                )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid fault mode: {exc}") from exc

    orchestrator = AegisOrchestrator()

    async def _gen() -> AsyncIterator[str]:
        async for evt in orchestrator.stream_run(
            incident,
            faults=specs,
            mode=mode,  # type: ignore[arg-type]
            seed=seed,
        ):
            yield _format_sse(evt.event_type, evt.model_dump())
        yield _format_sse("done", {"scenario_id": scenario_id, "mode": mode})

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
