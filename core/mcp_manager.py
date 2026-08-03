"""Local state and diagnostics for the OnlyTools MCP bridge."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import tempfile
from typing import Any, Callable


class McpStateError(RuntimeError):
    """Raised when MCP state cannot be read or persisted safely."""


class McpManager:
    def __init__(
        self,
        root: Path | str,
        runner: Callable[..., Any] | None = None,
    ):
        self.root = Path(root).resolve()
        self.state_path = self.root / "config" / "mcp_state.json"
        self.policy_path = self.root / "config" / "mcp_policy.json"
        self.execution_policy_path = self.root / "config" / "mcp_execution_policy.json"
        self.runtime_python = self.root / "mcp_runtime" / "Scripts" / "python.exe"
        self.server_path = self.root / "mcp" / "server.py"
        self.smoke_path = self.root / "mcp" / "smoke_test.py"
        self.codex_config_path = self.root / "mcp" / "codex-config.example.toml"
        self.json_config_path = self.root / "mcp" / "client-config.example.json"
        self._runner = runner or subprocess.run

    def is_enabled(self) -> bool:
        return bool(self._read_state().get("enabled", True))

    def set_enabled(self, enabled: bool) -> dict[str, Any]:
        payload = dict(self._read_state())
        payload.update({
            "schema_version": 1,
            "enabled": bool(enabled),
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        })
        self._atomic_write(payload)
        return self.status()

    def is_execution_enabled(self) -> bool:
        state = self._read_state()
        return bool(state.get("enabled", True) and state.get("execution_enabled", False))

    def set_execution_enabled(self, enabled: bool) -> dict[str, Any]:
        payload = dict(self._read_state())
        payload.update({
            "schema_version": 1,
            "execution_enabled": bool(enabled),
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        })
        self._atomic_write(payload)
        return self.status()

    def status(self) -> dict[str, Any]:
        state = self._read_state()
        approved_total = 0
        policy_ready = False
        try:
            policy = json.loads(self.policy_path.read_text(encoding="utf-8-sig"))
            approved = policy.get("approved_tools") if isinstance(policy, dict) else []
            if approved is None and isinstance(policy, dict):
                approved = policy.get("approved_tool_ids", [])
            policy_ready = (
                isinstance(policy, dict)
                and policy.get("mode") == "read_only"
                and isinstance(approved, list)
            )
            approved_total = len(approved) if policy_ready else 0
        except (OSError, ValueError):
            pass
        executable_total = 0
        execution_policy_ready = False
        try:
            execution_policy = json.loads(
                self.execution_policy_path.read_text(encoding="utf-8-sig")
            )
            executable = (
                execution_policy.get("approved_tools", [])
                if isinstance(execution_policy, dict)
                else []
            )
            execution_policy_ready = (
                isinstance(execution_policy, dict)
                and execution_policy.get("mode") == "controlled_execution"
                and isinstance(executable, list)
            )
            executable_total = len(executable) if execution_policy_ready else 0
        except (OSError, ValueError):
            pass
        return {
            "enabled": bool(state.get("enabled", True)),
            "execution_enabled": bool(state.get("execution_enabled", False)),
            "updated_at": str(state.get("updated_at", "")),
            "runtime_ready": self.runtime_python.is_file(),
            "server_ready": self.server_path.is_file(),
            "policy_ready": policy_ready,
            "approved_total": approved_total,
            "execution_policy_ready": execution_policy_ready,
            "executable_total": executable_total,
            "registered_runnable_total": approved_total,
            "mode": "lab_registered_execution",
            "transport": "stdio / 按需启动",
        }

    def client_config(self, kind: str = "codex") -> str:
        path = self.codex_config_path if kind == "codex" else self.json_config_path
        try:
            return path.read_text(encoding="utf-8-sig").strip()
        except OSError as exc:
            raise McpStateError(f"无法读取客户端配置示例：{exc}") from exc

    def test_connection(self, timeout: int = 35) -> dict[str, Any]:
        status = self.status()
        if not status["enabled"]:
            return {"ok": False, "code": "disabled", "message": "MCP 总开关已关闭"}
        missing = [
            label
            for label, ready in (
                ("独立运行时", status["runtime_ready"]),
                ("服务入口", status["server_ready"]),
                ("白名单策略", status["policy_ready"]),
                ("握手测试", self.smoke_path.is_file()),
            )
            if not ready
        ]
        if missing:
            return {
                "ok": False,
                "code": "not_ready",
                "message": "缺少：" + "、".join(missing),
            }
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        try:
            completed = self._runner(
                [str(self.runtime_python), str(self.smoke_path)],
                cwd=str(self.root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max(5, min(int(timeout), 60)),
                creationflags=flags,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"ok": False, "code": "connection_failed", "message": str(exc)}
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "握手失败").strip()
            return {
                "ok": False,
                "code": "connection_failed",
                "message": detail[-500:],
            }
        try:
            details = json.loads(completed.stdout)
        except (TypeError, ValueError):
            details = {}
        return {
            "ok": True,
            "code": "ready",
            "message": "stdio 握手、目录查询和受控执行计划调用均正常",
            "details": details,
        }

    def _read_state(self) -> dict[str, Any]:
        if not self.state_path.exists():
            return {
                "schema_version": 1,
                "enabled": True,
                "execution_enabled": False,
                "updated_at": "",
            }
        try:
            payload = json.loads(self.state_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise McpStateError(f"无法读取 MCP 状态：{exc}") from exc
        if (
            not isinstance(payload, dict)
            or not isinstance(payload.get("enabled", True), bool)
            or not isinstance(payload.get("execution_enabled", False), bool)
        ):
            raise McpStateError("MCP 状态文件格式无效")
        return payload

    def _atomic_write(self, payload: dict[str, Any]) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            prefix=".mcp_state_", suffix=".tmp", dir=self.state_path.parent
        )
        temporary_path = Path(temporary)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_path, self.state_path)
        except Exception as exc:
            temporary_path.unlink(missing_ok=True)
            raise McpStateError(f"无法保存 MCP 状态：{exc}") from exc
