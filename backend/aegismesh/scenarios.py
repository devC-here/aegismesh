"""Five real executable production incident scenarios + custom SQL/JSON incident builder."""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Callable

from .models import Incident, IncidentKind, ScenarioSummary, VerificationAssertion, VerificationResult
from .tools import (
    FORBIDDEN_SQL_TOKENS,
    audit_python_ast,
    inspect_sqlite_schema,
    is_finite_number,
    run_python_in_sandbox,
    run_sqlite_read_query,
    validate_retry_config,
)


def build_revenue_db() -> sqlite3.Connection:
    """Create a real SQLite DB exhibiting many-to-many join fanout across items and refunds."""
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE orders (
            order_id INTEGER PRIMARY KEY,
            region TEXT NOT NULL,
            status TEXT NOT NULL,
            order_date TEXT NOT NULL
        );
        CREATE TABLE order_items (
            item_id INTEGER PRIMARY KEY,
            order_id INTEGER NOT NULL,
            sku TEXT NOT NULL,
            qty INTEGER NOT NULL,
            unit_price REAL NOT NULL,
            FOREIGN KEY(order_id) REFERENCES orders(order_id)
        );
        CREATE TABLE refunds (
            refund_id INTEGER PRIMARY KEY,
            order_id INTEGER NOT NULL,
            amount REAL NOT NULL,
            reason TEXT NOT NULL,
            FOREIGN KEY(order_id) REFERENCES orders(order_id)
        );

        INSERT INTO orders VALUES
            (101, 'us-east', 'completed', '2026-12-01'),
            (102, 'us-east', 'completed', '2026-12-02'),
            (103, 'eu-west', 'completed', '2026-12-02'),
            (104, 'eu-west', 'cancelled', '2026-12-03'),
            (105, 'ap-south', 'completed', '2026-12-04'),
            (106, 'ap-south', 'completed', '2026-12-05');

        -- Order 101 has 2 items AND 2 refunds -> 4x cartesian fanout on naive JOIN!
        INSERT INTO order_items VALUES
            (1, 101, 'PRO-PLAN', 1, 120.00),
            (2, 101, 'ADDON-LOG', 2, 30.00),
            (3, 102, 'TEAM-SEAT', 3, 50.00),
            (4, 103, 'PRO-PLAN', 2, 100.00),
            (5, 103, 'SUPPORT', 1, 40.00),
            (6, 104, 'PRO-PLAN', 1, 500.00),
            (7, 105, 'ENTERPRISE', 1, 400.00),
            (8, 105, 'AUDIT-PACK', 1, 100.00),
            (9, 106, 'TEAM-SEAT', 2, 75.00);

        INSERT INTO refunds VALUES
            (1, 101, 20.00, 'promo_adj'),
            (2, 101, 10.00, 'partial_credit'),
            (3, 103, 40.00, 'addon_return'),
            (4, 105, 50.00, 'sla_credit'),
            (5, 105, 25.00, 'tax_rounding');
        """
    )
    return conn


def _ground_truth_revenue(conn: sqlite3.Connection) -> tuple[dict[str, dict[str, float]], float]:
    """Compute exact ground-truth regional gross, refunds, and net directly from base tables."""
    gross_rows = conn.execute(
        """
        SELECT o.region, SUM(oi.qty * oi.unit_price) AS gross
        FROM orders o
        JOIN order_items oi ON oi.order_id = o.order_id
        WHERE o.status != 'cancelled'
        GROUP BY o.region
        """
    ).fetchall()
    refund_rows = conn.execute(
        """
        SELECT o.region, SUM(r.amount) AS refunds
        FROM orders o
        JOIN refunds r ON r.order_id = o.order_id
        WHERE o.status != 'cancelled'
        GROUP BY o.region
        """
    ).fetchall()
    gross_map = {r: float(g) for r, g in gross_rows}
    ref_map = {r: float(x) for r, x in refund_rows}
    regions = sorted(set(gross_map) | set(ref_map))
    truth: dict[str, dict[str, float]] = {}
    total_net = 0.0
    for reg in regions:
        gross = round(gross_map.get(reg, 0.0), 2)
        refunds = round(ref_map.get(reg, 0.0), 2)
        net = round(gross - refunds, 2)
        truth[reg] = {"gross_revenue": gross, "refund_total": refunds, "net_revenue": net}
        total_net += net
    return truth, round(total_net, 2)


def verify_sql_fanout_revenue(artifact: str, attempt: int = 1) -> VerificationResult:
    t0 = time.perf_counter()
    conn = build_revenue_db()
    try:
        truth, truth_total_net = _ground_truth_revenue(conn)
        try:
            rows, plan, query_ms = run_sqlite_read_query(conn, artifact)
        except Exception as exc:
            return VerificationResult(
                passed=False,
                attempt=attempt,
                sandbox_kind="sqlite_relational_verifier",
                assertions=[
                    VerificationAssertion(
                        name="sql_executes_cleanly",
                        passed=False,
                        expected="valid SELECT/WITH query",
                        actual=str(exc),
                    )
                ],
                execution_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                summary=f"SQL execution failed: {exc}",
            )

        by_region: dict[str, dict[str, float]] = {}
        for row in rows:
            lowered = {k.lower(): v for k, v in row.items()}
            region = str(lowered.get("region", ""))
            if not region:
                continue
            by_region[region] = {
                "gross_revenue": round(float(lowered.get("gross_revenue", 0.0) or 0.0), 2),
                "refund_total": round(float(lowered.get("refund_total", 0.0) or 0.0), 2),
                "net_revenue": round(float(lowered.get("net_revenue", 0.0) or 0.0), 2),
            }

        actual_total_net = round(sum(v["net_revenue"] for v in by_region.values()), 2)
        actual_regions = sorted(by_region.keys())
        expected_regions = sorted(truth.keys())
        region_matches = {
            reg: by_region.get(reg) == truth[reg] for reg in expected_regions
        }
        all_regions_exact = all(region_matches.values()) and actual_regions == expected_regions

        assertions = [
            VerificationAssertion(
                name="sql_executes_cleanly",
                passed=True,
                expected="0 errors",
                actual=f"{len(rows)} row(s) in {query_ms:.2f}ms",
            ),
            VerificationAssertion(
                name="cancelled_orders_excluded_and_regions_exact",
                passed=actual_regions == expected_regions,
                expected=expected_regions,
                actual=actual_regions,
                detail="Must cover all active regions with zero duplicate rows.",
            ),
            VerificationAssertion(
                name="regional_gross_refund_net_match_truth",
                passed=all_regions_exact,
                expected=truth,
                actual=by_region,
                detail="Pre-aggregated CTEs prevent cartesian item*refund fanout.",
            ),
            VerificationAssertion(
                name="total_net_revenue_exact",
                passed=abs(actual_total_net - truth_total_net) < 1e-6,
                expected=truth_total_net,
                actual=actual_total_net,
                detail=f"Inflation delta: {round(actual_total_net - truth_total_net, 2)}",
            ),
        ]
        passed = all(a.passed for a in assertions)
        return VerificationResult(
            passed=passed,
            attempt=attempt,
            sandbox_kind="sqlite_relational_verifier",
            assertions=assertions,
            metrics={
                "expected_total_net": truth_total_net,
                "actual_total_net": actual_total_net,
                "inflation_delta": round(actual_total_net - truth_total_net, 2),
                "expected_by_region": truth,
                "actual_by_region": by_region,
                "row_count": len(rows),
                "schema_tables": inspect_sqlite_schema(conn),
            },
            query_plan=plan,
            execution_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            summary=(
                f"SQL verified exact net revenue ${actual_total_net:.2f} across {len(rows)} regions."
                if passed
                else f"Revenue mismatch: got ${actual_total_net:.2f}, expected ${truth_total_net:.2f} "
                f"(delta {actual_total_net - truth_total_net:+.2f})."
            ),
        )
    finally:
        conn.close()


# ETL NaN / schema drift fixture
ETL_INPUT_ROWS = [
    {"txn_id": "t1", "region": "us-east", "amount": 120.5, "qty": 2},
    {"txn_id": "t2", "region": "us-east", "amount_usd": "45.00", "qty": "1"},  # schema drift + str numbers
    {"txn_id": "t3", "region": "eu-west", "amount": "NaN", "qty": 3},  # poisoned NaN string
    {"txn_id": "t4", "region": "eu-west", "amount": None, "qty": 2},  # null amount
    {"txn_id": "t5", "region": "ap-south", "amount": 80.25, "qty": None},  # null qty
    {"txn_id": "t6", "region": "ap-south", "amount": "inf", "qty": 1},  # poisoned infinity
    {"txn_id": "t7", "region": "eu-west", "amount": 60.0, "qty": 2},
    {"txn_id": "t8", "region": "us-east", "amount": -15.0, "qty": 1},  # negative invalid charge
]


def verify_etl_nan_drift(artifact: str, attempt: int = 1) -> VerificationResult:
    harness = f"""
