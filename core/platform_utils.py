"""Cross-platform OS utilities (Windows & macOS Apple Silicon) for Auto Katalog Studio."""

from __future__ import annotations

import ctypes
import io
import os
import subprocess
import sys
from pathlib import Path
from typing import Callable, List, Optional, Union
from urllib.parse import unquote, urlparse

from PIL import Image, ImageGrab

IS_WINDOWS: bool = sys.platform == "win32"
IS_MACOS: bool = sys.platform == "darwin"

_CLIPBOARD_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".gif"}


def default_bg_engine() -> str:
    """Return the default background removal engine for the current OS."""
    return "apple-vision" if IS_MACOS else "birefnet-general"


def shortcut_modifier_label() -> str:
    """Return 'Cmd' on macOS and 'Ctrl' on Windows/Linux."""
    return "Cmd" if IS_MACOS else "Ctrl"


def save_button_label() -> str:
    return f"Simpan JPG ({shortcut_modifier_label()}+S)"


def paste_button_label() -> str:
    return f"Paste ({shortcut_modifier_label()}+V)"


def bind_save_and_paste_shortcuts(
    root,
    on_save: Callable[[], None],
    on_paste: Callable[[], None],
) -> None:
    """Bind Save & Paste keyboard shortcuts (Command + Control on macOS, Control on Windows)."""
    root.bind_all("<Control-v>", lambda _e: on_paste())
    root.bind_all("<Control-V>", lambda _e: on_paste())
    root.bind_all("<Control-s>", lambda _e: on_save())
    root.bind_all("<Control-S>", lambda _e: on_save())

    if IS_MACOS:
        root.bind_all("<Command-v>", lambda _e: on_paste())
        root.bind_all("<Command-V>", lambda _e: on_paste())
        root.bind_all("<Command-s>", lambda _e: on_save())
        root.bind_all("<Command-S>", lambda _e: on_save())


def open_folder(path: Union[str, Path]) -> None:
    """Open a folder in the OS native file manager (Explorer on Windows, Finder on macOS)."""
    target = Path(path)
    target.mkdir(parents=True, exist_ok=True)
    if IS_WINDOWS:
        os.startfile(str(target))  # type: ignore[attr-defined]
    elif IS_MACOS:
        subprocess.Popen(["open", str(target)])
    else:
        subprocess.Popen(["xdg-open", str(target)])


def copy_image_to_clipboard(image: Image.Image) -> None:
    """Copy a PIL Image to the system clipboard (CF_DIB on Windows, NSPasteboard PNG/TIFF on macOS)."""
    if IS_WINDOWS:
        _copy_image_windows(image)
        return

    if IS_MACOS:
        _copy_image_macos(image)
        return

    raise RuntimeError("Copy gambar ke clipboard hanya didukung di Windows dan macOS.")


def _copy_image_windows(image: Image.Image) -> None:
    """Copy a PIL Image to the Windows clipboard as CF_DIB using ctypes."""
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


def _copy_image_macos(image: Image.Image) -> None:
    """Copy a PIL Image to macOS clipboard using AppKit.NSPasteboard (PNG + TIFF)."""
    try:
        import AppKit
        import Foundation
        import objc
    except ImportError as exc:
        raise RuntimeError(
            "PyObjC (AppKit) belum terpasang. Jalankan: pip install -r requirements-mac.txt"
        ) from exc

    png_buf = io.BytesIO()
    image.convert("RGBA").save(png_buf, format="PNG")
    png_bytes = png_buf.getvalue()

    tiff_buf = io.BytesIO()
    image.convert("RGBA").save(tiff_buf, format="TIFF")
    tiff_bytes = tiff_buf.getvalue()

    with objc.autorelease_pool():
        pb = AppKit.NSPasteboard.generalPasteboard()
        pb.clearContents()

        png_nsdata = Foundation.NSData.dataWithBytes_length_(png_bytes, len(png_bytes))
        tiff_nsdata = Foundation.NSData.dataWithBytes_length_(tiff_bytes, len(tiff_bytes))

        item = AppKit.NSPasteboardItem.alloc().init()
        ok_png = item.setData_forType_(png_nsdata, AppKit.NSPasteboardTypePNG)
        ok_tiff = item.setData_forType_(tiff_nsdata, AppKit.NSPasteboardTypeTIFF)
        ok_write = pb.writeObjects_([item])

        if not ok_write or (not ok_png and not ok_tiff):
            # Fallback to direct setData_forType_
            pb.clearContents()
            pb.declareTypes_owner_([AppKit.NSPasteboardTypePNG, AppKit.NSPasteboardTypeTIFF], None)
            ok1 = pb.setData_forType_(png_nsdata, AppKit.NSPasteboardTypePNG)
            ok2 = pb.setData_forType_(tiff_nsdata, AppKit.NSPasteboardTypeTIFF)
            if not (ok1 or ok2):
                raise RuntimeError("Gagal menulis gambar ke clipboard macOS.")


