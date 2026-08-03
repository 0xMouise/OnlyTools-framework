from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import time
from typing import Any

from .ai_install_manager import AIInstallManager
from .ai_installer import AIInstallEngine, InstallError
from .catalog_repository import CatalogRepository
from services.tool_health import ToolHealthChecker


@dataclass(slots=True)
class HealthIssue:
    issue_id: str
    severity: str
    area: str
    title: str
    detail: str
    suggestion: str
    fix_action: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class HealthReport:
    issues: list[HealthIssue]
    scanned_at: float
    tool_count: int

    @property
    def counts(self) -> dict[str, int]:
        values = {"critical": 0, "warning": 0, "info": 0}
        for issue in self.issues:
            values[issue.severity] = values.get(issue.severity, 0) + 1
        values["healthy"] = int(not any(
            issue.severity in ("critical", "warning") for issue in self.issues
        ))
        return values


class HealthCenter:
    STALE_SECONDS = 3600

    def __init__(
        self,
        root: Path | str,
        repository: CatalogRepository | None = None,
    ):
        self.root = Path(root).resolve()
        self.repository = repository or CatalogRepository(self.root)
        self.tool_checker = ToolHealthChecker(str(self.root / "tools"))
        self.ai_manager = AIInstallManager(self.root, self.repository)
        self.engine = AIInstallEngine(self.root, self.repository)

    def scan(
        self,
        tools: list[dict[str, Any]] | None = None,
        categories: list[str] | None = None,
        settings: dict[str, Any] | None = None,
    ) -> HealthReport:
        issues: list[HealthIssue] = []
        issues.extend(self._check_config_files())
        if tools is None or categories is None:
            try:
                snapshot = self.repository.load()
                tools = snapshot.tools
                categories = snapshot.categories
                if snapshot.revision == 0 and tools:
                    issues.append(self._issue(
                        "catalog.revision",
                        "warning",
                        "配置",
                        "目录修订信息不匹配",
                        "catalog.meta.json 与当前工具配置的内容哈希不一致。",
                        "下次保存目录时会重新生成修订信息。",
                    ))
            except Exception as exc:
                tools, categories = [], []
                issues.append(self._issue(
                    "catalog.load",
                    "critical",
                    "配置",
                    "工具目录无法加载",
                    str(exc),
                    "先从备份恢复配置，再重新扫描。",
                ))
        settings = settings if settings is not None else self._read_settings()
        tools = list(tools or [])
        categories = list(categories or [])

        issues.extend(self._check_asset_links())
        issues.extend(self._check_runtime(settings))
        issues.extend(self._check_tools(tools))
        issues.extend(self._check_duplicates(tools))
        issues.extend(self._check_categories(tools, categories))
        try:
            issues.extend(self._check_ai_assets(tools))
        except Exception as exc:
            issues.append(self._issue(
                "ai.scan_failed",
                "warning",
                "AI 资产",
                "AI 资产状态暂时无法读取",
                str(exc),
                "检查工具目录配置后重新扫描；本次不会修改任何资产。",
            ))
        issues.extend(self._check_staging())
        issues.sort(
            key=lambda issue: (
                {"critical": 0, "warning": 1, "info": 2}.get(issue.severity, 3),
                issue.area,
                issue.title,
            )
        )
        return HealthReport(
            issues=issues,
            scanned_at=time.time(),
            tool_count=len(tools),
        )

    def apply_fix(self, issue: HealthIssue) -> str:
        action = str(issue.fix_action or "")
        if action == "clean_staging":
            raw_path = str(issue.metadata.get("path", ""))
            target = Path(raw_path).absolute()
            allowed = {
                (self.root / "config" / "install_staging").absolute(),
                (self.root / "config" / "uninstall_staging").absolute(),
            }
            if target.parent not in allowed:
                raise InstallError("暂存路径不在允许的清理范围。")
            if not target.exists():
                return "暂存目录已经不存在。"
            age = time.time() - target.stat().st_mtime
            if age < self.STALE_SECONDS:
                raise InstallError("该暂存任务不足一小时，拒绝自动清理。")
            self.engine._remove_tree(target)
            if target.exists():
                raise InstallError("暂存目录未能完全清理，请手动检查。")
            return "过期暂存目录已清理。"
        if action == "repair_ai_metadata":
            tool_id = str(issue.metadata.get("tool_id", ""))
            self.ai_manager.repair_metadata(tool_id)
            return "AI 安装元数据已重新计算。"
        raise InstallError("该问题没有可自动执行的安全修复。")

    def _check_config_files(self) -> list[HealthIssue]:
        issues = []
        for name in ("tools.json", "categories.json", "settings.json"):
            path = self.root / "config" / name
            if not path.exists():
                issues.append(self._issue(
                    f"config.missing.{name}",
                    "critical",
                    "配置",
                    f"{name} 不存在",
                    str(path),
                    "从备份恢复文件，避免继续写入空配置。",
                ))
                continue
            try:
                json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError) as exc:
                issues.append(self._issue(
                    f"config.invalid.{name}",
                    "critical",
                    "配置",
                    f"{name} 无法解析",
                    str(exc),
                    "不要覆盖原文件；应先预览 .bak 后恢复。",
                ))
                continue
            backup = path.with_name(path.name + ".bak")
            if not backup.exists():
                issues.append(self._issue(
                    f"config.backup.{name}",
                    "info",
                    "配置",
                    f"{name} 尚无自动备份",
                    "目录至少成功保存一次后才会生成对应 .bak。",
                    "当前不需要操作。",
                ))
        return issues

    def _check_asset_links(self) -> list[HealthIssue]:
        issues = []
        for name in ("tools", "python3", "Java_path"):
            path = self.root / name
            if not path.exists():
                issues.append(self._issue(
                    f"asset.missing.{name}",
                    "critical",
                    "框架",
                    f"{name} 目录不可用",
                    str(path),
                    "恢复目录或重新建立正确的目录联接。",
                ))
                continue
            is_junction = bool(
                getattr(path, "is_junction", lambda: False)()
            )
            if is_junction or path.is_symlink():
                issues.append(self._issue(
                    f"asset.shared.{name}",
                    "info",
                    "框架",
                    f"{name} 当前为共享目录联接",
                    f"{path} 仍依赖外部资产位置。",
                    "这是当前共享资产模式；迁移为完全独立版本前请勿删除共享资产目录。",
                ))
        return issues

    def _check_runtime(self, settings: dict[str, Any]) -> list[HealthIssue]:
        issues = []
        checks = (
            ("python_path", "Python", "python.exe"),
            ("java8_path", "Java 8", "java.exe"),
            ("java11_path", "Java 11", "java.exe"),
        )
        for key, label, expected in checks:
            raw = str(settings.get(key, "") or "")
            if not raw.strip():
                issues.append(self._issue(
                    f"runtime.missing.{key}",
                    "critical",
                    "运行环境",
                    f"{label} 入口未配置",
                    "设置值为空。",
                    "在设置页选择正确的解释器。",
                ))
                continue
            path = self._resolve_setting_path(raw)
            candidate = path
            if path.is_dir():
                candidate = path / expected
            if not candidate.exists():
                issues.append(self._issue(
                    f"runtime.missing.{key}",
                    "critical",
                    "运行环境",
                    f"{label} 入口不可用",
                    f"配置：{raw}\n解析：{candidate}",
                    "在设置页重新选择正确的解释器。",
                ))

        for group, expected_token in (
            ("cli_python_interpreters", "python"),
            ("cli_java_interpreters", "java"),
        ):
            for index, item in enumerate(settings.get(group, []) or []):
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name", "") or f"条目 {index + 1}")
                path = self._resolve_setting_path(str(item.get("path", "")))
                executable = path.name.casefold()
                if not path.exists():
                    issues.append(self._issue(
                        f"runtime.custom_missing.{group}.{index}",
                        "warning",
                        "运行环境",
                        f"自定义解释器“{name}”不存在",
                        str(path),
                        "删除失效条目或重新选择解释器。",
                    ))
                elif expected_token not in executable:
                    issues.append(self._issue(
                        f"runtime.custom_type.{group}.{index}",
                        "warning",
                        "运行环境",
                        f"“{name}”的解释器类型可能不匹配",
                        f"{group} 当前指向 {path.name}",
                        f"该列表预期使用包含 {expected_token} 的可执行文件。",
                    ))
        default_python = str(settings.get("cli_default_python", "") or "").strip()
        python_items = settings.get("cli_python_interpreters", []) or []
        selected = next((
            item for item in python_items
            if isinstance(item, dict)
            and str(item.get("name", "")).strip() == default_python
        ), None)
        if default_python and selected:
            selected_name = Path(str(selected.get("path", ""))).name.casefold()
            if "python" not in selected_name:
                issues.append(self._issue(
                    "runtime.default_python_type",
                    "warning",
                    "运行环境",
                    "默认 Python 解释器类型不匹配",
                    f"“{default_python}”当前指向 {selected_name or '空路径'}。",
                    "在设置页将默认 Python 切换到真实 python.exe。",
                ))
        return issues

    def _check_tools(self, tools: list[dict[str, Any]]) -> list[HealthIssue]:
        missing = self.tool_checker.get_missing_tools(tools)
        issues = []
        for tool in missing[:50]:
            name = str(tool.get("name", "未命名工具"))
            issues.append(self._issue(
                f"tool.missing.{tool.get('_tool_id') or name}",
                "warning",
                "工具",
                f"{name} 的启动入口丢失",
                str(tool.get("path", "") or "未配置路径"),
                "打开工具详情并编辑路径；不会自动搜索替代文件。",
            ))
        if len(missing) > 50:
            issues.append(self._issue(
                "tool.missing.overflow",
                "warning",
                "工具",
                "还有更多启动入口丢失",
                f"列表仅显示前 50 项，共 {len(missing)} 项。",
                "导出健康报告后批量核对工具包。",
            ))
        return issues

    def _check_duplicates(self, tools: list[dict[str, Any]]) -> list[HealthIssue]:
        issues = []
        by_name: dict[str, list[str]] = {}
        by_path: dict[str, list[str]] = {}
        for tool in tools:
            name = str(tool.get("name", "")).strip()
            path = str(tool.get("path", "")).strip()
            if name:
                by_name.setdefault(name.casefold(), []).append(name)
            if path:
                by_path.setdefault(path.replace("\\", "/").casefold(), []).append(name)
        duplicate_names = [values for values in by_name.values() if len(values) > 1]
        duplicate_paths = [values for values in by_path.values() if len(values) > 1]
        if duplicate_names:
            issues.append(self._issue(
                "catalog.duplicate_names",
                "warning",
                "目录",
                "存在重复工具名称",
                "；".join(" / ".join(values) for values in duplicate_names[:10]),
                "逐项确认后改名，不提供自动删除。",
            ))
        if duplicate_paths:
            issues.append(self._issue(
                "catalog.duplicate_paths",
                "warning",
                "目录",
                "多个卡片使用同一启动入口",
                "；".join(" / ".join(values) for values in duplicate_paths[:10]),
                "共享入口可能是预期行为，请人工确认。",
            ))
        return issues

    def _check_categories(
        self,
        tools: list[dict[str, Any]],
        categories: list[str],
    ) -> list[HealthIssue]:
        known = {str(value).casefold() for value in categories}
        orphaned = sorted({
            str(tool.get("category", "")).strip()
            for tool in tools
            if str(tool.get("category", "")).strip().casefold() not in known
        })
        if not orphaned:
            return []
        return [self._issue(
            "catalog.orphan_categories",
            "warning",
            "目录",
            "工具引用了未登记分类",
            "、".join(orphaned),
            "在分类管理中补充分类或移动这些工具。",
        )]

    def _check_ai_assets(self, tools: list[dict[str, Any]]) -> list[HealthIssue]:
        issues = []
        for asset in self.ai_manager.list_assets(calculate_missing=False):
            name = str(asset.tool.get("name", "未命名工具"))
            tool_id = str(asset.tool.get("_tool_id") or name)
            if asset.status != "healthy":
                issues.append(self._issue(
                    f"ai.{asset.status}.{tool_id}",
                    "warning",
                    "AI 资产",
                    f"{name}：{asset.status_text}",
                    f"入口：{asset.entry}\n目录：{asset.root}",
                    "打开 AI 资产中心修复卡片或安全卸载。",
                ))
            required = ("install_root", "install_size", "install_files", "installed_at")
            if asset.status == "healthy" and any(
                not asset.tool.get(key) for key in required
            ):
                issues.append(self._issue(
                    f"ai.metadata.{tool_id}",
                    "info",
                    "AI 资产",
                    f"{name} 的安装元数据不完整",
                    "缺少根目录、空间、文件数或安装时间。",
                    "可以安全地重新统计元数据。",
                    "repair_ai_metadata",
                    {"tool_id": tool_id},
                ))
        return issues

    def _check_staging(self) -> list[HealthIssue]:
        issues = []
        now = time.time()
        for name in ("install_staging", "uninstall_staging"):
            parent = self.root / "config" / name
            if not parent.exists():
                continue
            for child in parent.iterdir():
                if not child.is_dir():
                    continue
                age = now - child.stat().st_mtime
                if age < self.STALE_SECONDS:
                    continue
                issues.append(self._issue(
                    f"staging.{name}.{child.name}",
                    "warning",
                    "暂存",
                    "发现超过一小时的安装暂存",
                    f"{child}\n已存在约 {age / 3600:.1f} 小时。",
                    "确认没有正在运行的安装任务后可安全清理。",
                    "clean_staging",
                    {"path": str(child)},
                ))
        return issues

    def _read_settings(self) -> dict[str, Any]:
        path = self.root / "config" / "settings.json"
        try:
            value = json.loads(path.read_text(encoding="utf-8-sig"))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    def _resolve_setting_path(self, value: str) -> Path:
        path = Path(str(value or ""))
        if not path.is_absolute():
            path = self.root / path
        if path.name.casefold() == "bin":
            return path
        return path.absolute()

    @staticmethod
    def _issue(
        issue_id: str,
        severity: str,
        area: str,
        title: str,
        detail: str,
        suggestion: str,
        fix_action: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> HealthIssue:
        return HealthIssue(
            issue_id=issue_id,
            severity=severity,
            area=area,
            title=title,
            detail=detail,
            suggestion=suggestion,
            fix_action=fix_action,
            metadata=metadata or {},
        )
