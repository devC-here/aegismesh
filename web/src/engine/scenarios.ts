import type { CustomIncidentInput, Incident, ScenarioId } from "./types";

export const SCENARIOS: Incident[] = [
  {
    id: "sql-fanout-revenue",
    title: "Multi-Table SQL Join Fan-Out Revenue Inflation",
    shortTitle: "SQL Fan-Out",
    severity: "P0",
    service: "billing-analytics-warehouse",
    category: "Database / SQL",
    summary:
      "Executive net-revenue query double-counts order line items and refunds due to an unaggregated 1:N:M join fan-out.",
    symptom: "Dashboard reports $516.00 net revenue vs Finance ledger ground truth $268.00 (+92.5% inflation across 13 fan-out rows).",
    slaTarget: "Exact cent parity ($268.00) across 5 orders, 0 fan-out duplicates.",
    rootCauseHint:
      "Joining `orders -> order_items` and `orders -> refunds` simultaneously multiplies each item row by refund count and each refund row by item count. Pre-aggregate both child tables in CTEs before joining to `orders`.",
    primaryTool: "sql_sandbox",
    tags: ["SQL", "CTE", "Join Fan-Out", "Finance"],
    artifact: {
      kind: "sql",
      filename: "net_revenue_daily.sql",
      language: "sql",
      brokenCode: `-- BROKEN: Direct 1:N:M join causes Cartesian fan-out per order
SELECT
  o.order_id,
  SUM(oi.amount) AS gross_revenue,
  SUM(COALESCE(r.refund_amount, 0)) AS total_refunds,
  SUM(oi.amount) - SUM(COALESCE(r.refund_amount, 0)) AS net_revenue
FROM orders o
LEFT JOIN order_items oi ON oi.order_id = o.order_id
LEFT JOIN refunds r ON r.order_id = o.order_id
GROUP BY o.order_id
ORDER BY o.order_id;`,
      regressionCode: `-- BAD REGRESSION CANDIDATE: Drops orders with zero refunds via INNER JOIN
SELECT
  o.order_id,
  oi_agg.gross_revenue,
  r_agg.total_refunds,
  oi_agg.gross_revenue - r_agg.total_refunds AS net_revenue
FROM orders o
INNER JOIN (
  SELECT order_id, SUM(amount) AS gross_revenue FROM order_items GROUP BY order_id
) oi_agg ON oi_agg.order_id = o.order_id
INNER JOIN (
  SELECT order_id, SUM(refund_amount) AS total_refunds FROM refunds GROUP BY order_id
) r_agg ON r_agg.order_id = o.order_id
ORDER BY o.order_id;`,
      patchedCode: `-- PATCHED: Pre-aggregate 1:N child tables in CTEs before LEFT JOIN
WITH item_totals AS (
  SELECT order_id, SUM(amount) AS gross_revenue
  FROM order_items
  GROUP BY order_id
),
refund_totals AS (
  SELECT order_id, SUM(refund_amount) AS total_refunds
  FROM refunds
  GROUP BY order_id
)
SELECT
  o.order_id,
  COALESCE(it.gross_revenue, 0) AS gross_revenue,
  COALESCE(rt.total_refunds, 0) AS total_refunds,
  COALESCE(it.gross_revenue, 0) - COALESCE(rt.total_refunds, 0) AS net_revenue
FROM orders o
LEFT JOIN item_totals it ON it.order_id = o.order_id
LEFT JOIN refund_totals rt ON rt.order_id = o.order_id
ORDER BY o.order_id;`,
    },
  },
  {
    id: "etl-nan-drift",
    title: "ETL Pipeline NaN Poisoning & Schema Drift",
    shortTitle: "ETL NaN Drift",
    severity: "P1",
    service: "events-etl-ingestor",
    category: "Data / ETL",
    summary:
      "Upstream partner batch mixes string amounts, NaN/null values, missing currencies, and negative quantities, poisoning downstream rollups.",
    symptom: "Aggregated settlement returns NaN and drops schema compliance to 37.5%.",
    slaTarget: "0 NaN/null violations, 100% typed rows, valid net sum $565.50.",
    rootCauseHint:
      "Raw `parseFloat(row.amount)` without finite checks, currency defaulting, and quantity bounds lets `NaN` propagate through `reduce()` sums and passes invalid rows downstream.",
    primaryTool: "etl_executor",
    tags: ["ETL", "Schema Drift", "NaN", "JSON"],
    artifact: {
      kind: "transform",
      filename: "transform_policy.json",
      language: "json",
      brokenCode: `{
  "coerceNumericStrings": false,
  "dropNaNRows": false,
  "quarantineInvalid": false,
  "defaultCurrency": null,
  "enforcePositiveQty": false,
  "trimWhitespace": false,
  "fallbackAmount": null
}`,
      regressionCode: `{
  "coerceNumericStrings": true,
  "dropNaNRows": false,
  "quarantineInvalid": false,
  "defaultCurrency": "USD",
  "enforcePositiveQty": false,
  "trimWhitespace": true,
  "fallbackAmount": 999
}`,
      patchedCode: `{
  "coerceNumericStrings": true,
  "dropNaNRows": true,
  "quarantineInvalid": true,
  "defaultCurrency": "USD",
  "enforcePositiveQty": true,
  "trimWhitespace": true,
  "fallbackAmount": 0
}`,
    },
  },
  {
    id: "retry-storm-config",
    title: "API Gateway Retry-Storm Cascade Config",
    shortTitle: "Retry Storm",
    severity: "P0",
    service: "edge-api-gateway",
    category: "SRE / Config",
    summary:
      "Misconfigured retry policy without jitter, backoff, or circuit breaker amplifies a transient 12% upstream hiccup into 5.0× load saturation.",
    symptom: "Peak downstream RPS surges from 100 to 500 RPS; queue saturation hits 100% with 64% timeout cascade.",
    slaTarget: "Amplification <= 1.6x, timeout <= 2500ms SLA, jitter + circuit breaker enabled.",
    rootCauseHint:
      "Zero jitter + `maxRetries: 5` + `timeoutMs: 12000` (> 3000ms SLA) + `maxConcurrency: 500` synchronizes client retries into a thundering herd.",
    primaryTool: "config_simulator",
    tags: ["Gateway", "Retry Storm", "Backoff", "Jitter"],
    artifact: {
      kind: "json",
      filename: "gateway_retry_policy.json",
      language: "json",
      brokenCode: `{
  "maxRetries": 5,
  "backoffMs": 50,
  "backoffMultiplier": 1.0,
  "jitter": false,
  "timeoutMs": 12000,
  "slaMs": 3000,
  "maxConcurrency": 500,
  "circuitBreakerEnabled": false,
  "retryBudgetPct": 100
}`,
      regressionCode: `{
  "maxRetries": 4,
  "backoffMs": 120,
  "backoffMultiplier": 1.2,
  "jitter": false,
  "timeoutMs": 4800,
  "slaMs": 3000,
  "maxConcurrency": 280,
  "circuitBreakerEnabled": true,
  "retryBudgetPct": 65
}`,
      patchedCode: `{
  "maxRetries": 2,
  "backoffMs": 150,
  "backoffMultiplier": 2.0,
  "jitter": true,
  "timeoutMs": 2200,
  "slaMs": 3000,
  "maxConcurrency": 120,
  "circuitBreakerEnabled": true,
  "retryBudgetPct": 20
}`,
    },
  },
  {
    id: "inventory-occ-race",
    title: "Concurrent Inventory Ledger Lost-Update Race",
    shortTitle: "OCC Race",
    severity: "P0",
    service: "checkout-inventory-ledger",
    category: "Concurrency / OCC",
    summary:
      "Flash-sale checkouts run non-atomic read-modify-write deductions, causing negative SKU stock and lost updates across concurrent threads.",
    symptom: "SKU-PRO-01 drops to -4 stock under 8 concurrent orders (4 oversold units & 3 lost writes).",
    slaTarget: "Stock >= 0 invariant, 0 lost updates, exact conservation (initial == final + fulfilled).",
    rootCauseHint:
      "Switching from unsynchronized read-then-write to atomic conditional `UPDATE inventory SET stock = stock - qty, version = version + 1 WHERE sku = ? AND stock >= qty AND version = ?` guarantees conservation.",
    primaryTool: "occ_ledger_sim",
    tags: ["OCC", "Race Condition", "Atomic CAS", "Inventory"],
    artifact: {
      kind: "pipeline",
      filename: "deduct_inventory.json",
      language: "json",
      brokenCode: `{
  "strategy": "read_modify_write",
  "atomicConditionalUpdate": false,
  "checkExpectedVersion": false,
  "guardNonNegative": false,
  "maxConflictRetries": 0
}`,
      regressionCode: `{
  "strategy": "optimistic_no_guard",
  "atomicConditionalUpdate": false,
  "checkExpectedVersion": true,
  "guardNonNegative": false,
  "maxConflictRetries": 1
}`,
      patchedCode: `{
  "strategy": "atomic_conditional_cas",
  "atomicConditionalUpdate": true,
  "checkExpectedVersion": true,
  "guardNonNegative": true,
  "maxConflictRetries": 5
}`,
    },
  },
  {
    id: "pagination-cursor-bug",
    title: "Cursor Pagination Boundary Duplicate-Timestamp Drop",
    shortTitle: "Cursor Bug",
    severity: "P1",
    service: "audit-export-worker",
    category: "Pipeline / API",
    summary:
      "Incremental sync uses `updated_at > last_ts`, silently skipping records sharing the exact boundary timestamp across page breaks.",
    symptom: "Batch exporter captures only 8 of 10 audit events (20% silent data loss across page seams).",
    slaTarget: "10/10 unique records (100% coverage, 0 dropped, 0 duplicated).",
    rootCauseHint:
      "Use strict lexicographic tuple ordering `ORDER BY updated_at ASC, id ASC` with composite cursor filter `(updated_at, id) > (cursor_ts, cursor_id)`.",
    primaryTool: "pagination_runner",
    tags: ["Pagination", "Cursor", "Data Loss", "Pipeline"],
    artifact: {
      kind: "pipeline",
      filename: "export_cursor.json",
      language: "json",
      brokenCode: `{
  "cursorMode": "timestamp_only",
  "comparator": "gt",
  "tieBreakerId": false,
  "pageSize": 3,
  "deduplicate": false
}`,
      regressionCode: `{
  "cursorMode": "timestamp_only",
  "comparator": "gte",
  "tieBreakerId": false,
  "pageSize": 3,
  "deduplicate": false
}`,
      patchedCode: `{
  "cursorMode": "composite_ts_id",
  "comparator": "gt",
  "tieBreakerId": true,
  "pageSize": 3,
  "deduplicate": true
}`,
    },
  },
];

