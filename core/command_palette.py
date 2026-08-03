from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any


@dataclass(frozen=True, slots=True)
class CommandSpec:
    key: str
    title: str
    description: str
    aliases: tuple[str, ...] = ()

    @property
    def trigger(self) -> str:
        return f"> {self.key}"


@dataclass(slots=True)
class ParsedQuery:
    raw: str
    mode: str
    free_text: str = ""
    filters: dict[str, list[str]] = field(default_factory=dict)
    command_text: str = ""


COMMANDS = (
    CommandSpec("install", "AI 安装", "导入 GitHub、下载链接或本地压缩包", ("安装",)),
    CommandSpec("assets", "AI 资产", "查看已安装资产、空间和健康状态", ("asset", "资产")),
    CommandSpec("terminal", "打开终端", "展开 OnlyTools 内置终端", ("term", "终端")),
    CommandSpec("settings", "打开设置", "主题、环境、快捷键和终端配置", ("set", "设置")),
    CommandSpec("health", "工具健康", "检查目录、入口、解释器和安装暂存", ("doctor", "诊断", "健康")),
    CommandSpec("ai", "AI 模型设置", "配置任意大模型供应商和兼容接口", ("llm", "模型")),
    CommandSpec("rescan", "重新同步", "重新加载目录并执行健康检查", ("reload", "同步", "刷新")),
    CommandSpec("home", "返回工作台", "打开智能首页精选分区", ("workspace", "首页", "工作台")),
)

FIELD_ALIASES = {
    "分类": "category",
    "category": "category",
    "类型": "type",
    "type": "type",
    "标签": "tag",
    "tag": "tag",
    "状态": "status",
    "status": "status",
}
FILTER_RE = re.compile(
    r"(?P<field>分类|category|类型|type|标签|tag|状态|status)"
    r"\s*[:：]\s*(?P<value>\"[^\"]+\"|'[^']+'|[^\s]+)",
    re.IGNORECASE,
)


def parse_query(text: str) -> ParsedQuery:
    raw = str(text or "")
    stripped = raw.strip()
    if stripped.startswith(">"):
        return ParsedQuery(
            raw=raw,
            mode="command",
            command_text=stripped[1:].strip(),
        )

    filters: dict[str, list[str]] = {}
    spans = []
    for match in FILTER_RE.finditer(stripped):
        field = FIELD_ALIASES[match.group("field").casefold()]
        value = match.group("value").strip("\"'").strip()
        if value:
            filters.setdefault(field, []).append(value.casefold())
        spans.append(match.span())
    remaining = stripped
    for start, end in reversed(spans):
        remaining = remaining[:start] + " " + remaining[end:]
    free_text = " ".join(remaining.split())
    return ParsedQuery(
        raw=raw,
        mode="filter" if filters else "search",
        free_text=free_text,
        filters=filters,
    )


def match_commands(text: str, limit: int = 6) -> list[CommandSpec]:
    query = str(text or "").strip().lstrip(">").strip().casefold()
    if not query:
        return list(COMMANDS[:limit])
    ranked = []
    for position, command in enumerate(COMMANDS):
        values = (
            command.key,
            command.title,
            command.description,
            *command.aliases,
        )
        folded = [value.casefold() for value in values]
        if not any(query in value for value in folded):
            continue
        strength = 3 if command.key.startswith(query) else 2
        if command.key == query or query in (alias.casefold() for alias in command.aliases):
            strength = 4
        ranked.append((strength, -position, command))
    ranked.sort(reverse=True, key=lambda row: (row[0], row[1]))
    return [row[2] for row in ranked[:limit]]


def filter_tools(
    tools: list[dict[str, Any]],
    parsed: ParsedQuery,
    health_status: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    health_status = health_status or {}
    if not parsed.filters:
        return list(tools)
    output = []
    for tool in tools:
        values = {
            "category": str(tool.get("category", "")).casefold(),
            "type": str(tool.get("type", "")).casefold(),
            "tag": " ".join(str(tag) for tag in tool.get("tags", [])).casefold(),
            "status": _status_text(
                health_status.get(str(tool.get("name", "")), "ok")
            ),
        }
        if all(
            all(expected in values[field] for expected in expected_values)
            for field, expected_values in parsed.filters.items()
        ):
            output.append(tool)
    return output


def _status_text(value: Any) -> str:
    status = str(value or "ok").casefold()
    if status in ("ok", "healthy"):
        return "正常 healthy ok"
    if status in ("missing", "not_found"):
        return "异常 丢失 missing"
    if status in ("unknown", ""):
        return "未知 unknown"
    return f"异常 {status}"
