"""Main application window for Auto Katalog Studio."""

from __future__ import annotations

import base64
from datetime import datetime
import io
import os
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
from PIL import Image, ImageDraw, ImageGrab
from tkinterdnd2 import DND_FILES, DND_TEXT, TkinterDnD

from core.ai_assistant import AIAssistant
from core.bg_remover import BackgroundRemover
from core.color_extractor import extract_dominant_colors
from core.config_manager import ConfigManager
from core.image_composer import (
    ImageComposer,
    build_unique_output_path,
    copy_image_to_clipboard,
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
    """Main desktop GUI inspired by Figma / Canva / CapCut Studio Dark Mode."""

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
        self.bg_remover = BackgroundRemover()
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

        # Watermark interactive drag state
        self._watermark_x: Optional[int] = None
        self._watermark_y: Optional[int] = None
        self._watermark_box: Optional[List[int]] = None
        self._wm_dragging: bool = False
        self._wm_drag_offset: Tuple[float, float] = (0.0, 0.0)
        self._wm_drag_snap: Tuple[bool, bool] = (False, False)
        self._wm_drag_after_id: Optional[str] = None

        # Window setup
        self.title("Auto Katalog Studio")
        self.geometry("1380x860")
        self.minsize(1120, 700)
        self.configure(fg_color=theme.BG_WINDOW)

        self._build_header()
        self._build_workspace()
        self._restore_config()
        self._reload_templates(select_folder=self.config_mgr.get("last_template", ""))
        self._update_ai_status_badge()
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
            height=56,
        )
        self.header.pack(side="top", fill="x")
        self.header.pack_propagate(False)

        # 1px bottom divider line
        ctk.CTkFrame(self, fg_color=theme.BORDER_DIVIDER, height=1, corner_radius=0).pack(
            side="top", fill="x"
        )

        # Left Brand Title
        brand_frame = ctk.CTkFrame(self.header, fg_color="transparent")
        brand_frame.pack(side="left", padx=(16, 20))

        ctk.CTkLabel(
            brand_frame,
            text="◆",
            font=(theme.FONT_FAMILY, 18, "bold"),
            text_color=theme.ACCENT_PRIMARY,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkLabel(
            brand_frame,
            text="Auto Katalog Studio",
            font=(theme.FONT_FAMILY, 16, "bold"),
            text_color=theme.TEXT_PRIMARY,
        ).pack(side="left")

        # Template controls
        tpl_frame = ctk.CTkFrame(self.header, fg_color="transparent")
        tpl_frame.pack(side="left", padx=4)

        ctk.CTkLabel(
            tpl_frame,
            text="Template:",
            font=(theme.FONT_FAMILY, 12),
            text_color=theme.TEXT_SECONDARY,
        ).pack(side="left", padx=(0, 8))

        self.template_menu = ctk.CTkOptionMenu(
            tpl_frame,
            values=["Memuat..."],
            width=215,
            height=34,
            corner_radius=theme.CORNER_BTN_TONAL,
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
            text="+ Template",
            width=106,
            height=34,
            corner_radius=theme.CORNER_BTN_TONAL,
            fg_color=theme.BTN_TONAL_BG,
            hover_color=theme.BTN_TONAL_HOVER,
            text_color=theme.BTN_TONAL_FG,
            font=(theme.FONT_FAMILY, 12, "bold"),
            command=self._open_new_template,
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            tpl_frame,
            text="Edit",
            width=68,
            height=34,
            corner_radius=theme.CORNER_BTN_TONAL,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=(theme.FONT_FAMILY, 12),
            command=self._open_edit_template,
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            tpl_frame,
            text="Duplikat",
            width=84,
            height=34,
            corner_radius=theme.CORNER_BTN_TONAL,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=(theme.FONT_FAMILY, 12),
            command=self._open_duplicate_template,
        ).pack(side="left")

        # Right Status Badges + API Key button
        right_frame = ctk.CTkFrame(self.header, fg_color="transparent")
        right_frame.pack(side="right", padx=16)

        self.status_badge = ctk.CTkLabel(
            right_frame,
            text="● Ready",
            font=(theme.FONT_FAMILY, 11, "bold"),
            fg_color=theme.STATUS_READY_BG,
            text_color=theme.STATUS_READY_FG,
            corner_radius=theme.CORNER_PILL,
            padx=12,
            pady=4,
        )
        self.status_badge.pack(side="right")

        self.ai_badge = ctk.CTkLabel(
            right_frame,
            text="AI Offline",
            font=(theme.FONT_FAMILY, 11, "bold"),
            fg_color=theme.STATUS_OFFLINE_BG,
            text_color=theme.STATUS_OFFLINE_FG,
            corner_radius=theme.CORNER_PILL,
            padx=12,
            pady=4,
        )
        self.ai_badge.pack(side="right", padx=(0, 8))

        ctk.CTkButton(
            right_frame,
            text="🔑 API Key",
            width=92,
            height=32,
            corner_radius=theme.CORNER_BTN_TONAL,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=self._open_api_key_dialog,
        ).pack(side="right", padx=(0, 8))

    def _build_workspace(self) -> None:
        workspace = ctk.CTkFrame(self, fg_color=theme.BG_WINDOW, corner_radius=0)
        workspace.pack(fill="both", expand=True, padx=12, pady=12)

        # Right Inspector Panel
        self.inspector = InspectorPanel(
            workspace,
            on_setting_changed=lambda: self._schedule_render(extract_colors=False, delay_ms=70),
            on_remove_bg_toggled=self._on_remove_bg_toggled,
            on_swatch_selected=self._on_color_selected,
            on_hex_applied=self._on_color_selected,
            on_ai_fill=self._run_ai_fill,
            on_pick_watermark=self._pick_watermark,
            on_watermark_drag_toggled=self._on_watermark_drag_toggled,
            on_watermark_style_changed=self._on_watermark_style_changed,
            on_watermark_style_committed=self._on_watermark_style_committed,
            on_reset_watermark_pos=self._on_reset_watermark_pos,
            on_save_jpg=self._save_jpg,
            on_copy_clipboard=self._copy_to_clipboard,
            on_open_output=self._open_output_folder,
        )
        self.inspector.pack(side="right", fill="y", padx=(12, 0))

        # Left column: Center Canvas Preview + Bottom Thumbnail Strip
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

        # Center Canvas Preview Container
        self.canvas_container = ctk.CTkFrame(
            left_area,
            fg_color=theme.BG_WINDOW,
            corner_radius=theme.CORNER_CARD,
        )
        self.canvas_container.pack(side="top", fill="both", expand=True)
        self.canvas_container.bind("<Configure>", self._on_canvas_container_resize)

        # Soft layered drop shadow + thin frame around preview image
        self.shadow_outer = ctk.CTkFrame(
            self.canvas_container,
            fg_color="#0A0A0B",
            corner_radius=18,
        )
        self.shadow_outer.place(relx=0.5, rely=0.505, anchor="center")

        self.preview_frame = ctk.CTkFrame(
            self.canvas_container,
            fg_color=theme.BG_PANEL,
            border_color=theme.BORDER_DIVIDER,
            border_width=1,
            corner_radius=theme.CORNER_CARD,
        )
        self.preview_frame.place(relx=0.5, rely=0.495, anchor="center")

        self.preview_label = ctk.CTkLabel(
            self.preview_frame,
            text="Menyiapkan kanvas...",
            font=(theme.FONT_FAMILY, 13),
            text_color=theme.TEXT_SECONDARY,
        )
        self.preview_label.pack(padx=3, pady=3)
        self.preview_label.bind("<Motion>", self._on_preview_mouse_move)
        self.preview_label.bind("<ButtonPress-1>", self._on_preview_mouse_down)
        self.preview_label.bind("<B1-Motion>", self._on_preview_mouse_drag)
        self.preview_label.bind("<ButtonRelease-1>", self._on_preview_mouse_up)

        # Drag & drop (files & browser URLs) also supported on center preview canvas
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

        # Toast pill at top-center of canvas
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

        # Non-blocking status notice bar below preview (e.g. hotlink blocked fallback hint)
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

        # Bottom loading / progress overlay bar inside canvas area
        self.loading_overlay = ctk.CTkFrame(
            self.canvas_container,
            fg_color=theme.BG_PANEL,
            border_color=theme.BORDER_SUBTLE,
            border_width=1,
            corner_radius=10,
            height=50,
            width=520,
        )
        self.loading_overlay.pack_propagate(False)

        self.loading_text = ctk.CTkLabel(
            self.loading_overlay,
            text="Memproses gambar...",
            font=(theme.FONT_FAMILY, 11, "bold"),
            text_color=theme.TEXT_PRIMARY,
        )
        self.loading_text.pack(anchor="w", padx=14, pady=(6, 2))

        self.progress_bar = ctk.CTkProgressBar(
            self.loading_overlay,
            mode="indeterminate",
            height=6,
            fg_color=theme.BG_CARD,
            progress_color=theme.BTN_PRIMARY,
        )
        self.progress_bar.pack(fill="x", padx=14, pady=(0, 8))

    def _bind_shortcuts(self) -> None:
        self.bind_all("<Control-v>", lambda _e: self._on_ctrl_v())
        self.bind_all("<Control-V>", lambda _e: self._on_ctrl_v())
        self.bind_all("<Control-s>", lambda _e: self._save_jpg())
        self.bind_all("<Control-S>", lambda _e: self._save_jpg())

    def _on_ctrl_v(self) -> None:
        # Avoid hijacking Ctrl+V if user is pasting text inside an Entry widget
        focused = self.focus_get()
        if focused is not None and "entry" in str(focused).lower():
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

    def _save_ui_config(self) -> None:
        self.config_mgr.set("watermark_enabled", self.inspector.watermark_enabled_var.get(), auto_save=False)
        if not self._get_active_template_watermark_layer():
            self.config_mgr.set("watermark_x", self._watermark_x, auto_save=False)
            self.config_mgr.set("watermark_y", self._watermark_y, auto_save=False)
            self.config_mgr.set("watermark_opacity", self.inspector.get_watermark_opacity(), auto_save=False)
            self.config_mgr.set("watermark_scale", self.inspector.get_watermark_scale(), auto_save=False)
        self.config_mgr.set("auto_remove_bg", self.inspector.remove_bg_var.get(), auto_save=False)
        self.config_mgr.set("drop_shadow", self.inspector.drop_shadow_var.get(), auto_save=False)
        self.config_mgr.set("layout_mode", self.inspector.layout_seg.get(), auto_save=False)
        self.config_mgr.set("product_scale", int(round(self.inspector.scale_slider.get())), auto_save=False)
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
    # API Key & Status Badges
    # ------------------------------------------------------------------
    def _open_api_key_dialog(self) -> None:
        ApiKeyDialog(
            self,
            current_key=self.config_mgr.get("gemini_api_key", ""),
            on_save=self._on_api_key_saved,
        )

    def _on_api_key_saved(self, new_key: str) -> None:
        self.config_mgr.set("gemini_api_key", new_key)
        self._update_ai_status_badge()
        self._show_toast("API Key disimpan" if new_key else "API Key dihapus (AI Offline)")

    def _update_ai_status_badge(self) -> None:
        has_key = bool(self.config_mgr.get_api_key())
        if has_key:
            self.ai_badge.configure(
                text="AI Ready",
                fg_color=theme.STATUS_AI_READY_BG,
                text_color=theme.STATUS_AI_READY_FG,
            )
        else:
            self.ai_badge.configure(
                text="AI Offline",
                fg_color=theme.STATUS_OFFLINE_BG,
                text_color=theme.STATUS_OFFLINE_FG,
            )

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self._is_busy = busy
        if busy:
            self.status_badge.configure(
                text="● Processing...",
                fg_color=theme.STATUS_BUSY_BG,
                text_color=theme.STATUS_BUSY_FG,
            )
            self.loading_text.configure(text=message or "Memproses...")
            self.loading_overlay.place(relx=0.5, rely=0.96, anchor="s")
            self.progress_bar.start()
        else:
            self.status_badge.configure(
                text="● Ready",
                fg_color=theme.STATUS_READY_BG,
                text_color=theme.STATUS_READY_FG,
            )
            self.progress_bar.stop()
            self.loading_overlay.place_forget()

    def _show_toast(self, message: str, duration_ms: int = 2800) -> None:
        if self._toast_after_id is not None:
            try:
                self.after_cancel(self._toast_after_id)
            except Exception:
                pass
        self.toast_label.configure(text=message)
        self.toast_label.place(relx=0.5, rely=0.04, anchor="n")
        self._toast_after_id = self.after(duration_ms, lambda: self.toast_label.place_forget())

    def _show_nonblocking_notice(self, message: str, duration_ms: int = 5500) -> None:
        if self._notice_after_id is not None:
            try:
                self.after_cancel(self._notice_after_id)
            except Exception:
                pass
        self.notice_label.configure(text=message)
        self.notice_label.place(relx=0.5, rely=0.97, anchor="s")
        self._notice_after_id = self.after(duration_ms, lambda: self.notice_label.place_forget())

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

            # 1. Decode base64 data:image/... URIs directly
            for uri in data_uris:
                try:
                    header, b64_part = uri.split(",", 1)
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

            # 2. Download HTTP(S) image URLs with full browser headers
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
        if fail_reasons and not downloaded_paths:
            summary = fail_reasons[0]
            self._show_nonblocking_notice(
                f"Gagal unduh gambar ({summary}). Klik kanan 'Copy Image' di browser lalu tekan Ctrl+V."
            )
        elif fail_reasons:
            summary = fail_reasons[0]
            self._show_nonblocking_notice(
                f"Sebagian URL gagal diunduh ({summary}). Gunakan 'Copy Image' + Ctrl+V jika perlu."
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
            clip = ImageGrab.grabclipboard()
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
            self.thumb_strip.set_items(self.product_items)
            self._schedule_render(extract_colors=False, delay_ms=20)

    def _delete_product_item(self, idx: int) -> None:
        if 0 <= idx < len(self.product_items):
            self.product_items.pop(idx)
            self.thumb_strip.set_items(self.product_items)
            self.inspector.update_grid_info(len(self.product_items))
            self._schedule_render(extract_colors=bool(self.product_items), delay_ms=20)

    def _reset_products(self) -> None:
        self.product_items.clear()
        self._processed_products.clear()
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

    def _on_color_selected(self, hex_code: str) -> None:
        self._active_recolor_hex = hex_code
        self._manual_color_locked = True
        self._schedule_render(extract_colors=False, delay_ms=15)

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

    def _on_watermark_drag_toggled(self, enabled: bool) -> None:
        if not enabled:
            self._wm_dragging = False
            self.preview_label.configure(cursor="arrow")
        else:
            if not self.inspector.watermark_enabled_var.get():
                wm_layer = self._get_active_template_watermark_layer()
                wm_path = self.config_mgr.get("watermark_path", "")
                if (wm_layer and wm_layer.file) or (wm_path and Path(wm_path).exists()):
                    self.inspector.watermark_enabled_var.set(True)
                    self._recompose_cached_sync()
                    return
        self._refresh_scaled_preview()

    def _on_watermark_style_changed(self) -> None:
        wm_layer = self._get_active_template_watermark_layer()
        if wm_layer is not None:
            wm_layer.opacity = self.inspector.get_watermark_opacity()
            wm_layer.scale = self.inspector.get_watermark_scale()
        self._render_dirty = True
        if self._wm_drag_after_id is None:
            self._wm_drag_after_id = self.after(35, self._recompose_cached_sync)

    def _on_watermark_style_committed(self) -> None:
        if self._wm_drag_after_id is not None:
            try:
                self.after_cancel(self._wm_drag_after_id)
            except Exception:
                pass
            self._wm_drag_after_id = None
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
        remove_bg = bool(self.inspector.remove_bg_var.get())
        layout_mode = self.inspector.layout_seg.get()
        grid_rows = self.inspector.get_grid_rows()
        scale_val = float(self.inspector.scale_slider.get())
        drop_shadow = bool(self.inspector.drop_shadow_var.get())
        recolor_hex = self._active_recolor_hex
        text_values = self.inspector.get_text_values()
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

                    rgba_img, _ = self.bg_remover.process_bytes(
                        item.raw_bytes,
                        remove_bg=remove_bg,
                        status_cb=status_update,
                    )
                    processed.append(rgba_img)

                if seq != self._render_seq:
                    return

                extracted_colors: Optional[List[str]] = None
                active_hex = recolor_hex
                if processed and extract_colors:
                    extracted_colors = extract_dominant_colors(processed, num_colors=5)
                    if should_extract and extracted_colors:
                        active_hex = extracted_colors[0]

                self._ui_queue.put(
                    lambda: self._update_loading_msg("Menyusun Dynamic Layer & teks...")
                    if seq == self._render_seq
                    else None
                )

                wm_box: List[int] = []
                rendered = self.composer.compose(
                    template=template,
                    products=processed,
                    layout_mode=layout_mode,
                    product_scale=scale_val,
                    drop_shadow=drop_shadow,
                    grid_rows=grid_rows,
                    recolor_hex=active_hex,
                    text_values=text_values,
                    watermark_enabled=wm_enabled,
                    watermark_path=wm_path,
                    watermark_x=wm_x,
                    watermark_y=wm_y,
                    watermark_opacity=wm_opacity,
                    watermark_scale=wm_scale,
                    out_watermark_box=wm_box,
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
    ) -> None:
        if seq != self._render_seq or not self.winfo_exists():
            return

        self._processed_products = processed
        self._last_rendered_image = rendered
        self._watermark_box = wm_box
        self._render_dirty = False

        if extracted_colors:
            select_first = not self._manual_color_locked
            self.inspector.set_swatches(extracted_colors, select_first=select_first)
            if select_first:
                self._active_recolor_hex = active_hex

        self._display_preview_image(rendered)
        self._set_busy(False)
        self._save_ui_config()

    def _on_render_error(self, seq: int, exc: Exception) -> None:
        if seq != self._render_seq or not self.winfo_exists():
            return
        self._set_busy(False)
        messagebox.showerror("Gagal Memproses Gambar", str(exc), parent=self)

    # ------------------------------------------------------------------
    # Preview Canvas Scaling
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

        # Convert physical container dimensions to logical CTk units with clean padding
        avail_w_px = max(220, self.canvas_container.winfo_width() - 56)
        avail_h_px = max(220, self.canvas_container.winfo_height() - 64)
        avail_w = avail_w_px / scaling
        avail_h = avail_h_px / scaling

        iw, ih = image.size
        scale = min(avail_w / float(iw), avail_h / float(ih))
        disp_w = max(120, int(round(iw * scale)))
        disp_h = max(120, int(round(ih * scale)))

        # Resize image at physical DPI pixel resolution for sharp 1:1 non-clipped display
        phys_w = max(120, int(round(disp_w * scaling)))
        phys_h = max(120, int(round(disp_h * scaling)))
        thumb = image.resize((phys_w, phys_h), Image.Resampling.LANCZOS)

        # Draw non-destructive watermark drag guides ONLY on the preview display copy
        if (
            self.inspector.watermark_drag_var.get()
            and self.inspector.watermark_enabled_var.get()
            and self._watermark_box is not None
        ):
            thumb = self._draw_watermark_guides(thumb, (iw, ih), (phys_w, phys_h))

        self._preview_ctk_image = ctk.CTkImage(
            light_image=thumb,
            dark_image=thumb,
            size=(disp_w, disp_h),
        )
        self.preview_label.configure(image=self._preview_ctk_image, text="")

        # Size shadow frame cleanly behind preview frame without exceeding container bounds
        self.shadow_outer.configure(width=disp_w + 16, height=disp_h + 16)

    def _draw_watermark_guides(
        self,
        thumb: Image.Image,
        canvas_size: Tuple[int, int],
        phys_size: Tuple[int, int],
    ) -> Image.Image:
        out = thumb.copy()
        draw = ImageDraw.Draw(out)
        cw, ch = canvas_size
        pw, ph = phys_size
        sx = pw / float(cw)
        sy = ph / float(ch)

        if self._watermark_box:
            bx1, by1, bx2, by2 = self._watermark_box
            rx1, ry1, rx2, ry2 = int(bx1 * sx), int(by1 * sy), int(bx2 * sx), int(by2 * sy)
            # Dashed outline around watermark
            step = 10
            for x in range(rx1, rx2, step * 2):
                draw.line([(x, ry1), (min(rx2, x + step), ry1)], fill=(59, 130, 246, 255), width=2)
                draw.line([(x, ry2), (min(rx2, x + step), ry2)], fill=(59, 130, 246, 255), width=2)
            for y in range(ry1, ry2, step * 2):
                draw.line([(rx1, y), (rx1, min(ry2, y + step))], fill=(59, 130, 246, 255), width=2)
                draw.line([(rx2, y), (rx2, min(ry2, y + step))], fill=(59, 130, 246, 255), width=2)

            cx = (rx1 + rx2) // 2
            cy = (ry1 + ry2) // 2
            snap_x, snap_y = self._wm_drag_snap
            col_x = (16, 185, 129, 255) if snap_x else (59, 130, 246, 220)
            col_y = (16, 185, 129, 255) if snap_y else (59, 130, 246, 220)
            if self._wm_dragging:
                draw.line([(cx, 0), (cx, ph)], fill=col_x, width=1)
                draw.line([(0, cy), (pw, cy)], fill=col_y, width=1)
            draw.ellipse((cx - 4, cy - 4, cx + 4, cy + 4), fill=(59, 130, 246, 255))
        return out

    # ------------------------------------------------------------------
    # Interactive Watermark Drag on Main Preview
    # ------------------------------------------------------------------
    def _can_drag_watermark(self) -> bool:
        if not (
            self.current_template
            and self.inspector.watermark_drag_var.get()
            and self.inspector.watermark_enabled_var.get()
        ):
            return False
        wm_layer = self._get_active_template_watermark_layer()
        if wm_layer is not None:
            resolved = self.template_mgr.resolve_layer_file(self.current_template, wm_layer)
            return bool(resolved and resolved.exists())
        wm_path = self.config_mgr.get("watermark_path", "")
        return bool(wm_path and Path(wm_path).exists())

    def _preview_event_to_canvas(self, ex: float, ey: float) -> Tuple[float, float]:
        assert self.current_template is not None
        lw = max(1, self.preview_label.winfo_width())
        lh = max(1, self.preview_label.winfo_height())
        cw = float(self.current_template.canvas_width or 1080)
        ch = float(self.current_template.canvas_height or 1080)
        return (ex * (cw / lw), ey * (ch / lh))

    def _on_preview_mouse_move(self, _event) -> None:
        if self._wm_dragging:
            return
        self.preview_label.configure(cursor="fleur" if self._can_drag_watermark() else "arrow")

    def _on_preview_mouse_down(self, event) -> None:
        if not self._can_drag_watermark():
            return
        assert self.current_template is not None
        cw = int(self.current_template.canvas_width or 1080)
        ch = int(self.current_template.canvas_height or 1080)
        cx, cy = self._preview_event_to_canvas(event.x, event.y)

        if self._watermark_x is not None and self._watermark_y is not None:
            cur_wx, cur_wy = float(self._watermark_x), float(self._watermark_y)
        elif self._watermark_box:
            bx1, by1, bx2, by2 = self._watermark_box
            cur_wx, cur_wy = (bx1 + bx2) / 2.0, (by1 + by2) / 2.0
        else:
            cur_wx, cur_wy = cw / 2.0, ch / 2.0

        self._wm_dragging = True
        self._wm_drag_offset = (cur_wx - cx, cur_wy - cy)
        self._wm_drag_snap = (False, False)
        self.preview_label.configure(cursor="fleur")

    def _on_preview_mouse_drag(self, event) -> None:
        if not self._wm_dragging or not self.current_template:
            return
        cw = float(self.current_template.canvas_width or 1080)
        ch = float(self.current_template.canvas_height or 1080)
        cx, cy = self._preview_event_to_canvas(event.x, event.y)

        nx = max(0.0, min(cw, cx + self._wm_drag_offset[0]))
        ny = max(0.0, min(ch, cy + self._wm_drag_offset[1]))

        snap_x = abs(nx - cw / 2.0) <= 14.0
        snap_y = abs(ny - ch / 2.0) <= 14.0
        if snap_x:
            nx = cw / 2.0
        if snap_y:
            ny = ch / 2.0

        self._wm_drag_snap = (snap_x, snap_y)
        self._watermark_x = int(round(nx))
        self._watermark_y = int(round(ny))
        self._render_dirty = True
        self.inspector.set_watermark_pos_display(self._watermark_x, self._watermark_y)

        if self._wm_drag_after_id is None:
            self._wm_drag_after_id = self.after(35, self._recompose_cached_sync)

    def _on_preview_mouse_up(self, _event) -> None:
        if not self._wm_dragging:
            return
        if self._wm_drag_after_id is not None:
            try:
                self.after_cancel(self._wm_drag_after_id)
            except Exception:
                pass
            self._wm_drag_after_id = None

        self._wm_dragging = False
        self._wm_drag_snap = (False, False)
        self.preview_label.configure(cursor="fleur" if self._can_drag_watermark() else "arrow")
        self._recompose_cached_sync()
        self._persist_watermark_settings()
        self._save_ui_config()

    def _recompose_cached_sync(self) -> None:
        """Instant re-composite using cached transparent products (never invokes rembg)."""
        self._wm_drag_after_id = None
        if not self.current_template or not self.winfo_exists():
            return
        wm_box: List[int] = []
        rendered = self._render_fresh_sync(out_watermark_box=wm_box)
        if rendered is not None:
            self._last_rendered_image = rendered
            self._watermark_box = wm_box if wm_box else None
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
                "Gemini API Key belum diatur.\nKlik tombol '🔑 API Key' di header untuk memasukkan key, atau isi teks secara manual.",
                parent=self,
            )
            return

        # Use processed transparent image if available, otherwise raw first item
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
        self._show_toast(f"Teks AI berhasil diisi{dur_txt} — siap diedit atau simpan")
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
        out_watermark_box: Optional[List[int]] = None,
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
            recolor_hex=self._active_recolor_hex,
            text_values=self.inspector.get_text_values(),
            watermark_enabled=bool(self.inspector.watermark_enabled_var.get()),
            watermark_path=self.config_mgr.get("watermark_path", ""),
            watermark_x=self._watermark_x,
            watermark_y=self._watermark_y,
            watermark_opacity=self.inspector.get_watermark_opacity(),
            watermark_scale=self.inspector.get_watermark_scale(),
            out_watermark_box=out_watermark_box,
        )

    def _save_jpg(self) -> None:
        if not self.current_template:
            return
        if not self.product_items:
            messagebox.showinfo("Belum Ada Produk", "Tambahkan minimal 1 foto produk sebelum menyimpan.", parent=self)
            return

        rendered = self._last_rendered_image if (not self._render_dirty and self._last_rendered_image is not None) else self._render_fresh_sync()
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
        rendered = self._last_rendered_image if (not self._render_dirty and self._last_rendered_image is not None) else (self._render_fresh_sync() or self._last_rendered_image)
        if rendered is None:
            return
        try:
            copy_image_to_clipboard(rendered)
            self._show_toast("Gambar disalin ke Clipboard (Ctrl+V di WhatsApp/Canva/dll)")
        except Exception as exc:
            messagebox.showerror("Gagal Copy", str(exc), parent=self)

    def _open_output_folder(self) -> None:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(self.output_dir))
        except Exception as exc:
            messagebox.showerror("Gagal Membuka Folder", str(exc), parent=self)
