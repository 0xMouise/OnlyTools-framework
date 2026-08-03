from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any


class UserData:
    """Shared OnlyTools/OnlySearch state keyed by stable tool ID."""

    def __init__(self, data_dir: Path, legacy_dir: Path | None = None):
        self.data_dir = data_dir
        self.alias_path = data_dir / "aliases.json"
        self.usage_path = data_dir / "usage.json"
        self.pins_path = data_dir / "pins.json"
        self.parameters_path = data_dir / "parameters.json"
        self.aliases: dict[str, list[str]] = {}
        self.usage: dict[str, dict[str, Any]] = {}
        self._usage_mtime_ns = 0
        self.pins: dict[str, str] = {}
        self.parameters: dict[str, dict[str, Any]] = {}
        self.load()
        if legacy_dir and legacy_dir.resolve() != data_dir.resolve():
            self.merge_legacy_directory(legacy_dir)

    def load(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.aliases = self._read_dict(self.alias_path)
        self.usage = self._read_dict(self.usage_path)
        self._usage_mtime_ns = self._mtime_ns(self.usage_path)
        self.pins = {
            str(slot): str(key)
            for slot, key in self._read_dict(self.pins_path).items()
            if str(slot) in {str(number) for number in range(1, 10)}
        }
        self.parameters = self._read_dict(self.parameters_path)

    def merge_legacy_directory(self, legacy_dir: Path) -> bool:
        marker = self.data_dir / ".foxtools-data-migrated"
        if marker.exists() or not legacy_dir.exists():
            return False
        legacy = UserData(legacy_dir)
        for name, aliases in legacy.aliases.items():
            current = self.aliases.setdefault(name, [])
            self.aliases[name] = list(dict.fromkeys([*current, *aliases]))
        for key, value in legacy.usage.items():
            target = self.usage.setdefault(key, {})
            target["count"] = max(
                int(target.get("count", 0)),
                int(value.get("count", 0)),
            )
            target["last_used"] = max(
                float(target.get("last_used", 0)),
                float(value.get("last_used", 0)),
            )
            if target.get("favorite") or value.get("favorite"):
                target["favorite"] = True
        for key, value in legacy.parameters.items():
            target = self.parameters.setdefault(key, {})
            target.setdefault("templates", {}).update(
                value.get("templates", {})
                if isinstance(value.get("templates", {}), dict)
                else {}
            )
            history = value.get("history", [])
            target["history"] = list(
                dict.fromkeys([*target.get("history", []), *history])
            )[:20]
        self.pins.update(legacy.pins)
        self._save_all()
        marker.write_text(
            f"Migrated from {legacy_dir}\nLegacy files retained as backup.\n",
            encoding="utf-8",
        )
        return True

    def migrate_tool_keys(self, mapping: dict[str, str]) -> bool:
        changed = False
        migrated_usage: dict[str, dict[str, Any]] = {}
        for old_key, value in self.usage.items():
            new_key = mapping.get(old_key, old_key)
            current = migrated_usage.setdefault(new_key, {})
            if isinstance(value, dict):
                current["count"] = max(
                    int(current.get("count", 0)),
                    int(value.get("count", 0)),
                )
                current["last_used"] = max(
                    float(current.get("last_used", 0)),
                    float(value.get("last_used", 0)),
                )
                if current.get("favorite") or value.get("favorite"):
                    current["favorite"] = True
            changed = changed or new_key != old_key

        migrated_parameters: dict[str, dict[str, Any]] = {}
        for old_key, value in self.parameters.items():
            new_key = mapping.get(old_key, old_key)
            target = migrated_parameters.setdefault(new_key, {})
            if isinstance(value, dict):
                templates = value.get("templates", {})
                if isinstance(templates, dict):
                    target.setdefault("templates", {}).update(templates)
                history = value.get("history", [])
                if isinstance(history, list):
                    existing = target.setdefault("history", [])
                    target["history"] = list(
                        dict.fromkeys([*existing, *history])
                    )[:20]
            changed = changed or new_key != old_key

        migrated_pins = {
            slot: mapping.get(key, key)
            for slot, key in self.pins.items()
        }
        changed = changed or migrated_pins != self.pins
        if not changed:
            return False

        for path in (
            self.usage_path,
            self.parameters_path,
            self.pins_path,
        ):
            if path.exists():
                backup = path.with_name(path.name + ".pre-tool-id.bak")
                if not backup.exists():
                    shutil.copy2(path, backup)
        self.usage = migrated_usage
        self.parameters = migrated_parameters
        self.pins = migrated_pins
        self._atomic_write(self.usage_path, self.usage)
        self._atomic_write(self.parameters_path, self.parameters)
        self._atomic_write(self.pins_path, self.pins)
        return True

    def aliases_for(self, name: str) -> list[str]:
        values = self.aliases.get(name, [])
        return [str(value).strip() for value in values if str(value).strip()]

    def set_aliases(self, name: str, aliases: list[str]) -> None:
        cleaned = list(dict.fromkeys(alias.strip() for alias in aliases if alias.strip()))
        if cleaned:
            self.aliases[name] = cleaned
        else:
            self.aliases.pop(name, None)
        self._atomic_write(self.alias_path, self.aliases)

    def usage_for(self, key: str) -> tuple[int, float]:
        self._refresh_usage()
        item = self.usage.get(key, {})
        return int(item.get("count", 0)), float(item.get("last_used", 0))

    def is_favorite(self, key: str) -> bool:
        self._refresh_usage()
        return bool(self.usage.get(key, {}).get("favorite", False))

    def toggle_favorite(self, key: str) -> bool:
        self._refresh_usage()
        current = self.usage.setdefault(key, {})
        current["favorite"] = not bool(current.get("favorite", False))
        self._write_usage()
        return bool(current["favorite"])

    def set_favorite(self, key: str, favorite: bool) -> bool:
        self._refresh_usage()
        current = self.usage.setdefault(key, {})
        changed = bool(current.get("favorite", False)) != favorite
        current["favorite"] = favorite
        self._write_usage()
        return changed

    def pin(self, slot: int, key: str) -> None:
        self.pins[str(slot)] = key
        self._atomic_write(self.pins_path, self.pins)

    def pinned_key(self, slot: int) -> str:
        return self.pins.get(str(slot), "")

    def slot_for(self, key: str) -> int | None:
        for slot, pinned_key in self.pins.items():
            if pinned_key == key:
                return int(slot)
        return None

    def templates_for(self, key: str) -> dict[str, str]:
        templates = self.parameters.get(key, {}).get("templates", {})
        return {
            str(name): str(params)
            for name, params in templates.items()
            if str(name).strip() and str(params).strip()
        } if isinstance(templates, dict) else {}

    def save_template(self, key: str, name: str, params: str) -> None:
        item = self.parameters.setdefault(key, {})
        templates = item.setdefault("templates", {})
        templates[name.strip()] = params.strip()
        self._atomic_write(self.parameters_path, self.parameters)

    def delete_template(self, key: str, name: str) -> None:
        templates = self.parameters.get(key, {}).get("templates", {})
        if isinstance(templates, dict):
            templates.pop(name, None)
        self._atomic_write(self.parameters_path, self.parameters)

    def template_params(self, key: str, name: str) -> str:
        return self.templates_for(key).get(name, "")

    def parameter_history(self, key: str) -> list[str]:
        history = self.parameters.get(key, {}).get("history", [])
        return [str(value) for value in history if str(value).strip()][:20]

    def record_parameters(self, key: str, params: str) -> None:
        params = params.strip()
        if not params:
            return
        item = self.parameters.setdefault(key, {})
        history = [params, *self.parameter_history(key)]
        item["history"] = list(dict.fromkeys(history))[:20]
        self._atomic_write(self.parameters_path, self.parameters)

    def record_launch(self, key: str) -> None:
        self._refresh_usage()
        current = self.usage.setdefault(key, {})
        current["count"] = int(current.get("count", 0)) + 1
        current["last_used"] = time.time()
        self._write_usage()

    def import_legacy_onefox(
        self,
        favorites: list[str],
        recents: list[str],
    ) -> None:
        self._refresh_usage()
        now = time.time()
        for key in favorites:
            self.usage.setdefault(key, {})["favorite"] = True
        for position, key in enumerate(reversed(recents)):
            current = self.usage.setdefault(key, {})
            current["count"] = max(1, int(current.get("count", 0)))
            current["last_used"] = max(
                float(current.get("last_used", 0)),
                now - len(recents) + position,
            )
        self._write_usage()

    def _save_all(self) -> None:
        self._atomic_write(self.alias_path, self.aliases)
        self._atomic_write(self.usage_path, self.usage)
        self._atomic_write(self.parameters_path, self.parameters)
        self._atomic_write(self.pins_path, self.pins)

    def _refresh_usage(self) -> None:
        current_mtime = self._mtime_ns(self.usage_path)
        if current_mtime and current_mtime != self._usage_mtime_ns:
            self.usage = self._read_dict(self.usage_path)
            self._usage_mtime_ns = current_mtime

    def _write_usage(self) -> None:
        self._atomic_write(self.usage_path, self.usage)
        self._usage_mtime_ns = self._mtime_ns(self.usage_path)

    @staticmethod
    def _mtime_ns(path: Path) -> int:
        try:
            return path.stat().st_mtime_ns
        except OSError:
            return 0

    @staticmethod
    def _read_dict(path: Path) -> dict:
        try:
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
            return payload if isinstance(payload, dict) else {}
        except (OSError, ValueError, TypeError):
            return {}

    @staticmethod
    def _atomic_write(path: Path, payload: dict) -> None:
        temporary = path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary.replace(path)