rows = json.loads({json.dumps(json.dumps(ETL_INPUT_ROWS))})
out = transform_transactions(rows)
print("__AEGIS_JSON__:" + json.dumps(out, allow_nan=True))
"""
    payload, stdout, stderr, exec_ms, ast_res = run_python_in_sandbox(artifact, harness)
    assertions: list[VerificationAssertion] = [
        VerificationAssertion(
            name="ast_safety_check",
            passed=ast_res.safe,
            expected="zero forbidden imports/calls",
            actual="safe" if ast_res.safe else "; ".join(ast_res.issues),
        )
    ]
    if payload is None:
        assertions.append(
            VerificationAssertion(
                name="sandbox_execution",
                passed=False,
                expected="valid JSON result",
                actual=stderr or "execution failed",
            )
        )
        return VerificationResult(
            passed=False,
            attempt=attempt,
            sandbox_kind="python_ast_subprocess_sandbox",
            assertions=assertions,
            stdout=stdout,
            stderr=stderr,
            execution_ms=round(exec_ms, 3),
            summary=f"ETL sandbox run failed: {stderr}",
        )

    expected_valid_count = 4  # t1 (241.0), t2 (45.0), t5 (80.25 with default qty=1), t7 (120.0)
    expected_total = 486.25
    expected_dropped = 4  # t3 NaN, t4 None amount, t6 Inf, t8 negative amount
    expected_regions = {"us-east": 286.0, "eu-west": 120.0, "ap-south": 80.25}

    total_val = payload.get("total_revenue")
    valid_count = payload.get("valid_count")
    dropped_count = payload.get("dropped_count")
    by_region = payload.get("by_region") if isinstance(payload.get("by_region"), dict) else {}

    no_nan = is_finite_number(total_val) and all(is_finite_number(v) for v in by_region.values())
    rounded_regions = {k: round(float(v), 2) for k, v in by_region.items() if is_finite_number(v)}

    assertions.extend(
        [
            VerificationAssertion(
                name="sandbox_execution",
                passed=True,
                expected="exit code 0",
                actual=f"ok ({exec_ms:.1f}ms)",
            ),
            VerificationAssertion(
                name="zero_nan_or_inf_outputs",
                passed=no_nan,
                expected="all numeric outputs finite",
                actual={"total_revenue": total_val, "by_region": by_region},
                detail="NaN/Inf contamination breaks downstream BI dashboards.",
            ),
            VerificationAssertion(
                name="schema_drift_and_sanitization_counts",
                passed=valid_count == expected_valid_count and dropped_count == expected_dropped,
                expected={"valid_count": expected_valid_count, "dropped_count": expected_dropped},
                actual={"valid_count": valid_count, "dropped_count": dropped_count},
                detail="Must normalize drifted key 'amount_usd' and drop poisoned rows.",
            ),
            VerificationAssertion(
                name="expected_revenue_and_regions_exact",
                passed=(
                    is_finite_number(total_val)
                    and abs(float(total_val) - expected_total) < 1e-6
                    and rounded_regions == expected_regions
                ),
                expected={"total_revenue": expected_total, "by_region": expected_regions},
                actual={"total_revenue": total_val, "by_region": rounded_regions},
            ),
        ]
    )
    passed = all(a.passed for a in assertions)
    return VerificationResult(
        passed=passed,
        attempt=attempt,
        sandbox_kind="python_ast_subprocess_sandbox",
        assertions=assertions,
        metrics={
            "expected_total_revenue": expected_total,
            "actual_total_revenue": total_val,
            "expected_valid_count": expected_valid_count,
            "actual_valid_count": valid_count,
            "expected_dropped_count": expected_dropped,
            "actual_dropped_count": dropped_count,
            "by_region": by_region,
        },
        stdout=stdout,
        stderr=stderr,
        execution_ms=round(exec_ms, 3),
        summary=(
            f"ETL sandbox verified ${expected_total:.2f} with zero NaN/Inf across {valid_count} valid rows."
            if passed
            else f"ETL verification failed: total={total_val}, valid={valid_count}, dropped={dropped_count}."
        ),
    )


def verify_retry_storm_config(artifact: str, attempt: int = 1, sla_latency_ms: int = 1500) -> VerificationResult:
    return validate_retry_config(artifact, sla_latency_ms=sla_latency_ms, attempt=attempt)


def verify_inventory_occ_race(artifact: str, attempt: int = 1) -> VerificationResult:
    """Execute candidate SQL deduction statement across 12 interleaved checkout attempts on 5 units."""
    t0 = time.perf_counter()
    conn = sqlite3.connect(":memory:")
    try:
        conn.executescript(
            """
            CREATE TABLE inventory (
                sku TEXT PRIMARY KEY,
                stock INTEGER NOT NULL,
                version INTEGER NOT NULL
            );
            INSERT INTO inventory VALUES ('SKU-PRO-9', 5, 1);
            """
        )

        # Reject obviously unsafe DDL/ATTACH tokens.
        if FORBIDDEN_SQL_TOKENS.search(artifact):
            return VerificationResult(
                passed=False,
                attempt=attempt,
                sandbox_kind="sqlite_concurrency_verifier",
                assertions=[
                    VerificationAssertion(
                        name="sql_safety_guard",
                        passed=False,
                        expected="safe UPDATE statement",
                        actual="forbidden token detected",
                    )
                ],
                execution_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                summary="Forbidden SQL token in inventory update.",
            )

        sql = artifact.strip().rstrip(";")
        lowered = sql.lower()
        uses_named_version = ":expected_version" in lowered
        uses_stock_guard = "stock >=" in lowered or "stock>=" in lowered
        uses_version_bump = "version = version + 1" in lowered or "version=version+1" in lowered

        initial_stock = 5
        total_attempts = 12
        accepted = 0
        rejected = 0
        stale_conflicts = 0
        errors: list[str] = []

        # Deterministic interleaved simulation:
        # Attempt 3 and 7 present a stale expected_version snapshot to test OCC rejection.
        for i in range(total_attempts):
            row = conn.execute(
                "SELECT stock, version FROM inventory WHERE sku = 'SKU-PRO-9'"
            ).fetchone()
            assert row is not None
            current_stock, current_ver = row
            presented_ver = max(1, current_ver - 1) if i in (2, 6) else current_ver

            try:
                if uses_named_version:
                    cur = conn.execute(
                        sql,
                        {
                            "qty": 1,
                            "sku": "SKU-PRO-9",
                            "expected_version": presented_ver,
                        },
                    )
                else:
                    cur = conn.execute(sql, {"qty": 1, "sku": "SKU-PRO-9"})
                if cur.rowcount == 1:
                    accepted += 1
                else:
                    if i in (2, 6) and current_stock > 0:
                        stale_conflicts += 1
                    rejected += 1
            except Exception as exc:
                errors.append(str(exc))
                rejected += 1

        final_stock, final_version = conn.execute(
            "SELECT stock, version FROM inventory WHERE sku = 'SKU-PRO-9'"
        ).fetchone()
        expected_version = 1 + initial_stock

        assertions = [
            VerificationAssertion(
                name="sql_update_executes_without_error",
                passed=len(errors) == 0,
                expected="0 SQL errors",
                actual=errors[0] if errors else "ok",
            ),
            VerificationAssertion(
                name="no_negative_oversell",
                passed=final_stock == 0,
                expected=0,
                actual=final_stock,
                detail="Atomic conditional WHERE stock >= :qty prevents negative stock.",
            ),
            VerificationAssertion(
                name="exact_accepted_orders_match_stock",
                passed=accepted == initial_stock and rejected == total_attempts - initial_stock,
                expected={"accepted": initial_stock, "rejected": total_attempts - initial_stock},
                actual={"accepted": accepted, "rejected": rejected},
            ),
            VerificationAssertion(
                name="occ_version_guard_and_monotonic_bump",
                passed=uses_named_version and uses_stock_guard and uses_version_bump and final_version == expected_version and stale_conflicts >= 1,
                expected=f"atomic version guard + bump to v{expected_version} + stale rejected",
                actual=f"version_guard={uses_named_version}, stock_guard={uses_stock_guard}, version_bump={uses_version_bump}, final_v={final_version}, stale_rejected={stale_conflicts}",
            ),
        ]
        passed = all(a.passed for a in assertions)
        return VerificationResult(
            passed=passed,
            attempt=attempt,
            sandbox_kind="sqlite_concurrency_verifier",
            assertions=assertions,
            metrics={
                "initial_stock": initial_stock,
                "total_checkout_attempts": total_attempts,
                "accepted_orders": accepted,
                "rejected_orders": rejected,
                "stale_occ_conflicts_rejected": stale_conflicts,
                "final_stock": final_stock,
                "final_version": final_version,
            },
            execution_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            summary=(
                f"Inventory OCC verified: final_stock={final_stock}, accepted={accepted}/{total_attempts}, stale_rejected={stale_conflicts}."
                if passed
                else f"Inventory race detected: final_stock={final_stock}, accepted={accepted}/{total_attempts}, final_v={final_version}."
            ),
        )
    finally:
        conn.close()


# Pagination dataset with duplicate timestamps right on page boundaries (page_size=4)
PAGINATION_EVENTS = [
    {"id": 101, "ts": "2026-12-01T10:00:00Z", "event": "signup"},
    {"id": 102, "ts": "2026-12-01T10:01:00Z", "event": "login"},
    {"id": 103, "ts": "2026-12-01T10:02:00Z", "event": "view"},
    {"id": 104, "ts": "2026-12-01T10:02:00Z", "event": "cart"},   # page 1 boundary dup ts
    {"id": 105, "ts": "2026-12-01T10:02:00Z", "event": "promo"},  # dropped by ts-only cursor!
    {"id": 106, "ts": "2026-12-01T10:02:00Z", "event": "addr"},   # dropped by ts-only cursor!
    {"id": 107, "ts": "2026-12-01T10:03:00Z", "event": "pay"},
    {"id": 108, "ts": "2026-12-01T10:04:00Z", "event": "ack"},    # page 2 boundary dup ts
    {"id": 109, "ts": "2026-12-01T10:04:00Z", "event": "email"},  # dropped by ts-only cursor!
    {"id": 110, "ts": "2026-12-01T10:05:00Z", "event": "ship"},
    {"id": 111, "ts": "2026-12-01T10:06:00Z", "event": "track"},
    {"id": 112, "ts": "2026-12-01T10:06:00Z", "event": "ping"},
    {"id": 113, "ts": "2026-12-01T10:06:00Z", "event": "deliver"},
    {"id": 114, "ts": "2026-12-01T10:07:00Z", "event": "review"},
]


def verify_pagination_cursor_bug(artifact: str, attempt: int = 1) -> VerificationResult:
    harness = f"""
