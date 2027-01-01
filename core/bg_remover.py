"""Multi-engine background removal (Apple Vision Apple Silicon, ISNet CoreML, BiRefNet) with SHA-256 memory cache."""

from __future__ import annotations

import hashlib
import io
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

import numpy as np
from PIL import Image, ImageOps

from core.platform_utils import IS_MACOS, IS_WINDOWS, default_bg_engine

ENGINE_APPLE_VISION = "apple-vision"
ENGINE_ISNET_COREML = "isnet-coreml"
ENGINE_ISNET_CPU = "isnet-cpu"
ENGINE_BIREFNET = "birefnet-general"

MACOS_ENGINES = (
    ENGINE_APPLE_VISION,
    ENGINE_ISNET_COREML,
    ENGINE_BIREFNET,
)

ENGINE_STATUS_LABELS: Dict[str, str] = {
    ENGINE_APPLE_VISION: "Apple Vision (Apple Silicon)",
    ENGINE_ISNET_COREML: "ISNet CoreML",
    ENGINE_ISNET_CPU: "ISNet CPU",
    ENGINE_BIREFNET: "BiRefNet",
}


class _ModelDownloadProgress:
    """Pooch-compatible progressbar tracker emitting human-readable download progress."""

    def __init__(
        self,
        status_cb: Optional[Callable[[str], None]],
        model_label: str = "birefnet-general",
    ) -> None:
        self.status_cb = status_cb
        self.model_label = model_label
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
                f"Mengunduh model {self.model_label}: {pct}% ({dl_mb:.1f} MB / {total_mb:.1f} MB • {speed_mbs:.1f} MB/s{eta_txt})..."
            )
        else:
            self.status_cb(f"Mengunduh model {self.model_label}: {dl_mb:.1f} MB ({speed_mbs:.1f} MB/s)...")

    def close(self) -> None:
        if self.status_cb and self.total > 0:
            total_mb = self.total / (1024.0 * 1024.0)
            self.status_cb(
                f"Mengunduh model {self.model_label}: 100% ({total_mb:.1f} MB / {total_mb:.1f} MB)..."
            )


def _ensure_safe_stdio() -> None:
    """Ensure stdout/stderr are writable and tqdm is disabled in Windows pythonw mode."""
    if sys.platform != "win32":
        return
    os.environ.setdefault("TQDM_DISABLE", "1")
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _get_coreml_cache_dir() -> Path:
    cache_dir = Path.home() / ".cache" / "auto_katalog_studio" / "coreml_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir


