from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QFileSystemWatcher, QObject, QTimer, pyqtSignal


class CatalogWatcher(QObject):
    """Watches OnlyTools catalog, including atomic file replacements."""

    changed = pyqtSignal()

    def __init__(self, onefox_root: Path, parent: QObject | None = None):
        super().__init__(parent)
        self._watcher = QFileSystemWatcher(self)
        self._watcher.fileChanged.connect(self._schedule)
        self._watcher.directoryChanged.connect(self._schedule)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(350)
        self._timer.timeout.connect(self._emit_change)
        self.set_root(onefox_root)

    def set_root(self, onefox_root: Path) -> None:
        existing = self._watcher.files() + self._watcher.directories()
        if existing:
            self._watcher.removePaths(existing)
        self.catalog_path = onefox_root / "config" / "tools.json"
        self.config_dir = self.catalog_path.parent
        self._attach_paths()

    def _attach_paths(self) -> None:
        watched = set(self._watcher.files() + self._watcher.directories())
        paths: list[str] = []
        if self.config_dir.exists() and str(self.config_dir) not in watched:
            paths.append(str(self.config_dir))
        if self.catalog_path.exists() and str(self.catalog_path) not in watched:
            paths.append(str(self.catalog_path))
        if paths:
            self._watcher.addPaths(paths)

    def _schedule(self, _path: str = "") -> None:
        self._timer.start()

    def _emit_change(self) -> None:
        # OnlyTools saves JSON atomically, which replaces the watched inode.
        self._attach_paths()
        self.changed.emit()