events = json.loads({json.dumps(json.dumps(PAGINATION_EVENTS))})
collected = []
cursor = None
pages = 0
while pages < 20:
    batch, cursor = fetch_page(events, cursor, page_size=4)
    pages += 1
    if not batch:
        break
    collected.extend([row["id"] for row in batch])
    if cursor is None:
        break
print("__AEGIS_JSON__:" + json.dumps({{"collected_ids": collected, "pages": pages}}))
"""
    payload, stdout, stderr, exec_ms, ast_res = run_python_in_sandbox(artifact, harness)
    assertions: list[VerificationAssertion] = [
        VerificationAssertion(
            name="ast_safety_check",
            passed=ast_res.safe,
            expected="zero forbidden imports/calls",
            actual="safe" if ast_res.safe else "; ".join(ast_res.issues),
        )
    ]
    if payload is None:
        assertions.append(
            VerificationAssertion(
                name="sandbox_execution",
                passed=False,
                expected="exit code 0",
                actual=stderr or "execution failed",
            )
        )
        return VerificationResult(
            passed=False,
            attempt=attempt,
            sandbox_kind="python_ast_subprocess_sandbox",
            assertions=assertions,
            stdout=stdout,
            stderr=stderr,
            execution_ms=round(exec_ms, 3),
            summary=f"Pagination sandbox run failed: {stderr}",
        )

    expected_ids = [e["id"] for e in PAGINATION_EVENTS]
    collected_ids = list(payload.get("collected_ids", []))
    dropped = [eid for eid in expected_ids if eid not in collected_ids]
    dups = len(collected_ids) - len(set(collected_ids))

    assertions.extend(
        [
            VerificationAssertion(
                name="zero_dropped_boundary_records",
                passed=len(dropped) == 0,
                expected=[],
                actual=dropped,
                detail="Composite cursor (ts, id) prevents losing duplicate-timestamp boundary rows.",
            ),
            VerificationAssertion(
                name="zero_duplicate_records",
                passed=dups == 0,
                expected=0,
                actual=dups,
            ),
            VerificationAssertion(
                name="exact_deterministic_order",
                passed=collected_ids == expected_ids,
                expected=expected_ids,
                actual=collected_ids,
            ),
        ]
    )
    passed = all(a.passed for a in assertions)
    return VerificationResult(
        passed=passed,
        attempt=attempt,
        sandbox_kind="python_ast_subprocess_sandbox",
        assertions=assertions,
        metrics={
            "expected_count": len(expected_ids),
            "collected_count": len(collected_ids),
            "dropped_ids": dropped,
            "duplicate_count": dups,
            "pages_scanned": payload.get("pages", 0),
        },
        stdout=stdout,
        stderr=stderr,
        execution_ms=round(exec_ms, 3),
        summary=(
            f"Pagination verified {len(collected_ids)}/{len(expected_ids)} records in exact order across {payload.get('pages')} pages."
            if passed
            else f"Pagination dropped {len(dropped)} boundary records: {dropped}."
        ),
    )


# Broken artifacts and verified ground-truth repair templates (used by deterministic symbolic synthesizer)
SQL_FANOUT_BROKEN = """SELECT
    o.region,
    SUM(oi.qty * oi.unit_price) AS gross_revenue,
    SUM(r.amount) AS refund_total,
    SUM(oi.qty * oi.unit_price) - SUM(r.amount) AS net_revenue
