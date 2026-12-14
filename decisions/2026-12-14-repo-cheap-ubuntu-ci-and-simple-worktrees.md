# Use cheap Ubuntu-only CI for agent checks and simple sibling worktrees

2026-12-14 — **[REPO]**

Run GitHub Actions CI only on `ubuntu-latest` (with `cancel-in-progress: true`) for fast `agent/` quality gates (`ruff`, `mypy`, `vulture`, `deptry`, `pytest`), skipping 10×-cost `macos-latest` runners for now. For parallel threads on a shared machine, use `./scripts/worktree.sh new <name>` to create sibling worktrees at `../opendive-<name>`.

_Why._ `ubuntu-latest` with cached `uv` finishes in ~20–30 s at 1× CI minutes while catching regressions on every push/PR; macOS Swift host builds stay local (`make check-host`) until we need release binaries. Simple sibling worktrees prevent parallel agents from clobbering each other's files without adding per-worktree port/DB complexity.
