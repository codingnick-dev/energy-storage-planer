import sys
from pathlib import Path

# Kern ohne Home Assistant als Top-Level-Paket "core" importierbar machen.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "speicher_planer"))
