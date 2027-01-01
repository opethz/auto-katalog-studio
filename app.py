"""Entry point for Auto Katalog Studio."""

from __future__ import annotations

import os
import sys

# Pengaman mode pythonw (tanpa console) & OpenBLAS khusus Windows;
# di macOS Apple Silicon (M4) biarkan thread CPU/OMP penuh tanpa dibatasi.
if sys.platform == "win32":
    os.environ.setdefault("TQDM_DISABLE", "1")
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from ui.main_window import AutoKatalogApp


def main() -> None:
    app = AutoKatalogApp(BASE_DIR)
    app.mainloop()


if __name__ == "__main__":
    main()
