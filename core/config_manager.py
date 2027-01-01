"""Persistent configuration manager for Auto Katalog Studio."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict

from core.platform_utils import default_bg_engine

DEFAULT_CONFIG: Dict[str, Any] = {
    "watermark_path": "",
    "watermark_enabled": False,
    "watermark_x": None,
    "watermark_y": None,
    "watermark_opacity": 1.0,
    "watermark_scale": 1.0,
    "auto_remove_bg": True,
    "bg_engine": default_bg_engine(),
    "drop_shadow": True,
    "layout_mode": "Grup/Satuan",
    "product_scale": 100,
    "text_color_mode": "Auto",
    "last_template": "",
    "gemini_api_key": "",
    "gemini_model": "gemini-3.5-flash-lite",
}


class ConfigManager:
    """Loads and saves application settings in config.json."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)
        self.config_path = self.base_dir / "config.json"
        self.data: Dict[str, Any] = dict(DEFAULT_CONFIG)
        self.load()

    def load(self) -> Dict[str, Any]:
        if self.config_path.exists():
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    merged = dict(DEFAULT_CONFIG)
                    merged.update(raw)
                    if not merged.get("bg_engine"):
                        merged["bg_engine"] = default_bg_engine()
                    self.data = merged
            except Exception:
                self.data = dict(DEFAULT_CONFIG)
        else:
            self.save()
        return self.data

    def save(self) -> None:
        try:
            self.config_path.write_text(
                json.dumps(self.data, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception:
            pass

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def set(self, key: str, value: Any, auto_save: bool = True) -> None:
        self.data[key] = value
        if auto_save:
            self.save()

    def get_api_key(self) -> str:
        key = (self.data.get("gemini_api_key") or "").strip()
        if not key:
            key = os.environ.get("GEMINI_API_KEY", "").strip()
        return key
