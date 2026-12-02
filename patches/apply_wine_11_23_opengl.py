#!/usr/bin/env python3
"""Deprecated alias for apply_wine_opengl_fixes.py.

The fixes are no longer restricted to Wine 11.23: the shared helper now
selects the right patch for every Wine release from 11.18 onwards.
"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from apply_wine_opengl_fixes import FIXES, MINIMUM, apply_fix, main  # noqa: E402,F401

if __name__ == "__main__":
    main()