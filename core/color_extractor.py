"""Dominant product color extraction and luminance-based text auto-contrast."""

from __future__ import annotations

from typing import List, Sequence, Tuple

import numpy as np
from PIL import Image


def rgb_to_hex(rgb: Tuple[int, int, int]) -> str:
    r, g, b = (max(0, min(255, int(c))) for c in rgb)
    return f"#{r:02X}{g:02X}{b:02X}"


def hex_to_rgb(hex_color: str, default: Tuple[int, int, int] = (59, 130, 246)) -> Tuple[int, int, int]:
    cleaned = (hex_color or "").strip().lstrip("#")
    if len(cleaned) == 3:
        cleaned = "".join(ch * 2 for ch in cleaned)
    if len(cleaned) != 6:
        return default
    try:
        return (
            int(cleaned[0:2], 16),
            int(cleaned[2:4], 16),
            int(cleaned[4:6], 16),
        )
    except ValueError:
        return default


def is_valid_hex(hex_color: str) -> bool:
    cleaned = (hex_color or "").strip().lstrip("#")
    if len(cleaned) not in (3, 6):
        return False
    try:
        int(cleaned, 16)
        return True
    except ValueError:
        return False


def compute_luminance(rgb: Tuple[int, int, int]) -> float:
    """Standard perceived luminance formula: (R*299 + G*587 + B*114) / 1000."""
    r, g, b = rgb
    return (r * 299.0 + g * 587.0 + b * 114.0) / 1000.0


def get_auto_contrast_text_color(bg_hex: str) -> str:
    """Return #141414 if luminance > 160 else #FFFFFF."""
    rgb = hex_to_rgb(bg_hex)
    return "#141414" if compute_luminance(rgb) > 160.0 else "#FFFFFF"


def _color_distance_sq(c1: np.ndarray, c2: np.ndarray) -> float:
    diff = c1.astype(np.float32) - c2.astype(np.float32)
    return float(np.dot(diff, diff))


def extract_dominant_colors(
    images: Sequence[Image.Image],
    num_colors: int = 5,
) -> List[str]:
    """
    Extract 4-5 dominant original colors from product RGBA images.
    - Ignores transparent pixels (alpha < 128)
    - Ignores extreme whites (> 235 on R, G, B)
    - Ignores extreme blacks (< 20 on R, G, B)
    - Never darkens or brightens the extracted colors (picks genuine pixel colors).
    """
    if not images:
        return ["#3B82F6", "#10B981", "#F59E0B", "#EC4899", "#6366F1"][:num_colors]

    pixel_chunks = []
    for img in images:
        thumb = img.convert("RGBA")
        thumb.thumbnail((150, 150), Image.Resampling.BILINEAR)
        arr = np.asarray(thumb, dtype=np.uint8)
        rgb = arr[:, :, :3]
        alpha = arr[:, :, 3]

        non_transparent = alpha >= 128
        not_white = ~((rgb[:, :, 0] > 235) & (rgb[:, :, 1] > 235) & (rgb[:, :, 2] > 235))
        not_black = ~((rgb[:, :, 0] < 20) & (rgb[:, :, 1] < 20) & (rgb[:, :, 2] < 20))
        mask = non_transparent & not_white & not_black

        filtered = rgb[mask]
        if len(filtered) > 0:
            pixel_chunks.append(filtered)

    # Fallback if product is entirely pure white/black/near-extreme
    if not pixel_chunks:
        for img in images:
            thumb = img.convert("RGBA")
            thumb.thumbnail((120, 120), Image.Resampling.BILINEAR)
            arr = np.asarray(thumb, dtype=np.uint8)
            filtered = arr[:, :, :3][arr[:, :, 3] >= 128]
            if len(filtered) > 0:
                pixel_chunks.append(filtered)

    if not pixel_chunks:
        return ["#D1D5DB", "#9CA3AF", "#6B7280", "#4B5563", "#374151"][:num_colors]

    all_pixels = np.vstack(pixel_chunks)
    if len(all_pixels) > 12000:
        step = max(1, len(all_pixels) // 12000)
        all_pixels = all_pixels[::step]

    # Quantize into 24-bin buckets per channel (or pillow quantize on packed image)
    # Using numpy spatial binning keeps exact original pixel samples per bin
    quant = (all_pixels // 16).astype(np.int32)
    keys = quant[:, 0] * 256 + quant[:, 1] * 16 + quant[:, 2]
    unique_keys, inverse, counts = np.unique(keys, return_inverse=True, return_counts=True)

    order = np.argsort(-counts)
    selected_rgb: List[np.ndarray] = []
    min_dist_sq = 32.0 ** 2  # Ensure swatches are visually distinct

    for idx in order:
        bucket_pixels = all_pixels[inverse == idx]
        # Representative actual pixel closest to bucket median (preserves original unmodified color)
        median_rgb = np.median(bucket_pixels, axis=0)
        dists = np.sum((bucket_pixels.astype(np.float32) - median_rgb) ** 2, axis=1)
        rep_pixel = bucket_pixels[int(np.argmin(dists))]

        if all(_color_distance_sq(rep_pixel, existing) >= min_dist_sq for existing in selected_rgb):
            selected_rgb.append(rep_pixel)
            if len(selected_rgb) >= num_colors:
                break

    # If fewer than num_colors distinct buckets found, relax distance threshold
    if len(selected_rgb) < num_colors:
        for idx in order:
            bucket_pixels = all_pixels[inverse == idx]
            median_rgb = np.median(bucket_pixels, axis=0)
            dists = np.sum((bucket_pixels.astype(np.float32) - median_rgb) ** 2, axis=1)
            rep_pixel = bucket_pixels[int(np.argmin(dists))]
            if all(_color_distance_sq(rep_pixel, existing) >= 100.0 for existing in selected_rgb):
                selected_rgb.append(rep_pixel)
                if len(selected_rgb) >= num_colors:
                    break

    while len(selected_rgb) < num_colors:
        selected_rgb.append(selected_rgb[0] if selected_rgb else np.array([156, 163, 175], dtype=np.uint8))

    return [rgb_to_hex((int(c[0]), int(c[1]), int(c[2]))) for c in selected_rgb[:num_colors]]
