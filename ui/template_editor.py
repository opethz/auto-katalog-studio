"""Modal window for creating, editing, and duplicating Dynamic Layer Templates."""

from __future__ import annotations

from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Callable, Dict, List, Optional, Tuple
import uuid

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageTk
from tkinterdnd2 import DND_FILES

from core.image_composer import ImageComposer
from core.template_manager import (
    LAYER_POSITIONS,
    LAYER_ROLES,
    TEXT_SOURCES,
    TEXT_STYLES,
    LayerConfig,
    TemplateConfig,
    TemplateManager,
)
from ui import theme
from ui.inspector_panel import SmoothScrollableFrame, bind_entry_focus_border

SUPPORTED_LAYER_EXTS = {".png", ".webp", ".jpg", ".jpeg"}


class TemplateEditorDialog(ctk.CTkToplevel):
    """Dynamic Layer Template Builder (+ Tambah Template / Edit / Duplikat)."""

    SNAP_THRESHOLD_PX = 14.0

    def __init__(
        self,
        parent: ctk.CTk,
        template_manager: TemplateManager,
        composer: ImageComposer,
        mode: str = "new",  # "new" | "edit" | "duplicate"
        source_template: Optional[TemplateConfig] = None,
        on_saved: Optional[Callable[[TemplateConfig], None]] = None,
    ) -> None:
        super().__init__(parent)
        self.template_manager = template_manager
        self.composer = composer
        self.mode = mode
        self.on_saved = on_saved
        self.old_folder_name = source_template.folder_name if (mode == "edit" and source_template) else None

        if mode == "edit" and source_template:
            self.working = TemplateConfig.from_dict(source_template.to_dict(), source_template.folder_name)
            title_txt = f"Edit Template — {source_template.name}"
        elif mode == "duplicate" and source_template:
            self.working = template_manager.clone_template_for_duplicate(source_template)
            title_txt = f"Duplikat Template — {source_template.name}"
        else:
            self.working = TemplateConfig(
                name="Template Baru",
                folder_name="Template_Baru",
                canvas_width=1080,
                canvas_height=1080,
                layers=[
                    LayerConfig(
                        id=f"layer_{uuid.uuid4().hex[:8]}",
                        name="Background",
                        role="Background",
                        position="Di Belakang Produk",
                    ),
                    LayerConfig(
                        id=f"layer_{uuid.uuid4().hex[:8]}",
                        name="Area Produk",
                        role="Product Mask",
                        position="Di Belakang Produk",
                    ),
                ],
            )
            title_txt = "+ Tambah Template Baru"

        self.title(title_txt)
        self.geometry("1180x760")
        self.minsize(980, 640)
        self.configure(fg_color=theme.BG_WINDOW)
        self.transient(parent)
        self.grab_set()

        self._preview_photo: Optional[ImageTk.PhotoImage] = None
        self._last_rendered_preview: Optional[Image.Image] = None
        self._preview_geom: Tuple[float, float, int, int, float, int, int] = (0.0, 0.0, 320, 320, 0.3, 1080, 1080)
        self._slot_boxes: Dict[str, Tuple[int, int, int, int]] = {}
        self._xy_entries: Dict[str, Tuple[ctk.CTkEntry, ctk.CTkEntry]] = {}
        self._dragging_layer: Optional[LayerConfig] = None
        self._selected_slot_id: Optional[str] = None
        self._drag_offset: Tuple[float, float] = (0.0, 0.0)
        self._drag_snap: Tuple[bool, bool] = (False, False)
        self._drag_render_after_id: Optional[str] = None
        self._canvas_resize_after_id: Optional[str] = None

        self._build_ui()
        self._rebuild_layer_cards()
        self.after(60, self._update_mini_preview)

    def _build_ui(self) -> None:
        # Top Header Bar
        top_bar = ctk.CTkFrame(
            self,
            fg_color=theme.BG_PANEL,
            border_width=0,
            corner_radius=0,
            height=54,
        )
        top_bar.pack(fill="x")
        top_bar.pack_propagate(False)

        ctk.CTkFrame(self, fg_color=theme.BORDER_DIVIDER, height=1, corner_radius=0).pack(fill="x")

        ctk.CTkLabel(
            top_bar,
            text="Nama Template",
            font=(theme.FONT_FAMILY, 12, "bold"),
            text_color=theme.TEXT_SECONDARY,
        ).pack(side="left", padx=(16, 8))

        self.name_entry = ctk.CTkEntry(
            top_bar,
            width=230,
            height=32,
            corner_radius=8,
            fg_color=theme.BG_INPUT,
            border_color=theme.BORDER_SUBTLE,
            text_color=theme.TEXT_PRIMARY,
            font=(theme.FONT_FAMILY, 12),
        )
        self.name_entry.pack(side="left")
        self.name_entry.insert(0, self.working.name)
        bind_entry_focus_border(self.name_entry)

        ctk.CTkLabel(
            top_bar,
            text="Kanvas (px)",
            font=(theme.FONT_FAMILY, 11),
            text_color=theme.TEXT_SECONDARY,
        ).pack(side="left", padx=(16, 6))

        self.cw_entry = ctk.CTkEntry(
            top_bar,
            width=64,
            height=32,
            corner_radius=8,
            fg_color=theme.BG_INPUT,
            border_color=theme.BORDER_SUBTLE,
            text_color=theme.TEXT_PRIMARY,
            font=(theme.FONT_FAMILY, 11),
        )
        self.cw_entry.pack(side="left")
        self.cw_entry.insert(0, str(self.working.canvas_width))
        self.cw_entry.bind("<FocusOut>", lambda _e: self._update_mini_preview(), add="+")
        bind_entry_focus_border(self.cw_entry)

        ctk.CTkLabel(top_bar, text="×", text_color=theme.TEXT_SECONDARY).pack(side="left", padx=4)

        self.ch_entry = ctk.CTkEntry(
            top_bar,
            width=64,
            height=32,
            corner_radius=8,
            fg_color=theme.BG_INPUT,
            border_color=theme.BORDER_SUBTLE,
            text_color=theme.TEXT_PRIMARY,
            font=(theme.FONT_FAMILY, 11),
        )
        self.ch_entry.pack(side="left")
        self.ch_entry.insert(0, str(self.working.canvas_height))
        self.ch_entry.bind("<FocusOut>", lambda _e: self._update_mini_preview(), add="+")
        bind_entry_focus_border(self.ch_entry)

        ctk.CTkButton(
            top_bar,
            text="Simpan Template",
            width=142,
            height=34,
            corner_radius=theme.CORNER_BTN_PRIMARY,
            fg_color=theme.BTN_SAVE,
            hover_color=theme.BTN_SAVE_HOVER,
            text_color="#FFFFFF",
            font=(theme.FONT_FAMILY, 12, "bold"),
            command=self._save_and_close,
        ).pack(side="right", padx=(8, 16))

        ctk.CTkButton(
            top_bar,
            text="Batal",
            width=80,
            height=34,
            corner_radius=theme.CORNER_BTN,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            border_color=theme.BORDER_SUBTLE,
            border_width=1,
            text_color=theme.TEXT_SECONDARY,
            font=(theme.FONT_FAMILY, 12),
            command=self.destroy,
        ).pack(side="right")

        ctk.CTkButton(
            top_bar,
            text="+ Tambah Layer",
            width=132,
            height=34,
            corner_radius=theme.CORNER_BTN,
            fg_color=theme.BTN_TONAL_BG,
            hover_color=theme.BTN_TONAL_HOVER,
            text_color=theme.BTN_TONAL_FG,
            font=(theme.FONT_FAMILY, 12, "bold"),
            command=self._add_layer,
        ).pack(side="right", padx=(0, 10))

        # Body Split: Layer list (left, weight 3) + Interactive 1:1 Preview (right, weight 2)
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=14, pady=14)
        body.grid_columnconfigure(0, weight=3, minsize=540)
        body.grid_columnconfigure(1, weight=2, minsize=380)
        body.grid_rowconfigure(0, weight=1)

        left_col = ctk.CTkFrame(
            body,
            fg_color=theme.BG_PANEL,
            border_color=theme.BORDER_DIVIDER,
            border_width=1,
            corner_radius=theme.CORNER_CARD,
        )
        left_col.grid(row=0, column=0, sticky="nsew", padx=(0, 12))

        left_head = ctk.CTkFrame(left_col, fg_color="transparent")
        left_head.pack(fill="x", padx=14, pady=(12, 6))

        ctk.CTkLabel(
            left_head,
            text="Susunan Dynamic Layer (Drag & Drop PNG langsung ke card layer)",
            font=(theme.FONT_FAMILY, 13, "bold"),
            text_color=theme.TEXT_PRIMARY,
        ).pack(side="left")

        self.layer_count_lbl = ctk.CTkLabel(
            left_head,
            text="0 layer",
            font=(theme.FONT_FAMILY, 11),
            text_color=theme.TEXT_SECONDARY,
        )
        self.layer_count_lbl.pack(side="right")

        self.layers_scroll = SmoothScrollableFrame(
            left_col,
            fg_color="transparent",
            scrollbar_button_color=theme.SCROLLBAR_BTN,
            scrollbar_button_hover_color=theme.SCROLLBAR_BTN_HOVER,
        )
        self.layers_scroll.pack(fill="both", expand=True, padx=8, pady=(4, 10))

        # Right preview column (responsive!)
        right_col = ctk.CTkFrame(
            body,
            fg_color=theme.BG_PANEL,
            border_color=theme.BORDER_DIVIDER,
            border_width=1,
            corner_radius=theme.CORNER_CARD,
        )
        right_col.grid(row=0, column=1, sticky="nsew")

        prev_head = ctk.CTkFrame(right_col, fg_color="transparent")
        prev_head.pack(fill="x", padx=14, pady=(14, 4))

        ctk.CTkLabel(
            prev_head,
            text="Preview Struktur Template (1:1)",
            font=(theme.FONT_FAMILY, 13, "bold"),
            text_color=theme.TEXT_PRIMARY,
        ).pack(side="left")

        ctk.CTkButton(
            prev_head,
            text="Refresh",
            width=76,
            height=28,
            corner_radius=14,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=self._update_mini_preview,
        ).pack(side="right")

        self.drag_hint_lbl = ctk.CTkLabel(
            right_col,
            text="Tip: Klik & drag Text Slot di preview untuk atur posisi X/Y (auto-snap tengah).",
            font=(theme.FONT_FAMILY, 11),
            text_color=theme.ACCENT_PRIMARY,
            anchor="w",
        )
        self.drag_hint_lbl.pack(fill="x", padx=14, pady=(0, 6))

        # Native tk.Canvas for crisp 1:1 scaling + real-time interactive text slot dragging
        preview_wrap = ctk.CTkFrame(
            right_col,
            fg_color=theme.BG_STAGE,
            border_color=theme.BORDER_DIVIDER,
            border_width=1,
            corner_radius=theme.CORNER_ITEM,
        )
        preview_wrap.pack(fill="both", expand=True, padx=14, pady=(0, 10))

        self.preview_canvas = tk.Canvas(
            preview_wrap,
            bg=theme.BG_STAGE,
            highlightthickness=0,
            bd=0,
            cursor="arrow",
        )
        self.preview_canvas.pack(fill="both", expand=True, padx=4, pady=4)
        self.preview_canvas.bind("<Configure>", self._on_preview_canvas_resize)
        self.preview_canvas.bind("<ButtonPress-1>", self._on_canvas_mouse_down)
        self.preview_canvas.bind("<B1-Motion>", self._on_canvas_mouse_drag)
        self.preview_canvas.bind("<ButtonRelease-1>", self._on_canvas_mouse_up)
        self.preview_canvas.bind("<Motion>", self._on_canvas_mouse_move)

        guide = (
            "Panduan Peran Layer:\n"
            "• Background: Latar dasar selain putih polos.\n"
            "• Product Mask: Tidak tampil; batas & auto-fit produk.\n"
            "• Auto-Recolor: Ikut warna produk / swatch / Hex manual.\n"
            "• Watermark: Disarankan di atas produk & di bawah teks/border.\n"
            "• Static: Dikunci apa adanya (logo, badge, dekorasi).\n"
            "• Text Slot: Anchor terkunci di tengah (X, Y)."
        )
        ctk.CTkLabel(
            right_col,
            text=guide,
            font=(theme.FONT_FAMILY, 11),
            text_color=theme.TEXT_SECONDARY,
            justify="left",
        ).pack(anchor="w", padx=14, pady=(0, 12))

    # ------------------------------------------------------------------
    # Layer CRUD
    # ------------------------------------------------------------------
    def _get_canvas_size(self) -> Tuple[int, int]:
        try:
            w = max(200, int(self.cw_entry.get().strip()))
        except ValueError:
            w = 1080
        try:
            h = max(200, int(self.ch_entry.get().strip()))
        except ValueError:
            h = 1080
        return (w, h)

    def _add_layer(self) -> None:
        new_layer = LayerConfig(
            id=f"layer_{uuid.uuid4().hex[:8]}",
            name=f"Layer {len(self.working.layers) + 1}",
            role="Static",
            position="Di Depan Produk",
        )
        self.working.layers.append(new_layer)
        self._rebuild_layer_cards()
        self._update_mini_preview()

    def _move_layer(self, index: int, direction: int) -> None:
        target = index + direction
        if 0 <= target < len(self.working.layers):
            self.working.layers[index], self.working.layers[target] = (
                self.working.layers[target],
                self.working.layers[index],
            )
            self._rebuild_layer_cards()
            self._update_mini_preview()

    def _delete_layer(self, index: int) -> None:
        if 0 <= index < len(self.working.layers):
            removed = self.working.layers.pop(index)
            if self._selected_slot_id == removed.id:
                self._selected_slot_id = None
            self._rebuild_layer_cards()
            self._update_mini_preview()

    def _upload_png(self, layer: LayerConfig) -> None:
        path_str = filedialog.askopenfilename(
            parent=self,
            title=f"Pilih PNG Layer ({layer.name})",
            filetypes=[("PNG Images", "*.png"), ("All Images", "*.png;*.webp;*.jpg;*.jpeg")],
        )
        if not path_str:
            return
        self._assign_layer_image(layer, path_str)

    def _assign_layer_image(self, layer: LayerConfig, path_str: str) -> None:
        layer.source_path = path_str
        layer.file = Path(path_str).name
        self._rebuild_layer_cards()
        self._update_mini_preview()

    # ------------------------------------------------------------------
    # Layer Cards Builder + Drag & Drop PNG per Card
    # ------------------------------------------------------------------
    def _rebuild_layer_cards(self) -> None:
        for child in self.layers_scroll.winfo_children():
            child.destroy()
        self._xy_entries.clear()

        n = len(self.working.layers)
        self.layer_count_lbl.configure(text=f"{n} layer")
        expected_size = self._get_canvas_size()

        for idx, layer in enumerate(self.working.layers):
            card = ctk.CTkFrame(
                self.layers_scroll,
                fg_color=theme.BG_CARD,
                border_color=theme.BORDER_CARD,
                border_width=1,
                corner_radius=theme.CORNER_CARD,
            )
            card.pack(fill="x", padx=4, pady=(0, 8))

            # Row 1: Order, Name, Role, Position, Up/Down/Delete
            row1 = ctk.CTkFrame(card, fg_color="transparent")
            row1.pack(fill="x", padx=12, pady=(10, 6))

            order_lbl = ctk.CTkLabel(
                row1,
                text=f"#{idx + 1}",
                font=(theme.FONT_FAMILY, 11, "bold"),
                text_color=theme.ACCENT_PRIMARY,
                width=26,
            )
            order_lbl.pack(side="left")

            name_entry = ctk.CTkEntry(
                row1,
                width=160,
                height=30,
                corner_radius=10,
                fg_color=theme.BG_INPUT,
                border_color=theme.BORDER_SUBTLE,
                text_color=theme.TEXT_PRIMARY,
                font=(theme.FONT_FAMILY, 11),
                placeholder_text="Nama/keterangan layer",
            )
            name_entry.pack(side="left", padx=(2, 6))
            name_entry.insert(0, layer.name)
            name_entry.bind("<KeyRelease>", lambda _e, l=layer, ent=name_entry: setattr(l, "name", ent.get()))

            role_menu = ctk.CTkOptionMenu(
                row1,
                values=LAYER_ROLES,
                width=126,
                height=30,
                corner_radius=10,
                fg_color=theme.BG_INPUT,
                button_color=theme.BTN_NEUTRAL,
                button_hover_color=theme.BTN_NEUTRAL_HOVER,
                dropdown_fg_color=theme.BG_CARD,
                dropdown_hover_color=theme.BG_CARD_HOVER,
                text_color=theme.TEXT_PRIMARY,
                font=(theme.FONT_FAMILY, 11),
                command=lambda val, l=layer: self._on_role_change(l, val),
            )
            role_menu.set(layer.role)
            role_menu.pack(side="left", padx=(0, 6))

            pos_menu = ctk.CTkOptionMenu(
                row1,
                values=LAYER_POSITIONS,
                width=152,
                height=30,
                corner_radius=10,
                fg_color=theme.BG_INPUT,
                button_color=theme.BTN_NEUTRAL,
                button_hover_color=theme.BTN_NEUTRAL_HOVER,
                dropdown_fg_color=theme.BG_CARD,
                dropdown_hover_color=theme.BG_CARD_HOVER,
                text_color=theme.TEXT_PRIMARY,
                font=(theme.FONT_FAMILY, 11),
                command=lambda val, l=layer: self._on_pos_change(l, val),
            )
            pos_menu.set(layer.position)
            pos_menu.pack(side="left", padx=(0, 6))

            ctk.CTkButton(
                row1,
                text="✕",
                width=28,
                height=28,
                fg_color=theme.BTN_NEUTRAL,
                hover_color=theme.BTN_DANGER_HOVER,
                command=lambda i=idx: self._delete_layer(i),
            ).pack(side="right", padx=(2, 0))

            ctk.CTkButton(
                row1,
                text="▼",
                width=28,
                height=28,
                fg_color=theme.BTN_NEUTRAL,
                hover_color=theme.BG_CARD_HOVER,
                state="normal" if idx < n - 1 else "disabled",
                command=lambda i=idx: self._move_layer(i, 1),
            ).pack(side="right", padx=(2, 0))

            ctk.CTkButton(
                row1,
                text="▲",
                width=28,
                height=28,
                fg_color=theme.BTN_NEUTRAL,
                hover_color=theme.BG_CARD_HOVER,
                state="normal" if idx > 0 else "disabled",
                command=lambda i=idx: self._move_layer(i, -1),
            ).pack(side="right")

            # Row 2: Role-specific details
            row2 = ctk.CTkFrame(card, fg_color="transparent")
            row2.pack(fill="x", padx=10, pady=(0, 10))

            if layer.role == "Text Slot":
                self._build_text_slot_controls(row2, layer)
            else:
                drop_targets = self._build_image_layer_controls(row2, layer, expected_size)
                self._register_card_png_drop(card, [card, row1, row2, order_lbl, *drop_targets], layer)

    def _register_card_png_drop(
        self,
        card: ctk.CTkFrame,
        widgets: List[ctk.CTkBaseClass],
        layer: LayerConfig,
    ) -> None:
        def on_enter(_event) -> None:
            if card.winfo_exists():
                card.configure(border_color=theme.ACCENT_PRIMARY, border_width=2)

        def on_leave(_event) -> None:
            if card.winfo_exists():
                card.configure(border_color=theme.BORDER_CARD, border_width=1)

        def on_drop(event) -> None:
            on_leave(event)
            raw = getattr(event, "data", "") or ""
            try:
                paths = list(self.tk.splitlist(raw))
            except Exception:
                paths = [p.strip("{}") for p in raw.split() if p.strip("{}")]
            for p_str in paths:
                p = Path(p_str)
                if p.is_file() and p.suffix.lower() in SUPPORTED_LAYER_EXTS:
                    self._assign_layer_image(layer, str(p))
                    return

        for w in widgets:
            try:
                w.drop_target_register(DND_FILES)
                w.dnd_bind("<<DropEnter>>", on_enter)
                w.dnd_bind("<<DropLeave>>", on_leave)
                w.dnd_bind("<<Drop>>", on_drop)
            except Exception:
                pass

    def _on_role_change(self, layer: LayerConfig, new_role: str) -> None:
        layer.role = new_role
        if new_role in ("Background", "Product Mask"):
            layer.position = "Di Belakang Produk"
        elif new_role == "Watermark":
            layer.position = "Di Depan Produk"
        self._rebuild_layer_cards()
        self._update_mini_preview()

    def _on_pos_change(self, layer: LayerConfig, new_pos: str) -> None:
        layer.position = new_pos
        self._update_mini_preview()

    def _build_image_layer_controls(
        self,
        parent: ctk.CTkFrame,
        layer: LayerConfig,
        expected_size: Tuple[int, int],
    ) -> List[ctk.CTkBaseClass]:
        created: List[ctk.CTkBaseClass] = []
        btn = ctk.CTkButton(
            parent,
            text="Upload PNG",
            width=108,
            height=30,
            corner_radius=theme.CORNER_BTN_TONAL,
            fg_color=theme.BTN_TONAL_BG,
            hover_color=theme.BTN_TONAL_HOVER,
            text_color=theme.BTN_TONAL_FG,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=lambda l=layer: self._upload_png(l),
        )
        btn.pack(side="left")
        created.append(btn)

        resolved = self.template_manager.resolve_layer_file(self.working, layer)
        if resolved and resolved.exists():
            matches, actual_size = self.template_manager.check_image_size(resolved, expected_size)
            info_lbl = ctk.CTkLabel(
                parent,
                text=f"File: {resolved.name} ({actual_size[0]}×{actual_size[1]})",
                font=(theme.FONT_FAMILY, 11),
                text_color=theme.TEXT_PRIMARY,
            )
            info_lbl.pack(side="left", padx=(10, 8))
            created.append(info_lbl)

            if layer.role == "Watermark":
                wm_lbl = ctk.CTkLabel(
                    parent,
                    text=f"Anchor: Center • Skala: {int(round(layer.scale * 100))}% • Opacity: {int(round(layer.opacity * 100))}%",
                    font=(theme.FONT_FAMILY, 10),
                    text_color=theme.STATUS_BUSY_FG,
                    fg_color=theme.STATUS_BUSY_BG,
                    corner_radius=6,
                    padx=8,
                    pady=2,
                )
                wm_lbl.pack(side="left")
                created.append(wm_lbl)
            elif not matches:
                warn_lbl = ctk.CTkLabel(
                    parent,
                    text=f"⚠ Ukuran tidak sesuai kanvas ({expected_size[0]}×{expected_size[1]})",
                    font=(theme.FONT_FAMILY, 11, "bold"),
                    text_color=theme.WARNING_FG,
                    fg_color=theme.WARNING_BG,
                    corner_radius=6,
                    padx=8,
                    pady=2,
                )
                warn_lbl.pack(side="left")
                created.append(warn_lbl)
        else:
            empty_lbl = ctk.CTkLabel(
                parent,
                text="Belum ada PNG — klik 'Upload PNG' atau drag file ke card ini",
                font=(theme.FONT_FAMILY, 11),
                text_color=theme.TEXT_MUTED,
            )
            empty_lbl.pack(side="left", padx=(10, 0))
            created.append(empty_lbl)

        return created

    def _build_text_slot_controls(self, parent: ctk.CTkFrame, layer: LayerConfig) -> None:
        r1 = ctk.CTkFrame(parent, fg_color="transparent")
        r1.pack(fill="x", pady=(0, 6))

        cur_rot = layer.rotation if layer.rotation in (0, 90, 180, 270) else (90 if layer.text_style == "Vertikal" else 0)
        layer.rotation = cur_rot

        rot_opt = ctk.CTkOptionMenu(
            r1,
            values=["0°", "90°", "180°", "270°"],
            width=74,
            height=28,
            corner_radius=10,
            fg_color=theme.BG_INPUT,
            button_color=theme.BTN_NEUTRAL,
            dropdown_fg_color=theme.BG_CARD,
            dropdown_hover_color=theme.BG_CARD_HOVER,
            font=(theme.FONT_FAMILY, 11),
            command=lambda v, l=layer: (
                setattr(l, "rotation", int(v.rstrip("°"))),
                self._update_mini_preview(),
            ),
        )
        rot_opt.set(f"{cur_rot}°")

        def on_style_change(new_style: str) -> None:
            layer.text_style = new_style
            default_rot = 90 if new_style == "Vertikal" else 0
            layer.rotation = default_rot
            rot_opt.set(f"{default_rot}°")
            self._update_mini_preview()

        def flip_direction() -> None:
            if layer.text_style == "Vertikal":
                new_rot = 270 if layer.rotation == 90 else 90
            else:
                new_rot = 180 if layer.rotation == 0 else 0
            layer.rotation = new_rot
            rot_opt.set(f"{new_rot}°")
            self._update_mini_preview()

        ctk.CTkLabel(r1, text="Gaya:", font=(theme.FONT_FAMILY, 11), text_color=theme.TEXT_SECONDARY).pack(side="left")
        style_opt = ctk.CTkOptionMenu(
            r1,
            values=TEXT_STYLES,
            width=120,
            height=28,
            corner_radius=10,
            fg_color=theme.BG_INPUT,
            button_color=theme.BTN_NEUTRAL,
            dropdown_fg_color=theme.BG_CARD,
            dropdown_hover_color=theme.BG_CARD_HOVER,
            font=(theme.FONT_FAMILY, 11),
            command=on_style_change,
        )
        style_opt.set(layer.text_style)
        style_opt.pack(side="left", padx=(4, 10))

        ctk.CTkLabel(r1, text="Rotasi:", font=(theme.FONT_FAMILY, 11), text_color=theme.TEXT_SECONDARY).pack(side="left")
        rot_opt.pack(side="left", padx=(4, 6))

        ctk.CTkButton(
            r1,
            text="⇄ Flip Arah",
            width=86,
            height=28,
            corner_radius=14,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=flip_direction,
        ).pack(side="left", padx=(0, 10))

        r1b = ctk.CTkFrame(parent, fg_color="transparent")
        r1b.pack(fill="x", pady=(0, 6))

        ctk.CTkLabel(r1b, text="Sumber:", font=(theme.FONT_FAMILY, 11), text_color=theme.TEXT_SECONDARY).pack(side="left")
        src_opt = ctk.CTkOptionMenu(
            r1b,
            values=TEXT_SOURCES,
            width=156,
            height=28,
            corner_radius=10,
            fg_color=theme.BG_INPUT,
            button_color=theme.BTN_NEUTRAL,
            dropdown_fg_color=theme.BG_CARD,
            dropdown_hover_color=theme.BG_CARD_HOVER,
            font=(theme.FONT_FAMILY, 11),
            command=lambda v, l=layer: (setattr(l, "text_source", v), self._rebuild_layer_cards()),
        )
        src_opt.set(layer.text_source)
        src_opt.pack(side="left", padx=(4, 12))

        auto_c_var = ctk.BooleanVar(value=layer.auto_contrast)
        ctk.CTkCheckBox(
            r1b,
            text="Auto-Contrast",
            variable=auto_c_var,
            font=(theme.FONT_FAMILY, 11),
            fg_color=theme.ACCENT_PRIMARY,
            hover_color=theme.BORDER_FOCUS,
            checkmark_color=theme.ACCENT_PRIMARY_TEXT,
            border_color=theme.BORDER_SUBTLE,
            checkbox_width=16,
            checkbox_height=16,
            command=lambda l=layer, v=auto_c_var: (setattr(l, "auto_contrast", v.get()), self._update_mini_preview()),
        ).pack(side="left", padx=(0, 10))

        bold_var = ctk.BooleanVar(value=layer.bold)
        ctk.CTkCheckBox(
            r1b,
            text="Bold",
            variable=bold_var,
            font=(theme.FONT_FAMILY, 11),
            fg_color=theme.ACCENT_PRIMARY,
            hover_color=theme.BORDER_FOCUS,
            checkmark_color=theme.ACCENT_PRIMARY_TEXT,
            border_color=theme.BORDER_SUBTLE,
            checkbox_width=16,
            checkbox_height=16,
            command=lambda l=layer, v=bold_var: (setattr(l, "bold", v.get()), self._update_mini_preview()),
        ).pack(side="left")

        r2 = ctk.CTkFrame(parent, fg_color="transparent")
        r2.pack(fill="x", pady=(0, 6))

        def add_num(label: str, attr: str, width: int = 54) -> ctk.CTkEntry:
            ctk.CTkLabel(r2, text=label, font=(theme.FONT_FAMILY, 10), text_color=theme.TEXT_SECONDARY).pack(side="left")
            ent = ctk.CTkEntry(
                r2,
                width=width,
                height=26,
                corner_radius=8,
                fg_color=theme.BG_INPUT,
                border_color=theme.BORDER_SUBTLE,
                font=(theme.FONT_FAMILY, 11),
            )
            ent.pack(side="left", padx=(3, 6))
            ent.insert(0, str(getattr(layer, attr)))

            def _sync(_e=None) -> None:
                try:
                    setattr(layer, attr, int(ent.get().strip()))
                except ValueError:
                    pass

            ent.bind("<KeyRelease>", _sync)
            ent.bind("<Return>", lambda _e: (_sync(), self._update_mini_preview()))
            ent.bind("<FocusOut>", lambda _e: (_sync(), self._update_mini_preview()))
            return ent

        x_ent = add_num("X:", "x", width=52)
        y_ent = add_num("Y:", "y", width=52)
        self._xy_entries[layer.id] = (x_ent, y_ent)

        add_num("Lebar:", "max_width", width=52)
        add_num("Tinggi:", "max_height", width=52)

        # Size: [ - ] [ 44 ] [ + ]
        ctk.CTkLabel(r2, text="Size:", font=(theme.FONT_FAMILY, 10), text_color=theme.TEXT_SECONDARY).pack(side="left")

        size_ent = ctk.CTkEntry(
            r2,
            width=44,
            height=26,
            corner_radius=8,
            fg_color=theme.BG_INPUT,
            border_color=theme.BORDER_SUBTLE,
            font=(theme.FONT_FAMILY, 11),
        )

        def adjust_size(delta: int) -> None:
            new_sz = max(8, min(300, int(layer.font_size) + delta))
            layer.font_size = new_sz
            size_ent.delete(0, "end")
            size_ent.insert(0, str(new_sz))
            self._update_mini_preview()

        ctk.CTkButton(
            r2,
            text="−",
            width=24,
            height=26,
            corner_radius=5,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            font=(theme.FONT_FAMILY, 12, "bold"),
            command=lambda: adjust_size(-2),
        ).pack(side="left", padx=(3, 2))

        size_ent.pack(side="left", padx=2)
        size_ent.insert(0, str(layer.font_size))

        def _sync_size(_e=None) -> None:
            try:
                val = max(8, min(300, int(size_ent.get().strip())))
                layer.font_size = val
            except ValueError:
                pass

        size_ent.bind("<KeyRelease>", _sync_size)
        size_ent.bind("<Return>", lambda _e: (_sync_size(), self._update_mini_preview()))
        size_ent.bind("<FocusOut>", lambda _e: (_sync_size(), self._update_mini_preview()))

        ctk.CTkButton(
            r2,
            text="+",
            width=24,
            height=26,
            corner_radius=5,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            font=(theme.FONT_FAMILY, 12, "bold"),
            command=lambda: adjust_size(2),
        ).pack(side="left", padx=(2, 8))

        align_opt = ctk.CTkOptionMenu(
            r2,
            values=["left", "center", "right"],
            width=76,
            height=26,
            corner_radius=8,
            fg_color=theme.BG_INPUT,
            button_color=theme.BTN_NEUTRAL,
            dropdown_fg_color=theme.BG_CARD,
            dropdown_hover_color=theme.BG_CARD_HOVER,
            font=(theme.FONT_FAMILY, 11),
            command=lambda v, l=layer: (setattr(l, "align", v), self._update_mini_preview()),
        )
        align_opt.set(layer.align)
        align_opt.pack(side="left")

        r3 = ctk.CTkFrame(parent, fg_color="transparent")
        r3.pack(fill="x")

        ctk.CTkLabel(r3, text="Default Teks:", font=(theme.FONT_FAMILY, 10), text_color=theme.TEXT_SECONDARY).pack(side="left")
        def_ent = ctk.CTkEntry(
            r3,
            height=28,
            corner_radius=8,
            fg_color=theme.BG_INPUT,
            border_color=theme.BORDER_SUBTLE,
            font=(theme.FONT_FAMILY, 11),
            placeholder_text="Teks default / contoh preview",
        )
        def_ent.pack(side="left", fill="x", expand=True, padx=(4, 8))
        if layer.default_text:
            def_ent.insert(0, layer.default_text)
        def_ent.bind("<KeyRelease>", lambda _e, l=layer, ent=def_ent: setattr(l, "default_text", ent.get()))
        def_ent.bind("<Return>", lambda _e: self._update_mini_preview())
        def_ent.bind("<FocusOut>", lambda _e: self._update_mini_preview())

        if layer.text_source == "AI Custom Prompt":
            r4 = ctk.CTkFrame(parent, fg_color="transparent")
            r4.pack(fill="x", pady=(6, 0))
            ctk.CTkLabel(r4, text="AI Prompt:", font=(theme.FONT_FAMILY, 10), text_color=theme.STATUS_BUSY_FG).pack(side="left")
            p_ent = ctk.CTkEntry(
                r4,
                height=26,
                fg_color=theme.BG_PANEL,
                border_color=theme.BORDER_SUBTLE,
                placeholder_text="Mis: Tulis 3 kata keunggulan produk",
            )
            p_ent.pack(side="left", fill="x", expand=True, padx=(4, 0))
            if layer.ai_prompt:
                p_ent.insert(0, layer.ai_prompt)
            p_ent.bind("<KeyRelease>", lambda _e, l=layer, ent=p_ent: setattr(l, "ai_prompt", ent.get()))

    # ------------------------------------------------------------------
    # Responsive 1:1 Preview & Interactive Text Slot Dragging
    # ------------------------------------------------------------------
    def _on_preview_canvas_resize(self, _event=None) -> None:
        if self._canvas_resize_after_id is not None:
            try:
                self.after_cancel(self._canvas_resize_after_id)
            except Exception:
                pass
        self._canvas_resize_after_id = self.after(30, self._draw_preview_to_canvas)

    def _update_mini_preview(self) -> None:
        cw, ch = self._get_canvas_size()
        self.working.canvas_width = cw
        self.working.canvas_height = ch

        text_vals = {
            l.id: (l.default_text or f"[{l.name}]")
            for l in self.working.layers
            if l.role == "Text Slot"
        }
        slot_boxes: Dict[str, Tuple[int, int, int, int]] = {}
        wm_box: List[int] = []
        rendered = self.composer.compose(
            template=self.working,
            products=[],
            recolor_hex="#3B82F6",
            text_values=text_vals,
            watermark_enabled=True,
            out_slot_boxes=slot_boxes,
            out_watermark_box=wm_box,
        )

        # Draw Product Mask indicator box on mini preview
        mask_box = self.composer._compute_product_mask_box(self.working, (cw, ch))
        overlay = ImageDraw.Draw(rendered)
        overlay.rectangle(mask_box, outline=(16, 185, 129, 220), width=4)
        if len(wm_box) == 4:
            overlay.rectangle(tuple(wm_box), outline=(168, 85, 247, 210), width=3)

        self._slot_boxes = slot_boxes
        self._last_rendered_preview = rendered
        self._draw_preview_to_canvas()

    def _draw_preview_to_canvas(self) -> None:
        self._canvas_resize_after_id = None
        if self._last_rendered_preview is None:
            return

        c_w = self.preview_canvas.winfo_width()
        c_h = self.preview_canvas.winfo_height()
        if c_w < 40 or c_h < 40:
            c_w, c_h = 340, 340

        cw, ch = self._last_rendered_preview.size
        pad = 12
        avail_w = max(80.0, float(c_w - pad * 2))
        avail_h = max(80.0, float(c_h - pad * 2))
        scale = min(avail_w / float(cw), avail_h / float(ch))

        disp_w = max(60, int(round(cw * scale)))
        disp_h = max(60, int(round(ch * scale)))
        ox = (c_w - disp_w) / 2.0
        oy = (c_h - disp_h) / 2.0
        self._preview_geom = (ox, oy, disp_w, disp_h, scale, cw, ch)

        thumb = self._last_rendered_preview.resize((disp_w, disp_h), Image.Resampling.LANCZOS)
        self._preview_photo = ImageTk.PhotoImage(thumb)

        self.preview_canvas.delete("all")
        self.preview_canvas.create_image(ox, oy, anchor="nw", image=self._preview_photo)
        self.preview_canvas.create_rectangle(
            ox, oy, ox + disp_w, oy + disp_h, outline=theme.BORDER_SUBTLE, width=1
        )
        self._draw_slot_overlays()

    def _draw_slot_overlays(self) -> None:
        self.preview_canvas.delete("overlay")
        ox, oy, disp_w, disp_h, scale, cw, ch = self._preview_geom

        for layer in self.working.layers:
            if layer.role != "Text Slot" or not layer.visible:
                continue
            box = self._slot_boxes.get(layer.id)
            if box:
                bx1, by1, bx2, by2 = box
            else:
                bx1 = layer.x - 100
                by1 = layer.y - 24
                bx2 = layer.x + 100
                by2 = layer.y + 24

            sx1 = ox + bx1 * scale
            sy1 = oy + by1 * scale
            sx2 = ox + bx2 * scale
            sy2 = oy + by2 * scale
            is_active = layer.id == self._selected_slot_id
            outline = theme.BTN_PRIMARY if is_active else "#60A5FA"
            self.preview_canvas.create_rectangle(
                sx1,
                sy1,
                sx2,
                sy2,
                outline=outline,
                width=2 if is_active else 1,
                dash=(4, 3),
                tags="overlay",
            )
            px = ox + layer.x * scale
            py = oy + layer.y * scale
            self.preview_canvas.create_oval(
                px - 3, py - 3, px + 3, py + 3,
                fill=outline,
                outline="",
                tags="overlay",
            )

        # Crosshair snap guides while dragging
        if self._dragging_layer is not None:
            px = ox + self._dragging_layer.x * scale
            py = oy + self._dragging_layer.y * scale
            snap_x, snap_y = self._drag_snap
            vx_col = theme.BTN_SAVE if snap_x else theme.BTN_PRIMARY
            hy_col = theme.BTN_SAVE if snap_y else theme.BTN_PRIMARY
            self.preview_canvas.create_line(
                px, oy, px, oy + disp_h, fill=vx_col, width=1, dash=(3, 3), tags="overlay"
            )
            self.preview_canvas.create_line(
                ox, py, ox + disp_w, py, fill=hy_col, width=1, dash=(3, 3), tags="overlay"
            )

    def _hit_test_text_slot(self, mx: float, my: float) -> Optional[LayerConfig]:
        ox, oy, _dw, _dh, scale, _cw, _ch = self._preview_geom
        if scale <= 0:
            return None
        cx = (mx - ox) / scale
        cy = (my - oy) / scale
        pad_c = 14.0 / scale

        # Check top-most text slots first (reversed list order)
        for layer in reversed(self.working.layers):
            if layer.role != "Text Slot" or not layer.visible:
                continue
            box = self._slot_boxes.get(layer.id)
            if box:
                bx1, by1, bx2, by2 = box
                if (bx1 - pad_c) <= cx <= (bx2 + pad_c) and (by1 - pad_c) <= cy <= (by2 + pad_c):
                    return layer
            if abs(cx - layer.x) <= max(45.0, pad_c * 2) and abs(cy - layer.y) <= max(25.0, pad_c * 2):
                return layer
        return None

    def _on_canvas_mouse_move(self, event) -> None:
        if self._dragging_layer is not None:
            return
        hit = self._hit_test_text_slot(event.x, event.y)
        self.preview_canvas.configure(cursor="fleur" if hit is not None else "arrow")

    def _on_canvas_mouse_down(self, event) -> None:
        hit = self._hit_test_text_slot(event.x, event.y)
        if hit is None:
            self._selected_slot_id = None
            self._draw_slot_overlays()
            return

        ox, oy, _dw, _dh, scale, _cw, _ch = self._preview_geom
        cx = (event.x - ox) / scale
        cy = (event.y - oy) / scale
        self._dragging_layer = hit
        self._selected_slot_id = hit.id
        self._drag_offset = (hit.x - cx, hit.y - cy)
        self._drag_snap = (False, False)
        self.preview_canvas.configure(cursor="fleur")
        self._draw_slot_overlays()

    def _on_canvas_mouse_drag(self, event) -> None:
        if self._dragging_layer is None:
            return
        ox, oy, _dw, _dh, scale, cw, ch = self._preview_geom
        if scale <= 0:
            return

        cx = (event.x - ox) / scale
        cy = (event.y - oy) / scale
        raw_x = cx + self._drag_offset[0]
        raw_y = cy + self._drag_offset[1]

        new_x = max(0.0, min(float(cw), raw_x))
        new_y = max(0.0, min(float(ch), raw_y))

        # Light snap to horizontal / vertical canvas center
        snap_x = abs(new_x - cw / 2.0) <= self.SNAP_THRESHOLD_PX
        snap_y = abs(new_y - ch / 2.0) <= self.SNAP_THRESHOLD_PX
        if snap_x:
            new_x = cw / 2.0
        if snap_y:
            new_y = ch / 2.0

        self._drag_snap = (snap_x, snap_y)
        self._dragging_layer.x = int(round(new_x))
        self._dragging_layer.y = int(round(new_y))

        # Real-time update of X and Y entry widgets on that layer's card
        xy = self._xy_entries.get(self._dragging_layer.id)
        if xy is not None:
            x_ent, y_ent = xy
            x_ent.delete(0, "end")
            x_ent.insert(0, str(self._dragging_layer.x))
            y_ent.delete(0, "end")
            y_ent.insert(0, str(self._dragging_layer.y))

        self._draw_slot_overlays()
        if self._drag_render_after_id is None:
            self._drag_render_after_id = self.after(55, self._throttled_drag_render)

    def _throttled_drag_render(self) -> None:
        self._drag_render_after_id = None
        if self.winfo_exists():
            self._update_mini_preview()

    def _on_canvas_mouse_up(self, _event) -> None:
        if self._dragging_layer is None:
            return
        if self._drag_render_after_id is not None:
            try:
                self.after_cancel(self._drag_render_after_id)
            except Exception:
                pass
            self._drag_render_after_id = None
        self._dragging_layer = None
        self._drag_snap = (False, False)
        self.preview_canvas.configure(cursor="arrow")
        self._update_mini_preview()

    def _save_and_close(self) -> None:
        name = self.name_entry.get().strip()
        if not name:
            messagebox.showwarning("Nama Kosong", "Masukkan nama template terlebih dahulu.", parent=self)
            return

        cw, ch = self._get_canvas_size()
        self.working.name = name
        self.working.canvas_width = cw
        self.working.canvas_height = ch

        saved = self.template_manager.save_template(
            self.working,
            old_folder_name=self.old_folder_name,
        )
        if self.on_saved:
            self.on_saved(saved)
        self.destroy()
