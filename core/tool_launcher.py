from __future__ import annotations

import ctypes
import json
import os
import shlex
import subprocess
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

CREATE_NEW_CONSOLE = 0x00000010


@dataclass(frozen=True)
class LaunchPlan:
    executable: str
    arguments: tuple[str, ...]
    cwd: str
    interactive: bool = False
    env_type: str = "all"
    web_url: str | None = None

    @property
    def command(self) -> list[str]:
        return [self.executable, *self.arguments]


class ToolLauncher:
    """Shared, shell-free launcher used by OnlyTools and OnlySearch."""

    def __init__(self, onefox_root: str | Path, terminal: str = "cmd"):
        self.root = Path(onefox_root).resolve()
        self.terminal = terminal
        self.settings = self._load_settings()

    def _load_settings(self) -> dict:
        try:
            return json.loads(
                (self.root / "config" / "settings.json").read_text(
                    encoding="utf-8-sig"
                )
            )
        except (OSError, ValueError):
            return {}

    def resolve_path(self, raw_path: str) -> Path:
        normalized = str(raw_path or "").replace("/", "\\")
        if normalized.lower().startswith("\\tools\\"):
            return self.root / normalized.lstrip("\\")
        candidate = Path(normalized)
        return candidate if candidate.is_absolute() else self.root / "tools" / candidate

    def build_plan(self, tool: Any, extra_params: str = "") -> LaunchPlan:
        tool_type = str(_tool_value(tool, "type", "tool_type") or "").strip()
        raw_params = extra_params if extra_params.strip() else str(
            _tool_value(tool, "params") or ""
        )
        params = tuple(_split_params(raw_params))

        if tool_type == "网页":
            url = str(_tool_value(tool, "url") or "").strip()
            if not url:
                raise RuntimeError("该网页工具没有配置 URL")
            if not url.lower().startswith(("http://", "https://")):
                url = f"http://{url}"
            return LaunchPlan("", (), str(self.root), web_url=url)

        target = self.resolve_path(str(_tool_value(tool, "path") or ""))
        if not target.exists():
            raise FileNotFoundError(f"工具文件不存在：{target}")
        cwd = str(target.parent)

        if tool_type.startswith("JAVA"):
            version = "8" if "8" in tool_type else "11"
            gui = "图形化" in tool_type
            return LaunchPlan(
                self._java_executable(version, gui),
                (*params, "-jar", str(target)),
                cwd,
                interactive=not gui,
                env_type=f"java{version}",
            )

        if tool_type.startswith("Java("):
            name = self._interpreter_name(tool, tool_type, "Java")
            return LaunchPlan(
                self._custom_java_executable(name),
                (*params, "-jar", str(target)),
                cwd,
                interactive=True,
                env_type=tool_type,
            )

        if tool_type == "Python" or tool_type.startswith("Python("):
            if tool_type.startswith("Python("):
                name = self._interpreter_name(tool, tool_type, "Python")
                executable = self._custom_interpreter("python", name)
            else:
                executable = self._python_executable()
            return LaunchPlan(
                executable,
                (str(target), *params),
                cwd,
                interactive=True,
                env_type=tool_type,
            )

        if tool_type == "PowerShell":
            return LaunchPlan(
                "powershell.exe",
                ("-NoExit", "-ExecutionPolicy", "Bypass", "-File", str(target), *params),
                cwd,
                interactive=True,
            )

        if tool_type == "批处理":
            if target.suffix.lower() == ".vbs":
                return LaunchPlan("wscript.exe", (str(target), *params), cwd)
            return LaunchPlan(
                "cmd.exe",
                ("/K", subprocess.list2cmdline([str(target), *params])),
                cwd,
                interactive=True,
            )

        if tool_type == "命令行":
            return LaunchPlan(str(target), params, cwd, interactive=True)

        if tool_type == "GUI应用":
            return LaunchPlan(str(target), params, cwd)

        raise RuntimeError(f"不支持的工具类型：{tool_type or '空'}")

    def launch(
        self,
        tool: Any,
        extra_params: str = "",
        admin: bool = False,
    ) -> subprocess.Popen | None:
        if (
            (self.root / ".onlytools-readonly").exists()
            or (self.root / ".onefox-dev-readonly").exists()
        ):
            raise RuntimeError(
                "OnlyTools 安全模式已禁止启动真实工具；"
                "请先使用独立的 tools 副本。"
            )

        plan = self.build_plan(tool, extra_params)
        if plan.web_url:
            webbrowser.open(plan.web_url)
            return None

        executable, arguments = plan.executable, list(plan.arguments)
        if plan.interactive and executable.lower() not in {
            "cmd.exe",
            "powershell.exe",
        }:
            executable, arguments = _wrap_terminal(
                executable, arguments, plan.cwd, self.terminal
            )

        if admin:
            _run_as_admin(executable, arguments, plan.cwd)
            return None

        creationflags = (
            CREATE_NEW_CONSOLE
            if plan.interactive and self.terminal != "windows_terminal"
            else 0
        )
        return subprocess.Popen(
            [executable, *arguments],
            cwd=plan.cwd,
            env=_injected_env(plan.env_type),
            creationflags=creationflags,
            shell=False,
        )

    def _python_executable(self) -> str:
        configured = self._configured_path("python_path")
        if configured and configured.is_file():
            return str(configured)
        builtin = self.root / "python3" / "python.exe"
        return str(builtin) if builtin.exists() else "python"

    def _java_executable(self, version: str, gui: bool) -> str:
        name = "javaw.exe" if gui else "java.exe"
        configured = self._configured_path(f"java{version}_path")
        if configured:
            candidate = configured / name if configured.is_dir() else configured
            if candidate.exists():
                return str(candidate)
        builtin = self.root / "Java_path" / f"Java_{version}_win" / "bin" / name
        return str(builtin) if builtin.exists() else name.removesuffix(".exe")

    def _configured_path(self, key: str) -> Path | None:
        raw = str(self.settings.get(key, "") or "").strip()
        if not raw:
            return None
        path = Path(raw)
        return path if path.is_absolute() else self.root / path

    def _custom_interpreter(self, kind: str, name: str) -> str:
        for item in self.settings.get(f"cli_{kind}_interpreters", []) or []:
            if isinstance(item, Mapping) and str(item.get("name", "")) == name:
                path = self._relative_path(str(item.get("path", "") or ""))
                if path.is_file():
                    return str(path)
        raise RuntimeError(f"未找到自定义{kind.title()}解释器[{name}]的路径")

    def _custom_java_executable(self, name: str) -> str:
        for item in self.settings.get("cli_java_interpreters", []) or []:
            if isinstance(item, Mapping) and str(item.get("name", "")) == name:
                path = self._relative_path(str(item.get("path", "") or ""))
                candidates = (
                    path if path.name.lower() == "java.exe" else None,
                    path / "java.exe",
                    path / "bin" / "java.exe",
                )
                for candidate in candidates:
                    if candidate is not None and candidate.is_file():
                        return str(candidate)
        raise RuntimeError(f"未找到自定义Java解释器[{name}]的路径")

    def _relative_path(self, raw: str) -> Path:
        path = Path(raw)
        return path if path.is_absolute() else self.root / path

    @staticmethod
    def _interpreter_name(tool: Any, tool_type: str, prefix: str) -> str:
        explicit = str(_tool_value(tool, "custom_interpreter_name") or "").strip()
        return explicit or tool_type[len(prefix) + 1 : -1].strip()


