"""Minimalist Right Inspector Panel with product drag lock, Canva-style color tools, and collapsible accordions."""

from __future__ import annotations

from pathlib import Path
from tkinter import colorchooser
from typing import Callable, Dict, List, Optional, Sequence

import customtkinter as ctk

from core.bg_remover import (
    ENGINE_APPLE_VISION,
    ENGINE_BIREFNET,
    ENGINE_ISNET_COREML,
    BackgroundRemover,
)
from core.color_extractor import (
    get_auto_contrast_text_color,
    is_valid_hex,
    pick_harmonious_gradient_colors,
)
from core.platform_utils import (
    IS_MACOS,
    compute_mousewheel_scroll_units,
    default_bg_engine,
    get_scroll_increment,
    save_button_label,
)
from core.template_manager import LayerConfig
from ui import theme

MACOS_BG_ENGINE_OPTIONS: List[tuple[str, str]] = [
    ("Apple Vision (Apple Silicon)", ENGINE_APPLE_VISION),
    ("ISNet (CoreML)", ENGINE_ISNET_COREML),
    ("BiRefNet (Detail)", ENGINE_BIREFNET),
]
_LABEL_TO_ENGINE: Dict[str, str] = {label: eid for label, eid in MACOS_BG_ENGINE_OPTIONS}
_ENGINE_TO_LABEL: Dict[str, str] = {eid: label for label, eid in MACOS_BG_ENGINE_OPTIONS}
_ENGINE_SHORT_SUMMARY: Dict[str, str] = {
    ENGINE_APPLE_VISION: "Apple Vision",
    ENGINE_ISNET_COREML: "ISNet CoreML",
    ENGINE_BIREFNET: "BiRefNet",
}

GRADIENT_DIRECTION_BUTTONS: List[tuple[str, str]] = [
    ("→", "horizontal"),
    ("↓", "vertical"),
    ("↘", "diag_tl_br"),
    ("↗", "diag_bl_tr"),
    ("◉", "radial"),
]


def bind_entry_focus_border(entry: ctk.CTkEntry) -> None:
    """Apply subtle #8AB4F8 focus ring on entry FocusIn and restore BORDER_SUBTLE on FocusOut."""
    entry.bind(
        "<FocusIn>",
        lambda _e, w=entry: w.configure(border_color=theme.BORDER_FOCUS) if w.winfo_exists() else None,
        add="+",
    )
    entry.bind(
        "<FocusOut>",
        lambda _e, w=entry: w.configure(border_color=theme.BORDER_SUBTLE) if w.winfo_exists() else None,
        add="+",
    )


class SmoothScrollableFrame(ctk.CTkScrollableFrame):
    """CTkScrollableFrame tuned for smooth Windows & macOS scrolling and glitch-free accordion resize."""

    def _set_scroll_increments(self) -> None:
        inc = get_scroll_increment()
        self._parent_canvas.configure(xscrollincrement=inc, yscrollincrement=inc)

    def _is_cursor_inside(self, event) -> bool:
        if not self._parent_frame.winfo_exists():
            return False
        rx = self._parent_frame.winfo_rootx()
        ry = self._parent_frame.winfo_rooty()
        rw = self._parent_frame.winfo_width()
        rh = self._parent_frame.winfo_height()
        x_root = getattr(event, "x_root", -1)
        y_root = getattr(event, "y_root", -1)
        return rx <= x_root <= (rx + rw) and ry <= y_root <= (ry + rh)

    def _mouse_wheel_all(self, event):
        if not self.winfo_exists() or not self._is_cursor_inside(event):
            return None
        widget = getattr(event, "widget", None)
        if isinstance(widget, ctk.CTkTextbox):
            return None

        units = compute_mousewheel_scroll_units(event)
        if units is None or units == 0:
            return None

        if self._shift_pressed:
            if self._parent_canvas.xview() != (0.0, 1.0):
                self._parent_canvas.xview_scroll(units, "units")
                return "break"
        else:
            if self._parent_canvas.yview() != (0.0, 1.0):
                self._parent_canvas.yview_scroll(units, "units")
                return "break"
        return None

    def refresh_scrollregion(self, immediate: bool = False) -> None:
        if not self.winfo_exists():
            return
        if immediate:
            self._update_scrollregion_now()
        else:
            self.after_idle(self._update_scrollregion_now)

    def _update_scrollregion_now(self) -> None:
        if not self.winfo_exists():
            return
        try:
            self.update_idletasks()
            canvas = self._parent_canvas
            req_h = max(1, int(self.winfo_reqheight()))
            req_w = max(1, int(self.winfo_reqwidth()))
            cv_h = max(1, int(canvas.winfo_height()))
            cv_w = max(1, int(canvas.winfo_width()))
            canvas.configure(scrollregion=(0, 0, max(cv_w, req_w), req_h))
            if req_h <= cv_h:
                canvas.yview_moveto(0.0)
        except Exception:
            pass


