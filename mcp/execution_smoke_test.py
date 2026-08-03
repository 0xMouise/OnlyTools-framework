"""Run one real controlled adapter only against an ephemeral loopback server."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
from threading import Thread
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.mcp_executor import McpExecutionEngine  # noqa: E402


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        payload = b"OnlyTools loopback smoke test\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format, *args):
        return


def verify() -> dict:
    with ThreadingHTTPServer(("127.0.0.1", 0), _Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory(prefix="onlytools-mcp-smoke-") as runs_root:
                engine = McpExecutionEngine(ROOT, runs_root=runs_root)
                result = engine.run(
                    tool="Httpx辅助工具",
                    target=f"http://127.0.0.1:{server.server_port}/health",
                    authorization_confirmed=True,
                    authorization_note="OnlyTools 本机回环验收；不访问外部目标",
                    timeout_seconds=20,
                    rate_limit=1,
                )
                if result.get("status") != "succeeded":
                    raise AssertionError(f"本机回环执行失败：{result}")
                run_directory = Path(result["run_directory"])
                if not (run_directory / "request.json").is_file():
                    raise AssertionError("缺少执行请求审计记录")
                if not (run_directory / "result.json").is_file():
                    raise AssertionError("缺少执行结果审计记录")
                if "127.0.0.1" not in result.get("stdout", ""):
                    raise AssertionError(f"httpx 未返回回环目标结果：{result}")
                background = engine.start_registered(
                    tool="Httpx辅助工具",
                    arguments=[
                        "-u",
                        f"http://127.0.0.1:{server.server_port}/background",
                        "-j",
                        "-silent",
                        "-nc",
                        "-duc",
                    ],
                    authorization_confirmed=True,
                    authorization_note="OnlyTools 本机回环后台任务验收",
                    timeout_seconds=20,
                )
                if background.get("status") != "running":
                    raise AssertionError(f"后台任务未启动：{background}")
                deadline = time.monotonic() + 25
                background_result = background
                while time.monotonic() < deadline:
                    background_result = engine.get_run(background["run_id"])
                    if background_result.get("status") != "running":
                        break
                    time.sleep(0.2)
                if background_result.get("status") != "succeeded":
                    engine.cancel_run(background["run_id"])
                    raise AssertionError(f"后台回环执行失败：{background_result}")
                return {
                    "status": result["status"],
                    "adapter": result["plan"]["adapter"],
                    "background_status": background_result["status"],
                    "target_scope": "127.0.0.1 loopback only",
                    "return_code": result["return_code"],
                    "audit_records": ["request.json", "result.json"],
                }
        finally:
            server.shutdown()
            thread.join(timeout=5)


if __name__ == "__main__":
    print(json.dumps(verify(), ensure_ascii=False, indent=2))
