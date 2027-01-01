"""Dominant product color extraction, harmonious gradient picks, and luminance-based text auto-contrast."""

from __future__ import annotations

import colorsys
from typing import List, Sequence, Tuple

import numpy as np
from PIL import Image

DARK_TEXT_HEX = "#1E1F20"
LIGHT_TEXT_HEX = "#FFFFFF"
AUTO_CONTRAST_THRESHOLD = 165.0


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


def compute_luminance(rgb: Tuple[int, int, int] | Tuple[float, float, float]) -> float:
    """Standard perceived relative luminance: 0.299*R + 0.587*G + 0.114*B."""
    r, g, b = rgb
    return 0.299 * float(r) + 0.587 * float(g) + 0.114 * float(b)


def compute_region_luminance(
    image: Image.Image,
    box: Tuple[int, int, int, int],
    fallback_hex: str = "#3B82F6",
) -> float:
    """Compute average relative luminance of pixels within `box` on `image`."""
    iw, ih = image.size
    if iw <= 0 or ih <= 0:
        return compute_luminance(hex_to_rgb(fallback_hex))

    x1 = max(0, min(iw - 1, int(box[0])))
    y1 = max(0, min(ih - 1, int(box[1])))
    x2 = max(x1 + 1, min(iw, int(box[2])))
    y2 = max(y1 + 1, min(ih, int(box[3])))

    region = image.crop((x1, y1, x2, y2))
    arr = np.asarray(region, dtype=np.float32)
    if arr.size == 0:
        return compute_luminance(hex_to_rgb(fallback_hex))

    if arr.ndim == 3 and arr.shape[2] >= 4:
        alpha = arr[:, :, 3]
        valid = alpha > 16.0
        if np.any(valid):
            rgb = arr[:, :, :3][valid]
        else:
            return compute_luminance(hex_to_rgb(fallback_hex))
    elif arr.ndim == 3 and arr.shape[2] >= 3:
        rgb = arr[:, :, :3].reshape(-1, 3)
    else:
        return float(np.mean(arr))

    lum = 0.299 * rgb[:, 0] + 0.587 * rgb[:, 1] + 0.114 * rgb[:, 2]
    return float(np.mean(lum))


def resolve_text_contrast_color(luminance: float, mode: str = "Auto") -> str:
    """
    Resolve text hex color based on background luminance and user mode:
    - 'Putih' -> #FFFFFF
    - 'Hitam' -> #1E1F20
    - 'Auto'  -> #1E1F20 if luminance > 165 else #FFFFFF
    """
    norm = (mode or "Auto").strip().lower()
    if norm in ("putih", "white", "light"):
        return LIGHT_TEXT_HEX
    if norm in ("hitam", "black", "dark"):
        return DARK_TEXT_HEX
    return DARK_TEXT_HEX if float(luminance) > AUTO_CONTRAST_THRESHOLD else LIGHT_TEXT_HEX


def get_auto_contrast_text_color(bg_hex: str) -> str:
    """Return #1E1F20 if luminance > 165 else #FFFFFF."""
    rgb = hex_to_rgb(bg_hex)
    return resolve_text_contrast_color(compute_luminance(rgb), mode="Auto")


def _color_distance_sq(c1: np.ndarray, c2: np.ndarray) -> float:
    diff = c1.astype(np.float32) - c2.astype(np.float32)
    return float(np.dot(diff, diff))


