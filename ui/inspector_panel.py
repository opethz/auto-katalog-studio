"""Right Inspector Panel (Material Design 3, smooth Windows scrolling, Grid row controls)."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Callable, Dict, List, Optional

import customtkinter as ctk

from core.color_extractor import is_valid_hex
from core.template_manager import LayerConfig
from ui import theme


class SmoothScrollableFrame(ctk.CTkScrollableFrame):
    """CTkScrollableFrame tuned for crisp, standard Windows MouseWheel speed without lag."""

    def _set_scroll_increments(self) -> None:
        # 18px per unit -> 3 units per mouse notch = ~54px (standard Windows feel)
        self._parent_canvas.configure(xscrollincrement=18, yscrollincrement=18)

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

        if sys.platform.startswith("win") or sys.platform == "darwin":
            delta = getattr(event, "delta", 0)
            if delta == 0:
                return None
            if abs(delta) >= 120:
                direction = int(-1 * (delta / 120))
                units = direction * 3
            else:
                units = -1 if delta > 0 else 1

            if self._shift_pressed:
                if self._parent_canvas.xview() != (0.0, 1.0):
                    self._parent_canvas.xview_scroll(units, "units")
                    return "break"
            else:
                if self._parent_canvas.yview() != (0.0, 1.0):
                    self._parent_canvas.yview_scroll(units, "units")
                    return "break"
        else:
            direction = -1 if getattr(event, "num", 5) == 4 else 1
            if self._parent_canvas.yview() != (0.0, 1.0):
                self._parent_canvas.yview_scroll(direction * 3, "units")
                return "break"
        return None

    def refresh_scrollregion(self) -> None:
        if self.winfo_exists():
            self.after_idle(self._update_scrollregion_now)

    def _update_scrollregion_now(self) -> None:
        if self.winfo_exists():
            bbox = self._parent_canvas.bbox("all")
            if bbox is not None:
                self._parent_canvas.configure(scrollregion=bbox)


class InspectorPanel(ctk.CTkFrame):
    """Scrollable right inspector (~356px) with MD3 styling and sticky action footer."""

    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        on_setting_changed: Callable[[], None],
        on_remove_bg_toggled: Callable[[bool], None],
        on_swatch_selected: Callable[[str], None],
        on_hex_applied: Callable[[str], None],
        on_ai_fill: Callable[[], None],
        on_pick_watermark: Callable[[], None],
        on_watermark_drag_toggled: Callable[[bool], None],
        on_watermark_style_changed: Callable[[], None],
        on_watermark_style_committed: Callable[[], None],
        on_reset_watermark_pos: Callable[[], None],
        on_save_jpg: Callable[[], None],
        on_copy_clipboard: Callable[[], None],
        on_open_output: Callable[[], None],
    ) -> None:
        super().__init__(
            parent,
            fg_color=theme.BG_PANEL,
            border_color=theme.BORDER_DIVIDER,
            border_width=1,
            corner_radius=theme.CORNER_CARD,
            width=358,
        )
        self.pack_propagate(False)

        self.on_setting_changed = on_setting_changed
        self.on_remove_bg_toggled = on_remove_bg_toggled
        self.on_swatch_selected = on_swatch_selected
        self.on_hex_applied = on_hex_applied
        self.on_ai_fill = on_ai_fill
        self.on_pick_watermark = on_pick_watermark
        self.on_watermark_drag_toggled = on_watermark_drag_toggled
        self.on_watermark_style_changed = on_watermark_style_changed
        self.on_watermark_style_committed = on_watermark_style_committed
        self.on_reset_watermark_pos = on_reset_watermark_pos
        self.on_save_jpg = on_save_jpg
        self.on_copy_clipboard = on_copy_clipboard
        self.on_open_output = on_open_output

        self._swatches: List[str] = ["#8AB4F8", "#81C995", "#FDD663", "#F28B82", "#C58AF9"]
        self._active_hex: str = "#8AB4F8"
        self._swatch_buttons: List[ctk.CTkButton] = []
        self._text_entries: Dict[str, ctk.CTkEntry] = {}
        self._custom_grid_rows: Optional[int] = None
        self._last_product_count: int = 0

        # Sticky footer pinned cleanly at bottom
        self.footer = ctk.CTkFrame(
            self,
            fg_color=theme.BG_PANEL,
            corner_radius=0,
        )
        self.footer.pack(side="bottom", fill="x", padx=14, pady=(8, 14))

        ctk.CTkFrame(self, fg_color=theme.BORDER_DIVIDER, height=1).pack(
            side="bottom", fill="x", padx=14, pady=(4, 2)
        )

        self.btn_save = ctk.CTkButton(
            self.footer,
            text="Simpan JPG (Ctrl+S)",
            height=40,
            corner_radius=theme.CORNER_BTN_PRIMARY,
            fg_color=theme.BTN_SAVE,
            hover_color=theme.BTN_SAVE_HOVER,
            text_color="#FFFFFF",
            font=(theme.FONT_FAMILY, 13, "bold"),
            command=self.on_save_jpg,
        )
        self.btn_save.pack(fill="x", pady=(4, 8))

        sub_row = ctk.CTkFrame(self.footer, fg_color="transparent")
        sub_row.pack(fill="x")
        sub_row.grid_columnconfigure(0, weight=1)
        sub_row.grid_columnconfigure(1, weight=1)

        self.btn_copy = ctk.CTkButton(
            sub_row,
            text="Copy ke Clipboard",
            height=34,
            corner_radius=theme.CORNER_BTN_TONAL,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=self.on_copy_clipboard,
        )
        self.btn_copy.grid(row=0, column=0, sticky="ew", padx=(0, 5))

        self.btn_open_out = ctk.CTkButton(
            sub_row,
            text="Buka Folder Output",
            height=34,
            corner_radius=theme.CORNER_BTN_TONAL,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=self.on_open_output,
        )
        self.btn_open_out.grid(row=0, column=1, sticky="ew", padx=(5, 0))

        # Smooth scrollable cards container
        self.scroll = SmoothScrollableFrame(
            self,
            fg_color="transparent",
            scrollbar_button_color=theme.SCROLLBAR_BTN,
            scrollbar_button_hover_color=theme.SCROLLBAR_BTN_HOVER,
        )
        self.scroll.pack(side="top", fill="both", expand=True, padx=8, pady=(8, 2))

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
            border_width=0,
            corner_radius=theme.CORNER_CARD,
        )
        card.pack(fill="x", padx=4, pady=(0, 11))
        ctk.CTkLabel(
            card,
            text=title,
            font=(theme.FONT_FAMILY, 13, "bold"),
            text_color=theme.TEXT_PRIMARY,
        ).pack(anchor="w", padx=14, pady=(14, 8))
        return card

    # --- Card 1: Susunan Produk ---
    def _build_layout_card(self) -> None:
        card = self._make_card("Susunan Produk")
        self.layout_card = card

        self.layout_seg = ctk.CTkSegmentedButton(
            card,
            values=["Grup/Satuan", "Grid"],
            fg_color=theme.BG_PANEL,
            selected_color=theme.BTN_TONAL_BG,
            selected_hover_color=theme.BTN_TONAL_HOVER,
            unselected_color=theme.BG_PANEL,
            unselected_hover_color=theme.BG_CARD_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=(theme.FONT_FAMILY, 12, "bold"),
            height=34,
            corner_radius=theme.CORNER_BTN_TONAL,
            command=self._on_layout_mode_changed,
        )
        self.layout_seg.set("Grup/Satuan")
        self.layout_seg.pack(fill="x", padx=14, pady=(0, 10))

        # Dynamic Grid Rows Sub-panel (hidden unless mode == "Grid")
        self.grid_options_frame = ctk.CTkFrame(card, fg_color=theme.BG_PANEL, corner_radius=12)

        g_head = ctk.CTkFrame(self.grid_options_frame, fg_color="transparent")
        g_head.pack(fill="x", padx=10, pady=(8, 4))

        ctk.CTkLabel(
            g_head,
            text="Jumlah Baris",
            font=(theme.FONT_FAMILY, 11, "bold"),
            text_color=theme.TEXT_PRIMARY,
        ).pack(side="left")

        self.grid_info_label = ctk.CTkLabel(
            g_head,
            text="",
            font=(theme.FONT_FAMILY, 11),
            text_color=theme.ACCENT_PRIMARY,
        )
        self.grid_info_label.pack(side="right")

        self.grid_rows_seg = ctk.CTkSegmentedButton(
            self.grid_options_frame,
            values=["Auto", "1", "2", "3", "4", "Isi Sendiri"],
            fg_color=theme.BG_INPUT,
            selected_color=theme.BTN_TONAL_BG,
            selected_hover_color=theme.BTN_TONAL_HOVER,
            unselected_color=theme.BG_INPUT,
            unselected_hover_color=theme.BG_CARD_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=(theme.FONT_FAMILY, 11, "bold"),
            height=30,
            corner_radius=14,
            command=self._on_grid_rows_seg_changed,
        )
        self.grid_rows_seg.set("Auto")
        self.grid_rows_seg.pack(fill="x", padx=10, pady=(0, 8))

        self.grid_custom_row = ctk.CTkFrame(self.grid_options_frame, fg_color="transparent")

        self.grid_custom_entry = ctk.CTkEntry(
            self.grid_custom_row,
            placeholder_text="cth: 5",
            fg_color=theme.BG_INPUT,
            border_color=theme.BORDER_SUBTLE,
            text_color=theme.TEXT_PRIMARY,
            width=84,
            height=30,
            corner_radius=10,
            font=(theme.FONT_FAMILY, 11),
        )
        self.grid_custom_entry.pack(side="left")
        self.grid_custom_entry.bind("<Return>", lambda _e: self._apply_custom_grid_rows())

        ctk.CTkButton(
            self.grid_custom_row,
            text="OK",
            width=52,
            height=30,
            corner_radius=14,
            fg_color=theme.BTN_TONAL_BG,
            hover_color=theme.BTN_TONAL_HOVER,
            text_color=theme.BTN_TONAL_FG,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=self._apply_custom_grid_rows,
        ).pack(side="left", padx=(6, 8))

        self.grid_custom_hint = ctk.CTkLabel(
            self.grid_custom_row,
            text="Angka 1–20",
            font=(theme.FONT_FAMILY, 10),
            text_color=theme.TEXT_SECONDARY,
        )
        self.grid_custom_hint.pack(side="left")

        # Scale slider anchor frame (keeps Grid options above slider)
        self.scale_head = ctk.CTkFrame(card, fg_color="transparent")
        self.scale_head.pack(fill="x", padx=14)
        ctk.CTkLabel(
            self.scale_head,
            text="Skala Koreksi Produk",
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
            button_color=theme.ACCENT_PRIMARY,
            button_hover_color=theme.BORDER_FOCUS,
            progress_color=theme.ACCENT_PRIMARY,
            fg_color=theme.BORDER_SUBTLE,
            command=self._on_slider_move,
        )
        self.scale_slider.set(100)
        self.scale_slider.pack(fill="x", padx=14, pady=(4, 10))

        self.drop_shadow_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            card,
            text="Drop Shadow halus",
            variable=self.drop_shadow_var,
            command=self.on_setting_changed,
            font=(theme.FONT_FAMILY, 12),
            text_color=theme.TEXT_PRIMARY,
            fg_color=theme.ACCENT_PRIMARY,
            hover_color=theme.BORDER_FOCUS,
            checkmark_color=theme.ACCENT_PRIMARY_TEXT,
            border_color=theme.BORDER_SUBTLE,
            checkbox_width=18,
            checkbox_height=18,
        ).pack(anchor="w", padx=14, pady=(0, 14))

    def _on_layout_mode_changed(self, _value: str) -> None:
        self.sync_grid_controls_visibility()
        self.on_setting_changed()

    def sync_grid_controls_visibility(self) -> None:
        is_grid = self.layout_seg.get() == "Grid"
        if is_grid:
            if not self.grid_options_frame.winfo_manager():
                self.grid_options_frame.pack(fill="x", padx=14, pady=(0, 10), before=self.scale_head)
            if self.grid_rows_seg.get() == "Isi Sendiri":
                if not self.grid_custom_row.winfo_manager():
                    self.grid_custom_row.pack(fill="x", padx=10, pady=(0, 8))
            else:
                self.grid_custom_row.pack_forget()
        else:
            self.grid_options_frame.pack_forget()
        self.update_grid_info(self._last_product_count)
        self.scroll.refresh_scrollregion()

    def _on_grid_rows_seg_changed(self, value: str) -> None:
        if value == "Isi Sendiri":
            self.grid_custom_row.pack(fill="x", padx=10, pady=(0, 8))
            self.grid_custom_hint.configure(text="Angka 1–20", text_color=theme.TEXT_SECONDARY)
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
            self.grid_custom_hint.configure(text="Harus angka 1–20", text_color=theme.WARNING_FG)
            return

        self._custom_grid_rows = val
        self.grid_custom_hint.configure(text=f"Pakai {val} baris", text_color=theme.STATUS_AI_READY_FG)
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
        if sel == "Isi Sendiri":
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
            self.grid_rows_seg.set("Isi Sendiri")
            self.grid_custom_entry.delete(0, "end")
            self.grid_custom_entry.insert(0, str(self._custom_grid_rows))
        self.sync_grid_controls_visibility()

    def update_grid_info(self, product_count: int) -> None:
        self._last_product_count = max(0, int(product_count))
        if self.layout_seg.get() != "Grid":
            self.grid_info_label.configure(text="")
            return
        if self._last_product_count == 0:
            self.grid_info_label.configure(text="Grid: 0 foto")
            return
        from core.image_composer import ImageComposer

        rows, cols, _ = ImageComposer.compute_grid_layout(
            n=self._last_product_count,
            mask_box=(0, 0, 1080, 1080),
            grid_rows=self.get_grid_rows(),
        )
        self.grid_info_label.configure(text=f"Grid: {rows} baris × {cols} kolom")

    def _on_slider_move(self, val: float) -> None:
        self.scale_val_label.configure(text=f"{int(round(val))}%")
        self.on_setting_changed()

    # --- Card 2: Warna Border / Auto-Recolor ---
    def _build_recolor_card(self) -> None:
        card = self._make_card("Warna Border / Auto-Recolor")

        self.swatch_row = ctk.CTkFrame(card, fg_color="transparent")
        self.swatch_row.pack(fill="x", padx=14, pady=(0, 10))

        self._swatch_buttons = []
        for idx in range(5):
            btn = ctk.CTkButton(
                self.swatch_row,
                text="",
                width=46,
                height=36,
                corner_radius=12,
                border_width=2,
                border_color=theme.BORDER_SUBTLE,
                fg_color=self._swatches[idx],
                hover_color=self._swatches[idx],
                command=lambda i=idx: self._click_swatch(i),
            )
            btn.pack(side="left", padx=(0 if idx == 0 else 7, 0))
            self._swatch_buttons.append(btn)

        hex_row = ctk.CTkFrame(card, fg_color="transparent")
        hex_row.pack(fill="x", padx=14, pady=(2, 14))

        self.hex_preview = ctk.CTkFrame(
            hex_row,
            width=30,
            height=32,
            corner_radius=10,
            fg_color=self._active_hex,
            border_color=theme.BORDER_SUBTLE,
            border_width=1,
        )
        self.hex_preview.pack(side="left", padx=(0, 8))

        self.hex_entry = ctk.CTkEntry(
            hex_row,
            placeholder_text="#8AB4F8",
            fg_color=theme.BG_INPUT,
            border_color=theme.BORDER_SUBTLE,
            text_color=theme.TEXT_PRIMARY,
            height=32,
            corner_radius=10,
            font=(theme.FONT_FAMILY, 11),
        )
        self.hex_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.hex_entry.insert(0, self._active_hex)
        self.hex_entry.bind("<Return>", lambda _e: self._apply_manual_hex())

        ctk.CTkButton(
            hex_row,
            text="Pakai",
            width=66,
            height=32,
            corner_radius=theme.CORNER_BTN_TONAL,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=self._apply_manual_hex,
        ).pack(side="right")

        self._refresh_swatch_highlight()

    def _click_swatch(self, idx: int) -> None:
        hex_code = self._swatches[idx]
        self.set_active_color(hex_code)
        self.on_swatch_selected(hex_code)

    def _apply_manual_hex(self) -> None:
        raw = self.hex_entry.get().strip()
        if not raw.startswith("#"):
            raw = f"#{raw}"
        if is_valid_hex(raw):
            if len(raw) == 4:
                raw = "#" + "".join(ch * 2 for ch in raw[1:])
            raw = raw.upper()
            self.set_active_color(raw)
            self.on_hex_applied(raw)

    def set_swatches(self, colors: List[str], select_first: bool = True) -> None:
        padded = list(colors[:5])
        while len(padded) < 5:
            padded.append("#8AB4F8")
        self._swatches = [c.upper() for c in padded]
        for btn, color in zip(self._swatch_buttons, self._swatches):
            btn.configure(fg_color=color, hover_color=color)
        if select_first and self._swatches:
            self.set_active_color(self._swatches[0])
        else:
            self._refresh_swatch_highlight()

    def set_active_color(self, hex_code: str) -> None:
        self._active_hex = hex_code.upper()
        self.hex_entry.delete(0, "end")
        self.hex_entry.insert(0, self._active_hex)
        self.hex_preview.configure(fg_color=self._active_hex)
        self._refresh_swatch_highlight()

    def _refresh_swatch_highlight(self) -> None:
        for btn, color in zip(self._swatch_buttons, self._swatches):
            is_selected = color.upper() == self._active_hex.upper()
            btn.configure(
                border_color=theme.TEXT_PRIMARY if is_selected else theme.BORDER_SUBTLE,
                border_width=2 if is_selected else 1,
            )

    # --- Card 3: Text Slots ---
    def _build_text_slots_card(self) -> None:
        card = ctk.CTkFrame(
            self.scroll,
            fg_color=theme.BG_CARD,
            border_width=0,
            corner_radius=theme.CORNER_CARD,
        )
        card.pack(fill="x", padx=4, pady=(0, 11))
        self.text_card = card

        head = ctk.CTkFrame(card, fg_color="transparent")
        head.pack(fill="x", padx=14, pady=(14, 8))

        ctk.CTkLabel(
            head,
            text="Text Slots",
            font=(theme.FONT_FAMILY, 13, "bold"),
            text_color=theme.TEXT_PRIMARY,
        ).pack(side="left")

        self.btn_ai_fill = ctk.CTkButton(
            head,
            text="✨ Isi Teks Otomatis (AI)",
            height=30,
            corner_radius=theme.CORNER_BTN_TONAL,
            fg_color=theme.BTN_TONAL_BG,
            hover_color=theme.BTN_TONAL_HOVER,
            text_color=theme.BTN_TONAL_FG,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=self.on_ai_fill,
        )
        self.btn_ai_fill.pack(side="right")

        self.text_slots_container = ctk.CTkFrame(card, fg_color="transparent")
        self.text_slots_container.pack(fill="x", padx=14, pady=(0, 6))

        meta_frame = ctk.CTkFrame(card, fg_color=theme.BG_PANEL, corner_radius=12)
        meta_frame.pack(fill="x", padx=14, pady=(4, 14))

        ctk.CTkLabel(
            meta_frame,
            text="Penamaan File Output (Opsional)",
            font=(theme.FONT_FAMILY, 10, "bold"),
            text_color=theme.TEXT_SECONDARY,
        ).pack(anchor="w", padx=10, pady=(8, 4))

        meta_grid = ctk.CTkFrame(meta_frame, fg_color="transparent")
        meta_grid.pack(fill="x", padx=10, pady=(0, 10))
        meta_grid.grid_columnconfigure(0, weight=1)
        meta_grid.grid_columnconfigure(1, weight=1)

        self.brand_entry = ctk.CTkEntry(
            meta_grid,
            placeholder_text="Brand (opsional)",
            fg_color=theme.BG_INPUT,
            border_color=theme.BORDER_SUBTLE,
            text_color=theme.TEXT_PRIMARY,
            height=30,
            corner_radius=10,
            font=(theme.FONT_FAMILY, 11),
        )
        self.brand_entry.grid(row=0, column=0, sticky="ew", padx=(0, 4))

        self.jenis_entry = ctk.CTkEntry(
            meta_grid,
            placeholder_text="Jenis Produk",
            fg_color=theme.BG_INPUT,
            border_color=theme.BORDER_SUBTLE,
            text_color=theme.TEXT_PRIMARY,
            height=30,
            corner_radius=10,
            font=(theme.FONT_FAMILY, 11),
        )
        self.jenis_entry.grid(row=0, column=1, sticky="ew", padx=(4, 0))

    def set_text_slots(self, slots: List[LayerConfig], preserve_existing: bool = False) -> None:
        old_vals = self.get_text_values() if preserve_existing else {}
        for child in self.text_slots_container.winfo_children():
            child.destroy()
        self._text_entries.clear()

        if not slots:
            ctk.CTkLabel(
                self.text_slots_container,
                text="Template ini tidak memiliki Text Slot.",
                font=(theme.FONT_FAMILY, 11),
                text_color=theme.TEXT_MUTED,
            ).pack(anchor="w", pady=4)
            self.scroll.refresh_scrollregion()
            return

        for slot in slots:
            row = ctk.CTkFrame(self.text_slots_container, fg_color="transparent")
            row.pack(fill="x", pady=(0, 8))

            lbl_row = ctk.CTkFrame(row, fg_color="transparent")
            lbl_row.pack(fill="x")

            ctk.CTkLabel(
                lbl_row,
                text=slot.name,
                font=(theme.FONT_FAMILY, 11, "bold"),
                text_color=theme.TEXT_SECONDARY,
            ).pack(side="left")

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
                height=34,
                corner_radius=10,
                font=(theme.FONT_FAMILY, 11),
            )
            entry.pack(fill="x", pady=(4, 0))
            initial = old_vals.get(slot.id, slot.default_text or "")
            if initial:
                entry.insert(0, initial)
            entry.bind("<Return>", lambda _e: self.on_setting_changed())
            entry.bind("<FocusOut>", lambda _e: self.on_setting_changed())
            self._text_entries[slot.id] = entry

        self.scroll.refresh_scrollregion()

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

    # --- Card 4: Watermark ---
    def _build_watermark_card(self) -> None:
        card = self._make_card("Watermark")

        self.watermark_enabled_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            card,
            text="Tampilkan Watermark",
            variable=self.watermark_enabled_var,
            command=self.on_setting_changed,
            font=(theme.FONT_FAMILY, 12),
            text_color=theme.TEXT_PRIMARY,
            fg_color=theme.ACCENT_PRIMARY,
            hover_color=theme.BORDER_FOCUS,
            checkmark_color=theme.ACCENT_PRIMARY_TEXT,
            border_color=theme.BORDER_SUBTLE,
            checkbox_width=18,
            checkbox_height=18,
        ).pack(anchor="w", padx=14, pady=(0, 8))

        self.wm_source_row = ctk.CTkFrame(card, fg_color="transparent")
        self.wm_source_row.pack(fill="x", padx=14, pady=(0, 10))

        self.btn_pick_wm = ctk.CTkButton(
            self.wm_source_row,
            text="Pilih watermark.png",
            height=30,
            width=142,
            corner_radius=theme.CORNER_BTN_TONAL,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=(theme.FONT_FAMILY, 11),
            command=self.on_pick_watermark,
        )
        self.btn_pick_wm.pack(side="left")

        self.wm_filename_label = ctk.CTkLabel(
            self.wm_source_row,
            text="Belum dipilih",
            font=(theme.FONT_FAMILY, 11),
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
        )
        self.wm_filename_label.pack(side="left", fill="x", expand=True, padx=(8, 0))

        # Opacity slider (10% - 100%)
        op_head = ctk.CTkFrame(card, fg_color="transparent")
        op_head.pack(fill="x", padx=14)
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
            card,
            from_=10,
            to=100,
            number_of_steps=90,
            button_color=theme.ACCENT_PRIMARY,
            button_hover_color=theme.BORDER_FOCUS,
            progress_color=theme.ACCENT_PRIMARY,
            fg_color=theme.BORDER_SUBTLE,
            command=self._on_wm_opacity_move,
        )
        self.wm_opacity_slider.set(100)
        self.wm_opacity_slider.pack(fill="x", padx=14, pady=(2, 8))
        self.wm_opacity_slider.bind("<ButtonRelease-1>", lambda _e: self.on_watermark_style_committed())

        # Ukuran / Skala slider (20% - 200%)
        sc_head = ctk.CTkFrame(card, fg_color="transparent")
        sc_head.pack(fill="x", padx=14)
        ctk.CTkLabel(
            sc_head,
            text="Ukuran / Skala",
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
            card,
            from_=20,
            to=200,
            number_of_steps=180,
            button_color=theme.ACCENT_PRIMARY,
            button_hover_color=theme.BORDER_FOCUS,
            progress_color=theme.ACCENT_PRIMARY,
            fg_color=theme.BORDER_SUBTLE,
            command=self._on_wm_scale_move,
        )
        self.wm_scale_slider.set(100)
        self.wm_scale_slider.pack(fill="x", padx=14, pady=(2, 10))
        self.wm_scale_slider.bind("<ButtonRelease-1>", lambda _e: self.on_watermark_style_committed())

        self.watermark_drag_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            card,
            text="Geser Watermark di Preview",
            variable=self.watermark_drag_var,
            command=lambda: self.on_watermark_drag_toggled(self.watermark_drag_var.get()),
            font=(theme.FONT_FAMILY, 12),
            text_color=theme.TEXT_PRIMARY,
            fg_color=theme.ACCENT_PRIMARY,
            hover_color=theme.BORDER_FOCUS,
            checkmark_color=theme.ACCENT_PRIMARY_TEXT,
            border_color=theme.BORDER_SUBTLE,
            checkbox_width=18,
            checkbox_height=18,
        ).pack(anchor="w", padx=14, pady=(0, 10))

        pos_row = ctk.CTkFrame(card, fg_color="transparent")
        pos_row.pack(fill="x", padx=14, pady=(0, 14))

        ctk.CTkButton(
            pos_row,
            text="Reset Tengah",
            height=28,
            width=102,
            corner_radius=theme.CORNER_BTN_TONAL,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=self.on_reset_watermark_pos,
        ).pack(side="left")

        self.wm_pos_label = ctk.CTkLabel(
            pos_row,
            text="Posisi: Center",
            font=(theme.FONT_FAMILY, 11),
            text_color=theme.TEXT_SECONDARY,
            anchor="e",
        )
        self.wm_pos_label.pack(side="right", fill="x", expand=True, padx=(8, 0))

    def _on_wm_opacity_move(self, val: float) -> None:
        self.wm_opacity_val_label.configure(text=f"{int(round(val))}%")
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

    def set_watermark_pos_display(self, wx: Optional[int], wy: Optional[int]) -> None:
        if wx is None or wy is None:
            self.wm_pos_label.configure(text="Posisi: Center", text_color=theme.TEXT_SECONDARY)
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
        self.scroll.refresh_scrollregion()

    def set_watermark_display(self, path_str: str) -> None:
        if path_str and Path(path_str).exists():
            name = Path(path_str).name
            if len(name) > 20:
                name = name[:17] + "..."
            self.wm_filename_label.configure(text=name, text_color=theme.TEXT_PRIMARY)
        else:
            self.wm_filename_label.configure(text="Belum dipilih", text_color=theme.TEXT_MUTED)

    # --- Card 5: Auto Remove BG ---
    def _build_rembg_card(self) -> None:
        card = self._make_card("Auto Remove BG")

        self.remove_bg_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            card,
            text="Hapus background otomatis (birefnet-general)",
            variable=self.remove_bg_var,
            command=lambda: self.on_remove_bg_toggled(self.remove_bg_var.get()),
            font=(theme.FONT_FAMILY, 12),
            text_color=theme.TEXT_PRIMARY,
            fg_color=theme.ACCENT_PRIMARY,
            hover_color=theme.BORDER_FOCUS,
            checkmark_color=theme.ACCENT_PRIMARY_TEXT,
            border_color=theme.BORDER_SUBTLE,
            checkbox_width=18,
            checkbox_height=18,
        ).pack(anchor="w", padx=14, pady=(0, 6))

        ctk.CTkLabel(
            card,
            text="Otomatis dilewati jika foto sudah transparan.",
            font=(theme.FONT_FAMILY, 11),
            text_color=theme.TEXT_MUTED,
        ).pack(anchor="w", padx=14, pady=(0, 14))