class InspectorPanel(ctk.CTkFrame):
    """Scrollable right inspector (~362px) with minimalist Studio Dark styling and sticky action footer."""

    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        on_setting_changed: Callable[[], None],
        on_remove_bg_toggled: Callable[[bool], None],
        on_color_changed: Callable[[], None],
        on_eyedropper_toggled: Callable[[bool], None],
        on_auto_gradient: Callable[[], None],
        on_ai_fill: Callable[[], None],
        on_reset_text_slot_pos: Callable[[str], None],
        on_pick_watermark: Callable[[], None],
        on_watermark_style_changed: Callable[[], None],
        on_watermark_style_committed: Callable[[], None],
        on_reset_watermark_pos: Callable[[], None],
        on_save_jpg: Callable[[], None],
        on_copy_clipboard: Callable[[], None],
        on_open_output: Callable[[], None],
        on_bg_engine_changed: Optional[Callable[[str], None]] = None,
        on_product_drag_lock_toggled: Optional[Callable[[bool], None]] = None,
        on_reset_product_positions: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(
            parent,
            fg_color=theme.BG_PANEL,
            border_color=theme.BORDER_DIVIDER,
            border_width=1,
            corner_radius=theme.CORNER_CARD,
            width=362,
        )
        self.pack_propagate(False)

        self.on_setting_changed = on_setting_changed
        self.on_remove_bg_toggled = on_remove_bg_toggled
        self.on_color_changed = on_color_changed
        self.on_eyedropper_toggled = on_eyedropper_toggled
        self.on_auto_gradient = on_auto_gradient
        self.on_ai_fill = on_ai_fill
        self.on_reset_text_slot_pos = on_reset_text_slot_pos
        self.on_pick_watermark = on_pick_watermark
        self.on_watermark_style_changed = on_watermark_style_changed
        self.on_watermark_style_committed = on_watermark_style_committed
        self.on_reset_watermark_pos = on_reset_watermark_pos
        self.on_save_jpg = on_save_jpg
        self.on_copy_clipboard = on_copy_clipboard
        self.on_open_output = on_open_output
        self.on_bg_engine_changed = on_bg_engine_changed
        self.on_product_drag_lock_toggled = on_product_drag_lock_toggled
        self.on_reset_product_positions = on_reset_product_positions

        self._bg_engine: str = default_bg_engine()
        self.bg_engine_menu: Optional[ctk.CTkOptionMenu] = None

        # Product drag lock state (Default LOCKED)
        self.product_drag_locked: bool = True
        self._products_moved: bool = False

        # Collapsible accordion states (Default CLOSED for clean daily workflow)
        self._wm_expanded: bool = False
        self._rembg_expanded: bool = False

        # Color / Gradient state
        self._swatches: List[str] = ["#8AB4F8", "#81C995", "#FDD663", "#F28B82", "#C58AF9"]
        self._color_mode: str = "solid"  # "solid" | "gradient"
        self._active_hex: str = "#8AB4F8"
        self._gradient_stops: List[str] = ["#8AB4F8", "#C58AF9", "#F28B82"]
        self._gradient_stop_count: int = 2
        self._selected_stop_idx: int = 0
        self._gradient_direction: str = "horizontal"
        self._eyedropper_active: bool = False

        self._swatch_buttons: List[ctk.CTkButton] = []
        self._grad_stop_buttons: List[ctk.CTkButton] = []
        self._grad_dir_buttons: Dict[str, ctk.CTkButton] = {}
        self._text_entries: Dict[str, ctk.CTkEntry] = {}
        self._text_reset_buttons: Dict[str, ctk.CTkButton] = {}
        self._custom_grid_rows: Optional[int] = None
        self._last_product_count: int = 0

        # Sticky Action Footer pinned cleanly at bottom with 1px #2E3134 hairline above it
        self.footer_wrap = ctk.CTkFrame(
            self,
            fg_color=theme.BG_PANEL,
            corner_radius=0,
        )
        self.footer_wrap.pack(side="bottom", fill="x", padx=1, pady=(0, 1))

        ctk.CTkFrame(
            self.footer_wrap,
            fg_color=theme.BORDER_DIVIDER,
            height=1,
            corner_radius=0,
        ).pack(side="top", fill="x")

        self.footer = ctk.CTkFrame(
            self.footer_wrap,
            fg_color="transparent",
            corner_radius=0,
        )
        self.footer.pack(fill="x", padx=12, pady=(10, 12))

        self.btn_save = ctk.CTkButton(
            self.footer,
            text=save_button_label(),
            height=40,
            corner_radius=theme.CORNER_BTN_PRIMARY,
            fg_color=theme.BTN_SAVE,
            hover_color=theme.BTN_SAVE_HOVER,
            text_color="#FFFFFF",
            font=(theme.FONT_FAMILY, 13, "bold"),
            command=self.on_save_jpg,
        )
        self.btn_save.pack(fill="x", pady=(0, 7))

        sub_row = ctk.CTkFrame(self.footer, fg_color="transparent")
        sub_row.pack(fill="x")
        sub_row.grid_columnconfigure(0, weight=1)
        sub_row.grid_columnconfigure(1, weight=1)

        self.btn_copy = ctk.CTkButton(
            sub_row,
            text="Copy ke Clipboard",
            height=32,
            corner_radius=theme.CORNER_BTN,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            border_color=theme.BORDER_SUBTLE,
            border_width=1,
            text_color=theme.TEXT_SECONDARY,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=self.on_copy_clipboard,
        )
        self.btn_copy.grid(row=0, column=0, sticky="ew", padx=(0, 4))

        self.btn_open_out = ctk.CTkButton(
            sub_row,
            text="Buka Folder Output",
            height=32,
            corner_radius=theme.CORNER_BTN,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            border_color=theme.BORDER_SUBTLE,
            border_width=1,
            text_color=theme.TEXT_SECONDARY,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=self.on_open_output,
        )
        self.btn_open_out.grid(row=0, column=1, sticky="ew", padx=(4, 0))

        # Smooth scrollable cards container
        self.scroll = SmoothScrollableFrame(
            self,
            fg_color="transparent",
            scrollbar_button_color=theme.SCROLLBAR_BTN,
            scrollbar_button_hover_color=theme.SCROLLBAR_BTN_HOVER,
        )
        self.scroll.pack(side="top", fill="both", expand=True, padx=6, pady=(8, 4))

        # Daily workflow order:
        # 1. Susunan Produk -> 2. Warna Border -> 3. Text Slots & Nama File
        # -> 4. Watermark (Accordion) -> 5. Remove Background (Accordion)
        self._build_layout_card()
        self._build_recolor_card()
        self._build_text_slots_card()
        self._build_watermark_card()
        self._build_rembg_card()
        self.scroll.refresh_scrollregion()

    def _make_card(self, title: str) -> ctk.CTkFrame:
        card = ctk.CTkFrame(
            self.scroll,
            fg_color=theme.BG_CARD,
            border_color=theme.BORDER_CARD,
            border_width=1,
            corner_radius=theme.CORNER_CARD,
        )
        card.pack(fill="x", padx=4, pady=(0, 8))
        ctk.CTkLabel(
            card,
            text=title,
            font=(theme.FONT_FAMILY, 12, "bold"),
            text_color=theme.TEXT_PRIMARY,
        ).pack(anchor="w", padx=12, pady=(11, 7))
        return card

    # ------------------------------------------------------------------
    # Card 1: Susunan Produk (Open)
    # ------------------------------------------------------------------
    def _build_layout_card(self) -> None:
        card = self._make_card("Susunan Produk")
        self.layout_card = card

        self.layout_seg = ctk.CTkSegmentedButton(
            card,
            values=["Grup/Satuan", "Grid"],
            fg_color=theme.BG_INPUT,
            selected_color=theme.BTN_TONAL_BG,
            selected_hover_color=theme.BTN_TONAL_HOVER,
            unselected_color=theme.BG_INPUT,
            unselected_hover_color=theme.BG_CARD_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=(theme.FONT_FAMILY, 11, "bold"),
            height=32,
            corner_radius=theme.CORNER_BTN,
            command=self._on_layout_mode_changed,
        )
        self.layout_seg.set("Grup/Satuan")
        self.layout_seg.pack(fill="x", padx=12, pady=(0, 8))

        # Dynamic Grid Rows Sub-panel (hidden unless mode == "Grid")
        self.grid_options_frame = ctk.CTkFrame(
            card,
            fg_color=theme.BG_INPUT,
            border_color=theme.BORDER_SUBTLE,
            border_width=1,
            corner_radius=theme.CORNER_ITEM,
        )

        g_head = ctk.CTkFrame(self.grid_options_frame, fg_color="transparent")
        g_head.pack(fill="x", padx=10, pady=(7, 4))

        ctk.CTkLabel(
            g_head,
            text="Jumlah Baris",
            font=(theme.FONT_FAMILY, 11, "bold"),
            text_color=theme.TEXT_SECONDARY,
        ).pack(side="left")

        self.grid_info_label = ctk.CTkLabel(
            g_head,
            text="",
            font=(theme.FONT_FAMILY, 10, "bold"),
            text_color=theme.ACCENT_PRIMARY,
        )
        self.grid_info_label.pack(side="right")

        self.grid_rows_seg = ctk.CTkSegmentedButton(
            self.grid_options_frame,
            values=["Auto", "1", "2", "3", "4", "Custom"],
            fg_color=theme.BG_PANEL,
            selected_color=theme.BTN_TONAL_BG,
            selected_hover_color=theme.BTN_TONAL_HOVER,
            unselected_color=theme.BG_PANEL,
            unselected_hover_color=theme.BG_CARD_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=(theme.FONT_FAMILY, 10, "bold"),
            height=28,
            corner_radius=8,
            command=self._on_grid_rows_seg_changed,
        )
        self.grid_rows_seg.set("Auto")
        self.grid_rows_seg.pack(fill="x", padx=10, pady=(0, 8))

        self.grid_custom_row = ctk.CTkFrame(self.grid_options_frame, fg_color="transparent")

        self.grid_custom_entry = ctk.CTkEntry(
            self.grid_custom_row,
            placeholder_text="cth: 5",
            fg_color=theme.BG_PANEL,
            border_color=theme.BORDER_SUBTLE,
            text_color=theme.TEXT_PRIMARY,
            width=78,
            height=28,
            corner_radius=8,
            font=(theme.FONT_FAMILY, 11),
        )
        self.grid_custom_entry.pack(side="left")
        self.grid_custom_entry.bind("<Return>", lambda _e: self._apply_custom_grid_rows())
        bind_entry_focus_border(self.grid_custom_entry)

        ctk.CTkButton(
            self.grid_custom_row,
            text="Terapkan",
            width=66,
            height=28,
            corner_radius=8,
            fg_color=theme.BTN_TONAL_BG,
            hover_color=theme.BTN_TONAL_HOVER,
            text_color=theme.BTN_TONAL_FG,
            font=(theme.FONT_FAMILY, 10, "bold"),
            command=self._apply_custom_grid_rows,
        ).pack(side="left", padx=(6, 8))

        self.grid_custom_hint = ctk.CTkLabel(
            self.grid_custom_row,
            text="1–20 baris",
            font=(theme.FONT_FAMILY, 10),
            text_color=theme.TEXT_MUTED,
        )
        self.grid_custom_hint.pack(side="left")

        # Scale slider anchor frame (keeps Grid options above slider)
        self.scale_head = ctk.CTkFrame(card, fg_color="transparent")
        self.scale_head.pack(fill="x", padx=12)
        ctk.CTkLabel(
            self.scale_head,
            text="Skala Produk",
            font=(theme.FONT_FAMILY, 11),
            text_color=theme.TEXT_SECONDARY,
        ).pack(side="left")

        self.scale_val_label = ctk.CTkLabel(
            self.scale_head,
            text="100%",
            font=(theme.FONT_FAMILY, 11, "bold"),
            text_color=theme.TEXT_PRIMARY,
        )
        self.scale_val_label.pack(side="right")

        self.scale_slider = ctk.CTkSlider(
            card,
            from_=80,
            to=120,
            number_of_steps=40,
            height=16,
            button_color=theme.ACCENT_PRIMARY,
            button_hover_color=theme.BORDER_FOCUS,
            progress_color=theme.ACCENT_PRIMARY,
            fg_color=theme.BORDER_SUBTLE,
            command=self._on_slider_move,
        )
        self.scale_slider.set(100)
        self.scale_slider.pack(fill="x", padx=12, pady=(3, 8))

        self.drop_shadow_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            card,
            text="Drop Shadow halus",
            variable=self.drop_shadow_var,
            command=self.on_setting_changed,
            font=(theme.FONT_FAMILY, 11),
            text_color=theme.TEXT_PRIMARY,
            fg_color=theme.ACCENT_PRIMARY,
            hover_color=theme.BORDER_FOCUS,
            checkmark_color=theme.ACCENT_PRIMARY_TEXT,
            border_color=theme.BORDER_SUBTLE,
            checkbox_width=16,
            checkbox_height=16,
        ).pack(anchor="w", padx=12, pady=(0, 8))

        # Compact Lock / Drag Product row
        self.product_drag_row = ctk.CTkFrame(card, fg_color="transparent")
        self.product_drag_row.pack(fill="x", padx=12, pady=(0, 11))

        self.btn_product_drag_lock = ctk.CTkButton(
            self.product_drag_row,
            text="🔒 Posisi Terkunci",
            height=30,
            corner_radius=theme.CORNER_BTN,
            fg_color=theme.BG_INPUT,
            hover_color=theme.BG_CARD_HOVER,
            border_color=theme.BORDER_SUBTLE,
            border_width=1,
            text_color=theme.TEXT_SECONDARY,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=self._toggle_product_drag_lock,
        )
        self.btn_product_drag_lock.pack(side="left", fill="x", expand=True)

        self.btn_reset_product_pos = ctk.CTkButton(
            self.product_drag_row,
            text="Reset Posisi",
            width=88,
            height=30,
            corner_radius=theme.CORNER_BTN,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            border_color=theme.BORDER_SUBTLE,
            border_width=1,
            text_color=theme.ACCENT_PRIMARY,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=self._handle_reset_product_positions,
        )
        self._refresh_product_drag_lock_ui()

    def _toggle_product_drag_lock(self) -> None:
        self.set_product_drag_locked(not self.product_drag_locked, trigger_callback=True)

    def is_product_drag_locked(self) -> bool:
        return bool(self.product_drag_locked)

    def set_product_drag_locked(self, locked: bool, trigger_callback: bool = False) -> None:
        self.product_drag_locked = bool(locked)
        self._refresh_product_drag_lock_ui()
        if trigger_callback and self.on_product_drag_lock_toggled is not None:
            self.on_product_drag_lock_toggled(self.product_drag_locked)

    def set_products_moved(self, moved: bool) -> None:
        self._products_moved = bool(moved)
        if not self.btn_reset_product_pos.winfo_exists():
            return
        if self._products_moved:
            if not self.btn_reset_product_pos.winfo_manager():
                self.btn_reset_product_pos.pack(side="right", padx=(6, 0))
        else:
            self.btn_reset_product_pos.pack_forget()

    def _handle_reset_product_positions(self) -> None:
        if self.on_reset_product_positions is not None:
            self.on_reset_product_positions()

    def _refresh_product_drag_lock_ui(self) -> None:
        if not hasattr(self, "btn_product_drag_lock") or not self.btn_product_drag_lock.winfo_exists():
            return
        if self.product_drag_locked:
            self.btn_product_drag_lock.configure(
                text="🔒 Posisi Terkunci",
                fg_color=theme.BG_INPUT,
                hover_color=theme.BG_CARD_HOVER,
                border_color=theme.BORDER_SUBTLE,
                border_width=1,
                text_color=theme.TEXT_SECONDARY,
            )
        else:
            self.btn_product_drag_lock.configure(
                text="🔓 Geser Produk",
                fg_color=theme.BTN_TONAL_BG,
                hover_color=theme.BTN_TONAL_HOVER,
                border_color=theme.ACCENT_PRIMARY,
                border_width=1,
                text_color=theme.ACCENT_PRIMARY,
            )

    def _on_layout_mode_changed(self, _value: str) -> None:
        self.sync_grid_controls_visibility()
        self.on_setting_changed()

    def sync_grid_controls_visibility(self) -> None:
        is_grid = self.layout_seg.get() == "Grid"
        if is_grid:
            if not self.grid_options_frame.winfo_manager():
                self.grid_options_frame.pack(fill="x", padx=12, pady=(0, 8), before=self.scale_head)
            if self.grid_rows_seg.get() in ("Custom", "Isi Sendiri"):
                if not self.grid_custom_row.winfo_manager():
                    self.grid_custom_row.pack(fill="x", padx=10, pady=(0, 8))
            else:
                self.grid_custom_row.pack_forget()
        else:
            self.grid_options_frame.pack_forget()
        self.update_grid_info(self._last_product_count)
        self.scroll.refresh_scrollregion()

    def _on_grid_rows_seg_changed(self, value: str) -> None:
        if value in ("Custom", "Isi Sendiri"):
            self.grid_custom_row.pack(fill="x", padx=10, pady=(0, 8))
            self.grid_custom_hint.configure(text="1–20 baris", text_color=theme.TEXT_MUTED)
            if self._custom_grid_rows is not None and not self.grid_custom_entry.get().strip():
                self.grid_custom_entry.insert(0, str(self._custom_grid_rows))
            self.scroll.refresh_scrollregion()
            if self._custom_grid_rows is not None:
                self.update_grid_info(self._last_product_count)
                self.on_setting_changed()
        else:
            self.grid_custom_row.pack_forget()
            self.scroll.refresh_scrollregion()
            self.update_grid_info(self._last_product_count)
            self.on_setting_changed()

    def _apply_custom_grid_rows(self) -> None:
        raw = self.grid_custom_entry.get().strip()
        try:
            val = int(raw)
            if val < 1 or val > 20:
                raise ValueError
        except ValueError:
            self.grid_custom_hint.configure(text="Angka 1–20", text_color=theme.WARNING_FG)
            return

        self._custom_grid_rows = val
        self.grid_custom_hint.configure(text=f"{val} baris aktif", text_color=theme.STATUS_AI_READY_FG)
        self.update_grid_info(self._last_product_count)
        self.on_setting_changed()

    def get_grid_rows(self) -> Optional[int]:
        if self.layout_seg.get() != "Grid":
            return None
        sel = self.grid_rows_seg.get()
        if sel == "Auto":
            return None
        if sel in ("1", "2", "3", "4"):
            return int(sel)
        if sel in ("Custom", "Isi Sendiri"):
            raw = self.grid_custom_entry.get().strip()
            try:
                val = int(raw)
                if 1 <= val <= 20:
                    self._custom_grid_rows = val
                    return val
            except ValueError:
                pass
            return self._custom_grid_rows
        return None

    def set_grid_rows_state(self, rows: Optional[int]) -> None:
        if rows is None:
            self.grid_rows_seg.set("Auto")
        elif rows in (1, 2, 3, 4):
            self.grid_rows_seg.set(str(rows))
        else:
            self._custom_grid_rows = max(1, min(20, int(rows)))
            self.grid_rows_seg.set("Custom")
            self.grid_custom_entry.delete(0, "end")
            self.grid_custom_entry.insert(0, str(self._custom_grid_rows))
        self.sync_grid_controls_visibility()

    def update_grid_info(self, product_count: int) -> None:
        self._last_product_count = max(0, int(product_count))
        if self.layout_seg.get() != "Grid":
            self.grid_info_label.configure(text="")
            return
        if self._last_product_count == 0:
            self.grid_info_label.configure(text="0 foto")
            return
        from core.image_composer import ImageComposer

        rows, cols, _ = ImageComposer.compute_grid_layout(
            n=self._last_product_count,
            mask_box=(0, 0, 1080, 1080),
            grid_rows=self.get_grid_rows(),
        )
        self.grid_info_label.configure(text=f"{rows} baris × {cols} kolom")

    def _on_slider_move(self, val: float) -> None:
        self.scale_val_label.configure(text=f"{int(round(val))}%")
        self.on_setting_changed()

    # ------------------------------------------------------------------
    # Card 2: Warna Border (Open)
    # ------------------------------------------------------------------
    def _build_recolor_card(self) -> None:
        card = self._make_card("Warna Border")
        self.recolor_card = card

        # Solid | Gradient mode toggle
        self.color_mode_seg = ctk.CTkSegmentedButton(
            card,
            values=["Solid", "Gradient"],
            fg_color=theme.BG_INPUT,
            selected_color=theme.BTN_TONAL_BG,
            selected_hover_color=theme.BTN_TONAL_HOVER,
            unselected_color=theme.BG_INPUT,
            unselected_hover_color=theme.BG_CARD_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=(theme.FONT_FAMILY, 11, "bold"),
            height=30,
            corner_radius=theme.CORNER_BTN,
            command=self._on_color_mode_changed,
        )
        self.color_mode_seg.set("Solid")
        self.color_mode_seg.pack(fill="x", padx=12, pady=(0, 8))

        # 5 Auto-detect swatches evenly distributed
        self.swatch_row = ctk.CTkFrame(card, fg_color="transparent")
        self.swatch_row.pack(fill="x", padx=12, pady=(0, 8))
        for col in range(5):
            self.swatch_row.grid_columnconfigure(col, weight=1)

        self._swatch_buttons = []
        for idx in range(5):
            btn = ctk.CTkButton(
                self.swatch_row,
                text="",
                width=42,
                height=30,
                corner_radius=8,
                border_width=1,
                border_color=theme.BORDER_SUBTLE,
                fg_color=self._swatches[idx],
                hover_color=self._swatches[idx],
                command=lambda i=idx: self._click_swatch(i),
            )
            btn.grid(row=0, column=idx, sticky="ew", padx=(0 if idx == 0 else 6, 0))
            self._swatch_buttons.append(btn)

        # Gradient sub-panel (packed dynamically before hex_row when mode == "gradient")
        self.gradient_panel = ctk.CTkFrame(
            card,
            fg_color=theme.BG_INPUT,
            border_color=theme.BORDER_SUBTLE,
            border_width=1,
            corner_radius=theme.CORNER_ITEM,
        )

        # 1) Stop count selector: 2 Warna | 3 Warna
        self.grad_count_seg = ctk.CTkSegmentedButton(
            self.gradient_panel,
            values=["2 Warna", "3 Warna"],
            fg_color=theme.BG_PANEL,
            selected_color=theme.BTN_TONAL_BG,
            selected_hover_color=theme.BTN_TONAL_HOVER,
            unselected_color=theme.BG_PANEL,
            unselected_hover_color=theme.BG_CARD_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=(theme.FONT_FAMILY, 10, "bold"),
            height=26,
            corner_radius=8,
            command=self._on_grad_count_changed,
        )
        self.grad_count_seg.set("2 Warna")
        self.grad_count_seg.pack(fill="x", padx=9, pady=(8, 7))

        # 2) Color Stops row
        stops_wrap = ctk.CTkFrame(self.gradient_panel, fg_color="transparent")
        stops_wrap.pack(fill="x", padx=9, pady=(0, 7))

        ctk.CTkLabel(
            stops_wrap,
            text="Stop",
            font=(theme.FONT_FAMILY, 11, "bold"),
            text_color=theme.TEXT_SECONDARY,
        ).pack(side="left", padx=(0, 8))

        self.grad_stops_container = ctk.CTkFrame(stops_wrap, fg_color="transparent")
        self.grad_stops_container.pack(side="left", fill="x", expand=True)

        self._grad_stop_buttons = []
        for idx in range(3):
            stop_btn = ctk.CTkButton(
                self.grad_stops_container,
                text=str(idx + 1),
                width=38,
                height=28,
                corner_radius=14,
                border_width=1,
                border_color=theme.BORDER_SUBTLE,
                fg_color=self._gradient_stops[idx],
                hover_color=self._gradient_stops[idx],
                text_color=get_auto_contrast_text_color(self._gradient_stops[idx]),
                font=(theme.FONT_FAMILY, 10, "bold"),
                command=lambda i=idx: self._select_gradient_stop(i),
            )
            stop_btn.bind("<Double-Button-1>", lambda _e, i=idx: self._open_gradient_stop_picker(i))
            self._grad_stop_buttons.append(stop_btn)

        self.grad_stop_hint = ctk.CTkLabel(
            stops_wrap,
            text="2x klik = Picker",
            font=(theme.FONT_FAMILY, 9),
            text_color=theme.TEXT_MUTED,
        )
        self.grad_stop_hint.pack(side="right")

        # 3) Quick Gradient Actions: Auto dari Foto & Balik
        quick_row = ctk.CTkFrame(self.gradient_panel, fg_color="transparent")
        quick_row.pack(fill="x", padx=9, pady=(0, 7))
        quick_row.grid_columnconfigure(0, weight=1)
        quick_row.grid_columnconfigure(1, weight=1)

        ctk.CTkButton(
            quick_row,
            text="Auto dari Foto",
            height=27,
            corner_radius=8,
            fg_color=theme.BTN_TONAL_BG,
            hover_color=theme.BTN_TONAL_HOVER,
            text_color=theme.BTN_TONAL_FG,
            font=(theme.FONT_FAMILY, 10, "bold"),
            command=self._on_auto_gradient_clicked,
        ).grid(row=0, column=0, sticky="ew", padx=(0, 4))

        ctk.CTkButton(
            quick_row,
            text="⇄ Balik Arah",
            height=27,
            corner_radius=8,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            border_color=theme.BORDER_SUBTLE,
            border_width=1,
            text_color=theme.TEXT_SECONDARY,
            font=(theme.FONT_FAMILY, 10, "bold"),
            command=self._reverse_gradient_stops,
        ).grid(row=0, column=1, sticky="ew", padx=(4, 0))

        # 4) 5 Gradient Direction Icon Buttons
        dir_row = ctk.CTkFrame(self.gradient_panel, fg_color="transparent")
        dir_row.pack(fill="x", padx=9, pady=(0, 8))
        self._grad_dir_buttons = {}
        for col_idx, (icon_txt, dir_key) in enumerate(GRADIENT_DIRECTION_BUTTONS):
            dir_row.grid_columnconfigure(col_idx, weight=1)
            dbtn = ctk.CTkButton(
                dir_row,
                text=icon_txt,
                height=28,
                width=36,
                corner_radius=8,
                border_width=1,
                border_color=theme.BORDER_SUBTLE,
                fg_color=theme.BG_PANEL,
                hover_color=theme.BG_CARD_HOVER,
                text_color=theme.TEXT_SECONDARY,
                font=(theme.FONT_FAMILY, 13, "bold"),
                command=lambda dk=dir_key: self._select_gradient_direction(dk),
            )
            dbtn.grid(row=0, column=col_idx, sticky="ew", padx=(0 if col_idx == 0 else 4, 0))
            self._grad_dir_buttons[dir_key] = dbtn

        # Shared Active Color Control Row: Color Picker preview + Pipet + #HEX + Pakai
        self.hex_row = ctk.CTkFrame(card, fg_color="transparent")
        self.hex_row.pack(fill="x", padx=12, pady=(0, 11))

        self.hex_preview_btn = ctk.CTkButton(
            self.hex_row,
            text="",
            width=30,
            height=30,
            corner_radius=8,
            fg_color=self._active_hex,
            hover_color=self._active_hex,
            border_color=theme.BORDER_SUBTLE,
            border_width=1,
            command=self._open_color_picker,
        )
        self.hex_preview_btn.pack(side="left", padx=(0, 6))

        self.btn_eyedropper = ctk.CTkButton(
            self.hex_row,
            text="Pipet",
            width=54,
            height=30,
            corner_radius=8,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            text_color=theme.TEXT_SECONDARY,
            border_color=theme.BORDER_SUBTLE,
            border_width=1,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=self._toggle_eyedropper,
        )
        self.btn_eyedropper.pack(side="left", padx=(0, 6))

        self.hex_entry = ctk.CTkEntry(
            self.hex_row,
            placeholder_text="#8AB4F8",
            fg_color=theme.BG_INPUT,
            border_color=theme.BORDER_SUBTLE,
            text_color=theme.TEXT_PRIMARY,
            height=30,
            corner_radius=8,
            font=(theme.FONT_FAMILY, 11),
        )
        self.hex_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.hex_entry.insert(0, self._active_hex)
        self.hex_entry.bind("<Return>", lambda _e: self._apply_manual_hex())
        bind_entry_focus_border(self.hex_entry)

        ctk.CTkButton(
            self.hex_row,
            text="Pakai",
            width=50,
            height=30,
            corner_radius=8,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            border_color=theme.BORDER_SUBTLE,
            border_width=1,
            text_color=theme.TEXT_SECONDARY,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=self._apply_manual_hex,
        ).pack(side="right")

        self._refresh_gradient_ui()
        self._refresh_color_control_display()

    def _current_editable_hex(self) -> str:
        if self._color_mode == "gradient":
            idx = max(0, min(self._gradient_stop_count - 1, self._selected_stop_idx))
            return self._gradient_stops[idx]
        return self._active_hex

    def _on_color_mode_changed(self, value: str) -> None:
        self._color_mode = "gradient" if value == "Gradient" else "solid"
        if self._color_mode == "gradient":
            if not self.gradient_panel.winfo_manager():
                self.gradient_panel.pack(fill="x", padx=12, pady=(0, 8), before=self.hex_row)
            self._refresh_gradient_ui()
        else:
            self.gradient_panel.pack_forget()
        self._refresh_color_control_display()
        self.scroll.refresh_scrollregion()
        self.on_color_changed()

    def _on_grad_count_changed(self, value: str) -> None:
        self._gradient_stop_count = 3 if value == "3 Warna" else 2
        if self._selected_stop_idx >= self._gradient_stop_count:
            self._selected_stop_idx = self._gradient_stop_count - 1
        self._refresh_gradient_ui()
        self._refresh_color_control_display()
        self.on_color_changed()

    def _select_gradient_stop(self, idx: int) -> None:
        if idx < 0 or idx >= self._gradient_stop_count:
            return
        self._selected_stop_idx = idx
        self._refresh_gradient_ui()
        self._refresh_color_control_display()

    def _open_gradient_stop_picker(self, idx: int) -> None:
        if idx < 0 or idx >= self._gradient_stop_count:
            return
        self._selected_stop_idx = idx
        self._refresh_gradient_ui()
        self._refresh_color_control_display()
        self._open_color_picker()

    def _select_gradient_direction(self, dir_key: str) -> None:
        self._gradient_direction = dir_key
        self._refresh_gradient_ui()
        self.on_color_changed()

    def _reverse_gradient_stops(self) -> None:
        count = self._gradient_stop_count
        active_slice = list(reversed(self._gradient_stops[:count]))
        self._gradient_stops[:count] = active_slice
        self._refresh_gradient_ui()
        self._refresh_color_control_display()
        self.on_color_changed()

    def _on_auto_gradient_clicked(self) -> None:
        self.on_auto_gradient()

    def _refresh_gradient_ui(self) -> None:
        for idx, btn in enumerate(self._grad_stop_buttons):
            if idx < self._gradient_stop_count:
                if not btn.winfo_manager():
                    btn.pack(side="left", padx=(0 if idx == 0 else 6, 0))
                col = self._gradient_stops[idx]
                is_sel = idx == self._selected_stop_idx
                btn.configure(
                    fg_color=col,
                    hover_color=col,
                    text_color=get_auto_contrast_text_color(col),
                    border_color=theme.ACCENT_PRIMARY if is_sel else theme.BORDER_SUBTLE,
                    border_width=2 if is_sel else 1,
                )
            else:
                btn.pack_forget()

        for dir_key, dbtn in self._grad_dir_buttons.items():
            is_sel = dir_key == self._gradient_direction
            dbtn.configure(
                fg_color=theme.BTN_TONAL_BG if is_sel else theme.BG_PANEL,
                hover_color=theme.BTN_TONAL_HOVER if is_sel else theme.BG_CARD_HOVER,
                text_color=theme.BTN_TONAL_FG if is_sel else theme.TEXT_SECONDARY,
                border_color=theme.ACCENT_PRIMARY if is_sel else theme.BORDER_SUBTLE,
                border_width=1,
            )

    def _refresh_color_control_display(self) -> None:
        cur = self._current_editable_hex().upper()
        self.hex_entry.delete(0, "end")
        self.hex_entry.insert(0, cur)
        self.hex_preview_btn.configure(fg_color=cur, hover_color=cur)
        self._refresh_swatch_highlight()

    def _open_color_picker(self) -> None:
        initial = self._current_editable_hex()
        try:
            _rgb, hex_val = colorchooser.askcolor(
                color=initial,
                parent=self.winfo_toplevel(),
                title="Pilih Warna",
            )
        except Exception:
            return
        if hex_val and is_valid_hex(hex_val):
            self.apply_picked_color(hex_val.upper())

    def _toggle_eyedropper(self) -> None:
        self.set_eyedropper_active(not self._eyedropper_active)
        self.on_eyedropper_toggled(self._eyedropper_active)

    def set_eyedropper_active(self, active: bool) -> None:
        self._eyedropper_active = bool(active)
        if self._eyedropper_active:
            self.btn_eyedropper.configure(
                fg_color=theme.BTN_TONAL_BG,
                hover_color=theme.BTN_TONAL_HOVER,
                text_color=theme.ACCENT_PRIMARY,
                border_color=theme.ACCENT_PRIMARY,
                border_width=1,
            )
        else:
            self.btn_eyedropper.configure(
                fg_color=theme.BTN_NEUTRAL,
                hover_color=theme.BTN_NEUTRAL_HOVER,
                text_color=theme.TEXT_SECONDARY,
                border_color=theme.BORDER_SUBTLE,
                border_width=1,
            )

    def apply_picked_color(self, hex_code: str, trigger_callback: bool = True) -> None:
        cleaned = (hex_code or "").strip()
        if not cleaned.startswith("#"):
            cleaned = f"#{cleaned}"
        if not is_valid_hex(cleaned):
            return
        if len(cleaned) == 4:
            cleaned = "#" + "".join(ch * 2 for ch in cleaned[1:])
        cleaned = cleaned.upper()

        if self._color_mode == "gradient":
            idx = max(0, min(self._gradient_stop_count - 1, self._selected_stop_idx))
            self._gradient_stops[idx] = cleaned
            self._refresh_gradient_ui()
        else:
            self._active_hex = cleaned

        self._refresh_color_control_display()
        if trigger_callback:
            self.on_color_changed()

    def _click_swatch(self, idx: int) -> None:
        hex_code = self._swatches[idx]
        self.apply_picked_color(hex_code, trigger_callback=True)

    def _apply_manual_hex(self) -> None:
        raw = self.hex_entry.get().strip()
        if not raw.startswith("#"):
            raw = f"#{raw}"
        if is_valid_hex(raw):
            self.apply_picked_color(raw, trigger_callback=True)

    def set_swatches(
        self,
        colors: List[str],
        select_first: bool = True,
        auto_update_gradient: bool = False,
    ) -> None:
        padded = list(colors[:5])
        while len(padded) < 5:
            padded.append("#8AB4F8")
        self._swatches = [c.upper() for c in padded]
        for btn, color in zip(self._swatch_buttons, self._swatches):
            btn.configure(fg_color=color, hover_color=color)
        if select_first and self._swatches:
            self._active_hex = self._swatches[0]
        if auto_update_gradient:
            picked = pick_harmonious_gradient_colors(self._swatches, num_stops=3)
            self._gradient_stops = list(picked)
            if self._gradient_stop_count == 2:
                picked2 = pick_harmonious_gradient_colors(self._swatches, num_stops=2)
                self._gradient_stops[0] = picked2[0]
                self._gradient_stops[1] = picked2[1]
            self._refresh_gradient_ui()
        self._refresh_color_control_display()

    def set_gradient_colors(self, colors: Sequence[str], trigger_callback: bool = False) -> None:
        valid = [c.upper() for c in colors if is_valid_hex(c)]
        if len(valid) >= 2:
            for i in range(min(3, len(valid))):
                self._gradient_stops[i] = valid[i]
            self._refresh_gradient_ui()
            self._refresh_color_control_display()
            if trigger_callback:
                self.on_color_changed()

    def set_active_color(self, hex_code: str) -> None:
        self._active_hex = hex_code.upper()
        self._refresh_color_control_display()

    def _refresh_swatch_highlight(self) -> None:
        cur = self._current_editable_hex().upper()
        for btn, color in zip(self._swatch_buttons, self._swatches):
            is_selected = color.upper() == cur
            btn.configure(
                border_color=theme.TEXT_PRIMARY if is_selected else theme.BORDER_SUBTLE,
                border_width=2 if is_selected else 1,
            )

    def get_swatches(self) -> List[str]:
        return list(self._swatches)

    def get_color_mode(self) -> str:
        return self._color_mode

    def get_solid_color(self) -> str:
        return self._active_hex

    def get_gradient_stop_count(self) -> int:
        return self._gradient_stop_count

    def get_gradient_colors(self) -> List[str]:
        return list(self._gradient_stops[: self._gradient_stop_count])

    def get_gradient_direction(self) -> str:
        return self._gradient_direction

    # ------------------------------------------------------------------
    # Card 3: Text Slots & Nama File (Open)
    # ------------------------------------------------------------------
    def _build_text_slots_card(self) -> None:
        card = ctk.CTkFrame(
            self.scroll,
            fg_color=theme.BG_CARD,
            border_color=theme.BORDER_CARD,
            border_width=1,
            corner_radius=theme.CORNER_CARD,
        )
        card.pack(fill="x", padx=4, pady=(0, 8))
        self.text_card = card

        head = ctk.CTkFrame(card, fg_color="transparent")
        head.pack(fill="x", padx=12, pady=(11, 8))

        ctk.CTkLabel(
            head,
            text="Text Slots",
            font=(theme.FONT_FAMILY, 12, "bold"),
            text_color=theme.TEXT_PRIMARY,
        ).pack(side="left")

        self.btn_ai_fill = ctk.CTkButton(
            head,
            text="✨ Isi Teks AI",
            height=28,
            width=112,
            corner_radius=theme.CORNER_BTN,
            fg_color=theme.BTN_TONAL_BG,
            hover_color=theme.BTN_TONAL_HOVER,
            text_color=theme.BTN_TONAL_FG,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=self.on_ai_fill,
        )
        self.btn_ai_fill.pack(side="right")

        self.text_slots_container = ctk.CTkFrame(card, fg_color="transparent")
        self.text_slots_container.pack(fill="x", padx=12, pady=(0, 6))

        # Compact Text Color Contrast Control: Auto | Putih | Hitam
        contrast_row = ctk.CTkFrame(card, fg_color="transparent")
        contrast_row.pack(fill="x", padx=12, pady=(0, 9))

        ctk.CTkLabel(
            contrast_row,
            text="Warna Teks",
            font=(theme.FONT_FAMILY, 11),
            text_color=theme.TEXT_SECONDARY,
        ).pack(side="left")

        self.text_color_seg = ctk.CTkSegmentedButton(
            contrast_row,
            values=["Auto", "Putih", "Hitam"],
            fg_color=theme.BG_INPUT,
            selected_color=theme.BTN_TONAL_BG,
            selected_hover_color=theme.BTN_TONAL_HOVER,
            unselected_color=theme.BG_INPUT,
            unselected_hover_color=theme.BG_CARD_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=(theme.FONT_FAMILY, 10, "bold"),
            height=27,
            width=168,
            corner_radius=8,
            command=lambda _v: self.on_setting_changed(),
        )
        self.text_color_seg.set("Auto")
        self.text_color_seg.pack(side="right")

        ctk.CTkFrame(card, fg_color=theme.BORDER_DIVIDER, height=1).pack(
            fill="x", padx=12, pady=(0, 8)
        )

        ctk.CTkLabel(
            card,
            text="Nama File Output (Opsional)",
            font=(theme.FONT_FAMILY, 10, "bold"),
            text_color=theme.TEXT_MUTED,
        ).pack(anchor="w", padx=12, pady=(0, 4))

        meta_grid = ctk.CTkFrame(card, fg_color="transparent")
        meta_grid.pack(fill="x", padx=12, pady=(0, 11))
        meta_grid.grid_columnconfigure(0, weight=1)
        meta_grid.grid_columnconfigure(1, weight=1)

        self.brand_entry = ctk.CTkEntry(
            meta_grid,
            placeholder_text="Brand",
            fg_color=theme.BG_INPUT,
            border_color=theme.BORDER_SUBTLE,
            text_color=theme.TEXT_PRIMARY,
            height=30,
            corner_radius=8,
            font=(theme.FONT_FAMILY, 11),
        )
        self.brand_entry.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        bind_entry_focus_border(self.brand_entry)

        self.jenis_entry = ctk.CTkEntry(
            meta_grid,
            placeholder_text="Jenis Produk",
            fg_color=theme.BG_INPUT,
            border_color=theme.BORDER_SUBTLE,
            text_color=theme.TEXT_PRIMARY,
            height=30,
            corner_radius=8,
            font=(theme.FONT_FAMILY, 11),
        )
        self.jenis_entry.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        bind_entry_focus_border(self.jenis_entry)

    def get_text_color_mode(self) -> str:
        val = self.text_color_seg.get()
        return val if val in ("Auto", "Putih", "Hitam") else "Auto"

    def set_text_color_mode(self, mode: str) -> None:
        if mode in ("Auto", "Putih", "Hitam"):
            self.text_color_seg.set(mode)
        else:
            self.text_color_seg.set("Auto")

    def set_text_slots(self, slots: List[LayerConfig], preserve_existing: bool = False) -> None:
        old_vals = self.get_text_values() if preserve_existing else {}
        for child in self.text_slots_container.winfo_children():
            child.destroy()
        self._text_entries.clear()
        self._text_reset_buttons.clear()

        if not slots:
            ctk.CTkLabel(
                self.text_slots_container,
                text="Template ini tidak memiliki Text Slot.",
                font=(theme.FONT_FAMILY, 11),
                text_color=theme.TEXT_MUTED,
            ).pack(anchor="w", pady=(0, 4))
            self.scroll.refresh_scrollregion()
            return

        for slot in slots:
            row = ctk.CTkFrame(self.text_slots_container, fg_color="transparent")
            row.pack(fill="x", pady=(0, 7))

            lbl_row = ctk.CTkFrame(row, fg_color="transparent")
            lbl_row.pack(fill="x")

            ctk.CTkLabel(
                lbl_row,
                text=slot.name,
                font=(theme.FONT_FAMILY, 11, "bold"),
                text_color=theme.TEXT_SECONDARY,
            ).pack(side="left")

            reset_btn = ctk.CTkButton(
                lbl_row,
                text="Reset Posisi",
                width=72,
                height=19,
                corner_radius=8,
                fg_color=theme.BTN_NEUTRAL,
                hover_color=theme.BTN_NEUTRAL_HOVER,
                text_color=theme.ACCENT_PRIMARY,
                font=(theme.FONT_FAMILY, 9, "bold"),
                command=lambda sid=slot.id: self.on_reset_text_slot_pos(sid),
            )
            self._text_reset_buttons[slot.id] = reset_btn

            badge_text = slot.text_source if slot.text_source != "Manual" else "Manual"
            badge_color = theme.ACCENT_PRIMARY if slot.text_source != "Manual" else theme.TEXT_MUTED
            ctk.CTkLabel(
                lbl_row,
                text=f"{slot.text_style} • {badge_text}",
                font=(theme.FONT_FAMILY, 10),
                text_color=badge_color,
            ).pack(side="right")

            entry = ctk.CTkEntry(
                row,
                placeholder_text=slot.default_text or f"Isi {slot.name}...",
                fg_color=theme.BG_INPUT,
                border_color=theme.BORDER_SUBTLE,
                text_color=theme.TEXT_PRIMARY,
                height=31,
                corner_radius=8,
                font=(theme.FONT_FAMILY, 11),
            )
            entry.pack(fill="x", pady=(3, 0))
            initial = old_vals.get(slot.id, slot.default_text or "")
            if initial:
                entry.insert(0, initial)
            entry.bind("<Return>", lambda _e: self.on_setting_changed())
            entry.bind("<FocusOut>", lambda _e: self.on_setting_changed(), add="+")
            bind_entry_focus_border(entry)
            self._text_entries[slot.id] = entry

        self.scroll.refresh_scrollregion()

    def set_text_slot_moved(self, slot_id: str, moved: bool) -> None:
        btn = self._text_reset_buttons.get(slot_id)
        if btn is None or not btn.winfo_exists():
            return
        if moved:
            if not btn.winfo_manager():
                btn.pack(side="right", padx=(6, 0))
        else:
            btn.pack_forget()

    def reset_all_text_slot_moved_indicators(self) -> None:
        for sid in list(self._text_reset_buttons.keys()):
            self.set_text_slot_moved(sid, False)

    def get_text_values(self) -> Dict[str, str]:
        return {layer_id: entry.get() for layer_id, entry in self._text_entries.items()}

    def apply_ai_results(self, brand: str, jenis_produk: str, slot_values: Dict[str, str]) -> None:
        self.brand_entry.delete(0, "end")
        if brand:
            self.brand_entry.insert(0, brand)

        self.jenis_entry.delete(0, "end")
        if jenis_produk:
            self.jenis_entry.insert(0, jenis_produk)

        for layer_id, val in slot_values.items():
            entry = self._text_entries.get(layer_id)
            if entry is not None:
                entry.delete(0, "end")
                if val:
                    entry.insert(0, val)

    # ------------------------------------------------------------------
    # Collapsible Accordion Helper
    # ------------------------------------------------------------------
    @staticmethod
    def _bind_accordion_header(widgets: Sequence[ctk.CTkBaseClass], toggle_fn: Callable[[], None]) -> None:
        hand_cursor = "pointinghand" if IS_MACOS else "hand2"
        for w in widgets:
            try:
                w.configure(cursor=hand_cursor)
            except Exception:
                pass
            w.bind("<Button-1>", lambda _e, fn=toggle_fn: fn())

    # ------------------------------------------------------------------
    # Card 4: Watermark (Collapsible Accordion — Default Closed)
    # ------------------------------------------------------------------
    def _build_watermark_card(self) -> None:
        card = ctk.CTkFrame(
            self.scroll,
            fg_color=theme.BG_CARD,
            border_color=theme.BORDER_CARD,
            border_width=1,
            corner_radius=theme.CORNER_CARD,
        )
        card.pack(fill="x", padx=4, pady=(0, 8))
        self.watermark_card = card

        self.wm_header = ctk.CTkFrame(card, fg_color="transparent", height=38)
        self.wm_header.pack(fill="x", padx=12, pady=9)

        wm_title = ctk.CTkLabel(
            self.wm_header,
            text="Watermark",
            font=(theme.FONT_FAMILY, 12, "bold"),
            text_color=theme.TEXT_PRIMARY,
        )
        wm_title.pack(side="left")

        self.wm_arrow_label = ctk.CTkLabel(
            self.wm_header,
            text="▸",
            font=(theme.FONT_FAMILY, 12, "bold"),
            text_color=theme.TEXT_SECONDARY,
        )
        self.wm_arrow_label.pack(side="right", padx=(6, 0))

        self.wm_summary_label = ctk.CTkLabel(
            self.wm_header,
            text="Nonaktif",
            font=(theme.FONT_FAMILY, 11),
            text_color=theme.TEXT_MUTED,
        )
        self.wm_summary_label.pack(side="right")

        self._bind_accordion_header(
            [self.wm_header, wm_title, self.wm_summary_label, self.wm_arrow_label],
            lambda: self.toggle_watermark_accordion(),
        )

        # Collapsible body (not packed initially)
        self.wm_body = ctk.CTkFrame(card, fg_color="transparent")

        ctk.CTkFrame(self.wm_body, fg_color=theme.BORDER_DIVIDER, height=1).pack(
            fill="x", padx=12, pady=(0, 9)
        )

        self.watermark_enabled_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            self.wm_body,
            text="Tampilkan Watermark",
            variable=self.watermark_enabled_var,
            command=self._on_watermark_enabled_changed,
            font=(theme.FONT_FAMILY, 11),
            text_color=theme.TEXT_PRIMARY,
            fg_color=theme.ACCENT_PRIMARY,
            hover_color=theme.BORDER_FOCUS,
            checkmark_color=theme.ACCENT_PRIMARY_TEXT,
            border_color=theme.BORDER_SUBTLE,
            checkbox_width=16,
            checkbox_height=16,
        ).pack(anchor="w", padx=12, pady=(0, 8))

        self.wm_source_row = ctk.CTkFrame(self.wm_body, fg_color="transparent")
        self.wm_source_row.pack(fill="x", padx=12, pady=(0, 8))

        self.btn_pick_wm = ctk.CTkButton(
            self.wm_source_row,
            text="Pilih File PNG",
            height=28,
            width=112,
            corner_radius=8,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            border_color=theme.BORDER_SUBTLE,
            border_width=1,
            text_color=theme.TEXT_SECONDARY,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=self.on_pick_watermark,
        )
        self.btn_pick_wm.pack(side="left")

        self.wm_filename_label = ctk.CTkLabel(
            self.wm_source_row,
            text="Belum dipilih",
            font=(theme.FONT_FAMILY, 11),
            text_color=theme.TEXT_MUTED,
            anchor="w",
        )
        self.wm_filename_label.pack(side="left", fill="x", expand=True, padx=(8, 0))

        # Opacity slider (10% - 100%)
        op_head = ctk.CTkFrame(self.wm_body, fg_color="transparent")
        op_head.pack(fill="x", padx=12)
        ctk.CTkLabel(
            op_head,
            text="Opacity",
            font=(theme.FONT_FAMILY, 11),
            text_color=theme.TEXT_SECONDARY,
        ).pack(side="left")
        self.wm_opacity_val_label = ctk.CTkLabel(
            op_head,
            text="100%",
            font=(theme.FONT_FAMILY, 11, "bold"),
            text_color=theme.TEXT_PRIMARY,
        )
        self.wm_opacity_val_label.pack(side="right")

        self.wm_opacity_slider = ctk.CTkSlider(
            self.wm_body,
            from_=10,
            to=100,
            number_of_steps=90,
            height=16,
            button_color=theme.ACCENT_PRIMARY,
            button_hover_color=theme.BORDER_FOCUS,
            progress_color=theme.ACCENT_PRIMARY,
            fg_color=theme.BORDER_SUBTLE,
            command=self._on_wm_opacity_move,
        )
        self.wm_opacity_slider.set(100)
        self.wm_opacity_slider.pack(fill="x", padx=12, pady=(2, 7))
        self.wm_opacity_slider.bind("<ButtonRelease-1>", lambda _e: self.on_watermark_style_committed())

        # Ukuran / Skala slider (20% - 200%)
        sc_head = ctk.CTkFrame(self.wm_body, fg_color="transparent")
        sc_head.pack(fill="x", padx=12)
        ctk.CTkLabel(
            sc_head,
            text="Skala",
            font=(theme.FONT_FAMILY, 11),
            text_color=theme.TEXT_SECONDARY,
        ).pack(side="left")
        self.wm_scale_val_label = ctk.CTkLabel(
            sc_head,
            text="100%",
            font=(theme.FONT_FAMILY, 11, "bold"),
            text_color=theme.TEXT_PRIMARY,
        )
        self.wm_scale_val_label.pack(side="right")

        self.wm_scale_slider = ctk.CTkSlider(
            self.wm_body,
            from_=20,
            to=200,
            number_of_steps=180,
            height=16,
            button_color=theme.ACCENT_PRIMARY,
            button_hover_color=theme.BORDER_FOCUS,
            progress_color=theme.ACCENT_PRIMARY,
            fg_color=theme.BORDER_SUBTLE,
            command=self._on_wm_scale_move,
        )
        self.wm_scale_slider.set(100)
        self.wm_scale_slider.pack(fill="x", padx=12, pady=(2, 8))
        self.wm_scale_slider.bind("<ButtonRelease-1>", lambda _e: self.on_watermark_style_committed())

        pos_row = ctk.CTkFrame(self.wm_body, fg_color="transparent")
        pos_row.pack(fill="x", padx=12, pady=(0, 11))

        ctk.CTkButton(
            pos_row,
            text="Reset Tengah",
            height=27,
            width=96,
            corner_radius=8,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            border_color=theme.BORDER_SUBTLE,
            border_width=1,
            text_color=theme.TEXT_SECONDARY,
            font=(theme.FONT_FAMILY, 10, "bold"),
            command=self.on_reset_watermark_pos,
        ).pack(side="left")

        self.wm_pos_label = ctk.CTkLabel(
            pos_row,
            text="Posisi: Center",
            font=(theme.FONT_FAMILY, 10),
            text_color=theme.TEXT_MUTED,
            anchor="e",
        )
        self.wm_pos_label.pack(side="right", fill="x", expand=True, padx=(8, 0))

    def is_watermark_expanded(self) -> bool:
        return self._wm_expanded

    def toggle_watermark_accordion(self, expanded: Optional[bool] = None) -> None:
        target = (not self._wm_expanded) if expanded is None else bool(expanded)
        self._wm_expanded = target
        self.wm_arrow_label.configure(text="▾" if target else "▸")
        if target:
            if not self.wm_body.winfo_manager():
                self.wm_body.pack(fill="x")
        else:
            self.wm_body.pack_forget()
        self.scroll.refresh_scrollregion(immediate=True)

    def _on_watermark_enabled_changed(self) -> None:
        self._refresh_watermark_summary()
        self.on_setting_changed()

    def _refresh_watermark_summary(self) -> None:
        if not hasattr(self, "wm_summary_label") or not self.wm_summary_label.winfo_exists():
            return
        if self.watermark_enabled_var.get():
            op_pct = int(round(float(self.wm_opacity_slider.get())))
            self.wm_summary_label.configure(
                text=f"Aktif • {op_pct}%",
                text_color=theme.ACCENT_PRIMARY,
            )
        else:
            self.wm_summary_label.configure(
                text="Nonaktif",
                text_color=theme.TEXT_MUTED,
            )

    def _on_wm_opacity_move(self, val: float) -> None:
        self.wm_opacity_val_label.configure(text=f"{int(round(val))}%")
        self._refresh_watermark_summary()
        self.on_watermark_style_changed()

    def _on_wm_scale_move(self, val: float) -> None:
        self.wm_scale_val_label.configure(text=f"{int(round(val))}%")
        self.on_watermark_style_changed()

    def get_watermark_opacity(self) -> float:
        return max(0.1, min(1.0, float(self.wm_opacity_slider.get()) / 100.0))

    def get_watermark_scale(self) -> float:
        return max(0.2, min(2.0, float(self.wm_scale_slider.get()) / 100.0))

    def set_watermark_sliders(self, opacity: float, scale: float) -> None:
        op_pct = max(10, min(100, int(round(float(opacity) * 100.0))))
        sc_pct = max(20, min(200, int(round(float(scale) * 100.0))))
        self.wm_opacity_slider.set(op_pct)
        self.wm_opacity_val_label.configure(text=f"{op_pct}%")
        self.wm_scale_slider.set(sc_pct)
        self.wm_scale_val_label.configure(text=f"{sc_pct}%")
        self._refresh_watermark_summary()

    def set_watermark_pos_display(self, wx: Optional[int], wy: Optional[int]) -> None:
        if wx is None or wy is None:
            self.wm_pos_label.configure(text="Posisi: Center", text_color=theme.TEXT_MUTED)
        else:
            self.wm_pos_label.configure(text=f"Posisi: {wx}, {wy}", text_color=theme.ACCENT_PRIMARY)

    def set_template_watermark_mode(
        self,
        has_template_wm: bool,
        template_wm_file: str = "",
        config_wm_path: str = "",
    ) -> None:
        if has_template_wm:
            self.btn_pick_wm.pack_forget()
            self.wm_filename_label.pack_forget()
            self.wm_filename_label.pack(side="left", fill="x", expand=True, padx=(0, 0))
            if template_wm_file:
                short = template_wm_file if len(template_wm_file) <= 28 else template_wm_file[:25] + "..."
                self.wm_filename_label.configure(
                    text=f"Layer Template: {short}",
                    text_color=theme.STATUS_AI_READY_FG,
                )
            else:
                self.wm_filename_label.configure(
                    text="Layer Template: Belum ada PNG",
                    text_color=theme.WARNING_FG,
                )
        else:
            self.wm_filename_label.pack_forget()
            self.btn_pick_wm.pack_forget()
            self.btn_pick_wm.pack(side="left")
            self.wm_filename_label.pack(side="left", fill="x", expand=True, padx=(8, 0))
            self.set_watermark_display(config_wm_path)
        self._refresh_watermark_summary()
        self.scroll.refresh_scrollregion()

    def set_watermark_display(self, path_str: str) -> None:
        if path_str and Path(path_str).exists():
            name = Path(path_str).name
            if len(name) > 22:
                name = name[:19] + "..."
            self.wm_filename_label.configure(text=name, text_color=theme.TEXT_PRIMARY)
        else:
            self.wm_filename_label.configure(text="Belum dipilih", text_color=theme.TEXT_MUTED)
        self._refresh_watermark_summary()

    # ------------------------------------------------------------------
    # Card 5: Remove Background (Collapsible Accordion — Default Closed)
    # ------------------------------------------------------------------
    def _build_rembg_card(self) -> None:
        card = ctk.CTkFrame(
            self.scroll,
            fg_color=theme.BG_CARD,
            border_color=theme.BORDER_CARD,
            border_width=1,
            corner_radius=theme.CORNER_CARD,
        )
        card.pack(fill="x", padx=4, pady=(0, 8))
        self.rembg_card = card

        self.rembg_header = ctk.CTkFrame(card, fg_color="transparent", height=38)
        self.rembg_header.pack(fill="x", padx=12, pady=9)

        rembg_title = ctk.CTkLabel(
            self.rembg_header,
            text="Remove Background",
            font=(theme.FONT_FAMILY, 12, "bold"),
            text_color=theme.TEXT_PRIMARY,
        )
        rembg_title.pack(side="left")

        self.rembg_arrow_label = ctk.CTkLabel(
            self.rembg_header,
            text="▸",
            font=(theme.FONT_FAMILY, 12, "bold"),
            text_color=theme.TEXT_SECONDARY,
        )
        self.rembg_arrow_label.pack(side="right", padx=(6, 0))

        self.rembg_summary_label = ctk.CTkLabel(
            self.rembg_header,
            text="",
            font=(theme.FONT_FAMILY, 11),
            text_color=theme.TEXT_SECONDARY,
        )
        self.rembg_summary_label.pack(side="right")

        self._bind_accordion_header(
            [self.rembg_header, rembg_title, self.rembg_summary_label, self.rembg_arrow_label],
            lambda: self.toggle_rembg_accordion(),
        )

        # Collapsible body (not packed initially)
        self.rembg_body = ctk.CTkFrame(card, fg_color="transparent")

        ctk.CTkFrame(self.rembg_body, fg_color=theme.BORDER_DIVIDER, height=1).pack(
            fill="x", padx=12, pady=(0, 9)
        )

        self.remove_bg_var = ctk.BooleanVar(value=True)
        initial_text = (
            "Hapus background otomatis"
            if IS_MACOS
            else "Hapus background otomatis (BiRefNet)"
        )
        self.remove_bg_checkbox = ctk.CTkCheckBox(
            self.rembg_body,
            text=initial_text,
            variable=self.remove_bg_var,
            command=self._handle_remove_bg_checkbox,
            font=(theme.FONT_FAMILY, 11),
            text_color=theme.TEXT_PRIMARY,
            fg_color=theme.ACCENT_PRIMARY,
            hover_color=theme.BORDER_FOCUS,
            checkmark_color=theme.ACCENT_PRIMARY_TEXT,
            border_color=theme.BORDER_SUBTLE,
            checkbox_width=16,
            checkbox_height=16,
        )
        self.remove_bg_checkbox.pack(anchor="w", padx=12, pady=(0, 4))

        ctk.CTkLabel(
            self.rembg_body,
            text="Otomatis dilewati jika foto sudah transparan.",
            font=(theme.FONT_FAMILY, 10),
            text_color=theme.TEXT_MUTED,
        ).pack(anchor="w", padx=12, pady=(0, 8 if IS_MACOS else 11))

        if IS_MACOS:
            engine_row = ctk.CTkFrame(self.rembg_body, fg_color="transparent")
            engine_row.pack(fill="x", padx=12, pady=(0, 11))

            ctk.CTkLabel(
                engine_row,
                text="Engine",
                font=(theme.FONT_FAMILY, 11),
                text_color=theme.TEXT_SECONDARY,
            ).pack(side="left")

            self.bg_engine_menu = ctk.CTkOptionMenu(
                engine_row,
                values=[label for label, _eid in MACOS_BG_ENGINE_OPTIONS],
                width=202,
                height=29,
                corner_radius=8,
                fg_color=theme.BG_INPUT,
                button_color=theme.BTN_NEUTRAL,
                button_hover_color=theme.BTN_NEUTRAL_HOVER,
                dropdown_fg_color=theme.BG_CARD,
                dropdown_hover_color=theme.BG_CARD_HOVER,
                text_color=theme.TEXT_PRIMARY,
                font=(theme.FONT_FAMILY, 11),
                command=self._on_bg_engine_menu_changed,
            )
            self.bg_engine_menu.set(_ENGINE_TO_LABEL.get(self._bg_engine, MACOS_BG_ENGINE_OPTIONS[0][0]))
            self.bg_engine_menu.pack(side="right")

        self._refresh_rembg_summary()

    def is_rembg_expanded(self) -> bool:
        return self._rembg_expanded

    def toggle_rembg_accordion(self, expanded: Optional[bool] = None) -> None:
        target = (not self._rembg_expanded) if expanded is None else bool(expanded)
        self._rembg_expanded = target
        self.rembg_arrow_label.configure(text="▾" if target else "▸")
        if target:
            if not self.rembg_body.winfo_manager():
                self.rembg_body.pack(fill="x")
        else:
            self.rembg_body.pack_forget()
        self.scroll.refresh_scrollregion(immediate=True)

    def _handle_remove_bg_checkbox(self) -> None:
        self._refresh_rembg_summary()
        self.on_remove_bg_toggled(self.remove_bg_var.get())

    def _refresh_rembg_summary(self) -> None:
        if not hasattr(self, "rembg_summary_label") or not self.rembg_summary_label.winfo_exists():
            return
        if not self.remove_bg_var.get():
            self.rembg_summary_label.configure(text="Nonaktif", text_color=theme.TEXT_MUTED)
        else:
            short = _ENGINE_SHORT_SUMMARY.get(self._bg_engine, "BiRefNet")
            self.rembg_summary_label.configure(text=short, text_color=theme.TEXT_SECONDARY)

    def _on_bg_engine_menu_changed(self, selected_label: str) -> None:
        engine_id = _LABEL_TO_ENGINE.get(selected_label, default_bg_engine())
        self._bg_engine = engine_id
        self._refresh_rembg_summary()
        if self.on_bg_engine_changed is not None:
            self.on_bg_engine_changed(engine_id)

    def get_bg_engine(self) -> str:
        return self._bg_engine

    def set_bg_engine(self, engine_id: str) -> None:
        normalized = BackgroundRemover.normalize_engine(engine_id)
        self._bg_engine = normalized
        if self.bg_engine_menu is not None:
            label = _ENGINE_TO_LABEL.get(normalized, MACOS_BG_ENGINE_OPTIONS[0][0])
            self.bg_engine_menu.set(label)
        self._refresh_rembg_summary()
