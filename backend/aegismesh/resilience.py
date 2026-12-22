"""Production fault-tolerance primitives: circuit breaker, rate limiter, schema repair, chaos injector."""

from __future__ import annotations

import json
import random
import re
import time
from typing import Any, Callable, TypeVar

from pydantic import BaseModel, ValidationError

from .models import CircuitBreakerSnapshot, CircuitState, FaultMode, FaultSpec

T = TypeVar("T", bound=BaseModel)


class CircuitOpenError(RuntimeError):
    """Raised when a tool call is blocked because its circuit breaker is OPEN."""

    def __init__(self, tool_name: str, retry_after_ms: float) -> None:
        self.tool_name = tool_name
        self.retry_after_ms = retry_after_ms
        super().__init__(
            f"Circuit breaker OPEN for '{tool_name}'; retry after {retry_after_ms:.1f} ms"
        )


class RateLimitError(RuntimeError):
    """Raised on simulated or upstream HTTP 429 rate limits."""


class ToolTimeoutError(TimeoutError):
    """Raised when a tool call exceeds its configured deadline."""


class SchemaRepairError(ValueError):
    """Raised when malformed JSON/tool payload cannot be repaired within max_repairs."""


class CircuitBreaker:
    """Per-tool circuit breaker implementing CLOSED -> OPEN -> HALF_OPEN -> CLOSED."""

    def __init__(
        self,
        tool_name: str,
        *,
        failure_threshold: int = 2,
        recovery_timeout_ms: int = 120,
        clock_ms: Callable[[], float] | None = None,
    ) -> None:
        self.tool_name = tool_name
        self.failure_threshold = max(1, failure_threshold)
        self.recovery_timeout_ms = max(0, recovery_timeout_ms)
        self._clock_ms = clock_ms or (lambda: time.monotonic() * 1000.0)

        self.state: CircuitState = CircuitState.CLOSED
        self.failure_count: int = 0
        self.success_count: int = 0
        self.last_error: str | None = None
        self.opened_at_ms: float | None = None
        self.transitions: list[str] = []
        self.trip_count: int = 0
        self.recovery_count: int = 0

    def _transition(self, target: CircuitState, reason: str) -> str | None:
        if self.state == target:
            return None
        prev = self.state.value
        self.state = target
        msg = f"{prev}->{target.value} ({reason})"
        self.transitions.append(msg)
        if target == CircuitState.OPEN:
            self.opened_at_ms = self._clock_ms()
            self.trip_count += 1
        elif prev == CircuitState.HALF_OPEN and target == CircuitState.CLOSED:
            self.recovery_count += 1
            self.opened_at_ms = None
        return msg

    def allow_request(self) -> tuple[bool, str | None]:
        """Check whether a request may proceed; auto-transitions OPEN->HALF_OPEN after cooldown."""
        if self.state == CircuitState.CLOSED:
            return True, None
        if self.state == CircuitState.OPEN:
            assert self.opened_at_ms is not None
            elapsed = self._clock_ms() - self.opened_at_ms
            if elapsed >= self.recovery_timeout_ms:
                transition = self._transition(
                    CircuitState.HALF_OPEN,
                    f"cooldown {elapsed:.1f}ms >= {self.recovery_timeout_ms}ms",
                )
                return True, transition
            return False, None
        # HALF_OPEN allows probe call.
        return True, None

    def retry_after_ms(self) -> float:
        if self.state != CircuitState.OPEN or self.opened_at_ms is None:
            return 0.0
        remaining = self.recovery_timeout_ms - (self._clock_ms() - self.opened_at_ms)
        return max(0.0, remaining)

    def record_success(self) -> str | None:
        self.success_count += 1
        self.failure_count = 0
        if self.state == CircuitState.HALF_OPEN:
            return self._transition(CircuitState.CLOSED, "probe succeeded")
        return None

    def record_failure(self, error: str) -> str | None:
        self.last_error = error
        self.failure_count += 1
        if self.state == CircuitState.HALF_OPEN:
            return self._transition(CircuitState.OPEN, f"probe failed: {error[:60]}")
        if self.state == CircuitState.CLOSED and self.failure_count >= self.failure_threshold:
            return self._transition(
                CircuitState.OPEN,
                f"failures={self.failure_count} >= threshold={self.failure_threshold}",
            )
        return None

    def snapshot(self) -> CircuitBreakerSnapshot:
        return CircuitBreakerSnapshot(
            tool_name=self.tool_name,
            state=self.state,
            failure_count=self.failure_count,
            success_count=self.success_count,
            failure_threshold=self.failure_threshold,
            recovery_timeout_ms=self.recovery_timeout_ms,
            transitions=list(self.transitions),
            last_error=self.last_error,
            opened_at_ms=self.opened_at_ms,
        )


