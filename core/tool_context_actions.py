"""The context-menu contract shared by OnlyTools and OnlySearch."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping


TOOL_CONTEXT_ACTIONS = (
    ("run", "运行"),
    ("detail", "查看详情"),
    None,
    ("edit", "编辑"),
    ("delete", "删除"),
    None,
    ("folder", "打开程序文件夹"),
    ("cmd", "在此处打开CMD"),
    ("powershell", "在此处打开PowerShell"),
)


def run_location_action(action: str, tool: Mapping[str, Any], launcher) -> bool:
    """Open the tool folder or a terminal there using the shared launcher path rules."""
    target = Path(launcher.resolve_path(str(tool.get("path", ""))))
    folder = target.parent if target.is_file() else target if target.is_dir() else None
    if folder is None or not folder.exists():
        return False

    if action == "folder":
        if sys.platform.startswith("win"):
            subprocess.Popen(["explorer", str(folder)])
        else:
            subprocess.Popen(["xdg-open", str(folder)])
    elif action in {"cmd", "powershell"}:
        from core.env_manager import EnvManager

        manager = EnvManager()
        if action == "cmd":
            manager.open_cmd(cwd=str(folder), env_type="cli_default")
        else:
            manager.open_powershell(cwd=str(folder), env_type="cli_default")
    else:
        return False
    return True