def get_clipboard_image_or_files() -> Optional[Union[Image.Image, List[str]]]:
    """
    Read image or copied image file paths from the OS clipboard.
    Returns a PIL.Image, a list of file paths (str), or None.
    """
    if IS_MACOS:
        mac_res = _get_clipboard_macos()
        if mac_res is not None:
            return mac_res

    try:
        clip = ImageGrab.grabclipboard()
    except Exception:
        return None

    if isinstance(clip, Image.Image):
        return clip
    if isinstance(clip, list):
        paths = [str(p) for p in clip if Path(str(p)).is_file()]
        return paths if paths else None
    return None


def _get_clipboard_macos() -> Optional[Union[Image.Image, List[str]]]:
    """Read copied Finder image files or PNG/TIFF/NSImage data from macOS NSPasteboard."""
    try:
        import AppKit
        import Foundation
        import objc
    except ImportError:
        return None

    with objc.autorelease_pool():
        pb = AppKit.NSPasteboard.generalPasteboard()

        # 1. Check copied Finder file URLs first (avoids grabbing low-res Finder icon TIFF!)
        file_paths: List[str] = []
        try:
            urls = pb.readObjectsForClasses_options_(
                [Foundation.NSURL],
                {AppKit.NSPasteboardURLReadingFileURLsOnlyKey: True},
            )
            if urls:
                for u in urls:
                    p = u.path()
                    if p and Path(str(p)).is_file():
                        file_paths.append(str(p))
        except Exception:
            pass

        if not file_paths:
            try:
                raw_files = pb.propertyListForType_("NSFilenamesPboardType")
                if raw_files:
                    for item in raw_files:
                        p = str(item)
                        if Path(p).is_file():
                            file_paths.append(p)
            except Exception:
                pass

        if not file_paths:
            try:
                url_str = pb.stringForType_(AppKit.NSPasteboardTypeFileURL)
                if url_str and str(url_str).startswith("file://"):
                    parsed = urlparse(str(url_str))
                    p = unquote(parsed.path)
                    if Path(p).is_file():
                        file_paths.append(p)
            except Exception:
                pass

        if file_paths:
            img_files = [p for p in file_paths if Path(p).suffix.lower() in _CLIPBOARD_IMAGE_EXTS]
            if img_files:
                return img_files

        # 2. Direct PNG or TIFF image bytes (screenshots, Copy Image from browser, Preview, etc.)
        for pb_type in (AppKit.NSPasteboardTypePNG, AppKit.NSPasteboardTypeTIFF):
            try:
                ns_data = pb.dataForType_(pb_type)
                if ns_data is not None and len(ns_data) > 0:
                    raw = bytes(ns_data)
                    with Image.open(io.BytesIO(raw)) as opened:
                        img = opened.convert("RGBA")
                        img.load()
                    return img
            except Exception:
                continue

        # 3. Generic NSImage fallback (handles JPEG/HEIC/WebP pasteboard representations)
        try:
            ns_img = AppKit.NSImage.alloc().initWithPasteboard_(pb)
            if ns_img is not None:
                tiff_data = ns_img.TIFFRepresentation()
                if tiff_data is not None and len(tiff_data) > 0:
                    with Image.open(io.BytesIO(bytes(tiff_data))) as opened:
                        img = opened.convert("RGBA")
                        img.load()
                    return img
        except Exception:
            pass

    return None


