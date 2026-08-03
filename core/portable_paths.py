from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any


BUNDLED_PATHS = {
    "python_path": "python3/python.exe",
    "java8_path": "Java_path/Java_8_win/bin",
    "java11_path": "Java_path/Java_11_win/bin",
}


def settings_for_storage(settings: dict[str, Any], root: str | Path) -> dict:
    root_path = Path(root).resolve()
    result = copy.deepcopy(settings)
    for key, bundled in BUNDLED_PATHS.items():
        value = str(result.get(key, "") or "").strip()
        if value:
            result[key] = portable_path(value, root_path, bundled)
    background = str(result.get("custom_bg_path", "") or "").strip()
    if background:
        result["custom_bg_path"] = portable_path(background, root_path)
    for array_key in ("cli_python_interpreters", "cli_java_interpreters"):
        for item in result.get(array_key, []) or []:
            if isinstance(item, dict) and item.get("path"):
                item["path"] = portable_path(str(item["path"]), root_path)
    return result


def settings_for_runtime(settings: dict[str, Any], root: str | Path) -> dict:
    root_path = Path(root).resolve()
    result = copy.deepcopy(settings)
    for key in BUNDLED_PATHS:
        result[key] = runtime_path(str(result.get(key, "") or ""), root_path)
    background = str(result.get("custom_bg_path", "") or "").strip()
    if background:
        result["custom_bg_path"] = runtime_path(background, root_path)
    for array_key in ("cli_python_interpreters", "cli_java_interpreters"):
        for item in result.get(array_key, []) or []:
            if isinstance(item, dict) and item.get("path"):
                item["path"] = runtime_path(str(item["path"]), root_path)
    return result


def portable_path(
    value: str,
    root: Path,
    bundled_fallback: str | None = None,
) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    path = Path(text)
    if not path.is_absolute():
        return _slash(text)
    try:
        return _slash(str(path.resolve().relative_to(root)))
    except (OSError, ValueError):
        pass
    if bundled_fallback and _ends_with_path(text, bundled_fallback):
        candidate = root / Path(bundled_fallback)
        if candidate.exists():
            return _slash(bundled_fallback)
    return str(path)


def runtime_path(value: str, root: Path) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    path = Path(text)
    return str(path if path.is_absolute() else root / path)


def _ends_with_path(value: str, suffix: str) -> bool:
    normalized = os.path.normcase(value.replace("/", "\\").rstrip("\\"))
    expected = os.path.normcase(suffix.replace("/", "\\").rstrip("\\"))
    return normalized == expected or normalized.endswith("\\" + expected)


def _slash(value: str) -> str:
    return value.replace("\\", "/")
