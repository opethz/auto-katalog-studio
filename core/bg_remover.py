"""Lazy-loaded rembg (birefnet-general) background removal with SHA-256 memory cache."""

from __future__ import annotations

import hashlib
import io
import os
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple

import numpy as np
from PIL import Image, ImageOps


class _ModelDownloadProgress:
    """Pooch-compatible progressbar tracker emitting human-readable download progress."""

    def __init__(self, status_cb: Optional[Callable[[str], None]]) -> None:
        self.status_cb = status_cb
        self.total: int = 0
        self.downloaded: int = 0
        self._start_time: float = time.monotonic()
        self._last_emit: float = 0.0

    def reset(self) -> None:
        self.downloaded = 0

    def update(self, n: int) -> None:
        self.downloaded += int(n or 0)
        now = time.monotonic()
        if not self.status_cb:
            return
        if now - self._last_emit < 0.2 and (self.total <= 0 or self.downloaded < self.total):
            return
        self._last_emit = now

        dl_mb = self.downloaded / (1024.0 * 1024.0)
        elapsed = max(0.1, now - self._start_time)
        speed_mbs = dl_mb / elapsed

        if self.total > 0:
            total_mb = self.total / (1024.0 * 1024.0)
            pct = min(100, int(round(100.0 * min(self.downloaded, self.total) / float(self.total))))
            rem_mb = max(0.0, total_mb - dl_mb)
            eta_s = int(round(rem_mb / speed_mbs)) if speed_mbs > 0.05 else 0
            eta_txt = f" • ~{eta_s}s" if eta_s > 0 else ""
            self.status_cb(
                f"Mengunduh model birefnet-general: {pct}% ({dl_mb:.1f} MB / {total_mb:.1f} MB • {speed_mbs:.1f} MB/s{eta_txt})..."
            )
        else:
            self.status_cb(f"Mengunduh model birefnet-general: {dl_mb:.1f} MB ({speed_mbs:.1f} MB/s)...")

    def close(self) -> None:
        if self.status_cb and self.total > 0:
            total_mb = self.total / (1024.0 * 1024.0)
            self.status_cb(f"Mengunduh model birefnet-general: 100% ({total_mb:.1f} MB / {total_mb:.1f} MB)...")


def _ensure_safe_stdio() -> None:
    """Ensure stdout/stderr are writable and tqdm is disabled in pythonw mode."""
    os.environ.setdefault("TQDM_DISABLE", "1")
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