def _rgb_to_hsv_np(rgb: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vectorized RGB (N, 3 uint8) -> (H, S, V) in [0, 1] float32."""
    f = rgb.astype(np.float32) / 255.0
    r, g, b = f[:, 0], f[:, 1], f[:, 2]
    cmax = np.maximum(np.maximum(r, g), b)
    cmin = np.minimum(np.minimum(r, g), b)
    delta = cmax - cmin

    sat = np.where(cmax > 1e-6, delta / np.maximum(cmax, 1e-6), 0.0)
    val = cmax

    hue = np.zeros_like(cmax)
    nonzero = delta > 1e-6
    r_max = nonzero & (cmax == r)
    g_max = nonzero & (cmax == g) & (~r_max)
    b_max = nonzero & (~r_max) & (~g_max)

    hue[r_max] = ((g[r_max] - b[r_max]) / delta[r_max]) % 6.0
    hue[g_max] = ((b[g_max] - r[g_max]) / delta[g_max]) + 2.0
    hue[b_max] = ((r[b_max] - g[b_max]) / delta[b_max]) + 4.0
    hue = (hue / 6.0) % 1.0
    return hue, sat, val


def _adjust_tone_rgb(
    rgb: np.ndarray,
    lightness_delta: float = 0.0,
    sat_scale: float = 1.0,
    hue_shift: float = 0.0,
) -> np.ndarray:
    """Create a harmonious lighter, darker, or subtly hue-shifted tone variation."""
    r, g, b = (float(rgb[0]) / 255.0, float(rgb[1]) / 255.0, float(rgb[2]) / 255.0)
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    nh = (h + hue_shift) % 1.0
    nl = max(0.14, min(0.86, l + lightness_delta))
    ns = max(0.0, min(1.0, s * sat_scale))
    nr, ng, nb = colorsys.hls_to_rgb(nh, nl, ns)
    return np.array(
        [
            int(round(max(0.0, min(1.0, nr)) * 255.0)),
            int(round(max(0.0, min(1.0, ng)) * 255.0)),
            int(round(max(0.0, min(1.0, nb)) * 255.0)),
        ],
        dtype=np.uint8,
    )


def _fill_with_harmonious_tones(
    selected: List[np.ndarray],
    target_count: int,
) -> List[np.ndarray]:
    """Pad remaining swatch slots with harmonious lighter/darker/analogous tone variations."""
    if not selected:
        return [
            np.array(hex_to_rgb(c), dtype=np.uint8)
            for c in ("#3B82F6", "#2563EB", "#60A5FA", "#1D4ED8", "#93C5FD")[:target_count]
        ]

    # Candidate tone recipes ordered from most natural shade/tint to subtle analogous
    recipes = [
        (-0.18, 1.05, 0.0),
        (0.18, 0.92, 0.0),
        (-0.30, 1.08, 0.03),
        (0.28, 0.85, -0.03),
        (-0.10, 1.00, 0.06),
        (0.10, 0.95, -0.06),
        (-0.22, 0.90, -0.05),
        (0.22, 0.90, 0.05),
    ]

    bases = list(selected)
    for min_dist in (34.0, 20.0, 8.0):
        min_dist_sq = min_dist ** 2
        for base in bases:
            for l_delta, s_scale, h_shift in recipes:
                if len(selected) >= target_count:
                    return selected[:target_count]
                cand = _adjust_tone_rgb(base, lightness_delta=l_delta, sat_scale=s_scale, hue_shift=h_shift)
                if all(_color_distance_sq(cand, ex) >= min_dist_sq for ex in selected):
                    selected.append(cand)

    while len(selected) < target_count:
        selected.append(selected[len(selected) % len(bases)].copy())
    return selected[:target_count]


def _pick_from_buckets(
    pixels: np.ndarray,
    num_colors: int,
    prefer_vivid: bool = True,
) -> List[np.ndarray]:
    """Quantize pixels into 16x16x16 buckets, score by vibrancy & area, and pick distinct representatives."""
    if len(pixels) == 0:
        return []

    quant = (pixels // 16).astype(np.int32)
    keys = quant[:, 0] * 256 + quant[:, 1] * 16 + quant[:, 2]
    _unique_keys, inverse, counts = np.unique(keys, return_inverse=True, return_counts=True)

    total_px = float(max(1, len(pixels)))
    # Precompute candidate representative pixels & scores for top buckets
    top_bucket_indices = np.argsort(-counts)[:120]
    scored_candidates: List[Tuple[float, np.ndarray]] = []

    for b_idx in top_bucket_indices:
        bucket_pixels = pixels[inverse == b_idx]
        if len(bucket_pixels) == 0:
            continue
        median_rgb = np.median(bucket_pixels, axis=0)
        dists = np.sum((bucket_pixels.astype(np.float32) - median_rgb) ** 2, axis=1)
        rep_pixel = bucket_pixels[int(np.argmin(dists))]

        proportion = float(counts[b_idx]) / total_px
        if prefer_vivid:
            r, g, b = rep_pixel.astype(np.float32) / 255.0
            cmax = float(max(r, g, b))
            cmin = float(min(r, g, b))
            sat = (cmax - cmin) / cmax if cmax > 1e-6 else 0.0
            val = cmax
            # Favor vivid, representative packaging accents over washed-out/dull areas
            val_weight = 1.0 - 0.35 * abs(val - 0.56)
            score = (proportion ** 0.50) * (0.20 + 2.4 * sat) * max(0.35, val_weight)
        else:
            score = proportion

        scored_candidates.append((score, rep_pixel))

    scored_candidates.sort(key=lambda item: -item[0])

    selected: List[np.ndarray] = []
    for min_dist in (42.0, 26.0):
        min_dist_sq = min_dist ** 2
        for _score, rep_pixel in scored_candidates:
            if len(selected) >= num_colors:
                return selected
            if all(_color_distance_sq(rep_pixel, existing) >= min_dist_sq for existing in selected):
                selected.append(rep_pixel)
    return selected


def extract_dominant_colors(
    images: Sequence[Image.Image],
    num_colors: int = 5,
) -> List[str]:
    """
    Smart auto-detect of 5 representative colors from product RGBA images:
    1. Filters out transparent pixels and neutral/pale/near-white/near-black pixels first.
    2. Prioritizes vivid packaging accent colors by saturation & area proportion.
    3. Completes remaining slots with harmonious lighter/darker tone variations
       so white/neutral bottles with 1-2 accents stay vibrant instead of gray-dominated.
    4. Only falls back to neutrals if the entire product is genuinely monochrome/white/black.
    """
    if not images:
        return ["#3B82F6", "#10B981", "#F59E0B", "#EC4899", "#6366F1"][:num_colors]

    opaque_chunks: List[np.ndarray] = []
    for img in images:
        thumb = img.convert("RGBA")
        thumb.thumbnail((160, 160), Image.Resampling.BILINEAR)
        arr = np.asarray(thumb, dtype=np.uint8)
        rgb = arr[:, :, :3]
        alpha = arr[:, :, 3]
        opaque = rgb[alpha >= 128]
        if len(opaque) > 0:
            opaque_chunks.append(opaque)

    if not opaque_chunks:
        return ["#D1D5DB", "#9CA3AF", "#6B7280", "#4B5563", "#374151"][:num_colors]

    all_opaque = np.vstack(opaque_chunks)
    if len(all_opaque) > 16000:
        step = max(1, len(all_opaque) // 16000)
        all_opaque = all_opaque[::step]

    _hue, sat, val = _rgb_to_hsv_np(all_opaque)
    cmax = np.max(all_opaque, axis=1).astype(np.float32)
    cmin = np.min(all_opaque, axis=1).astype(np.float32)
    chroma = cmax - cmin

    # Primary vivid filter: exclude near-white, near-black, low-sat gray/beige, and washed-out pale pixels
    vivid_mask = (
        (val >= 0.10)
        & (val <= 0.95)
        & (sat >= 0.18)
        & (chroma >= 22.0)
        & ~((val > 0.88) & (sat < 0.28))
    )
    vivid_pixels = all_opaque[vivid_mask]

    # Relaxed colored filter for pastel/muted packaging (still rejects pure gray/white/black)
    if len(vivid_pixels) < max(20, int(0.008 * len(all_opaque))):
        soft_mask = (
            (val >= 0.09)
            & (val <= 0.95)
            & (sat >= 0.11)
            & (chroma >= 15.0)
        )
        soft_pixels = all_opaque[soft_mask]
        if len(soft_pixels) >= max(20, int(0.01 * len(all_opaque))):
            vivid_pixels = soft_pixels

    min_vivid_required = max(18, int(0.006 * len(all_opaque)))

    if len(vivid_pixels) >= min_vivid_required:
        selected = _pick_from_buckets(vivid_pixels, num_colors=num_colors, prefer_vivid=True)
        if len(selected) < num_colors:
            selected = _fill_with_harmonious_tones(selected, target_count=num_colors)
    else:
        # Monochrome / pure white / pure black product fallback
        non_extreme = all_opaque[
            ~((all_opaque[:, 0] > 246) & (all_opaque[:, 1] > 246) & (all_opaque[:, 2] > 246))
            & ~((all_opaque[:, 0] < 12) & (all_opaque[:, 1] < 12) & (all_opaque[:, 2] < 12))
        ]
        fallback_pool = non_extreme if len(non_extreme) >= 20 else all_opaque
        selected = _pick_from_buckets(fallback_pool, num_colors=num_colors, prefer_vivid=False)
        if len(selected) < num_colors:
            selected = _fill_with_harmonious_tones(selected, target_count=num_colors)

    return [rgb_to_hex((int(c[0]), int(c[1]), int(c[2]))) for c in selected[:num_colors]]


def pick_harmonious_gradient_colors(
    swatches: Sequence[str],
    num_stops: int = 2,
) -> List[str]:
    """
    Choose 2 or 3 harmonious gradient stops from product swatches.
    Ensures visual separation and smooth transitions ala Canva.
    """
    count = 3 if int(num_stops) >= 3 else 2
    valid = [s.upper() for s in swatches if is_valid_hex(s)]
    if not valid:
        defaults = ["#3B82F6", "#8B5CF6", "#EC4899"]
        return defaults[:count]

    rgbs = [np.array(hex_to_rgb(c), dtype=np.uint8) for c in valid]
    chosen: List[np.ndarray] = [rgbs[0]]

    # Pick remaining distinct colors from swatches first
    for min_dist in (45.0, 24.0):
        min_sq = min_dist ** 2
        for cand in rgbs[1:]:
            if len(chosen) >= count:
                break
            if all(_color_distance_sq(cand, ex) >= min_sq for ex in chosen):
                chosen.append(cand)
        if len(chosen) >= count:
            break

    # Fill any missing stop with a harmonious tone variation
    if len(chosen) < count:
        chosen = _fill_with_harmonious_tones(chosen, target_count=count)

    # For 3 stops, order smoothly by luminance (rich -> mid -> bright) for clean Canva-like flow
    if count == 3:
        chosen.sort(key=lambda c: compute_luminance((int(c[0]), int(c[1]), int(c[2]))))

    return [rgb_to_hex((int(c[0]), int(c[1]), int(c[2]))) for c in chosen[:count]]
