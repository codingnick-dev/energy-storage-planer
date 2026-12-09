#!/usr/bin/env python3
"""Build dist/energy_storage_planner.zip (folder energy_storage_planner, to unpack into custom_components)."""
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
src = root / "custom_components" / "energy_storage_planner"
out = root / "dist" / "energy_storage_planner.zip"
out.parent.mkdir(exist_ok=True)
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for f in sorted(src.rglob("*")):
        if f.is_file() and "__pycache__" not in f.parts:
            z.write(f, Path("energy_storage_planner") / f.relative_to(src))
print(f"Built: {out}")
