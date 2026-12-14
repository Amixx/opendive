# Keep live input off by default (preview-only) until Swift-authoritative command contract ships

2026-12-14 — **[SAFETY]**

Default both `opendive run` and `opendive listen` to preview-only (`--dry-run` default, requiring explicit `--live-input` to inject `CGEvent`s) and `--mode local` (requiring explicit `--allow-cloud` for any remote VLM egress) until `opendive-host` (Swift) enforces an authoritative per-command contract binding session, command ID, cancellation generation, window focus, target, and post-dispatch verification.

_Why._ Polling-based Python coordination leaves race windows between stop/takeover events and `CGEvent` injection. Enforcing preview-only and offline defaults prevents accidental edits and silent cloud exfiltration while the Swift-authoritative safety contract is built.
