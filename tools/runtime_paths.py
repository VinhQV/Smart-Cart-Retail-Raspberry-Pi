"""Them pi/ vao sys.path cho cong cu va bai test V2."""
from pathlib import Path
import sys

PI_DIR = Path(__file__).resolve().parents[1] / "pi"
sys.path.insert(0, str(PI_DIR))
