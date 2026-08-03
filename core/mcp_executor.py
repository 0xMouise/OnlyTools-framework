"""Controlled, tool-specific execution layer for the OnlyTools MCP server."""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timezone
import ctypes
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import time
from typing import Any, Callable
from urllib.parse import urlsplit, urlunsplit
import uuid

from .catalog_repository import CatalogRepository
from .mcp_manager import McpManager
from .tool_identity import legacy_fingerprint, stable_tool_id


MAX_TIMEOUT = 180
MAX_REGISTERED_TIMEOUT = 3600
MAX_RATE_LIMIT = 20
MAX_CAPTURE_BYTES = 96 * 1024
MAX_PROCESS_OUTPUT_BYTES = 5 * 1024 * 1024
MAX_REGISTERED_ARGUMENTS = 128
MAX_ARGUMENT_LENGTH = 8192
_DOMAIN_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


class McpExecutionError(RuntimeError):
    """Raised when a controlled execution request violates policy."""


@dataclass(slots=True)
class ExecutionPlan:
    tool_id: str
    tool_name: str
    adapter: str
    target: str
    argv: list[str]
    cwd: Path
    timeout_seconds: int
    rate_limit: int
    run_directory: Path | None

    def public(self) -> dict[str, Any]:
        arguments = list(self.argv[1:])
        if self.run_directory is not None:
            run_text = str(self.run_directory)
            arguments = [
                argument.replace(run_text, "<run_directory>")
                for argument in arguments
            ]
        return {
            "tool_id": self.tool_id,
            "tool_name": self.tool_name,
            "adapter": self.adapter,
            "target": self.target,
            "command_preview": [Path(self.argv[0]).name, *arguments],
            "timeout_seconds": self.timeout_seconds,
            "rate_limit": self.rate_limit,
            "shell": False,
            "single_target_only": True,
            "authorization_required": True,
        }


@dataclass(slots=True)
class RegisteredExecutionPlan:
    tool_id: str
    tool_name: str
    tool_type: str
    argv: list[str]
    cwd: Path
    timeout_seconds: int
    run_directory: Path | None

    def public(self) -> dict[str, Any]:
        hidden_prefix = 2 if self.tool_type == "Python" and len(self.argv) > 1 else 1
        command = [
            Path(value).name if index < hidden_prefix else value
            for index, value in enumerate(self.argv)
        ]
        if self.run_directory is not None:
            run_text = str(self.run_directory)
            command = [value.replace(run_text, "{run_dir}") for value in command]
        return {
            "tool_id": self.tool_id,
            "tool_name": self.tool_name,
            "tool_type": self.tool_type,
            "adapter": "registered_arguments",
            "command_preview": command,
            "timeout_seconds": self.timeout_seconds,
            "shell": False,
            "authorization_required": True,
            "registered_entry_only": True,
            "arguments_are_array": True,
        }


