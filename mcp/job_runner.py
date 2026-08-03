"""Detached worker for one validated registered OnlyTools MCP job."""

from __future__ import annotations

import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.mcp_executor import McpExecutionEngine, McpExecutionError  # noqa: E402


def main(run_id: str, runs_root: str) -> int:
    engine = McpExecutionEngine(ROOT, runs_root=runs_root)
    try:
        run_directory = engine._run_directory(run_id)
        spec = engine._read_json(run_directory / "job_spec.json")
        if spec.get("run_id") != run_id:
            raise McpExecutionError("后台任务 ID 与任务目录不匹配")
        plan = engine.build_registered_plan(
            str(spec.get("tool", "")),
            spec.get("arguments", []),
            int(spec.get("timeout_seconds", 600)),
            run_directory,
        )
        outcome = engine._run_process(plan)
        result = {"run_id": run_id, "plan": plan.public(), **outcome}
        engine._write_json(run_directory / "result.json", result)
        return 0 if outcome.get("status") == "succeeded" else 1
    except Exception as exc:
        message = str(exc) if isinstance(exc, McpExecutionError) else "后台任务执行失败"
        try:
            run_directory = engine._run_directory(run_id)
            engine._write_json(
                run_directory / "result.json",
                {
                    "run_id": run_id,
                    "status": "rejected",
                    "error": {"code": "execution_failed", "message": message},
                },
            )
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    raise SystemExit(
        main(sys.argv[1], sys.argv[2]) if len(sys.argv) == 3 else 2
    )
