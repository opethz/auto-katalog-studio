"""Compact Bottom Thumbnail Strip with Drag & Drop, reordering, paste, file picker, and reset."""

from __future__ import annotations

from dataclasses import dataclass
import html
from pathlib import Path
import re
from typing import Callable, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

import customtkinter as ctk
from PIL import Image
from tkinterdnd2 import DND_FILES, DND_TEXT

from core.platform_utils import shortcut_modifier_label
from ui import theme

_IMAGE_EXT_RE = re.compile(r"\.(?:png|jpe?g|webp|avif|bmp|gif)(?:\?|$|#)", re.IGNORECASE)


def _resolve_google_or_direct_url(raw_url: str) -> Tuple[str, str]:
    """Return (resolved_image_url, referer_url). Extracts imgurl & imgrefurl from Google Images redirects."""
    cleaned = html.unescape(raw_url).strip().strip("\"'<>")
    parsed = urlparse(cleaned)
    qs = parse_qs(parsed.query)
    if "imgurl" in qs and qs["imgurl"]:
        img_url = unquote(qs["imgurl"][0]).strip()
        if "%3A%2F%2F" in img_url or "%2f%2f" in img_url.lower():
            img_url = unquote(img_url).strip()
        ref_url = ""
        if "imgrefurl" in qs and qs["imgrefurl"]:
            ref_url = unquote(qs["imgrefurl"][0]).strip()
        return img_url, ref_url
    return cleaned, ""


def parse_dnd_payload(
    raw_data: str,
    tk_obj,
) -> Tuple[List[str], List[Tuple[str, str]], List[str]]:
    """
    Parse DND_FILES / DND_TEXT payload into:
      (local_file_paths, [(image_url, referer_url), ...], [data_uri, ...])
    """
    raw = (raw_data or "").strip()
    if not raw:
        return [], [], []

    local_paths: List[str] = []
    url_items: List[Tuple[str, str]] = []
    seen_urls = set()
    data_uris: List[str] = []

    def add_url_candidate(raw_u: str, prefer_front: bool = False) -> None:
        img_u, ref_u = _resolve_google_or_direct_url(raw_u)
        if not img_u.lower().startswith(("http://", "https://")):
            return
        if img_u in seen_urls:
            return
        seen_urls.add(img_u)
        if prefer_front:
            url_items.insert(0, (img_u, ref_u))
        else:
            url_items.append((img_u, ref_u))

    # 1. Extract data:image/...;base64,... URIs directly
    for m in re.findall(r"data:image/[a-zA-Z0-9.+-]+;base64,[A-Za-z0-9+/=\s]+", raw, flags=re.IGNORECASE):
        compact = re.sub(r"\s+", "", m)
        if compact not in data_uris:
            data_uris.append(compact)

    # 2. Extract HTML <img src="..."> (both http/https and data:image)
    for src in re.findall(r'<img[^>]+src\s*=\s*["\']([^"\']+)["\']', raw, flags=re.IGNORECASE):
        src_clean = html.unescape(src).strip()
        if src_clean.lower().startswith("data:image/"):
            compact = re.sub(r"\s+", "", src_clean)
            if compact not in data_uris:
                data_uris.append(compact)
        elif src_clean.lower().startswith(("http://", "https://")):
            add_url_candidate(src_clean, prefer_front=True)

    # 3. Try Tk splitlist for local files or quoted strings
    try:
        tokens = list(tk_obj.splitlist(raw))
    except Exception:
        tokens = [p.strip() for p in raw.splitlines() if p.strip()]

    for tok in tokens:
        t = tok.strip().strip("{}\"'")
        if not t:
            continue
        if t.lower().startswith("file://"):
            parsed = urlparse(t)
            candidate = unquote(parsed.path)
            if len(candidate) > 2 and candidate[0] == "/" and candidate[2] == ":":
                candidate = candidate[1:]
            if Path(candidate).is_file():
                if candidate not in local_paths:
                    local_paths.append(candidate)
                continue
        if Path(t).is_file():
            if t not in local_paths:
                local_paths.append(t)

    # 4. Extract http/https URLs across multi-line text and score best image candidate first
    raw_urls = re.findall(r'https?://[^\s<>"\'{}]+', raw, flags=re.IGNORECASE)
    for match in raw_urls:
        cleaned = match.rstrip(".,;)")
        add_url_candidate(cleaned, prefer_front=False)

    def url_score(item: Tuple[str, str]) -> int:
        u, ref = item
        s = 0
        if _IMAGE_EXT_RE.search(u):
            s += 4
        if ref:
            s += 5
        if "google.com/url" in u.lower() or "google.com/imgres" in u.lower():
            s -= 3
        return -s

    url_items.sort(key=url_score)
    return local_paths, url_items, data_uris


