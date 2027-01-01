"""Dynamic layer composition, product layout, watermark, text rendering, JPG export, and clipboard."""

from __future__ import annotations

import io
import math
import os
import re
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from core.color_extractor import (
    compute_luminance,
    compute_region_luminance,
    hex_to_rgb,
    resolve_text_contrast_color,
)
from core.platform_utils import copy_image_to_clipboard, get_system_font_candidates
from core.template_manager import LayerConfig, TemplateConfig, TemplateManager

GRADIENT_DIRECTIONS = (
    "horizontal",
    "vertical",
    "diag_tl_br",
    "diag_bl_tr",
    "radial",
)


def _build_gradient_lut(colors: Sequence[str], lut_size: int = 2048) -> np.ndarray:
    """Build a high-precision (lut_size, 3) uint8 linear gradient LUT for 2 or 3 hex colors."""
    valid_colors = [hex_to_rgb(c) for c in colors if c]
    if not valid_colors:
        valid_colors = [(59, 130, 246), (139, 92, 246)]
    if len(valid_colors) == 1:
        c0 = np.array(valid_colors[0], dtype=np.uint8)
        return np.broadcast_to(c0, (lut_size, 3)).copy()

    t = np.linspace(0.0, 1.0, lut_size, dtype=np.float32)
    if len(valid_colors) == 2:
        c0 = np.array(valid_colors[0], dtype=np.float32)
        c1 = np.array(valid_colors[1], dtype=np.float32)
        rgb = c0[None, :] + (c1 - c0)[None, :] * t[:, None]
    else:
        c0 = np.array(valid_colors[0], dtype=np.float32)
        c1 = np.array(valid_colors[1], dtype=np.float32)
        c2 = np.array(valid_colors[2], dtype=np.float32)
        t1 = np.clip(t * 2.0, 0.0, 1.0)[:, None]
        t2 = np.clip((t - 0.5) * 2.0, 0.0, 1.0)[:, None]
        seg1 = c0[None, :] + (c1 - c0)[None, :] * t1
        seg2 = c1[None, :] + (c2 - c1)[None, :] * t2
        rgb = np.where(t[:, None] <= 0.5, seg1, seg2)

    return np.clip(np.rint(rgb), 0, 255).astype(np.uint8)


def generate_gradient_rgb_array(
    width: int,
    height: int,
    colors: Sequence[str],
    direction: str = "horizontal",
) -> np.ndarray:
    """
    Generate a (height, width, 3) uint8 gradient array using vectorized NumPy operations.
    Supported directions: 'horizontal', 'vertical', 'diag_tl_br', 'diag_bl_tr', 'radial'.
    """
    w = max(1, int(width))
    h = max(1, int(height))
    dir_key = direction if direction in GRADIENT_DIRECTIONS else "horizontal"
    lut_size = 2048
    lut = _build_gradient_lut(colors, lut_size=lut_size)
    max_idx = float(lut_size - 1)

    if dir_key == "horizontal":
        x = np.linspace(0.0, max_idx, w, dtype=np.float32)
        idx = np.clip(np.rint(x).astype(np.int32), 0, lut_size - 1)
        row = lut[idx]  # (W, 3)
        return np.broadcast_to(row[None, :, :], (h, w, 3)).copy()

    if dir_key == "vertical":
        y = np.linspace(0.0, max_idx, h, dtype=np.float32)
        idx = np.clip(np.rint(y).astype(np.int32), 0, lut_size - 1)
        col = lut[idx]  # (H, 3)
        return np.broadcast_to(col[:, None, :], (h, w, 3)).copy()

    x = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    y = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]

    if dir_key == "diag_tl_br":
        t = 0.5 * (x + y)
    elif dir_key == "diag_bl_tr":
        t = 0.5 * (x + (1.0 - y))
    else:  # "radial" (center to outer corners)
        dx = x - 0.5
        dy = y - 0.5
        t = np.sqrt(dx * dx + dy * dy) * 1.41421356  # 1 / sqrt(0.5)

    idx = np.clip(np.rint(t * max_idx).astype(np.int32), 0, lut_size - 1)
    return lut[idx]


