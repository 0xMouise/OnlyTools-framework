"""Small, allow-listed file bridge from OnlySearch to the OnlyTools UI."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Mapping


ALLOWED_ACTIONS = frozenset({"detail", "edit", "delete"})


class SearchActionBridge:
    def __init__(self, request_file: str | Path):
        self.request_file = Path(request_file)

    def submit(self, action: str, tool: Mapping[str, Any]) -> None:
        if action not in ALLOWED_ACTIONS:
            raise ValueError(f"unsupported search action: {action}")
        payload = {"action": action, "tool": dict(tool)}
        self.request_file.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.request_file.with_suffix(self.request_file.suffix + ".tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
        os.replace(temporary, self.request_file)

    def take(self) -> dict[str, Any] | None:
        if not self.request_file.exists():
            return None
        try:
            payload = json.loads(self.request_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = None
        finally:
            try:
                self.request_file.unlink(missing_ok=True)
            except OSError:
                pass
        if not isinstance(payload, dict):
            return None
        action = payload.get("action")
        tool = payload.get("tool")
        if action not in ALLOWED_ACTIONS or not isinstance(tool, dict):
            return None
        return {"action": action, "tool": tool}
