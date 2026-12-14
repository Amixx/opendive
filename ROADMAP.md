# Roadmap

OpenDive is being built in the open from day one — focused on **synchronous pair-working that knows what *"no, the other one"* means, stops before the wrong edit, and proves the right edit happened.**

- [x] **Phase 1 — Native macOS Spine (`opendive-host`)**
  - [x] Continuous `SCStream` rolling ring buffer + 16×9 tile delta detection (10.4 ms median)
  - [x] `AXUIElement` live accessibility tree snapshotter (6.8 ms median)
  - [x] `CGEvent` injector (`0x4F504456` tag) + `CGEventTap` physical-mouse override
  - [x] Always-on-top click-through transparent `NSWindow` overlay (0.01 ms draw)
  - [x] Native `AVAudioEngine` + 96 ms VAD + on-device Apple Speech with `AX contextualStrings`
- [ ] **Phase 2 — Swift-Authoritative Safety & Verified Blender Wedge**
  - [ ] Bind every proposed operation to `(session, command_id, cancel_generation, window, target, expected_effect)` inside Swift; separate *proposed*, *accepted*, and *verified*
  - [ ] Fix coordinate-unit calibration & out-of-range rejection in local/remote VLM benchmarks
  - [ ] Build local **Blender scene cleanup adapter** (stable object IDs, visibility, selection, single-step undo, post-action verifier)
  - [ ] Run counterbalanced correction-and-verification trial on private Blender scenes
- [ ] **Phase 3 — Ranked Frontier Moat Bets**
  - [ ] **#1 Temporal target ranker** (object IDs + AX + pointer trajectory + speech timing + `none`/`ask`)
  - [ ] **#2 Speculative partial-speech previews + revocation**
  - [ ] **#3 Independent outcome verifier + multi-region grounding** (GUI-Actor / FastVLM comparison)
  - [ ] **#4 Bounded MLX KV-cache comparison** (fresh state vs. prefix caching vs. rolling visual KV)
- [ ] **Phase 4 — Cross-Platform & Additional Pro Apps**
  - [ ] Windows & Linux host backends over the same JSON-RPC contract
  - [ ] Additional verified app adapters (Figma, CAD/BIM/IFC, DAWs, browsers)
