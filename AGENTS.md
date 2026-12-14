# OpenDive Agent Instructions

## Repo Layout
- `host/` — Native macOS Swift 6 host (`SCStream` ring buffer, `AXUIElement`, `CGEvent` + physical-mouse override, click-through `NSWindow` overlay, `VoiceEngine` + two-stage barge-in). Build with `cd host && ./build.sh`.
- `agent/` — Python 3.12 + `uv` orchestrator (`AXGrounder`, `LocalVLMProvider`, `RemoteVLMProvider`, `SafetyGate`, `AgentLoop`, `opendive` CLI).
- `spikes/` — Isolated experiments and benchmark harnesses.
- `DECISIONS.md` + `decisions/` — Append-only architecture decision log.

## Parallel Worktrees
Each parallel agent/thread works in its own sibling worktree:
```bash
./scripts/worktree.sh new <short-name>   # creates ../opendive-<short-name>
./scripts/worktree.sh rm <short-name>    # removes it when merged
```

## Decisions
When making a durable architectural, model, or product choice:
1. Write `decisions/YYYY-MM-DD-<area>-<short-kebab-slug>.md` (H1 title, `YYYY-MM-DD — **[AREA]**`, decision, `_Why._`).
2. Append one link to `DECISIONS.md` under the date heading.

## Checks Before Pushing
Run `make check` (or `make check-agent` on Linux):
- `agent/`: `ruff check`, `ruff format --check`, `mypy src`, `vulture`, `deptry .`, `pytest -q`
- `host/`: `./build.sh` (Swift 6, 0 errors/warnings)
