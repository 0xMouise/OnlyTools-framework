from __future__ import annotations

import hashlib
import json
import time
import zipfile
from pathlib import Path


class BackupManager:
    FILES = (
        "config.json",
        "data/aliases.json",
        "data/usage.json",
        "data/pins.json",
        "data/parameters.json",
    )

    def __init__(self, project_root: Path, retain: int = 10):
        self.root = project_root
        self.backup_dir = project_root / "backups"
        self.state_path = self.backup_dir / "state.json"
        self.retain = retain

    def create_if_changed(self, force: bool = False) -> Path | None:
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        digest = self._digest()
        state = self._read_state()
        if not force and digest and state.get("digest") == digest:
            return None
        stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{time.time_ns() % 1_000_000:06d}"
        target = self.backup_dir / f"foxtools-{stamp}.zip"
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            for relative in self.FILES:
                source = self.root / relative
                if source.exists():
                    archive.write(source, relative)
        self.state_path.write_text(
            json.dumps({"digest": digest, "latest": target.name}, indent=2),
            encoding="utf-8",
        )
        self._prune()
        return target

    def restore_latest(self) -> Path:
        backups = self.list_backups()
        if not backups:
            raise FileNotFoundError("没有可恢复的 OnlySearch 配置备份")
        latest = backups[0]
        with zipfile.ZipFile(latest, "r") as archive:
            for relative in self.FILES:
                if relative not in archive.namelist():
                    continue
                destination = self.root / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                temporary = destination.with_suffix(destination.suffix + ".restore")
                temporary.write_bytes(archive.read(relative))
                temporary.replace(destination)
        return latest

    def list_backups(self) -> list[Path]:
        if not self.backup_dir.exists():
            return []
        return sorted(self.backup_dir.glob("foxtools-*.zip"), reverse=True)

    def _digest(self) -> str:
        digest = hashlib.sha256()
        for relative in self.FILES:
            path = self.root / relative
            if path.exists():
                digest.update(relative.encode())
                digest.update(path.read_bytes())
        return digest.hexdigest()

    def _read_state(self) -> dict:
        try:
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
            return payload if isinstance(payload, dict) else {}
        except (OSError, ValueError):
            return {}

    def _prune(self) -> None:
        for old in self.list_backups()[self.retain :]:
            old.unlink(missing_ok=True)
