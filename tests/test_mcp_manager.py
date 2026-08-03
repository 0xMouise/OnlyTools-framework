import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from core.mcp_manager import McpManager, McpStateError


class McpManagerTests(unittest.TestCase):
    def _root(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        (root / "config").mkdir()
        (root / "mcp").mkdir()
        (root / "mcp_runtime" / "Scripts").mkdir(parents=True)
        (root / "config" / "mcp_policy.json").write_text(
            json.dumps({"mode": "read_only", "approved_tool_ids": ["one"]}),
            encoding="utf-8",
        )
        (root / "config" / "mcp_execution_policy.json").write_text(
            json.dumps({"mode": "controlled_execution", "approved_tools": [{"tool_id": "one"}]}),
            encoding="utf-8",
        )
        for relative in (
            "mcp/server.py", "mcp/smoke_test.py",
            "mcp/codex-config.example.toml", "mcp/client-config.example.json",
            "mcp_runtime/Scripts/python.exe",
        ):
            (root / relative).write_text("fixture", encoding="utf-8")
        return root

    def test_default_is_enabled_and_toggle_persists(self):
        root = self._root()
        manager = McpManager(root)
        self.assertTrue(manager.is_enabled())
        status = manager.set_enabled(False)
        self.assertFalse(status["enabled"])
        self.assertFalse(McpManager(root).is_enabled())
        self.assertTrue(manager.set_enabled(True)["enabled"])

    def test_execution_switch_is_separate_and_preserved(self):
        root = self._root()
        manager = McpManager(root)
        self.assertFalse(manager.is_execution_enabled())
        self.assertTrue(manager.set_execution_enabled(True)["execution_enabled"])
        manager.set_enabled(False)
        self.assertFalse(manager.is_execution_enabled())
        manager.set_enabled(True)
        self.assertTrue(manager.is_execution_enabled())

    def test_invalid_state_fails_closed_for_ui(self):
        root = self._root()
        (root / "config" / "mcp_state.json").write_text("[]", encoding="utf-8")
        with self.assertRaises(McpStateError):
            McpManager(root).is_enabled()

    def test_disabled_connection_test_does_not_spawn_process(self):
        root = self._root()
        calls = []
        manager = McpManager(root, runner=lambda *args, **kwargs: calls.append(args))
        manager.set_enabled(False)
        result = manager.test_connection()
        self.assertEqual(result["code"], "disabled")
        self.assertEqual(calls, [])

    def test_enabled_connection_returns_structured_result(self):
        root = self._root()
        result_payload = json.dumps({"server": "OnlyTools Catalog"})
        runner = lambda *args, **kwargs: SimpleNamespace(
            returncode=0, stdout=result_payload, stderr=""
        )
        result = McpManager(root, runner=runner).test_connection()
        self.assertTrue(result["ok"])
        self.assertEqual(result["details"]["server"], "OnlyTools Catalog")


if __name__ == "__main__":
    unittest.main()
