#!/usr/bin/env python3
"""Baut dist/speicher_planer.zip (Ordner speicher_planer, zum Entpacken in custom_components)."""
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
src = root / "custom_components" / "speicher_planer"
out = root / "dist" / "speicher_planer.zip"
out.parent.mkdir(exist_ok=True)
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for f in sorted(src.rglob("*")):
        if f.is_file() and "__pycache__" not in f.parts:
            z.write(f, Path("speicher_planer") / f.relative_to(src))
print(f"Gebaut: {out}")
