# Use AX-first System 1 grounding before escalating to VLM

2026-12-14 — **[GROUNDING]**

Attempt deterministic/fuzzy grounding against the frontmost application's `AXUIElement` tree (buttons, inputs, menus, labels with exact screen bounds) before invoking a vision model, and include compact AX element context alongside dirty-rect crops when escalating to a VLM.

_Why._ Raw continuous video inference is why Skydive burns through weekly quotas in hours. On macOS, native apps and standard browsers expose exact element bounds in 10–30 ms via Accessibility APIs at zero token cost. Reserving VLM pixel grounding for non-AX canvases and ambiguous visual references slashes both latency and compute by an order of magnitude.
