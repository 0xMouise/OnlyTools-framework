import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
import os
import sys


ROOT = Path(__file__).resolve().parents[1]
ONLYSEARCH_ROOT = ROOT / "OnlySearch"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
for path in (ONLYSEARCH_ROOT, ONLYSEARCH_ROOT / "vendor"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))


class StartupModeTests(unittest.TestCase):
    def test_start_in_tray_flag_is_explicit(self):
        from core.startup_mode import START_IN_TRAY_FLAG, starts_in_tray

        self.assertEqual("--start-in-tray", START_IN_TRAY_FLAG)
        self.assertFalse(starts_in_tray(["main.py"]))
        self.assertTrue(starts_in_tray(["main.py", START_IN_TRAY_FLAG]))

    def test_onlysearch_directory_is_preferred_with_legacy_fallback(self):
        from core.startup_mode import resolve_onlysearch_root

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            legacy = root / "FoxTools"
            legacy.mkdir()
            self.assertEqual(legacy, resolve_onlysearch_root(root))

            current = root / "OnlySearch"
            current.mkdir()
            self.assertEqual(current, resolve_onlysearch_root(root))


class SearchActionBridgeTests(unittest.TestCase):
    def test_round_trip_and_action_allowlist(self):
        from core.search_action_bridge import SearchActionBridge

        with tempfile.TemporaryDirectory() as temp_dir:
            request_file = Path(temp_dir) / "request.json"
            bridge = SearchActionBridge(request_file)
            tool = {"id": "tool-1", "name": "Nmap", "category": "信息收集"}

            bridge.submit("detail", tool)
            self.assertEqual({"action": "detail", "tool": tool}, bridge.take())
            self.assertIsNone(bridge.take())

            with self.assertRaises(ValueError):
                bridge.submit("run-arbitrary-command", tool)
            self.assertFalse(request_file.exists())

    def test_corrupt_request_is_consumed_safely(self):
        from core.search_action_bridge import SearchActionBridge

        with tempfile.TemporaryDirectory() as temp_dir:
            request_file = Path(temp_dir) / "request.json"
            request_file.write_text("not-json", encoding="utf-8")
            self.assertIsNone(SearchActionBridge(request_file).take())
            self.assertFalse(request_file.exists())


class ToolContextContractTests(unittest.TestCase):
    def test_search_and_main_window_share_the_same_actions(self):
        from core.tool_context_actions import TOOL_CONTEXT_ACTIONS

        self.assertEqual(
            (
                ("run", "运行"),
                ("detail", "查看详情"),
                None,
                ("edit", "编辑"),
                ("delete", "删除"),
                None,
                ("folder", "打开程序文件夹"),
                ("cmd", "在此处打开CMD"),
                ("powershell", "在此处打开PowerShell"),
            ),
            TOOL_CONTEXT_ACTIONS,
        )

    def test_edit_action_from_search_is_forwarded_with_original_tool(self):
        from PyQt6.QtWidgets import QApplication
        from foxtools.catalog import Tool
        from foxtools.ui import SearchWindow

        app = QApplication.instance() or QApplication([])
        config = SimpleNamespace(theme="dark", max_results=10)
        window = SearchWindow(object(), object(), config, object())
        received = []
        window.main_action_requested.connect(
            lambda action, tool: received.append((action, tool))
        )
        raw = {"_tool_id": "tool-1", "name": "Nmap", "category": "信息收集"}
        window._dispatch_tool_context_action("edit", Tool(name="Nmap", raw=raw))

        self.assertEqual([("edit", raw)], received)
        window.close()
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
