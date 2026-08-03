import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

import main


class ClosePreferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.original_settings = dict(main.SETTINGS)

    def tearDown(self):
        main.SETTINGS.clear()
        main.SETTINGS.update(self.original_settings)

    def test_close_prompt_contains_opt_in_checkbox_and_settings_hint(self):
        prompt, minimize, quit_button, cancel, remember = main.build_close_confirmation()
        self.assertIs(prompt.checkBox(), remember)
        self.assertEqual(remember.text(), "记住我的选择")
        self.assertFalse(remember.isChecked())
        self.assertIn("设置", prompt.informativeText())
        self.assertEqual(prompt.defaultButton(), cancel)
        self.assertEqual(minimize.text(), "最小化到托盘")
        self.assertEqual(quit_button.text(), "退出程序")
        prompt.deleteLater()

    @patch.object(main, "save_settings", return_value=True)
    def test_remember_exit_mode_persists_and_updates_live_cache(self, save):
        self.assertTrue(main.remember_exit_mode("tray"))
        self.assertEqual(main.SETTINGS["exit_mode"], "tray")
        self.assertEqual(save.call_args.args[0]["exit_mode"], "tray")

    @patch.object(main, "save_settings", return_value=False)
    def test_failed_save_does_not_change_live_cache(self, _save):
        main.SETTINGS["exit_mode"] = "ask"
        self.assertFalse(main.remember_exit_mode("quit"))
        self.assertEqual(main.SETTINGS["exit_mode"], "ask")

    def test_invalid_mode_is_rejected(self):
        self.assertFalse(main.remember_exit_mode("cancel"))


if __name__ == "__main__":
    unittest.main()