export const DEFAULT_CUSTOM_INCIDENT: CustomIncidentInput = {
  mode: "json",
  title: "Custom Gateway Resilience Policy",
  code: `{
  "maxRetries": 6,
  "backoffMs": 40,
  "backoffMultiplier": 1.0,
  "jitter": false,
  "timeoutMs": 9500,
  "slaMs": 3000,
  "maxConcurrency": 420,
  "circuitBreakerEnabled": false,
  "retryBudgetPct": 90
}`,
};

export const DEFAULT_CUSTOM_SQL = `-- Custom SQL Fan-Out Test: try replacing direct JOINs with CTEs!
SELECT
  o.order_id,
  SUM(oi.amount) AS gross_revenue,
  SUM(COALESCE(r.refund_amount, 0)) AS total_refunds,
  SUM(oi.amount) - SUM(COALESCE(r.refund_amount, 0)) AS net_revenue
FROM orders o
LEFT JOIN order_items oi ON oi.order_id = o.order_id
LEFT JOIN refunds r ON r.order_id = o.order_id
GROUP BY o.order_id;`;

export function buildIncident(
  scenarioId: ScenarioId,
  customInput?: CustomIncidentInput
): Incident {
  if (scenarioId === "custom-incident") {
    const input = customInput ?? DEFAULT_CUSTOM_INCIDENT;
    if (input.mode === "sql") {
      return {
        id: "custom-incident",
        title: input.title || "Custom SQL Remediation Incident",
        shortTitle: "Custom SQL",
        severity: "P1",
        service: "custom-sql-sandbox",
        category: "Custom",
        summary: "User-supplied SQL query executed live against embedded orders/order_items/refunds tables.",
        symptom: "Evaluates join fan-out inflation, missing orders, and net revenue accuracy vs ground truth ($268.00).",
        slaTarget: "Exact row coverage (5 orders) and net revenue = $268.00.",
        rootCauseHint: "Pre-aggregate child tables using CTEs or subqueries before LEFT JOINing onto `orders`.",
        primaryTool: "sql_sandbox",
        tags: ["Custom", "SQL", "Live Sandbox"],
        artifact: {
          kind: "sql",
          filename: "custom_query.sql",
          language: "sql",
          brokenCode: input.code,
          regressionCode: SCENARIOS[0].artifact.regressionCode,
          patchedCode: SCENARIOS[0].artifact.patchedCode,
        },
      };
    }
    return {
      id: "custom-incident",
      title: input.title || "Custom Gateway Config Incident",
      shortTitle: "Custom Config",
      severity: "P1",
      service: "custom-gateway-sandbox",
      category: "Custom",
      summary: "User-supplied JSON gateway policy evaluated in the real retry-storm queueing simulator.",
      symptom: "Checks load amplification, jitter, exponential backoff, timeout vs SLA, concurrency cap, and breaker.",
      slaTarget: "Amplification <= 1.6x, timeout <= SLA, jitter + breaker enabled.",
      rootCauseHint: "Cap retries <= 3, enable jitter & exponential backoff, bound timeout below SLA, and enable circuit breaker.",
      primaryTool: "config_simulator",
      tags: ["Custom", "JSON", "Live Simulator"],
      artifact: {
        kind: "json",
        filename: "custom_policy.json",
        language: "json",
        brokenCode: input.code,
        regressionCode: SCENARIOS[2].artifact.regressionCode,
        patchedCode: SCENARIOS[2].artifact.patchedCode,
      },
    };
  }
  return SCENARIOS.find((s) => s.id === scenarioId) ?? SCENARIOS[0];
}

export function getScenarioById(id: ScenarioId): Incident {
  return buildIncident(id);
}
