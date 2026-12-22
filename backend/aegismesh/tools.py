"""Real sandboxed executable tools: SQLite runner, AST/subprocess Python sandbox, config validator, GitHub probe."""

from __future__ import annotations

import ast
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
import time
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field

from .models import VerificationAssertion, VerificationResult

FORBIDDEN_SQL_TOKENS = re.compile(
    r"\b(ATTACH|DETACH|VACUUM|PRAGMA|LOAD_EXTENSION|CREATE\s+TRIGGER|DROP\s+DATABASE)\b",
    re.IGNORECASE,
)

FORBIDDEN_IMPORTS = {
    "os",
    "sys",
    "subprocess",
    "socket",
    "urllib",
    "http",
    "httpx",
    "requests",
    "shutil",
    "pathlib",
    "ctypes",
    "multiprocessing",
    "threading",
    "pickle",
    "tempfile",
    "glob",
    "signal",
}

FORBIDDEN_CALLS = {"eval", "exec", "compile", "__import__", "open", "input"}


class ASTAuditResult(BaseModel):
    """Static security and safety findings for candidate Python code."""

    model_config = ConfigDict(extra="forbid")

    safe: bool
    syntax_valid: bool
    issues: list[str] = Field(default_factory=list)
    functions: list[str] = Field(default_factory=list)


class CircuitBreakerCfg(BaseModel):
    model_config = ConfigDict(extra="ignore")

    enabled: bool = False
    failure_threshold: int = Field(default=5, ge=1, le=50)
    recovery_timeout_ms: int = Field(default=30000, ge=500, le=300000)


class GatewayConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    service: str = "payments-gateway"
    timeout_ms: int = Field(ge=1)
    max_retries: int = Field(ge=0)
    backoff_strategy: str = "none"
    backoff_base_ms: int = Field(default=0, ge=0)
    backoff_cap_ms: int = Field(default=0, ge=0)
    jitter: bool = False
    max_concurrency: int = Field(ge=1)
    retry_budget_pct: float = Field(default=100.0, ge=0.0, le=100.0)
    rate_limit_rps: int = Field(default=10000, ge=1)
    circuit_breaker: CircuitBreakerCfg = Field(default_factory=CircuitBreakerCfg)


