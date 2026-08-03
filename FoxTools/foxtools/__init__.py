"""OnlySearch quick launcher (legacy package name retained)."""

import sys
from pathlib import Path

_vendor = Path(__file__).resolve().parent.parent / "vendor"
if _vendor.exists() and str(_vendor) not in sys.path:
    sys.path.insert(0, str(_vendor))

__version__ = "0.1.0"
