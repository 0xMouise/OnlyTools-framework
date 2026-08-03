"""Read-only, allowlisted catalog facade for the OnlyTools MCP server."""

from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import re
from typing import Any

from .catalog_repository import CatalogRepository
from .mcp_manager import McpManager
from .tool_identity import legacy_fingerprint, portable_tool_path, stable_tool_id
from .tool_manual import infer_origin, infer_purpose, resolve_command_examples


MAX_PAGE_SIZE = 50
DEFAULT_PAGE_SIZE = 20
_SAFE_TYPES = {"命令行", "Python"}
_MCP_PROFILES = {
    "passive_recon": "被动信息收集",
    "active_recon": "主动识别与枚举",
    "vulnerability_detection": "漏洞检测",
    "local_utility": "本地辅助",
}
_SENSITIVE_TEXT = re.compile(
    r"(?i)(password|passwd|token|secret|api[-_]?key|authorization|cookie)"
)
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class McpPolicyError(ValueError):
    """Raised when the MCP policy is invalid or unsafe."""


class OnlyToolsCatalogService:
    """Expose a sanitized, read-only subset of the local tool catalog."""

    def __init__(self, root: Path | str):
        self.root = Path(root).resolve()
        self.policy_path = self.root / "config" / "mcp_policy.json"
        self.manager = McpManager(self.root)

    def summary(self) -> dict[str, Any]:
        if not self.manager.is_enabled():
            return self._disabled()
        catalog, approved, decisions = self._load()
        reasons = Counter(
            item["reason"] for item in decisions.values() if not item["approved"]
        )
        profiles = Counter(
            str(tool.get("_mcp_policy", {}).get("profile", "unknown"))
            for tool in approved
        )
        return {
            "mode": "read_only",
            "enabled": True,
            "catalog_total": len(catalog.tools),
            "approved_total": len(approved),
            "excluded_total": len(catalog.tools) - len(approved),
            "catalog_revision": catalog.revision,
            "catalog_hash": catalog.content_hash,
            "selection": "static_allowlist",
            "new_tools_auto_exposed": False,
            "capabilities": [
                "catalog_summary",
                "list_categories",
                "list_tools",
                "search_tools",
                "get_tool",
            ],
            "forbidden_capabilities": [
                "launch_tool",
                "install_tool",
                "modify_catalog",
                "delete_tool",
                "write_user_state",
            ],
            "exclusion_reasons": dict(sorted(reasons.items())),
            "profile_counts": dict(sorted(profiles.items())),
        }

    def list_categories(self) -> dict[str, Any]:
        if not self.manager.is_enabled():
            return self._disabled()
        _, approved, _ = self._load()
        counts = Counter(str(tool.get("category") or "未分类") for tool in approved)
        return {
            "items": [
                {"category": category, "tool_count": count}
                for category, count in sorted(counts.items())
            ],
            "total": len(counts),
        }

    def list_tools(
        self,
        category: str | None = None,
        tool_type: str | None = None,
        profile: str | None = None,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
    ) -> dict[str, Any]:
        if not self.manager.is_enabled():
            return self._disabled()
        _, approved, _ = self._load()
        items = approved
        if category:
            wanted = category.strip().casefold()
            items = [
                tool for tool in items
                if str(tool.get("category", "")).casefold() == wanted
            ]
        if tool_type:
            wanted = tool_type.strip().casefold()
            items = [
                tool for tool in items
                if str(tool.get("type", "")).casefold() == wanted
            ]
        if profile:
            wanted = profile.strip().casefold()
            items = [
                tool for tool in items
                if str(tool.get("_mcp_policy", {}).get("profile", "")).casefold() == wanted
            ]
        return self._page(items, limit, offset)

    def search_tools(
        self,
        query: str,
        category: str | None = None,
        profile: str | None = None,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
    ) -> dict[str, Any]:
        if not self.manager.is_enabled():
            return self._disabled()
        needle = str(query or "").strip().casefold()
        if not needle:
            return self._error("invalid_query", "query 不能为空")
        if len(needle) > 120:
            return self._error("invalid_query", "query 最长为 120 个字符")
        _, approved, _ = self._load()
        if category:
            wanted = category.strip().casefold()
            approved = [
                tool for tool in approved
                if str(tool.get("category", "")).casefold() == wanted
            ]
        if profile:
            wanted = profile.strip().casefold()
            approved = [
                tool for tool in approved
                if str(tool.get("_mcp_policy", {}).get("profile", "")).casefold() == wanted
            ]
        ranked = []
        for tool in approved:
            fields = [
                str(tool.get("name", "")),
                str(tool.get("category", "")),
                str(tool.get("type", "")),
                str(tool.get("description", "")),
                " ".join(str(tag) for tag in tool.get("tags", []) or []),
            ]
            folded = [field.casefold() for field in fields]
            if not any(needle in field for field in folded):
                continue
            name = folded[0]
            score = 0 if name == needle else 1 if name.startswith(needle) else 2
            ranked.append((score, name, tool))
        ranked.sort(key=lambda item: (item[0], item[1]))
        return self._page([item[2] for item in ranked], limit, offset)

    def get_tool(self, tool_id: str) -> dict[str, Any]:
        if not self.manager.is_enabled():
            return self._disabled()
        _, approved, _ = self._load()
        wanted = str(tool_id or "").strip().casefold()
        for tool in approved:
            if self._tool_id(tool).casefold() == wanted:
                return {"item": self._public_tool(tool)}
        return self._error(
            "not_found",
            "工具不存在或未进入 MCP 白名单。未开放工具不会通过此接口泄露详情。",
        )

    def _load(self):
        policy = self._load_policy()
        catalog = CatalogRepository(self.root).load(sync_identities=False)
        policy_records = self._policy_records(policy)
        approved_ids = set(policy_records)
        approved = []
        decisions = {}
        found_ids = set()
        for tool in catalog.tools:
            tool_id = self._tool_id(tool)
            if tool_id in approved_ids:
                reason = self._validate_approved(tool)
                if reason:
                    raise McpPolicyError(
                        f"白名单工具 {tool.get('name')} 已不满足安全条件：{reason}"
                    )
                exposed = dict(tool)
                exposed["_mcp_policy"] = policy_records[tool_id]
                approved.append(exposed)
                found_ids.add(tool_id)
                decisions[tool_id] = {"approved": True, "reason": "静态白名单"}
            else:
                decisions[tool_id] = {
                    "approved": False,
                    "reason": self._exclusion_reason(tool),
                }
        missing = approved_ids - found_ids
        if missing:
            raise McpPolicyError(
                "白名单含不存在的工具 ID：" + ", ".join(sorted(missing))
            )
        approved.sort(key=lambda tool: str(tool.get("name", "")).casefold())
        return catalog, approved, decisions

    def _load_policy(self) -> dict[str, Any]:
        try:
            policy = json.loads(self.policy_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise McpPolicyError(f"无法读取 MCP 策略：{exc}") from exc
        if not isinstance(policy, dict) or policy.get("mode") != "read_only":
            raise McpPolicyError("MCP 策略必须明确设置 mode=read_only")
        self._policy_records(policy)
        return policy

    def _policy_records(self, policy: dict[str, Any]) -> dict[str, dict[str, Any]]:
        records = policy.get("approved_tools")
        if records is None:
            legacy = policy.get("approved_tool_ids")
            if not isinstance(legacy, list):
                raise McpPolicyError("策略必须包含 approved_tools")
            records = [
                {
                    "tool_id": item,
                    "profile": "active_recon",
                    "target_authorization_required": True,
                }
                for item in legacy
            ]
        if not isinstance(records, list):
            raise McpPolicyError("approved_tools 必须是数组")
        result = {}
        for item in records:
            if not isinstance(item, dict):
                raise McpPolicyError("approved_tools 的每一项必须是对象")
            tool_id = str(item.get("tool_id", "")).strip()
            profile = str(item.get("profile", "")).strip()
            authorization = item.get("target_authorization_required")
            if not tool_id or profile not in _MCP_PROFILES or not isinstance(authorization, bool):
                raise McpPolicyError("白名单项缺少有效 tool_id、profile 或授权标记")
            if tool_id in result:
                raise McpPolicyError("approved_tools 不能包含重复 tool_id")
            result[tool_id] = {
                "profile": profile,
                "profile_label": _MCP_PROFILES[profile],
                "target_authorization_required": authorization,
            }
        return result

    def _validate_approved(self, tool: dict[str, Any]) -> str | None:
        tool_type = str(tool.get("type", "")).strip()
        if tool_type not in _SAFE_TYPES:
            return "类型不是命令行或 Python"
        path = Path(str(tool.get("path", "")))
        try:
            path.resolve().relative_to((self.root / "tools").resolve())
        except (OSError, ValueError):
            return "入口不在 OnlyTools/tools 范围内"
        if not path.is_file():
            return "入口文件不存在"
        return None

    def _exclusion_reason(self, tool: dict[str, Any]) -> str:
        tool_type = str(tool.get("type", "")).strip()
        category = str(tool.get("category", "")).strip()
        if tool_type not in _SAFE_TYPES:
            return "非命令行或交互/图形类型"
        if category in {"漏洞扫描与利用工具", "框架漏洞利用工具", "后渗透工具", "免杀工具", "WebShell管理工具", "爆破工具"}:
            return "高风险安全类别"
        if not Path(str(tool.get("path", ""))).is_file():
            return "入口无效"
        return "未通过人工白名单审计"

    def _public_tool(self, tool: dict[str, Any]) -> dict[str, Any]:
        raw_path = str(tool.get("path", "") or "")
        policy = tool.get("_mcp_policy", {})
        examples = self._safe_examples(tool)
        return {
            "tool_id": self._tool_id(tool),
            "name": self._clean_text(tool.get("name"), 120),
            "category": self._clean_text(tool.get("category"), 80),
            "type": self._clean_text(tool.get("type"), 40),
            "purpose": self._clean_text(infer_purpose(tool), 500),
            "origin": self._clean_text(infer_origin(tool), 300),
            "tags": [
                self._clean_text(tag, 60)
                for tag in (tool.get("tags") or [])[:20]
                if self._clean_text(tag, 60)
            ],
            "portable_entry": portable_tool_path(raw_path, self.root),
            "entry_exists": Path(raw_path).is_file(),
            "command_examples": examples,
            "documentation_level": "help_preview" if examples else "metadata_only",
            "mcp_profile": str(policy.get("profile", "")),
            "mcp_profile_label": str(policy.get("profile_label", "")),
            "target_authorization_required": bool(
                policy.get("target_authorization_required", True)
            ),
            "access": "read_only_reference",
            "execution_available": False,
        }

    def _safe_examples(self, tool: dict[str, Any]) -> list[dict[str, str]]:
        safe = []
        for item in resolve_command_examples(tool)[:5]:
            command = self._clean_text(item.get("command"), 500)
            note = self._clean_text(item.get("note"), 300)
            if not command or _SENSITIVE_TEXT.search(command):
                continue
            safe.append({
                "label": self._clean_text(item.get("label"), 80) or "示例",
                "command": command,
                "note": note,
            })
        return safe

    def _page(
        self,
        tools: list[dict[str, Any]],
        limit: int,
        offset: int,
    ) -> dict[str, Any]:
        try:
            safe_limit = min(max(int(limit), 1), MAX_PAGE_SIZE)
            safe_offset = max(int(offset), 0)
        except (TypeError, ValueError):
            return self._error("invalid_pagination", "limit 和 offset 必须是整数")
        page = tools[safe_offset:safe_offset + safe_limit]
        next_offset = safe_offset + len(page)
        return {
            "items": [self._public_tool(tool) for tool in page],
            "total": len(tools),
            "limit": safe_limit,
            "offset": safe_offset,
            "next_offset": next_offset if next_offset < len(tools) else None,
        }

    def _tool_id(self, tool: dict[str, Any]) -> str:
        return stable_tool_id(legacy_fingerprint(tool, self.root))

    @staticmethod
    def _clean_text(value: Any, maximum: int) -> str:
        text = _CONTROL_CHARS.sub("", str(value or "")).strip()
        return text[:maximum]

    @staticmethod
    def _error(code: str, message: str) -> dict[str, Any]:
        return {"error": {"code": code, "message": message}}

    @staticmethod
    def _disabled() -> dict[str, Any]:
        return {
            "enabled": False,
            "mode": "disabled",
            "error": {
                "code": "mcp_disabled",
                "message": "OnlyTools 中的 MCP 总开关已关闭。",
            },
        }
