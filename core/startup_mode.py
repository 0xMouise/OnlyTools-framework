"""Shared startup mode and OnlySearch location helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Sequence


START_IN_TRAY_FLAG = "--start-in-tray"


def starts_in_tray(argv: Sequence[str]) -> bool:
    return START_IN_TRAY_FLAG in argv[1:]


def resolve_onlysearch_root(root: str | Path) -> Path:
    root = Path(root)
    current = root / "OnlySearch"
    if current.is_dir():
        return current
    legacy = root / "FoxTools"
    if legacy.is_dir():
        return legacy
    return current
