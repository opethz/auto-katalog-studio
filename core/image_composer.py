"""Dynamic layer composition, product layout, watermark, text rendering, JPG export, and clipboard."""

from __future__ import annotations

import ctypes
import io
import math
import os
import re
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from core.color_extractor import get_auto_contrast_text_color, hex_to_rgb
from core.template_manager import LayerConfig, TemplateConfig, TemplateManager


FONTS_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"


def _find_font_candidates(bold: bool = False) -> List[str]:
    candidates: List[str] = []

    # 1. Prioritize Product Sans from assets/fonts/
    if FONTS_DIR.exists():
        preferred = (
            ["ProductSans-Bold.ttf", "product-sans-bold.ttf", "Product Sans Bold.ttf"]
            if bold
            else ["ProductSans-Regular.ttf", "product-sans-regular.ttf", "Product Sans Regular.ttf"]
        )
        for name in preferred:
            p = FONTS_DIR / name
            if p.exists():
                candidates.append(str(p))

        for ttf in sorted(FONTS_DIR.glob("*.ttf")):
            lname = ttf.name.lower()
            if "product" in lname:
                if bold and "bold" in lname and "italic" not in lname and str(ttf) not in candidates:
                    candidates.append(str(ttf))
                elif not bold and "regular" in lname and str(ttf) not in candidates:
                    candidates.append(str(ttf))

    # 2. Fallback to Windows sans-serif fonts
    win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    win_names = (
        ["segoeuib.ttf", "arialbd.ttf", "calibrib.ttf", "verdanab.ttf"]
        if bold
        else ["segoeui.ttf", "arial.ttf", "calibri.ttf", "verdana.ttf"]
    )
    for name in win_names:
        p = win_fonts / name
        if p.exists():
            candidates.append(str(p))

    return candidates


def load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    font_size = max(8, int(size))
    for font_path in _find_font_candidates(bold=bold):
        try:
            return ImageFont.truetype(font_path, font_size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=font_size)
    except TypeError:
        return ImageFont.load_default()


def sanitize_filename_part(value: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "", (value or "").strip())
    cleaned = re.sub(r"\s+", "_", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned)
    return cleaned.strip("._ ")


