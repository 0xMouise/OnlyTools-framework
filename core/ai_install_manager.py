from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import shutil
import tempfile
from typing import Any

from .ai_installer import AIInstallEngine, InstallError
from .catalog_repository import CatalogRepository


@dataclass(slots=True)
class InstalledAsset:
    tool: dict[str, Any]
    root: Path | None
    entry: Path | None
    status: str
    status_text: str
    file_count: int
    size: int


@dataclass(slots=True)
class UninstallResult:
    name: str
    removed_root: Path
    residual_path: Path | None = None


class AIInstallManager:
    def __init__(
        self,
        root: Path | str,
        repository: CatalogRepository | None = None,
    ):
        self.root = Path(root).resolve()
        self.repository = repository or CatalogRepository(self.root)
        self.engine = AIInstallEngine(self.root, self.repository)
        self.ai_root = (self.root / "tools" / "ai_installed").absolute()
        self.uninstall_staging = self.root / "config" / "uninstall_staging"

    @staticmethod
    def is_managed(tool: dict[str, Any]) -> bool:
        return (
            str(tool.get("group", "")).strip() == "AI Installed"
            or bool(tool.get("install_sha256"))
        )

    def list_assets(self, calculate_missing: bool = True) -> list[InstalledAsset]:
        snapshot = self.repository.load()
        assets = []
        for tool in snapshot.tools:
            if not self.is_managed(tool):
                continue
            root = self._install_root(tool)
            entry = self._entry_path(tool)
            if root is None:
                status, status_text = "unsafe", "安装目录不在 AI 管理区"
            elif not root.exists():
                status, status_text = "missing", "安装目录丢失"
            elif entry is None or not entry.exists():
                status, status_text = "broken", "启动入口丢失"
            else:
                status, status_text = "healthy", "就绪"
            file_count = int(tool.get("install_files", 0) or 0)
            size = int(tool.get("install_size", 0) or 0)
            if (
                calculate_missing
                and root is not None
                and root.exists()
                and (not file_count or not size)
            ):
                file_count, size = self.engine._tree_stats(root)
            assets.append(
                InstalledAsset(
                    tool=tool,
                    root=root,
                    entry=entry,
                    status=status,
                    status_text=status_text,
                    file_count=file_count,
                    size=size,
                )
            )
        return sorted(
            assets,
            key=lambda item: str(item.tool.get("installed_at", "")),
            reverse=True,
        )

    def repair_metadata(self, tool_id: str) -> dict[str, Any]:
        snapshot = self.repository.load()
        index, tool = self._find_tool(snapshot.tools, tool_id)
        if not self.is_managed(tool):
            raise InstallError("该工具不是 AI 安装记录。")
        root = self._install_root(tool)
        entry = self._entry_path(tool)
        if root is None:
            raise InstallError("安装目录不在 tools/ai_installed 安全管理区。")
        if not root.exists():
            raise InstallError("安装目录不存在，无法修复元数据。")
        if entry is None or not entry.exists():
            raise InstallError("启动入口不存在，请先在工具编辑页重新选择入口。")
        files, size = self.engine._tree_stats(root)
        updated = dict(tool)
        updated.update(
            {
                "install_root": str(root),
                "install_files": files,
                "install_size": size,
                "install_scope": str(tool.get("install_scope") or "full"),
                "installed_at": str(
                    tool.get("installed_at")
                    or datetime.fromtimestamp(
                        root.stat().st_mtime,
                        tz=timezone.utc,
                    ).isoformat()
                ),
            }
        )
        tools = list(snapshot.tools)
        tools[index] = updated
        self.repository.save(tools, snapshot.categories, expected=snapshot)
        return updated

    def uninstall(self, tool_id: str) -> UninstallResult:
        snapshot = self.repository.load()
        index, tool = self._find_tool(snapshot.tools, tool_id)
        if not self.is_managed(tool):
            raise InstallError("只允许从这里卸载 AI 安装的工具。")
        root = self._install_root(tool)
        if root is None:
            raise InstallError("安装目录不在 tools/ai_installed 安全管理区。")
        if not root.exists():
            raise InstallError("安装目录已经不存在，请使用“仅移除卡片”。")

        shared = [
            item
            for position, item in enumerate(snapshot.tools)
            if position != index and self._install_root(item) == root
        ]
        if shared:
            names = "、".join(str(item.get("name", "")) for item in shared[:3])
            raise InstallError(f"该目录还被其他工具卡片使用：{names}")

        self.uninstall_staging.mkdir(parents=True, exist_ok=True)
        temporary = Path(
            tempfile.mkdtemp(prefix="remove_", dir=self.uninstall_staging)
        )
        staged_root = temporary / root.name
        moved = False
        try:
            shutil.move(
                self.engine._io_path(root),
                self.engine._io_path(staged_root),
            )
            moved = True
            tools = list(snapshot.tools)
            tools.pop(index)
            self.repository.save(tools, snapshot.categories, expected=snapshot)
        except Exception as exc:
            if moved and staged_root.exists() and not root.exists():
                try:
                    shutil.move(
                        self.engine._io_path(staged_root),
                        self.engine._io_path(root),
                    )
                except OSError:
                    pass
            self.engine._remove_tree(temporary)
            if isinstance(exc, InstallError):
                raise
            raise InstallError(f"卸载失败，已尝试恢复工具目录：{exc}") from exc

        self.engine._remove_tree(temporary)
        residual = temporary if temporary.exists() else None
        return UninstallResult(
            name=str(tool.get("name", "")),
            removed_root=root,
            residual_path=residual,
        )

    def remove_missing_card(self, tool_id: str) -> None:
        snapshot = self.repository.load()
        index, tool = self._find_tool(snapshot.tools, tool_id)
        if not self.is_managed(tool):
            raise InstallError("只允许移除 AI 安装记录。")
        root = self._install_root(tool)
        if root is not None and root.exists():
            raise InstallError("安装目录仍然存在，请使用安全卸载。")
        tools = list(snapshot.tools)
        tools.pop(index)
        self.repository.save(tools, snapshot.categories, expected=snapshot)

    def _install_root(self, tool: dict[str, Any]) -> Path | None:
        raw_root = str(tool.get("install_root", "") or "").strip()
        candidate = Path(raw_root) if raw_root else None
        if candidate is None:
            entry = self._entry_path(tool)
            if entry is None:
                return None
            try:
                relative = entry.absolute().relative_to(self.ai_root)
            except ValueError:
                return None
            if not relative.parts:
                return None
            candidate = self.ai_root / relative.parts[0]
        if not candidate.is_absolute():
            candidate = self.root / candidate
        candidate = candidate.absolute()
        try:
            relative = candidate.relative_to(self.ai_root)
        except ValueError:
            return None
        if len(relative.parts) != 1:
            return None
        return candidate

    def _entry_path(self, tool: dict[str, Any]) -> Path | None:
        raw = str(tool.get("path", "") or "").strip()
        if not raw:
            return None
        normalized = raw.replace("\\", "/")
        if normalized.casefold().startswith("/tools/"):
            return (self.root / normalized.lstrip("/")).absolute()
        path = Path(raw)
        if not path.is_absolute():
            path = self.root / "tools" / path
        return path.absolute()

    @staticmethod
    def _find_tool(
        tools: list[dict[str, Any]],
        tool_id: str,
    ) -> tuple[int, dict[str, Any]]:
        for index, tool in enumerate(tools):
            current_id =str (tool .get ("_tool_id")or"")
            current_name =str (tool .get ("name")or"")
            if tool_id in (current_id ,current_name ):
                return index, tool
        raise InstallError("找不到对应的 AI 安装记录。")
