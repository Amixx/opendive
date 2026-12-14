# Rank frontier bets: temporal target ranker, speculative preview, outcome verifier, bounded MLX KV

2026-12-14 — **[MOAT]**

Prioritize OpenDive's moat research in four ranked experiments:
1. **Temporal target ranker** over object IDs, AX elements, pointer trajectory, speech timing, and recent selections (with explicit `none` and `ask` abstention).
2. **Speculative partial-speech preview + revocation** (prepare reversible previews while speaking; revoke on revisions).
3. **Independent outcome verifier + multi-region action head** (compare GUI-Actor-style action head, OCR, and native IDs; verify outcomes separately from planning).
4. **Bounded MLX KV-cache comparison** (benchmark fresh current state vs. `mlx-vlm` prefix caching vs. cached visual features vs. rolling visual KV on identical traces; drop rolling KV if simpler reuse ties).

_Why._ Solving *"no, the other one"*, stopping before wrong edits, and proving the right edit happened creates an accumulating workflow + verification asset that raw pixel-streaming wrappers lack, while keeping rolling KV inference as a disciplined, evidence-gated experiment.
