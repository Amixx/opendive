# Use two-stage barge-in: 96 ms VAD soft-pause then partial transcript confirmation

2026-12-14 — **[BARGE-IN]**

Implement two-stage voice barge-in during action execution: (1) local VAD speech onset (~96 ms / 3 frames) immediately soft-pauses pending synthetic clicks/keystrokes without tearing down the plan; (2) within ~200 ms, the streaming `SpeechAnalyzer` partial confirms whether the user issued a stop/cancel/redirect command (hard abort or re-plan) vs. ambient noise/cough (resume). Physical mouse movement remains an instant, unconditional hardware override.

_Why._ Hard-aborting on any VAD onset causes annoying false stops in noisy rooms, while waiting for a full keyword transcript (~250–350 ms) risks 1–2 extra unwanted clicks at high execution speed. Two-stage barge-in gives 96 ms reflex safety with low false-abort rates.
