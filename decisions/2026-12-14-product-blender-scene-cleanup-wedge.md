# Focus first real-world wedge on Blender scene cleanup with verified object-ID adapter

2026-12-14 — **[PRODUCT]**

Target **Blender scene cleanup on private client files** as OpenDive's first concrete product wedge (e.g., *"Hide the two chairs behind the desk. No, leave the near one. Do the same in the other room."*). Build a lightweight local Blender adapter exposing stable object IDs, visibility, selection, single-step undo, and post-action outcome verification, and run a counterbalanced correction-and-verification trial against native shortcuts, scripts, and general agents.

_Why._ Pure screen pixels cannot reliably track object identity across camera moves or verify that the intended edit succeeded. Private client 3D scenes naturally demand local-first privacy, frequent mid-action redirections (*"no, the other one"*), and reversible undoable commits — generating an accumulating dataset of `(utterance, scene state, candidates, correction, verified outcome)` fixtures.
