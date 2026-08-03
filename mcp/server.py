"""OnlyTools read-only MCP stdio server."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, StrictBool


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.mcp_catalog import OnlyToolsCatalogService  # noqa: E402
from core.mcp_executor import McpExecutionEngine  # noqa: E402
from mcp.server import MCPServer  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402


service = OnlyToolsCatalogService(ROOT)
executor = McpExecutionEngine(ROOT)
READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)
EXECUTION = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=False,
    idempotentHint=False,
    openWorldHint=True,
)
CANCEL = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=True,
    idempotentHint=True,
    openWorldHint=False,
)
mcp = MCPServer(
    "OnlyTools Catalog",
    instructions=(
        "访问 OnlyTools 已审计资料白名单；4 个常用工具提供快捷适配器，"
        "26 个注册命令行/Python工具均可通过参数数组用于已授权靶场。"
        "执行不接受 Shell 命令字符串，结果和审计记录按任务返回。"
    ),
)


def _combined_summary() -> dict[str, Any]:
    summary = service.summary()
    if summary.get("status") == "rejected":
        return summary
    execution = executor.list_executable_tools()
    if execution.get("status") == "rejected":
        return summary
    registered = executor.list_registered_runnable_tools()
    return {
        **summary,
        "mode": "lab_registered_execution",
        "executable_total": execution["total"],
        "registered_runnable_total": registered.get("total", 0),
        "execution_enabled": execution["execution_enabled"],
    }


class ExecutionPlanInput(BaseModel):
    """Validated request for a non-executing command plan preview."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    tool: str = Field(
        min_length=1,
        max_length=120,
        description="Executable allowlisted tool name or stable tool ID.",
    )
    target: str = Field(
        min_length=1,
        max_length=2048,
        description="One HTTP(S) URL, or one domain for subfinder.",
    )
    timeout_seconds: int = Field(
        default=60, ge=5, le=180, description="Hard process timeout in seconds."
    )
    rate_limit: int = Field(
        default=5, ge=1, le=20, description="Maximum adapter rate/concurrency limit."
    )


class ExecutionRunInput(ExecutionPlanInput):
    """Validated request for one authorized controlled execution."""

    authorization_confirmed: StrictBool = Field(
        description="Must be true only when the single target is explicitly authorized."
    )
    authorization_note: str = Field(
        default="",
        max_length=300,
        description="Optional local audit note describing the authorization scope.",
    )


class RegisteredPlanInput(BaseModel):
    """Validated argv request for one registered OnlyTools entry."""

    model_config = ConfigDict(str_strip_whitespace=False, extra="forbid")
    tool: str = Field(
        min_length=1,
        max_length=120,
        description="One of the 26 registered runnable tool names or stable IDs.",
    )
    arguments: list[str] = Field(
        default_factory=list,
        max_length=128,
        description=(
            "Exact argument array passed after the registered entry; never a shell string. "
            "Use {run_dir} inside an argument for this task's audit directory."
        ),
    )
    timeout_seconds: int = Field(
        default=600,
        ge=5,
        le=3600,
        description="Process timeout from 5 seconds to 1 hour.",
    )


class RegisteredRunInput(RegisteredPlanInput):
    """Authorized execution request for a registered lab tool."""

    authorization_confirmed: StrictBool = Field(
        description="Must be true when these arguments target an authorized lab."
    )
    authorization_note: str = Field(
        default="",
        max_length=300,
        description="Optional audit note for lab name or authorization scope.",
    )


