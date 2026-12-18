"""Creates default studio starter templates on first run if templates/ is empty."""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw

from core.image_composer import load_font
from core.template_manager import LayerConfig, TemplateConfig, TemplateManager


def _create_minimalis_assets(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    W, H = 1080, 1080

    # 1. Soft studio background
    bg = Image.new("RGBA", (W, H), (245, 246, 248, 255))
    draw = ImageDraw.Draw(bg)
    # Subtle studio floor band + soft top-center light ellipse
    for i in range(60):
        alpha = int(18 * (1 - i / 60.0))
        pad = i * 8
        draw.ellipse(
            (180 - pad, 120 - pad // 2, 900 + pad, 760 + pad // 2),
            fill=(255, 255, 255, alpha),
        )
    draw.rectangle((0, 820, W, H), fill=(236, 239, 244, 255))
    bg.save(folder / "bg.png")

    # 2. Auto-Recolor border + bottom banner bar
    recolor = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    rdraw = ImageDraw.Draw(recolor)
    # Crisp outer frame
    rdraw.rectangle((24, 24, W - 24, H - 24), outline=(255, 255, 255, 255), width=12)
    # Bottom solid strip (Text Slots 2 & 3 sit right on top of this Auto-Recolor strip!)
    rdraw.rounded_rectangle((24, 895, W - 24, H - 24), radius=18, fill=(255, 255, 255, 255))
    recolor.save(folder / "frame_recolor.png")

    # 3. Product Mask (invisible area guide)
    mask = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    mdraw = ImageDraw.Draw(mask)
    mdraw.rectangle((140, 165, 940, 855), fill=(59, 130, 246, 180))
    mask.save(folder / "product_mask.png")

    # 4. Static Studio Badge (top right)
    badge = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    bdraw = ImageDraw.Draw(badge)
    bdraw.rounded_rectangle((835, 58, 1022, 110), radius=26, fill=(20, 20, 24, 225))
    font = load_font(20, bold=True)
    bdraw.text((928, 84), "100% ORIGINAL", font=font, fill=(248, 250, 252, 255), anchor="mm")
    badge.save(folder / "badge_original.png")


def _create_editorial_assets(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    W, H = 1080, 1080

    # 1. Warm editorial backdrop
    bg = Image.new("RGBA", (W, H), (249, 247, 243, 255))
    draw = ImageDraw.Draw(bg)
    draw.rounded_rectangle((155, 55, W - 45, H - 175), radius=36, fill=(255, 255, 255, 255))
    bg.save(folder / "bg_editorial.png")

    # 2. Left Auto-Recolor editorial strip + thin border
    strip = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(strip)
    sdraw.rounded_rectangle((36, 55, 126, H - 55), radius=24, fill=(255, 255, 255, 255))
    sdraw.rounded_rectangle((155, 55, W - 45, H - 175), radius=36, outline=(255, 255, 255, 255), width=6)
    strip.save(folder / "strip_recolor.png")

    # 3. Product Mask
    mask = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    mdraw = ImageDraw.Draw(mask)
    mdraw.rectangle((195, 105, W - 85, H - 215), fill=(16, 185, 129, 180))
    mask.save(folder / "product_mask.png")

    # 4. Static minimalist seal
    seal = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    s2 = ImageDraw.Draw(seal)
    s2.rounded_rectangle((845, 82, 1005, 128), radius=22, fill=(15, 17, 21, 230))
    font = load_font(19, bold=True)
    s2.text((925, 105), "NEW ARRIVAL", font=font, fill=(255, 255, 255, 255), anchor="mm")
    seal.save(folder / "seal_new.png")


def ensure_starter_templates(template_manager: TemplateManager) -> None:
    """Create starter templates only if no valid templates exist yet."""
    if template_manager.list_templates():
        return

    # Template 1: Katalog Minimalis
    t1_dir = template_manager.get_template_dir("Katalog_Minimalis")
    _create_minimalis_assets(t1_dir)
    t1 = TemplateConfig(
        name="Katalog Minimalis",
        folder_name="Katalog_Minimalis",
        canvas_width=1080,
        canvas_height=1080,
        layers=[
            LayerConfig(
                id="min_bg",
                name="Background Studio",
                role="Background",
                position="Di Belakang Produk",
                file="bg.png",
            ),
            LayerConfig(
                id="min_mask",
                name="Area Produk Utama",
                role="Product Mask",
                position="Di Belakang Produk",
                file="product_mask.png",
            ),
            LayerConfig(
                id="min_recolor",
                name="Frame & Banner Warna",
                role="Auto-Recolor",
                position="Di Depan Produk",
                file="frame_recolor.png",
            ),
            LayerConfig(
                id="min_badge",
                name="Badge Original",
                role="Static",
                position="Di Depan Produk",
                file="badge_original.png",
            ),
            LayerConfig(
                id="min_brand",
                name="Nama Brand (Kapsul)",
                role="Text Slot",
                position="Di Depan Produk",
                text_style="Kapsul Brand",
                text_source="AI Nama Brand",
                default_text="",
                x=540,
                y=96,
                max_width=520,
                max_height=76,
                font_size=30,
                align="center",
                bold=True,
                auto_contrast=True,
                capsule_use_recolor=True,
            ),
            LayerConfig(
                id="min_kategori",
                name="Kategori / Judul Produk",
                role="Text Slot",
                position="Di Depan Produk",
                text_style="Horizontal",
                text_source="AI Kategori Produk",
                default_text="SKINCARE ESSENTIALS",
                x=540,
                y=948,
                max_width=920,
                max_height=70,
                font_size=46,
                align="center",
                bold=True,
                auto_contrast=True,
            ),
            LayerConfig(
                id="min_sub",
                name="Subjudul / Promo",
                role="Text Slot",
                position="Di Depan Produk",
                text_style="Horizontal",
                text_source="Manual",
                default_text="READY STOCK  •  BPOM VERIFIED",
                x=540,
                y=1010,
                max_width=900,
                max_height=46,
                font_size=24,
                align="center",
                bold=False,
                auto_contrast=True,
            ),
        ],
    )
    template_manager.save_template(t1)

    # Template 2: Katalog Editorial
    t2_dir = template_manager.get_template_dir("Katalog_Editorial")
    _create_editorial_assets(t2_dir)
    t2 = TemplateConfig(
        name="Katalog Editorial",
        folder_name="Katalog_Editorial",
        canvas_width=1080,
        canvas_height=1080,
        layers=[
            LayerConfig(
                id="ed_bg",
                name="Background Editorial",
                role="Background",
                position="Di Belakang Produk",
                file="bg_editorial.png",
            ),
            LayerConfig(
                id="ed_mask",
                name="Area Produk Editorial",
                role="Product Mask",
                position="Di Belakang Produk",
                file="product_mask.png",
            ),
            LayerConfig(
                id="ed_strip",
                name="Strip Kiri & Bingkai",
                role="Auto-Recolor",
                position="Di Depan Produk",
                file="strip_recolor.png",
            ),
            LayerConfig(
                id="ed_seal",
                name="Badge New Arrival",
                role="Static",
                position="Di Depan Produk",
                file="seal_new.png",
            ),
            LayerConfig(
                id="ed_vert_brand",
                name="Brand Vertikal",
                role="Text Slot",
                position="Di Depan Produk",
                text_style="Vertikal",
                text_source="AI Nama Brand",
                default_text="STUDIO CATALOG",
                x=81,
                y=540,
                max_width=780,
                max_height=70,
                font_size=34,
                align="center",
                bold=True,
                auto_contrast=True,
            ),
            LayerConfig(
                id="ed_judul",
                name="Kategori Produk",
                role="Text Slot",
                position="Di Depan Produk",
                text_style="Horizontal",
                text_source="AI Kategori Produk",
                default_text="PRODUK PILIHAN",
                x=590,
                y=948,
                max_width=820,
                max_height=65,
                font_size=44,
                align="center",
                bold=True,
                auto_contrast=False,
                text_color="#141414",
            ),
            LayerConfig(
                id="ed_tagline",
                name="Highlight Produk (AI)",
                role="Text Slot",
                position="Di Depan Produk",
                text_style="Kapsul Brand",
                text_source="AI Custom Prompt",
                ai_prompt="Tulis 2-4 kata keunggulan singkat produk untuk badge katalog.",
                default_text="BEST QUALITY",
                x=590,
                y=1012,
                max_width=720,
                max_height=60,
                font_size=24,
                align="center",
                bold=True,
                auto_contrast=True,
                capsule_use_recolor=True,
            ),
        ],
    )
    template_manager.save_template(t2)