def _tool_value(tool: Any, *names: str) -> Any:
    if isinstance(tool, Mapping):
        for name in names:
            if name in tool:
                return tool[name]
        return None
    for name in names:
        if hasattr(tool, name):
            return getattr(tool, name)
    return None


def _split_params(params: str) -> list[str]:
    return shlex.split(params, posix=False) if params.strip() else []


def _injected_env(env_type: str) -> dict[str, str]:
    try:
        from core.env_manager import EnvManager

        return EnvManager().get_injected_env(env_type)
    except (ImportError, AttributeError):
        return os.environ.copy()


def _run_as_admin(executable: str, arguments: list[str], cwd: str) -> None:
    result = ctypes.windll.shell32.ShellExecuteW(
        None,
        "runas",
        executable,
        subprocess.list2cmdline(arguments),
        cwd,
        1,
    )
    if int(result or 0) <= 32:
        raise OSError(f"管理员启动失败，ShellExecute 错误码：{int(result or 0)}")


def _wrap_terminal(
    executable: str,
    arguments: list[str],
    cwd: str,
    terminal: str,
) -> tuple[str, list[str]]:
    command = subprocess.list2cmdline([executable, *arguments])
    if terminal == "windows_terminal":
        return "wt.exe", ["-d", cwd, "cmd.exe", "/K", command]
    if terminal == "powershell":
        powershell_command = "& " + " ".join(
            [_ps_quote(executable), *(_ps_quote(value) for value in arguments)]
        )
        return "powershell.exe", ["-NoExit", "-Command", powershell_command]
    return "cmd.exe", ["/K", command]


def _ps_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"