def build_unique_output_path(
    output_dir: Path,
    template_name: str,
    brand: str,
    jenis_produk: str,
) -> Path:
    """
    Build <NamaTemplate>_<Brand>_<JenisProduk>.jpg (omitting Brand if empty),
    cleaning illegal Windows chars and appending _2, _3, ... if file exists.
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    parts = [sanitize_filename_part(template_name) or "Katalog"]
    brand_clean = sanitize_filename_part(brand)
    jenis_clean = sanitize_filename_part(jenis_produk)

    if brand_clean:
        parts.append(brand_clean)
    if jenis_clean:
        parts.append(jenis_clean)
    if not brand_clean and not jenis_clean:
        parts.append("Produk")

    stem = "_".join(parts)
    candidate = output_dir / f"{stem}.jpg"
    if not candidate.exists():
        return candidate

    counter = 2
    while True:
        candidate = output_dir / f"{stem}_{counter}.jpg"
        if not candidate.exists():
            return candidate
        counter += 1


def copy_image_to_clipboard(image: Image.Image) -> None:
    """Copy a PIL Image to the Windows clipboard as CF_DIB using ctypes."""
    if os.name != "nt":
        raise RuntimeError("Clipboard gambar hanya didukung di Windows.")

    buf = io.BytesIO()
    image.convert("RGB").save(buf, format="BMP")
    dib_data = buf.getvalue()[14:]  # Strip 14-byte BITMAPFILEHEADER

    CF_DIB = 8
    GMEM_MOVEABLE = 0x0002

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = ctypes.c_bool
    kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    user32.OpenClipboard.restype = ctypes.c_bool
    user32.EmptyClipboard.restype = ctypes.c_bool
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p
    user32.CloseClipboard.restype = ctypes.c_bool

    h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(dib_data))
    if not h_mem:
        raise MemoryError("Gagal mengalokasikan memori clipboard.")

    p_mem = kernel32.GlobalLock(h_mem)
    if not p_mem:
        kernel32.GlobalFree(h_mem)
        raise MemoryError("Gagal mengunci memori clipboard.")

    try:
        ctypes.memmove(p_mem, dib_data, len(dib_data))
    finally:
        kernel32.GlobalUnlock(h_mem)

    if not user32.OpenClipboard(None):
        kernel32.GlobalFree(h_mem)
        raise RuntimeError("Gagal membuka clipboard Windows.")

    try:
        user32.EmptyClipboard()
        res = user32.SetClipboardData(CF_DIB, h_mem)
        if not res:
            kernel32.GlobalFree(h_mem)
            raise RuntimeError("Gagal menyalin gambar ke clipboard.")
    finally:
        user32.CloseClipboard()


class ImageComposer:
    """Renders a Dynamic Layer Template with products, recolor, watermark, and text."""

    def __init__(self, template_manager: TemplateManager) -> None:
        self.template_manager = template_manager

    def _load_layer_rgba(
        self,
        template: TemplateConfig,
        layer: LayerConfig,
        target_size: Tuple[int, int],
    ) -> Optional[Image.Image]:
        file_path = self.template_manager.resolve_layer_file(template, layer)
        if not file_path or not file_path.exists():
            return None
        with Image.open(file_path) as opened:
            img = opened.convert("RGBA")
        if img.size != target_size:
            img = img.resize(target_size, Image.Resampling.LANCZOS)
        return img

    def _compute_product_mask_box(
        self,
        template: TemplateConfig,
        canvas_size: Tuple[int, int],
    ) -> Tuple[int, int, int, int]:
        """Compute union bounding box of Product Mask layer(s), or sensible padded fallback."""
        w, h = canvas_size
        boxes: List[Tuple[int, int, int, int]] = []
        for layer in template.layers:
            if layer.role == "Product Mask" and layer.visible:
                mask_img = self._load_layer_rgba(template, layer, canvas_size)
                if mask_img is not None:
                    alpha = np.asarray(mask_img.getchannel("A"), dtype=np.uint8)
                    ys, xs = np.where(alpha > 10)
                    if len(xs) > 0 and len(ys) > 0:
                        boxes.append((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))

        if not boxes:
            return (int(w * 0.08), int(h * 0.12), int(w * 0.92), int(h * 0.88))

        x1 = min(b[0] for b in boxes)
        y1 = min(b[1] for b in boxes)
        x2 = max(b[2] for b in boxes)
        y2 = max(b[3] for b in boxes)
        return (x1, y1, max(x1 + 10, x2), max(y1 + 10, y2))

    @staticmethod
    def _recolor_layer(img: Image.Image, hex_color: str) -> Image.Image:
        """Apply exact target RGB to non-transparent pixels while preserving original alpha."""
        r, g, b = hex_to_rgb(hex_color)
        arr = np.asarray(img.convert("RGBA"), dtype=np.uint8).copy()
        arr[:, :, 0] = r
        arr[:, :, 1] = g
        arr[:, :, 2] = b
        return Image.fromarray(arr, mode="RGBA")

    @staticmethod
    def _fit_proportional(src_size: Tuple[int, int], target_box: Tuple[float, float]) -> Tuple[int, int]:
        sw, sh = max(1, src_size[0]), max(1, src_size[1])
        tw, th = max(1.0, float(target_box[0])), max(1.0, float(target_box[1]))
        ratio = min(tw / sw, th / sh)
        return (max(1, int(round(sw * ratio))), max(1, int(round(sh * ratio))))

    @staticmethod
    def _paste_with_optional_shadow(
        layer_canvas: Image.Image,
        prod_img: Image.Image,
        center_xy: Tuple[float, float],
        drop_shadow: bool,
    ) -> None:
        pw, ph = prod_img.size
        cx, cy = center_xy
        px = int(round(cx - pw / 2.0))
        py = int(round(cy - ph / 2.0))

        if drop_shadow:
            pad = 42
            offset_x, offset_y = 0, 14
            shadow_buf = Image.new("RGBA", (pw + pad * 2, ph + pad * 2), (0, 0, 0, 0))
            alpha = prod_img.getchannel("A")
            shadow_alpha = alpha.point(lambda a: int(a * 0.28))
            black_sil = Image.new("RGBA", (pw, ph), (0, 0, 0, 255))
            black_sil.putalpha(shadow_alpha)
            shadow_buf.paste(black_sil, (pad + offset_x, pad + offset_y))
            shadow_buf = shadow_buf.filter(ImageFilter.GaussianBlur(radius=16))
            layer_canvas.alpha_composite(shadow_buf, (px - pad, py - pad))

        # Safe paste within canvas bounds via temporary alpha composite crop if partially outside
        cw, ch = layer_canvas.size
        if px >= 0 and py >= 0 and px + pw <= cw and py + ph <= ch:
            layer_canvas.alpha_composite(prod_img, (px, py))
        else:
            temp = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
            temp.paste(prod_img, (px, py))
            layer_canvas.alpha_composite(temp)

    @classmethod
    def compute_grid_layout(
        cls,
        n: int,
        mask_box: Tuple[int, int, int, int],
        products: Sequence[Image.Image] = (),
        grid_rows: Optional[int] = None,
    ) -> Tuple[int, int, List[int]]:
        """
        Compute (rows, cols, row_counts) for Grid mode.
        - If grid_rows is None (< 1), automatically chooses optimal cols <= min(8, n).
        - If grid_rows >= 1, uses rows = min(grid_rows, n), cols = ceil(n / rows),
          ensuring no empty trailing rows while centering any shorter last row.
        """
        if n <= 0:
            return (0, 0, [])
        if n == 1:
            return (1, 1, [1])

        mx1, my1, mx2, my2 = mask_box
        mw = float(max(20, mx2 - mx1))
        mh = float(max(20, my2 - my1))
        gap = max(8.0, min(mw, mh) * 0.03)

        if grid_rows is not None and int(grid_rows) >= 1:
            rows = min(int(grid_rows), n)
            cols = math.ceil(n / rows)
            # If greedy cols fill leaves an empty bottom row, distribute evenly across all active rows
            if (rows - 1) * cols >= n:
                base, rem = divmod(n, rows)
                row_counts = [base + 1] * rem + [base] * (rows - rem)
            else:
                full_rows = rows - 1
                last_count = n - full_rows * cols
                row_counts = [cols] * full_rows + [last_count]
            return (rows, cols, row_counts)

        max_cols = min(8, n)
        best_cols = 1
        best_score = -1.0
        for c in range(1, max_cols + 1):
            r = math.ceil(n / c)
            cw = (mw - gap * (c - 1)) / c
            ch = (mh - gap * (r - 1)) / r
            if cw <= 10 or ch <= 10:
                continue
            total_area = 0.0
            if products:
                for p in products:
                    fw, fh = cls._fit_proportional(p.size, (cw * 0.85, ch * 0.85))
                    total_area += fw * fh
            else:
                total_area = n * min(cw, ch) ** 2
            if total_area > best_score:
                best_score = total_area
                best_cols = c

        cols = best_cols
        rows = math.ceil(n / cols)
        row_counts = [cols] * (rows - 1) + [n - (rows - 1) * cols]
        return (rows, cols, row_counts)

    def _compose_products(
        self,
        canvas_size: Tuple[int, int],
        mask_box: Tuple[int, int, int, int],
        products: Sequence[Image.Image],
        layout_mode: str,
        scale_percent: float,
        drop_shadow: bool,
        grid_rows: Optional[int] = None,
    ) -> Image.Image:
        prod_layer = Image.new("RGBA", canvas_size, (0, 0, 0, 0))
        if not products:
            return prod_layer

        mx1, my1, mx2, my2 = mask_box
        mw = float(max(20, mx2 - mx1))
        mh = float(max(20, my2 - my1))
        mcx = mx1 + mw / 2.0
        mcy = my1 + mh / 2.0
        scale = max(0.80, min(1.20, float(scale_percent) / 100.0))
        n = len(products)

        if layout_mode == "Grid" and n > 1:
            gap = max(8.0, min(mw, mh) * 0.03)
            rows, cols, row_counts = self.compute_grid_layout(
                n=n,
                mask_box=mask_box,
                products=products,
                grid_rows=grid_rows,
            )

            cell_w = (mw - gap * (cols - 1)) / max(1, cols)
            cell_h = (mh - gap * (rows - 1)) / max(1, rows)

            item_idx = 0
            for row, items_in_row in enumerate(row_counts):
                row_width = items_in_row * cell_w + max(0, items_in_row - 1) * gap
                row_start_x = mx1 + (mw - row_width) / 2.0
                for col in range(items_in_row):
                    p = products[item_idx]
                    item_idx += 1
                    cx = row_start_x + col * (cell_w + gap) + cell_w / 2.0
                    cy = my1 + row * (cell_h + gap) + cell_h / 2.0

                    # Keep base padding at 0.84 so 80%-120% scale stays non-overlapping
                    fit_w = cell_w * min(0.98, 0.84 * scale)
                    fit_h = cell_h * min(0.98, 0.84 * scale)
                    nw, nh = self._fit_proportional(p.size, (fit_w, fit_h))
                    resized = p.resize((nw, nh), Image.Resampling.LANCZOS)
                    self._paste_with_optional_shadow(prod_layer, resized, (cx, cy), drop_shadow)
            return prod_layer

        # Mode: Grup/Satuan
        if n == 1:
            nw, nh = self._fit_proportional(products[0].size, (mw * scale, mh * scale))
            resized = products[0].resize((nw, nh), Image.Resampling.LANCZOS)
            self._paste_with_optional_shadow(prod_layer, resized, (mcx, mcy), drop_shadow)
            return prod_layer

        # Multi-product Grup: fan out horizontally, center drawn last (front) & slightly lower
        mid = (n - 1) / 2.0
        item_box_w = mw * min(0.66, 1.18 / (1.0 + 0.42 * (n - 1)))
        item_box_h = mh * 0.86

        placements = []
        for idx, p in enumerate(products):
            t = (idx - mid) / max(1.0, mid)  # -1.0 .. +1.0
            # For N=2, nudge idx 1 closer to center-front and idx 0 slightly behind
            if n == 2:
                depth = 0.75 if idx == 0 else 0.0
            else:
                depth = abs(t)

            depth_scale = 1.0 - 0.10 * depth
            nw, nh = self._fit_proportional(
                p.size,
                (item_box_w * depth_scale * scale, item_box_h * depth_scale * scale),
            )
            half_span = max(0.0, mw * 0.5 - item_box_w * 0.42)
            cx = mcx + t * half_span
            cy = mcy - mh * 0.045 * depth + mh * 0.035 * (1.0 - depth)
            placements.append((depth, idx, p, (nw, nh), (cx, cy)))

        # Draw outermost first, center (depth == 0) last so it sits in front
        placements.sort(key=lambda item: (-item[0], item[1]))
        for _, _, p, (nw, nh), (cx, cy) in placements:
            resized = p.resize((nw, nh), Image.Resampling.LANCZOS)
            self._paste_with_optional_shadow(prod_layer, resized, (cx, cy), drop_shadow)

        return prod_layer

    def _apply_watermark(
        self,
        canvas: Image.Image,
        watermark_path: str,
        mask_box: Tuple[int, int, int, int],
        watermark_x: Optional[int] = None,
        watermark_y: Optional[int] = None,
        watermark_opacity: float = 1.0,
        watermark_scale: float = 1.0,
        out_watermark_box: Optional[List[int]] = None,
    ) -> None:
        if not watermark_path:
            return
        wm_file = Path(watermark_path)
        if not wm_file.exists():
            return

        with Image.open(wm_file) as opened:
            wm = opened.convert("RGBA")

        cw, ch = canvas.size
        ww, wh = wm.size
        eff_scale = max(0.2, min(2.0, float(watermark_scale)))
        eff_opacity = max(0.1, min(1.0, float(watermark_opacity)))

        if abs(eff_scale - 1.0) > 1e-3:
            nw = max(1, int(round(ww * eff_scale)))
            nh = max(1, int(round(wh * eff_scale)))
            wm = wm.resize((nw, nh), Image.Resampling.LANCZOS)
            ww, wh = wm.size
        elif (ww > cw or wh > ch) and (ww, wh) != (cw, ch):
            nw, nh = self._fit_proportional((ww, wh), (cw, ch))
            wm = wm.resize((nw, nh), Image.Resampling.LANCZOS)
            ww, wh = wm.size

        if eff_opacity < 0.999:
            arr = np.asarray(wm, dtype=np.uint8).copy()
            arr[:, :, 3] = np.clip(
                np.round(arr[:, :, 3].astype(np.float32) * eff_opacity), 0, 255
            ).astype(np.uint8)
            wm = Image.fromarray(arr, mode="RGBA")

        if watermark_x is not None and watermark_y is not None:
            cx = int(watermark_x)
            cy = int(watermark_y)
        elif (ww, wh) == (cw, ch):
            cx = cw // 2
            cy = ch // 2
        else:
            mx1, my1, mx2, my2 = mask_box
            cx = (mx1 + mx2) // 2
            cy = (my1 + my2) // 2

        px = int(round(cx - ww / 2.0))
        py = int(round(cy - wh / 2.0))
        if out_watermark_box is not None:
            out_watermark_box[:] = [px, py, px + ww, py + wh]

        if px >= 0 and py >= 0 and px + ww <= cw and py + wh <= ch:
            canvas.alpha_composite(wm, (px, py))
        else:
            temp = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
            temp.paste(wm, (px, py))
            canvas.alpha_composite(temp)

    @staticmethod
    def _wrap_text(
        draw: ImageDraw.ImageDraw,
        text: str,
        font: ImageFont.ImageFont,
        max_width: int,
    ) -> List[str]:
        if not text:
            return []
        lines: List[str] = []
        for raw_para in text.splitlines():
            words = raw_para.split()
            if not words:
                lines.append("")
                continue
            current = words[0]
            for word in words[1:]:
                trial = f"{current} {word}"
                bbox = draw.textbbox((0, 0), trial, font=font)
                if (bbox[2] - bbox[0]) <= max_width:
                    current = trial
                else:
                    lines.append(current)
                    current = word
            lines.append(current)
        return lines

    def _render_text_slot(
        self,
        canvas: Image.Image,
        layer: LayerConfig,
        text_value: str,
        active_recolor_hex: str,
        out_slot_boxes: Optional[Dict[str, Tuple[int, int, int, int]]] = None,
    ) -> None:
        text = (text_value or "").strip()
        if not text:
            return

        style = layer.text_style
        angle = layer.rotation if layer.rotation in (0, 90, 180, 270) else (90 if style == "Vertikal" else 0)
        max_w = max(60, int(layer.max_width))
        max_h = max(30, int(layer.max_height))
        font_size = max(8, int(layer.font_size))

        dummy_draw = ImageDraw.Draw(canvas)

        if style == "Kapsul Brand":
            # Shrink font if text wider than max_w - padding
            pad_x = max(24, int(font_size * 0.75))
            pad_y = max(12, int(font_size * 0.42))
            font = load_font(font_size, bold=layer.bold)
            while font_size > 14:
                bbox = dummy_draw.textbbox((0, 0), text, font=font)
                tw = bbox[2] - bbox[0]
                if tw + pad_x * 2 <= max_w:
                    break
                font_size -= 2
                font = load_font(font_size, bold=layer.bold)

            bbox = dummy_draw.textbbox((0, 0), text, font=font)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            pill_w = tw + pad_x * 2
            pill_h = th + pad_y * 2

            fill_hex = active_recolor_hex if layer.capsule_use_recolor else (layer.text_color or "#141414")
            fill_rgb = hex_to_rgb(fill_hex)
            txt_hex = (
                get_auto_contrast_text_color(fill_hex)
                if layer.auto_contrast
                else (layer.text_color or "#FFFFFF")
            )
            txt_rgb = hex_to_rgb(txt_hex)

            pill_img = Image.new("RGBA", (pill_w + 4, pill_h + 4), (0, 0, 0, 0))
            pdraw = ImageDraw.Draw(pill_img)
            radius = pill_h // 2
            pdraw.rounded_rectangle(
                (2, 2, pill_w + 2, pill_h + 2),
                radius=radius,
                fill=(*fill_rgb, 255),
            )
            tx = 2 + (pill_w - tw) / 2.0 - bbox[0]
            ty = 2 + (pill_h - th) / 2.0 - bbox[1]
            pdraw.text((tx, ty), text, font=font, fill=(*txt_rgb, 255))

            if angle != 0:
                pill_img = pill_img.rotate(angle, expand=True)

            # Center-locked anchor at (layer.x, layer.y)
            px = int(round(layer.x - pill_img.width / 2.0))
            py = int(round(layer.y - pill_img.height / 2.0))

            if out_slot_boxes is not None:
                out_slot_boxes[layer.id] = (px, py, px + pill_img.width, py + pill_img.height)

            temp = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
            temp.paste(pill_img, (px, py))
            canvas.alpha_composite(temp)
            return

        # Text color for Horizontal or Vertikal
        txt_hex = (
            get_auto_contrast_text_color(active_recolor_hex)
            if layer.auto_contrast
            else (layer.text_color or "#141414")
        )
        txt_rgb = hex_to_rgb(txt_hex)

        # Fit font + wrapped lines within max_w & max_h
        font = load_font(font_size, bold=layer.bold)
        lines = self._wrap_text(dummy_draw, text, font, max_w)
        line_spacing = max(4, int(font_size * 0.22))

        def measure_block(lines_list: List[str], fnt: ImageFont.ImageFont, spacing: int) -> Tuple[int, int, List[Tuple[int, int, int, int]]]:
            bboxes = [dummy_draw.textbbox((0, 0), ln or " ", font=fnt) for ln in lines_list]
            widths = [b[2] - b[0] for b in bboxes]
            heights = [b[3] - b[1] for b in bboxes]
            total_w = max(widths) if widths else 1
            total_h = sum(heights) + spacing * max(0, len(lines_list) - 1)
            return total_w, max(1, total_h), bboxes

        total_w, total_h, bboxes = measure_block(lines, font, line_spacing)
        while font_size > 14 and total_h > max_h:
            font_size -= 2
            font = load_font(font_size, bold=layer.bold)
            line_spacing = max(4, int(font_size * 0.22))
            lines = self._wrap_text(dummy_draw, text, font, max_w)
            total_w, total_h, bboxes = measure_block(lines, font, line_spacing)

        # Render text onto tight transparent buffer
        pad = 8
        buf_w = max(total_w + pad * 2, 20)
        buf_h = max(total_h + pad * 2, 20)
        txt_buf = Image.new("RGBA", (buf_w, buf_h), (0, 0, 0, 0))
        tdraw = ImageDraw.Draw(txt_buf)

        cur_y = pad
        for ln, b in zip(lines, bboxes):
            lw = b[2] - b[0]
            lh = b[3] - b[1]
            if layer.align == "left":
                lx = pad - b[0]
            elif layer.align == "right":
                lx = buf_w - pad - lw - b[0]
            else:
                lx = (buf_w - lw) / 2.0 - b[0]
            tdraw.text((lx, cur_y - b[1]), ln, font=font, fill=(*txt_rgb, 255))
            cur_y += lh + line_spacing

        if angle != 0:
            txt_buf = txt_buf.rotate(angle, expand=True)

        # Center-locked anchor at (layer.x, layer.y) so short/long text stays centered on point
        px = int(round(layer.x - txt_buf.width / 2.0))
        py = int(round(layer.y - txt_buf.height / 2.0))

        if out_slot_boxes is not None:
            out_slot_boxes[layer.id] = (px, py, px + txt_buf.width, py + txt_buf.height)

        temp = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        temp.paste(txt_buf, (px, py))
        canvas.alpha_composite(temp)

    def compose(
        self,
        template: TemplateConfig,
        products: Sequence[Image.Image],
        layout_mode: str = "Grup/Satuan",
        product_scale: float = 100.0,
        drop_shadow: bool = True,
        grid_rows: Optional[int] = None,
        recolor_hex: str = "#3B82F6",
        text_values: Optional[Dict[str, str]] = None,
        watermark_enabled: bool = False,
        watermark_path: str = "",
        watermark_x: Optional[int] = None,
        watermark_y: Optional[int] = None,
        watermark_opacity: Optional[float] = None,
        watermark_scale: Optional[float] = None,
        out_slot_boxes: Optional[Dict[str, Tuple[int, int, int, int]]] = None,
        out_watermark_box: Optional[List[int]] = None,
    ) -> Image.Image:
        """Compose the final catalog image (RGBA) according to Dynamic Layer rules."""
        cw = max(100, int(template.canvas_width or 1080))
        ch = max(100, int(template.canvas_height or 1080))
        canvas_size = (cw, ch)
        text_values = text_values or {}

        # Base canvas (white underneath so transparent templates don't look black on JPG)
        canvas = Image.new("RGBA", canvas_size, (255, 255, 255, 255))
        mask_box = self._compute_product_mask_box(template, canvas_size)

        has_template_watermark = any(l.role == "Watermark" and l.visible for l in template.layers)

        back_layers = [
            l for l in template.layers if l.visible and l.role != "Product Mask" and l.position == "Di Belakang Produk"
        ]
        front_layers = [
            l for l in template.layers if l.visible and l.role != "Product Mask" and l.position == "Di Depan Produk"
        ]

        def render_layer(layer: LayerConfig) -> None:
            if layer.role == "Text Slot":
                val = text_values.get(layer.id, layer.default_text)
                self._render_text_slot(
                    canvas,
                    layer,
                    val,
                    recolor_hex,
                    out_slot_boxes=out_slot_boxes,
                )
                return

            if layer.role == "Watermark":
                if not watermark_enabled:
                    return
                wm_file = self.template_manager.resolve_layer_file(template, layer)
                if not wm_file or not wm_file.exists():
                    return
                eff_x = watermark_x if watermark_x is not None else layer.watermark_x
                eff_y = watermark_y if watermark_y is not None else layer.watermark_y
                eff_op = watermark_opacity if watermark_opacity is not None else layer.opacity
                eff_sc = watermark_scale if watermark_scale is not None else layer.scale
                self._apply_watermark(
                    canvas,
                    str(wm_file),
                    mask_box,
                    watermark_x=eff_x,
                    watermark_y=eff_y,
                    watermark_opacity=eff_op,
                    watermark_scale=eff_sc,
                    out_watermark_box=out_watermark_box,
                )
                return

            img = self._load_layer_rgba(template, layer, canvas_size)
            if img is None:
                return
            if layer.role == "Auto-Recolor":
                img = self._recolor_layer(img, recolor_hex)
            canvas.alpha_composite(img, (0, 0))

        # 1. Layers behind products
        for layer in back_layers:
            render_layer(layer)

        # 2. Products
        if products:
            prod_layer = self._compose_products(
                canvas_size=canvas_size,
                mask_box=mask_box,
                products=products,
                layout_mode=layout_mode,
                scale_percent=product_scale,
                drop_shadow=drop_shadow,
                grid_rows=grid_rows,
            )
            canvas.alpha_composite(prod_layer, (0, 0))

        # 3. Legacy fallback Watermark (only if template has no Watermark layer)
        if not has_template_watermark and watermark_enabled and watermark_path:
            self._apply_watermark(
                canvas,
                watermark_path,
                mask_box,
                watermark_x=watermark_x,
                watermark_y=watermark_y,
                watermark_opacity=watermark_opacity if watermark_opacity is not None else 1.0,
                watermark_scale=watermark_scale if watermark_scale is not None else 1.0,
                out_watermark_box=out_watermark_box,
            )

        # 4. Layers in front of products
        for layer in front_layers:
            render_layer(layer)

        return canvas
