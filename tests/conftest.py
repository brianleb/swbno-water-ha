"""Load the HA-independent modules without running the integration's __init__."""

from __future__ import annotations

from pathlib import Path
import sys
import types

PACKAGE = "custom_components.swbno"
PACKAGE_DIR = Path(__file__).resolve().parents[1] / "custom_components" / "swbno"

if PACKAGE not in sys.modules:
    module = types.ModuleType(PACKAGE)
    module.__path__ = [str(PACKAGE_DIR)]
    sys.modules[PACKAGE] = module
