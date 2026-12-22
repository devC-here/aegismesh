import type { AgentRole, CompactionReport, MemoryItem } from "./types";

/**
 * Deterministic token estimator calibrated closely to cl100k/o200k ratios
 * (word tokens + punctuation/code symbol overhead).
 */
export function estimateTokens(text: string): number {
  if (!text) return 0;
  const words = text.trim().split(/\s+/).filter(Boolean).length;
  const punct = (text.match(/[{}[\](),.;:="'<>+\-*/_]/g) ?? []).length;
  return Math.max(1, Math.ceil(words * 1.15 + punct * 0.35 + text.length / 28));
}

export class DualMemoryStore {
  private items: MemoryItem[] = [];
  private budgetTokens: number;
  private lastCompaction: CompactionReport = {
    compacted: false,
    budgetTokens: 480,
    tokensBefore: 0,
    tokensAfter: 0,
    tokensSaved: 0,
    savingsPct: 0,
    evictedCount: 0,
    pinnedRetained: 0,
    summaryNote: "No compaction triggered yet.",
    timestamp: new Date().toISOString(),
  };

  constructor(budgetTokens = 480) {
    this.budgetTokens = budgetTokens;
    this.lastCompaction.budgetTokens = budgetTokens;
  }

  add(
    kind: MemoryItem["kind"],
    agent: AgentRole | "system",
    title: string,
    content: string,
    pinned = false
  ): MemoryItem {
    const item: MemoryItem = {
      id: `mem-${this.items.length + 1}`,
      kind,
      agent,
      title,
      content,
      tokens: estimateTokens(`${title}\n${content}`),
      pinned,
      timestamp: new Date().toISOString(),
      evicted: false,
    };
    this.items.push(item);
    return item;
  }

  getItems(): MemoryItem[] {
    return this.items.map((item) => ({ ...item }));
  }

  getActiveTokens(): number {
    return this.items.filter((i) => !i.evicted).reduce((sum, i) => sum + i.tokens, 0);
  }

  getTotalRecordedTokens(): number {
    return this.items.reduce((sum, i) => sum + i.tokens, 0);
  }

  getCompactionReport(): CompactionReport {
    return { ...this.lastCompaction };
  }

  /**
   * Token-budget context compaction:
   * - ALWAYS preserves pinned root-cause & causal anchors and semantic facts.
   * - Evicts oldest unpinned episodic dumps until active tokens fit budget.
   * - Synthesizes a compact semantic summary note replacing evicted items.
   */
  compact(force = false): CompactionReport {
    const active = this.items.filter((i) => !i.evicted);
    const tokensBefore = active.reduce((s, i) => s + i.tokens, 0);
    if (!force && tokensBefore <= this.budgetTokens) {
      const report: CompactionReport = {
        compacted: false,
        budgetTokens: this.budgetTokens,
        tokensBefore,
        tokensAfter: tokensBefore,
        tokensSaved: 0,
        savingsPct: 0,
        evictedCount: 0,
        pinnedRetained: active.filter((i) => i.pinned).length,
        summaryNote: `Within budget (${tokensBefore}/${this.budgetTokens} tokens).`,
        timestamp: new Date().toISOString(),
      };
      this.lastCompaction = report;
      return report;
    }

    const candidates = active.filter((i) => !i.pinned && i.kind === "episodic");
    const evictedTitles: string[] = [];
    let current = tokensBefore;
    let evictedCount = 0;

    for (const item of candidates) {
      if (current <= this.budgetTokens && !force) break;
      if (force && current <= Math.floor(this.budgetTokens * 0.72) && evictedCount >= 1) break;
      item.evicted = true;
      current -= item.tokens;
      evictedCount += 1;
      evictedTitles.push(item.title);
    }

    let summaryNote = "No unpinned episodic entries available to evict.";
    if (evictedCount > 0) {
      const compactedText = `Compacted ${evictedCount} episodic payloads: ${evictedTitles.slice(0, 4).join(", ")}${evictedTitles.length > 4 ? ` (+${evictedTitles.length - 4} more)` : ""}.`;
      const summaryItem = this.add(
        "semantic",
        "SupervisorPlanner",
        "Context Compaction Digest",
        compactedText,
        true
      );
      current += summaryItem.tokens;
      summaryNote = compactedText;
    }

    const tokensAfter = this.items.filter((i) => !i.evicted).reduce((s, i) => s + i.tokens, 0);
    const tokensSaved = Math.max(0, tokensBefore - tokensAfter);
    const savingsPct =
      tokensBefore > 0 ? Number(((tokensSaved / tokensBefore) * 100).toFixed(1)) : 0;

    const report: CompactionReport = {
      compacted: evictedCount > 0,
      budgetTokens: this.budgetTokens,
      tokensBefore,
      tokensAfter,
      tokensSaved,
      savingsPct,
      evictedCount,
      pinnedRetained: this.items.filter((i) => !i.evicted && i.pinned).length,
      summaryNote,
      timestamp: new Date().toISOString(),
    };
    this.lastCompaction = report;
    return report;
  }
}
