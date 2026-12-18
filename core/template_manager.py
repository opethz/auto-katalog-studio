"""Dynamic Layer Template discovery, schema, CRUD, and validation."""

from __future__ import annotations

import json
import re
import shutil
import uuid
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image

LAYER_ROLES = [
    "Static",
    "Auto-Recolor",
    "Product Mask",
    "Text Slot",
    "Background",
    "Watermark",
]

LAYER_POSITIONS = [
    "Di Belakang Produk",
    "Di Depan Produk",
]

TEXT_STYLES = [
    "Horizontal",
    "Vertikal",
    "Kapsul Brand",
]

TEXT_ROTATIONS = [0, 90, 180, 270]

TEXT_SOURCES = [
    "Manual",
    "AI Kategori Produk",
    "AI Nama Brand",
    "AI Custom Prompt",
]

DEFAULT_CANVAS_SIZE = (1080, 1080)


def sanitize_folder_name(name: str) -> str:
    """Clean a template name for safe Windows directory usage."""
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", name.strip())
    cleaned = re.sub(r"\s+", "_", cleaned)
    cleaned = cleaned.strip("._ ")
    return cleaned or "Template_Baru"


@dataclass
class LayerConfig:
    id: str = field(default_factory=lambda: f"layer_{uuid.uuid4().hex[:8]}")
    name: str = "Layer Baru"
    role: str = "Static"
    position: str = "Di Depan Produk"
    file: str = ""
    visible: bool = True
    # Optional transient path used during editing before saving into template folder
    source_path: str = ""
    # Text Slot settings
    text_style: str = "Horizontal"
    text_source: str = "Manual"
    ai_prompt: str = ""
    default_text: str = ""
    x: int = 540
    y: int = 120
    max_width: int = 800
    max_height: int = 140
    font_size: int = 44
    align: str = "center"
    bold: bool = True
    auto_contrast: bool = True
    text_color: str = "#FFFFFF"
    capsule_use_recolor: bool = True
    rotation: Optional[int] = None
    # Watermark layer settings
    watermark_x: Optional[int] = None
    watermark_y: Optional[int] = None
    opacity: float = 1.0
    scale: float = 1.0

    def __post_init__(self) -> None:
        if self.rotation not in TEXT_ROTATIONS:
            self.rotation = 90 if self.text_style == "Vertikal" else 0
        try:
            self.opacity = max(0.1, min(1.0, float(self.opacity)))
        except (TypeError, ValueError):
            self.opacity = 1.0
        try:
            self.scale = max(0.2, min(2.0, float(self.scale)))
        except (TypeError, ValueError):
            self.scale = 1.0
        if self.watermark_x is not None:
            try:
                self.watermark_x = int(self.watermark_x)
            except (TypeError, ValueError):
                self.watermark_x = None
        if self.watermark_y is not None:
            try:
                self.watermark_y = int(self.watermark_y)
            except (TypeError, ValueError):
                self.watermark_y = None

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data.pop("source_path", None)
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "LayerConfig":
        valid_fields = {f.name for f in cls.__dataclass_fields__.values()}
        filtered: Dict[str, Any] = {}
        for k in valid_fields:
            if k in data and data.get(k) is not None:
                filtered[k] = data.get(k)
        if not filtered.get("id"):
            filtered["id"] = f"layer_{uuid.uuid4().hex[:8]}"
        if filtered.get("role") not in LAYER_ROLES:
            filtered["role"] = "Static"
        if filtered.get("position") not in LAYER_POSITIONS:
            filtered["position"] = (
                "Di Belakang Produk"
                if filtered["role"] == "Background"
                else "Di Depan Produk"
            )
        if filtered.get("text_style") not in TEXT_STYLES:
            filtered["text_style"] = "Horizontal"
        if filtered.get("text_source") not in TEXT_SOURCES:
            filtered["text_source"] = "Manual"
        rot = filtered.get("rotation")
        if rot is None or rot not in TEXT_ROTATIONS:
            filtered["rotation"] = 90 if filtered["text_style"] == "Vertikal" else 0
        return cls(**filtered)


@dataclass
class TemplateConfig:
    name: str = "Template Baru"
    folder_name: str = "Template_Baru"
    canvas_width: int = 1080
    canvas_height: int = 1080
    layers: List[LayerConfig] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "canvas_width": int(self.canvas_width),
            "canvas_height": int(self.canvas_height),
            "layers": [layer.to_dict() for layer in self.layers],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any], folder_name: str) -> "TemplateConfig":
        layers_raw = data.get("layers") or []
        layers = [LayerConfig.from_dict(item) for item in layers_raw if isinstance(item, dict)]
        return cls(
            name=str(data.get("name") or folder_name),
            folder_name=folder_name,
            canvas_width=int(data.get("canvas_width") or DEFAULT_CANVAS_SIZE[0]),
            canvas_height=int(data.get("canvas_height") or DEFAULT_CANVAS_SIZE[1]),
            layers=layers,
        )

    def get_text_slots(self) -> List[LayerConfig]:
        return [l for l in self.layers if l.role == "Text Slot" and l.visible]

    def get_watermark_layers(self) -> List[LayerConfig]:
        return [l for l in self.layers if l.role == "Watermark" and l.visible]


