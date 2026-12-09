import sys
from pathlib import Path

# Make the core importable as top-level package "core" without Home Assistant.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "energy_storage_planner"))
