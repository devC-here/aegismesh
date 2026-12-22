"""Async 5-Agent Supervisor/Specialist DAG orchestrator with live SSE streaming and benchmarking."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from typing import Any, AsyncIterator, Callable, Literal

from .agents import (
    DiagnosisSchema,
    PatchCandidateSchema,
    audit_patch_and_run,
    build_supervisor_plan,
    diagnose_from_telemetry,
    synthesize_patch,
)
from .memory import DualMemoryStore, estimate_tokens
from .models import (
    AgentMessage,
    AgentRole,
    BenchmarkResult,
    BenchmarkScenarioRow,
    CompactionReport,
    FaultMode,
    FaultSpec,
    Incident,
    RunMetrics,
    RunTrace,
    ToolCallRecord,
    TraceEvent,
    VerificationResult,
    new_id,
    utc_now_iso,
)
from .resilience import (
    ChaosFaultInjector,
    CircuitBreaker,
    CircuitOpenError,
    RateLimitError,
    SchemaRepairError,
    TokenBucketRateLimiter,
    ToolTimeoutError,
    compute_backoff_ms,
    validate_and_repair_json,
)
from .scenarios import SCENARIOS, get_scenario, get_verifier
from .state_ledger import StateLedger, VersionConflictError
from .tools import fetch_github_repo_diagnostics


DEFAULT_BENCHMARK_FAULTS = [
    FaultMode.RATE_LIMIT_429,
    FaultMode.TOOL_TIMEOUT,
    FaultMode.CORRUPTED_JSON,
    FaultMode.STATE_VERSION_CONFLICT,
    FaultMode.BAD_PATCH_REGRESSION,
]


class AegisOrchestrator:
    """Executes an incident through either AegisMesh resilient DAG or naive baseline mode."""

    def __init__(
        self,
        *,
        on_event: Callable[[TraceEvent], None] | None = None,
        api_key: str | None = None,
        provider: str | None = None,
        sleep_enabled: bool = True,
    ) -> None:
        self._on_event = on_event
        self._api_key = api_key
        self._provider = provider
        self._sleep_enabled = sleep_enabled

    def _emit(
        self,
        events: list[TraceEvent],
        event_type: str,
        title: str,
        *,
        agent: AgentRole | None = None,
        detail: str = "",
        latency_ms: float | None = None,
        data: dict[str, Any] | None = None,
    ) -> TraceEvent:
        evt = TraceEvent(
            seq=len(events) + 1,
            event_type=event_type,  # type: ignore[arg-type]
            agent=agent,
            title=title,
            detail=detail,
            latency_ms=round(latency_ms, 3) if latency_ms is not None else None,
            data=data or {},
        )
        events.append(evt)
        if self._on_event is not None:
            self._on_event(evt)
        return evt

    def _sleep_ms(self, ms: float) -> None:
        if self._sleep_enabled and ms > 0:
            time.sleep(min(ms, 200.0) / 1000.0)

    def _invoke_with_resilience(
        self,
        *,
        tool_name: str,
        agent: AgentRole,
        attempt_idx: int,
        fn: Callable[[], Any],
        breaker: CircuitBreaker,
        limiter: TokenBucketRateLimiter,
        injector: ChaosFaultInjector,
        events: list[TraceEvent],
        tool_calls: list[ToolCallRecord],
        memory: DualMemoryStore,
        seed: int,
        resilient: bool,
        input_summary: str,
        counters: dict[str, int],
    ) -> Any:
        max_tries = 8 if resilient else 1
        retry_idx = 0
        cooldown_waits = 0
        while retry_idx < max_tries:
            t0 = time.perf_counter()
            if resilient:
                allowed, transition = breaker.allow_request()
                if transition:
                    self._emit(
                        events,
                        "circuit_transition",
                        f"Circuit breaker {tool_name}: {transition}",
                        agent=agent,
                        data={"tool": tool_name, "transition": transition, "state": breaker.state.value},
                    )
                if not allowed:
                    wait_ms = max(breaker.retry_after_ms(), 1.0)
                    tool_calls.append(
                        ToolCallRecord(
                            agent=agent,
                            tool_name=tool_name,
                            status="circuit_open",
                            attempt=max(1, retry_idx),
                            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                            error=f"circuit OPEN, cooling down {wait_ms:.1f}ms",
                            input_summary=input_summary,
                        )
                    )
                    cooldown_waits += 1
                    if cooldown_waits > 4:
                        raise CircuitOpenError(tool_name, wait_ms)
                    self._sleep_ms(wait_ms + 3.0)
                    continue

                ok_tok, wait_sec = limiter.try_acquire(1.0)
                if not ok_tok:
                    self._sleep_ms(wait_sec * 1000.0)

            retry_idx += 1

            try:
                rl_spec = injector.should_inject(FaultMode.RATE_LIMIT_429, tool_name)
                if rl_spec is not None:
                    self._emit(
                        events,
                        "fault_injected",
                        f"Injected HTTP 429 rate limit on {tool_name}",
                        agent=agent,
                        detail=f"attempt={retry_idx}",
                        data={"mode": FaultMode.RATE_LIMIT_429.value, "tool": tool_name},
                    )
                    raise RateLimitError(f"HTTP 429 Too Many Requests from {tool_name}")

                to_spec = injector.should_inject(FaultMode.TOOL_TIMEOUT, tool_name)
                if to_spec is not None:
                    if to_spec.delay_ms > 0:
                        self._sleep_ms(to_spec.delay_ms)
                    self._emit(
                        events,
                        "fault_injected",
                        f"Injected tool timeout on {tool_name}",
                        agent=agent,
                        detail=f"attempt={retry_idx}",
                        data={"mode": FaultMode.TOOL_TIMEOUT.value, "tool": tool_name},
                    )
                    raise ToolTimeoutError(f"Tool '{tool_name}' exceeded execution deadline")

                result = fn()
                latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                if resilient:
                    transition = breaker.record_success()
                    if transition:
                        self._emit(
                            events,
                            "circuit_transition",
                            f"Circuit breaker {tool_name}: {transition}",
                            agent=agent,
                            data={"tool": tool_name, "transition": transition, "state": breaker.state.value},
                        )

                out_str = str(getattr(result, "summary", result))[:360]
                tok = estimate_tokens(out_str)
                tool_calls.append(
                    ToolCallRecord(
                        agent=agent,
                        tool_name=tool_name,
                        status="ok",
                        attempt=retry_idx,
                        latency_ms=latency_ms,
                        input_summary=input_summary,
                        output_summary=out_str,
                        tokens_estimate=tok,
                    )
                )
                memory.add_episodic(f"tool:{tool_name}", f"[attempt {attempt_idx}.{retry_idx}] {out_str}")
                self._emit(
                    events,
                    "tool_call",
                    f"{tool_name} completed",
                    agent=agent,
                    detail=out_str[:160],
                    latency_ms=latency_ms,
                    data={"tool": tool_name, "status": "ok", "attempt": retry_idx},
                )
                return result
            except (RateLimitError, ToolTimeoutError) as exc:
                latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                is_timeout = isinstance(exc, ToolTimeoutError)
                fault_mode = FaultMode.TOOL_TIMEOUT if is_timeout else FaultMode.RATE_LIMIT_429
                tool_calls.append(
                    ToolCallRecord(
                        agent=agent,
                        tool_name=tool_name,
                        status="timeout" if is_timeout else "fault_injected",
                        attempt=retry_idx,
                        latency_ms=latency_ms,
                        fault_injected=fault_mode,
                        error=str(exc),
                        input_summary=input_summary,
                    )
                )
                if not resilient:
                    raise
                transition = breaker.record_failure(str(exc))
                if transition:
                    self._emit(
                        events,
                        "circuit_transition",
                        f"Circuit breaker {tool_name}: {transition}",
                        agent=agent,
                        data={"tool": tool_name, "transition": transition, "state": breaker.state.value},
                    )
                counters["faults_healed"] += 1
                counters["retries"] += 1
                backoff_ms = compute_backoff_ms(retry_idx, base_ms=6.0, cap_ms=35.0, seed=seed)
                self._sleep_ms(backoff_ms)
        raise RuntimeError(f"Exhausted retries on tool '{tool_name}'")

    def run_sync(
        self,
        incident: Incident,
        *,
        faults: list[FaultSpec] | None = None,
        mode: Literal["aegismesh", "baseline"] = "aegismesh",
        max_attempts: int = 4,
        memory_budget_tokens: int = 220,
        seed: int = 42,
        github_repo: str | None = None,
        enable_github_diagnostics: bool = False,
    ) -> RunTrace:
        """Run an incident synchronously end-to-end and return the full observable RunTrace."""
        resilient = mode == "aegismesh"
        run_id = new_id("run")
        started_at = utc_now_iso()
        t_start = time.perf_counter()

        fault_specs = [f.model_copy(deep=True) for f in (faults or [])]
        injector = ChaosFaultInjector(fault_specs, seed=seed)
        ledger = StateLedger()
        memory = DualMemoryStore(budget_tokens=memory_budget_tokens)
        limiter = TokenBucketRateLimiter(capacity=32.0, refill_per_sec=120.0)
        breakers: dict[str, CircuitBreaker] = {
            "telemetry_probe": CircuitBreaker("telemetry_probe", failure_threshold=2, recovery_timeout_ms=15),
            "sandbox_verifier": CircuitBreaker("sandbox_verifier", failure_threshold=2, recovery_timeout_ms=15),
            "patch_synthesizer": CircuitBreaker("patch_synthesizer", failure_threshold=2, recovery_timeout_ms=20),
            "github_diagnostics": CircuitBreaker("github_diagnostics", failure_threshold=1, recovery_timeout_ms=60),
        }

        events: list[TraceEvent] = []
        messages: list[AgentMessage] = []
        tool_calls: list[ToolCallRecord] = []
        verification_history: list[VerificationResult] = []
        counters = {
            "faults_healed": 0,
            "retries": 0,
            "schema_repairs": 0,
        }
        synthesizer_backend: str = "deterministic_symbolic"
        baseline_verification: VerificationResult | None = None
        final_verification: VerificationResult | None = None
        final_artifact = incident.broken_artifact
        root_cause_text = ""
        compaction_report: CompactionReport | None = None
        attempts_used = 0
        error_summary: str | None = None
        resolved = False

        verifier = get_verifier(incident)

        self._emit(
            events,
            "run_started",
            f"Run {run_id} started ({mode})",
            agent=AgentRole.SUPERVISOR,
            detail=f"scenario={incident.id}, faults={[f.mode.value for f in fault_specs if f.enabled]}",
            data={"run_id": run_id, "mode": mode, "scenario_id": incident.id},
        )

        try:
            # --- Stage 1: SupervisorPlanner ---
            self._emit(events, "agent_started", "SupervisorPlanner building DAG plan", agent=AgentRole.SUPERVISOR)
            plan = build_supervisor_plan(incident)
            ledger.commit(
                {
                    "incident": {"id": incident.id, "service": incident.service, "severity": incident.severity},
                    "plan": plan,
                    "artifact": incident.broken_artifact,
                },
                actor=AgentRole.SUPERVISOR.value,
                detail="initialized incident state and DAG plan",
            )
            memory.add_semantic("incident_objective", f"Resolve {incident.id}: {incident.summary}", pinned=True)
            memory.add_episodic(
                "raw_artifact_snapshot",
                f"Initial broken artifact ({incident.artifact_label}):\n{incident.broken_artifact}",
            )
            self._emit(
                events,
                "state_commit",
                f"Committed initial plan at ledger v{ledger.ledger_version}",
                agent=AgentRole.SUPERVISOR,
                data={"ledger_version": ledger.ledger_version},
            )
            msg_plan = AgentMessage(
                sender=AgentRole.SUPERVISOR,
                recipient=AgentRole.ROOT_CAUSE,
                kind="plan",
                summary=f"Dispatching {incident.id} to TelemetryRootCauseAgent",
                payload=plan,
            )
            messages.append(msg_plan)
            self._emit(events, "message", msg_plan.summary, agent=AgentRole.SUPERVISOR, data={"to": AgentRole.ROOT_CAUSE.value})
            self._emit(events, "agent_completed", "SupervisorPlanner completed", agent=AgentRole.SUPERVISOR)

            # Optional live public GitHub diagnostics probe
            github_ctx: dict[str, Any] | None = None
            if enable_github_diagnostics and github_repo:
                try:
                    github_ctx = self._invoke_with_resilience(
                        tool_name="github_diagnostics",
                        agent=AgentRole.ROOT_CAUSE,
                        attempt_idx=0,
                        fn=lambda: fetch_github_repo_diagnostics(github_repo, timeout_sec=3.0),
                        breaker=breakers["github_diagnostics"],
                        limiter=limiter,
                        injector=ChaosFaultInjector([]),
                        events=events,
                        tool_calls=tool_calls,
                        memory=memory,
                        seed=seed,
                        resilient=resilient,
                        input_summary=f"GET /repos/{github_repo}",
                        counters=counters,
                    )
                except Exception as exc:
                    self._emit(
                        events,
                        "tool_call",
                        "GitHub probe unavailable; continuing locally",
                        agent=AgentRole.ROOT_CAUSE,
                        detail=str(exc)[:140],
                        data={"tool": "github_diagnostics", "status": "failed"},
                    )

            # --- Stage 2: TelemetryRootCauseAgent ---
            self._emit(events, "agent_started", "TelemetryRootCauseAgent reproducing failure", agent=AgentRole.ROOT_CAUSE)
            baseline_verification = self._invoke_with_resilience(
                tool_name="telemetry_probe",
                agent=AgentRole.ROOT_CAUSE,
                attempt_idx=0,
                fn=lambda: verifier(incident.broken_artifact, 1),
                breaker=breakers["telemetry_probe"],
                limiter=limiter,
                injector=injector,
                events=events,
                tool_calls=tool_calls,
                memory=memory,
                seed=seed,
                resilient=resilient,
                input_summary=f"baseline verify {incident.artifact_label}",
                counters=counters,
            )
            verification_history.append(baseline_verification)
            # Store rich verbose episodic telemetry so memory compaction demonstrates real savings.
            memory.add_episodic(
                "baseline_assertions_dump",
                json.dumps([a.model_dump() for a in baseline_verification.assertions], default=str),
            )
            memory.add_episodic(
                "baseline_metrics_dump",
                json.dumps(baseline_verification.metrics, default=str),
            )
            if baseline_verification.query_plan:
                memory.add_episodic(
                    "explain_query_plan",
                    " | ".join(baseline_verification.query_plan),
                )

            diagnosis_obj = diagnose_from_telemetry(incident, baseline_verification, github_context=github_ctx)
            # Chaos: corrupted_json fault on TelemetryRootCauseAgent output envelope
            raw_diag: str | dict[str, Any] = diagnosis_obj.model_dump()
            if injector.should_inject(FaultMode.CORRUPTED_JSON, "telemetry_probe") is not None:
                self._emit(
                    events,
                    "fault_injected",
                    "Injected malformed JSON diagnosis payload",
                    agent=AgentRole.ROOT_CAUSE,
                    data={"mode": FaultMode.CORRUPTED_JSON.value, "tool": "telemetry_probe"},
                )
                # Deliberately corrupted: markdown fence + chatter + unquoted key + trailing comma + missing brace!
                raw_diag = (
                    "Sure! Here is the diagnosis:\n```json\n"
                    f"{{root_cause: {json.dumps(diagnosis_obj.root_cause)}, "
                    f'"defect_class": "{diagnosis_obj.defect_class}", '
                    f'"impact_summary": {json.dumps(diagnosis_obj.impact_summary)}, '
                    f'"recommended_strategy": {json.dumps(diagnosis_obj.recommended_strategy)}, '
                    f'"evidence": {json.dumps(diagnosis_obj.evidence)}, '
                    "\n```"
                )
                if not resilient:
                    json.loads(raw_diag)  # Baseline crashes on corrupted JSON.
                diagnosis_obj, repair_steps = validate_and_repair_json(raw_diag, DiagnosisSchema, max_repairs=3)
                counters["schema_repairs"] += 1
                counters["faults_healed"] += 1
                tool_calls.append(
                    ToolCallRecord(
                        agent=AgentRole.ROOT_CAUSE,
                        tool_name="schema_repair_loop",
                        status="repaired",
                        attempt=1,
                        latency_ms=0.4,
                        fault_injected=FaultMode.CORRUPTED_JSON,
                        schema_repaired=True,
                        repair_steps=repair_steps,
                        input_summary="malformed DiagnosisSchema payload",
                        output_summary=f"repaired via {', '.join(repair_steps)}",
                    )
                )
                self._emit(
                    events,
                    "schema_repaired",
                    "Recovered malformed DiagnosisSchema JSON",
                    agent=AgentRole.ROOT_CAUSE,
                    detail=", ".join(repair_steps),
                    data={"repair_steps": repair_steps},
                )

            root_cause_text = diagnosis_obj.root_cause
            memory.add_semantic("root_cause_anchor", root_cause_text, pinned=True)
            memory.add_semantic("repair_strategy", diagnosis_obj.recommended_strategy, pinned=True)

            # Chaos: OCC state_version_conflict on diagnosis commit
            plan_expected_ver = ledger.version_of("plan")
            if injector.should_inject(FaultMode.STATE_VERSION_CONFLICT, "state_ledger") is not None:
                self._emit(
                    events,
                    "fault_injected",
                    "Injected concurrent OCC version conflict on 'plan'",
                    agent=AgentRole.ROOT_CAUSE,
                    data={"mode": FaultMode.STATE_VERSION_CONFLICT.value, "key": "plan"},
                )
                # Simulate another concurrent specialist updating 'plan' first.
                ledger.commit(
                    {"plan": {**plan, "concurrent_tag": "hotfix-watcher-update"}},
                    actor="ConcurrentWatcher",
                    detail="simulated concurrent specialist update",
                )
                if not resilient:
                    # Naive baseline raises VersionConflictError with no merge recovery.
                    ledger.commit(
                        {"plan": {**plan, "diagnosis_attached": True}},
                        actor=AgentRole.ROOT_CAUSE.value,
                        expected_versions={"plan": plan_expected_ver},
                    )
                new_ver, merged = ledger.commit_with_merge(
                    "plan",
                    {**plan, "diagnosis_attached": True, "defect_class": diagnosis_obj.defect_class},
                    actor=AgentRole.ROOT_CAUSE.value,
                    expected_version=plan_expected_ver,
                    detail="attach diagnosis to shared plan",
                )
                if merged:
                    counters["faults_healed"] += 1
                    self._emit(
                        events,
                        "state_conflict",
                        f"OCC conflict detected & merged on 'plan' (ledger v{new_ver})",
                        agent=AgentRole.ROOT_CAUSE,
                        detail=f"stale expected_v={plan_expected_ver}, resolved cleanly",
                        data={"key": "plan", "stale_version": plan_expected_ver, "ledger_version": new_ver},
                    )

            ledger.commit(
                {"diagnosis": diagnosis_obj.model_dump()},
                actor=AgentRole.ROOT_CAUSE.value,
                detail=f"recorded defect_class={diagnosis_obj.defect_class}",
            )
            msg_diag = AgentMessage(
                sender=AgentRole.ROOT_CAUSE,
                recipient=AgentRole.SYNTHESIZER,
                kind="diagnosis",
                summary=diagnosis_obj.root_cause[:140],
                payload=diagnosis_obj.model_dump(),
            )
            messages.append(msg_diag)
            self._emit(events, "message", msg_diag.summary, agent=AgentRole.ROOT_CAUSE)
            self._emit(events, "agent_completed", "TelemetryRootCauseAgent completed", agent=AgentRole.ROOT_CAUSE)

            # Perform real context compaction once episodic logs have accumulated.
            if resilient:
                compaction_report = memory.compact(budget_tokens=memory_budget_tokens, keep_recent_episodic=1)
                self._emit(
                    events,
                    "memory_compacted",
                    f"Compacted memory: {compaction_report.tokens_before} -> {compaction_report.tokens_after} tokens ({compaction_report.savings_pct}% saved)",
                    agent=AgentRole.SUPERVISOR,
                    detail=f"evicted={compaction_report.items_evicted}, pinned_preserved={compaction_report.pinned_preserved}",
                    data=compaction_report.model_dump(),
                )
            else:
                raw_tokens = memory.active_tokens()
                compaction_report = CompactionReport(
                    budget_tokens=memory_budget_tokens,
                    tokens_before=raw_tokens,
                    tokens_after=raw_tokens,
                    tokens_saved=0,
                    savings_pct=0.0,
                    items_evicted=0,
                    pinned_preserved=len([m for m in memory.active_items() if m.pinned]),
                    semantic_anchors=memory.semantic_anchors(),
                    summary_text="baseline mode: context compaction disabled",
                )

            # --- Stage 3 & 4: Iterative PatchSynthesizer <-> SandboxVerifier loop ---
            previous_feedback = ""
            effective_max_attempts = max_attempts if resilient else 1
            for attempt in range(1, effective_max_attempts + 1):
                attempts_used = attempt
                chk = ledger.create_checkpoint(f"pre_patch_attempt_{attempt}", actor=AgentRole.SUPERVISOR.value)
                self._emit(
                    events,
                    "checkpoint_created",
                    f"Checkpoint {chk.checkpoint_id} saved",
                    agent=AgentRole.SUPERVISOR,
                    data={"checkpoint_id": chk.checkpoint_id, "ledger_version": chk.ledger_version},
                )

                self._emit(
                    events,
                    "agent_started",
                    f"PatchSynthesizerAgent generating candidate (attempt {attempt})",
                    agent=AgentRole.SYNTHESIZER,
                    data={"attempt": attempt},
                )
                inject_reg = injector.should_inject(FaultMode.BAD_PATCH_REGRESSION, "patch_synthesizer") is not None
                if inject_reg:
                    self._emit(
                        events,
                        "fault_injected",
                        f"Injected bad_patch_regression candidate on attempt {attempt}",
                        agent=AgentRole.SYNTHESIZER,
                        data={"mode": FaultMode.BAD_PATCH_REGRESSION.value, "attempt": attempt},
                    )

                patch_obj, used_backend = synthesize_patch(
                    incident,
                    diagnosis_obj,
                    attempt=attempt,
                    inject_regression=inject_reg,
                    llm_breaker=breakers["patch_synthesizer"],
                    previous_feedback=previous_feedback,
                    api_key=self._api_key,
                    provider=self._provider,
                )
                synthesizer_backend = used_backend

                # Validate patch envelope strictly (zero malformed patches slip through).
                patch_obj, _ = validate_and_repair_json(patch_obj.model_dump(), PatchCandidateSchema, max_repairs=2)

                ledger.commit(
                    {"artifact": patch_obj.artifact, "candidate_summary": patch_obj.change_summary},
                    actor=AgentRole.SYNTHESIZER.value,
                    detail=f"staged candidate patch attempt {attempt}",
                )
                self._emit(
                    events,
                    "patch_diff",
                    f"Candidate patch staged (attempt {attempt})",
                    agent=AgentRole.SYNTHESIZER,
                    detail=patch_obj.change_summary,
                    data={"attempt": attempt, "risk_level": patch_obj.risk_level, "artifact_preview": patch_obj.artifact[:240]},
                )
                msg_patch = AgentMessage(
                    sender=AgentRole.SYNTHESIZER,
                    recipient=AgentRole.VERIFIER,
                    kind="patch",
                    summary=patch_obj.change_summary,
                    payload={"attempt": attempt, "risk_level": patch_obj.risk_level, "backend": used_backend},
                    attempt=attempt,
                )
                messages.append(msg_patch)
                self._emit(events, "agent_completed", "PatchSynthesizerAgent completed", agent=AgentRole.SYNTHESIZER)

                # --- Stage 4: SandboxVerifierAgent ---
                self._emit(
                    events,
                    "agent_started",
                    f"SandboxVerifierAgent executing real verification (attempt {attempt})",
                    agent=AgentRole.VERIFIER,
                    data={"attempt": attempt},
                )
                verify_result = self._invoke_with_resilience(
                    tool_name="sandbox_verifier",
                    agent=AgentRole.VERIFIER,
                    attempt_idx=attempt,
                    fn=lambda art=patch_obj.artifact, att=attempt: verifier(art, att),
                    breaker=breakers["sandbox_verifier"],
                    limiter=limiter,
                    injector=injector,
                    events=events,
                    tool_calls=tool_calls,
                    memory=memory,
                    seed=seed,
                    resilient=resilient,
                    input_summary=f"verify attempt {attempt} ({incident.kind.value})",
                    counters=counters,
                )
                verify_result.regression_detected = inject_reg and not verify_result.passed
                verification_history.append(verify_result)
                final_verification = verify_result
                self._emit(
                    events,
                    "verification",
                    f"Verification {'PASSED' if verify_result.passed else 'FAILED'} (attempt {attempt})",
                    agent=AgentRole.VERIFIER,
                    detail=verify_result.summary,
                    latency_ms=verify_result.execution_ms,
                    data={
                        "attempt": attempt,
                        "passed": verify_result.passed,
                        "regression_detected": verify_result.regression_detected,
                        "assertions_passed": sum(1 for a in verify_result.assertions if a.passed),
                        "assertions_total": len(verify_result.assertions),
                    },
                )
                self._emit(events, "agent_completed", "SandboxVerifierAgent completed", agent=AgentRole.VERIFIER)

                if verify_result.passed:
                    final_artifact = patch_obj.artifact
                    resolved = True
                    msg_ver = AgentMessage(
                        sender=AgentRole.VERIFIER,
                        recipient=AgentRole.AUDITOR,
                        kind="verification",
                        summary=verify_result.summary,
                        payload={"passed": True, "attempt": attempt},
                        attempt=attempt,
                    )
                    messages.append(msg_ver)
                    break

                # Verification failed -> Rollback deterministically and retry with concrete evidence!
                previous_feedback = verify_result.summary
                if not resilient:
                    error_summary = f"Patch verification failed (baseline does not rollback/retry): {verify_result.summary}"
                    break

                ledger.rollback(
                    chk.checkpoint_id,
                    actor=AgentRole.VERIFIER.value,
                    reason=verify_result.summary,
                )
                counters["faults_healed"] += 1
                counters["retries"] += 1
                self._emit(
                    events,
                    "rollback_executed",
                    f"Rolled back to {chk.checkpoint_id} after failed verification",
                    agent=AgentRole.VERIFIER,
                    detail=verify_result.summary,
                    data={"checkpoint_id": chk.checkpoint_id, "attempt": attempt},
                )
                msg_rb = AgentMessage(
                    sender=AgentRole.VERIFIER,
                    recipient=AgentRole.SYNTHESIZER,
                    kind="rollback",
                    summary=f"Rejected attempt {attempt}; rolled back to {chk.checkpoint_id}",
                    payload={"feedback": verify_result.summary},
                    attempt=attempt,
                )
                messages.append(msg_rb)

            # --- Stage 5: GuardrailChaosAuditor ---
            self._emit(events, "agent_started", "GuardrailChaosAuditor verifying integrity & policy", agent=AgentRole.AUDITOR)
            chain_valid, chain_err = ledger.verify_audit_chain()
            audit_verdict = audit_patch_and_run(
                incident,
                PatchCandidateSchema(
                    rationale="final audited artifact",
                    artifact=final_artifact,
                    change_summary="audit pass",
                    risk_level="low" if resolved else "high",
                ),
                final_verification or baseline_verification,
                audit_chain_valid=chain_valid,
                occ_conflicts=ledger.conflict_count,
                rollbacks=ledger.rollback_count,
            )
            if not chain_valid:
                error_summary = f"Audit chain integrity failed: {chain_err}"
                resolved = False
            elif not audit_verdict.approved:
                resolved = False
                error_summary = error_summary or audit_verdict.summary

            ledger.commit(
                {"audit_verdict": audit_verdict.model_dump()},
                actor=AgentRole.AUDITOR.value,
                detail=audit_verdict.summary,
            )
            msg_audit = AgentMessage(
                sender=AgentRole.AUDITOR,
                recipient=AgentRole.SUPERVISOR,
                kind="audit",
                summary=audit_verdict.summary,
                payload=audit_verdict.model_dump(),
                attempt=max(1, attempts_used),
            )
            messages.append(msg_audit)
            self._emit(events, "agent_completed", "GuardrailChaosAuditor completed", agent=AgentRole.AUDITOR)

        except (RateLimitError, ToolTimeoutError, SchemaRepairError, VersionConflictError, json.JSONDecodeError, Exception) as exc:
            resolved = False
            error_summary = f"{type(exc).__name__}: {exc}"
            self._emit(
                events,
                "run_failed",
                f"Run failed with unhandled {type(exc).__name__}",
                agent=AgentRole.SUPERVISOR,
                detail=str(exc),
            )

        elapsed_ms = round((time.perf_counter() - t_start) * 1000.0, 3)
        chain_valid_final, _ = ledger.verify_audit_chain()
        breaker_snaps = [b.snapshot() for b in breakers.values()]
        circuit_trips = sum(b.trip_count for b in breakers.values())
        circuit_recoveries = sum(b.recovery_count for b in breakers.values())

        if compaction_report is None:
            raw_tokens = memory.active_tokens()
            compaction_report = CompactionReport(
                budget_tokens=memory_budget_tokens,
                tokens_before=raw_tokens,
                tokens_after=raw_tokens,
                tokens_saved=0,
                savings_pct=0.0,
                items_evicted=0,
                pinned_preserved=len([m for m in memory.active_items() if m.pinned]),
                semantic_anchors=memory.semantic_anchors(),
            )

        metrics = RunMetrics(
            elapsed_ms=elapsed_ms,
            resolved=resolved,
            attempts=attempts_used,
            total_tool_calls=len(tool_calls),
            faults_injected=injector.total_injected(),
            faults_auto_healed=counters["faults_healed"] if resilient else 0,
            retries=counters["retries"],
            schema_repairs=counters["schema_repairs"],
            occ_conflicts=ledger.conflict_count,
            rollbacks=ledger.rollback_count,
            circuit_trips=circuit_trips,
            circuit_recoveries=circuit_recoveries,
            tokens_before_compaction=compaction_report.tokens_before,
            tokens_after_compaction=compaction_report.tokens_after,
            tokens_saved=compaction_report.tokens_saved,
            token_savings_pct=compaction_report.savings_pct,
            ledger_version=ledger.ledger_version,
            audit_chain_valid=chain_valid_final,
            synthesizer_backend=synthesizer_backend,  # type: ignore[arg-type]
        )

        final_event_type = "run_completed" if resolved else "run_failed"
        self._emit(
            events,
            final_event_type,
            f"Run {run_id} {'RESOLVED' if resolved else 'FAILED'} in {elapsed_ms:.2f} ms",
            agent=AgentRole.SUPERVISOR,
            detail=error_summary or f"healed={metrics.faults_auto_healed}/{metrics.faults_injected}, rollbacks={metrics.rollbacks}",
            latency_ms=elapsed_ms,
            data={"resolved": resolved, "elapsed_ms": elapsed_ms},
        )

        return RunTrace(
            run_id=run_id,
            mode=mode,
            status="resolved" if resolved else "failed",
            incident=incident,
            fault_specs=fault_specs,
            started_at=started_at,
            finished_at=utc_now_iso(),
            original_artifact=incident.broken_artifact,
            final_artifact=final_artifact,
            root_cause=root_cause_text,
            baseline_verification=baseline_verification,
            final_verification=final_verification,
            verification_history=verification_history,
            messages=messages,
            tool_calls=tool_calls,
            events=events,
            state_snapshot=ledger.snapshot(),
            checkpoints=ledger.checkpoints(),
            audit_log=ledger.audit_log(),
            circuit_breakers=breaker_snaps,
            compaction_report=compaction_report,
            metrics=metrics,
        )

    async def stream_run(
        self,
        incident: Incident,
        *,
        faults: list[FaultSpec] | None = None,
        mode: Literal["aegismesh", "baseline"] = "aegismesh",
        max_attempts: int = 4,
        memory_budget_tokens: int = 220,
        seed: int = 42,
    ) -> AsyncIterator[TraceEvent]:
        """Run in a worker thread and yield structured TraceEvents live as they fire."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[TraceEvent | None] = asyncio.Queue()

        def _forward(evt: TraceEvent) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, evt)

        runner = AegisOrchestrator(
            on_event=_forward,
            api_key=self._api_key,
            provider=self._provider,
            sleep_enabled=self._sleep_enabled,
        )

        async def _exec() -> RunTrace:
            try:
                return await asyncio.to_thread(
                    runner.run_sync,
                    incident,
                    faults=faults,
                    mode=mode,
                    max_attempts=max_attempts,
                    memory_budget_tokens=memory_budget_tokens,
                    seed=seed,
                )
            finally:
                await queue.put(None)

        task = asyncio.create_task(_exec())
        while True:
            item = await queue.get()
            if item is None:
                break
            yield item
        await task


