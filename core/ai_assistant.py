"""Optional Gemini AI assistant for automatic catalog text and file naming."""

from __future__ import annotations

import io
import json
import re
import threading
import time
from typing import Dict, List, Optional

from PIL import Image

from core.template_manager import LayerConfig

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"

SYSTEM_PROMPT = """Kamu adalah asisten katalog e-commerce untuk produk kecantikan, skincare, dan kosmetik.
Tugasmu membaca foto kemasan produk dan mengembalikan HANYA JSON valid tanpa markdown atau teks tambahan.

Aturan ekstraksi:
- "brand": Nama merek resmi yang terlihat jelas di kemasan (mis. "SKIN1004", "SKINTIFIC", "SOMETHINC", "NPURE", "THE ORIGINOTE", "SEA MAKEUP"). Gunakan kapitalisasi resmi merek. Kosongkan "" jika merek tidak terlihat atau tidak yakin.
- "jenis_produk": Kategori singkat produk (maksimal 1–2 kata, Title Case), seperti "Sunscreen", "Cushion", "Moisturizer", "Serum", "Cleanser", "Toner", "Micellar Water", "Loose Powder", "Compact Powder", "Lip Tint", "Lip Balm", "Setting Spray", atau kategori paling relevan lainnya. Jangan masukkan nama varian panjang, ukuran (ml/gr), SPF, klaim marketing, atau kata "Original/BPOM".
- Untuk setiap Text Slot bertanda AI pada template, isi secara singkat, rapi, dan selaras dengan brand/jenis_produk sesuai label slotnya.

Format output wajib JSON:
{
  "brand": "",
  "jenis_produk": "",
  "slots": {}
}"""


def compress_image_for_ai(img: Image.Image, max_dim: int = 768, quality: int = 80) -> bytes:
    """Create an in-memory 768x768 RGB JPEG (white background if transparent) without altering original."""
    copy_img = img.copy()
    if copy_img.mode in ("RGBA", "LA", "PA") or (copy_img.mode == "P" and "transparency" in copy_img.info):
        rgba = copy_img.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        rgb_img = Image.alpha_composite(bg, rgba).convert("RGB")
    else:
        rgb_img = copy_img.convert("RGB")

    rgb_img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    rgb_img.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()


class AIAssistant:
    """Calls google-genai with client reuse, thinking disabled, and compact JSON output."""

    MODEL_NAME = DEFAULT_GEMINI_MODEL

    def __init__(self) -> None:
        self._client = None
        self._client_key: str = ""
        self._client_lock = threading.Lock()

    def _get_client(self, api_key: str):
        from google import genai
        from google.genai import types

        with self._client_lock:
            if self._client is None or self._client_key != api_key:
                self._client = genai.Client(
                    api_key=api_key,
                    http_options=types.HttpOptions(timeout=25000),
                )
                self._client_key = api_key
            return self._client

    def analyze_product(
        self,
        api_key: str,
        product_image: Image.Image,
        text_slots: List[LayerConfig],
        model_name: str = DEFAULT_GEMINI_MODEL,
    ) -> Dict[str, object]:
        """
        Return dict:
        {
            "brand": str,
            "jenis_produk": str,
            "slots": {layer_id: str, ...},
            "duration_sec": float,
        }
        """
        key = (api_key or "").strip()
        if not key:
            raise ValueError("API Key Gemini belum diisi. Klik tombol API Key di header untuk mengatur.")

        target_model = (model_name or "").strip() or self.MODEL_NAME
        from google.genai import types

        ai_slots = [s for s in text_slots if s.text_source != "Manual"]
        slot_instructions = []
        for s in ai_slots:
            if s.text_source == "AI Nama Brand":
                desc = "Nama brand resmi produk jika terlihat jelas di kemasan (kosongkan '' jika tidak terlihat)."
            elif s.text_source == "AI Kategori Produk":
                desc = "Kategori singkat produk (maks 1-2 kata Title Case, contoh: Sunscreen, Cushion, Moisturizer, Serum)."
            else:
                custom = (s.ai_prompt or "").strip() or f"Teks katalog singkat untuk slot '{s.name}'"
                desc = f"Instruksi khusus: {custom}"
            slot_instructions.append(f'- "{s.id}" (label: "{s.name}", gaya: {s.text_style}): {desc}')

        slots_block = "\n".join(slot_instructions) if slot_instructions else "- (tidak ada slot AI tambahan)"

        user_prompt = (
            "Analisis foto produk terlampir.\n"
            "Daftar slot bertanda AI yang harus diisi di object \"slots\" (gunakan key persis seperti ID di bawah):\n"
            f"{slots_block}\n"
        )

        t0 = time.perf_counter()
        jpeg_bytes = compress_image_for_ai(product_image, max_dim=768, quality=80)
        client = self._get_client(key)
        contents = [
            types.Part.from_bytes(data=jpeg_bytes, mime_type="image/jpeg"),
            user_prompt,
        ]

        cfg_kwargs = dict(
            system_instruction=SYSTEM_PROMPT,
            response_mime_type="application/json",
            temperature=0.2,
            max_output_tokens=256,
        )

        try:
            t_cfg = (
                types.ThinkingConfig(thinking_level="MINIMAL")
                if "3" in target_model
                else types.ThinkingConfig(thinking_budget=0)
            )
            config = types.GenerateContentConfig(
                **cfg_kwargs,
                thinking_config=t_cfg,
            )
            response = client.models.generate_content(
                model=target_model,
                contents=contents,
                config=config,
            )
        except Exception as exc:
            msg = str(exc).lower()
            if "thinking" in msg or "budget" in msg or "invalid_argument" in msg or "400" in msg:
                response = client.models.generate_content(
                    model=target_model,
                    contents=contents,
                    config=types.GenerateContentConfig(**cfg_kwargs),
                )
            else:
                raise

        elapsed = time.perf_counter() - t0
        try:
            print(f"[AI] Gemini ({target_model}) selesai dalam {elapsed:.2f}s ({len(jpeg_bytes) // 1024} KB)")
        except Exception:
            pass

        raw_text = (getattr(response, "text", None) or "").strip()
        raw_text = re.sub(r"^```(?:json)?\s*", "", raw_text, flags=re.IGNORECASE)
        raw_text = re.sub(r"\s*```$", "", raw_text)

        parsed: Dict[str, object] = {}
        if raw_text:
            try:
                loaded = json.loads(raw_text)
                if isinstance(loaded, dict):
                    parsed = loaded
            except json.JSONDecodeError:
                match = re.search(r"\{.*\}", raw_text, flags=re.DOTALL)
                if match:
                    try:
                        loaded = json.loads(match.group(0))
                        if isinstance(loaded, dict):
                            parsed = loaded
                    except Exception:
                        parsed = {}

        brand = str(parsed.get("brand") or "").strip()
        jenis = str(parsed.get("jenis_produk") or "").strip()
        raw_slots = parsed.get("slots") if isinstance(parsed.get("slots"), dict) else {}

        slots_out: Dict[str, str] = {}
        for s in ai_slots:
            if s.id in raw_slots and raw_slots[s.id] is not None:
                slots_out[s.id] = str(raw_slots[s.id]).strip()
            elif s.text_source == "AI Nama Brand":
                slots_out[s.id] = brand
            elif s.text_source == "AI Kategori Produk":
                slots_out[s.id] = jenis

        return {
            "brand": brand,
            "jenis_produk": jenis,
            "slots": slots_out,
            "duration_sec": elapsed,
        }