def get_scroll_increment() -> int:
    """Return canvas scroll increment in pixels tuned per OS."""
    return 12 if IS_MACOS else 18


def compute_mousewheel_scroll_units(event) -> Optional[int]:
    """
    Normalize MouseWheel events across Windows, macOS, and Linux.
    - Windows: preserves delta / 120 * 3 behavior.
    - macOS: uses raw event.delta directly (trackpad/mouse sends small +-1..+-5 values).
    - Linux: Button-4 / Button-5.
    """
    if IS_WINDOWS:
        delta = getattr(event, "delta", 0)
        if delta == 0:
            return None
        if abs(delta) >= 120:
            direction = int(-1 * (delta / 120))
            return direction * 3
        return -1 if delta > 0 else 1

    if IS_MACOS:
        delta = getattr(event, "delta", 0)
        if delta == 0:
            return None
        # macOS Tk: positive delta = scroll up (negative yview units), negative = scroll down
        return int(-delta)

    num = getattr(event, "num", 5)
    direction = -1 if num == 4 else 1
    return direction * 3


def register_process_fonts(fonts_dir: Path) -> str:
    """
    Register bundled Product Sans TTF privately for the current process if supported.
    Returns the UI font family name to use (Product Sans, or clean OS fallback).
    """
    if fonts_dir.exists():
        ttf_files = [
            ttf for ttf in sorted(fonts_dir.glob("*.ttf"))
            if "product" in ttf.name.lower()
        ]
        if IS_WINDOWS and ttf_files:
            loaded_any = False
            try:
                gdi32 = ctypes.windll.gdi32
                for ttf in ttf_files:
                    res = gdi32.AddFontResourceExW(str(ttf.resolve()), 0x10, 0)
                    if res > 0:
                        loaded_any = True
            except Exception:
                loaded_any = False
            if loaded_any:
                return "Product Sans"

        if IS_MACOS and ttf_files:
            loaded_any = False
            try:
                cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
                ct = ctypes.CDLL("/System/Library/Frameworks/CoreText.framework/CoreText")
                cf.CFURLCreateFromFileSystemRepresentation.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_char_p,
                    ctypes.c_long,
                    ctypes.c_bool,
                ]
                cf.CFURLCreateFromFileSystemRepresentation.restype = ctypes.c_void_p
                cf.CFRelease.argtypes = [ctypes.c_void_p]
                ct.CTFontManagerRegisterFontsForURL.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_uint32,
                    ctypes.c_void_p,
                ]
                ct.CTFontManagerRegisterFontsForURL.restype = ctypes.c_bool

                kCTFontManagerScopeProcess = 1
                for ttf in ttf_files:
                    path_bytes = str(ttf.resolve()).encode("utf-8")
                    url_ref = cf.CFURLCreateFromFileSystemRepresentation(
                        None, path_bytes, len(path_bytes), False
                    )
                    if url_ref:
                        try:
                            if ct.CTFontManagerRegisterFontsForURL(
                                url_ref, kCTFontManagerScopeProcess, None
                            ):
                                loaded_any = True
                        finally:
                            cf.CFRelease(url_ref)
            except Exception:
                loaded_any = False
            if loaded_any:
                return "Product Sans"

    if IS_MACOS:
        return "Helvetica Neue"
    return "Segoe UI"


def get_system_font_candidates(bold: bool = False) -> List[str]:
    """Return existing OS system font file paths for Pillow text rendering fallback."""
    candidates: List[str] = []
    if IS_WINDOWS:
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
    elif IS_MACOS:
        mac_paths = (
            [
                "/System/Library/Fonts/SFNS.ttf",
                "/System/Library/Fonts/HelveticaNeue.ttc",
                "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
                "/System/Library/Fonts/Helvetica.ttc",
            ]
            if bold
            else [
                "/System/Library/Fonts/SFNS.ttf",
                "/System/Library/Fonts/HelveticaNeue.ttc",
                "/System/Library/Fonts/Supplemental/Arial.ttf",
                "/System/Library/Fonts/Helvetica.ttc",
            ]
        )
        for p_str in mac_paths:
            if Path(p_str).exists():
                candidates.append(p_str)
    return candidates
