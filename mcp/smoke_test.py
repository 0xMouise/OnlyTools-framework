"""Start the real stdio process and verify handshake, discovery, and calls."""

from __future__ import annotations

import asyncio
import argparse
import json
from pathlib import Path
import sys

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "mcp" / "server.py"


async def verify(expect_disabled: bool = False) -> dict:
    parameters = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER)],
        cwd=str(ROOT),
    )
    async with stdio_client(parameters) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            initialization = await session.initialize()
            tools = await session.list_tools()
            names = [tool.name for tool in tools.tools]
            expected = {
                "onlytools_catalog_summary",
                "onlytools_list_categories",
                "onlytools_list_tools",
                "onlytools_search_tools",
                "onlytools_get_tool",
                "onlytools_list_executable_tools",
                "onlytools_plan_execution",
                "onlytools_run_authorized_tool",
                "onlytools_list_registered_runnable_tools",
                "onlytools_plan_registered_tool",
                "onlytools_run_registered_tool",
                "onlytools_start_registered_tool",
                "onlytools_get_run",
                "onlytools_cancel_run",
            }
            if set(names) != expected:
                raise AssertionError(f"工具清单不匹配：{names}")
            by_name = {tool.name: tool for tool in tools.tools}
            execution_names = {
                "onlytools_run_authorized_tool",
                "onlytools_run_registered_tool",
                "onlytools_start_registered_tool",
            }
            read_only_names = expected - execution_names - {"onlytools_cancel_run"}
            if not all(
                by_name[name].annotations
                and by_name[name].annotations.read_only_hint is True
                and by_name[name].annotations.destructive_hint is False
                for name in read_only_names
            ):
                raise AssertionError("目录或计划工具存在未声明的只读边界")
            for name in execution_names:
                execution_tool = by_name[name]
                if not (
                    execution_tool.annotations
                    and execution_tool.annotations.read_only_hint is False
                    and execution_tool.annotations.destructive_hint is False
                    and execution_tool.annotations.open_world_hint is True
                ):
                    raise AssertionError(f"执行工具的能力边界声明异常：{name}")
            cancel_tool = by_name["onlytools_cancel_run"]
            if not (
                cancel_tool.annotations
                and cancel_tool.annotations.read_only_hint is False
                and cancel_tool.annotations.destructive_hint is True
                and cancel_tool.annotations.open_world_hint is False
            ):
                raise AssertionError("取消工具的能力边界声明异常")
            summary = await session.call_tool("onlytools_catalog_summary", {})
            data = summary.structured_content
            if expect_disabled:
                if not data or data.get("error", {}).get("code") != "mcp_disabled":
                    raise AssertionError(f"关闭状态仍可读取目录：{data}")
                listing = await session.call_tool(
                    "onlytools_list_tools", {"limit": 50, "offset": 0}
                )
                blocked = listing.structured_content or {}
                if blocked.get("error", {}).get("code") != "mcp_disabled":
                    raise AssertionError(f"关闭状态未拒绝列表调用：{blocked}")
                executable = await session.call_tool(
                    "onlytools_list_executable_tools", {}
                )
                executable_data = executable.structured_content or {}
                if executable_data.get("error", {}).get("code") != "mcp_disabled":
                    raise AssertionError(f"关闭状态未拒绝执行列表：{executable_data}")
                registered = await session.call_tool(
                    "onlytools_list_registered_runnable_tools", {}
                )
                registered_data = registered.structured_content or {}
                if registered_data.get("error", {}).get("code") != "mcp_disabled":
                    raise AssertionError(f"关闭状态未拒绝注册列表：{registered_data}")
                return {
                    "server": initialization.server_info.name,
                    "protocol": initialization.protocol_version,
                    "mcp_tools": names,
                    "mode": "disabled",
                    "catalog_access": "blocked",
                }
            if not data or data.get("approved_total") != 26:
                raise AssertionError(f"目录摘要异常：{data}")
            listing = await session.call_tool(
                "onlytools_list_tools", {"limit": 50, "offset": 0}
            )
            listed = listing.structured_content or {}
            if listed.get("total") != 26:
                raise AssertionError(f"白名单列表异常：{listed}")
            if any(item.get("execution_available") for item in listed.get("items", [])):
                raise AssertionError("目录记录意外开放了通用执行能力")
            executable = await session.call_tool(
                "onlytools_list_executable_tools", {}
            )
            executable_data = executable.structured_content or {}
            if executable_data.get("total") != 4:
                raise AssertionError(f"受控执行白名单异常：{executable_data}")
            registered = await session.call_tool(
                "onlytools_list_registered_runnable_tools", {}
            )
            registered_data = registered.structured_content or {}
            if registered_data.get("total") != 26:
                raise AssertionError(f"注册执行清单异常：{registered_data}")
            plan = await session.call_tool(
                "onlytools_plan_execution",
                {
                    "request": {
                        "tool": "Httpx辅助工具",
                        "target": "http://127.0.0.1:18080/health",
                        "timeout_seconds": 15,
                        "rate_limit": 1,
                    }
                },
            )
            plan_data = plan.structured_content or {}
            if plan_data.get("adapter") != "httpx_single_url" or plan_data.get("shell") is not False:
                raise AssertionError(f"受控执行计划异常：{plan_data}")
            registered_plan = await session.call_tool(
                "onlytools_plan_registered_tool",
                {
                    "request": {
                        "tool": "Nuclei",
                        "arguments": ["-u", "http://127.0.0.1:18080", "-jsonl"],
                        "timeout_seconds": 30,
                    }
                },
            )
            registered_plan_data = registered_plan.structured_content or {}
            if (
                registered_plan_data.get("adapter") != "registered_arguments"
                or registered_plan_data.get("shell") is not False
            ):
                raise AssertionError(f"注册执行计划异常：{registered_plan_data}")
            passive = await session.call_tool(
                "onlytools_list_tools",
                {"profile": "passive_recon", "limit": 50, "offset": 0},
            )
            passive_data = passive.structured_content or {}
            if passive_data.get("total") != 3:
                raise AssertionError(f"分层筛选异常：{passive_data}")
            blocked = await session.call_tool(
                "onlytools_search_tools", {"query": "Mimikatz"}
            )
            if (blocked.structured_content or {}).get("total") != 0:
                raise AssertionError("被排除的高风险工具出现在 MCP 搜索中")
            return {
                "server": initialization.server_info.name,
                "protocol": initialization.protocol_version,
                "mcp_tools": names,
                "approved_tools": listed.get("total"),
                "executable_tools": executable_data.get("total"),
                "registered_runnable_tools": registered_data.get("total"),
                "passive_recon_tools": passive_data.get("total"),
                "mode": data.get("mode"),
            }


if __name__ == "__main__":
    parser = argparse.ArgumentParser ()
    parser .add_argument ("--expect-disabled",action="store_true")
    arguments =parser .parse_args ()
    result = asyncio.run (
        asyncio.wait_for (verify (arguments .expect_disabled ),timeout=30 )
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
