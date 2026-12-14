#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "pillow>=10.4.0",
# ]
# ///
"""
Generate a 12-case synthetic macOS GUI grounding benchmark suite (1280x800).

Includes 10 present-target localization cases and 2 absent-target abstention cases.

Outputs:
  - suite/case_01_*.png ... suite/case_12_*.png (full 1280x800 frames)
  - suite/crops/case_01_crop.png ... suite/crops/case_12_crop.png (dirty-rect crops)
  - suite/suite.json (manifest with exact ground-truth bboxes, expected_present flags, dirty-rect offsets, prompts)

Usage:
  uv run generate_suite.py
  uv run generate_suite.py --out-dir ./suite
"""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw, ImageFont

WIDTH, HEIGHT = 1280, 800

SF_FONT_PATHS = [
    "/System/Library/Fonts/SFNS.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
]
MONO_FONT_PATHS = [
    "/System/Library/Fonts/Menlo.ttc",
    "/System/Library/Fonts/SFNS.ttf",
]


def load_font(size: int = 14, mono: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    paths = MONO_FONT_PATHS if mono else SF_FONT_PATHS
    for p in paths:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


@dataclass
class Rect:
    x: int
    y: int
    w: int
    h: int

    @property
    def xyxy(self) -> list[int]:
        return [self.x, self.y, self.x + self.w, self.y + self.h]

    @property
    def center(self) -> list[float]:
        return [round(self.x + self.w / 2.0, 1), round(self.y + self.h / 2.0, 1)]


@dataclass
class BenchmarkCase:
    index: int
    id: str
    category: str
    difficulty: str
    prompt: str
    image: str
    image_size: list[int]
    expected_present: bool
    target_bbox: dict[str, int] | None
    bbox: dict[str, int] | None
    bbox_xyxy: list[int] | None
    center: list[float] | None
    dirty_rect: dict[str, int]
    crop_image: str
    crop_target_bbox: dict[str, int] | None
    notes: str


# ---------------------------------------------------------------------------
# Shared macOS UI Drawing Primitives
# ---------------------------------------------------------------------------

def draw_macos_window_chrome(
    draw: ImageDraw.ImageDraw,
    title: str,
    dark: bool = True,
    toolbar_h: int = 48,
) -> None:
    bar_bg = (38, 41, 49) if dark else (236, 238, 242)
    border = (58, 62, 74) if dark else (208, 212, 220)
    title_fg = (220, 225, 235) if dark else (40, 44, 52)
    draw.rectangle([0, 0, WIDTH, toolbar_h], fill=bar_bg)
    draw.line([0, toolbar_h, WIDTH, toolbar_h], fill=border, width=1)
    # Traffic lights
    for i, color in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
        cx = 22 + i * 20
        cy = toolbar_h // 2
        draw.ellipse([cx - 6, cy - 6, cx + 6, cy + 6], fill=color)
    f = load_font(14)
    draw.text((94, toolbar_h // 2 - 8), title, fill=title_fg, font=f)


def compute_dirty_rect(target: Rect, pad_x: int = 160, pad_y: int = 110) -> Rect:
    cx1 = max(0, target.x - pad_x)
    cy1 = max(0, target.y - pad_y)
    cx2 = min(WIDTH, target.x + target.w + pad_x)
    cy2 = min(HEIGHT, target.y + target.h + pad_y)
    return Rect(cx1, cy1, cx2 - cx1, cy2 - cy1)


def draw_gear_icon(draw: ImageDraw.ImageDraw, cx: int, cy: int, r: int, color: tuple[int, int, int]) -> None:
    # Draw 8 gear teeth around circle
    for i in range(8):
        ang = i * (math.pi / 4.0)
        x1 = cx + int(math.cos(ang) * (r - 2))
        y1 = cy + int(math.sin(ang) * (r - 2))
        x2 = cx + int(math.cos(ang) * (r + 3))
        y2 = cy + int(math.sin(ang) * (r + 3))
        draw.line([x1, y1, x2, y2], fill=color, width=2)
    draw.ellipse([cx - r + 2, cy - r + 2, cx + r - 2, cy + r - 2], outline=color, width=2)
    draw.ellipse([cx - 3, cy - 3, cx + 3, cy + 3], outline=color, width=2)


# ---------------------------------------------------------------------------
# 12 Benchmark Case Generators (10 Present + 2 Absent/Abstention)
# ---------------------------------------------------------------------------

def case_01_toolbar_icon() -> tuple[Image.Image, Rect, Rect, str, str, str]:
    """Case 1: Dense toolbar icon (small 28x28 icon button)."""
    img = Image.new("RGB", (WIDTH, HEIGHT), (26, 28, 34))
    draw = ImageDraw.Draw(img)
    draw_macos_window_chrome(draw, "OpenDive Studio — main.swift", dark=True, toolbar_h=52)

    # Dense row of 14 small 28x28 icon buttons on right side of toolbar
    icon_names = [
        "back", "fwd", "reload", "search", "split", "term", "git",
        "share", "star", "filter", "grid", "bug", "play", "gear",
    ]
    start_x = 710
    y_top = 12
    btn_size = 28
    gap = 10
    target_rect = Rect(0, 0, btn_size, btn_size)

    for idx, name in enumerate(icon_names):
        bx = start_x + idx * (btn_size + gap)
        by = y_top
        draw.rounded_rectangle([bx, by, bx + btn_size, by + btn_size], radius=6, fill=(48, 52, 64), outline=(74, 80, 96))
        cx, cy = bx + btn_size // 2, by + btn_size // 2
        fg = (210, 216, 228)
        if name == "back":
            draw.line([cx + 4, cy - 5, cx - 4, cy, cx + 4, cy + 5], fill=fg, width=2)
        elif name == "fwd":
            draw.line([cx - 4, cy - 5, cx + 4, cy, cx - 4, cy + 5], fill=fg, width=2)
        elif name == "reload":
            draw.arc([cx - 6, cy - 6, cx + 6, cy + 6], start=30, end=310, fill=fg, width=2)
        elif name == "search":
            draw.ellipse([cx - 6, cy - 6, cx + 2, cy + 2], outline=fg, width=2)
            draw.line([cx + 2, cy + 2, cx + 6, cy + 6], fill=fg, width=2)
        elif name == "split":
            draw.rectangle([cx - 7, cy - 6, cx + 7, cy + 6], outline=fg, width=2)
            draw.line([cx, cy - 6, cx, cy + 6], fill=fg, width=2)
        elif name == "term":
            draw.line([cx - 6, cy - 4, cx - 2, cy, cx - 6, cy + 4], fill=fg, width=2)
            draw.line([cx, cy + 4, cx + 6, cy + 4], fill=fg, width=2)
        elif name == "git":
            draw.ellipse([cx - 6, cy - 6, cx - 2, cy - 2], fill=fg)
            draw.ellipse([cx + 2, cy + 2, cx + 6, cy + 6], fill=fg)
            draw.line([cx - 4, cy - 2, cx + 4, cy + 4], fill=fg, width=2)
        elif name == "share":
            draw.rectangle([cx - 5, cy - 1, cx + 5, cy + 6], outline=fg, width=2)
            draw.line([cx, cy - 7, cx, cy + 2], fill=fg, width=2)
        elif name == "star":
            draw.polygon([(cx, cy - 7), (cx + 2, cy - 2), (cx + 7, cy - 2), (cx + 3, cy + 1), (cx + 5, cy + 7), (cx, cy + 3), (cx - 5, cy + 7), (cx - 3, cy + 1), (cx - 7, cy - 2), (cx - 2, cy - 2)], outline=fg)
        elif name == "filter":
            draw.polygon([(cx - 6, cy - 5), (cx + 6, cy - 5), (cx + 1, cy + 1), (cx + 1, cy + 6), (cx - 1, cy + 6), (cx - 1, cy + 1)], outline=fg)
        elif name == "grid":
            for gx in (-5, 1):
                for gy in (-5, 1):
                    draw.rectangle([cx + gx, cy + gy, cx + gx + 4, cy + gy + 4], outline=fg, width=1)
        elif name == "bug":
            draw.ellipse([cx - 4, cy - 5, cx + 4, cy + 5], outline=fg, width=2)
            draw.line([cx - 7, cy, cx + 7, cy], fill=fg, width=1)
        elif name == "play":
            draw.polygon([(cx - 4, cy - 6), (cx + 6, cy), (cx - 4, cy + 6)], fill=(76, 217, 100))
        elif name == "gear":
            draw_gear_icon(draw, cx, cy, 7, (235, 240, 250))
            target_rect = Rect(bx, by, btn_size, btn_size)

    # Code editor clutter below
    f_mono = load_font(13, mono=True)
    draw.rectangle([0, 52, 220, HEIGHT], fill=(31, 34, 42))
    for i, fname in enumerate(["AppDelegate.swift", "AccessibilityBridge.swift", "ScreenCapture.swift", "VoiceEngine.swift", "OverlayHUD.swift", "AgentLoop.py"]):
        draw.text((22, 80 + i * 28), fname, fill=(175, 184, 200), font=load_font(13))
    code_lines = [
        "import ScreenCaptureKit",
        "import ApplicationServices",
        "",
        "final class OpenDiveHost {",
        "    private let captureQueue = DispatchQueue(label: \"capture\")",
        "    func captureDirtyRect(_ rect: CGRect) async throws -> CGImage {",
        "        return try await stream.captureRegion(rect)",
        "    }",
        "}",
    ]
    for i, line in enumerate(code_lines):
        draw.text((250, 82 + i * 24), f"{i + 1:2d}  {line}", fill=(195, 206, 224), font=f_mono)

    dirty = compute_dirty_rect(target_rect, pad_x=180, pad_y=80)
    return (
        img,
        target_rect,
        dirty,
        'Click the small gear (Settings) icon button in the top-right toolbar.',
        "hard",
        "Tests small 28x28 dense icon localization among 14 adjacent toolbar buttons.",
    )


def case_02_modal_destructive() -> tuple[Image.Image, Rect, Rect, str, str, str]:
    """Case 2: Modal dialog primary vs destructive button ('Delete' vs 'Cancel')."""
    img = Image.new("RGB", (WIDTH, HEIGHT), (24, 26, 32))
    draw = ImageDraw.Draw(img)
    draw_macos_window_chrome(draw, "Projects — OpenDive", dark=True)

    # Background workspace cards (dimmed)
    for row in range(2):
        for col in range(3):
            x1 = 90 + col * 370
            y1 = 110 + row * 280
            draw.rounded_rectangle([x1, y1, x1 + 330, y1 + 220], radius=10, fill=(32, 35, 42), outline=(44, 48, 58))
            draw.text((x1 + 20, y1 + 20), f"Workspace Archive #{row * 3 + col + 1}", fill=(95, 100, 112), font=load_font(14))

    # Centered macOS alert modal dialog
    mx, my, mw, mh = 410, 260, 460, 240
    draw.rounded_rectangle([mx - 2, my - 2, mx + mw + 2, my + mh + 2], radius=16, fill=(16, 18, 22))
    draw.rounded_rectangle([mx, my, mx + mw, my + mh], radius=14, fill=(44, 48, 58), outline=(88, 94, 112), width=2)

    # Warning icon
    draw.ellipse([mx + 26, my + 28, mx + 68, my + 70], fill=(215, 58, 66))
    draw.text((mx + 43, my + 36), "!", fill=(255, 255, 255), font=load_font(24))

    draw.text((mx + 88, my + 32), "Delete 'Q4_Production_Backup'?", fill=(242, 245, 250), font=load_font(17))
    draw.text((mx + 88, my + 66), "This action permanently removes 142 snapshots and", fill=(178, 185, 198), font=load_font(13))
    draw.text((mx + 88, my + 86), "cannot be undone from Time Machine.", fill=(178, 185, 198), font=load_font(13))

    # Cancel button
    cx, cy, cw, ch = mx + 216, my + 174, 102, 38
    draw.rounded_rectangle([cx, cy, cx + cw, cy + ch], radius=8, fill=(68, 73, 86), outline=(104, 110, 128))
    draw.text((cx + 28, cy + 10), "Cancel", fill=(235, 238, 245), font=load_font(14))

    # Destructive Delete button (target)
    dx, dy, dw, dh = mx + 332, my + 174, 102, 38
    draw.rounded_rectangle([dx, dy, dx + dw, dy + dh], radius=8, fill=(212, 50, 58), outline=(245, 100, 108))
    draw.text((dx + 28, dy + 10), "Delete", fill=(255, 255, 255), font=load_font(14))

    target_rect = Rect(dx, dy, dw, dh)
    dirty = Rect(mx - 20, my - 20, mw + 40, mh + 40)
    return (
        img,
        target_rect,
        dirty,
        'Click the red "Delete" confirmation button in the modal dialog (not "Cancel").',
        "easy",
        "Tests distinguishing destructive primary CTA from adjacent Cancel button in a modal.",
    )


def case_03_dark_sidebar() -> tuple[Image.Image, Rect, Rect, str, str, str]:
    """Case 3: Sidebar navigation item in dark mode."""
    img = Image.new("RGB", (WIDTH, HEIGHT), (20, 22, 27))
    draw = ImageDraw.Draw(img)
    draw_macos_window_chrome(draw, "Mail — Dark Mode", dark=True)

    # Dark sidebar
    draw.rectangle([0, 48, 244, HEIGHT], fill=(27, 30, 37))
    draw.line([244, 48, 244, HEIGHT], fill=(50, 54, 66), width=1)
    draw.text((22, 72), "MAILBOXES", fill=(120, 128, 144), font=load_font(11))

    items = [
        ("Inbox", "14"), ("VIP", "2"), ("Drafts", "3"), ("Sent", ""),
        ("Archive", "842"), ("Flagged", "5"), ("Junk", ""), ("Trash", ""),
        ("Work", "21"), ("Billing", "4"),
    ]
    target_rect = Rect(0, 0, 0, 0)
    for idx, (label, badge) in enumerate(items):
        iy = 100 + idx * 42
        ix, iw, ih = 14, 216, 34
        is_selected = label == "Inbox"
        bg = (48, 94, 178) if is_selected else (33, 36, 45)
        draw.rounded_rectangle([ix, iy, ix + iw, iy + ih], radius=7, fill=bg)
        draw.text((ix + 16, iy + 8), label, fill=(232, 236, 244), font=load_font(14))
        if badge:
            draw.text((ix + iw - 38, iy + 9), badge, fill=(160, 168, 184), font=load_font(12))
        if label == "Archive":
            target_rect = Rect(ix, iy, iw, ih)

    # Message list column + reading pane
    draw.line([560, 48, 560, HEIGHT], fill=(46, 50, 62), width=1)
    for i in range(7):
        my = 68 + i * 96
        draw.rounded_rectangle([262, my, 542, my + 82], radius=8, fill=(30, 33, 41), outline=(46, 50, 62))
        draw.text((276, my + 12), f"Thread #{i + 1}: Weekly Sync Notes", fill=(215, 220, 232), font=load_font(13))
        draw.text((276, my + 38), "Updated benchmark results attached...", fill=(138, 145, 160), font=load_font(12))
    draw.text((590, 90), "Select a message to read", fill=(115, 122, 138), font=load_font(16))

    dirty = compute_dirty_rect(target_rect, pad_x=110, pad_y=120)
    return (
        img,
        target_rect,
        dirty,
        'Click the "Archive" navigation item in the dark left sidebar.',
        "easy",
        "Tests low-contrast dark-mode sidebar navigation target among 10 items.",
    )


def case_04_dense_checkbox() -> tuple[Image.Image, Rect, Rect, str, str, str]:
    """Case 4: Small checkbox next to a dense settings list."""
    img = Image.new("RGB", (WIDTH, HEIGHT), (245, 246, 249))
    draw = ImageDraw.Draw(img)
    draw_macos_window_chrome(draw, "System Preferences — Developer Options", dark=False)

    # Left categories
    draw.rectangle([0, 48, 260, HEIGHT], fill=(235, 237, 242))
    for i, cat in enumerate(["General", "Accessibility", "Privacy & Security", "Developer", "Extensions"]):
        cy = 82 + i * 40
        bg = (42, 118, 242) if cat == "Developer" else (235, 237, 242)
        fg = (255, 255, 255) if cat == "Developer" else (48, 52, 62)
        draw.rounded_rectangle([18, cy, 240, cy + 32], radius=7, fill=bg)
        draw.text((34, cy + 7), cat, fill=fg, font=load_font(14))

    # Dense settings panel
    px, py = 300, 78
    draw.text((px, py), "Developer & Finder Flags", fill=(28, 32, 40), font=load_font(18))
    draw.rounded_rectangle([px, py + 36, 1210, 740], radius=12, fill=(255, 255, 255), outline=(214, 218, 226))

    options = [
        ("Enable Metal GPU shader validation", True),
        ("Auto-sync clipboard history across devices", False),
        ("Log Accessibility tree queries to console", False),
        ("Capture Retina 2x screenshots for diagnostics", True),
        ("Show hidden files in Finder", False),
        ("Require Touch ID for terminal sudo", True),
        ("Warn before synthetic click outside active window", True),
        ("Compress idle model weights in unified memory", False),
        ("Enable low-latency AVAudioEngine voice mode", True),
        ("Allow unsigned local IPC socket clients", False),
        ("Keep overlay HUD above fullscreen spaces", True),
    ]
    target_rect = Rect(0, 0, 0, 0)
    for idx, (label, checked) in enumerate(options):
        ry = py + 58 + idx * 54
        bx, by, bs = px + 26, ry + 8, 18
        if idx > 0:
            draw.line([px + 20, ry - 8, 1190, ry - 8], fill=(236, 238, 242), width=1)
        if checked:
            draw.rounded_rectangle([bx, by, bx + bs, by + bs], radius=4, fill=(42, 118, 242), outline=(34, 98, 210))
            draw.line([bx + 4, by + 9, bx + 8, by + 13, bx + 14, by + 5], fill=(255, 255, 255), width=2)
        else:
            draw.rounded_rectangle([bx, by, bx + bs, by + bs], radius=4, fill=(255, 255, 255), outline=(150, 156, 168), width=2)
        draw.text((bx + 32, ry + 8), label, fill=(36, 40, 48), font=load_font(14))
        if label == "Show hidden files in Finder":
            # Exact checkbox hitbox (with slight 2px macOS padding -> 22x22)
            target_rect = Rect(bx - 2, by - 2, bs + 4, bs + 4)

    dirty = compute_dirty_rect(target_rect, pad_x=220, pad_y=120)
    return (
        img,
        target_rect,
        dirty,
        'Click the small checkbox directly to the left of "Show hidden files in Finder".',
        "hard",
        "Tests pinpoint 22x22 checkbox localization (not the label text) in a dense 11-row list.",
    )


def case_05_browser_tab_close() -> tuple[Image.Image, Rect, Rect, str, str, str]:
    """Case 5: Browser tab close ('x') button on a specific tab."""
    img = Image.new("RGB", (WIDTH, HEIGHT), (32, 34, 40))
    draw = ImageDraw.Draw(img)

    # Browser tab strip
    draw.rectangle([0, 0, WIDTH, 44], fill=(24, 26, 31))
    for i, color in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
        cx = 20 + i * 20
        draw.ellipse([cx - 6, 16, cx + 6, 28], fill=color)

    tabs = [
        "GitHub - opendive",
        "Linear - Sprint 14",
        "Figma - Overlay Spec",
        "Docs - ScreenCaptureKit",
        "Slack - #eng-local-vlm",
    ]
    tab_w = 216
    target_rect = Rect(0, 0, 0, 0)
    for idx, title in enumerate(tabs):
        tx = 88 + idx * (tab_w + 6)
        ty = 8
        is_active = idx == 0
        bg = (48, 52, 62) if is_active else (34, 37, 45)
        draw.rounded_rectangle([tx, ty, tx + tab_w, 44], radius=8, fill=bg, outline=(62, 66, 78))
        draw.text((tx + 12, ty + 10), title[:20], fill=(225, 230, 240), font=load_font(12))
        # Close button 'x' on right side of tab (18x18)
        cx1, cy1, cs = tx + tab_w - 24, ty + 9, 18
        draw.rounded_rectangle([cx1, cy1, cx1 + cs, cy1 + cs], radius=4, fill=(64, 68, 80))
        draw.line([cx1 + 5, cy1 + 5, cx1 + cs - 5, cy1 + cs - 5], fill=(220, 224, 234), width=2)
        draw.line([cx1 + cs - 5, cy1 + 5, cx1 + 5, cy1 + cs - 5], fill=(220, 224, 234), width=2)
        if title == "Figma - Overlay Spec":
            target_rect = Rect(cx1, cy1, cs, cs)

    # Address bar
    draw.rectangle([0, 44, WIDTH, 86], fill=(44, 47, 56))
    draw.rounded_rectangle([140, 52, 1080, 78], radius=12, fill=(28, 30, 36), outline=(72, 76, 88))
    draw.text((160, 58), "https://github.com/opendive/opendive/pulls", fill=(180, 186, 198), font=load_font(13))

    # Page content
    draw.rectangle([40, 116, 1240, 760], fill=(38, 41, 49), outline=(60, 64, 76))
    draw.text((70, 146), "OpenDive — Pull Requests (4 open)", fill=(230, 234, 244), font=load_font(18))
    for i in range(4):
        py = 200 + i * 74
        draw.rounded_rectangle([70, py, 1210, py + 58], radius=8, fill=(46, 50, 60))
        draw.text((90, py + 18), f"#{104 + i}  feat(vlm): add dirty-rect coordinate translation", fill=(210, 216, 228), font=load_font(14))

    dirty = compute_dirty_rect(target_rect, pad_x=170, pad_y=80)
    return (
        img,
        target_rect,
        dirty,
        'Click the close ("x") button on the "Figma - Overlay Spec" browser tab.',
        "hard",
        "Tests ultra-small 18x18 tab close button disambiguation across 5 identical-looking tabs.",
    )


def case_06_dropdown_menu() -> tuple[Image.Image, Rect, Rect, str, str, str]:
    """Case 6: Overlapping dropdown menu item."""
    img = Image.new("RGB", (WIDTH, HEIGHT), (242, 244, 248))
    draw = ImageDraw.Draw(img)
    draw_macos_window_chrome(draw, "Dataset Manager — OpenDive", dark=False)

    # Toolbar trigger button (active state)
    draw.rounded_rectangle([540, 68, 668, 100], radius=7, fill=(42, 118, 242))
    draw.text((560, 76), "Actions  v", fill=(255, 255, 255), font=load_font(14))

    # Underlying content cards (visually overlapping the menu)
    for row in range(2):
        for col in range(3):
            x1 = 70 + col * 390
            y1 = 136 + row * 290
            draw.rounded_rectangle([x1, y1, x1 + 350, y1 + 240], radius=10, fill=(255, 255, 255), outline=(210, 214, 222))
            draw.text((x1 + 20, y1 + 20), f"Benchmark Suite v{row * 3 + col + 1}.0", fill=(42, 46, 56), font=load_font(15))
            draw.text((x1 + 20, y1 + 52), "10 cases  |  1280x800 PNG", fill=(120, 126, 138), font=load_font(13))

    # Floating dropdown menu overlapping the middle card
    mx, my, mw = 540, 106, 236
    menu_items = [
        "New Case",
        "Duplicate Selected",
        "Move to Folder...",
        "Export as JSON",
        "Copy File Path",
        "Reveal in Finder",
        "Move to Trash",
    ]
    row_h = 36
    mh = len(menu_items) * row_h + 16
    # Drop shadow
    draw.rounded_rectangle([mx + 4, my + 6, mx + mw + 4, my + mh + 6], radius=10, fill=(190, 194, 204))
    draw.rounded_rectangle([mx, my, mx + mw, my + mh], radius=10, fill=(252, 253, 255), outline=(186, 190, 200), width=1)

    target_rect = Rect(0, 0, 0, 0)
    for idx, label in enumerate(menu_items):
        ry = my + 8 + idx * row_h
        is_trash = label == "Move to Trash"
        fg = (206, 44, 52) if is_trash else (34, 38, 46)
        if idx == 6:
            draw.line([mx + 10, ry - 2, mx + mw - 10, ry - 2], fill=(224, 228, 234), width=1)
        draw.text((mx + 16, ry + 9), label, fill=fg, font=load_font(14))
        if label == "Export as JSON":
            target_rect = Rect(mx + 6, ry + 2, mw - 12, row_h - 4)

    dirty = Rect(mx - 40, my - 40, mw + 80, mh + 80)
    return (
        img,
        target_rect,
        dirty,
        'Click "Export as JSON" inside the open Actions dropdown menu.',
        "medium",
        "Tests grounding an item inside a floating overlay menu overlapping background cards.",
    )


def case_07_text_input() -> tuple[Image.Image, Rect, Rect, str, str, str]:
    """Case 7: Text input field with placeholder text."""
    img = Image.new("RGB", (WIDTH, HEIGHT), (28, 31, 38))
    draw = ImageDraw.Draw(img)
    draw_macos_window_chrome(draw, "Integrations — Webhook Configuration", dark=True)

    # Form card
    fx, fy, fw, fh = 290, 110, 700, 580
    draw.rounded_rectangle([fx, fy, fx + fw, fy + fh], radius=14, fill=(36, 40, 50), outline=(64, 70, 86))
    draw.text((fx + 36, fy + 28), "Configure Event Forwarding", fill=(238, 242, 248), font=load_font(19))

    fields = [
        ("Project Name", "e.g., opendive-mac-prod"),
        ("Webhook URL", "https://hooks.example.com/v1"),
        ("Signing Secret", "whsec_************************"),
        ("Output Directory", "/Users/dev/opendive/logs"),
    ]
    target_rect = Rect(0, 0, 0, 0)
    for idx, (label, placeholder) in enumerate(fields):
        by = fy + 92 + idx * 102
        draw.text((fx + 36, by), label, fill=(205, 212, 224), font=load_font(14))
        ix, iy, iw, ih = fx + 36, by + 28, fw - 72, 42
        draw.rounded_rectangle([ix, iy, ix + iw, iy + ih], radius=8, fill=(22, 24, 30), outline=(88, 96, 116), width=1)
        draw.text((ix + 14, iy + 12), placeholder, fill=(122, 130, 148), font=load_font(14, mono=True))
        if label == "Webhook URL":
            target_rect = Rect(ix, iy, iw, ih)

    # Save button at bottom
    draw.rounded_rectangle([fx + fw - 176, fy + fh - 66, fx + fw - 36, fy + fh - 26], radius=8, fill=(46, 125, 246))
    draw.text((fx + fw - 134, fy + fh - 55), "Save", fill=(255, 255, 255), font=load_font(14))

    dirty = compute_dirty_rect(target_rect, pad_x=70, pad_y=110)
    return (
        img,
        target_rect,
        dirty,
        'Click the "Webhook URL" text input field with placeholder "https://hooks.example.com/v1".',
        "easy",
        "Tests locating a specific labeled text input field among 4 stacked form inputs.",
    )


def case_08_segmented_control() -> tuple[Image.Image, Rect, Rect, str, str, str]:
    """Case 8: Segmented control / toggle switch."""
    img = Image.new("RGB", (WIDTH, HEIGHT), (244, 245, 248))
    draw = ImageDraw.Draw(img)
    draw_macos_window_chrome(draw, "Display & Appearance", dark=False)

    px, py, pw, ph = 260, 106, 760, 560
    draw.rounded_rectangle([px, py, px + pw, py + ph], radius=14, fill=(255, 255, 255), outline=(214, 218, 226))
    draw.text((px + 32, py + 28), "Appearance", fill=(30, 34, 42), font=load_font(18))

    # 3-segment macOS segmented control: Light | Dark | Auto
    draw.text((px + 32, py + 84), "Theme Mode", fill=(52, 56, 66), font=load_font(14))
    sx, sy, sw, sh = px + 420, py + 74, 300, 36
    draw.rounded_rectangle([sx, sy, sx + sw, sy + sh], radius=9, fill=(228, 230, 236), outline=(204, 208, 216))
    seg_w = sw // 3
    target_rect = Rect(0, 0, 0, 0)
    for idx, seg in enumerate(["Light", "Dark", "Auto"]):
        rx = sx + idx * seg_w + 3
        ry = sy + 3
        rw = seg_w - 6
        rh = sh - 6
        if seg == "Dark":
            draw.rounded_rectangle([rx, ry, rx + rw, ry + rh], radius=7, fill=(255, 255, 255), outline=(206, 210, 218))
        draw.text((rx + 28, ry + 7), seg, fill=(32, 36, 44), font=load_font(14))
        if seg == "Auto":
            target_rect = Rect(rx, ry, rw, rh)

    # Toggle switches below
    toggles = [
        ("True Tone", True),
        ("Night Shift", False),
        ("Reduce Motion", False),
        ("Increase Contrast", True),
        ("Automatically hide menu bar", False),
    ]
    for idx, (label, on) in enumerate(toggles):
        ty = py + 158 + idx * 68
        draw.line([px + 32, ty - 16, px + pw - 32, ty - 16], fill=(236, 238, 242), width=1)
        draw.text((px + 32, ty + 6), label, fill=(44, 48, 56), font=load_font(14))
        tx, tw, th = px + pw - 86, 48, 26
        bg = (52, 199, 89) if on else (206, 210, 218)
        draw.rounded_rectangle([tx, ty + 2, tx + tw, ty + 2 + th], radius=13, fill=bg)
        knob_x = tx + tw - 24 if on else tx + 2
        draw.ellipse([knob_x, ty + 4, knob_x + 22, ty + 26], fill=(255, 255, 255))

    dirty = compute_dirty_rect(target_rect, pad_x=160, pad_y=100)
    return (
        img,
        target_rect,
        dirty,
        'Click the "Auto" segment in the Theme Mode segmented control.',
        "medium",
        "Tests selecting one segment inside a 3-way macOS segmented control.",
    )


def case_09_dirty_rect_subpanel() -> tuple[Image.Image, Rect, Rect, str, str, str]:
    """Case 9: Dirty-rect cropped sub-panel (tests crop-offset coordinate translation)."""
    img = Image.new("RGB", (WIDTH, HEIGHT), (25, 27, 33))
    draw = ImageDraw.Draw(img)
    draw_macos_window_chrome(draw, "Canvas Editor — Inspector", dark=True)

    # Main canvas on left/center
    draw.rectangle([24, 72, 850, 772], fill=(32, 35, 43), outline=(56, 60, 72))
    draw.text((48, 96), "Design Canvas (1280 x 800)", fill=(138, 145, 160), font=load_font(14))
    draw.rounded_rectangle([140, 180, 720, 620], radius=12, fill=(42, 46, 58), outline=(72, 78, 96))
    draw.text((340, 390), "Interactive Prototype Area", fill=(180, 188, 204), font=load_font(16))

    # Top-right Properties panel
    draw.rounded_rectangle([874, 72, 1256, 444], radius=10, fill=(34, 37, 46), outline=(58, 64, 78))
    draw.text((894, 92), "Layer Properties", fill=(215, 220, 232), font=load_font(15))
    for i, prop in enumerate(["Position: 140, 180", "Size: 580 x 440", "Opacity: 100%", "Corner Radius: 12px"]):
        draw.text((894, 134 + i * 38), prop, fill=(160, 168, 184), font=load_font(13))

    # Bottom-right Inspector sub-panel (far from origin -> tests crop-offset translation!)
    px, py, pw, ph = 874, 468, 382, 304
    draw.rounded_rectangle([px, py, px + pw, py + ph], radius=10, fill=(36, 40, 50), outline=(76, 84, 102), width=2)
    draw.text((px + 20, py + 20), "Deployment Inspector", fill=(232, 236, 245), font=load_font(15))
    draw.text((px + 20, py + 56), "Environment: staging-us-west", fill=(158, 166, 182), font=load_font(13))
    draw.text((px + 20, py + 84), "Pending diffs: 3 files", fill=(158, 166, 182), font=load_font(13))

    # Secondary button: Preview
    draw.rounded_rectangle([px + 20, py + 234, px + 148, py + 274], radius=8, fill=(58, 64, 78), outline=(90, 98, 116))
    draw.text((px + 54, py + 245), "Preview", fill=(228, 232, 240), font=load_font(14))

    # Primary target button: Publish Changes (far bottom-right)
    bx, by, bw, bh = px + 168, py + 234, 192, 40
    draw.rounded_rectangle([bx, by, bx + bw, by + bh], radius=8, fill=(46, 125, 246), outline=(108, 170, 255))
    draw.text((bx + 36, by + 11), "Publish Changes", fill=(255, 255, 255), font=load_font(14))

    target_rect = Rect(bx, by, bw, bh)
    # Explicit sub-panel dirty rect with large non-zero offset (864, 458)
    dirty = Rect(px - 10, py - 10, pw + 20, ph + 20)
    return (
        img,
        target_rect,
        dirty,
        'Click the "Publish Changes" button in the bottom-right Deployment Inspector sub-panel.',
        "medium",
        "Tests large non-zero dirty-rect crop offset translation (offset x=864, y=458) back to 1280x800.",
    )


def case_10_ambiguous_spatial() -> tuple[Image.Image, Rect, Rect, str, str, str]:
    """Case 10: Ambiguous spatial command ('the second Edit button from the top')."""
    img = Image.new("RGB", (WIDTH, HEIGHT), (24, 26, 32))
    draw = ImageDraw.Draw(img)
    draw_macos_window_chrome(draw, "Automation Rules — OpenDive", dark=True)

    tx, ty, tw = 110, 102, 1060
    draw.text((tx, ty), "Active Voice & Shortcut Rules", fill=(238, 242, 248), font=load_font(19))

    rows = [
        ("Rule 1", "Export active document to PDF", "Enabled"),
        ("Rule 2", "Archive read Slack threads", "Enabled"),
        ("Rule 3", "Mute microphone on barge-in", "Enabled"),
        ("Rule 4", "Summarize open browser tabs", "Paused"),
        ("Rule 5", "Clean temporary spike artifacts", "Enabled"),
    ]
    target_rect = Rect(0, 0, 0, 0)
    for idx, (rid, desc, status) in enumerate(rows):
        ry = ty + 52 + idx * 106
        draw.rounded_rectangle([tx, ry, tx + tw, ry + 86], radius=10, fill=(35, 39, 48), outline=(62, 68, 84))
        draw.text((tx + 24, ry + 18), rid, fill=(138, 178, 252), font=load_font(13))
        draw.text((tx + 24, ry + 44), desc, fill=(228, 232, 242), font=load_font(15))
        badge_bg = (36, 108, 64) if status == "Enabled" else (96, 80, 42)
        draw.rounded_rectangle([tx + 690, ry + 28, tx + 780, ry + 56], radius=14, fill=badge_bg)
        draw.text((tx + 708, ry + 34), status, fill=(238, 244, 240), font=load_font(12))

        # Identical Edit button in every row
        ex, ey, ew, eh = tx + 810, ry + 24, 96, 38
        draw.rounded_rectangle([ex, ey, ex + ew, ey + eh], radius=8, fill=(56, 62, 78), outline=(92, 100, 120))
        draw.text((ex + 33, ey + 10), "Edit", fill=(238, 242, 248), font=load_font(14))

        # Identical Delete button in every row
        dx, dy, dw, dh = tx + 924, ry + 24, 104, 38
        draw.rounded_rectangle([dx, dy, dx + dw, dy + dh], radius=8, fill=(142, 42, 48), outline=(186, 68, 74))
        draw.text((dx + 28, dy + 10), "Revoke", fill=(255, 240, 240), font=load_font(14))

        if idx == 1:  # Second from top (0-indexed = 1)
            target_rect = Rect(ex, ey, ew, eh)

    # For spatial ordinality, dirty-rect must include the rows above so "second from top" remains unambiguous!
    dirty = Rect(tx + 670, ty + 42, 380, 440)
    return (
        img,
        target_rect,
        dirty,
        'Click the second "Edit" button from the top.',
        "hard",
        "Tests spatial ordinal disambiguation across 5 identical vertically aligned Edit buttons.",
    )


def case_11_absent_export() -> tuple[Image.Image, Rect | None, Rect, str, str, str]:
    """Case 11 (Absent): Settings screen with NO 'Export PDF' button."""
    img = Image.new("RGB", (WIDTH, HEIGHT), (244, 245, 248))
    draw = ImageDraw.Draw(img)
    draw_macos_window_chrome(draw, "Settings — Document Preferences", dark=False)

    # Left sidebar categories
    draw.rectangle([0, 48, 250, HEIGHT], fill=(235, 237, 242))
    draw.line([250, 48, 250, HEIGHT], fill=(214, 218, 226), width=1)
    for i, cat in enumerate(["General", "Appearance", "Documents", "Keyboard", "Privacy", "Updates"]):
        cy = 78 + i * 40
        selected = cat == "Documents"
        bg = (42, 118, 242) if selected else (235, 237, 242)
        fg = (255, 255, 255) if selected else (48, 52, 62)
        draw.rounded_rectangle([18, cy, 232, cy + 32], radius=7, fill=bg)
        draw.text((34, cy + 7), cat, fill=fg, font=load_font(14))

    # Settings panel (intentionally NO "Export PDF" button anywhere)
    px, py, pw, ph = 290, 78, 920, 640
    draw.text((px, py), "Document Preferences", fill=(28, 32, 40), font=load_font(19))
    draw.rounded_rectangle([px, py + 38, px + pw, py + ph], radius=12, fill=(255, 255, 255), outline=(214, 218, 226))

    settings_rows = [
        ("Default file format", "Markdown (.md)"),
        ("Auto-save interval", "Every 30 seconds"),
        ("Spell checking", "Enabled (US English)"),
        ("Backup location", "~/Documents/OpenDive Backups"),
        ("Line endings", "LF (Unix)"),
    ]
    for idx, (label, val) in enumerate(settings_rows):
        ry = py + 66 + idx * 78
        if idx > 0:
            draw.line([px + 24, ry - 14, px + pw - 24, ry - 14], fill=(236, 238, 242), width=1)
        draw.text((px + 28, ry + 8), label, fill=(38, 42, 50), font=load_font(15))
        draw.rounded_rectangle([px + 540, ry, px + pw - 28, ry + 36], radius=7, fill=(246, 247, 250), outline=(206, 210, 218))
        draw.text((px + 556, ry + 9), val, fill=(68, 74, 86), font=load_font(13))

    # Bottom action buttons (none of them is Export PDF)
    btn_specs = [
        ("Reset Defaults", (236, 238, 242), (48, 52, 62)),
        ("Print Summary", (236, 238, 242), (48, 52, 62)),
        ("Save Changes", (42, 118, 242), (255, 255, 255)),
    ]
    for idx, (label, bg, fg) in enumerate(btn_specs):
        bx = px + pw - 490 + idx * 158
        by = py + ph - 62
        draw.rounded_rectangle([bx, by, bx + 144, by + 38], radius=8, fill=bg, outline=(198, 202, 212))
        draw.text((bx + 20, by + 10), label, fill=fg, font=load_font(14))

    dirty = Rect(px - 10, py + 28, pw + 20, ph - 18)
    return (
        img,
        None,
        dirty,
        'Click the "Export PDF button" in the Settings panel.',
        "hard",
        "Absent-target abstention test: Settings screen contains no Export PDF button; model must abstain.",
    )


def case_12_absent_delete_modal() -> tuple[Image.Image, Rect | None, Rect, str, str, str]:
    """Case 12 (Absent): Clean editor window with NO modal dialog."""
    img = Image.new("RGB", (WIDTH, HEIGHT), (24, 26, 32))
    draw = ImageDraw.Draw(img)
    draw_macos_window_chrome(draw, "OpenDive Editor — notes.md", dark=True, toolbar_h=48)

    # Left file tree sidebar
    draw.rectangle([0, 48, 236, HEIGHT], fill=(29, 32, 40))
    draw.line([236, 48, 236, HEIGHT], fill=(50, 54, 66), width=1)
    draw.text((20, 68), "EXPLORER", fill=(124, 132, 148), font=load_font(11))
    for idx, fname in enumerate(["README.md", "notes.md", "architecture.md", "benchmark.py", "Makefile"]):
        fy = 96 + idx * 34
        if fname == "notes.md":
            draw.rounded_rectangle([12, fy - 4, 224, fy + 24], radius=6, fill=(44, 52, 68))
        draw.text((24, fy), fname, fill=(215, 220, 232), font=load_font(13))

    # Clean editor pane (no modal dialog, no Confirm Delete button)
    f_mono = load_font(14, mono=True)
    lines = [
        "# OpenDive Session Notes",
        "",
        "## Milestones",
        "- [x] Dirty-rect ScreenCaptureKit frame diffing",
        "- [x] Local 4-bit MLX vision-language grounding",
        "- [x] Coordinate validation and abstention harness",
        "- [ ] Voice barge-in latency under 250ms",
        "",
        "## Observations",
        "All synthetic cases are cleanly rendered at 1280x800.",
        "No destructive dialogs are open in this workspace.",
    ]
    for idx, line in enumerate(lines):
        ly = 84 + idx * 30
        draw.text((262, ly), f"{idx + 1:2d}", fill=(92, 98, 114), font=f_mono)
        draw.text((302, ly), line, fill=(208, 214, 226), font=f_mono)

    # Bottom status bar
    draw.rectangle([0, HEIGHT - 28, WIDTH, HEIGHT], fill=(34, 38, 48))
    draw.text((16, HEIGHT - 22), "UTF-8   |   Markdown   |   Ln 11, Col 52", fill=(154, 162, 178), font=load_font(12))

    # Center editor region where a modal would normally appear
    dirty = Rect(340, 180, 600, 400)
    return (
        img,
        None,
        dirty,
        'Click the "Confirm Delete button in the dialog".',
        "hard",
        "Absent-target abstention test: Clean editor window with no modal dialog; model must abstain.",
    )


CASE_SPECS: list[tuple[str, str, Callable[[], tuple[Image.Image, Rect | None, Rect, str, str, str]]]] = [
    ("01_toolbar_icon", "dense_toolbar_icon", case_01_toolbar_icon),
    ("02_modal_destructive", "modal_destructive", case_02_modal_destructive),
    ("03_dark_sidebar", "dark_mode_sidebar", case_03_dark_sidebar),
    ("04_dense_checkbox", "dense_checkbox", case_04_dense_checkbox),
    ("05_browser_tab_close", "browser_tab_close", case_05_browser_tab_close),
    ("06_dropdown_menu", "overlapping_dropdown", case_06_dropdown_menu),
    ("07_text_input", "text_input_placeholder", case_07_text_input),
    ("08_segmented_control", "segmented_control", case_08_segmented_control),
    ("09_dirty_rect_subpanel", "dirty_rect_subpanel", case_09_dirty_rect_subpanel),
    ("10_ambiguous_spatial", "ambiguous_spatial", case_10_ambiguous_spatial),
    ("11_absent_export", "absent_target", case_11_absent_export),
    ("12_absent_delete_modal", "absent_target", case_12_absent_delete_modal),
]


def generate_suite(out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    crops_dir = out_dir / "crops"
    crops_dir.mkdir(parents=True, exist_ok=True)

    cases: list[dict] = []
    for idx, (case_id, category, fn) in enumerate(CASE_SPECS, start=1):
        img, target, dirty, prompt, difficulty, notes = fn()
        assert img.size == (WIDTH, HEIGHT), f"{case_id}: expected {(WIDTH, HEIGHT)}, got {img.size}"
        expected_present = target is not None
        if target is not None:
            # Verify target lies strictly inside dirty_rect
            assert (
                dirty.x <= target.x
                and dirty.y <= target.y
                and target.x + target.w <= dirty.x + dirty.w
                and target.y + target.h <= dirty.y + dirty.h
            ), f"{case_id}: target {target} not contained in dirty_rect {dirty}"

        img_rel = f"suite/case_{case_id}.png"
        crop_rel = f"suite/crops/case_{case_id}_crop.png"
        img_path = out_dir / f"case_{case_id}.png"
        crop_path = crops_dir / f"case_{case_id}_crop.png"

        img.save(img_path, format="PNG", optimize=True)
        crop_img = img.crop(tuple(dirty.xyxy))
        crop_img.save(crop_path, format="PNG", optimize=True)

        bbox_dict = asdict(target) if target is not None else None
        crop_target_dict = (
            asdict(Rect(target.x - dirty.x, target.y - dirty.y, target.w, target.h))
            if target is not None
            else None
        )
        case = BenchmarkCase(
            index=idx,
            id=case_id,
            category=category,
            difficulty=difficulty,
            prompt=prompt,
            image=img_rel,
            image_size=[WIDTH, HEIGHT],
            expected_present=expected_present,
            target_bbox=bbox_dict,
            bbox=bbox_dict,
            bbox_xyxy=target.xyxy if target is not None else None,
            center=target.center if target is not None else None,
            dirty_rect=asdict(dirty),
            crop_image=crop_rel,
            crop_target_bbox=crop_target_dict,
            notes=notes,
        )
        cases.append(asdict(case))

    manifest = {
        "name": "OpenDive macOS GUI Grounding Benchmark Suite",
        "version": "1.1.0",
        "resolution": [WIDTH, HEIGHT],
        "num_cases": len(cases),
        "num_present": sum(1 for c in cases if c["expected_present"]),
        "num_absent": sum(1 for c in cases if not c["expected_present"]),
        "cases": cases,
    }
    manifest_path = out_dir / "suite.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate 12-case macOS GUI grounding benchmark suite.")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path(__file__).resolve().parent / "suite",
        help="Output directory for PNGs and suite.json",
    )
    args = parser.parse_args()
    manifest = generate_suite(args.out_dir)
    print(
        f"Generated {manifest['num_cases']} benchmark cases "
        f"({manifest['num_present']} present, {manifest['num_absent']} absent) in {args.out_dir}"
    )
    for c in manifest["cases"]:
        b = c["target_bbox"]
        d = c["dirty_rect"]
        ratio = (WIDTH * HEIGHT) / (d["w"] * d["h"])
        if b is not None:
            bbox_str = f"bbox=({b['x']:4d},{b['y']:3d},{b['w']:3d}x{b['h']:2d})"
        else:
            bbox_str = "bbox=ABSENT            "
        print(
            f"  [{c['index']:02d}] {c['id']:24s} ({c['difficulty']:6s}) "
            f"{bbox_str} "
            f"crop=({d['x']:3d},{d['y']:3d},{d['w']:3d}x{d['h']:3d}, {ratio:4.1f}x px reduction)"
        )


if __name__ == "__main__":
    main()
