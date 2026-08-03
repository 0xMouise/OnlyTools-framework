"""Safe, display-only metadata helpers for the tool detail manual."""

import re
from pathlib import PurePosixPath


_SENSITIVE_ARGUMENT = re.compile(
    r"(?i)(?:--?(?:password|passwd|token|secret|api[-_]?key)\b|"
    r"(?:password|passwd|token|secret|api[-_]?key)\s*=)"
)


def normalize_command_examples(raw):
    """Return normalized command records without inventing missing commands."""
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        return []
    result = []
    for index, item in enumerate(raw, 1):
        if isinstance(item, str):
            command = item.strip()
            record = {"label": f"示例 {index}", "command": command, "note": ""}
        elif isinstance(item, dict):
            command = str(item.get("command", "") or "").strip()
            record = {
                "label": str(item.get("label", "") or f"示例 {index}").strip(),
                "command": command,
                "note": str(item.get("note", "") or "").strip(),
            }
        else:
            continue
        if command:
            result.append(record)
    return result


def format_command_examples(examples):
    blocks = []
    for index, item in enumerate(normalize_command_examples(examples), 1):
        block = [f"{index}. {item['label']}", item["command"]]
        if item.get("note"):
            block.append(f"说明：{item['note']}")
        blocks.append("\n".join(block))
    return "\n\n".join(blocks)


def infer_origin(tool):
    for key in ("origin", "install_source"):
        value = str(tool.get(key, "") or "").strip()
        if value:
            return value
    path = str(tool.get("path", "") or "").replace("\\", "/").casefold()
    if "/tools/ai_installed/" in path:
        return "OnlyTools AI 安装资产（本地目录）"
    category = str(tool.get("category", "") or "未分类").strip()
    return f"OnlyTools 本地目录收录 · {category}"


def infer_purpose(tool):
    description = str(tool.get("description", "") or "").strip()
    if description:
        return description
    category = str(tool.get("category", "") or "未分类").strip()
    tool_type = str(tool.get("type", "") or "未知类型").strip()
    return f"收录于“{category}”分类的{tool_type}工具；具体能力请以工具自带文档为准。"


def configured_command_examples(tool):
    """Build one preview from saved params only; never guess parameters."""
    params = str(tool.get("params", "") or "").strip()
    if not params or _SENSITIVE_ARGUMENT.search(params):
        return []
    tool_type = str(tool.get("type", "") or "").strip().casefold()
    if "网页" in tool_type or "gui" in tool_type or "图形化" in tool_type or "java" in tool_type:
        return []
    raw_path = str(tool.get("path", "") or "").replace("\\", "/").strip()
    name = PurePosixPath(raw_path).name
    if not name:
        return []
    lower_params = params.casefold()
    complete_prefixes = ("python ", "python3 ", "powershell ", "pwsh ", "cmd ")
    if lower_params.startswith(complete_prefixes):
        command = params
    elif "python" in tool_type:
        command = f'python "{name}" {params}'
    elif "powershell" in tool_type:
        command = f'powershell -File "{name}" {params}'
    else:
        command = f'"{name}" {params}'
    return [{
        "label": "当前配置",
        "command": command,
        "note": "由已保存的参数模板生成，仅用于查看和复制。",
    }]


def resolve_command_examples(tool):
    explicit = normalize_command_examples(tool.get("command_examples", []))
    return explicit if explicit else configured_command_examples(tool)
