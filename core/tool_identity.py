from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Any
import uuid


SCHEMA_VERSION = 1
TOOL_NAMESPACE = uuid.UUID("5cf31e3e-287d-5a87-9ee1-1471fb2d9ce1")


def portable_tool_path(raw_path: str, root: Path) -> str:
    normalized = str(raw_path or "").strip().replace("/", "\\")
    root_text = str(root.resolve()).rstrip("\\")
    lexical_root = str(root.absolute()).rstrip("\\")
    candidates = [
        root_text + "\\tools\\",
        lexical_root + "\\tools\\",
        "\\tools\\",
    ]
    lowered = normalized.casefold()
    for prefix in candidates:
        if lowered.startswith(prefix.casefold()):
            relative = normalized[len(prefix):].lstrip("\\")
            return ("tools\\" + relative).replace("\\", "/")
    return normalized.replace("\\", "/")


def canonical_tool_path(raw_path: str, root: Path) -> str:
    return portable_tool_path(raw_path, root).casefold()


def legacy_fingerprint(tool: dict[str, Any], root: Path) -> str:
    identity = {
        "name": str(tool.get("name", "")).strip().casefold(),
        "category": str(tool.get("category", "")).strip().casefold(),
        "path": canonical_tool_path(str(tool.get("path", "")), root),
        "type": str(tool.get("type", "")).strip().casefold(),
    }
    payload = json.dumps(
        identity,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def stable_tool_id(fingerprint: str) -> str:
    return str(uuid.uuid5(TOOL_NAMESPACE, fingerprint))


class ToolIdentityStore:
    def __init__(self, root: Path | str):
        self.root = Path(root).resolve()
        self.path = self.root / "config" / "tool_ids.json"

    def sync(self, tools: list[dict[str, Any]]) -> dict[str, str]:
        existing = self._read()
        active_existing = existing.get("tools", {})
        orphan_existing = existing.get("orphans", {})
        active: dict[str, dict[str, str]] = {}
        seen: set[str] = set()

        for tool in tools:
            fingerprint = legacy_fingerprint(tool, self.root)
            if fingerprint in seen:
                raise ValueError(
                    "工具身份冲突：存在名称、分类、路径和类型完全相同的记录"
                )
            seen.add(fingerprint)
            previous = active_existing.get(fingerprint) or orphan_existing.get(
                fingerprint
            )
            tool_id = (
                str(previous.get("tool_id"))
                if isinstance(previous, dict) and previous.get("tool_id")
                else str(tool.get("_tool_id") or stable_tool_id(fingerprint))
            )
            active[fingerprint] = self._entry(tool, tool_id)
            tool["_tool_id"] = tool_id

        active_ids = {entry["tool_id"] for entry in active.values()}
        orphans = {
            fingerprint: entry
            for fingerprint, entry in {**orphan_existing, **active_existing}.items()
            if fingerprint not in active
            and isinstance(entry, dict)
            and entry.get("tool_id") not in active_ids
        }
        payload = {
            "schema_version": SCHEMA_VERSION,
            "namespace": str(TOOL_NAMESPACE),
            "tools": active,
            "orphans": orphans,
        }
        if payload != existing:
            self._atomic_write(payload)
        return {
            fingerprint: entry["tool_id"]
            for fingerprint, entry in active.items()
        }

    def _entry(
        self,
        tool: dict[str, Any],
        tool_id: str,
    ) -> dict[str, str]:
        return {
            "tool_id": tool_id,
            "name": str(tool.get("name", "")).strip(),
            "category": str(tool.get("category", "")).strip(),
            "path": canonical_tool_path(str(tool.get("path", "")), self.root),
            "type": str(tool.get("type", "")).strip(),
        }

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {
                "schema_version": SCHEMA_VERSION,
                "namespace": str(TOOL_NAMESPACE),
                "tools": {},
                "orphans": {},
            }
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"无法读取工具身份文件：{exc}") from exc
        if not isinstance(payload, dict):
            raise ValueError("工具身份文件根节点必须是对象")
        return payload

    def _atomic_write(self, payload: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            suffix=".tmp",
            prefix=".tool_ids_",
            dir=self.path.parent,
        )
        temporary_path = Path(temporary)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_path, self.path)
        except Exception:
            temporary_path.unlink(missing_ok=True)
            raise