FROM orders o
JOIN order_items oi ON oi.order_id = o.order_id
LEFT JOIN refunds r ON r.order_id = o.order_id
GROUP BY o.region
ORDER BY o.region;"""

SQL_FANOUT_REPAIRED = """WITH item_totals AS (
    SELECT
        o.order_id,
        o.region,
        SUM(oi.qty * oi.unit_price) AS gross_amount
    FROM orders o
    JOIN order_items oi ON oi.order_id = o.order_id
    WHERE o.status != 'cancelled'
    GROUP BY o.order_id, o.region
),
refund_totals AS (
    SELECT
        r.order_id,
        SUM(r.amount) AS refund_amount
    FROM refunds r
    GROUP BY r.order_id
)
SELECT
    it.region,
    ROUND(SUM(it.gross_amount), 2) AS gross_revenue,
    ROUND(SUM(COALESCE(rt.refund_amount, 0.0)), 2) AS refund_total,
    ROUND(SUM(it.gross_amount) - SUM(COALESCE(rt.refund_amount, 0.0)), 2) AS net_revenue
FROM item_totals it
LEFT JOIN refund_totals rt ON rt.order_id = it.order_id
GROUP BY it.region
ORDER BY it.region;"""

SQL_FANOUT_REGRESSION = """SELECT
    o.region,
    SUM(oi.qty * oi.unit_price) AS gross_revenue,
    0.0 AS refund_total,
    SUM(oi.qty * oi.unit_price) AS net_revenue
