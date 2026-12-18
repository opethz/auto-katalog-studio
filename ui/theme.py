"""Material Design 3 / Google Dark Mode theme constants and Product Sans registration."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path

# Material Design 3 / Google Dark Mode Surfaces
BG_WINDOW = "#131314"       # Deepest canvas background
BG_PANEL = "#1E1F20"        # Header, sidebar, bottom strip
BG_CARD = "#282A2C"         # Surface container / cards
BG_CARD_HOVER = "#323437"
BG_INPUT = "#202124"        # Text fields & inputs

BORDER_SUBTLE = "#3C4043"   # Soft outline / input border
BORDER_DIVIDER = "#2D2F31"  # Header / footer 1px divider
BORDER_FOCUS = "#A8C7FA"

# Typography Hierarchy
TEXT_PRIMARY = "#E3E3E3"
TEXT_SECONDARY = "#9AA0A6"
TEXT_MUTED = "#70757A"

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

BTN_NEUTRAL = "#303134"
BTN_NEUTRAL_HOVER = "#3C4043"

BTN_DANGER = "#F28B82"
BTN_DANGER_HOVER = "#B3261E"

# Status Chips & Badges
STATUS_READY_BG = "#282A2C"
STATUS_READY_FG = "#9AA0A6"

STATUS_AI_READY_BG = "#133A22"
STATUS_AI_READY_FG = "#81C995"

STATUS_BUSY_BG = "#004A77"
STATUS_BUSY_FG = "#C2E7FF"

STATUS_OFFLINE_BG = "#33291A"
STATUS_OFFLINE_FG = "#FDD663"

WARNING_BG = "#33291A"
WARNING_FG = "#FDD663"

SCROLLBAR_BTN = "#3C4043"
SCROLLBAR_BTN_HOVER = "#5F6368"

# Material 3 Radii
CORNER_CARD = 16
CORNER_BTN = 18
CORNER_BTN_PRIMARY = 20
CORNER_BTN_TONAL = 18
CORNER_ITEM = 12
CORNER_PILL = 16

FONT_FAMILY = "Segoe UI"
_FONTS_REGISTERED = False


def register_ui_fonts() -> str:
    """Register bundled Product Sans TTF privately for the Windows process if available."""
    global FONT_FAMILY, _FONTS_REGISTERED
    if _FONTS_REGISTERED:
        return FONT_FAMILY
    _FONTS_REGISTERED = True

    fonts_dir = Path(__file__).resolve().parent.parent / "assets" / "fonts"
    if os.name == "nt" and fonts_dir.exists():
        loaded_any = False
        try:
            gdi32 = ctypes.windll.gdi32
            for ttf in sorted(fonts_dir.glob("*.ttf")):
                if "product" in ttf.name.lower():
                    res = gdi32.AddFontResourceExW(str(ttf.resolve()), 0x10, 0)
                    if res > 0:
                        loaded_any = True
        except Exception:
            loaded_any = False
        if loaded_any:
            FONT_FAMILY = "Product Sans"
            return FONT_FAMILY

    FONT_FAMILY = "Segoe UI"
    return FONT_FAMILY