class ExecutionLock(AbstractContextManager):
    def __init__(self, path: Path):
        self.path = path
        self.descriptor: int | None = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                self.descriptor = os.open(
                    self.path,
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                )
                os.write(self.descriptor, str(os.getpid()).encode("ascii"))
                os.fsync(self.descriptor)
                return self
            except FileExistsError:
                if self._remove_if_stale():
                    continue
                raise McpExecutionError("已有一个 MCP 执行任务正在运行，请稍后重试")
        raise McpExecutionError("无法获取 MCP 执行锁")

    def __exit__(self, exc_type, exc_value, traceback):
        if self.descriptor is not None:
            os.close(self.descriptor)
            self.descriptor = None
        self.path.unlink(missing_ok=True)
        return False

    def _remove_if_stale(self) -> bool:
        try:
            pid = int(self.path.read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            return False
        if _pid_exists(pid):
            return False
        try:
            self.path.unlink()
            return True
        except OSError:
            return False


def _pid_exists(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    process_query_limited_information = 0x1000
    handle = ctypes.windll.kernel32.OpenProcess(
        process_query_limited_information, False, pid
    )
    if not handle:
        return False
    ctypes.windll.kernel32.CloseHandle(handle)
    return True


class McpExecutionEngine:
    def __init__(
        self,
        root: Path | str,
        process_runner: Callable[[ExecutionPlan], dict[str, Any]] | None = None,
        runs_root: Path | str | None = None,
    ):
        self.root = Path(root).resolve()
        self.manager = McpManager(self.root)
        self.policy_path = self.root / "config" / "mcp_execution_policy.json"
        self.runs_root = (
            Path(runs_root).resolve()
            if runs_root is not None
            else self.root / "config" / "mcp_runs"
        )
        self._process_runner = process_runner or self._run_process

    def list_executable_tools(self) -> dict[str, Any]:
        if not self.manager.is_enabled():
            return self._error("mcp_disabled", "OnlyTools MCP 总开关已关闭")
        policy = self._load_policy()
        catalog = self._catalog_by_id()
        items = []
        for record in policy["approved_tools"]:
            tool = catalog.get(record["tool_id"])
            if tool is None:
                raise McpExecutionError(
                    f"执行策略引用了不存在的工具：{record['tool_id']}"
                )
            items.append({
                "tool_id": record["tool_id"],
                "name": str(tool.get("name", "")),
                "adapter": record["adapter"],
                "target_kind": (
                    "domain" if record["adapter"] == "subfinder_single_domain" else "http_url"
                ),
                "authorization_required": True,
                "single_target_only": True,
                "execution_enabled": self.manager.is_execution_enabled(),
            })
        return {
            "items": items,
            "total": len(items),
            "execution_enabled": self.manager.is_execution_enabled(),
            "limits": policy["hard_limits"],
        }

    def list_registered_runnable_tools(self) -> dict[str, Any]:
        if not self.manager.is_enabled():
            return self._error("mcp_disabled", "OnlyTools MCP 总开关已关闭")
        policy = self._load_reference_policy()
        catalog = self._catalog_by_id()
        items = []
        for record in policy["approved_tools"]:
            tool = catalog.get(record["tool_id"])
            if tool is None:
                raise McpExecutionError(
                    f"资料策略引用了不存在的工具：{record['tool_id']}"
                )
            entry = Path(str(tool.get("path", "")))
            tool_type = str(tool.get("type", ""))
            items.append({
                "tool_id": record["tool_id"],
                "name": str(tool.get("name", "")),
                "tool_type": tool_type,
                "profile": str(record.get("profile", "")),
                "entry_kind": (
                    "python_script"
                    if tool_type == "Python" and entry.suffix.casefold() in {".py", ".pyw"}
                    else "native_executable"
                ),
                "registered_help_parameters": str(tool.get("params", "") or ""),
                "execution_enabled": self.manager.is_execution_enabled(),
            })
        return {
            "items": items,
            "total": len(items),
            "execution_enabled": self.manager.is_execution_enabled(),
            "adapter": "registered_arguments",
            "timeout_seconds_max": MAX_REGISTERED_TIMEOUT,
            "arguments_max": MAX_REGISTERED_ARGUMENTS,
            "run_directory_token": "{run_dir}",
        }

    def build_registered_plan(
        self,
        tool: str,
        arguments: list[str],
        timeout_seconds: int = 600,
        run_directory: Path | None = None,
    ) -> RegisteredExecutionPlan:
        timeout = self._bounded_int(
            timeout_seconds, 5, MAX_REGISTERED_TIMEOUT, "timeout_seconds"
        )
        clean_arguments = self._validate_arguments(arguments)
        policy = self._load_reference_policy()
        catalog = self._catalog_by_id()
        record = self._resolve_record(tool, policy, catalog)
        catalog_tool = catalog[record["tool_id"]]
        entry = Path(str(catalog_tool.get("path", ""))).resolve()
        try:
            entry.relative_to((self.root / "tools").resolve())
        except ValueError as exc:
            raise McpExecutionError("执行入口不在 OnlyTools/tools 范围内") from exc
        if not entry.is_file():
            raise McpExecutionError("执行入口不存在")
        tool_type = str(catalog_tool.get("type", "")).strip()
        if tool_type not in {"命令行", "Python"}:
            raise McpExecutionError("靶场执行只支持注册的命令行或 Python 入口")
        actual_run_dir = run_directory.resolve() if run_directory else None
        run_token = str(actual_run_dir) if actual_run_dir else "{run_dir}"
        expanded_arguments = [value.replace("{run_dir}", run_token) for value in clean_arguments]
        if tool_type == "Python" and entry.suffix.casefold() in {".py", ".pyw"}:
            interpreter = self.root / "python3" / "python.exe"
            if not interpreter.is_file():
                raise McpExecutionError("OnlyTools 内置 Python 解释器不存在")
            argv = [str(interpreter), str(entry), *expanded_arguments]
        else:
            argv = [str(entry), *expanded_arguments]
        return RegisteredExecutionPlan(
            tool_id=record["tool_id"],
            tool_name=str(catalog_tool.get("name", "")),
            tool_type=tool_type,
            argv=argv,
            cwd=entry.parent,
            timeout_seconds=timeout,
            run_directory=actual_run_dir,
        )

    def plan_registered(
        self,
        tool: str,
        arguments: list[str],
        timeout_seconds: int = 600,
    ) -> dict[str, Any]:
        if not self.manager.is_enabled():
            return self._error("mcp_disabled", "OnlyTools MCP 总开关已关闭")
        return self.build_registered_plan(tool, arguments, timeout_seconds).public()

    def run_registered(
        self,
        tool: str,
        arguments: list[str],
        authorization_confirmed: bool,
        timeout_seconds: int = 600,
        authorization_note: str = "",
    ) -> dict[str, Any]:
        if not self.manager.is_enabled():
            return self._error("mcp_disabled", "OnlyTools MCP 总开关已关闭")
        if not self.manager.is_execution_enabled():
            return self._error("execution_disabled", "OnlyTools MCP 受控执行开关已关闭")
        if authorization_confirmed is not True:
            return self._error(
                "authorization_required", "必须明确确认本次工具参数用于已授权靶场"
            )
        note = str(authorization_note or "").strip()
        if len(note) > 300:
            return self._error("invalid_authorization_note", "authorization_note 最长 300 字符")
        run_id = str(uuid.uuid4())
        run_directory = self.runs_root / run_id
        run_directory.mkdir(parents=True, exist_ok=False)
        try:
            plan = self.build_registered_plan(
                tool, arguments, timeout_seconds, run_directory
            )
            request = {
                "run_id": run_id,
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "authorization_confirmed": True,
                "authorization_note": note,
                "plan": plan.public(),
            }
            self._write_json(run_directory / "request.json", request)
            with ExecutionLock(self.runs_root / ".execution.lock"):
                outcome = self._process_runner(plan)
            result = {"run_id": run_id, "plan": plan.public(), **outcome}
            self._write_json(run_directory / "result.json", result)
            return result
        except Exception as exc:
            error = exc if isinstance(exc, McpExecutionError) else McpExecutionError(
                "注册工具执行失败"
            )
            result = self._error("execution_failed", str(error))
            result["run_id"] = run_id
            self._write_json(run_directory / "result.json", result)
            return result

    def start_registered(
        self,
        tool: str,
        arguments: list[str],
        authorization_confirmed: bool,
        timeout_seconds: int = 600,
        authorization_note: str = "",
    ) -> dict[str, Any]:
        if not self.manager.is_enabled():
            return self._error("mcp_disabled", "OnlyTools MCP 总开关已关闭")
        if not self.manager.is_execution_enabled():
            return self._error("execution_disabled", "OnlyTools MCP 受控执行开关已关闭")
        if authorization_confirmed is not True:
            return self._error(
                "authorization_required", "必须明确确认本次工具参数用于已授权靶场"
            )
        note = str(authorization_note or "").strip()
        if len(note) > 300:
            return self._error("invalid_authorization_note", "authorization_note 最长 300 字符")
        run_id = str(uuid.uuid4())
        run_directory = self.runs_root / run_id
        run_directory.mkdir(parents=True, exist_ok=False)
        try:
            plan = self.build_registered_plan(
                tool, arguments, timeout_seconds, run_directory
            )
            created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            request = {
                "run_id": run_id,
                "created_at": created_at,
                "execution_mode": "background",
                "authorization_confirmed": True,
                "authorization_note": note,
                "plan": plan.public(),
            }
            job_spec = {
                "run_id": run_id,
                "tool": tool,
                "arguments": arguments,
                "timeout_seconds": timeout_seconds,
            }
            self._write_json(run_directory / "request.json", request)
            self._write_json(run_directory / "job_spec.json", job_spec)
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            process = subprocess.Popen(
                [
                    str(self.manager.runtime_python),
                    str(self.root / "mcp" / "job_runner.py"),
                    run_id,
                    str(self.runs_root),
                ],
                cwd=str(self.root),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=False,
                creationflags=flags,
            )
            job = {
                "run_id": run_id,
                "status": "running",
                "worker_pid": process.pid,
                "started_at": created_at,
                "plan": plan.public(),
            }
            self._write_json(run_directory / "job.json", job)
            return job
        except Exception as exc:
            error = exc if isinstance(exc, McpExecutionError) else McpExecutionError(
                "无法启动注册工具后台任务"
            )
            result = self._error("execution_failed", str(error))
            result["run_id"] = run_id
            self._write_json(run_directory / "result.json", result)
            return result

    def get_run(self, run_id: str) -> dict[str, Any]:
        if not self.manager.is_enabled():
            return self._error("mcp_disabled", "OnlyTools MCP 总开关已关闭")
        try:
            run_directory = self._run_directory(run_id)
        except McpExecutionError as exc:
            return self._error("invalid_run_id", str(exc))
        if not run_directory.is_dir():
            return self._error("run_not_found", "未找到该 OnlyTools MCP 任务")
        result_path = run_directory / "result.json"
        if result_path.is_file():
            return self._read_json(result_path)
        job_path = run_directory / "job.json"
        if not job_path.is_file():
            return self._error("run_incomplete", "任务目录缺少状态记录")
        job = self._read_json(job_path)
        pid = int(job.get("worker_pid", 0) or 0)
        if _pid_exists(pid):
            return job
        return {
            **job,
            "status": "worker_stopped",
            "error": {
                "code": "worker_stopped",
                "message": "后台执行进程已结束但没有留下结果，请检查 stdout.bin/stderr.bin",
            },
        }

    def cancel_run(self, run_id: str) -> dict[str, Any]:
        if not self.manager.is_enabled():
            return self._error("mcp_disabled", "OnlyTools MCP 总开关已关闭")
        if not self.manager.is_execution_enabled():
            return self._error("execution_disabled", "OnlyTools MCP 受控执行开关已关闭")
        try:
            run_directory = self._run_directory(run_id)
        except McpExecutionError as exc:
            return self._error("invalid_run_id", str(exc))
        if not run_directory.is_dir():
            return self._error("run_not_found", "未找到该 OnlyTools MCP 任务")
        result_path = run_directory / "result.json"
        if result_path.is_file():
            return self._read_json(result_path)
        job_path = run_directory / "job.json"
        if not job_path.is_file():
            return self._error("run_incomplete", "任务目录缺少状态记录")
        job = self._read_json(job_path)
        pid = int(job.get("worker_pid", 0) or 0)
        if _pid_exists(pid):
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    shell=False,
                    creationflags=flags,
                    timeout=10,
                    check=False,
                )
            else:
                os.kill(pid, 9)
        result = {
            "run_id": str(uuid.UUID(str(run_id))),
            "status": "canceled",
            "return_code": None,
            "plan": job.get("plan", {}),
        }
        self._write_json(result_path, result)
        return result

    def build_plan(
        self,
        tool: str,
        target: str,
        timeout_seconds: int = 60,
        rate_limit: int = 5,
        run_directory: Path | None = None,
    ) -> ExecutionPlan:
        timeout = self._bounded_int(timeout_seconds, 5, MAX_TIMEOUT, "timeout_seconds")
        rate = self._bounded_int(rate_limit, 1, MAX_RATE_LIMIT, "rate_limit")
        policy = self._load_policy()
        catalog = self._catalog_by_id()
        record = self._resolve_record(tool, policy, catalog)
        catalog_tool = catalog[record["tool_id"]]
        entry = Path(str(catalog_tool.get("path", ""))).resolve()
        try:
            entry.relative_to((self.root / "tools").resolve())
        except ValueError as exc:
            raise McpExecutionError("执行入口不在 OnlyTools/tools 范围内") from exc
        if not entry.is_file():
            raise McpExecutionError("执行入口不存在")
        adapter = record["adapter"]
        normalized_target = (
            self._validate_domain(target)
            if adapter == "subfinder_single_domain"
            else self._validate_http_url(target)
        )
        actual_run_dir = run_directory.resolve() if run_directory else None
        output_placeholder = (
            actual_run_dir / "tool-result.json"
            if actual_run_dir
            else Path("<run_directory>") / "tool-result.json"
        )
        if adapter == "httpx_single_url":
            argv = [
                str(entry), "-u", normalized_target, "-j", "-silent", "-nc",
                "-duc", "-timeout", str(min(timeout, 15)), "-retries", "1",
                "-rl", str(rate),
            ]
            cwd = actual_run_dir or self.runs_root
        elif adapter == "subfinder_single_domain":
            argv = [
                str(entry), "-d", normalized_target, "-oJ", "-silent", "-nc",
                "-duc", "-timeout", str(min(timeout, 15)), "-max-time",
                str(max(1, min(3, (timeout + 59) // 60))), "-rl", str(rate),
            ]
            cwd = actual_run_dir or self.runs_root
        elif adapter == "ehole_single_url":
            argv = [
                str(entry), "finger", "-u", normalized_target, "-t",
                str(rate), "-o", str(output_placeholder),
            ]
            cwd = entry.parent
        elif adapter == "p1finger_single_url":
            argv = [
                str(entry), "rule", "-u", normalized_target, "-t",
                str(rate), "-o", str(output_placeholder),
            ]
            cwd = entry.parent
        else:
            raise McpExecutionError(f"未支持的执行适配器：{adapter}")
        return ExecutionPlan(
            tool_id=record["tool_id"],
            tool_name=str(catalog_tool.get("name", "")),
            adapter=adapter,
            target=normalized_target,
            argv=argv,
            cwd=cwd,
            timeout_seconds=timeout,
            rate_limit=rate,
            run_directory=actual_run_dir,
        )

    def plan(
        self,
        tool: str,
        target: str,
        timeout_seconds: int = 60,
        rate_limit: int = 5,
    ) -> dict[str, Any]:
        if not self.manager.is_enabled():
            return self._error("mcp_disabled", "OnlyTools MCP 总开关已关闭")
        return self.build_plan(tool, target, timeout_seconds, rate_limit).public()

    def run(
        self,
        tool: str,
        target: str,
        authorization_confirmed: bool,
        timeout_seconds: int = 60,
        rate_limit: int = 5,
        authorization_note: str = "",
    ) -> dict[str, Any]:
        if not self.manager.is_enabled():
            return self._error("mcp_disabled", "OnlyTools MCP 总开关已关闭")
        if not self.manager.is_execution_enabled():
            return self._error("execution_disabled", "OnlyTools MCP 受控执行开关已关闭")
        if authorization_confirmed is not True:
            return self._error(
                "authorization_required",
                "必须明确确认该单一目标属于已授权测试范围",
            )
        note = str(authorization_note or "").strip()
        if len(note) > 300:
            return self._error("invalid_authorization_note", "authorization_note 最长 300 字符")
        run_id = str(uuid.uuid4())
        run_directory = self.runs_root / run_id
        run_directory.mkdir(parents=True, exist_ok=False)
        try:
            plan = self.build_plan(
                tool, target, timeout_seconds, rate_limit, run_directory
            )
            request = {
                "run_id": run_id,
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "authorization_confirmed": True,
                "authorization_note": note,
                "plan": plan.public(),
            }
            self._write_json(run_directory / "request.json", request)
            with ExecutionLock(self.runs_root / ".execution.lock"):
                outcome = self._process_runner(plan)
            result = {
                "run_id": run_id,
                "plan": plan.public(),
                **outcome,
            }
            self._write_json(run_directory / "result.json", result)
            return result
        except Exception as exc:
            error = (
                exc if isinstance(exc, McpExecutionError)
                else McpExecutionError("受控执行失败")
            )
            result = self._error("execution_failed", str(error))
            result["run_id"] = run_id
            self._write_json(run_directory / "result.json", result)
            return result

    def _run_process(self, plan: ExecutionPlan) -> dict[str, Any]:
        if plan.run_directory is None:
            raise McpExecutionError("执行计划缺少任务目录")
        stdout_path = plan.run_directory / "stdout.bin"
        stderr_path = plan.run_directory / "stderr.bin"
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        environment = dict(os.environ)
        environment["NO_COLOR"] = "1"
        started = time.monotonic()
        reason = "completed"
        with stdout_path.open("wb") as stdout_handle, stderr_path.open("wb") as stderr_handle:
            process = subprocess.Popen(
                plan.argv,
                cwd=str(plan.cwd),
                stdin=subprocess.DEVNULL,
                stdout=stdout_handle,
                stderr=stderr_handle,
                shell=False,
                env=environment,
                creationflags=flags,
            )
            while process.poll() is None:
                elapsed = time.monotonic() - started
                output_size = self._file_size(stdout_path) + self._file_size(stderr_path)
                if output_size > MAX_PROCESS_OUTPUT_BYTES:
                    reason = "output_limit"
                    self._terminate_process_tree(process)
                    break
                if elapsed > plan.timeout_seconds:
                    reason = "timeout"
                    self._terminate_process_tree(process)
                    break
                time.sleep(0.1)
            try:
                return_code = process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._terminate_process_tree(process)
                return_code = process.wait(timeout=5)
        duration = round(time.monotonic() - started, 3)
        stdout = self._read_output(stdout_path)
        stderr = self._read_output(stderr_path)
        status = "succeeded" if reason == "completed" and return_code == 0 else reason
        output_files = []
        for path in plan.run_directory.iterdir():
            if path.is_file() and path.name not in {"request.json", "result.json"}:
                output_files.append({"name": path.name, "bytes": path.stat().st_size})
        return {
            "status": status,
            "return_code": return_code,
            "duration_seconds": duration,
            "stdout": stdout,
            "stderr": stderr,
            "output_truncated": (
                self._file_size(stdout_path) > MAX_CAPTURE_BYTES
                or self._file_size(stderr_path) > MAX_CAPTURE_BYTES
            ),
            "output_files": sorted(output_files, key=lambda item: item["name"]),
            "run_directory": str(plan.run_directory),
        }

    def _load_policy(self) -> dict[str, Any]:
        try:
            policy = json.loads(self.policy_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise McpExecutionError(f"无法读取执行策略：{exc}") from exc
        if not isinstance(policy, dict) or policy.get("mode") != "controlled_execution":
            raise McpExecutionError("执行策略必须设置 mode=controlled_execution")
        records = policy.get("approved_tools")
        limits = policy.get("hard_limits")
        if not isinstance(records, list) or not isinstance(limits, dict):
            raise McpExecutionError("执行策略缺少 approved_tools 或 hard_limits")
        seen = set()
        for record in records:
            if not isinstance(record, dict):
                raise McpExecutionError("执行白名单项必须是对象")
            tool_id = str(record.get("tool_id", "")).strip()
            adapter = str(record.get("adapter", "")).strip()
            if not tool_id or not adapter or tool_id in seen:
                raise McpExecutionError("执行白名单含无效或重复记录")
            seen.add(tool_id)
        return policy

    def _load_reference_policy(self) -> dict[str, Any]:
        path = self.root / "config" / "mcp_policy.json"
        try:
            policy = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise McpExecutionError(f"无法读取资料策略：{exc}") from exc
        records = policy.get("approved_tools") if isinstance(policy, dict) else None
        if (
            not isinstance(policy, dict)
            or policy.get("mode") != "read_only"
            or not isinstance(records, list)
        ):
            raise McpExecutionError("资料策略格式无效")
        return policy

    def _catalog_by_id(self) -> dict[str, dict[str, Any]]:
        snapshot = CatalogRepository(self.root).load(sync_identities=False)
        return {
            stable_tool_id(legacy_fingerprint(tool, self.root)): tool
            for tool in snapshot.tools
        }

    @staticmethod
    def _resolve_record(
        reference: str,
        policy: dict[str, Any],
        catalog: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        wanted = str(reference or "").strip().casefold()
        if not wanted:
            raise McpExecutionError("tool 不能为空")
        matches = []
        for record in policy["approved_tools"]:
            tool = catalog.get(record["tool_id"], {})
            if wanted in {
                str(record["tool_id"]).casefold(),
                str(record.get("name", "")).casefold(),
                str(tool.get("name", "")).casefold(),
            }:
                matches.append(record)
        if len(matches) != 1:
            raise McpExecutionError("工具不在受控执行白名单或名称不唯一")
        return matches[0]

    @staticmethod
    def _validate_http_url(raw: str) -> str:
        value = str(raw or "").strip()
        if len(value) > 2048 or any(character.isspace() for character in value):
            raise McpExecutionError("target 必须是单个有效 HTTP(S) URL")
        try:
            parsed = urlsplit(value)
            port = parsed.port
        except ValueError as exc:
            raise McpExecutionError("target URL 端口无效") from exc
        if (
            parsed.scheme.casefold() not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
        ):
            raise McpExecutionError(
                "target 仅允许不含凭据和片段的单个 HTTP(S) URL"
            )
        host = parsed.hostname.encode("idna").decode("ascii").casefold()
        try:
            ipaddress.ip_address(host)
        except ValueError:
            labels = host.split(".")
            if host != "localhost" and (
                len(labels) < 2
                or any(not _DOMAIN_LABEL.fullmatch(label) for label in labels)
            ):
                raise McpExecutionError("target URL 主机名格式无效")
        netloc = f"[{host}]" if ":" in host else host
        if port is not None:
            netloc += f":{port}"
        return urlunsplit((parsed.scheme.casefold(), netloc, parsed.path or "", parsed.query, ""))

    @staticmethod
    def _validate_domain(raw: str) -> str:
        value = str(raw or "").strip().rstrip(".").casefold()
        if not value or len(value) > 253 or "://" in value or any(
            character.isspace() for character in value
        ):
            raise McpExecutionError("target 必须是单个域名")
        try:
            ascii_domain = value.encode("idna").decode("ascii")
        except UnicodeError as exc:
            raise McpExecutionError("target 域名格式无效") from exc
        labels = ascii_domain.split(".")
        if len(labels) < 2 or any(not _DOMAIN_LABEL.fullmatch(label) for label in labels):
            raise McpExecutionError("target 必须是包含有效后缀的单个域名")
        return ascii_domain

    @staticmethod
    def _bounded_int(value: int, minimum: int, maximum: int, field: str) -> int:
        try:
            number = int(value)
        except (TypeError, ValueError) as exc:
            raise McpExecutionError(f"{field} 必须是整数") from exc
        if not minimum <= number <= maximum:
            raise McpExecutionError(f"{field} 必须在 {minimum} 到 {maximum} 之间")
        return number

    @staticmethod
    def _validate_arguments(arguments: list[str]) -> list[str]:
        if not isinstance(arguments, list):
            raise McpExecutionError("arguments 必须是字符串数组")
        if len(arguments) > MAX_REGISTERED_ARGUMENTS:
            raise McpExecutionError(
                f"arguments 最多 {MAX_REGISTERED_ARGUMENTS} 项"
            )
        result = []
        for value in arguments:
            if not isinstance(value, str):
                raise McpExecutionError("arguments 每一项都必须是字符串")
            if "\x00" in value or len(value) > MAX_ARGUMENT_LENGTH:
                raise McpExecutionError(
                    f"单个参数不能含 NUL 且最长 {MAX_ARGUMENT_LENGTH} 字符"
                )
            result.append(value)
        return result

    def _run_directory(self, run_id: str) -> Path:
        try:
            normalized = str(uuid.UUID(str(run_id)))
        except (ValueError, AttributeError, TypeError) as exc:
            raise McpExecutionError("run_id 必须是有效 UUID") from exc
        path = (self.runs_root / normalized).resolve()
        try:
            path.relative_to(self.runs_root.resolve())
        except ValueError as exc:
            raise McpExecutionError("run_id 超出任务目录") from exc
        return path

    @staticmethod
    def _read_json(path: Path) -> dict[str, Any]:
        try:
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise McpExecutionError(f"无法读取任务记录：{exc}") from exc
        if not isinstance(payload, dict):
            raise McpExecutionError("任务记录格式无效")
        return payload

    @staticmethod
    def _file_size(path: Path) -> int:
        try:
            return path.stat().st_size
        except OSError:
            return 0

    @staticmethod
    def _read_output(path: Path) -> str:
        try:
            payload = path.read_bytes()[:MAX_CAPTURE_BYTES]
        except OSError:
            return ""
        for encoding in ("utf-8", "gb18030"):
            try:
                return payload.decode(encoding)
            except UnicodeDecodeError:
                continue
        return payload.decode("utf-8", errors="replace")

    @staticmethod
    def _terminate_process_tree(process: subprocess.Popen) -> None:
        if process.poll() is not None:
            return
        if os.name == "nt":
            flags = subprocess.CREATE_NO_WINDOW
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=False,
                creationflags=flags,
                timeout=10,
                check=False,
            )
        else:
            process.kill()

    @staticmethod
    def _write_json(path: Path, payload: dict[str, Any]) -> None:
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(temporary, path)

    @staticmethod
    def _error(code: str, message: str) -> dict[str, Any]:
        return {"status": "rejected", "error": {"code": code, "message": message}}
