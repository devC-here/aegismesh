"""Command-line interface for AegisMesh runs and chaos benchmarks."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .models import FaultMode
from .orchestrator import DEFAULT_BENCHMARK_FAULTS, run_benchmark, run_incident_sync


def _parse_faults(raw: str) -> list[FaultMode]:
    if not raw.strip():
        return []
    return [FaultMode(item.strip()) for item in raw.split(",") if item.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="aegismesh",
        description="AegisMesh — Autonomous Fault-Tolerant Multi-Agent SRE & Data Remediation Runtime",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Execute a single incident scenario")
    p_run.add_argument("--scenario", default="sql-fanout-revenue", help="Scenario ID")
    p_run.add_argument(
        "--faults",
        default="",
        help="Comma-separated fault modes (rate_limit_429,tool_timeout,corrupted_json,state_version_conflict,bad_patch_regression)",
    )
    p_run.add_argument("--mode", choices=["aegismesh", "baseline"], default="aegismesh")
    p_run.add_argument("--seed", type=int, default=42)
    p_run.add_argument("--json", action="store_true", help="Emit full RunTrace JSON")

    p_bench = sub.add_parser("benchmark", help="Compare baseline vs AegisMesh across all 5 scenarios under chaos faults")
    p_bench.add_argument(
        "--faults",
        default=",".join(m.value for m in DEFAULT_BENCHMARK_FAULTS),
        help="Comma-separated fault modes to inject",
    )
    p_bench.add_argument("--seed", type=int, default=42)
    p_bench.add_argument("--output", default="", help="Optional path to write benchmark JSON")

    args = parser.parse_args(argv)

    if args.command == "run":
        fault_modes = _parse_faults(args.faults)
        trace = run_incident_sync(
            args.scenario,
            fault_modes=fault_modes,
            mode=args.mode,
            seed=args.seed,
        )
        if args.json:
            print(trace.model_dump_json(indent=2))
        else:
            m = trace.metrics
            print(f"AegisMesh Run: {trace.run_id} | mode={trace.mode} | status={trace.status.upper()}")
            print(f"Scenario:      {trace.incident.id} — {trace.incident.title}")
            print(f"Elapsed:       {m.elapsed_ms:.2f} ms | attempts={m.attempts} | tool_calls={m.total_tool_calls}")
            print(
                f"Faults:        injected={m.faults_injected}, healed={m.faults_auto_healed}, "
                f"retries={m.retries}, schema_repairs={m.schema_repairs}"
            )
            print(
                f"State/CB:      ledger_v={m.ledger_version}, occ_conflicts={m.occ_conflicts}, "
                f"rollbacks={m.rollbacks}, cb_trips={m.circuit_trips}, cb_recoveries={m.circuit_recoveries}, "
                f"audit_chain_valid={m.audit_chain_valid}"
            )
            print(
                f"Memory:        {m.tokens_before_compaction} -> {m.tokens_after_compaction} tokens "
                f"(saved {m.tokens_saved}, {m.token_savings_pct:.2f}%)"
            )
            if trace.final_verification:
                print(f"Verification:  {trace.final_verification.summary}")
        return 0 if trace.status == "resolved" else 1

    if args.command == "benchmark":
        fault_modes = _parse_faults(args.faults)
        result = run_benchmark(fault_modes=fault_modes, seed=args.seed)
        if args.output:
            out_path = Path(args.output)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        print(
            f"AegisMesh Benchmark | scenarios={result.total_scenarios} | faults={','.join(result.fault_modes)}"
        )
        print(
            f"Success Rate: baseline={result.baseline_resolved_count}/{result.total_scenarios} "
            f"({result.baseline_success_rate_pct:.1f}%) vs "
            f"aegismesh={result.aegismesh_resolved_count}/{result.total_scenarios} "
            f"({result.aegismesh_success_rate_pct:.1f}%)"
        )
        print(
            f"Totals:       injected={result.total_faults_injected}, healed={result.total_faults_healed}, "
            f"rollbacks={result.total_rollbacks}, occ_conflicts={result.total_occ_conflicts}, "
            f"schema_repairs={result.total_schema_repairs}, cb_trips={result.total_circuit_trips}, "
            f"avg_token_savings={result.avg_token_savings_pct:.2f}%, "
            f"audit_valid={result.all_audit_chains_valid}"
        )
        for row in result.rows:
            print(
                f"  - {row.scenario_id:24s} | base={'PASS' if row.baseline_resolved else 'FAIL'} "
                f"({row.baseline_elapsed_ms:6.1f}ms) | aegis={'PASS' if row.aegismesh_resolved else 'FAIL'} "
                f"({row.aegismesh_elapsed_ms:6.1f}ms) | healed={row.aegismesh_faults_healed}/{row.aegismesh_faults_injected} "
                f"| tok_saved={row.aegismesh_token_savings_pct:5.1f}%"
            )
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
