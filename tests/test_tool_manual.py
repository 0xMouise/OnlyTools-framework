import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from core.tool_manual import (
    format_command_examples,
    infer_origin,
    infer_purpose,
    resolve_command_examples,
)
from widgets import ToolDetailDrawer, ToolDialog


class ToolManualLogicTests(unittest.TestCase):
    def test_explicit_manual_fields_are_preserved(self):
        tool = {
            "origin": "Microsoft Sysinternals",
            "description": "查看本机或远程 Windows 系统信息。",
            "command_examples": [{"label": "本机", "command": "PsInfo64.exe -h"}],
        }
        self.assertEqual(infer_origin(tool), "Microsoft Sysinternals")
        self.assertIn("Windows 系统信息", infer_purpose(tool))
        self.assertIn("PsInfo64.exe -h", format_command_examples(resolve_command_examples(tool)))

    def test_local_origin_and_purpose_are_honest_fallbacks(self):
        tool = {"category": "信息收集工具", "type": "命令行", "path": "/tools/demo.exe"}
        self.assertEqual(infer_origin(tool), "OnlyTools 本地目录收录 · 信息收集工具")
        self.assertIn("具体能力请以工具自带文档为准", infer_purpose(tool))

    def test_empty_params_never_create_a_guessed_command(self):
        tool = {"type": "命令行", "path": "/tools/enscan.exe", "params": ""}
        self.assertEqual(resolve_command_examples(tool), [])

    def test_saved_params_create_one_display_only_preview(self):
        tool = {"type": "Python", "path": "/tools/dirsearch.py", "params": "-h"}
        examples = resolve_command_examples(tool)
        self.assertEqual(examples[0]["command"], 'python "dirsearch.py" -h')
        self.assertIn("仅用于查看和复制", examples[0]["note"])

    def test_sensitive_saved_params_are_not_expanded(self):
        tool = {"type": "命令行", "path": "/tools/demo.exe", "params": "--token secret-value"}
        self.assertEqual(resolve_command_examples(tool), [])


class ToolManualDrawerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_drawer_renders_origin_command_and_copy(self):
        with tempfile.TemporaryDirectory() as root:
            drawer = ToolDetailDrawer(root)
            tool = {
                "name": "DirSearch目录探测工具",
                "category": "漏洞扫描与利用工具",
                "type": "Python",
                "path": "/tools/gui_scan/dirsearch/dirsearch.py",
                "params": "-h",
                "tags": ["目录探测"],
            }
            drawer.set_tool(tool, {"count": 2, "last_used": 0, "templates": {}})
            self.assertIn("OnlyTools 本地目录收录", drawer.origin.text())
            self.assertIn('python "dirsearch.py" -h', drawer.commands.toPlainText())
            self.assertFalse(drawer.commands.isHidden())
            drawer.copy_commands()
            self.assertEqual(QApplication.clipboard().text(), 'python "dirsearch.py" -h')

    def test_command_section_is_hidden_without_validated_commands(self):
        with tempfile.TemporaryDirectory() as root:
            drawer = ToolDetailDrawer(root)
            drawer.set_tool(
                {"name": "GUI", "category": "其他", "type": "GUI应用", "path": "/tools/gui.exe"},
                {"count": 0, "last_used": 0, "templates": {}},
            )
            self.assertTrue(drawer.commands.isHidden())
            self.assertTrue(drawer.command_header.isHidden())

    def test_existing_manual_metadata_survives_normal_config_edit(self):
        tool = {
            "name": "Demo",
            "category": "其他",
            "type": "命令行",
            "path": "/tools/demo.exe",
            "params": "-h",
            "description": "说明",
            "origin": "项目官网",
            "official_url": "https://example.test/",
            "usage_notes": "仅在授权环境使用。",
            "command_examples": [{"label": "帮助", "command": "demo.exe -h"}],
        }
        dialog = ToolDialog(["其他"], tool)
        saved = dialog.get_tool_data()
        for key in ("origin", "official_url", "usage_notes", "command_examples"):
            self.assertEqual(saved[key], tool[key])


if __name__ == "__main__":
    unittest.main()