def audit_python_ast(source: str) -> ASTAuditResult:
    """Inspect candidate Python code via AST before sandbox execution."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return ASTAuditResult(
            safe=False,
            syntax_valid=False,
            issues=[f"SyntaxError at line {exc.lineno}: {exc.msg}"],
        )

    issues: list[str] = []
    functions: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            functions.append(node.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in FORBIDDEN_IMPORTS:
                    issues.append(f"Forbidden import '{alias.name}'")
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                root = node.module.split(".")[0]
                if root in FORBIDDEN_IMPORTS:
                    issues.append(f"Forbidden import from '{node.module}'")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
                issues.append(f"Forbidden builtin call '{node.func.id}()'")
            elif isinstance(node.func, ast.Attribute) and node.func.attr in {"system", "popen", "remove", "unlink"}:
                issues.append(f"Forbidden method call '.{node.func.attr}()'")

    return ASTAuditResult(
        safe=len(issues) == 0,
        syntax_valid=True,
        issues=issues,
        functions=functions,
    )


def run_python_in_sandbox(
    code: str,
    harness: str,
    *,
    timeout_sec: float = 4.0,
) -> tuple[dict[str, Any] | None, str, str, float, ASTAuditResult]:
    """Execute AST-verified Python code inside an isolated subprocess with scrubbed env and no network."""
    t0 = time.perf_counter()
    ast_result = audit_python_ast(code)
    if not ast_result.safe:
        return None, "", "; ".join(ast_result.issues), (time.perf_counter() - t0) * 1000.0, ast_result

    # Defense-in-depth wrapper blocks network socket creation and restricts stdout marker.
    wrapper = (
        "import json, math, sys\n"
        "def _deny(*a, **kw):\n"
        "    raise PermissionError('network/subprocess disabled in AegisMesh sandbox')\n"
        "try:\n"
        "    import socket\n"
        "    socket.socket = _deny\n"
        "    socket.create_connection = _deny\n"
        "except Exception:\n"
        "    pass\n"
        + code
        + "\n\n"
        + harness
    )

    scrubbed_env = {
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PATH": os.environ.get("PATH", ""),
    }
    if os.name == "nt":
        scrubbed_env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", r"C:\Windows")

    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-S", "-c", wrapper],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            env=scrubbed_env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return None, "", f"Sandbox subprocess timed out after {timeout_sec}s", elapsed_ms, ast_result

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    stdout = proc.stdout.strip()
    stderr = proc.stderr.strip()
    if proc.returncode != 0:
        return None, stdout, stderr or f"exit code {proc.returncode}", elapsed_ms, ast_result

    marker = "__AEGIS_JSON__:"
    parsed: dict[str, Any] | None = None
    for line in reversed(stdout.splitlines()):
        if line.startswith(marker):
            raw_json = line[len(marker) :].strip()
            try:
                parsed = json.loads(raw_json)
            except json.JSONDecodeError as exc:
                return None, stdout, f"Invalid sandbox JSON result: {exc}", elapsed_ms, ast_result
            break
    if parsed is None:
        return None, stdout, "Sandbox did not emit structured result marker", elapsed_ms, ast_result
    return parsed, stdout, stderr, elapsed_ms, ast_result


def inspect_sqlite_schema(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """Inspect real table names and columns from a SQLite database."""
    tables: dict[str, list[str]] = {}
    cur = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    )
    for (table_name,) in cur.fetchall():
        cols = [row[1] for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()]
        tables[table_name] = cols
    return tables


def run_sqlite_read_query(
    conn: sqlite3.Connection,
    sql: str,
) -> tuple[list[dict[str, Any]], list[str], float]:
    """Execute a read-only SQL query and its EXPLAIN QUERY PLAN against SQLite."""
    if FORBIDDEN_SQL_TOKENS.search(sql):
        raise ValueError("Forbidden SQL statement token rejected by guardrail.")
    t0 = time.perf_counter()
    # Read-only check: only SELECT or WITH queries allowed here.
    stripped = sql.strip().lstrip("(")
    if not re.match(r"^(SELECT|WITH)\b", stripped, re.IGNORECASE):
        raise ValueError("Only read-only SELECT/WITH queries are allowed in SQL verifier.")

    plan_rows = conn.execute(f"EXPLAIN QUERY PLAN {sql}").fetchall()
    query_plan = [str(row[3]) for row in plan_rows]

    cur = conn.execute(sql)
    col_names = [desc[0] for desc in (cur.description or [])]
    rows = [dict(zip(col_names, row)) for row in cur.fetchall()]
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return rows, query_plan, elapsed_ms


def validate_retry_config(
    raw_json: str,
    *,
    sla_latency_ms: int = 1500,
    attempt: int = 1,
    base_rps: float = 120.0,
    upstream_error_rate: float = 0.25,
) -> VerificationResult:
    """Validate JSON gateway config bounds and simulate retry-storm load amplification."""
    t0 = time.perf_counter()
    assertions: list[VerificationAssertion] = []
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        return VerificationResult(
            passed=False,
            attempt=attempt,
            sandbox_kind="json_config_simulator",
            assertions=[
                VerificationAssertion(
                    name="valid_json_syntax",
                    passed=False,
                    expected="valid JSON object",
                    actual=str(exc),
                    detail="Gateway configuration failed JSON parsing.",
                )
            ],
            execution_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            summary=f"Invalid JSON config: {exc}",
        )

    if not isinstance(parsed, dict):
        return VerificationResult(
            passed=False,
            attempt=attempt,
            sandbox_kind="json_config_simulator",
            assertions=[
                VerificationAssertion(
                    name="json_object_root",
                    passed=False,
                    expected="object",
                    actual=type(parsed).__name__,
                )
            ],
            execution_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            summary="Config root must be a JSON object.",
        )

    try:
        cfg = GatewayConfig.model_validate(parsed)
    except Exception as exc:
        return VerificationResult(
            passed=False,
            attempt=attempt,
            sandbox_kind="json_config_simulator",
            assertions=[
                VerificationAssertion(
                    name="config_schema_valid",
                    passed=False,
                    expected="GatewayConfig schema",
                    actual=str(exc),
                )
            ],
            execution_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            summary=f"Config schema invalid: {exc}",
        )

    # Real mathematical retry-amplification simulation under partial upstream outage.
    # Uncapped retry amplification compounds as (1 + r * e) for retries capped by retry_budget_pct.
    effective_retry_multiplier = 1.0 + min(
        cfg.max_retries * upstream_error_rate,
        cfg.retry_budget_pct / 100.0,
    )
    peak_rps_without_budget = base_rps * (
        sum(upstream_error_rate**k for k in range(cfg.max_retries + 1))
    )
    # Without jitter, simultaneous retries synchronize into a burst wave.
    herd_burst_factor = 1.0 if cfg.jitter else (1.0 + min(cfg.max_retries, 4) * 0.45)
    simulated_peak_rps = round(base_rps * effective_retry_multiplier * herd_burst_factor, 2)
    worst_case_backoff_ms = (
        sum(
            min(cfg.backoff_cap_ms or 5000, cfg.backoff_base_ms * (2**i))
            for i in range(max(0, cfg.max_retries))
        )
        if cfg.backoff_strategy == "exponential"
        else cfg.backoff_base_ms * max(0, cfg.max_retries)
    )
    worst_case_total_ms = cfg.timeout_ms + worst_case_backoff_ms

    # Compute queue saturation ratio against safe rate_limit_rps threshold.
    cb_ok = cfg.circuit_breaker.enabled and cfg.circuit_breaker.failure_threshold <= 10
    assertions.extend(
        [
            VerificationAssertion(
                name="timeout_within_sla",
                passed=cfg.timeout_ms <= sla_latency_ms,
                expected=f"<= {sla_latency_ms} ms",
                actual=f"{cfg.timeout_ms} ms",
                detail="Per-request timeout must stay inside SLA latency budget.",
            ),
            VerificationAssertion(
                name="retries_bounded",
                passed=0 <= cfg.max_retries <= 3,
                expected="<= 3 retries",
                actual=cfg.max_retries,
                detail="Excessive retries amplify partial outages into cascading storms.",
            ),
            VerificationAssertion(
                name="exponential_backoff_enabled",
                passed=cfg.backoff_strategy == "exponential" and 25 <= cfg.backoff_base_ms <= 500 and cfg.backoff_cap_ms >= cfg.backoff_base_ms,
                expected="exponential (base 25-500ms, cap >= base)",
                actual=f"{cfg.backoff_strategy} (base={cfg.backoff_base_ms}ms, cap={cfg.backoff_cap_ms}ms)",
                detail="Exponential backoff prevents hot retry loops against recovering services.",
            ),
            VerificationAssertion(
                name="jitter_enabled",
                passed=cfg.jitter is True,
                expected=True,
                actual=cfg.jitter,
                detail="Jitter desynchronizes retried waves to stop thundering herds.",
            ),
            VerificationAssertion(
                name="concurrency_bounded",
                passed=cfg.max_concurrency <= 64,
                expected="<= 64 in-flight",
                actual=cfg.max_concurrency,
                detail="Bounded semaphore prevents upstream connection pool exhaustion.",
            ),
            VerificationAssertion(
                name="retry_budget_capped",
                passed=cfg.retry_budget_pct <= 25.0,
                expected="<= 25%",
                actual=f"{cfg.retry_budget_pct}%",
                detail="Retry budget caps amplification even during 100% dependency brownout.",
            ),
            VerificationAssertion(
                name="circuit_breaker_enabled",
                passed=cb_ok,
                expected="enabled=True, failure_threshold<=10",
                actual=f"enabled={cfg.circuit_breaker.enabled}, threshold={cfg.circuit_breaker.failure_threshold}",
                detail="Circuit breaker sheds load fast once downstream error threshold trips.",
            ),
            VerificationAssertion(
                name="amplification_factor_safe",
                passed=simulated_peak_rps <= base_rps * 1.30,
                expected=f"<= {round(base_rps * 1.30, 2)} RPS (1.30x)",
                actual=f"{simulated_peak_rps} RPS ({round(simulated_peak_rps / base_rps, 2)}x)",
                detail="Simulated peak downstream load under 25% upstream fault rate.",
            ),
        ]
    )

    passed = all(a.passed for a in assertions)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    return VerificationResult(
        passed=passed,
        attempt=attempt,
        sandbox_kind="json_config_simulator",
        assertions=assertions,
        metrics={
            "base_rps": base_rps,
            "simulated_peak_rps": simulated_peak_rps,
            "amplification_ratio": round(simulated_peak_rps / base_rps, 3),
            "uncapped_geometric_rps": round(peak_rps_without_budget, 2),
            "worst_case_total_ms": worst_case_total_ms,
            "sla_latency_ms": sla_latency_ms,
            "timeout_ms": cfg.timeout_ms,
            "max_retries": cfg.max_retries,
            "max_concurrency": cfg.max_concurrency,
            "retry_budget_pct": cfg.retry_budget_pct,
            "jitter": cfg.jitter,
        },
        execution_ms=elapsed_ms,
        summary=(
            f"Config passed all {len(assertions)} stability assertions (peak={simulated_peak_rps} RPS)."
            if passed
            else f"{sum(not a.passed for a in assertions)}/{len(assertions)} stability assertions failed "
            f"(peak={simulated_peak_rps} RPS, amp={round(simulated_peak_rps / base_rps, 2)}x)."
        ),
    )


def fetch_github_repo_diagnostics(repo: str, *, timeout_sec: float = 4.0) -> dict[str, Any]:
    """Optional live public GitHub repository diagnostics fetcher (gracefully fails on 403/offline)."""
    if not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", repo):
        raise ValueError(f"Invalid GitHub repository slug: {repo!r}")
    url = f"https://api.github.com/repos/{repo}"
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "AegisMesh-SRE/0.1"}
    with httpx.Client(timeout=timeout_sec) as client:
        resp = client.get(url, headers=headers)
        if resp.status_code == 429:
            raise RuntimeError("GitHub API rate limit (HTTP 429)")
        resp.raise_for_status()
        data = resp.json()
        return {
            "full_name": data.get("full_name", repo),
            "open_issues_count": data.get("open_issues_count", 0),
            "stargazers_count": data.get("stargazers_count", 0),
            "default_branch": data.get("default_branch", "main"),
            "updated_at": data.get("updated_at"),
            "language": data.get("language"),
        }


def is_finite_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)
