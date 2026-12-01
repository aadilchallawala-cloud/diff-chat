"""Compatibility entry point for the live sandbox checks."""
import runpy
from pathlib import Path

if __name__ == "__main__":
    runpy.run_path(str(Path(__file__).with_name("sandbox_test.py")), run_name="__main__")