FROM orders o
JOIN order_items oi ON oi.order_id = o.order_id
WHERE o.status != 'cancelled'
GROUP BY o.region
ORDER BY o.region;"""

ETL_NAN_BROKEN = """def transform_transactions(rows):
    by_region = {}
    total = 0.0
    for row in rows:
        amount = float(row["amount"])
        qty = int(row["qty"])
        rev = amount * qty
        total += rev
        reg = row["region"]
        by_region[reg] = by_region.get(reg, 0.0) + rev
    return {
        "total_revenue": total,
        "valid_count": len(rows),
        "dropped_count": 0,
        "by_region": by_region,
    }"""

ETL_NAN_REPAIRED = """def transform_transactions(rows):
    by_region = {}
    total = 0.0
    valid_count = 0
    dropped_count = 0
    for row in rows:
        raw_amount = row.get("amount", row.get("amount_usd"))
        raw_qty = row.get("qty", 1)
        if raw_amount is None:
            dropped_count += 1
            continue
        try:
            amount = float(raw_amount)
        except (TypeError, ValueError):
            dropped_count += 1
            continue
        if not math.isfinite(amount) or amount < 0:
            dropped_count += 1
            continue
        if raw_qty is None:
            qty = 1
        else:
            try:
                qty = int(float(raw_qty))
            except (TypeError, ValueError):
                dropped_count += 1
                continue
        if qty <= 0:
            dropped_count += 1
            continue
        rev = round(amount * qty, 2)
        total = round(total + rev, 2)
        reg = str(row.get("region", "unknown"))
        by_region[reg] = round(by_region.get(reg, 0.0) + rev, 2)
        valid_count += 1
    return {
        "total_revenue": round(total, 2),
        "valid_count": valid_count,
        "dropped_count": dropped_count,
        "by_region": by_region,
    }"""

ETL_NAN_REGRESSION = """def transform_transactions(rows):
    return {
        "total_revenue": 0.0,
        "valid_count": 0,
        "dropped_count": len(rows),
        "by_region": {},
    }"""

RETRY_CONFIG_BROKEN = json.dumps(
    {
        "service": "payments-gateway",
        "timeout_ms": 8000,
        "max_retries": 6,
        "backoff_strategy": "none",
        "backoff_base_ms": 0,
        "backoff_cap_ms": 0,
        "jitter": False,
        "max_concurrency": 500,
        "retry_budget_pct": 100,
        "rate_limit_rps": 5000,
        "circuit_breaker": {
            "enabled": False,
            "failure_threshold": 50,
            "recovery_timeout_ms": 120000,
        },
    },
    indent=2,
)

RETRY_CONFIG_REPAIRED = json.dumps(
    {
        "service": "payments-gateway",
        "timeout_ms": 1200,
        "max_retries": 2,
        "backoff_strategy": "exponential",
        "backoff_base_ms": 80,
        "backoff_cap_ms": 640,
        "jitter": True,
        "max_concurrency": 48,
        "retry_budget_pct": 15,
        "rate_limit_rps": 180,
        "circuit_breaker": {
            "enabled": True,
            "failure_threshold": 5,
            "recovery_timeout_ms": 15000,
        },
    },
    indent=2,
)

RETRY_CONFIG_REGRESSION = json.dumps(
    {
        "service": "payments-gateway",
        "timeout_ms": 2200,
        "max_retries": 5,
        "backoff_strategy": "fixed",
        "backoff_base_ms": 10,
        "backoff_cap_ms": 10,
        "jitter": False,
        "max_concurrency": 200,
        "retry_budget_pct": 60,
        "rate_limit_rps": 1000,
        "circuit_breaker": {"enabled": False, "failure_threshold": 20, "recovery_timeout_ms": 60000},
    },
    indent=2,
)

INVENTORY_OCC_BROKEN = """UPDATE inventory
SET stock = stock - :qty
WHERE sku = :sku;"""

INVENTORY_OCC_REPAIRED = """UPDATE inventory
SET stock = stock - :qty,
    version = version + 1
