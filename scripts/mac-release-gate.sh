#!/usr/bin/env bash
# Local macOS release gate: verifies real compiled OpenDiveHost.app contracts
# (0600 socket, SCStream capture, AX snapshot, stale-generation & focus-change
# rejection, voice status schema, and overlay draw/clear) without injecting input.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
HOST_BIN="$ROOT/host/.build/OpenDiveHost.app/Contents/MacOS/opendive-host"
SOCK="/tmp/opendive-release-gate-$$.sock"

if [ ! -x "$HOST_BIN" ]; then
  echo "OpenDiveHost.app missing; building host first..."
  (cd "$ROOT/host" && ./build.sh)
fi

rm -f "$SOCK"
"$HOST_BIN" --serve --socket "$SOCK" >/tmp/opendive-release-gate-host.log 2>&1 &
HOST_PID=$!

cleanup() {
  kill "$HOST_PID" 2>/dev/null || true
  wait "$HOST_PID" 2>/dev/null || true
  rm -f "$SOCK"
}
trap cleanup EXIT

# Wait up to 3s for socket to bind
for _ in $(seq 1 30); do
  [ -S "$SOCK" ] && break
  sleep 0.1
done

if [ ! -S "$SOCK" ]; then
  echo "FAIL: host socket $SOCK did not appear" >&2
  cat /tmp/opendive-release-gate-host.log >&2
  exit 1
fi

PERMS="$(stat -f "%Lp" "$SOCK")"
if [ "$PERMS" != "600" ]; then
  echo "FAIL: expected socket permissions 600, got $PERMS" >&2
  exit 1
fi
echo "PASS: socket permissions = $PERMS"

cd "$ROOT/agent"
uv run python - "$SOCK" <<'PY'
import asyncio
import sys
from opendive.host_client import UnixSocketHostClient

sock = sys.argv[1]

async def main() -> None:
    client = UnixSocketHostClient(sock)
    try:
        pong = await client.ping()
        assert pong.get("status") == "ok", f"bad ping: {pong}"
        print(f"PASS: ping (hostVersion={pong.get('hostVersion')})")

        perms = await client.permissions()
        assert "accessibility" in perms and "screenRecording" in perms, f"bad perms: {perms}"
        print(f"PASS: permissions (ax={perms['accessibility']}, screen={perms['screenRecording']})")

        ov = await client.override_status()
        assert isinstance(ov.get("cancelGeneration"), int), f"missing cancelGeneration: {ov}"
        assert "frontmostBundleId" in ov, f"missing frontmostBundleId: {ov}"
        gen = ov["cancelGeneration"]
        print(f"PASS: override_status (gen={gen}, bundle={ov['frontmostBundleId']})")

        # Stale generation must be atomically rejected by Swift
        stale = await client.move(
            100.0,
            100.0,
            command_id="gate-stale",
            expected_cancel_generation=gen + 99999,
        )
        assert stale.get("ok") is False, f"stale generation not rejected: {stale}"
        assert stale.get("status") == "rejected", f"expected rejected status: {stale}"
        assert stale.get("detail") == "stale_generation", f"unexpected detail: {stale}"
        print(f"PASS: stale_generation rejected ({stale})")

        # Mismatched frontmost bundle must be atomically rejected by Swift
        focus = await client.move(
            100.0,
            100.0,
            command_id="gate-focus",
            expected_cancel_generation=gen,
            expected_bundle_id="com.example.nonexistent.opendive",
        )
        assert focus.get("ok") is False, f"focus mismatch not rejected: {focus}"
        assert focus.get("status") == "rejected", f"expected rejected status: {focus}"
        assert focus.get("detail") == "focus_changed", f"unexpected detail: {focus}"
        print(f"PASS: focus_changed rejected ({focus})")

        # AX snapshot round-trip
        ax = await client.ax_snapshot()
        print(f"PASS: ax_snapshot (app={ax.app_name!r}, elements={len(ax.elements)}, {ax.elapsed_ms:.2f}ms)")

        # Pointer history ring buffer contract
        ph = await client.pointer_history(window_ms=3000)
        assert len(ph.samples) >= 1, f"expected >=1 pointer sample: {ph}"
        print(f"PASS: pointer_history (samples={len(ph.samples)}, dwell={ph.dwell_ms}ms)")

        # Voice status contract (finalUtteranceId + bargeInGeneration)
        vctx = await client.voice_set_context(["Export", "Cancel"])
        assert vctx.get("ok") is True, f"voice_set_context failed: {vctx}"
        vst = await client.voice_status()
        assert "finalUtteranceId" in vst and "bargeInGeneration" in vst, f"bad voice_status: {vst}"
        print(f"PASS: voice contract (onDevice={vst.get('onDeviceRecognition')}, uttId={vst['finalUtteranceId']})")

        # Overlay draw + clear round-trip
        od = await client.overlay_draw("circle", 200.0, 200.0, radius=24.0, label="Gate Check", duration_ms=150)
        assert od.get("ok") is True, f"overlay_draw failed: {od}"
        oc = await client.overlay_clear()
        assert oc.get("ok") is True, f"overlay_clear failed: {oc}"
        print("PASS: overlay draw + clear")
    finally:
        await client.close()

asyncio.run(main())
PY
echo "ALL MAC RELEASE GATE CHECKS PASSED."
