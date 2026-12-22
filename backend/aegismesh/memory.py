"""Dual Episodic + Semantic Memory store with token-budget context compaction."""

from __future__ import annotations

import math
import re

from .models import CompactionReport, MemoryItem

_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_]+|[^\sA-Za-z0-9_]")


def estimate_tokens(text: str) -> int:
    """Deterministic lightweight tokenizer estimate (~word/punct + char floor)."""
    if not text:
        return 0
    piece_count = len(_TOKEN_PATTERN.findall(text))
    char_estimate = math.ceil(len(text) / 4.0)
    return max(1, int(round((piece_count * 0.65) + (char_estimate * 0.35))))


class DualMemoryStore:
    """Maintains chronological episodic records and pinned semantic causal anchors.

    Compaction evicts verbose stale episodic tool payloads when total active tokens
    exceed the configured budget while ALWAYS preserving pinned causal facts and
    root-cause semantic anchors.
    """

    def __init__(self, budget_tokens: int = 220) -> None:
        self.budget_tokens = max(64, budget_tokens)
        self._episodic: list[MemoryItem] = []
        self._semantic: list[MemoryItem] = []
        self._last_report: CompactionReport | None = None
        self._initial_tokens_peak: int = 0

    def add_episodic(self, kind: str, content: str, *, pinned: bool = False) -> MemoryItem:
        item = MemoryItem(
            store="episodic",
            kind=kind,
            content=content,
            tokens=estimate_tokens(content),
            pinned=pinned,
        )
        self._episodic.append(item)
        self._initial_tokens_peak = max(self._initial_tokens_peak, self.active_tokens())
        return item

    def add_semantic(self, kind: str, content: str, *, pinned: bool = True) -> MemoryItem:
        """Record a distilled causal fact or root-cause anchor (pinned by default)."""
        for existing in self._semantic:
            if existing.kind == kind and existing.content == content:
                return existing
        item = MemoryItem(
            store="semantic",
            kind=kind,
            content=content,
            tokens=estimate_tokens(content),
            pinned=pinned,
        )
        self._semantic.append(item)
        self._initial_tokens_peak = max(self._initial_tokens_peak, self.active_tokens())
        return item

    def active_items(self) -> list[MemoryItem]:
        return [m for m in self._semantic if not m.evicted] + [
            m for m in self._episodic if not m.evicted
        ]

    def active_tokens(self) -> int:
        return sum(m.tokens for m in self.active_items())

    def semantic_anchors(self) -> list[str]:
        return [f"[{m.kind}] {m.content}" for m in self._semantic if not m.evicted]

    def compact(self, *, budget_tokens: int | None = None, keep_recent_episodic: int = 2) -> CompactionReport:
        """Compact stale episodic payloads while preserving all pinned causal anchors."""
        target_budget = max(64, budget_tokens if budget_tokens is not None else self.budget_tokens)
        tokens_before = self.active_tokens()
        pinned_items = [m for m in self.active_items() if m.pinned]
        evictable_candidates = [
            m for m in self._episodic if not m.evicted and not m.pinned
        ]

        # Protect the newest N episodic items when budget permits.
        protected_tail_ids = {m.id for m in evictable_candidates[-keep_recent_episodic:]} if keep_recent_episodic > 0 else set()
        evicted_summaries: list[str] = []
        items_evicted = 0

        # Pass 1: Evict oldest non-pinned, non-tail episodic payloads first.
        for item in evictable_candidates:
            if self.active_tokens() <= target_budget:
                break
            if item.id in protected_tail_ids:
                continue
            item.evicted = True
            snippet = " ".join(item.content.split())[:72]
            item.summary_ref = f"{item.kind}:{snippet}"
            evicted_summaries.append(item.summary_ref)
            items_evicted += 1

        # Pass 2: If still over budget, evict oldest tail items too (never pinned anchors).
        if self.active_tokens() > target_budget:
            for item in evictable_candidates:
                if self.active_tokens() <= target_budget:
                    break
                if not item.evicted:
                    item.evicted = True
                    snippet = " ".join(item.content.split())[:72]
                    item.summary_ref = f"{item.kind}:{snippet}"
                    evicted_summaries.append(item.summary_ref)
                    items_evicted += 1

        summary_text = ""
        if evicted_summaries:
            compact_digest = " | ".join(evicted_summaries[:6])
            summary_text = f"compacted({items_evicted}): {compact_digest}"
            if len(evicted_summaries) > 6:
                summary_text += f" (+{len(evicted_summaries) - 6} more)"
            # Store digest as a compact episodic marker so audit trace stays coherent.
            self._episodic.append(
                MemoryItem(
                    store="episodic",
                    kind="compaction_digest",
                    content=summary_text,
                    tokens=estimate_tokens(summary_text),
                    pinned=False,
                )
            )

        tokens_after = self.active_tokens()
        # Only report real positive reduction if compaction genuinely reduced tokens.
        tokens_saved = max(0, tokens_before - tokens_after)
        savings_pct = round((tokens_saved / tokens_before) * 100.0, 2) if tokens_before > 0 else 0.0

        report = CompactionReport(
            budget_tokens=target_budget,
            tokens_before=tokens_before,
            tokens_after=tokens_after,
            tokens_saved=tokens_saved,
            savings_pct=savings_pct,
            items_evicted=items_evicted,
            pinned_preserved=len(pinned_items),
            semantic_anchors=self.semantic_anchors(),
            summary_text=summary_text,
        )
        self._last_report = report
        return report

    def build_prompt_context(self) -> str:
        """Render the compacted memory window ready for agent reasoning."""
        sections: list[str] = []
        sem = [f"- [{m.kind}] {m.content}" for m in self._semantic if not m.evicted]
        if sem:
            sections.append("Pinned Semantic Anchors:\n" + "\n".join(sem))
        epi = [f"- ({m.kind}) {m.content}" for m in self._episodic if not m.evicted]
        if epi:
            sections.append("Active Episodic Context:\n" + "\n".join(epi))
        return "\n\n".join(sections)

    @property
    def last_report(self) -> CompactionReport | None:
        return self._last_report

    def all_items(self) -> list[MemoryItem]:
        return [m.model_copy(deep=True) for m in self._semantic + self._episodic]