WHERE sku = :sku
  AND stock >= :qty
  AND version = :expected_version;"""

INVENTORY_OCC_REGRESSION = """UPDATE inventory
SET stock = stock - :qty
WHERE sku = :sku
  AND stock >= :qty;"""

PAGINATION_BROKEN = """def fetch_page(events, cursor, page_size=4):
    ordered = sorted(events, key=lambda r: r["ts"])
    if cursor is None:
        filtered = ordered
    else:
        last_ts = cursor
        filtered = [r for r in ordered if r["ts"] > last_ts]
    batch = filtered[:page_size]
    if len(filtered) <= page_size:
        return batch, None
    return batch, batch[-1]["ts"]"""

PAGINATION_REPAIRED = """def fetch_page(events, cursor, page_size=4):
    ordered = sorted(events, key=lambda r: (r["ts"], r["id"]))
    if cursor is None:
        filtered = ordered
    else:
        last_ts, last_id = cursor[0], cursor[1]
        filtered = [r for r in ordered if (r["ts"], r["id"]) > (last_ts, last_id)]
    batch = filtered[:page_size]
    if len(filtered) <= page_size:
        return batch, None
    tail = batch[-1]
    return batch, [tail["ts"], tail["id"]]"""

PAGINATION_REGRESSION = """def fetch_page(events, cursor, page_size=4):
    ordered = sorted(events, key=lambda r: r["ts"])
    if cursor is None:
        return ordered[:page_size], ordered[page_size - 1]["ts"]
    return [], None"""


VerifierFn = Callable[[str, int], VerificationResult]

SCENARIOS: dict[str, Incident] = {
    "sql-fanout-revenue": Incident(
        id="sql-fanout-revenue",
        title="SQL Join Fanout Revenue Double-Counting",
        service="billing-analytics-db",
        severity="SEV-1",
        kind=IncidentKind.SQL,
        summary="Regional revenue report inflates gross and refund totals due to cartesian many-to-many join.",
        symptom="Finance dashboard reports inflated net revenue vs ledger and includes cancelled orders.",
        artifact_label="sql/regional_revenue.sql",
        broken_artifact=SQL_FANOUT_BROKEN,
        expected_hints=["Pre-aggregate order_items and refunds in separate CTEs", "Filter cancelled orders"],
        tags=["sqlite", "sql", "fanout", "data-integrity"],
    ),
    "etl-nan-drift": Incident(
        id="etl-nan-drift",
        title="ETL NaN/Null Poisoning & Schema Drift",
        service="ingest-etl-pipeline",
        severity="SEV-1",
        kind=IncidentKind.PYTHON_ETL,
        summary="Upstream producer renamed 'amount' to 'amount_usd' and emitted NaN/null/Inf/negative rows.",
        symptom="Hourly aggregation crashes with TypeError/KeyError or propagates NaN into BI tables.",
        artifact_label="etl/transform_transactions.py",
        broken_artifact=ETL_NAN_BROKEN,
        expected_hints=["Normalize drifted keys", "Guard math.isfinite & non-negative bounds", "Drop poisoned records"],
        tags=["python", "ast-sandbox", "etl", "schema-drift"],
    ),
    "retry-storm-config": Incident(
        id="retry-storm-config",
        title="Gateway Cascading Retry-Storm Config",
        service="payments-gateway",
        severity="SEV-1",
        kind=IncidentKind.JSON_CONFIG,
        summary="Misconfigured timeout, unjittered retries, missing circuit breaker, and unbounded concurrency amplify outages.",
        symptom="25% upstream brownout triggers massive downstream RPS burst and SLA timeout cascades.",
        artifact_label="config/payments_gateway.json",
        broken_artifact=RETRY_CONFIG_BROKEN,
        expected_hints=["Bound timeout <= SLA", "Enable exponential backoff + jitter", "Cap retries, concurrency & retry budget", "Enable circuit breaker"],
        sla_latency_ms=1500,
        tags=["json", "resilience", "retry-storm", "sre"],
    ),
    "inventory-occ-race": Incident(
        id="inventory-occ-race",
        title="Inventory Ledger Lost-Update & Negative Stock",
        service="checkout-inventory-svc",
        severity="SEV-2",
        kind=IncidentKind.SQL_CONCURRENCY,
        summary="Blind inventory UPDATE omits stock>=qty and optimistic version predicates under concurrent checkouts.",
        symptom="Flash-sale burst drives SKU-PRO-9 stock negative and accepts stale-version writes.",
        artifact_label="sql/deduct_inventory.sql",
        broken_artifact=INVENTORY_OCC_BROKEN,
        expected_hints=["Add stock >= :qty guard", "Add version = :expected_version predicate and increment version"],
        tags=["sqlite", "occ", "concurrency", "ledger"],
    ),
    "pagination-cursor-bug": Incident(
        id="pagination-cursor-bug",
        title="Cursor Pagination Boundary Record Drop",
        service="events-export-worker",
        severity="SEV-2",
        kind=IncidentKind.PYTHON_PAGINATION,
        summary="Strict single-column timestamp cursor drops events sharing identical timestamps across page edges.",
        symptom="Nightly audit export misses multiple events on 2026-12-01T10:02:00Z and 10:04:00Z.",
        artifact_label="workers/paginate_events.py",
        broken_artifact=PAGINATION_BROKEN,
        expected_hints=["Use composite (ts, id) sort and keyset cursor comparison"],
        tags=["python", "pagination", "keyset", "data-loss"],
    ),
}

VERIFIERS: dict[str, VerifierFn] = {
    "sql-fanout-revenue": verify_sql_fanout_revenue,
    "etl-nan-drift": verify_etl_nan_drift,
    "retry-storm-config": lambda artifact, attempt=1: verify_retry_storm_config(artifact, attempt, sla_latency_ms=1500),
    "inventory-occ-race": verify_inventory_occ_race,
    "pagination-cursor-bug": verify_pagination_cursor_bug,
}

REGRESSION_PATCHES: dict[str, str] = {
    "sql-fanout-revenue": SQL_FANOUT_REGRESSION,
    "etl-nan-drift": ETL_NAN_REGRESSION,
    "retry-storm-config": RETRY_CONFIG_REGRESSION,
    "inventory-occ-race": INVENTORY_OCC_REGRESSION,
    "pagination-cursor-bug": PAGINATION_REGRESSION,
}

REPAIRED_TEMPLATES: dict[str, str] = {
    "sql-fanout-revenue": SQL_FANOUT_REPAIRED,
    "etl-nan-drift": ETL_NAN_REPAIRED,
    "retry-storm-config": RETRY_CONFIG_REPAIRED,
    "inventory-occ-race": INVENTORY_OCC_REPAIRED,
    "pagination-cursor-bug": PAGINATION_REPAIRED,
}


def list_scenarios() -> list[ScenarioSummary]:
    return [
        ScenarioSummary(
            id=inc.id,
            title=inc.title,
            service=inc.service,
            severity=inc.severity,
            kind=inc.kind,
            summary=inc.summary,
            symptom=inc.symptom,
            artifact_label=inc.artifact_label,
            broken_artifact=inc.broken_artifact,
            tags=list(inc.tags),
        )
        for inc in SCENARIOS.values()
    ]


def get_scenario(scenario_id: str) -> Incident:
    if scenario_id not in SCENARIOS:
        raise KeyError(f"Unknown scenario_id: {scenario_id!r}. Valid IDs: {sorted(SCENARIOS)}")
    return SCENARIOS[scenario_id].model_copy(deep=True)


def get_verifier(incident: Incident) -> VerifierFn:
    if incident.id in VERIFIERS:
        return VERIFIERS[incident.id]
    if incident.kind == IncidentKind.SQL:
        return verify_sql_fanout_revenue
    if incident.kind == IncidentKind.JSON_CONFIG:
        sla = incident.sla_latency_ms or 1500
        return lambda artifact, attempt=1: verify_retry_storm_config(artifact, attempt, sla_latency_ms=sla)
    raise ValueError(f"No verifier available for custom incident kind {incident.kind}")


def build_custom_incident(
    *,
    title: str,
    kind: str,
    artifact: str,
    symptom: str,
    sla_latency_ms: int = 1500,
) -> Incident:
    inc_kind = IncidentKind.SQL if kind == "sql" else IncidentKind.JSON_CONFIG
    return Incident(
        id=f"custom-{kind}",
        title=title,
        service="custom-user-target",
        severity="SEV-2",
        kind=inc_kind,
        summary="User-submitted custom incident analyzed inside the real AegisMesh sandbox.",
        symptom=symptom,
        artifact_label="custom/query.sql" if kind == "sql" else "custom/gateway_config.json",
        broken_artifact=artifact,
        sla_latency_ms=sla_latency_ms if kind == "json_config" else None,
        tags=["custom", kind],
        is_custom=True,
    )
