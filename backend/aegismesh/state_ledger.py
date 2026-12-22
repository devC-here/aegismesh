"""Versioned OCC StateLedger with deterministic checkpointing and SHA-256 audit chain."""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any, Callable

from .models import AuditRecord, Checkpoint, StateEntry, utc_now_iso

GENESIS_HASH = "0" * 64


class VersionConflictError(RuntimeError):
    """Raised when an optimistic concurrency expected_version check fails."""

    def __init__(self, key: str, expected_version: int, actual_version: int) -> None:
        self.key = key
        self.expected_version = expected_version
        self.actual_version = actual_version
        super().__init__(
            f"OCC version conflict on key '{key}': expected={expected_version}, actual={actual_version}"
        )


def _canonical_json(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def compute_audit_hash(
    *,
    seq: int,
    ts: str,
    action: str,
    actor: str,
    keys: list[str],
    ledger_version: int,
    detail: str,
    prev_hash: str,
) -> str:
    """Compute SHA-256 hash linking an audit record to its predecessor."""
    body = _canonical_json(
        {
            "seq": seq,
            "ts": ts,
            "action": action,
            "actor": actor,
            "keys": sorted(keys),
            "ledger_version": ledger_version,
            "detail": detail,
            "prev_hash": prev_hash,
        }
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


class StateLedger:
    """Thread-safe-style atomic versioned state ledger with tamper-evident SHA-256 audit log."""

    def __init__(self) -> None:
        self._entries: dict[str, StateEntry] = {}
        self._ledger_version: int = 0
        self._checkpoints: dict[str, Checkpoint] = {}
        self._checkpoint_order: list[str] = []
        self._audit_log: list[AuditRecord] = []
        self._conflict_count: int = 0
        self._rollback_count: int = 0

    @property
    def ledger_version(self) -> int:
        return self._ledger_version

    @property
    def conflict_count(self) -> int:
        return self._conflict_count

    @property
    def rollback_count(self) -> int:
        return self._rollback_count

    @property
    def audit_head_hash(self) -> str:
        return self._audit_log[-1].entry_hash if self._audit_log else GENESIS_HASH

    def _append_audit(
        self,
        *,
        action: str,
        actor: str,
        keys: list[str],
        detail: str,
    ) -> AuditRecord:
        seq = len(self._audit_log) + 1
        ts = utc_now_iso()
        prev_hash = self.audit_head_hash
        entry_hash = compute_audit_hash(
            seq=seq,
            ts=ts,
            action=action,
            actor=actor,
            keys=keys,
            ledger_version=self._ledger_version,
            detail=detail,
            prev_hash=prev_hash,
        )
        record = AuditRecord(
            seq=seq,
            ts=ts,
            action=action,  # type: ignore[arg-type]
            actor=actor,
            keys=list(keys),
            ledger_version=self._ledger_version,
            detail=detail,
            prev_hash=prev_hash,
            entry_hash=entry_hash,
        )
        self._audit_log.append(record)
        return record

    def get(self, key: str) -> StateEntry | None:
        """Return a deep copy of a state entry, or None if missing."""
        entry = self._entries.get(key)
        return entry.model_copy(deep=True) if entry is not None else None

    def get_value(self, key: str, default: Any = None) -> Any:
        entry = self._entries.get(key)
        return copy.deepcopy(entry.value) if entry is not None else default

    def version_of(self, key: str) -> int:
        """Return current version for key (0 if not yet created)."""
        entry = self._entries.get(key)
        return entry.version if entry is not None else 0

    def commit(
        self,
        updates: dict[str, Any],
        *,
        actor: str,
        expected_versions: dict[str, int] | None = None,
        expected_ledger_version: int | None = None,
        detail: str = "",
    ) -> int:
        """Atomically validate OCC expectations and commit all updates."""
        if expected_ledger_version is not None and expected_ledger_version != self._ledger_version:
            self._conflict_count += 1
            self._append_audit(
                action="conflict",
                actor=actor,
                keys=list(updates.keys()),
                detail=(
                    f"ledger version conflict: expected={expected_ledger_version}, "
                    f"actual={self._ledger_version}"
                ),
            )
            raise VersionConflictError("__ledger__", expected_ledger_version, self._ledger_version)

        # Validate all per-key expectations BEFORE mutating anything (atomic commit).
        if expected_versions:
            for key, expected_ver in expected_versions.items():
                actual_ver = self.version_of(key)
                if actual_ver != expected_ver:
                    self._conflict_count += 1
                    self._append_audit(
                        action="conflict",
                        actor=actor,
                        keys=[key],
                        detail=f"key '{key}' conflict: expected={expected_ver}, actual={actual_ver}",
                    )
                    raise VersionConflictError(key, expected_ver, actual_ver)

        now = utc_now_iso()
        for key, value in updates.items():
            next_version = self.version_of(key) + 1
            self._entries[key] = StateEntry(
                key=key,
                value=copy.deepcopy(value),
                version=next_version,
                updated_by=actor,
                updated_at=now,
            )

        self._ledger_version += 1
        self._append_audit(
            action="commit",
            actor=actor,
            keys=list(updates.keys()),
            detail=detail or f"committed {len(updates)} key(s) at v{self._ledger_version}",
        )
        return self._ledger_version

    def commit_with_merge(
        self,
        key: str,
        value: Any,
        *,
        actor: str,
        expected_version: int,
        resolver: Callable[[Any, Any], Any] | None = None,
        detail: str = "",
    ) -> tuple[int, bool]:
        """Attempt OCC commit; on conflict, resolve by merging against latest state and retry."""
        try:
            ver = self.commit(
                {key: value},
                actor=actor,
                expected_versions={key: expected_version},
                detail=detail,
            )
            return ver, False
        except VersionConflictError:
            current = self.get(key)
            current_val = current.value if current is not None else None
            current_ver = current.version if current is not None else 0
            if resolver is not None:
                merged = resolver(current_val, value)
            elif isinstance(current_val, dict) and isinstance(value, dict):
                merged = {**current_val, **value}
            elif isinstance(current_val, list) and isinstance(value, list):
                merged = list(current_val) + [item for item in value if item not in current_val]
            else:
                merged = value
            now = utc_now_iso()
            self._entries[key] = StateEntry(
                key=key,
                value=copy.deepcopy(merged),
                version=current_ver + 1,
                updated_by=actor,
                updated_at=now,
            )
            self._ledger_version += 1
            self._append_audit(
                action="merge",
                actor=actor,
                keys=[key],
                detail=(
                    f"conflict merged on '{key}' (stale={expected_version}, "
                    f"latest={current_ver} -> v{current_ver + 1})"
                ),
            )
            return self._ledger_version, True

    def create_checkpoint(self, label: str, *, actor: str) -> Checkpoint:
        """Capture an immutable checkpoint snapshot of the current ledger."""
        checkpoint_id = f"chk_v{self._ledger_version}_{len(self._checkpoint_order) + 1}"
        snapshot = {k: v.model_copy(deep=True) for k, v in self._entries.items()}
        audit_rec = self._append_audit(
            action="checkpoint",
            actor=actor,
            keys=list(snapshot.keys()),
            detail=f"checkpoint '{checkpoint_id}' ({label}) at v{self._ledger_version}",
        )
        checkpoint = Checkpoint(
            checkpoint_id=checkpoint_id,
            label=label,
            ledger_version=self._ledger_version,
            created_by=actor,
            snapshot=snapshot,
            audit_head_hash=audit_rec.entry_hash,
        )
        self._checkpoints[checkpoint_id] = checkpoint
        self._checkpoint_order.append(checkpoint_id)
        return checkpoint.model_copy(deep=True)

    def rollback(self, checkpoint_id: str, *, actor: str, reason: str = "") -> Checkpoint:
        """Restore ledger state deterministically to a previously saved checkpoint."""
        if checkpoint_id not in self._checkpoints:
            raise KeyError(f"Unknown checkpoint_id: {checkpoint_id}")
        checkpoint = self._checkpoints[checkpoint_id]
        self._entries = {k: v.model_copy(deep=True) for k, v in checkpoint.snapshot.items()}
        self._ledger_version += 1
        self._rollback_count += 1
        self._append_audit(
            action="rollback",
            actor=actor,
            keys=list(self._entries.keys()),
            detail=(
                f"rolled back to '{checkpoint_id}' ({checkpoint.label}); "
                f"reason={reason or 'unspecified'}; new_ledger_v={self._ledger_version}"
            ),
        )
        return checkpoint.model_copy(deep=True)

    def snapshot(self) -> dict[str, StateEntry]:
        return {k: v.model_copy(deep=True) for k, v in self._entries.items()}

    def checkpoints(self) -> list[Checkpoint]:
        return [self._checkpoints[cid].model_copy(deep=True) for cid in self._checkpoint_order]

    def audit_log(self) -> list[AuditRecord]:
        return [r.model_copy(deep=True) for r in self._audit_log]

    def verify_audit_chain(self) -> tuple[bool, str | None]:
        """Verify every link and SHA-256 digest in the tamper-evident audit chain."""
        expected_prev = GENESIS_HASH
        for idx, rec in enumerate(self._audit_log, start=1):
            if rec.seq != idx:
                return False, f"sequence gap at index {idx}: found seq={rec.seq}"
            if rec.prev_hash != expected_prev:
                return False, f"broken prev_hash link at seq={rec.seq}"
            recomputed = compute_audit_hash(
                seq=rec.seq,
                ts=rec.ts,
                action=rec.action,
                actor=rec.actor,
                keys=rec.keys,
                ledger_version=rec.ledger_version,
                detail=rec.detail,
                prev_hash=rec.prev_hash,
            )
            if rec.entry_hash != recomputed:
                return False, f"hash mismatch at seq={rec.seq}"
            expected_prev = rec.entry_hash
        return True, None
