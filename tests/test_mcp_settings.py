import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import patch
import unittest

from PyQt6.QtWidgets import QApplication

import widgets


class FakeMcpManager:
    def __init__(self, root):
        self.enabled = True
        self.execution_enabled = True

    def status(self):
        return {
            "enabled": self.enabled,
            "execution_enabled": self.execution_enabled,
            "runtime_ready": True,
            "server_ready": True,
            "policy_ready": True,
            "approved_total": 6,
            "execution_policy_ready": True,
            "executable_total": 4,
            "registered_runnable_total": 26,
            "mode": "lab_registered_execution",
            "transport": "stdio / 按需启动",
        }

    def set_enabled(self, enabled):
        self.enabled = bool(enabled)
        return self.status()

    def is_enabled(self):
        return self.enabled

    def set_execution_enabled(self, enabled):
        self.execution_enabled = bool(enabled)
        return self.status()

    def is_execution_enabled(self):
        return self.enabled and self.execution_enabled

    def client_config(self, kind="codex"):
        return "[mcp_servers.onlytools]" if kind == "codex" else '{"onlytools": {}}'

    def test_connection(self):
        return {"ok": True, "message": "ready"}


class McpSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _dialog(self):
        patcher = patch.object(widgets, "McpManager", FakeMcpManager)
        patcher.start()
        self.addCleanup(patcher.stop)
        dialog = widgets.SettingsDialog(initial_tab=3)
        self.addCleanup(dialog.close)
        return dialog

    def test_mcp_tab_shows_status_and_copyable_config(self):
        dialog = self._dialog()
        self.assertEqual(dialog.tab_widget.tabText(3), "MCP")
        self.assertIn("已启用", dialog.mcp_status_badge.text())
        self.assertIn("mcp_servers.onlytools", dialog.mcp_config_preview.toPlainText())
        self.assertTrue(dialog.mcp_config_preview.isReadOnly())

    def test_toggle_is_immediate_and_updates_access_state(self):
        dialog = self._dialog()
        dialog.mcp_toggle.setChecked(False)
        self.assertFalse(dialog.mcp_manager.is_enabled())
        self.assertIn("已关闭", dialog.mcp_status_badge.text())
        self.assertFalse(dialog.mcp_test_button.isEnabled())

    def test_execution_toggle_is_independent_from_reference_access(self):
        dialog = self._dialog()
        dialog.mcp_execution_toggle.setChecked(False)
        self.assertFalse(dialog.mcp_manager.execution_enabled)
        self.assertTrue(dialog.mcp_manager.enabled)
        self.assertIn("资料查询仍可使用", dialog.mcp_test_result.text())


if __name__ == "__main__":
    unittest.main()