class TemplateManager:
    """Discovers, loads, saves, and duplicates dynamic layer templates."""

    def __init__(self, templates_dir: Path) -> None:
        self.templates_dir = Path(templates_dir)
        self.templates_dir.mkdir(parents=True, exist_ok=True)

    def list_templates(self) -> List[TemplateConfig]:
        """Return all valid templates (folders containing template.json)."""
        found: List[TemplateConfig] = []
        if not self.templates_dir.exists():
            return found

        for item in sorted(self.templates_dir.iterdir(), key=lambda p: p.name.lower()):
            if not item.is_dir():
                continue
            json_path = item / "template.json"
            if not json_path.exists():
                continue
            try:
                raw = json.loads(json_path.read_text(encoding="utf-8"))
                found.append(TemplateConfig.from_dict(raw, item.name))
            except Exception:
                continue
        return found

    def get_template_dir(self, folder_name: str) -> Path:
        return self.templates_dir / folder_name

    def resolve_layer_file(self, template: TemplateConfig, layer: LayerConfig) -> Optional[Path]:
        if layer.source_path and Path(layer.source_path).exists():
            return Path(layer.source_path)
        if not layer.file:
            return None
        candidate = self.templates_dir / template.folder_name / layer.file
        if candidate.exists():
            return candidate
        return None

    def check_image_size(
        self, image_path: str | Path, expected_size: Tuple[int, int] = DEFAULT_CANVAS_SIZE
    ) -> Tuple[bool, Tuple[int, int]]:
        """Return (matches_canvas, (width, height))."""
        with Image.open(image_path) as img:
            size = img.size
        return (size == expected_size, size)

    def save_template(
        self,
        template: TemplateConfig,
        old_folder_name: Optional[str] = None,
    ) -> TemplateConfig:
        """Persist template.json and copy all referenced PNG layer files."""
        target_folder_name = sanitize_folder_name(template.name)
        target_dir = self.templates_dir / target_folder_name

        # If renaming an existing template, avoid colliding with a different template unless intentional
        if old_folder_name and old_folder_name != target_folder_name:
            old_dir = self.templates_dir / old_folder_name
            if old_dir.exists() and not target_dir.exists():
                shutil.move(str(old_dir), str(target_dir))

        target_dir.mkdir(parents=True, exist_ok=True)
        template.folder_name = target_folder_name

        used_filenames = set()
        for idx, layer in enumerate(template.layers):
            if layer.role == "Text Slot":
                layer.file = ""
                layer.source_path = ""
                continue

            src: Optional[Path] = None
            if layer.source_path and Path(layer.source_path).exists():
                src = Path(layer.source_path)
            elif layer.file:
                existing = target_dir / layer.file
                if existing.exists():
                    src = existing
                elif old_folder_name:
                    old_file = self.templates_dir / old_folder_name / layer.file
                    if old_file.exists():
                        src = old_file

            if src and src.exists():
                dest_name = src.name
                # Ensure unique filename inside this template folder if two layers point to same filename from different paths
                dest_path = target_dir / dest_name
                if dest_name in used_filenames and src.resolve() != dest_path.resolve():
                    stem = src.stem
                    suffix = src.suffix or ".png"
                    dest_name = f"{stem}_{idx + 1}{suffix}"
                    dest_path = target_dir / dest_name

                if src.resolve() != dest_path.resolve():
                    shutil.copy2(str(src), str(dest_path))

                layer.file = dest_name
                layer.source_path = ""
                used_filenames.add(dest_name)

        json_path = target_dir / "template.json"
        json_path.write_text(
            json.dumps(template.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return template

    def clone_template_for_duplicate(self, source: TemplateConfig) -> TemplateConfig:
        """Create an in-memory copy of a template with absolute source_paths ready for editing/saving."""
        source_dir = self.templates_dir / source.folder_name
        cloned_layers: List[LayerConfig] = []
        for layer in source.layers:
            copy_layer = LayerConfig.from_dict(layer.to_dict())
            copy_layer.id = f"layer_{uuid.uuid4().hex[:8]}"
            if copy_layer.file:
                src_file = source_dir / copy_layer.file
                if src_file.exists():
                    copy_layer.source_path = str(src_file)
            cloned_layers.append(copy_layer)

        existing_names = {t.name.lower() for t in self.list_templates()}
        base_name = f"{source.name} Copy"
        candidate_name = base_name
        counter = 2
        while candidate_name.lower() in existing_names:
            candidate_name = f"{base_name} {counter}"
            counter += 1

        return TemplateConfig(
            name=candidate_name,
            folder_name=sanitize_folder_name(candidate_name),
            canvas_width=source.canvas_width,
            canvas_height=source.canvas_height,
            layers=cloned_layers,
        )