class TokenBucketRateLimiter:
    """Lightweight deterministic token-bucket rate limiter."""

    def __init__(
        self,
        *,
        capacity: float = 20.0,
        refill_per_sec: float = 40.0,
        clock_sec: Callable[[], float] | None = None,
    ) -> None:
        self.capacity = max(1.0, capacity)
        self.refill_per_sec = max(0.1, refill_per_sec)
        self._clock_sec = clock_sec or time.monotonic
        self._tokens = self.capacity
        self._last_refill = self._clock_sec()

    def _refill(self) -> None:
        now = self._clock_sec()
        elapsed = max(0.0, now - self._last_refill)
        self._tokens = min(self.capacity, self._tokens + elapsed * self.refill_per_sec)
        self._last_refill = now

    def try_acquire(self, cost: float = 1.0) -> tuple[bool, float]:
        """Acquire tokens or return (False, wait_seconds)."""
        self._refill()
        if self._tokens >= cost:
            self._tokens -= cost
            return True, 0.0
        deficit = cost - self._tokens
        return False, deficit / self.refill_per_sec


def compute_backoff_ms(
    attempt: int,
    *,
    base_ms: float = 15.0,
    cap_ms: float = 250.0,
    seed: int = 42,
) -> float:
    """Exponential backoff with deterministic seeded full jitter."""
    exp_ceiling = min(cap_ms, base_ms * (2 ** max(0, attempt - 1)))
    rng = random.Random(seed + attempt * 7919)
    # Use bounded jitter [0.5 * ceiling, ceiling] so retries stay fast yet de-synchronized.
    return round(exp_ceiling * (0.5 + 0.5 * rng.random()), 2)


_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")
_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE | re.MULTILINE)
_STR_OR_UNQUOTED_KEY_RE = re.compile(r'("(?:\\.|[^"\\])*")|([{,]\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:')
_STR_OR_SINGLE_QUOTED_RE = re.compile(r'("(?:\\.|[^"\\])*")|\'([^\']*)\'')


def _extract_json_object(text: str) -> tuple[str, bool]:
    """String-aware JSON object extractor handling trailing chatter and truncated closing braces."""
    start = text.find("{")
    if start == -1:
        return text, False
    depth = 0
    in_str = False
    escape = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = idx + 1
                changed = start > 0 or end < len(text)
                return text[start:end], changed
    # Truncated object (depth > 0): keep everything from start to end without cutting inside strings.
    return text[start:], start > 0


def _quote_unquoted_keys(text: str) -> str:
    def _repl(match: re.Match[str]) -> str:
        if match.group(1) is not None:
            return match.group(1)
        return f'{match.group(2)}"{match.group(3)}":'

    return _STR_OR_UNQUOTED_KEY_RE.sub(_repl, text)


def _normalize_single_quoted_tokens(text: str) -> str:
    def _repl(match: re.Match[str]) -> str:
        if match.group(1) is not None:
            return match.group(1)
        inner = match.group(2).replace('"', '\\"')
        return f'"{inner}"'

    return _STR_OR_SINGLE_QUOTED_RE.sub(_repl, text)


