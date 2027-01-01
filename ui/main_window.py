"""Main application window for Auto Katalog Studio."""

from __future__ import annotations

import base64
from datetime import datetime
import io
import queue
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Dict, List, Optional, Tuple

import customtkinter as ctk
from PIL import Image, ImageDraw
from tkinterdnd2 import DND_FILES, DND_TEXT, TkinterDnD

from core.ai_assistant import AIAssistant
from core.bg_remover import BackgroundRemover
from core.color_extractor import (
    extract_dominant_colors,
    pick_harmonious_gradient_colors,
    rgb_to_hex,
)
from core.config_manager import ConfigManager
from core.image_composer import ImageComposer, build_unique_output_path
from core.platform_utils import (
    IS_MACOS,
    bind_save_and_paste_shortcuts,
    copy_image_to_clipboard,
    get_clipboard_image_or_files,
    open_folder,
    shortcut_modifier_label,
)
from core.starter_templates import ensure_starter_templates
from core.template_manager import TemplateConfig, TemplateManager
from ui import theme
from ui.api_key_dialog import ApiKeyDialog
from ui.inspector_panel import InspectorPanel
from ui.template_editor import TemplateEditorDialog
from ui.thumbnail_strip import ProductItem, ThumbnailStrip, parse_dnd_payload

SUPPORTED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


