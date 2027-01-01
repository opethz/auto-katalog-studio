"""Minimalist Studio Dark Mode theme constants and Product Sans registration."""

from __future__ import annotations

from pathlib import Path

from core.platform_utils import IS_MACOS, register_process_fonts

# Studio Dark Surfaces (Google Studio / Figma / Lightroom Dark inspired)
BG_WINDOW = "#0F1011"       # Calm deepest canvas stage background
BG_STAGE = "#0F1011"        # Alias for 1:1 preview stage
BG_PANEL = "#18191B"        # Chrome: header, right sidebar, bottom strip
BG_CARD = "#212326"         # Elevated card surface
BG_CARD_HOVER = "#292C30"   # Subtle card / row hover
BG_INPUT = "#161719"        # Inputs, dropzones, segmented tracks

BORDER_CARD = "#2E3134"     # Hairline 1px card border
BORDER_DIVIDER = "#2E3134"  # Hairline 1px chrome / footer / canvas divider
BORDER_SUBTLE = "#313438"   # Input & subtle button outline
BORDER_FOCUS = "#8AB4F8"    # Active / focus accent border

# Typography Hierarchy
TEXT_PRIMARY = "#ECEEF0"
TEXT_SECONDARY = "#9AA0A6"
TEXT_MUTED = "#6E737A"

# Accents & Action Buttons
ACCENT_PRIMARY = "#8AB4F8"
ACCENT_PRIMARY_TEXT = "#041E49"

BTN_PRIMARY = "#1A73E8"
BTN_PRIMARY_HOVER = "#1557B0"

BTN_TONAL_BG = "#004A77"
BTN_TONAL_HOVER = "#085A8C"
BTN_TONAL_FG = "#C2E7FF"

BTN_SAVE = "#1E8E3E"
BTN_SAVE_HOVER = "#188038"

BTN_NEUTRAL = "#25272B"
BTN_NEUTRAL_HOVER = "#2F3237"

BTN_GHOST_BG = "#1D1F22"
BTN_GHOST_HOVER = "#272A2E"

BTN_DANGER = "#F28B82"
BTN_DANGER_HOVER = "#7A2722"

# Status Indicator Dots & Badges
DOT_READY = "#7C828A"
DOT_AI_READY = "#81C995"
DOT_BUSY = "#8AB4F8"

STATUS_CHIP_BG = "#212326"
STATUS_READY_BG = "#212326"
STATUS_READY_FG = "#9AA0A6"

STATUS_AI_READY_BG = "#142E1F"
STATUS_AI_READY_FG = "#81C995"

STATUS_BUSY_BG = "#004A77"
STATUS_BUSY_FG = "#C2E7FF"

STATUS_OFFLINE_BG = "#2A2419"
STATUS_OFFLINE_FG = "#E5C06B"

WARNING_BG = "#2D2518"
WARNING_FG = "#F2C96B"

SCROLLBAR_BTN = "#2E3134"
SCROLLBAR_BTN_HOVER = "#454950"

# Refined Minimalist Radii
CORNER_CARD = 14
CORNER_BTN = 10
CORNER_BTN_PRIMARY = 12
CORNER_BTN_TONAL = 10
CORNER_ITEM = 10
CORNER_PILL = 16

FONT_FAMILY = "Helvetica Neue" if IS_MACOS else "Segoe UI"
_FONTS_REGISTERED = False


def register_ui_fonts() -> str:
    """Register bundled Product Sans TTF privately for the current process if supported."""
    global FONT_FAMILY, _FONTS_REGISTERED
    if _FONTS_REGISTERED:
        return FONT_FAMILY
    _FONTS_REGISTERED = True

    fonts_dir = Path(__file__).resolve().parent.parent / "assets" / "fonts"
    FONT_FAMILY = register_process_fonts(fonts_dir)
    return FONT_FAMILY
