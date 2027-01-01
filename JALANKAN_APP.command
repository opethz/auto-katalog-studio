#!/bin/bash
set -e
cd "$(dirname "$0")"

if [ ! -f ".venv/bin/activate" ]; then
    echo "[ERROR] Virtual environment .venv tidak ditemukan."
    echo "Buat terlebih dahulu dengan:"
    echo "  python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements-mac.txt"
    exit 1
fi

source .venv/bin/activate
exec python app.py