class BackgroundRemover:
    """Handles background removal with lazy model loading, resizing, alpha check, and caching."""

    MODEL_NAME = "birefnet-general"
    MAX_INPUT_DIM = 1400

    def __init__(self) -> None:
        self._session = None
        self._session_lock = threading.Lock()
        self._cache_lock = threading.Lock()
        # Key: (sha256_hex, remove_bg_enabled) -> trimmed RGBA PIL Image
        self._cache: Dict[Tuple[str, bool], Image.Image] = {}

    @staticmethod
    def compute_sha256(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    @staticmethod
    def has_transparency(img: Image.Image) -> bool:
        """Return True if the image already contains transparent pixels (alpha_min < 255)."""
        has_alpha_mode = img.mode in ("RGBA", "LA", "PA") or (
            img.mode == "P" and "transparency" in img.info
        )
        if not has_alpha_mode:
            return False
        rgba = img.convert("RGBA")
        alpha_arr = np.asarray(rgba.getchannel("A"), dtype=np.uint8)
        return int(alpha_arr.min()) < 255

    @staticmethod
    def trim_transparent(img: Image.Image, alpha_threshold: int = 8) -> Image.Image:
        """Crop outer transparent padding so product auto-fit is tight and accurate."""
        rgba = img.convert("RGBA")
        alpha = np.asarray(rgba.getchannel("A"), dtype=np.uint8)
        mask = alpha > alpha_threshold
        if not np.any(mask):
            return rgba
        ys, xs = np.where(mask)
        y1, y2 = int(ys.min()), int(ys.max()) + 1
        x1, x2 = int(xs.min()), int(xs.max()) + 1
        return rgba.crop((x1, y1, x2, y2))

    def _get_session(self, status_cb: Optional[Callable[[str], None]] = None):
        if self._session is not None:
            return self._session
        with self._session_lock:
            if self._session is None:
                _ensure_safe_stdio()
                import onnxruntime as ort
                import pooch
                from rembg import new_session
                from rembg.sessions.birefnet_general import BiRefNetSessionGeneral

                fname = f"{BiRefNetSessionGeneral.name()}.onnx"
                existing = BiRefNetSessionGeneral.resolve_existing(fname)
                if existing is None:
                    if status_cb:
                        status_cb("Mengunduh model birefnet-general: 0% (0.0 MB)...")
                    tracker = _ModelDownloadProgress(status_cb)
                    downloader = pooch.HTTPDownloader(progressbar=tracker)
                    checksum = (
                        None
                        if BiRefNetSessionGeneral.checksum_disabled()
                        else "md5:7a35a0141cbbc80de11d9c9a28f52697"
                    )
                    pooch.retrieve(
                        "https://github.com/danielgatis/rembg/releases/download/v0.0.0/BiRefNet-general-epoch_244.onnx",
                        checksum,
                        fname=fname,
                        path=BiRefNetSessionGeneral.model_dir(),
                        downloader=downloader,
                    )

                if status_cb:
                    status_cb(f"Memuat model {self.MODEL_NAME} ke memori...")
                sess_opts = ort.SessionOptions()
                cpu_count = os.cpu_count() or 4
                sess_opts.intra_op_num_threads = max(1, cpu_count - 1)
                self._session = new_session(self.MODEL_NAME, sess_opts=sess_opts)
        return self._session

    def process_bytes(
        self,
        raw_bytes: bytes,
        remove_bg: bool = True,
        status_cb: Optional[Callable[[str], None]] = None,
    ) -> Tuple[Image.Image, str]:
        """Return (trimmed_rgba_image, sha256_hash) from image bytes, using in-memory cache."""
        file_hash = self.compute_sha256(raw_bytes)
        cache_key = (file_hash, bool(remove_bg))

        with self._cache_lock:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached.copy(), file_hash

        with Image.open(io.BytesIO(raw_bytes)) as opened:
            img = ImageOps.exif_transpose(opened)
            img.load()

        already_transparent = self.has_transparency(img)

        if not remove_bg or already_transparent:
            result = self.trim_transparent(img.convert("RGBA"))
            with self._cache_lock:
                self._cache[cache_key] = result.copy()
                # Also populate the opposite cache entry if already transparent so toggle is instant
                if already_transparent:
                    self._cache[(file_hash, True)] = result.copy()
                    self._cache[(file_hash, False)] = result.copy()
            return result, file_hash

        # Resize proportionally to max 1400px before rembg to keep RAM low
        work_img = img.convert("RGB")
        w, h = work_img.size
        max_side = max(w, h)
        if max_side > self.MAX_INPUT_DIM:
            scale = self.MAX_INPUT_DIM / float(max_side)
            new_size = (max(1, int(round(w * scale))), max(1, int(round(h * scale))))
            work_img = work_img.resize(new_size, Image.Resampling.LANCZOS)

        session = self._get_session(status_cb=status_cb)
        if status_cb:
            status_cb("Menghapus background produk...")

        from rembg import remove

        removed = remove(work_img, session=session)
        if not isinstance(removed, Image.Image):
            removed = Image.open(io.BytesIO(removed))
        result = self.trim_transparent(removed.convert("RGBA"))

        with self._cache_lock:
            self._cache[cache_key] = result.copy()

        return result, file_hash

    def process_file(
        self,
        file_path: str | Path,
        remove_bg: bool = True,
        status_cb: Optional[Callable[[str], None]] = None,
    ) -> Tuple[Image.Image, str]:
        data = Path(file_path).read_bytes()
        return self.process_bytes(data, remove_bg=remove_bg, status_cb=status_cb)

    def clear_cache(self) -> None:
        with self._cache_lock:
            self._cache.clear()