def generate_gradient_rgba(
    size: Tuple[int, int],
    colors: Sequence[str],
    direction: str = "horizontal",
) -> Image.Image:
    """Generate a PIL RGBA image with a 2-color or 3-color gradient."""
    w, h = max(1, int(size[0])), max(1, int(size[1]))
    rgb = generate_gradient_rgb_array(w, h, colors, direction=direction)
    rgba = np.empty((h, w, 4), dtype=np.uint8)
    rgba[:, :, :3] = rgb
    rgba[:, :, 3] = 255
    return Image.fromarray(rgba, mode="RGBA")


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

    # 2. Fallback to OS system sans-serif fonts (Segoe UI/Arial on Windows, SF Pro/Helvetica Neue on macOS)
    for sys_font in get_system_font_candidates(bold=bold):
        if sys_font not in candidates:
            candidates.append(sys_font)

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


# copy_image_to_clipboard is re-exported from core.platform_utils for compatibility.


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

    def _build_product_clip_mask(
        self,
        template: TemplateConfig,
        canvas_size: Tuple[int, int],
        mask_box: Tuple[int, int, int, int],
    ) -> np.ndarray:
        """
        Build a normalized (H, W) float32 clip mask in [0.0, 1.0] from visible Product Mask layers.
        Normalizes by each mask's peak alpha so translucent indicator masks (e.g. alpha=180) keep
        full 1.0 interior opacity while preserving smooth anti-aliased edges and 0.0 exterior.
        """
        cw, ch = canvas_size
        union_mask = np.zeros((ch, cw), dtype=np.float32)
        found_valid_mask = False

        for layer in template.layers:
            if layer.role == "Product Mask" and layer.visible:
                mask_img = self._load_layer_rgba(template, layer, canvas_size)
                if mask_img is not None:
                    alpha = np.asarray(mask_img.getchannel("A"), dtype=np.float32)
                    peak = float(alpha.max())
                    if peak > 10.0:
                        norm = np.clip(alpha / peak, 0.0, 1.0)
                        np.maximum(union_mask, norm, out=union_mask)
                        found_valid_mask = True

        if not found_valid_mask:
            mx1, my1, mx2, my2 = mask_box
            x1 = max(0, min(cw, int(mx1)))
            y1 = max(0, min(ch, int(my1)))
            x2 = max(x1, min(cw, int(mx2)))
            y2 = max(y1, min(ch, int(my2)))
            union_mask[y1:y2, x1:x2] = 1.0

        return union_mask

    @staticmethod
    def _get_product_offset(
        product_offsets: Optional[Dict[int, Tuple[float, float]] | Sequence[Tuple[float, float]]],
        idx: int,
    ) -> Tuple[float, float]:
        if not product_offsets:
            return (0.0, 0.0)
        if isinstance(product_offsets, dict):
            val = product_offsets.get(idx)
            if val is None:
                return (0.0, 0.0)
            return (float(val[0]), float(val[1]))
        if 0 <= idx < len(product_offsets):
            val = product_offsets[idx]
            if val is not None:
                return (float(val[0]), float(val[1]))
        return (0.0, 0.0)

    @staticmethod
    def _clamp_center_to_mask(
        raw_cx: float,
        raw_cy: float,
        prod_size: Tuple[int, int],
        mask_box: Tuple[int, int, int, int],
    ) -> Tuple[float, float]:
        """Clamp product center so the product bounding box stays inside Product Mask bounds."""
        mx1, my1, mx2, my2 = mask_box
        pw, ph = max(1, int(prod_size[0])), max(1, int(prod_size[1]))
        half_w = pw / 2.0
        half_h = ph / 2.0
        mw = mx2 - mx1
        mh = my2 - my1

        if pw <= mw:
            cx = max(mx1 + half_w, min(mx2 - half_w, raw_cx))
        else:
            cx = max(mx2 - half_w, min(mx1 + half_w, raw_cx))

        if ph <= mh:
            cy = max(my1 + half_h, min(my2 - half_h, raw_cy))
        else:
            cy = max(my2 - half_h, min(my1 + half_h, raw_cy))

        return (cx, cy)

    @staticmethod
    def _recolor_layer(
        img: Image.Image,
        hex_color: str,
        recolor_mode: str = "solid",
        gradient_colors: Optional[Sequence[str]] = None,
        gradient_direction: str = "horizontal",
    ) -> Image.Image:
        """Apply solid RGB or 2/3-stop gradient to non-transparent pixels while preserving original alpha."""
        rgba = img.convert("RGBA")
        arr = np.asarray(rgba, dtype=np.uint8).copy()
        if (
            (recolor_mode or "").strip().lower() == "gradient"
            and gradient_colors
            and len(gradient_colors) >= 2
        ):
            h, w = arr.shape[:2]
            arr[:, :, :3] = generate_gradient_rgb_array(
                w, h, gradient_colors, direction=gradient_direction
            )
            return Image.fromarray(arr, mode="RGBA")

        r, g, b = hex_to_rgb(hex_color)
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
        product_offsets: Optional[Dict[int, Tuple[float, float]] | Sequence[Tuple[float, float]]] = None,
        clip_mask_norm: Optional[np.ndarray] = None,
        out_product_boxes: Optional[Dict[int, Tuple[int, int, int, int]]] = None,
        out_base_centers: Optional[Dict[int, Tuple[float, float]]] = None,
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

        def place_single_product(
            orig_idx: int,
            src_img: Image.Image,
            target_size: Tuple[int, int],
            base_center: Tuple[float, float],
        ) -> None:
            nw, nh = target_size
            base_cx, base_cy = base_center
            if out_base_centers is not None:
                out_base_centers[orig_idx] = (base_cx, base_cy)

            dx, dy = self._get_product_offset(product_offsets, orig_idx)
            if abs(dx) > 1e-6 or abs(dy) > 1e-6:
                final_cx, final_cy = self._clamp_center_to_mask(
                    base_cx + dx, base_cy + dy, (nw, nh), mask_box
                )
            else:
                final_cx, final_cy = base_cx, base_cy

            px = int(round(final_cx - nw / 2.0))
            py = int(round(final_cy - nh / 2.0))
            if out_product_boxes is not None:
                out_product_boxes[orig_idx] = (px, py, px + nw, py + nh)

            resized = src_img.resize((nw, nh), Image.Resampling.LANCZOS)
            self._paste_with_optional_shadow(prod_layer, resized, (final_cx, final_cy), drop_shadow)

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
                    cur_idx = item_idx
                    p = products[cur_idx]
                    item_idx += 1
                    cx = row_start_x + col * (cell_w + gap) + cell_w / 2.0
                    cy = my1 + row * (cell_h + gap) + cell_h / 2.0

                    # Keep base padding at 0.84 so 80%-120% scale stays non-overlapping
                    fit_w = cell_w * min(0.98, 0.84 * scale)
                    fit_h = cell_h * min(0.98, 0.84 * scale)
                    nw, nh = self._fit_proportional(p.size, (fit_w, fit_h))
                    place_single_product(cur_idx, p, (nw, nh), (cx, cy))
        elif n == 1:
            # Mode: Grup/Satuan (1 product)
            nw, nh = self._fit_proportional(products[0].size, (mw * scale, mh * scale))
            place_single_product(0, products[0], (nw, nh), (mcx, mcy))
        else:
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
            for _, orig_idx, p, (nw, nh), (cx, cy) in placements:
                place_single_product(orig_idx, p, (nw, nh), (cx, cy))

        # Clip composite products + drop shadow strictly to the Product Mask alpha shape
        if clip_mask_norm is not None:
            arr = np.asarray(prod_layer, dtype=np.uint8).copy()
            arr[:, :, 3] = np.clip(
                np.rint(arr[:, :, 3].astype(np.float32) * clip_mask_norm),
                0,
                255,
            ).astype(np.uint8)
            prod_layer = Image.fromarray(arr, mode="RGBA")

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
        out_watermark_anchor: Optional[List[int]] = None,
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
        if out_watermark_anchor is not None:
            out_watermark_anchor[:] = [int(cx), int(cy)]
        if out_watermark_box is not None:
            wm_alpha = np.asarray(wm.getchannel("A"), dtype=np.uint8)
            ys, xs = np.where(wm_alpha > 8)
            if len(xs) > 0 and len(ys) > 0:
                out_watermark_box[:] = [
                    px + int(xs.min()),
                    py + int(ys.min()),
                    px + int(xs.max()) + 1,
                    py + int(ys.max()) + 1,
                ]
            else:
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
        recolor_mode: str = "solid",
        gradient_colors: Optional[Sequence[str]] = None,
        gradient_direction: str = "horizontal",
        text_color_mode: str = "Auto",
        override_xy: Optional[Tuple[int, int]] = None,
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
        anchor_x = int(override_xy[0]) if override_xy is not None else int(layer.x)
        anchor_y = int(override_xy[1]) if override_xy is not None else int(layer.y)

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

            use_grad = (
                layer.capsule_use_recolor
                and (recolor_mode or "").strip().lower() == "gradient"
                and gradient_colors
                and len(gradient_colors) >= 2
            )
            pill_img = Image.new("RGBA", (pill_w + 4, pill_h + 4), (0, 0, 0, 0))
            pdraw = ImageDraw.Draw(pill_img)
            radius = pill_h // 2

            if use_grad:
                mask = Image.new("L", (pill_w + 4, pill_h + 4), 0)
                mdraw = ImageDraw.Draw(mask)
                mdraw.rounded_rectangle((2, 2, pill_w + 2, pill_h + 2), radius=radius, fill=255)
                grad_rgb = generate_gradient_rgb_array(
                    pill_w + 4, pill_h + 4, gradient_colors, direction=gradient_direction
                )
                pill_arr = np.empty((pill_h + 4, pill_w + 4, 4), dtype=np.uint8)
                pill_arr[:, :, :3] = grad_rgb
                pill_arr[:, :, 3] = np.asarray(mask, dtype=np.uint8)
                pill_img = Image.fromarray(pill_arr, mode="RGBA")
                pdraw = ImageDraw.Draw(pill_img)
                pill_lum = compute_region_luminance(
                    pill_img, (2, 2, pill_w + 2, pill_h + 2), fallback_hex=active_recolor_hex
                )
            else:
                fill_hex = active_recolor_hex if layer.capsule_use_recolor else (layer.text_color or "#141414")
                fill_rgb = hex_to_rgb(fill_hex)
                pdraw.rounded_rectangle(
                    (2, 2, pill_w + 2, pill_h + 2),
                    radius=radius,
                    fill=(*fill_rgb, 255),
                )
                pill_lum = compute_luminance(fill_rgb)

            txt_hex = resolve_text_contrast_color(pill_lum, mode=text_color_mode)
            txt_rgb = hex_to_rgb(txt_hex)

            tx = 2 + (pill_w - tw) / 2.0 - bbox[0]
            ty = 2 + (pill_h - th) / 2.0 - bbox[1]
            pdraw.text((tx, ty), text, font=font, fill=(*txt_rgb, 255))

            if angle != 0:
                pill_img = pill_img.rotate(angle, expand=True)

            # Center-locked anchor at (anchor_x, anchor_y)
            px = int(round(anchor_x - pill_img.width / 2.0))
            py = int(round(anchor_y - pill_img.height / 2.0))

            if out_slot_boxes is not None:
                out_slot_boxes[layer.id] = (px, py, px + pill_img.width, py + pill_img.height)

            temp = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
            temp.paste(pill_img, (px, py))
            canvas.alpha_composite(temp)
            return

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

        # Compute final rotated bounding box on canvas to sample exact underlying background luminance
        pad = 8
        buf_w = max(total_w + pad * 2, 20)
        buf_h = max(total_h + pad * 2, 20)
        final_w, final_h = (buf_h, buf_w) if angle in (90, 270) else (buf_w, buf_h)
        px = int(round(anchor_x - final_w / 2.0))
        py = int(round(anchor_y - final_h / 2.0))

        # Auto-contrast or forced color based on actual canvas pixels behind this text slot
        bg_lum = compute_region_luminance(
            canvas,
            (px, py, px + final_w, py + final_h),
            fallback_hex=active_recolor_hex,
        )
        txt_hex = resolve_text_contrast_color(bg_lum, mode=text_color_mode)
        txt_rgb = hex_to_rgb(txt_hex)

        # Render text onto tight transparent buffer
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

        # Center-locked anchor at (anchor_x, anchor_y) so short/long text stays centered on point
        px = int(round(anchor_x - txt_buf.width / 2.0))
        py = int(round(anchor_y - txt_buf.height / 2.0))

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
        recolor_mode: str = "solid",
        gradient_colors: Optional[Sequence[str]] = None,
        gradient_direction: str = "horizontal",
        text_color_mode: str = "Auto",
        text_values: Optional[Dict[str, str]] = None,
        text_slot_positions: Optional[Dict[str, Tuple[int, int]]] = None,
        watermark_enabled: bool = False,
        watermark_path: str = "",
        watermark_x: Optional[int] = None,
        watermark_y: Optional[int] = None,
        watermark_opacity: Optional[float] = None,
        watermark_scale: Optional[float] = None,
        out_slot_boxes: Optional[Dict[str, Tuple[int, int, int, int]]] = None,
        out_watermark_box: Optional[List[int]] = None,
        product_offsets: Optional[Dict[int, Tuple[float, float]] | Sequence[Tuple[float, float]]] = None,
        out_product_boxes: Optional[Dict[int, Tuple[int, int, int, int]]] = None,
        out_product_base_centers: Optional[Dict[int, Tuple[float, float]]] = None,
        out_mask_box: Optional[List[int]] = None,
        out_watermark_anchor: Optional[List[int]] = None,
    ) -> Image.Image:
        """Compose the final catalog image (RGBA) according to Dynamic Layer rules."""
        cw = max(100, int(template.canvas_width or 1080))
        ch = max(100, int(template.canvas_height or 1080))
        canvas_size = (cw, ch)
        text_values = text_values or {}
        text_slot_positions = text_slot_positions or {}

        # Base canvas (white underneath so transparent templates don't look black on JPG)
        canvas = Image.new("RGBA", canvas_size, (255, 255, 255, 255))
        mask_box = self._compute_product_mask_box(template, canvas_size)
        if out_mask_box is not None:
            out_mask_box[:] = [mask_box[0], mask_box[1], mask_box[2], mask_box[3]]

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
                    recolor_mode=recolor_mode,
                    gradient_colors=gradient_colors,
                    gradient_direction=gradient_direction,
                    text_color_mode=text_color_mode,
                    override_xy=text_slot_positions.get(layer.id),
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
                    out_watermark_anchor=out_watermark_anchor,
                )
                return

            img = self._load_layer_rgba(template, layer, canvas_size)
            if img is None:
                return
            if layer.role == "Auto-Recolor":
                img = self._recolor_layer(
                    img,
                    recolor_hex,
                    recolor_mode=recolor_mode,
                    gradient_colors=gradient_colors,
                    gradient_direction=gradient_direction,
                )
            canvas.alpha_composite(img, (0, 0))

        # 1. Layers behind products
        for layer in back_layers:
            render_layer(layer)

        # 2. Products
        if products:
            clip_mask_norm = self._build_product_clip_mask(template, canvas_size, mask_box)
            prod_layer = self._compose_products(
                canvas_size=canvas_size,
                mask_box=mask_box,
                products=products,
                layout_mode=layout_mode,
                scale_percent=product_scale,
                drop_shadow=drop_shadow,
                grid_rows=grid_rows,
                product_offsets=product_offsets,
                clip_mask_norm=clip_mask_norm,
                out_product_boxes=out_product_boxes,
                out_base_centers=out_product_base_centers,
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
                out_watermark_anchor=out_watermark_anchor,
            )

        # 4. Layers in front of products
        for layer in front_layers:
            render_layer(layer)

        return canvas
