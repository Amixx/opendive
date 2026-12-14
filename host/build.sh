#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if swift build "$@"; then
  exit 0
fi

echo "swift build failed (likely stale CommandLineTools PackageDescription private.swiftinterface); falling back to direct swiftc..." >&2
mkdir -p .build/debug
swiftc -swift-version 6 \
  -target arm64-apple-macosx14.0 \
  -O \
  -framework AppKit \
  -framework ApplicationServices \
  -framework ScreenCaptureKit \
  -framework CoreGraphics \
  -framework ImageIO \
  -framework UniformTypeIdentifiers \
  Sources/OpenDiveHost/*.swift \
  -o .build/debug/opendive-host

echo "Built .build/debug/opendive-host"