@dataclass
class ProductItem:
    item_id: str
    display_name: str
    raw_bytes: bytes
    source_path: Optional[str] = None
    thumb_ctk: Optional[ctk.CTkImage] = None


class ThumbnailStrip(ctk.CTkFrame):
    """Sleek bottom strip displaying uploaded/pasted product photos and Dropzone."""

    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        on_add_files: Callable[[], None],
        on_paste: Callable[[], None],
        on_reset: Callable[[], None],
        on_drop_files: Callable[[List[str]], None],
        on_drop_urls: Optional[Callable[[List[Tuple[str, str]], List[str], str], None]] = None,
        on_move_item: Callable[[int, int], None] = lambda _a, _b: None,
        on_delete_item: Callable[[int], None] = lambda _i: None,
    ) -> None:
        super().__init__(
            parent,
            fg_color=theme.BG_PANEL,
            border_color=theme.BORDER_DIVIDER,
            border_width=1,
            corner_radius=theme.CORNER_CARD,
            height=144,
        )
        self.pack_propagate(False)

        self.on_add_files = on_add_files
        self.on_paste = on_paste
        self.on_reset = on_reset
        self.on_drop_files = on_drop_files
        self.on_drop_urls = on_drop_urls
        self.on_move_item = on_move_item
        self.on_delete_item = on_delete_item

        # Top toolbar inside the strip (uniform 8px/12px spacing)
        toolbar = ctk.CTkFrame(self, fg_color="transparent", height=30)
        toolbar.pack(fill="x", padx=12, pady=(8, 6))

        self.title_label = ctk.CTkLabel(
            toolbar,
            text="Foto Produk",
            font=(theme.FONT_FAMILY, 12, "bold"),
            text_color=theme.TEXT_PRIMARY,
        )
        self.title_label.pack(side="left")

        self.count_badge = ctk.CTkLabel(
            toolbar,
            text="0 foto",
            font=(theme.FONT_FAMILY, 10, "bold"),
            text_color=theme.TEXT_SECONDARY,
            fg_color=theme.BG_CARD,
            corner_radius=10,
            padx=9,
            pady=2,
        )
        self.count_badge.pack(side="left", padx=(8, 0))

        # Consistent right action buttons (+ Pilih File, Paste, Reset)
        ctk.CTkButton(
            toolbar,
            text="Reset",
            width=74,
            height=28,
            corner_radius=8,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_DANGER_HOVER,
            border_color=theme.BORDER_SUBTLE,
            border_width=1,
            text_color=theme.TEXT_SECONDARY,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=self.on_reset,
        ).pack(side="right", padx=(8, 0))

        ctk.CTkButton(
            toolbar,
            text="Paste",
            width=78,
            height=28,
            corner_radius=8,
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            border_color=theme.BORDER_SUBTLE,
            border_width=1,
            text_color=theme.TEXT_SECONDARY,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=self.on_paste,
        ).pack(side="right", padx=(8, 0))

        ctk.CTkButton(
            toolbar,
            text="+ Pilih File",
            width=96,
            height=28,
            corner_radius=8,
            fg_color=theme.BTN_TONAL_BG,
            hover_color=theme.BTN_TONAL_HOVER,
            text_color=theme.BTN_TONAL_FG,
            font=(theme.FONT_FAMILY, 11, "bold"),
            command=self.on_add_files,
        ).pack(side="right")

        # Dropzone + horizontal scroll list
        self.scroll_frame = ctk.CTkScrollableFrame(
            self,
            orientation="horizontal",
            fg_color=theme.BG_INPUT,
            border_color=theme.BORDER_SUBTLE,
            border_width=1,
            corner_radius=theme.CORNER_ITEM,
            height=86,
            scrollbar_button_color=theme.SCROLLBAR_BTN,
            scrollbar_button_hover_color=theme.SCROLLBAR_BTN_HOVER,
        )
        self.scroll_frame.pack(fill="both", expand=True, padx=12, pady=(0, 8))

        self.empty_hint = ctk.CTkLabel(
            self.scroll_frame,
            text=f"Seret foto produk ke sini atau tekan {shortcut_modifier_label()}+V",
            font=(theme.FONT_FAMILY, 11),
            text_color=theme.TEXT_MUTED,
        )

        # Register Drag & Drop (local files + browser URL text) on strip and scroll container
        for target in (self, self.scroll_frame):
            try:
                target.drop_target_register(DND_FILES, DND_TEXT)
                target.dnd_bind("<<Drop>>", self._handle_drop)
            except Exception:
                try:
                    target.drop_target_register(DND_FILES)
                    target.dnd_bind("<<Drop>>", self._handle_drop)
                except Exception:
                    pass

        self.set_items([])

    def _handle_drop(self, event) -> None:
        raw = getattr(event, "data", "") or ""
        local_paths, url_items, data_uris = parse_dnd_payload(raw, self.tk)
        if local_paths:
            self.on_drop_files(local_paths)
        elif (url_items or data_uris) and self.on_drop_urls:
            self.on_drop_urls(url_items, data_uris, raw)

    @staticmethod
    def make_thumb_ctk(pil_img: Image.Image) -> ctk.CTkImage:
        thumb = pil_img.convert("RGBA").copy()
        thumb.thumbnail((56, 56), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (56, 56), (22, 23, 25, 255))
        px = (56 - thumb.width) // 2
        py = (56 - thumb.height) // 2
        canvas.alpha_composite(thumb, (px, py))
        return ctk.CTkImage(light_image=canvas, dark_image=canvas, size=(48, 48))

    def set_items(self, items: List[ProductItem]) -> None:
        for child in self.scroll_frame.winfo_children():
            if child is not self.empty_hint:
                child.destroy()

        n = len(items)
        self.count_badge.configure(text=f"{n} foto")

        if n == 0:
            self.empty_hint.pack(padx=20, pady=24)
            return

        self.empty_hint.pack_forget()
        for idx, item in enumerate(items):
            card = ctk.CTkFrame(
                self.scroll_frame,
                fg_color=theme.BG_CARD,
                border_color=theme.BORDER_CARD,
                border_width=1,
                corner_radius=theme.CORNER_ITEM,
                width=116,
                height=82,
            )
            card.pack(side="left", padx=(0 if idx == 0 else 8, 0), pady=2)
            card.pack_propagate(False)

            top_row = ctk.CTkFrame(card, fg_color="transparent")
            top_row.pack(fill="x", padx=5, pady=(3, 0))

            ctk.CTkLabel(
                top_row,
                text=f"#{idx + 1}",
                font=(theme.FONT_FAMILY, 9, "bold"),
                text_color=theme.TEXT_SECONDARY,
            ).pack(side="left", padx=(2, 0))

            ctk.CTkButton(
                top_row,
                text="✕",
                width=18,
                height=16,
                corner_radius=4,
                fg_color="transparent",
                hover_color=theme.BTN_DANGER_HOVER,
                text_color=theme.TEXT_SECONDARY,
                font=(theme.FONT_FAMILY, 9, "bold"),
                command=lambda i=idx: self.on_delete_item(i),
            ).pack(side="right")

            ctk.CTkButton(
                top_row,
                text="▶",
                width=18,
                height=16,
                corner_radius=4,
                fg_color="transparent",
                hover_color=theme.BG_CARD_HOVER,
                text_color=theme.TEXT_SECONDARY if idx < n - 1 else theme.TEXT_MUTED,
                font=(theme.FONT_FAMILY, 8),
                state="normal" if idx < n - 1 else "disabled",
                command=lambda i=idx: self.on_move_item(i, i + 1),
            ).pack(side="right", padx=(0, 1))

            ctk.CTkButton(
                top_row,
                text="◀",
                width=18,
                height=16,
                corner_radius=4,
                fg_color="transparent",
                hover_color=theme.BG_CARD_HOVER,
                text_color=theme.TEXT_SECONDARY if idx > 0 else theme.TEXT_MUTED,
                font=(theme.FONT_FAMILY, 8),
                state="normal" if idx > 0 else "disabled",
                command=lambda i=idx: self.on_move_item(i, i - 1),
            ).pack(side="right", padx=(0, 1))

            if item.thumb_ctk is not None:
                ctk.CTkLabel(card, image=item.thumb_ctk, text="").pack(pady=(0, 0))

            short_name = item.display_name
            if len(short_name) > 14:
                short_name = short_name[:11] + "..."
            ctk.CTkLabel(
                card,
                text=short_name,
                font=(theme.FONT_FAMILY, 9),
                text_color=theme.TEXT_MUTED,
            ).pack(pady=(0, 2))