def validate_and_repair_json(
    raw_payload: str | dict[str, Any],
    schema: type[T],
    *,
    defaults: dict[str, Any] | None = None,
    max_repairs: int = 3,
) -> tuple[T, list[str]]:
    """Validate payload against Pydantic schema with deterministic JSON repair loop.

    Returns ``(validated_model, repair_steps)`` or raises ``SchemaRepairError``
    if the payload remains invalid after ``max_repairs`` attempts.
    """
    repairs: list[str] = []
    if isinstance(raw_payload, BaseModel):
        return schema.model_validate(raw_payload.model_dump()), repairs

    candidate_text: str | None = None
    data: Any = None

    if isinstance(raw_payload, str):
        candidate_text = raw_payload.strip()
        try:
            data = json.loads(candidate_text)
        except json.JSONDecodeError:
            pass
    else:
        data = raw_payload

    for step in range(1, max_repairs + 1):
        if data is not None:
            try:
                return schema.model_validate(data), repairs
            except ValidationError as exc:
                if not isinstance(data, dict):
                    raise SchemaRepairError(f"Non-object payload cannot be repaired: {exc}") from exc
                patched = dict(data)
                changed = False
                for err in exc.errors():
                    loc = err.get("loc", ())
                    err_type = err.get("type", "")
                    if len(loc) == 1:
                        field = str(loc[0])
                        if err_type == "missing" and defaults and field in defaults:
                            patched[field] = defaults[field]
                            repairs.append(f"filled_missing_field:{field}")
                            changed = True
                        elif err_type in ("int_parsing", "int_type", "float_parsing", "float_type", "bool_parsing", "bool_type"):
                            val = patched.get(field)
                            if isinstance(val, str):
                                if err_type in ("int_parsing", "int_type") and val.strip().isdigit():
                                    patched[field] = int(val.strip())
                                    repairs.append(f"coerced_int:{field}")
                                    changed = True
                                elif err_type in ("float_parsing", "float_type"):
                                    try:
                                        patched[field] = float(val.strip())
                                        repairs.append(f"coerced_float:{field}")
                                        changed = True
                                    except ValueError:
                                        pass
                                elif err_type in ("bool_parsing", "bool_type") and val.lower() in ("true", "false"):
                                    patched[field] = val.lower() == "true"
                                    repairs.append(f"coerced_bool:{field}")
                                    changed = True
                        elif err_type == "extra_forbidden":
                            patched.pop(field, None)
                            repairs.append(f"stripped_extra_field:{field}")
                            changed = True
                if not changed:
                    raise SchemaRepairError(f"Schema validation failed at step {step}: {exc}") from exc
                data = patched
                continue

        if candidate_text is None:
            raise SchemaRepairError("Empty or unparseable tool payload.")

        # Apply deterministic JSON syntax repairs one pass at a time.
        repaired_text = candidate_text
        if step == 1:
            stripped = _FENCE_RE.sub("", repaired_text).strip()
            if stripped != repaired_text:
                repaired_text = stripped
                repairs.append("stripped_markdown_fence")
            # Extract {...} envelope safely using a string-aware brace scanner.
            extracted, did_extract = _extract_json_object(repaired_text)
            if did_extract:
                repaired_text = extracted
                repairs.append("extracted_json_envelope")
            un_comma = _TRAILING_COMMA_RE.sub(r"\1", repaired_text)
            if un_comma != repaired_text:
                repaired_text = un_comma
                repairs.append("removed_trailing_comma")
        elif step == 2:
            norm_quotes = _normalize_single_quoted_tokens(repaired_text)
            if norm_quotes != repaired_text:
                repaired_text = norm_quotes
                repairs.append("normalized_single_quotes")
            quoted = _quote_unquoted_keys(repaired_text)
            if quoted != repaired_text:
                repaired_text = quoted
                repairs.append("quoted_object_keys")
            # Close unbalanced braces/brackets (counting outside strings only).
            repaired_text = repaired_text.rstrip().rstrip(",")
            curly_depth = 0
            square_depth = 0
            in_s = False
            esc = False
            for ch in repaired_text:
                if in_s:
                    if esc:
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == '"':
                        in_s = False
                    continue
                if ch == '"':
                    in_s = True
                elif ch == "[":
                    square_depth += 1
                elif ch == "]":
                    square_depth -= 1
                elif ch == "{":
                    curly_depth += 1
                elif ch == "}":
                    curly_depth -= 1
            if square_depth > 0:
                repaired_text += "]" * square_depth
                repairs.append(f"closed_brackets:{square_depth}")
            if curly_depth > 0:
                repaired_text += "}" * curly_depth
                repairs.append(f"closed_braces:{curly_depth}")
            un_comma = _TRAILING_COMMA_RE.sub(r"\1", repaired_text)
            if un_comma != repaired_text:
                repaired_text = un_comma
                repairs.append("removed_trailing_comma")
        else:
            repaired_text = _TRAILING_COMMA_RE.sub(r"\1", repaired_text.replace("None", "null").replace("True", "true").replace("False", "false"))
            repairs.append("normalized_python_literals")

        candidate_text = repaired_text
        try:
            data = json.loads(candidate_text)
        except json.JSONDecodeError:
            data = None

    if data is not None:
        try:
            return schema.model_validate(data), repairs
        except ValidationError as exc:
            raise SchemaRepairError(f"Exhausted {max_repairs} repairs: {exc}") from exc
    raise SchemaRepairError(f"Exhausted {max_repairs} JSON syntax repairs on payload: {candidate_text[:80]!r}")


class ChaosFaultInjector:
    """Deterministic seeded chaos fault injector scoped to a single run."""

    def __init__(self, specs: list[FaultSpec] | None = None, *, seed: int = 42) -> None:
        self.specs = [s for s in (specs or []) if s.enabled]
        self._rng = random.Random(seed)
        self._trigger_counts: dict[FaultMode, int] = {m: 0 for m in FaultMode}
        self._events: list[tuple[FaultMode, str]] = []

    def total_injected(self) -> int:
        return sum(self._trigger_counts.values())

    def triggered_count(self, mode: FaultMode) -> int:
        return self._trigger_counts.get(mode, 0)

    def should_inject(self, mode: FaultMode, tool_name: str | None = None) -> FaultSpec | None:
        for spec in self.specs:
            if spec.mode != mode:
                continue
            if spec.target_tool and tool_name and spec.target_tool != tool_name:
                continue
            if self._trigger_counts[mode] >= spec.max_triggers:
                continue
            if self._rng.random() <= spec.probability:
                self._trigger_counts[mode] += 1
                self._events.append((mode, tool_name or "*"))
                return spec
        return None
