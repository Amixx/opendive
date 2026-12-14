#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

bundle_app() {
  local bin="$1"
  local app_dir=".build/OpenDiveHost.app"
  mkdir -p "$app_dir/Contents/MacOS"
  cp "$bin" "$app_dir/Contents/MacOS/opendive-host"
  cat > "$app_dir/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleExecutable</key>
  <string>opendive-host</string>
  <key>CFBundleIdentifier</key>
  <string>dev.opendive.host</string>
  <key>CFBundleName</key>
  <string>OpenDiveHost</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>0.3.0</string>
  <key>CFBundleVersion</key>
  <string>1</string>
  <key>LSMinimumSystemVersion</key>
  <string>14.0</string>
  <key>LSUIElement</key>
  <true/>
  <key>NSMicrophoneUsageDescription</key>
  <string>OpenDive uses your microphone for local on-device voice control and sub-100ms barge-in.</string>
  <key>NSSpeechRecognitionUsageDescription</key>
  <string>OpenDive uses Apple on-device Speech Recognition to transcribe voice commands locally without cloud audio egress.</string>
</dict>
</plist>
PLIST
  codesign --force --sign - "$app_dir" >/dev/null 2>&1 || true
  echo "Bundled $app_dir"
}

if swift build "$@"; then
  bundle_app ".build/debug/opendive-host"
  exit 0
fi

echo "swift build failed (likely stale CommandLineTools PackageDescription private.swiftinterface); falling back to direct swiftc..." >&2
mkdir -p .build/debug
swiftc -swift-version 6 \
  -target arm64-apple-macosx14.0 \
  -O \
  -framework AppKit \
  -framework ApplicationServices \
  -framework AVFoundation \
  -framework CoreGraphics \
  -framework CoreMedia \
  -framework CoreVideo \
  -framework ImageIO \
  -framework ScreenCaptureKit \
  -framework Speech \
  -framework UniformTypeIdentifiers \
  -framework VideoToolbox \
  Sources/OpenDiveHost/*.swift \
  -o .build/debug/opendive-host

echo "Built .build/debug/opendive-host"
bundle_app ".build/debug/opendive-host"
