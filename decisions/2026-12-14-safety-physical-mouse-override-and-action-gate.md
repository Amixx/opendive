# Tag synthetic CGEvents and trip instant override on physical mouse movement

2026-12-14 — **[SAFETY]**

Tag every synthetic mouse/keyboard `CGEvent` emitted by `opendive-host` with a magic `eventSourceUserData` signature (`0x4F504456` / `"OPDV"`), run a `CGEventTap` that trips an immediate override/abort latch on any untagged physical mouse movement or hotkey, and gate destructive/external actions through a local sub-millisecond safety classifier before injection.

_Why._ High-speed computer use (100–300+ clicks/min) is dangerous without instant human takeover and local guardrails. Tagging synthetic events lets the host reliably distinguish agent cursor motion from physical user intervention in microseconds without polling races.