class AutoKatalogApp(ctk.CTk, TkinterDnD.DnDWrapper):
    """Minimalist desktop studio GUI (Google Studio / Figma / Lightroom Dark aesthetic)."""

    def __init__(self, base_dir: Path) -> None:
        theme.register_ui_fonts()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("dark-blue")
        super().__init__()
        self.TkdndVersion = TkinterDnD._require(self)

        self.base_dir = Path(base_dir)
        self.templates_dir = self.base_dir / "templates"
        self.output_dir = self.base_dir / "output"
        self.assets_dir = self.base_dir / "assets"
        self.templates_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.assets_dir.mkdir(parents=True, exist_ok=True)

        # Core services
        self.config_mgr = ConfigManager(self.base_dir)
        self.template_mgr = TemplateManager(self.templates_dir)
        ensure_starter_templates(self.template_mgr)
        self.bg_remover = BackgroundRemover(engine=self.config_mgr.get("bg_engine"))
        self.composer = ImageComposer(self.template_mgr)
        self.ai_assistant = AIAssistant()

        # App state
        self.templates: List[TemplateConfig] = []
        self.current_template: Optional[TemplateConfig] = None
        self.product_items: List[ProductItem] = []
        self._processed_products: List[Image.Image] = []
        self._active_recolor_hex: str = "#3B82F6"
        self._manual_color_locked: bool = False
        self._last_rendered_image: Optional[Image.Image] = None
        self._preview_ctk_image: Optional[ctk.CTkImage] = None
        self._render_seq: int = 0
        self._debounce_after_id: Optional[str] = None
        self._resize_after_id: Optional[str] = None
        self._toast_after_id: Optional[str] = None
        self._notice_after_id: Optional[str] = None
        self._is_busy: bool = False
        self._render_dirty: bool = True
        self._last_container_size: tuple[int, int] = (0, 0)
        self._ui_queue: queue.Queue = queue.Queue()

        # Direct drag state: Watermark, Text Slots, Product Photos & Eyedropper
        self._watermark_x: Optional[int] = None
        self._watermark_y: Optional[int] = None
        self._watermark_box: Optional[List[int]] = None
        self._watermark_anchor: Optional[Tuple[int, int]] = None
        self._slot_boxes: Dict[str, Tuple[int, int, int, int]] = {}
        self._product_offsets: Dict[str, Tuple[float, float]] = {}  # item_id -> (dx, dy) in canvas px
        self._product_boxes: Dict[int, Tuple[int, int, int, int]] = {}  # draw-ordered idx -> canvas bbox
        self._product_base_centers: Dict[int, Tuple[float, float]] = {}
        self._mask_box: Tuple[int, int, int, int] = (86, 130, 994, 950)
        self._preview_overlay_boxes: Dict[str, Tuple[float, float, float, float]] = {}
        self._preview_product_boxes: Dict[int, Tuple[float, float, float, float]] = {}
        self._preview_disp_size: Tuple[int, int] = (500, 500)
        self._text_slot_positions: Dict[str, Tuple[int, int]] = {}
        self._drag_target: Optional[Tuple[str, str]] = None  # ("watermark"|"text_slot"|"product", id)
        self._drag_offset: Tuple[float, float] = (0.0, 0.0)
        self._product_drag_start_mouse: Tuple[float, float] = (0.0, 0.0)
        self._product_drag_start_offset: Tuple[float, float] = (0.0, 0.0)
        self._drag_snap: Tuple[bool, bool] = (False, False)
        self._drag_after_id: Optional[str] = None
        self._eyedropper_active: bool = False

        # Window setup
        self.title("Auto Katalog Studio")
        self.geometry("1380x860")
        self.minsize(1120, 700)
        self.configure(fg_color=theme.BG_WINDOW)

        self._build_header()
        self._build_workspace()
        self._restore_config()
        self._reload_templates(select_folder=self.config_mgr.get("last_template", ""))
        self._refresh_header_status_chip()
        self._refresh_floating_mode_pill()
        self._bind_shortcuts()

        # Initial empty template preview & thread-safe UI queue polling
        self.after(40, self._poll_ui_queue)
        self.after(120, lambda: self._schedule_render(extract_colors=False, delay_ms=10))

    def _poll_ui_queue(self) -> None:
        if not self.winfo_exists():
            return
        try:
            while True:
                callback = self._ui_queue.get_nowait()
                callback()
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.after(40, self._poll_ui_queue)

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_header(self) -> None:
        self.header = ctk.CTkFrame(
            self,
            fg_color=theme.BG_PANEL,
            border_width=0,
            corner_radius=0,
            height=52,
        )
        self.header.pack(side="top", fill="x")
        self.header.pack_propagate(False)
        self.header.grid_propagate(False)
        self.header.grid_columnconfigure(0, weight=1, uniform="hdr_side")
        self.header.grid_columnconfigure(1, weight=0)
        self.header.grid_columnconfigure(2, weight=1, uniform="hdr_side")
        self.header.grid_rowconfigure(0, weight=1)

        # 1px bottom hairline divider
        ctk.CTkFrame(self, fg_color=theme.BORDER_DIVIDER, height=1, corner_radius=0).pack(
            side="top", fill="x"
        )

        # Zone 1 (Left): Minimalist Brand Mark + Title
        brand_frame = ctk.CTkFrame(self.header, fg_color="transparent")
        brand_frame.grid(row=0, column=0, sticky="w", padx=(16, 12))

        mark_badge = ctk.CTkFrame(
            brand_frame,
            fg_color=theme.BG_CARD,
            border_color=theme.BORDER_CARD,
            border_width=1,
            corner_radius=7,
            width=26,
            height=26,
        )
        mark_badge.pack(side="left", padx=(0, 9))
        mark_badge.pack_propagate(False)

        ctk.CTkLabel(
            mark_badge,
            text="◆",
            font=(theme.FONT_FAMILY, 13, "bold"),
            text_color=theme.ACCENT_PRIMARY,
        ).place(relx=0.5, rely=0.5, anchor="center")

        ctk.CTkLabel(
            brand_frame,
            text="Auto Katalog Studio",
            font=(theme.FONT_FAMILY, 14, "bold"),
            text_color=theme.TEXT_PRIMARY,
        ).pack(side="left")

        # Zone 2 (Center): Clean Template Dropdown + Subtle/Ghost Actions
        tpl_frame = ctk.CTkFrame(self.header, fg_color="transparent")
        tpl_frame.grid(row=0, column=1)

        self.template_menu = ctk.CTkOptionMenu(
            tpl_frame,
            values=["Memuat..."],
            width=212,
            height=32,
            corner_radius=8,
            fg_color=theme.BG_CARD,
            button_color=theme.BTN_NEUTRAL,
            button_hover_color=theme.BTN_NEUTRAL_HOVER,
            dropdown_fg_color=theme.BG_CARD,
            dropdown_hover_color=theme.BG_CARD_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=(theme.FONT_FAMILY, 12, "bold"),
            command=self._on_template_selected,
        )
        self.template_menu.pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            tpl_frame,
            text="+ Baru",
            width=68,
            height=32,
            corner_radius=8,
            fg_color=theme.BTN_GHOST_BG,
            hover_color=theme.BTN_GHOST_HOVER,
            border_color=theme.BORDER_SUBTLE,
            border_width=1,
            text_color=theme.TEXT_PRIMARY,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=self._open_new_template,
        ).pack(side="left", padx=(0, 5))

        ctk.CTkButton(
            tpl_frame,
            text="Edit",
            width=56,
            height=32,
            corner_radius=8,
            fg_color="transparent",
            hover_color=theme.BTN_GHOST_HOVER,
            border_color=theme.BORDER_DIVIDER,
            border_width=1,
            text_color=theme.TEXT_SECONDARY,
            font=(theme.FONT_FAMILY, 11),
            command=self._open_edit_template,
        ).pack(side="left", padx=(0, 5))

        ctk.CTkButton(
            tpl_frame,
            text="Duplikat",
            width=72,
            height=32,
            corner_radius=8,
            fg_color="transparent",
            hover_color=theme.BTN_GHOST_HOVER,
            border_color=theme.BORDER_DIVIDER,
            border_width=1,
            text_color=theme.TEXT_SECONDARY,
            font=(theme.FONT_FAMILY, 11),
            command=self._open_duplicate_template,
        ).pack(side="left")

        # Zone 3 (Right): Minimalist API Key Button + Single Unified Status Dot Chip
        right_frame = ctk.CTkFrame(self.header, fg_color="transparent")
        right_frame.grid(row=0, column=2, sticky="e", padx=(12, 16))

        self.status_chip = ctk.CTkFrame(
            right_frame,
            fg_color=theme.STATUS_CHIP_BG,
            border_color=theme.BORDER_CARD,
            border_width=1,
            corner_radius=15,
            height=30,
        )
        self.status_chip.pack(side="right")

        self.status_dot = ctk.CTkLabel(
            self.status_chip,
            text="●",
            font=(theme.FONT_FAMILY, 10),
            text_color=theme.DOT_READY,
        )
        self.status_dot.pack(side="left", padx=(10, 5), pady=3)

        self.status_text = ctk.CTkLabel(
            self.status_chip,
            text="Siap",
            font=(theme.FONT_FAMILY, 11, "bold"),
            text_color=theme.TEXT_SECONDARY,
        )
        self.status_text.pack(side="left", padx=(0, 11), pady=3)

        ctk.CTkButton(
            right_frame,
            text="API Key",
            width=74,
            height=30,
            corner_radius=8,
            fg_color="transparent",
            hover_color=theme.BTN_GHOST_HOVER,
            border_color=theme.BORDER_SUBTLE,
            border_width=1,
            text_color=theme.TEXT_SECONDARY,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=self._open_api_key_dialog,
        ).pack(side="right", padx=(0, 8))

    def _build_workspace(self) -> None:
        workspace = ctk.CTkFrame(self, fg_color=theme.BG_WINDOW, corner_radius=0)
        workspace.pack(fill="both", expand=True, padx=12, pady=10)

        # Right Inspector Panel
        self.inspector = InspectorPanel(
            workspace,
            on_setting_changed=lambda: self._schedule_render(extract_colors=False, delay_ms=40),
            on_remove_bg_toggled=self._on_remove_bg_toggled,
            on_color_changed=self._on_color_changed,
            on_eyedropper_toggled=self._on_eyedropper_toggled,
            on_auto_gradient=self._on_auto_gradient,
            on_ai_fill=self._run_ai_fill,
            on_reset_text_slot_pos=self._on_reset_text_slot_pos,
            on_pick_watermark=self._pick_watermark,
            on_watermark_style_changed=self._on_watermark_style_changed,
            on_watermark_style_committed=self._on_watermark_style_committed,
            on_reset_watermark_pos=self._on_reset_watermark_pos,
            on_save_jpg=self._save_jpg,
            on_copy_clipboard=self._copy_to_clipboard,
            on_open_output=self._open_output_folder,
            on_bg_engine_changed=self._on_bg_engine_changed,
            on_product_drag_lock_toggled=self._on_product_drag_lock_toggled,
            on_reset_product_positions=self._on_reset_product_positions,
        )
        self.inspector.pack(side="right", fill="y", padx=(12, 0))

        # Left column: Calm Canvas Stage + Compact Bottom Thumbnail Strip
        left_area = ctk.CTkFrame(workspace, fg_color="transparent")
        left_area.pack(side="left", fill="both", expand=True)

        # Bottom Thumbnail Strip
        self.thumb_strip = ThumbnailStrip(
            left_area,
            on_add_files=self._pick_product_files,
            on_paste=self._paste_from_clipboard,
            on_reset=self._reset_products,
            on_drop_files=self._add_product_files,
            on_drop_urls=self._add_product_urls,
            on_move_item=self._move_product_item,
            on_delete_item=self._delete_product_item,
        )
        self.thumb_strip.pack(side="bottom", fill="x", pady=(10, 0))

        # Center 1:1 Canvas Stage (#0F1011 calm background)
        self.canvas_container = ctk.CTkFrame(
            left_area,
            fg_color=theme.BG_STAGE,
            corner_radius=theme.CORNER_CARD,
        )
        self.canvas_container.pack(side="top", fill="both", expand=True)
        self.canvas_container.bind("<Configure>", self._on_canvas_container_resize)

        # Ultra-thin 1px #2E3134 frame around the 1:1 preview image
        self.preview_frame = ctk.CTkFrame(
            self.canvas_container,
            fg_color=theme.BG_PANEL,
            border_color=theme.BORDER_DIVIDER,
            border_width=1,
            corner_radius=2,
        )
        self.preview_frame.place(relx=0.5, rely=0.5, anchor="center")

        self.preview_label = ctk.CTkLabel(
            self.preview_frame,
            text="",
            font=(theme.FONT_FAMILY, 12),
            text_color=theme.TEXT_MUTED,
        )
        self.preview_label.pack(padx=1, pady=1)
        self.preview_label.bind("<Motion>", self._on_preview_mouse_move)
        self.preview_label.bind("<ButtonPress-1>", self._on_preview_mouse_down)
        self.preview_label.bind("<B1-Motion>", self._on_preview_mouse_drag)
        self.preview_label.bind("<ButtonRelease-1>", self._on_preview_mouse_up)

        # Drag & drop (files & browser URLs) supported directly on center preview stage
        for target in (self.canvas_container, self.preview_frame, self.preview_label):
            try:
                target.drop_target_register(DND_FILES, DND_TEXT)
                target.dnd_bind("<<Drop>>", self._handle_canvas_drop)
            except Exception:
                try:
                    target.drop_target_register(DND_FILES)
                    target.dnd_bind("<<Drop>>", self._handle_canvas_drop)
                except Exception:
                    pass

        # Elegant Floating Mode Pill (shown ONLY when Eyedropper or Geser Produk mode is active)
        self.mode_pill_frame = ctk.CTkFrame(
            self.canvas_container,
            fg_color=theme.BG_PANEL,
            border_color=theme.ACCENT_PRIMARY,
            border_width=1,
            corner_radius=theme.CORNER_PILL,
        )
        self.mode_pill_label = ctk.CTkLabel(
            self.mode_pill_frame,
            text="",
            font=(theme.FONT_FAMILY, 11, "bold"),
            text_color=theme.BTN_TONAL_FG,
        )
        self.mode_pill_label.pack(padx=14, pady=5)

        # Transient toast pill (bottom-center of stage, auto-hides cleanly)
        self.toast_label = ctk.CTkLabel(
            self.canvas_container,
            text="",
            font=(theme.FONT_FAMILY, 11, "bold"),
            fg_color=theme.BG_CARD,
            text_color=theme.TEXT_PRIMARY,
            corner_radius=theme.CORNER_PILL,
            padx=14,
            pady=6,
        )

        # Non-blocking warning notice bar
        self.notice_label = ctk.CTkLabel(
            self.canvas_container,
            text="",
            font=(theme.FONT_FAMILY, 11, "bold"),
            fg_color=theme.WARNING_BG,
            text_color=theme.WARNING_FG,
            corner_radius=8,
            padx=14,
            pady=6,
        )

        # Compact loading / progress overlay bar inside canvas area (only while processing)
        self.loading_overlay = ctk.CTkFrame(
            self.canvas_container,
            fg_color=theme.BG_PANEL,
            border_color=theme.BORDER_CARD,
            border_width=1,
            corner_radius=10,
            height=46,
            width=460,
        )
        self.loading_overlay.pack_propagate(False)

        self.loading_text = ctk.CTkLabel(
            self.loading_overlay,
            text="Memproses gambar...",
            font=(theme.FONT_FAMILY, 11, "bold"),
            text_color=theme.TEXT_PRIMARY,
        )
        self.loading_text.pack(anchor="w", padx=14, pady=(5, 2))

        self.progress_bar = ctk.CTkProgressBar(
            self.loading_overlay,
            mode="indeterminate",
            height=5,
            fg_color=theme.BG_CARD,
            progress_color=theme.ACCENT_PRIMARY,
        )
        self.progress_bar.pack(fill="x", padx=14, pady=(0, 7))

    def _bind_shortcuts(self) -> None:
        bind_save_and_paste_shortcuts(
            self,
            on_save=self._save_jpg,
            on_paste=self._on_ctrl_v,
        )
        self.bind_all("<Escape>", lambda _e: self._cancel_eyedropper())

    def _on_ctrl_v(self) -> None:
        focused = self.focus_get()
        if focused is not None:
            fname = str(focused).lower()
            if "entry" in fname or "text" in fname:
                return
        self._paste_from_clipboard()

    # ------------------------------------------------------------------
    # Config & Templates
    # ------------------------------------------------------------------
    def _restore_config(self) -> None:
        wm_path = self.config_mgr.get("watermark_path", "")
        wm_enabled = bool(self.config_mgr.get("watermark_enabled", False))
        wx = self.config_mgr.get("watermark_x", None)
        wy = self.config_mgr.get("watermark_y", None)
        wm_op = float(self.config_mgr.get("watermark_opacity", 1.0))
        wm_sc = float(self.config_mgr.get("watermark_scale", 1.0))
        self._watermark_x = int(wx) if wx is not None else None
        self._watermark_y = int(wy) if wy is not None else None
        self.inspector.watermark_enabled_var.set(wm_enabled)
        self.inspector.set_watermark_display(wm_path)
        self.inspector.set_watermark_sliders(wm_op, wm_sc)
        self.inspector.set_watermark_pos_display(self._watermark_x, self._watermark_y)

        remove_bg = bool(self.config_mgr.get("auto_remove_bg", True))
        self.inspector.remove_bg_var.set(remove_bg)

        bg_engine = self.bg_remover.set_engine(self.config_mgr.get("bg_engine"))
        self.inspector.set_bg_engine(bg_engine)

        drop_shadow = bool(self.config_mgr.get("drop_shadow", True))
        self.inspector.drop_shadow_var.set(drop_shadow)

        layout_mode = self.config_mgr.get("layout_mode", "Grup/Satuan")
        if layout_mode in ("Grup/Satuan", "Grid"):
            self.inspector.layout_seg.set(layout_mode)
        self.inspector.sync_grid_controls_visibility()

        scale_val = int(self.config_mgr.get("product_scale", 100))
        scale_val = max(80, min(120, scale_val))
        self.inspector.scale_slider.set(scale_val)
        self.inspector.scale_val_label.configure(text=f"{scale_val}%")

        text_color_mode = str(self.config_mgr.get("text_color_mode", "Auto") or "Auto")
        self.inspector.set_text_color_mode(text_color_mode)

        # Ensure default product drag lock is always True at startup
        self.inspector.set_product_drag_locked(True, trigger_callback=False)
        self.inspector.set_products_moved(False)

    def _save_ui_config(self) -> None:
        self.config_mgr.set("watermark_enabled", self.inspector.watermark_enabled_var.get(), auto_save=False)
        if not self._get_active_template_watermark_layer():
            self.config_mgr.set("watermark_x", self._watermark_x, auto_save=False)
            self.config_mgr.set("watermark_y", self._watermark_y, auto_save=False)
            self.config_mgr.set("watermark_opacity", self.inspector.get_watermark_opacity(), auto_save=False)
            self.config_mgr.set("watermark_scale", self.inspector.get_watermark_scale(), auto_save=False)
        self.config_mgr.set("auto_remove_bg", self.inspector.remove_bg_var.get(), auto_save=False)
        self.config_mgr.set("bg_engine", self.bg_remover.get_engine(), auto_save=False)
        self.config_mgr.set("drop_shadow", self.inspector.drop_shadow_var.get(), auto_save=False)
        self.config_mgr.set("layout_mode", self.inspector.layout_seg.get(), auto_save=False)
        self.config_mgr.set("product_scale", int(round(self.inspector.scale_slider.get())), auto_save=False)
        self.config_mgr.set("text_color_mode", self.inspector.get_text_color_mode(), auto_save=False)
        if self.current_template:
            self.config_mgr.set("last_template", self.current_template.folder_name, auto_save=False)
        self.config_mgr.save()

    def _reload_templates(self, select_folder: str = "") -> None:
        self.templates = self.template_mgr.list_templates()
        if not self.templates:
            self.template_menu.configure(values=["(Tidak ada template)"])
            self.template_menu.set("(Tidak ada template)")
            self.current_template = None
            self.inspector.set_text_slots([])
            return

        names = [t.name for t in self.templates]
        self.template_menu.configure(values=names)

        chosen = self.templates[0]
        if select_folder:
            for t in self.templates:
                if t.folder_name == select_folder:
                    chosen = t
                    break

        self.template_menu.set(chosen.name)
        self._apply_template(chosen)

    def _on_template_selected(self, selected_name: str) -> None:
        for t in self.templates:
            if t.name == selected_name:
                self._apply_template(t)
                self._save_ui_config()
                self._schedule_render(extract_colors=False, delay_ms=20)
                break

    def _apply_template(self, template: TemplateConfig) -> None:
        self.current_template = template
        self._text_slot_positions.clear()
        self._slot_boxes.clear()
        self._preview_overlay_boxes.clear()
        # Automatically reset product offsets when switching templates
        self._clear_product_offsets_state()

        self.inspector.set_text_slots(template.get_text_slots(), preserve_existing=False)
        wm_layers = template.get_watermark_layers()
        cfg_wm_path = self.config_mgr.get("watermark_path", "")
        if wm_layers:
            wm = wm_layers[0]
            self._watermark_x = wm.watermark_x
            self._watermark_y = wm.watermark_y
            self.inspector.set_watermark_sliders(wm.opacity, wm.scale)
            self.inspector.set_watermark_pos_display(wm.watermark_x, wm.watermark_y)
            self.inspector.set_template_watermark_mode(
                True, template_wm_file=wm.file, config_wm_path=cfg_wm_path
            )
        else:
            wx = self.config_mgr.get("watermark_x", None)
            wy = self.config_mgr.get("watermark_y", None)
            op = float(self.config_mgr.get("watermark_opacity", 1.0))
            sc = float(self.config_mgr.get("watermark_scale", 1.0))
            self._watermark_x = int(wx) if wx is not None else None
            self._watermark_y = int(wy) if wy is not None else None
            self.inspector.set_watermark_sliders(op, sc)
            self.inspector.set_watermark_pos_display(self._watermark_x, self._watermark_y)
            self.inspector.set_template_watermark_mode(False, config_wm_path=cfg_wm_path)

    def _get_active_template_watermark_layer(self):
        if not self.current_template:
            return None
        wm_layers = self.current_template.get_watermark_layers()
        return wm_layers[0] if wm_layers else None

    def _persist_watermark_settings(self) -> None:
        wm_layer = self._get_active_template_watermark_layer()
        op = self.inspector.get_watermark_opacity()
        sc = self.inspector.get_watermark_scale()
        if wm_layer is not None and self.current_template is not None:
            wm_layer.watermark_x = self._watermark_x
            wm_layer.watermark_y = self._watermark_y
            wm_layer.opacity = op
            wm_layer.scale = sc
            self.template_mgr.save_template(self.current_template)
        else:
            self.config_mgr.set("watermark_x", self._watermark_x, auto_save=False)
            self.config_mgr.set("watermark_y", self._watermark_y, auto_save=False)
            self.config_mgr.set("watermark_opacity", op, auto_save=False)
            self.config_mgr.set("watermark_scale", sc, auto_save=True)

    def _open_new_template(self) -> None:
        TemplateEditorDialog(
            self,
            template_manager=self.template_mgr,
            composer=self.composer,
            mode="new",
            on_saved=self._on_template_saved,
        )

    def _open_edit_template(self) -> None:
        if not self.current_template:
            return
        TemplateEditorDialog(
            self,
            template_manager=self.template_mgr,
            composer=self.composer,
            mode="edit",
            source_template=self.current_template,
            on_saved=self._on_template_saved,
        )

    def _open_duplicate_template(self) -> None:
        if not self.current_template:
            return
        TemplateEditorDialog(
            self,
            template_manager=self.template_mgr,
            composer=self.composer,
            mode="duplicate",
            source_template=self.current_template,
            on_saved=self._on_template_saved,
        )

    def _on_template_saved(self, saved: TemplateConfig) -> None:
        self._reload_templates(select_folder=saved.folder_name)
        self._save_ui_config()
        self._schedule_render(extract_colors=False, delay_ms=20)
        self._show_toast(f"Template '{saved.name}' disimpan")

    # ------------------------------------------------------------------
    # API Key, Unified Header Status Chip & Floating Mode Pill
    # ------------------------------------------------------------------
    def _open_api_key_dialog(self) -> None:
        ApiKeyDialog(
            self,
            current_key=self.config_mgr.get("gemini_api_key", ""),
            on_save=self._on_api_key_saved,
        )

    def _on_api_key_saved(self, new_key: str) -> None:
        self.config_mgr.set("gemini_api_key", new_key)
        self._refresh_header_status_chip()
        self._show_toast("API Key disimpan" if new_key else "API Key dihapus (Mode Manual)")

    def _refresh_header_status_chip(self) -> None:
        if not hasattr(self, "status_dot") or not self.status_dot.winfo_exists():
            return
        if self._is_busy:
            self.status_dot.configure(text_color=theme.DOT_BUSY)
            self.status_text.configure(text="Memproses...", text_color=theme.TEXT_PRIMARY)
            self.status_chip.configure(border_color=theme.ACCENT_PRIMARY)
        elif bool(self.config_mgr.get_api_key()):
            self.status_dot.configure(text_color=theme.DOT_AI_READY)
            self.status_text.configure(text="AI Siap", text_color=theme.TEXT_SECONDARY)
            self.status_chip.configure(border_color=theme.BORDER_CARD)
        else:
            self.status_dot.configure(text_color=theme.DOT_READY)
            self.status_text.configure(text="Siap", text_color=theme.TEXT_SECONDARY)
            self.status_chip.configure(border_color=theme.BORDER_CARD)

    def _refresh_floating_mode_pill(self) -> None:
        if not hasattr(self, "mode_pill_frame") or not self.mode_pill_frame.winfo_exists():
            return
        if self._eyedropper_active:
            self.mode_pill_label.configure(
                text="Mode Pipet — Klik titik warna pada gambar",
                text_color=theme.ACCENT_PRIMARY,
            )
            self.mode_pill_frame.configure(border_color=theme.ACCENT_PRIMARY)
            self.mode_pill_frame.place(relx=0.5, rely=0.026, anchor="n")
            self.mode_pill_frame.lift()
        elif not self.inspector.is_product_drag_locked():
            self.mode_pill_label.configure(
                text="Mode Geser Produk — Seret foto di dalam area template",
                text_color=theme.BTN_TONAL_FG,
            )
            self.mode_pill_frame.configure(border_color=theme.ACCENT_PRIMARY)
            self.mode_pill_frame.place(relx=0.5, rely=0.026, anchor="n")
            self.mode_pill_frame.lift()
        else:
            self.mode_pill_frame.place_forget()

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self._is_busy = busy
        self._refresh_header_status_chip()
        if busy:
            self.loading_text.configure(text=message or "Memproses...")
            self.loading_overlay.place(relx=0.5, rely=0.965, anchor="s")
            self.loading_overlay.lift()
            self.progress_bar.start()
        else:
            self.progress_bar.stop()
            self.loading_overlay.place_forget()

    def _show_toast(self, message: str, duration_ms: int = 2600) -> None:
        if self._toast_after_id is not None:
            try:
                self.after_cancel(self._toast_after_id)
            except Exception:
                pass
        self.toast_label.configure(text=message)
        self.toast_label.place(relx=0.5, rely=0.965, anchor="s")
        self.toast_label.lift()
        self._toast_after_id = self.after(duration_ms, lambda: self.toast_label.place_forget())

    def _show_nonblocking_notice(self, message: str, duration_ms: int = 5500) -> None:
        if self._notice_after_id is not None:
            try:
                self.after_cancel(self._notice_after_id)
            except Exception:
                pass
        self.notice_label.configure(text=message)
        self.notice_label.place(relx=0.5, rely=0.97, anchor="s")
        self.notice_label.lift()
        self._notice_after_id = self.after(duration_ms, lambda: self.notice_label.place_forget())

    # ------------------------------------------------------------------
    # Product Offset Helpers
    # ------------------------------------------------------------------
    def _build_product_offsets_list(
        self,
        items: Optional[List[ProductItem]] = None,
    ) -> List[Tuple[float, float]]:
        target_items = self.product_items if items is None else items
        return [self._product_offsets.get(it.item_id, (0.0, 0.0)) for it in target_items]

    def _has_any_product_offset(self) -> bool:
        valid_ids = {it.item_id for it in self.product_items}
        for item_id, (dx, dy) in list(self._product_offsets.items()):
            if item_id not in valid_ids:
                continue
            if abs(dx) >= 0.5 or abs(dy) >= 0.5:
                return True
        return False

    def _sync_product_moved_ui(self) -> None:
        if hasattr(self, "inspector"):
            self.inspector.set_products_moved(self._has_any_product_offset())

    def _clear_product_offsets_state(self) -> None:
        self._product_offsets.clear()
        self._product_boxes.clear()
        self._product_base_centers.clear()
        self._preview_product_boxes.clear()
        if self._drag_target is not None and self._drag_target[0] == "product":
            self._drag_target = None
            self._drag_snap = (False, False)
        self._sync_product_moved_ui()

    def _on_product_drag_lock_toggled(self, locked: bool) -> None:
        if locked and self._drag_target is not None and self._drag_target[0] == "product":
            self._drag_target = None
            self._drag_snap = (False, False)
            if self._last_rendered_image is not None:
                self._display_preview_image(self._last_rendered_image)
        if locked and not self._eyedropper_active:
            self._set_preview_cursor("arrow")
        self._refresh_floating_mode_pill()

    def _on_reset_product_positions(self) -> None:
        if not self._product_offsets:
            self._sync_product_moved_ui()
            return
        self._product_offsets.clear()
        self._sync_product_moved_ui()
        self._render_dirty = True
        self._recompose_cached_sync()
        self._show_toast("Posisi foto produk di-reset")

    # ------------------------------------------------------------------
    # Product Input (Pick / Drop / Browser URL / Paste / Reorder / Reset)
    # ------------------------------------------------------------------
    def _handle_canvas_drop(self, event) -> None:
        raw = getattr(event, "data", "") or ""
        local_paths, url_items, data_uris = parse_dnd_payload(raw, self.tk)
        if local_paths:
            self._add_product_files(local_paths)
        elif url_items or data_uris:
            self._add_product_urls(url_items, data_uris, raw)

    def _log_dnd_failure(self, raw_dnd_text: str, reason: str) -> None:
        try:
            log_path = self.assets_dir / "dnd_debug.log"
            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            snippet = repr((raw_dnd_text or "")[:600])
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(f"[{ts}] {reason} | raw={snippet}\n")
        except Exception:
            pass

    def _add_product_urls(
        self,
        url_items: List[Tuple[str, str]],
        data_uris: Optional[List[str]] = None,
        raw_dnd_text: str = "",
    ) -> None:
        data_uris = data_uris or []
        total_items = len(url_items) + len(data_uris)
        if total_items == 0:
            return
        self._set_busy(True, f"Memproses {total_items} gambar dari browser...")

        def worker() -> None:
            temp_dir = Path(tempfile.gettempdir()) / "auto_katalog_studio_drops"
            temp_dir.mkdir(parents=True, exist_ok=True)
            downloaded_paths: List[str] = []
            fail_reasons: List[str] = []

            for uri in data_uris:
                try:
                    _header, b64_part = uri.split(",", 1)
                    raw_bytes = base64.b64decode(b64_part)
                    with Image.open(io.BytesIO(raw_bytes)) as check_img:
                        check_img.verify()
                    with Image.open(io.BytesIO(raw_bytes)) as opened:
                        fmt = (opened.format or "PNG").lower()
                    ext = ".jpg" if fmt in ("jpeg", "jpg") else (f".{fmt}" if f".{fmt}" in SUPPORTED_IMAGE_EXTS else ".png")
                    temp_file = temp_dir / f"browser_b64_{uuid.uuid4().hex[:8]}{ext}"
                    temp_file.write_bytes(raw_bytes)
                    downloaded_paths.append(str(temp_file))
                except Exception as exc:
                    fail_reasons.append(f"Data URI invalid ({type(exc).__name__})")

            for img_url, ref_url in url_items:
                try:
                    parsed = urllib.parse.urlparse(img_url)
                    origin = f"{parsed.scheme}://{parsed.netloc}/" if parsed.scheme and parsed.netloc else ""
                    headers = {
                        "User-Agent": (
                            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                        ),
                        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                        "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
                    }
                    if ref_url:
                        headers["Referer"] = ref_url
                    elif origin:
                        headers["Referer"] = origin

                    req = urllib.request.Request(img_url, headers=headers)
                    with urllib.request.urlopen(req, timeout=12) as resp:
                        ctype = (resp.headers.get("Content-Type") or "").lower()
                        data = resp.read(25 * 1024 * 1024)

                    try:
                        with Image.open(io.BytesIO(data)) as check_img:
                            check_img.verify()
                        with Image.open(io.BytesIO(data)) as opened:
                            fmt = (opened.format or "PNG").lower()
                    except Exception:
                        detail = f"bukan file gambar ({ctype or 'unknown'})"
                        fail_reasons.append(detail)
                        continue

                    ext = ".jpg" if fmt in ("jpeg", "jpg") else (f".{fmt}" if f".{fmt}" in SUPPORTED_IMAGE_EXTS else ".png")
                    raw_name = Path(urllib.parse.unquote(parsed.path)).stem or f"browser_{uuid.uuid4().hex[:6]}"
                    safe_name = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in raw_name)[:40]
                    temp_file = temp_dir / f"{safe_name}_{uuid.uuid4().hex[:6]}{ext}"
                    temp_file.write_bytes(data)
                    downloaded_paths.append(str(temp_file))
                except urllib.error.HTTPError as exc:
                    fail_reasons.append(f"HTTP {exc.code}")
                except urllib.error.URLError as exc:
                    reason_str = str(exc.reason)
                    fail_reasons.append("Timeout" if "timed out" in reason_str.lower() else f"Jaringan ({reason_str[:35]})")
                except TimeoutError:
                    fail_reasons.append("Timeout")
                except Exception as exc:
                    fail_reasons.append(type(exc).__name__)

            if fail_reasons:
                self._log_dnd_failure(raw_dnd_text, "; ".join(fail_reasons))

            self._ui_queue.put(lambda: self._on_urls_downloaded(downloaded_paths, fail_reasons))

        threading.Thread(target=worker, daemon=True).start()

    def _on_urls_downloaded(self, downloaded_paths: List[str], fail_reasons: List[str]) -> None:
        if not self.winfo_exists():
            return
        self._set_busy(False)
        if downloaded_paths:
            self._add_product_files(downloaded_paths)
        mod = shortcut_modifier_label()
        if fail_reasons and not downloaded_paths:
            summary = fail_reasons[0]
            self._show_nonblocking_notice(
                f"Gagal unduh gambar ({summary}). Klik kanan 'Copy Image' di browser lalu tekan {mod}+V."
            )
        elif fail_reasons:
            summary = fail_reasons[0]
            self._show_nonblocking_notice(
                f"Sebagian URL gagal diunduh ({summary}). Gunakan 'Copy Image' + {mod}+V jika perlu."
            )

    def _pick_product_files(self) -> None:
        files = filedialog.askopenfilenames(
            parent=self,
            title="Pilih Foto Produk",
            filetypes=[
                ("Gambar Produk", "*.png;*.jpg;*.jpeg;*.webp;*.bmp"),
                ("Semua File", "*.*"),
            ],
        )
        if files:
            self._add_product_files(list(files))

    def _add_product_files(self, paths: List[str]) -> None:
        added = 0
        for p_str in paths:
            p = Path(p_str)
            if not p.is_file() or p.suffix.lower() not in SUPPORTED_IMAGE_EXTS:
                continue
            try:
                raw_bytes = p.read_bytes()
                with Image.open(io.BytesIO(raw_bytes)) as img:
                    thumb = ThumbnailStrip.make_thumb_ctk(img)
                self.product_items.append(
                    ProductItem(
                        item_id=uuid.uuid4().hex[:8],
                        display_name=p.name,
                        raw_bytes=raw_bytes,
                        source_path=str(p),
                        thumb_ctk=thumb,
                    )
                )
                added += 1
            except Exception:
                continue

        if added > 0:
            self._manual_color_locked = False
            self.thumb_strip.set_items(self.product_items)
            self.inspector.update_grid_info(len(self.product_items))
            self._schedule_render(extract_colors=True, delay_ms=20)
        else:
            self._show_toast("Format gambar tidak didukung")

    def _paste_from_clipboard(self) -> None:
        try:
            clip = get_clipboard_image_or_files()
        except Exception as exc:
            self._show_toast(f"Clipboard error: {exc}")
            return

        if isinstance(clip, Image.Image):
            buf = io.BytesIO()
            clip.convert("RGBA").save(buf, format="PNG")
            raw_bytes = buf.getvalue()
            thumb = ThumbnailStrip.make_thumb_ctk(clip)
            idx = len(self.product_items) + 1
            self.product_items.append(
                ProductItem(
                    item_id=uuid.uuid4().hex[:8],
                    display_name=f"Clipboard_{idx}.png",
                    raw_bytes=raw_bytes,
                    thumb_ctk=thumb,
                )
            )
            self._manual_color_locked = False
            self.thumb_strip.set_items(self.product_items)
            self.inspector.update_grid_info(len(self.product_items))
            self._schedule_render(extract_colors=True, delay_ms=20)
            self._show_toast("Foto dari clipboard ditambahkan")
            return

        if isinstance(clip, list):
            file_paths = [str(p) for p in clip if Path(str(p)).is_file()]
            if file_paths:
                self._add_product_files(file_paths)
                return

        self._show_toast("Clipboard tidak berisi gambar")

    def _move_product_item(self, old_idx: int, new_idx: int) -> None:
        if 0 <= old_idx < len(self.product_items) and 0 <= new_idx < len(self.product_items):
            self.product_items[old_idx], self.product_items[new_idx] = (
                self.product_items[new_idx],
                self.product_items[old_idx],
            )
            if len(self._processed_products) == len(self.product_items):
                self._processed_products[old_idx], self._processed_products[new_idx] = (
                    self._processed_products[new_idx],
                    self._processed_products[old_idx],
                )
            self.thumb_strip.set_items(self.product_items)
            self._schedule_render(extract_colors=False, delay_ms=20)

    def _delete_product_item(self, idx: int) -> None:
        if 0 <= idx < len(self.product_items):
            removed = self.product_items.pop(idx)
            self._product_offsets.pop(removed.item_id, None)
            self._sync_product_moved_ui()
            self.thumb_strip.set_items(self.product_items)
            self.inspector.update_grid_info(len(self.product_items))
            self._schedule_render(extract_colors=bool(self.product_items), delay_ms=20)

    def _reset_products(self) -> None:
        self.product_items.clear()
        self._processed_products.clear()
        self._clear_product_offsets_state()
        self._manual_color_locked = False
        self.thumb_strip.set_items([])
        self.inspector.update_grid_info(0)
        self.inspector.brand_entry.delete(0, "end")
        self.inspector.jenis_entry.delete(0, "end")
        self._schedule_render(extract_colors=False, delay_ms=10)
        self._show_toast("Daftar produk di-reset")

    # ------------------------------------------------------------------
    # Inspector Callbacks
    # ------------------------------------------------------------------
    def _on_remove_bg_toggled(self, _enabled: bool) -> None:
        self._save_ui_config()
        self._schedule_render(extract_colors=True, delay_ms=30)

    def _on_bg_engine_changed(self, engine_id: str) -> None:
        normalized = self.bg_remover.set_engine(engine_id)
        self.config_mgr.set("bg_engine", normalized)
        label = self.bg_remover.get_engine_status_label(normalized)
        if self.product_items:
            self.bg_remover.clear_cache()
            self._processed_products.clear()
            self._show_toast(f"Engine Hapus BG: {label} — memproses ulang...")
            self._schedule_render(extract_colors=not self._manual_color_locked, delay_ms=20)
        else:
            self._show_toast(f"Engine Hapus BG diubah ke {label}")

    def _on_color_changed(self) -> None:
        self._active_recolor_hex = self.inspector.get_solid_color()
        self._manual_color_locked = True
        if len(self._processed_products) == len(self.product_items):
            self._recompose_cached_sync()
        else:
            self._schedule_render(extract_colors=False, delay_ms=15)

    def _on_eyedropper_toggled(self, active: bool) -> None:
        self._eyedropper_active = bool(active)
        if self._eyedropper_active:
            self._drag_target = None
            self._set_preview_cursor("crosshair")
        else:
            self._set_preview_cursor("arrow")
        self._refresh_floating_mode_pill()

    def _cancel_eyedropper(self) -> None:
        if not self._eyedropper_active:
            return
        self._eyedropper_active = False
        self.inspector.set_eyedropper_active(False)
        self._set_preview_cursor("arrow")
        self._refresh_floating_mode_pill()

    def _on_auto_gradient(self) -> None:
        num_stops = self.inspector.get_gradient_stop_count()
        if self._processed_products:
            swatches = extract_dominant_colors(self._processed_products, num_colors=5)
            self.inspector.set_swatches(swatches, select_first=False, auto_update_gradient=False)
        else:
            swatches = self.inspector.get_swatches()
        picked = pick_harmonious_gradient_colors(swatches, num_stops=num_stops)
        self.inspector.set_gradient_colors(picked, trigger_callback=True)
        self._show_toast(f"Gradient {num_stops} warna otomatis diambil dari foto")

    def _on_reset_text_slot_pos(self, slot_id: str) -> None:
        if slot_id in self._text_slot_positions:
            self._text_slot_positions.pop(slot_id, None)
        self.inspector.set_text_slot_moved(slot_id, False)
        self._render_dirty = True
        self._recompose_cached_sync()
        self._show_toast("Posisi teks dikembalikan ke default template")

    def _pick_watermark(self) -> None:
        file_path = filedialog.askopenfilename(
            parent=self,
            title="Pilih Watermark PNG",
            filetypes=[("PNG Transparan", "*.png"), ("Semua Gambar", "*.png;*.webp")],
        )
        if not file_path:
            return
        self.config_mgr.set("watermark_path", file_path)
        self.inspector.watermark_enabled_var.set(True)
        self.inspector.set_watermark_display(file_path)
        self._save_ui_config()
        self._schedule_render(extract_colors=False, delay_ms=20)

    def _on_watermark_style_changed(self) -> None:
        wm_layer = self._get_active_template_watermark_layer()
        if wm_layer is not None:
            wm_layer.opacity = self.inspector.get_watermark_opacity()
            wm_layer.scale = self.inspector.get_watermark_scale()
        self._render_dirty = True
        if self._drag_after_id is None:
            self._drag_after_id = self.after(30, self._recompose_cached_sync)

    def _on_watermark_style_committed(self) -> None:
        if self._drag_after_id is not None:
            try:
                self.after_cancel(self._drag_after_id)
            except Exception:
                pass
            self._drag_after_id = None
        wm_layer = self._get_active_template_watermark_layer()
        if wm_layer is not None:
            wm_layer.opacity = self.inspector.get_watermark_opacity()
            wm_layer.scale = self.inspector.get_watermark_scale()
        self._recompose_cached_sync()
        self._persist_watermark_settings()
        self._save_ui_config()

    def _on_reset_watermark_pos(self) -> None:
        self._watermark_x = None
        self._watermark_y = None
        wm_layer = self._get_active_template_watermark_layer()
        if wm_layer is not None:
            wm_layer.watermark_x = None
            wm_layer.watermark_y = None
        self.inspector.set_watermark_pos_display(None, None)
        self._render_dirty = True
        self._recompose_cached_sync()
        self._persist_watermark_settings()
        self._save_ui_config()

    # ------------------------------------------------------------------
    # Background Rendering Pipeline
    # ------------------------------------------------------------------
    def _schedule_render(self, extract_colors: bool = False, delay_ms: int = 60) -> None:
        self._render_dirty = True
        if self._debounce_after_id is not None:
            try:
                self.after_cancel(self._debounce_after_id)
            except Exception:
                pass
            self._debounce_after_id = None

        if delay_ms <= 0:
            self._start_render_worker(extract_colors=extract_colors)
        else:
            self._debounce_after_id = self.after(
                delay_ms, lambda: self._start_render_worker(extract_colors=extract_colors)
            )

    def _start_render_worker(self, extract_colors: bool) -> None:
        self._debounce_after_id = None
        if not self.current_template:
            return

        self._render_seq += 1
        seq = self._render_seq

        # Snapshot UI state safely on main thread
        template = self.current_template
        items_snapshot = list(self.product_items)
        offsets_snapshot = self._build_product_offsets_list(items_snapshot)
        remove_bg = bool(self.inspector.remove_bg_var.get())
        bg_engine = self.bg_remover.get_engine()
        layout_mode = self.inspector.layout_seg.get()
        grid_rows = self.inspector.get_grid_rows()
        scale_val = float(self.inspector.scale_slider.get())
        drop_shadow = bool(self.inspector.drop_shadow_var.get())
        recolor_mode = self.inspector.get_color_mode()
        recolor_hex = self.inspector.get_solid_color()
        grad_colors = self.inspector.get_gradient_colors()
        grad_direction = self.inspector.get_gradient_direction()
        grad_stop_count = self.inspector.get_gradient_stop_count()
        text_color_mode = self.inspector.get_text_color_mode()
        text_values = self.inspector.get_text_values()
        text_slot_positions = dict(self._text_slot_positions)
        wm_enabled = bool(self.inspector.watermark_enabled_var.get())
        wm_path = self.config_mgr.get("watermark_path", "")
        wm_x = self._watermark_x
        wm_y = self._watermark_y
        wm_opacity = self.inspector.get_watermark_opacity()
        wm_scale = self.inspector.get_watermark_scale()
        should_extract = extract_colors and not self._manual_color_locked

        if items_snapshot:
            self._set_busy(True, "Menyiapkan produk & merender preview...")

        def worker() -> None:
            try:
                processed: List[Image.Image] = []
                fallback_failed_names: List[str] = []
                total = len(items_snapshot)
                for idx, item in enumerate(items_snapshot):
                    if seq != self._render_seq:
                        return

                    def status_update(msg: str, i=idx, t=total) -> None:
                        self._ui_queue.put(
                            lambda m=f"[{i + 1}/{t}] {msg}": self._update_loading_msg(m)
                            if seq == self._render_seq
                            else None
                        )

                    try:
                        rgba_img, _ = self.bg_remover.process_bytes(
                            item.raw_bytes,
                            remove_bg=remove_bg,
                            status_cb=status_update,
                            engine=bg_engine,
                        )
                    except Exception as item_exc:
                        short_err = str(item_exc).splitlines()[0][:120]
                        print(
                            f"[BG] Semua engine gagal untuk '{item.display_name}' ({short_err}) -> gunakan foto asli (RGBA)",
                            flush=True,
                        )
                        fallback_failed_names.append(item.display_name)
                        rgba_img, _ = self.bg_remover.cache_emergency_fallback(
                            item.raw_bytes,
                            remove_bg=remove_bg,
                            engine=bg_engine,
                        )
                    processed.append(rgba_img)

                if seq != self._render_seq:
                    return

                extracted_colors: Optional[List[str]] = None
                active_hex = recolor_hex
                active_grad_colors = list(grad_colors)
                if processed and extract_colors:
                    extracted_colors = extract_dominant_colors(processed, num_colors=5)
                    if should_extract and extracted_colors:
                        active_hex = extracted_colors[0]
                        active_grad_colors = pick_harmonious_gradient_colors(
                            extracted_colors, num_stops=grad_stop_count
                        )

                self._ui_queue.put(
                    lambda: self._update_loading_msg("Menyusun Dynamic Layer & teks...")
                    if seq == self._render_seq
                    else None
                )

                wm_box: List[int] = []
                wm_anchor: List[int] = []
                slot_boxes: Dict[str, Tuple[int, int, int, int]] = {}
                prod_boxes: Dict[int, Tuple[int, int, int, int]] = {}
                base_centers: Dict[int, Tuple[float, float]] = {}
                mask_box_out: List[int] = []
                rendered = self.composer.compose(
                    template=template,
                    products=processed,
                    layout_mode=layout_mode,
                    product_scale=scale_val,
                    drop_shadow=drop_shadow,
                    grid_rows=grid_rows,
                    recolor_hex=active_hex,
                    recolor_mode=recolor_mode,
                    gradient_colors=active_grad_colors,
                    gradient_direction=grad_direction,
                    text_color_mode=text_color_mode,
                    text_values=text_values,
                    text_slot_positions=text_slot_positions,
                    watermark_enabled=wm_enabled,
                    watermark_path=wm_path,
                    watermark_x=wm_x,
                    watermark_y=wm_y,
                    watermark_opacity=wm_opacity,
                    watermark_scale=wm_scale,
                    out_slot_boxes=slot_boxes,
                    out_watermark_box=wm_box,
                    product_offsets=offsets_snapshot,
                    out_product_boxes=prod_boxes,
                    out_product_base_centers=base_centers,
                    out_mask_box=mask_box_out,
                    out_watermark_anchor=wm_anchor,
                )

                if seq != self._render_seq:
                    return

                self._ui_queue.put(
                    lambda: self._on_render_complete(
                        seq=seq,
                        rendered=rendered,
                        processed=processed,
                        extracted_colors=extracted_colors,
                        active_hex=active_hex,
                        wm_box=wm_box if wm_box else None,
                        wm_anchor=(wm_anchor[0], wm_anchor[1]) if len(wm_anchor) == 2 else None,
                        slot_boxes=slot_boxes,
                        prod_boxes=prod_boxes,
                        base_centers=base_centers,
                        mask_box=tuple(mask_box_out) if len(mask_box_out) == 4 else None,
                        fallback_failed_names=fallback_failed_names,
                    )
                )
            except Exception as exc:
                self._ui_queue.put(lambda err=exc: self._on_render_error(seq, err))

        threading.Thread(target=worker, daemon=True).start()

    def _update_loading_msg(self, msg: str) -> None:
        if self._is_busy and self.winfo_exists():
            self.loading_text.configure(text=msg)

    def _on_render_complete(
        self,
        seq: int,
        rendered: Image.Image,
        processed: List[Image.Image],
        extracted_colors: Optional[List[str]],
        active_hex: str,
        wm_box: Optional[List[int]] = None,
        wm_anchor: Optional[Tuple[int, int]] = None,
        slot_boxes: Optional[Dict[str, Tuple[int, int, int, int]]] = None,
        prod_boxes: Optional[Dict[int, Tuple[int, int, int, int]]] = None,
        base_centers: Optional[Dict[int, Tuple[float, float]]] = None,
        mask_box: Optional[Tuple[int, int, int, int]] = None,
        fallback_failed_names: Optional[List[str]] = None,
    ) -> None:
        if seq != self._render_seq or not self.winfo_exists():
            return

        self._processed_products = processed
        self._last_rendered_image = rendered
        self._watermark_box = wm_box
        self._watermark_anchor = wm_anchor
        self._slot_boxes = dict(slot_boxes or {})
        self._product_boxes = dict(prod_boxes or {})
        self._product_base_centers = dict(base_centers or {})
        if mask_box is not None:
            self._mask_box = mask_box
        self._render_dirty = False

        if extracted_colors:
            select_first = not self._manual_color_locked
            self.inspector.set_swatches(
                extracted_colors,
                select_first=select_first,
                auto_update_gradient=select_first,
            )
            if select_first:
                self._active_recolor_hex = active_hex

        self._display_preview_image(rendered)
        self._set_busy(False)
        self._save_ui_config()

        if fallback_failed_names:
            if len(fallback_failed_names) == 1:
                self._show_nonblocking_notice(
                    f"Hapus BG gagal untuk '{fallback_failed_names[0]}' — foto asli digunakan sementara."
                )
            else:
                self._show_nonblocking_notice(
                    f"Hapus BG gagal untuk {len(fallback_failed_names)} foto — foto asli digunakan sementara."
                )

    def _on_render_error(self, seq: int, exc: Exception) -> None:
        if seq != self._render_seq or not self.winfo_exists():
            return
        self._set_busy(False)
        messagebox.showerror("Gagal Memproses Gambar", str(exc), parent=self)

    # ------------------------------------------------------------------
    # Preview Canvas Scaling & Guides
    # ------------------------------------------------------------------
    def _on_canvas_container_resize(self, _event=None) -> None:
        size = (self.canvas_container.winfo_width(), self.canvas_container.winfo_height())
        if size == self._last_container_size:
            return
        self._last_container_size = size
        if self._resize_after_id is not None:
            try:
                self.after_cancel(self._resize_after_id)
            except Exception:
                pass
        self._resize_after_id = self.after(50, self._refresh_scaled_preview)

    def _refresh_scaled_preview(self) -> None:
        self._resize_after_id = None
        if self._last_rendered_image is not None:
            self._display_preview_image(self._last_rendered_image)

    def _display_preview_image(self, image: Image.Image) -> None:
        scaling = 1.0
        try:
            scaling = max(1.0, float(ctk.ScalingTracker.get_widget_scaling(self.canvas_container)))
        except Exception:
            pass

        # Spacious stage margins around the 1:1 preview
        avail_w_px = max(220, self.canvas_container.winfo_width() - 80)
        avail_h_px = max(220, self.canvas_container.winfo_height() - 84)
        avail_w = avail_w_px / scaling
        avail_h = avail_h_px / scaling

        iw, ih = image.size
        scale = min(avail_w / float(iw), avail_h / float(ih))
        disp_w = max(120, int(round(iw * scale)))
        disp_h = max(120, int(round(ih * scale)))
        self._preview_disp_size = (disp_w, disp_h)
        self._update_preview_overlay_boxes((iw, ih), (disp_w, disp_h))

        phys_w = max(120, int(round(disp_w * scaling)))
        phys_h = max(120, int(round(disp_h * scaling)))
        thumb = image.resize((phys_w, phys_h), Image.Resampling.LANCZOS)

        # Draw non-destructive dashed guides ONLY while actively dragging
        if self._drag_target is not None:
            thumb = self._draw_drag_guides(thumb, (iw, ih), (phys_w, phys_h))

        self._preview_ctk_image = ctk.CTkImage(
            light_image=thumb,
            dark_image=thumb,
            size=(disp_w, disp_h),
        )
        self.preview_label.configure(image=self._preview_ctk_image, text="")

    def _update_preview_overlay_boxes(
        self,
        canvas_size: Tuple[int, int],
        disp_size: Tuple[int, int],
    ) -> None:
        """Map canvas bounding boxes of Text Slots, Watermark, and Products into display coordinates."""
        cw, ch = max(1, canvas_size[0]), max(1, canvas_size[1])
        dw, dh = max(1, disp_size[0]), max(1, disp_size[1])
        sx = dw / float(cw)
        sy = dh / float(ch)

        boxes: Dict[str, Tuple[float, float, float, float]] = {}
        for slot_id, (x1, y1, x2, y2) in self._slot_boxes.items():
            boxes[slot_id] = (x1 * sx, y1 * sy, x2 * sx, y2 * sy)
        if self.inspector.watermark_enabled_var.get() and self._watermark_box is not None:
            bx1, by1, bx2, by2 = self._watermark_box
            boxes["__watermark__"] = (bx1 * sx, by1 * sy, bx2 * sx, by2 * sy)
        self._preview_overlay_boxes = boxes

        prod_disp: Dict[int, Tuple[float, float, float, float]] = {}
        for prod_idx, (px1, py1, px2, py2) in self._product_boxes.items():
            prod_disp[prod_idx] = (px1 * sx, py1 * sy, px2 * sx, py2 * sy)
        self._preview_product_boxes = prod_disp

    @staticmethod
    def _draw_dashed_rect(
        draw: ImageDraw.ImageDraw,
        rect: Tuple[int, int, int, int],
        color: Tuple[int, int, int, int],
        dash: int = 8,
        gap: int = 6,
        width: int = 1,
    ) -> None:
        x1, y1, x2, y2 = rect
        if x2 <= x1 or y2 <= y1:
            return
        step = max(2, dash + gap)
        for x in range(x1, x2, step):
            draw.line([(x, y1), (min(x2, x + dash), y1)], fill=color, width=width)
            draw.line([(x, y2), (min(x2, x + dash), y2)], fill=color, width=width)
        for y in range(y1, y2, step):
            draw.line([(x1, y), (x1, min(y2, y + dash))], fill=color, width=width)
            draw.line([(x2, y), (x2, min(y2, y + dash))], fill=color, width=width)

    def _draw_drag_guides(
        self,
        thumb: Image.Image,
        canvas_size: Tuple[int, int],
        phys_size: Tuple[int, int],
    ) -> Image.Image:
        out = thumb.copy().convert("RGBA")
        guide_overlay = Image.new("RGBA", out.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(guide_overlay)
        cw, ch = max(1, canvas_size[0]), max(1, canvas_size[1])
        pw, ph = phys_size
        sx = pw / float(cw)
        sy = ph / float(ch)

        if self._drag_target is None:
            return out

        kind, target_id = self._drag_target

        if kind == "product":
            # 1. Subtle dashed Product Mask boundary guide
            mx1, my1, mx2, my2 = self._mask_box
            rmx1 = max(1, int(round(mx1 * sx)))
            rmy1 = max(1, int(round(my1 * sy)))
            rmx2 = min(pw - 2, int(round(mx2 * sx)))
            rmy2 = min(ph - 2, int(round(my2 * sy)))
            self._draw_dashed_rect(
                draw,
                (rmx1, rmy1, rmx2, rmy2),
                color=(138, 180, 248, 185),
                dash=8,
                gap=6,
                width=2,
            )

            # 2. Subtle dashed active product bounding box + center-snap crosshairs
            prod_idx = int(target_id)
            pbox = self._product_boxes.get(prod_idx)
            if pbox is not None:
                bx1, by1, bx2, by2 = pbox
                rx1 = max(1, int(round(bx1 * sx)))
                ry1 = max(1, int(round(by1 * sy)))
                rx2 = min(pw - 2, int(round(bx2 * sx)))
                ry2 = min(ph - 2, int(round(by2 * sy)))
                self._draw_dashed_rect(
                    draw,
                    (rx1, ry1, rx2, ry2),
                    color=(194, 231, 255, 165),
                    dash=5,
                    gap=5,
                    width=1,
                )
                cx = (rx1 + rx2) // 2
                cy = (ry1 + ry2) // 2
                snap_x, snap_y = self._drag_snap
                if snap_x:
                    draw.line([(cx, rmy1), (cx, rmy2)], fill=(129, 201, 149, 220), width=1)
                if snap_y:
                    draw.line([(rmx1, cy), (rmx2, cy)], fill=(129, 201, 149, 220), width=1)
                draw.ellipse((cx - 3, cy - 3, cx + 3, cy + 3), fill=(138, 180, 248, 240))

            out.alpha_composite(guide_overlay)
            return out

        active_box: Optional[Tuple[int, int, int, int]] = None
        if kind == "watermark" and self._watermark_box is not None:
            bx1, by1, bx2, by2 = self._watermark_box
            active_box = (bx1, by1, bx2, by2)
        elif kind == "text_slot" and target_id in self._slot_boxes:
            active_box = self._slot_boxes[target_id]

        if active_box is not None:
            bx1, by1, bx2, by2 = active_box
            rx1 = max(1, int(round(bx1 * sx)))
            ry1 = max(1, int(round(by1 * sy)))
            rx2 = min(pw - 2, int(round(bx2 * sx)))
            ry2 = min(ph - 2, int(round(by2 * sy)))

            accent_rgba = (138, 180, 248, 245)
            self._draw_dashed_rect(
                draw,
                (rx1, ry1, rx2, ry2),
                color=accent_rgba,
                dash=8,
                gap=6,
                width=2,
            )

            cx = (rx1 + rx2) // 2
            cy = (ry1 + ry2) // 2
            snap_x, snap_y = self._drag_snap
            if snap_x:
                draw.line([(cx, 0), (cx, ph)], fill=(129, 201, 149, 225), width=1)
            if snap_y:
                draw.line([(0, cy), (pw, cy)], fill=(129, 201, 149, 225), width=1)
            draw.ellipse((cx - 3, cy - 3, cx + 3, cy + 3), fill=accent_rgba)

        out.alpha_composite(guide_overlay)
        return out

    # ------------------------------------------------------------------
    # Direct Drag & Drop (Priority: 1. Pipet -> 2. Text/Watermark -> 3. Product)
    # ------------------------------------------------------------------
    def _set_preview_cursor(self, cursor_name: str) -> None:
        try:
            self.preview_label.configure(cursor=cursor_name)
        except Exception:
            fallback = "fleur" if cursor_name in ("pointinghand", "closedhand", "openhand") else "arrow"
            try:
                self.preview_label.configure(cursor=fallback)
            except Exception:
                pass

    def _event_widget_size(self, event) -> Tuple[int, int]:
        widget = getattr(event, "widget", None)
        w = widget.winfo_width() if widget is not None else 0
        h = widget.winfo_height() if widget is not None else 0
        if w <= 1 or h <= 1:
            w = self.preview_label.winfo_width()
            h = self.preview_label.winfo_height()
        return (max(1, w), max(1, h))

    def _preview_event_to_display(self, event) -> Tuple[float, float]:
        lw, lh = self._event_widget_size(event)
        dw, dh = self._preview_disp_size
        return (float(event.x) * (dw / float(lw)), float(event.y) * (dh / float(lh)))

    def _preview_event_to_canvas(self, event) -> Tuple[float, float]:
        assert self.current_template is not None
        lw, lh = self._event_widget_size(event)
        cw = float(self.current_template.canvas_width or 1080)
        ch = float(self.current_template.canvas_height or 1080)
        return (float(event.x) * (cw / float(lw)), float(event.y) * (ch / float(lh)))

    def _hit_test_preview(
        self,
        px: float,
        py: float,
        cx: Optional[float] = None,
        cy: Optional[float] = None,
    ) -> Optional[Tuple[str, str]]:
        """
        Hit-test preview coordinates strictly in priority order:
          1. Text Slots & Watermark (always interactive)
          2. Product Photos (ONLY when product_drag_locked == False, front-most drawn first)
        """
        # Priority 2 (after Eyedropper): Text Slots & Watermark
        overlay_candidates: List[Tuple[float, int, str, str]] = []

        for slot_id in self._slot_boxes.keys():
            box = self._preview_overlay_boxes.get(slot_id)
            if box is None:
                continue
            x1, y1, x2, y2 = box
            pad = 4.0
            if (x1 - pad) <= px <= (x2 + pad) and (y1 - pad) <= py <= (y2 + pad):
                area = max(1.0, (x2 - x1) * (y2 - y1))
                overlay_candidates.append((area, 0, "text_slot", slot_id))

        if self.inspector.watermark_enabled_var.get() and "__watermark__" in self._preview_overlay_boxes:
            x1, y1, x2, y2 = self._preview_overlay_boxes["__watermark__"]
            if x1 <= px <= x2 and y1 <= py <= y2:
                area = max(1.0, (x2 - x1) * (y2 - y1))
                overlay_candidates.append((area, 1, "watermark", "__watermark__"))

        if overlay_candidates:
            overlay_candidates.sort(key=lambda item: (item[0], item[1]))
            _area, _prio, kind, target_id = overlay_candidates[0]
            return (kind, target_id)

        # Priority 3: Product Photos (ONLY when toggle "🔓 Geser Produk" is unlocked!)
        if self.inspector.is_product_drag_locked() or not self._preview_product_boxes:
            return None

        fallback_idx: Optional[int] = None
        # Iterate reversed draw order so front-most product wins
        for prod_idx, (dx1, dy1, dx2, dy2) in reversed(list(self._preview_product_boxes.items())):
            if not (dx1 <= px <= dx2 and dy1 <= py <= dy2):
                continue
            if fallback_idx is None:
                fallback_idx = prod_idx

            if (
                cx is not None
                and cy is not None
                and 0 <= prod_idx < len(self._processed_products)
                and prod_idx in self._product_boxes
            ):
                bx1, by1, bx2, by2 = self._product_boxes[prod_idx]
                bw = max(1, bx2 - bx1)
                bh = max(1, by2 - by1)
                src = self._processed_products[prod_idx]
                sx_i = int((cx - bx1) / float(bw) * src.width)
                sy_i = int((cy - by1) / float(bh) * src.height)
                if 0 <= sx_i < src.width and 0 <= sy_i < src.height:
                    try:
                        pix = src.getpixel((sx_i, sy_i))
                        alpha = pix[3] if isinstance(pix, tuple) and len(pix) >= 4 else 255
                        if alpha > 12:
                            return ("product", str(prod_idx))
                    except Exception:
                        return ("product", str(prod_idx))

        if fallback_idx is not None:
            return ("product", str(fallback_idx))
        return None

    def _get_text_slot_layer(self, slot_id: str):
        if not self.current_template:
            return None
        for layer in self.current_template.layers:
            if layer.id == slot_id and layer.role == "Text Slot":
                return layer
        return None

    def _on_preview_mouse_move(self, event) -> None:
        if self._eyedropper_active:
            self._set_preview_cursor("crosshair")
            return
        if self._drag_target is not None or not self.current_template:
            return
        px, py = self._preview_event_to_display(event)
        cx, cy = self._preview_event_to_canvas(event)
        hit = self._hit_test_preview(px, py, cx, cy)
        if hit is not None:
            if hit[0] == "product":
                self._set_preview_cursor("openhand" if IS_MACOS else "fleur")
            else:
                self._set_preview_cursor("pointinghand" if IS_MACOS else "fleur")
        else:
            self._set_preview_cursor("arrow")

    def _on_preview_mouse_down(self, event) -> None:
        if not self.current_template:
            return

        # Priority 1: Eyedropper (Pipet) mode — pick pixel color and deactivate (never drag)
        if self._eyedropper_active:
            if self._last_rendered_image is not None:
                cx, cy = self._preview_event_to_canvas(event)
                iw, ih = self._last_rendered_image.size
                ix = max(0, min(iw - 1, int(round(cx))))
                iy = max(0, min(ih - 1, int(round(cy))))
                pixel = self._last_rendered_image.getpixel((ix, iy))
                if isinstance(pixel, int):
                    rgb = (pixel, pixel, pixel)
                else:
                    rgb = (int(pixel[0]), int(pixel[1]), int(pixel[2]))
                picked_hex = rgb_to_hex(rgb)
                self._eyedropper_active = False
                self.inspector.set_eyedropper_active(False)
                self._set_preview_cursor("arrow")
                self._refresh_floating_mode_pill()
                self.inspector.apply_picked_color(picked_hex, trigger_callback=True)
                self._show_toast(f"Warna diambil: {picked_hex}")
            else:
                self._cancel_eyedropper()
            return

        # Priority 2 & 3: Text Slot, Watermark, or Product Photo (if unlocked)
        px, py = self._preview_event_to_display(event)
        cx, cy = self._preview_event_to_canvas(event)
        hit = self._hit_test_preview(px, py, cx, cy)
        if hit is None:
            return

        kind, target_id = hit
        cw = float(self.current_template.canvas_width or 1080)
        ch = float(self.current_template.canvas_height or 1080)

        if kind == "product":
            prod_idx = int(target_id)
            if prod_idx < 0 or prod_idx >= len(self.product_items):
                return
            if prod_idx in self._product_boxes and prod_idx in self._product_base_centers:
                bx1, by1, bx2, by2 = self._product_boxes[prod_idx]
                base_cx, base_cy = self._product_base_centers[prod_idx]
                eff_dx = (bx1 + bx2) / 2.0 - base_cx
                eff_dy = (by1 + by2) / 2.0 - base_cy
            else:
                item_id = self.product_items[prod_idx].item_id
                eff_dx, eff_dy = self._product_offsets.get(item_id, (0.0, 0.0))

            self._drag_target = ("product", target_id)
            self._product_drag_start_mouse = (cx, cy)
            self._product_drag_start_offset = (eff_dx, eff_dy)
            self._drag_snap = (False, False)
            self._set_preview_cursor("closedhand" if IS_MACOS else "fleur")
            if self._last_rendered_image is not None:
                self._display_preview_image(self._last_rendered_image)
            return

        if kind == "watermark":
            if self._watermark_x is not None and self._watermark_y is not None:
                cur_x, cur_y = float(self._watermark_x), float(self._watermark_y)
            elif self._watermark_anchor is not None:
                cur_x, cur_y = float(self._watermark_anchor[0]), float(self._watermark_anchor[1])
            elif self._watermark_box is not None:
                bx1, by1, bx2, by2 = self._watermark_box
                cur_x, cur_y = (bx1 + bx2) / 2.0, (by1 + by2) / 2.0
            else:
                cur_x, cur_y = cw / 2.0, ch / 2.0
        else:
            if target_id in self._text_slot_positions:
                cur_x, cur_y = (
                    float(self._text_slot_positions[target_id][0]),
                    float(self._text_slot_positions[target_id][1]),
                )
            else:
                layer = self._get_text_slot_layer(target_id)
                if layer is None:
                    return
                cur_x, cur_y = float(layer.x), float(layer.y)

        self._drag_target = (kind, target_id)
        self._drag_offset = (cur_x - cx, cur_y - cy)
        self._drag_snap = (False, False)
        self._set_preview_cursor("closedhand" if IS_MACOS else "fleur")
        if self._last_rendered_image is not None:
            self._display_preview_image(self._last_rendered_image)

    def _on_preview_mouse_drag(self, event) -> None:
        if self._eyedropper_active or self._drag_target is None or not self.current_template:
            return
        cw = float(self.current_template.canvas_width or 1080)
        ch = float(self.current_template.canvas_height or 1080)
        cx, cy = self._preview_event_to_canvas(event)
        kind, target_id = self._drag_target

        if kind == "product":
            prod_idx = int(target_id)
            if prod_idx < 0 or prod_idx >= len(self.product_items):
                return
            item_id = self.product_items[prod_idx].item_id

            raw_dx = self._product_drag_start_offset[0] + (cx - self._product_drag_start_mouse[0])
            raw_dy = self._product_drag_start_offset[1] + (cy - self._product_drag_start_mouse[1])

            mx1, my1, mx2, my2 = self._mask_box
            mcx = (mx1 + mx2) / 2.0
            mcy = (my1 + my2) / 2.0
            base_cx, base_cy = self._product_base_centers.get(prod_idx, (mcx, mcy))

            cand_cx = base_cx + raw_dx
            cand_cy = base_cy + raw_dy

            # Light center-snap (Product Mask center & auto-layout origin)
            snap_thresh = 10.0
            snap_x = False
            snap_y = False
            if abs(cand_cx - mcx) <= snap_thresh:
                cand_cx = mcx
                snap_x = True
            elif abs(raw_dx) <= snap_thresh:
                cand_cx = base_cx
                snap_x = True

            if abs(cand_cy - mcy) <= snap_thresh:
                cand_cy = mcy
                snap_y = True
            elif abs(raw_dy) <= snap_thresh:
                cand_cy = base_cy
                snap_y = True

            pbox = self._product_boxes.get(prod_idx)
            if pbox is not None:
                pw = max(1, pbox[2] - pbox[0])
                ph = max(1, pbox[3] - pbox[1])
                cand_cx, cand_cy = ImageComposer._clamp_center_to_mask(
                    cand_cx, cand_cy, (pw, ph), self._mask_box
                )

            final_dx = cand_cx - base_cx
            final_dy = cand_cy - base_cy
            self._product_offsets[item_id] = (final_dx, final_dy)
            self._drag_snap = (snap_x, snap_y)
            self._sync_product_moved_ui()
            self._render_dirty = True
            if self._drag_after_id is None:
                self._drag_after_id = self.after(24, self._recompose_cached_sync)
            return

        nx = max(0.0, min(cw, cx + self._drag_offset[0]))
        ny = max(0.0, min(ch, cy + self._drag_offset[1]))

        snap_x = abs(nx - cw / 2.0) <= 14.0
        snap_y = abs(ny - ch / 2.0) <= 14.0
        if snap_x:
            nx = cw / 2.0
        if snap_y:
            ny = ch / 2.0

        self._drag_snap = (snap_x, snap_y)
        if kind == "watermark":
            self._watermark_x = int(round(nx))
            self._watermark_y = int(round(ny))
            self.inspector.set_watermark_pos_display(self._watermark_x, self._watermark_y)
        else:
            self._text_slot_positions[target_id] = (int(round(nx)), int(round(ny)))
            self.inspector.set_text_slot_moved(target_id, True)

        self._render_dirty = True
        if self._drag_after_id is None:
            self._drag_after_id = self.after(28, self._recompose_cached_sync)

    def _on_preview_mouse_up(self, event) -> None:
        if self._drag_target is None:
            return
        if self._drag_after_id is not None:
            try:
                self.after_cancel(self._drag_after_id)
            except Exception:
                pass
            self._drag_after_id = None

        kind, target_id = self._drag_target
        self._drag_target = None
        self._drag_snap = (False, False)

        if kind == "product":
            prod_idx = int(target_id)
            if 0 <= prod_idx < len(self.product_items):
                item_id = self.product_items[prod_idx].item_id
                dx, dy = self._product_offsets.get(item_id, (0.0, 0.0))
                if abs(dx) < 0.5 and abs(dy) < 0.5:
                    self._product_offsets.pop(item_id, None)
            self._sync_product_moved_ui()

        self._recompose_cached_sync()

        if kind == "watermark":
            self._persist_watermark_settings()
            self._save_ui_config()

        if self.current_template:
            px, py = self._preview_event_to_display(event)
            cx, cy = self._preview_event_to_canvas(event)
            hit = self._hit_test_preview(px, py, cx, cy)
            if hit is not None:
                if hit[0] == "product":
                    self._set_preview_cursor("openhand" if IS_MACOS else "fleur")
                else:
                    self._set_preview_cursor("pointinghand" if IS_MACOS else "fleur")
            else:
                self._set_preview_cursor("arrow")

    def _recompose_cached_sync(self) -> None:
        """Instant re-composite using cached transparent products (never invokes background removal)."""
        self._drag_after_id = None
        if not self.current_template or not self.winfo_exists():
            return
        wm_box: List[int] = []
        wm_anchor: List[int] = []
        slot_boxes: Dict[str, Tuple[int, int, int, int]] = {}
        prod_boxes: Dict[int, Tuple[int, int, int, int]] = {}
        base_centers: Dict[int, Tuple[float, float]] = {}
        mask_box_out: List[int] = []
        rendered = self._render_fresh_sync(
            out_slot_boxes=slot_boxes,
            out_watermark_box=wm_box,
            out_product_boxes=prod_boxes,
            out_product_base_centers=base_centers,
            out_mask_box=mask_box_out,
            out_watermark_anchor=wm_anchor,
        )
        if rendered is not None:
            self._last_rendered_image = rendered
            self._watermark_box = wm_box if wm_box else None
            self._watermark_anchor = (wm_anchor[0], wm_anchor[1]) if len(wm_anchor) == 2 else None
            self._slot_boxes = slot_boxes
            self._product_boxes = prod_boxes
            self._product_base_centers = base_centers
            if len(mask_box_out) == 4:
                self._mask_box = (mask_box_out[0], mask_box_out[1], mask_box_out[2], mask_box_out[3])
            self._render_dirty = False
            self._display_preview_image(rendered)

    # ------------------------------------------------------------------
    # AI Text Generation
    # ------------------------------------------------------------------
    def _run_ai_fill(self) -> None:
        if not self.current_template:
            return
        if not self.product_items:
            messagebox.showinfo("Belum Ada Produk", "Tambahkan minimal 1 foto produk terlebih dahulu.", parent=self)
            return

        api_key = self.config_mgr.get_api_key()
        if not api_key:
            messagebox.showwarning(
                "AI Offline",
                "Gemini API Key belum diatur.\nKlik tombol 'API Key' di kanan atas untuk memasukkan key, atau isi teks secara manual.",
                parent=self,
            )
            return

        if self._processed_products:
            target_img = self._processed_products[0].copy()
        else:
            with Image.open(io.BytesIO(self.product_items[0].raw_bytes)) as opened:
                target_img = opened.convert("RGBA")

        slots = self.current_template.get_text_slots()
        model_name = self.config_mgr.get("gemini_model", "gemini-3.5-flash-lite")
        self._set_busy(True, f"AI sedang membaca produk ({model_name})...")

        def worker() -> None:
            try:
                result = self.ai_assistant.analyze_product(
                    api_key=api_key,
                    product_image=target_img,
                    text_slots=slots,
                    model_name=model_name,
                )
                self._ui_queue.put(lambda: self._on_ai_success(result))
            except Exception as exc:
                self._ui_queue.put(lambda err=exc: self._on_ai_error(err))

        threading.Thread(target=worker, daemon=True).start()

    def _on_ai_success(self, result: Dict[str, object]) -> None:
        if not self.winfo_exists():
            return
        brand = str(result.get("brand") or "")
        jenis = str(result.get("jenis_produk") or "")
        dur = float(result.get("duration_sec") or 0.0)
        slots = result.get("slots") if isinstance(result.get("slots"), dict) else {}
        self.inspector.apply_ai_results(brand, jenis, {str(k): str(v) for k, v in slots.items()})
        self._set_busy(False)
        dur_txt = f" ({dur:.1f} dtk)" if dur > 0 else ""
        self._show_toast(f"Teks AI berhasil diisi{dur_txt}")
        self._schedule_render(extract_colors=False, delay_ms=10)

    def _on_ai_error(self, exc: Exception) -> None:
        if not self.winfo_exists():
            return
        self._set_busy(False)
        messagebox.showerror("AI Error", f"Gagal memproses teks AI:\n{exc}", parent=self)

    # ------------------------------------------------------------------
    # Export / Clipboard / Output Folder
    # ------------------------------------------------------------------
    def _render_fresh_sync(
        self,
        out_slot_boxes: Optional[Dict[str, Tuple[int, int, int, int]]] = None,
        out_watermark_box: Optional[List[int]] = None,
        out_product_boxes: Optional[Dict[int, Tuple[int, int, int, int]]] = None,
        out_product_base_centers: Optional[Dict[int, Tuple[float, float]]] = None,
        out_mask_box: Optional[List[int]] = None,
        out_watermark_anchor: Optional[List[int]] = None,
    ) -> Optional[Image.Image]:
        if not self.current_template:
            return None
        return self.composer.compose(
            template=self.current_template,
            products=self._processed_products,
            layout_mode=self.inspector.layout_seg.get(),
            product_scale=float(self.inspector.scale_slider.get()),
            drop_shadow=bool(self.inspector.drop_shadow_var.get()),
            grid_rows=self.inspector.get_grid_rows(),
            recolor_hex=self.inspector.get_solid_color(),
            recolor_mode=self.inspector.get_color_mode(),
            gradient_colors=self.inspector.get_gradient_colors(),
            gradient_direction=self.inspector.get_gradient_direction(),
            text_color_mode=self.inspector.get_text_color_mode(),
            text_values=self.inspector.get_text_values(),
            text_slot_positions=dict(self._text_slot_positions),
            watermark_enabled=bool(self.inspector.watermark_enabled_var.get()),
            watermark_path=self.config_mgr.get("watermark_path", ""),
            watermark_x=self._watermark_x,
            watermark_y=self._watermark_y,
            watermark_opacity=self.inspector.get_watermark_opacity(),
            watermark_scale=self.inspector.get_watermark_scale(),
            out_slot_boxes=out_slot_boxes,
            out_watermark_box=out_watermark_box,
            product_offsets=self._build_product_offsets_list(),
            out_product_boxes=out_product_boxes,
            out_product_base_centers=out_product_base_centers,
            out_mask_box=out_mask_box,
            out_watermark_anchor=out_watermark_anchor,
        )

    def _save_jpg(self) -> None:
        if not self.current_template:
            return
        if not self.product_items:
            messagebox.showinfo("Belum Ada Produk", "Tambahkan minimal 1 foto produk sebelum menyimpan.", parent=self)
            return

        rendered = (
            self._last_rendered_image
            if (not self._render_dirty and self._last_rendered_image is not None)
            else self._render_fresh_sync()
        )
        if rendered is None:
            return

        self._last_rendered_image = rendered
        self._render_dirty = False
        brand = self.inspector.brand_entry.get().strip()
        jenis = self.inspector.jenis_entry.get().strip()

        out_path = build_unique_output_path(
            output_dir=self.output_dir,
            template_name=self.current_template.name,
            brand=brand,
            jenis_produk=jenis,
        )
        rendered.convert("RGB").save(out_path, format="JPEG", quality=92, optimize=True)
        self._show_toast(f"Tersimpan: output/{out_path.name}")

    def _copy_to_clipboard(self) -> None:
        rendered = (
            self._last_rendered_image
            if (not self._render_dirty and self._last_rendered_image is not None)
            else (self._render_fresh_sync() or self._last_rendered_image)
        )
        if rendered is None:
            return
        try:
            copy_image_to_clipboard(rendered)
            if IS_MACOS:
                self._show_toast("Gambar disalin ke Clipboard (Cmd+V)")
            else:
                self._show_toast("Gambar disalin ke Clipboard (Ctrl+V)")
        except Exception as exc:
            messagebox.showerror("Gagal Copy", str(exc), parent=self)

    def _open_output_folder(self) -> None:
        try:
            open_folder(self.output_dir)
        except Exception as exc:
            messagebox.showerror("Gagal Membuka Folder", str(exc), parent=self)