def run_incident_sync(
    scenario_id: str,
    *,
    fault_modes: list[FaultMode] | None = None,
    mode: Literal["aegismesh", "baseline"] = "aegismesh",
    seed: int = 42,
    custom_artifact: str | None = None,
) -> RunTrace:
    incident = get_scenario(scenario_id)
    if custom_artifact:
        incident.broken_artifact = custom_artifact
    specs = [
        FaultSpec(mode=m, enabled=True, max_triggers=2 if m == FaultMode.RATE_LIMIT_429 else 1)
        for m in (fault_modes or [])
    ]
    return AegisOrchestrator().run_sync(incident, faults=specs, mode=mode, seed=seed)


def run_benchmark(
    *,
    fault_modes: list[FaultMode] | None = None,
    seed: int = 42,
    scenario_ids: list[str] | None = None,
) -> BenchmarkResult:
    """Execute honest paired benchmark comparing naive baseline vs AegisMesh across all 5 scenarios."""
    active_modes = fault_modes if fault_modes is not None else list(DEFAULT_BENCHMARK_FAULTS)
    target_ids = scenario_ids or list(SCENARIOS.keys())
    rows: list[BenchmarkScenarioRow] = []

    for idx, sid in enumerate(target_ids):
        scenario_seed = seed + idx * 17
        incident = get_scenario(sid)
        specs = [
            FaultSpec(
                mode=m,
                enabled=True,
                max_triggers=2 if m == FaultMode.RATE_LIMIT_429 else 1,
                probability=1.0,
            )
            for m in active_modes
        ]

        baseline_trace = AegisOrchestrator().run_sync(
            incident,
            faults=specs,
            mode="baseline",
            seed=scenario_seed,
        )
        aegis_trace = AegisOrchestrator().run_sync(
            incident,
            faults=specs,
            mode="aegismesh",
            seed=scenario_seed,
        )
        base_err = None
        if not baseline_trace.metrics.resolved:
            fail_evts = [e.detail for e in baseline_trace.events if e.event_type == "run_failed" and e.detail]
            base_err = fail_evts[0] if fail_evts else "verification failed"

        rows.append(
            BenchmarkScenarioRow(
                scenario_id=sid,
                title=incident.title,
                fault_modes=[m.value for m in active_modes],
                baseline_resolved=baseline_trace.metrics.resolved,
                aegismesh_resolved=aegis_trace.metrics.resolved,
                baseline_elapsed_ms=baseline_trace.metrics.elapsed_ms,
                aegismesh_elapsed_ms=aegis_trace.metrics.elapsed_ms,
                baseline_error=base_err,
                aegismesh_faults_injected=aegis_trace.metrics.faults_injected,
                aegismesh_faults_healed=aegis_trace.metrics.faults_auto_healed,
                aegismesh_retries=aegis_trace.metrics.retries,
                aegismesh_rollbacks=aegis_trace.metrics.rollbacks,
                aegismesh_occ_conflicts=aegis_trace.metrics.occ_conflicts,
                aegismesh_schema_repairs=aegis_trace.metrics.schema_repairs,
                aegismesh_circuit_trips=aegis_trace.metrics.circuit_trips,
                aegismesh_tokens_saved=aegis_trace.metrics.tokens_saved,
                aegismesh_token_savings_pct=aegis_trace.metrics.token_savings_pct,
                audit_chain_valid=aegis_trace.metrics.audit_chain_valid,
            )
        )

    n = len(rows)
    base_ok = sum(1 for r in rows if r.baseline_resolved)
    aegis_ok = sum(1 for r in rows if r.aegismesh_resolved)
    avg_tok_pct = round(sum(r.aegismesh_token_savings_pct for r in rows) / n, 2) if n else 0.0

    return BenchmarkResult(
        python_version=sys.version.split()[0],
        seed=seed,
        fault_modes=[m.value for m in active_modes],
        total_scenarios=n,
        baseline_resolved_count=base_ok,
        aegismesh_resolved_count=aegis_ok,
        baseline_success_rate_pct=round((base_ok / n) * 100.0, 2) if n else 0.0,
        aegismesh_success_rate_pct=round((aegis_ok / n) * 100.0, 2) if n else 0.0,
        total_faults_injected=sum(r.aegismesh_faults_injected for r in rows),
        total_faults_healed=sum(r.aegismesh_faults_healed for r in rows),
        total_rollbacks=sum(r.aegismesh_rollbacks for r in rows),
        total_occ_conflicts=sum(r.aegismesh_occ_conflicts for r in rows),
        total_schema_repairs=sum(r.aegismesh_schema_repairs for r in rows),
        total_circuit_trips=sum(r.aegismesh_circuit_trips for r in rows),
        avg_token_savings_pct=avg_tok_pct,
        baseline_total_ms=round(sum(r.baseline_elapsed_ms for r in rows), 3),
        aegismesh_total_ms=round(sum(r.aegismesh_elapsed_ms for r in rows), 3),
        all_audit_chains_valid=all(r.audit_chain_valid for r in rows),
        rows=rows,
    )