class RunIdInput(BaseModel):
    """Validated local MCP run identifier."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    run_id: str = Field(
        min_length=36,
        max_length=36,
        description="UUID returned by onlytools_start_registered_tool.",
    )


@mcp.tool(annotations=READ_ONLY, structured_output=True)
def onlytools_catalog_summary() -> dict[str, Any]:
    """Return MCP scope, catalog counts, exclusions, and hard safety boundaries."""
    return _combined_summary()


@mcp.tool(annotations=READ_ONLY, structured_output=True)
def onlytools_list_categories() -> dict[str, Any]:
    """List categories represented by MCP-approved tools only."""
    return service.list_categories()


@mcp.tool(annotations=READ_ONLY, structured_output=True)
def onlytools_list_tools(
    category: str | None = None,
    tool_type: str | None = None,
    profile: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    """List approved tool references with optional exact filters and pagination."""
    return service.list_tools(category, tool_type, profile, limit, offset)


@mcp.tool(annotations=READ_ONLY, structured_output=True)
def onlytools_search_tools(
    query: str,
    category: str | None = None,
    profile: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    """Search approved tools by name, category, type, description, or tag."""
    return service.search_tools(query, category, profile, limit, offset)


@mcp.tool(annotations=READ_ONLY, structured_output=True)
def onlytools_get_tool(tool_id: str) -> dict[str, Any]:
    """Get sanitized metadata and safe registered examples for one approved tool."""
    return service.get_tool(tool_id)


@mcp.tool(annotations=READ_ONLY, structured_output=True)
def onlytools_list_executable_tools() -> dict[str, Any]:
    """List the four tool-specific controlled execution adapters and hard limits."""
    return executor.list_executable_tools()


@mcp.tool(annotations=READ_ONLY, structured_output=True)
def onlytools_plan_execution(request: ExecutionPlanInput) -> dict[str, Any]:
    """Validate one target and preview an allowlisted argv plan without execution."""
    try:
        return executor.plan(**request.model_dump())
    except Exception as exc:
        return {"status": "rejected", "error": {"code": "invalid_plan", "message": str(exc)}}


@mcp.tool(annotations=EXECUTION, structured_output=True)
def onlytools_run_authorized_tool(request: ExecutionRunInput) -> dict[str, Any]:
    """Run one approved recon adapter against one explicitly authorized target.

    The call never accepts raw command text. It launches without a shell, applies
    fixed adapter arguments, a 5-180 second timeout, a 1-20 rate limit, bounded
    output capture, one global execution lock, and a local audit directory.
    """
    return executor.run(**request.model_dump())


@mcp.tool(annotations=READ_ONLY, structured_output=True)
def onlytools_list_registered_runnable_tools() -> dict[str, Any]:
    """List all 26 registered CLI/Python entries available to lab agents."""
    return executor.list_registered_runnable_tools()


@mcp.tool(annotations=READ_ONLY, structured_output=True)
def onlytools_plan_registered_tool(request: RegisteredPlanInput) -> dict[str, Any]:
    """Preview the exact argv plan for any registered lab tool without running it."""
    try:
        return executor.plan_registered(**request.model_dump())
    except Exception as exc:
        return {
            "status": "rejected",
            "error": {"code": "invalid_registered_plan", "message": str(exc)},
        }


@mcp.tool(annotations=EXECUTION, structured_output=True)
def onlytools_run_registered_tool(request: RegisteredRunInput) -> dict[str, Any]:
    """Run one of 26 registered tools with an exact argument array for a lab.

    This is the flexible composition interface for agents. The executable or
    Python script is selected only by stable catalog identity; arguments are not
    parsed as CMD or PowerShell, and stdout/stderr plus audit metadata are returned.
    """
    return executor.run_registered(**request.model_dump())


@mcp.tool(annotations=EXECUTION, structured_output=True)
def onlytools_start_registered_tool(request: RegisteredRunInput) -> dict[str, Any]:
    """Start a long-running registered lab tool and immediately return a run_id."""
    return executor.start_registered(**request.model_dump())


@mcp.tool(annotations=READ_ONLY, structured_output=True)
def onlytools_get_run(request: RunIdInput) -> dict[str, Any]:
    """Get current status, final stdout/stderr, and audit metadata for one run."""
    return executor.get_run(**request.model_dump())


@mcp.tool(annotations=CANCEL, structured_output=True)
def onlytools_cancel_run(request: RunIdInput) -> dict[str, Any]:
    """Cancel the exact background process tree associated with one run_id."""
    return executor.cancel_run(**request.model_dump())


@mcp.resource("onlytools://catalog/summary")
def onlytools_summary_resource() -> dict[str, Any]:
    """Read-only summary of the exposed OnlyTools catalog."""
    return _combined_summary()


if __name__ == "__main__":
    mcp.run(transport="stdio")