class BackgroundRemover:
    """Handles background removal with OS-aware engines, lazy loading, resizing, alpha check, and caching."""

    MODEL_NAME = "birefnet-general"
    MAX_INPUT_DIM = 1400

    def __init__(self, engine: Optional[str] = None) -> None:
        self._engine: str = self.normalize_engine(engine)
        self._sessions: Dict[str, Any] = {}
        self._session_lock = threading.Lock()
        self._cache_lock = threading.Lock()
        self._coreml_unavailable: bool = False
        # Key: (sha256_hex, remove_bg_enabled, engine_id) -> trimmed RGBA PIL Image
        self._cache: Dict[Tuple[str, bool, str], Image.Image] = {}

    @classmethod
    def normalize_engine(cls, engine: Optional[str]) -> str:
        """Resolve a valid engine for the current OS (Windows always uses birefnet-general)."""
        if not IS_MACOS:
            return ENGINE_BIREFNET
        if engine in MACOS_ENGINES:
            return str(engine)
        return default_bg_engine()

    @classmethod
    def get_engine_status_label(cls, engine: str) -> str:
        return ENGINE_STATUS_LABELS.get(engine, engine)

    def get_engine(self) -> str:
        return self._engine

    def set_engine(self, engine: str) -> str:
        self._engine = self.normalize_engine(engine)
        return self._engine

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

    # ------------------------------------------------------------------
    # Engine 1 (macOS default): Native Apple Vision (ANE / GPU)
    # ------------------------------------------------------------------
    def _remove_with_apple_vision(
        self,
        work_img: Image.Image,
        status_cb: Optional[Callable[[str], None]] = None,
        input_was_transparent: bool = False,
    ) -> Image.Image:
        if sys.platform != "darwin":
            raise RuntimeError("Apple Vision hanya tersedia di macOS.")

        if status_cb:
            status_cb(f"Menghapus background ({self.get_engine_status_label(ENGINE_APPLE_VISION)})...")

        # Lazy import macOS frameworks inside darwin guard
        import Foundation
        import Quartz
        import Vision
        import objc

        try:
            import CoreImage as ci_mod  # type: ignore[import-not-found]
        except ImportError:
            # PyObjC bundles CIImage, CIContext, kCIFormatRGBA8 directly in Quartz
            ci_mod = Quartz

        # Normalize EXIF orientation & convert cleanly to RGB PNG bytes
        norm_img = ImageOps.exif_transpose(work_img).convert("RGB")
        png_in = io.BytesIO()
        norm_img.save(png_in, format="PNG")
        in_bytes = png_in.getvalue()

        with objc.autorelease_pool():
            ns_data = Foundation.NSData.dataWithBytes_length_(in_bytes, len(in_bytes))
            handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(ns_data, None)
            request = Vision.VNGenerateForegroundInstanceMaskRequest.alloc().init()

            ok, err = handler.performRequests_error_([request], None)
            if not ok or err is not None:
                raise RuntimeError(f"Vision request gagal: {err}")

            results = request.results()
            if not results:
                raise RuntimeError("Apple Vision tidak menemukan objek foreground.")

            observation = results[0]
            instances = observation.allInstances()
            if instances is None or instances.count() == 0:
                raise RuntimeError("Apple Vision tidak mendeteksi instance foreground.")

            pixel_buffer, mask_err = (
                observation.generateMaskedImageOfInstances_fromRequestHandler_croppedToInstancesExtent_error_(
                    instances,
                    handler,
                    False,
                    None,
                )
            )
            if pixel_buffer is None or mask_err is not None:
                raise RuntimeError(f"Gagal membuat masked image Apple Vision: {mask_err}")

            ci_image = ci_mod.CIImage.imageWithCVPixelBuffer_(pixel_buffer)
            ci_context = ci_mod.CIContext.contextWithOptions_(None)
            color_space = Quartz.CGColorSpaceCreateWithName(Quartz.kCGColorSpaceSRGB)
            if color_space is None:
                color_space = Quartz.CGColorSpaceCreateDeviceRGB()

            png_out_data = ci_context.PNGRepresentationOfImage_format_colorSpace_options_(
                ci_image,
                ci_mod.kCIFormatRGBA8,
                color_space,
                {},
            )
            if png_out_data is None:
                raise RuntimeError("CIContext gagal merender PNG dari hasil Apple Vision.")

            out_bytes = bytes(png_out_data)

        with Image.open(io.BytesIO(out_bytes)) as opened:
            rgba = opened.convert("RGBA")
            rgba.load()

        if rgba.width == 0 or rgba.height == 0:
            raise RuntimeError("Hasil RGBA Apple Vision kosong.")

        # Strict alpha mask validation: reject empty, too tiny (<3%), or unremoved solid (>98%)
        alpha_arr = np.asarray(rgba.getchannel("A"), dtype=np.uint8)
        if alpha_arr.size == 0 or int(alpha_arr.max()) <= 8:
            raise RuntimeError("Hasil mask Apple Vision kosong.")

        fg_ratio = float(np.count_nonzero(alpha_arr > 8)) / float(alpha_arr.size)
        if fg_ratio < 0.03:
            raise RuntimeError(
                f"Objek foreground Apple Vision terlalu kecil ({fg_ratio * 100:.1f}% < 3%)."
            )
        if not input_was_transparent and fg_ratio > 0.98:
            raise RuntimeError(
                f"Apple Vision gagal memotong latar ({fg_ratio * 100:.1f}% > 98% solid)."
            )

        return rgba

    # ------------------------------------------------------------------
    # Engine 2, 3 & 4: ONNX / rembg sessions (isnet-coreml, isnet-cpu, birefnet-general)
    # ------------------------------------------------------------------
    @staticmethod
    def _is_coreml_error(exc: BaseException) -> bool:
        msg = f"{type(exc).__name__}: {exc}".lower()
        markers = (
            "coreml",
            "mlmodel",
            "error in building plan",
            "onnxruntimeerror",
            "mlprogram",
            "coreml_cache",
        )
        return any(m in msg for m in markers)

    def _ensure_isnet_model_downloaded(
        self,
        status_cb: Optional[Callable[[str], None]] = None,
    ) -> str:
        import pooch
        from rembg.sessions.dis_general_use import DisSession

        model_name = DisSession.name()  # "isnet-general-use"
        fname = f"{model_name}.onnx"
        existing_file = DisSession.resolve_existing(fname)
        if existing_file is None:
            if status_cb:
                status_cb(f"Mengunduh model {model_name}: 0% (0.0 MB)...")
            tracker = _ModelDownloadProgress(status_cb, model_label=model_name)
            downloader = pooch.HTTPDownloader(progressbar=tracker)
            checksum = (
                None
                if DisSession.checksum_disabled()
                else "md5:fc16ebd8b0c10d971d3513d564d01e29"
            )
            pooch.retrieve(
                "https://github.com/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx",
                checksum,
                fname=fname,
                path=DisSession.model_dir(),
                downloader=downloader,
            )
        return model_name

    def _get_onnx_session(
        self,
        engine: str,
        status_cb: Optional[Callable[[str], None]] = None,
    ):
        existing_sess = self._sessions.get(engine)
        if existing_sess is not None:
            return existing_sess

        with self._session_lock:
            existing_sess = self._sessions.get(engine)
            if existing_sess is not None:
                return existing_sess

            _ensure_safe_stdio()
            import onnxruntime as ort
            import pooch
            from rembg import new_session

            if engine == ENGINE_ISNET_COREML:
                if self._coreml_unavailable:
                    raise RuntimeError("CoreMLExecutionProvider dinonaktifkan (fallback ke CPU).")

                model_name = self._ensure_isnet_model_downloaded(status_cb=status_cb)
                if status_cb:
                    status_cb(f"Memuat model {model_name} (CoreML)...")

                try:
                    sess_opts = ort.SessionOptions()
                    cache_dir = _get_coreml_cache_dir()
                    providers = [
                        (
                            "CoreMLExecutionProvider",
                            {
                                "ModelCacheDirectory": str(cache_dir),
                                "ModelFormat": "MLProgram",
                            },
                        ),
                        "CPUExecutionProvider",
                    ]
                    session = new_session(model_name, sess_opts=sess_opts, providers=providers)
                except Exception as exc:
                    self._coreml_unavailable = True
                    self._sessions.pop(ENGINE_ISNET_COREML, None)
                    raise RuntimeError(f"CoreML session gagal: {exc}") from exc

                self._sessions[engine] = session
                return session

            if engine == ENGINE_ISNET_CPU:
                model_name = self._ensure_isnet_model_downloaded(status_cb=status_cb)
                if status_cb:
                    status_cb(f"Memuat model {model_name} (CPU)...")

                sess_opts = ort.SessionOptions()
                cpu_count = os.cpu_count() or 4
                sess_opts.intra_op_num_threads = cpu_count
                session = new_session(
                    model_name,
                    sess_opts=sess_opts,
                    providers=["CPUExecutionProvider"],
                )
                self._sessions[engine] = session
                return session

            # Default / ENGINE_BIREFNET ("birefnet-general")
            from rembg.sessions.birefnet_general import BiRefNetSessionGeneral

            fname = f"{BiRefNetSessionGeneral.name()}.onnx"
            existing_file = BiRefNetSessionGeneral.resolve_existing(fname)
            if existing_file is None:
                if status_cb:
                    status_cb("Mengunduh model birefnet-general: 0% (0.0 MB)...")
                tracker = _ModelDownloadProgress(status_cb, model_label=self.MODEL_NAME)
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
            if IS_MACOS:
                # WAJIB paksa CPUExecutionProvider untuk BiRefNet di macOS (hindari hang kompilasi CoreML)
                # dan biarkan ONNX memakai seluruh performance core CPU penuh.
                sess_opts.intra_op_num_threads = cpu_count
                session = new_session(
                    self.MODEL_NAME,
                    sess_opts=sess_opts,
                    providers=["CPUExecutionProvider"],
                )
            else:
                # Windows: pertahankan 100% perilaku stabil sebelumnya
                sess_opts.intra_op_num_threads = max(1, cpu_count - 1)
                session = new_session(self.MODEL_NAME, sess_opts=sess_opts)

            self._sessions[engine] = session
            return session

    def _remove_with_onnx(
        self,
        work_img: Image.Image,
        engine: str,
        status_cb: Optional[Callable[[str], None]] = None,
    ) -> Image.Image:
        session = self._get_onnx_session(engine, status_cb=status_cb)
        if status_cb:
            label = self.get_engine_status_label(engine)
            status_cb(f"Menghapus background ({label})...")

        from rembg import remove

        try:
            removed = remove(work_img, session=session)
        except Exception:
            if engine == ENGINE_ISNET_COREML:
                self._coreml_unavailable = True
                with self._session_lock:
                    self._sessions.pop(ENGINE_ISNET_COREML, None)
            raise

        if not isinstance(removed, Image.Image):
            removed = Image.open(io.BytesIO(removed))
        rgba = removed.convert("RGBA")
        if rgba.width == 0 or rgba.height == 0:
            raise RuntimeError(f"Hasil RGBA dari {engine} kosong.")
        return rgba

    def _build_macos_fallback_chain(self, primary_engine: str) -> Tuple[str, ...]:
        """Build ordered macOS fallback chain respecting runtime CoreML availability."""
        if primary_engine == ENGINE_APPLE_VISION:
            chain = [ENGINE_APPLE_VISION]
            if not self._coreml_unavailable:
                chain.append(ENGINE_ISNET_COREML)
            chain.extend([ENGINE_ISNET_CPU, ENGINE_BIREFNET])
            return tuple(chain)
        if primary_engine == ENGINE_ISNET_COREML:
            chain = []
            if not self._coreml_unavailable:
                chain.append(ENGINE_ISNET_COREML)
            chain.extend([ENGINE_ISNET_CPU, ENGINE_BIREFNET])
            return tuple(chain)
        return (primary_engine,)

    def _remove_with_macos_fallback(
        self,
        work_img: Image.Image,
        primary_engine: str,
        status_cb: Optional[Callable[[str], None]] = None,
        input_was_transparent: bool = False,
    ) -> Tuple[Image.Image, str]:
        """Run macOS background removal with multi-tier fallback and CoreML crash protection."""
        chain = self._build_macos_fallback_chain(primary_engine)
        last_exc: Optional[Exception] = None
        failure_notes: list[str] = []

        for idx, eng in enumerate(chain):
            if eng == ENGINE_ISNET_COREML and self._coreml_unavailable:
                continue

            step_t0 = time.perf_counter()
            try:
                if eng == ENGINE_APPLE_VISION:
                    rgba = self._remove_with_apple_vision(
                        work_img,
                        status_cb=status_cb,
                        input_was_transparent=input_was_transparent,
                    )
                else:
                    rgba = self._remove_with_onnx(work_img, eng, status_cb=status_cb)

                step_elapsed = time.perf_counter() - step_t0
                if idx > 0 or eng != primary_engine:
                    used_label = self.get_engine_status_label(eng)
                    reason_summary = "; ".join(failure_notes) if failure_notes else "fallback otomatis"
                    print(
                        f"[BG] {reason_summary} -> fallback ke {used_label} ({step_elapsed:.1f}s)",
                        flush=True,
                    )
                    if status_cb:
                        status_cb(f"Fallback otomatis ke {used_label} ({step_elapsed:.1f}s)")
                return rgba, eng
            except Exception as exc:
                last_exc = exc
                eng_label = self.get_engine_status_label(eng)
                short_err = str(exc).splitlines()[0][:140]
                if eng == ENGINE_ISNET_COREML:
                    self._coreml_unavailable = True
                    with self._session_lock:
                        self._sessions.pop(ENGINE_ISNET_COREML, None)
                    print(
                        f"[BG] {eng_label} gagal ({short_err}) -> nonaktifkan CoreML, lanjut ke ISNet CPU...",
                        flush=True,
                    )
                else:
                    print(f"[BG] {eng_label} gagal ({short_err})", flush=True)

                failure_notes.append(f"{eng_label} gagal ({short_err})")

                next_candidates = [
                    c for c in chain[idx + 1 :] if not (c == ENGINE_ISNET_COREML and self._coreml_unavailable)
                ]
                if next_candidates and status_cb:
                    next_label = self.get_engine_status_label(next_candidates[0])
                    status_cb(f"{eng_label} dilewati -> mencoba {next_label}...")

        assert last_exc is not None
        raise last_exc

    def cache_emergency_fallback(
        self,
        raw_bytes: bytes,
        remove_bg: bool = True,
        engine: Optional[str] = None,
    ) -> Tuple[Image.Image, str]:
        """Convert raw image bytes to RGBA and store in cache as an emergency non-blocking fallback."""
        active_engine = self.normalize_engine(engine if engine is not None else self._engine)
        file_hash = self.compute_sha256(raw_bytes)
        cache_key = (file_hash, bool(remove_bg), active_engine)

        with Image.open(io.BytesIO(raw_bytes)) as opened:
            img = ImageOps.exif_transpose(opened).convert("RGBA")
            img.load()

        with self._cache_lock:
            self._cache[cache_key] = img.copy()
        return img, file_hash

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def process_bytes(
        self,
        raw_bytes: bytes,
        remove_bg: bool = True,
        status_cb: Optional[Callable[[str], None]] = None,
        engine: Optional[str] = None,
    ) -> Tuple[Image.Image, str]:
        """Return (trimmed_rgba_image, sha256_hash) from image bytes, using in-memory cache."""
        active_engine = self.normalize_engine(engine if engine is not None else self._engine)
        file_hash = self.compute_sha256(raw_bytes)
        cache_key = (file_hash, bool(remove_bg), active_engine)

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
                    self._cache[(file_hash, True, active_engine)] = result.copy()
                    self._cache[(file_hash, False, active_engine)] = result.copy()
            return result, file_hash

        # Resize proportionally to max 1400px before background removal to keep RAM low
        work_img = img.convert("RGB")
        w, h = work_img.size
        max_side = max(w, h)
        if max_side > self.MAX_INPUT_DIM:
            scale = self.MAX_INPUT_DIM / float(max_side)
            new_size = (max(1, int(round(w * scale))), max(1, int(round(h * scale))))
            work_img = work_img.resize(new_size, Image.Resampling.LANCZOS)

        t0 = time.perf_counter()
        used_engine = active_engine

        if IS_MACOS:
            removed, used_engine = self._remove_with_macos_fallback(
                work_img,
                primary_engine=active_engine,
                status_cb=status_cb,
                input_was_transparent=already_transparent,
            )
        else:
            removed = self._remove_with_onnx(work_img, active_engine, status_cb=status_cb)

        elapsed = time.perf_counter() - t0
        used_label = self.get_engine_status_label(used_engine)
        print(
            f"[BG Remover] Engine: {used_label} | Durasi: {elapsed:.2f} detik ({work_img.width}x{work_img.height})",
            flush=True,
        )

        result = self.trim_transparent(removed.convert("RGBA"))

        with self._cache_lock:
            self._cache[cache_key] = result.copy()

        return result, file_hash

    def process_file(
        self,
        file_path: str | Path,
        remove_bg: bool = True,
        status_cb: Optional[Callable[[str], None]] = None,
        engine: Optional[str] = None,
    ) -> Tuple[Image.Image, str]:
        data = Path(file_path).read_bytes()
        return self.process_bytes(data, remove_bg=remove_bg, status_cb=status_cb, engine=engine)

    def clear_cache(self) -> None:
        with self._cache_lock:
            self._cache.clear()
