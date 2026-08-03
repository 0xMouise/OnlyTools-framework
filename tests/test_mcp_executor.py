import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from core.mcp_executor import McpExecutionEngine, McpExecutionError

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_ONLY = json.loads(
    (ROOT / "config" / "tools.json").read_text(encoding="utf-8")
) == []


@unittest.skipIf(FRAMEWORK_ONLY, "框架源码版不分发作者的 MCP 执行目录")
class McpExecutorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(__file__).resolve().parents[1]

    def _engine(self, runner=None):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        calls = []

        def default_runner(plan):
            calls.append(plan)
            return {
                "status": "succeeded",
                "return_code": 0,
                "duration_seconds": 0.01,
                "stdout": "fixture",
                "stderr": "",
                "output_truncated": False,
                "output_files": [],
                "run_directory": str(plan.run_directory),
            }

        engine = McpExecutionEngine(
            self.root,
            process_runner=runner or default_runner,
            runs_root=temporary.name,
        )
        return engine, calls, Path(temporary.name)

    def test_only_four_tool_specific_adapters_are_executable(self):
        engine, _, _ = self._engine()
        listing = engine.list_executable_tools()
        self.assertEqual(listing["total"], 4)
        self.assertEqual(
            {item["name"] for item in listing["items"]},
            {"Httpx辅助工具", "Ehole指纹识别工具魔改版", "P1finger指纹识别", "subfinder"},
        )

    def test_httpx_plan_uses_argument_array_and_hard_limits(self):
        engine, _, _ = self._engine()
        plan = engine.build_plan(
            "Httpx辅助工具", "HTTP://127.0.0.1:8080/path?q=1", 30, 3
        )
        self.assertFalse(plan.public()["shell"])
        self.assertEqual(plan.target, "http://127.0.0.1:8080/path?q=1")
        self.assertIn("-duc", plan.argv)
        self.assertIn("-j", plan.argv)
        self.assertEqual(plan.rate_limit, 3)

    def test_target_injection_and_multi_target_inputs_are_rejected(self):
        engine, _, _ = self._engine()
        invalid_urls = (
            "http://example.com;whoami",
            "http://user:pass@example.com",
            "http://example.com/#fragment",
            "http://example.com http://second.test",
            "file:///etc/passwd",
        )
        for target in invalid_urls:
            with self.subTest(target=target), self.assertRaises(McpExecutionError):
                engine.build_plan("Httpx辅助工具", target)
        for target in ("example.com;whoami", "https://example.com", "localhost", "a b.com"):
            with self.subTest(domain=target), self.assertRaises(McpExecutionError):
                engine.build_plan("subfinder", target)

    def test_authorization_is_required_before_runner_or_audit_directory(self):
        engine, calls, runs_root = self._engine()
        result = engine.run(
            "Httpx辅助工具", "http://127.0.0.1:8080", False
        )
        self.assertEqual(result["error"]["code"], "authorization_required")
        self.assertEqual(calls, [])
        self.assertEqual(list(runs_root.iterdir()), [])

    def test_authorized_run_writes_bounded_audit_record(self):
        engine, calls, runs_root = self._engine()
        result = engine.run(
            "Httpx辅助工具",
            "http://127.0.0.1:8080",
            True,
            timeout_seconds=15,
            rate_limit=2,
            authorization_note="local fixture",
        )
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(len(calls), 1)
        run_dir = runs_root / result["run_id"]
        request = json.loads((run_dir / "request.json").read_text(encoding="utf-8"))
        self.assertTrue(request["authorization_confirmed"])
        self.assertEqual(request["authorization_note"], "local fixture")
        self.assertTrue((run_dir / "result.json").is_file())

    def test_unknown_or_read_only_tool_cannot_be_executed(self):
        engine, _, _ = self._engine()
        with self.assertRaises(McpExecutionError):
            engine.build_plan("Nuclei", "https://example.com")

    def test_execution_switch_blocks_runner_but_keeps_plan_available(self):
        engine, calls, runs_root = self._engine()
        self.assertEqual(engine.plan("Httpx辅助工具", "http://127.0.0.1")["adapter"], "httpx_single_url")
        with patch.object(engine.manager, "is_execution_enabled", return_value=False):
            result = engine.run("Httpx辅助工具", "http://127.0.0.1", True)
        self.assertEqual(result["error"]["code"], "execution_disabled")
        self.assertEqual(calls, [])
        self.assertEqual(list(runs_root.iterdir()), [])

    def test_all_twenty_six_reference_tools_are_registered_runnable(self):
        engine, _, _ = self._engine()
        listing = engine.list_registered_runnable_tools()
        self.assertEqual(listing["total"], 26)
        self.assertIn("Nuclei", {item["name"] for item in listing["items"]})
        self.assertIn("Fscan_V2.0", {item["name"] for item in listing["items"]})

    def test_registered_native_plan_preserves_exact_argument_array(self):
        engine, _, _ = self._engine()
        arguments = ["-u", "http://127.0.0.1:8080", "-o", "{run_dir}\\nuclei.jsonl"]
        plan = engine.build_registered_plan("Nuclei", arguments, 900)
        self.assertEqual(plan.argv[1:], arguments)
        self.assertEqual(plan.public()["adapter"], "registered_arguments")
        self.assertFalse(plan.public()["shell"])

    def test_registered_python_plan_uses_bundled_interpreter(self):
        engine, _, _ = self._engine()
        plan = engine.build_registered_plan("OneForALL", ["--help"])
        self.assertEqual(Path(plan.argv[0]).name.casefold(), "python.exe")
        self.assertEqual(Path(plan.argv[1]).name, "oneforall.py")

    def test_registered_run_writes_audit_and_expands_run_directory(self):
        engine, calls, runs_root = self._engine()
        result = engine.run_registered(
            "Nuclei",
            ["-u", "http://127.0.0.1", "-o", "{run_dir}\\result.jsonl"],
            True,
            timeout_seconds=30,
            authorization_note="local lab",
        )
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(len(calls), 1)
        self.assertIn(str(runs_root / result["run_id"]), calls[0].argv[-1])
        self.assertTrue((runs_root / result["run_id"] / "request.json").is_file())

    def test_registered_arguments_reject_nul_and_unknown_entry(self):
        engine, _, _ = self._engine()
        with self.assertRaises(McpExecutionError):
            engine.build_registered_plan("Nuclei", ["bad\x00argument"])
        with self.assertRaises(McpExecutionError):
            engine.build_registered_plan("Mimikatz", ["--help"])

    def test_get_and_cancel_background_audit_record(self):
        engine, _, runs_root = self._engine()
        run_id = "11111111-1111-4111-8111-111111111111"
        run_dir = runs_root / run_id
        run_dir.mkdir()
        (run_dir / "job.json").write_text(
            json.dumps({
                "run_id": run_id,
                "status": "running",
                "worker_pid": 2147483647,
                "plan": {"tool_name": "fixture"},
            }),
            encoding="utf-8",
        )
        self.assertEqual(engine.get_run(run_id)["status"], "worker_stopped")
        canceled = engine.cancel_run(run_id)
        self.assertEqual(canceled["status"], "canceled")
        self.assertEqual(engine.get_run(run_id)["status"], "canceled")

    def test_invalid_background_run_id_is_rejected(self):
        engine, _, _ = self._engine()
        self.assertEqual(engine.get_run("..\\outside")["error"]["code"], "invalid_run_id")


if __name__ == "__main__":
    unittest.main()
