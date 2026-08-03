import json
import os
from pathlib import Path
import tempfile
import time
import unittest

from core.health_center import HealthCenter, HealthIssue
from core.ai_installer import InstallError


class HealthCenterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "config").mkdir()
        (self.root / "tools").mkdir()
        (self.root / "python3").mkdir()
        (self.root / "Java_path").mkdir()
        for name, value in (
            ("tools.json", []),
            ("categories.json", ["信息收集"]),
            ("settings.json", {}),
        ):
            (self.root / "config" / name).write_text(
                json.dumps(value, ensure_ascii=False),
                encoding="utf-8",
            )

    def tearDown(self):
        self.temp.cleanup()

    def test_detects_catalog_runtime_and_tool_problems(self):
        tools = [
            {
                "_tool_id": "one",
                "name": "Fscan",
                "category": "未登记",
                "type": "GUI应用",
                "path": "tools/missing.exe",
            },
            {
                "_tool_id": "two",
                "name": "Fscan",
                "category": "信息收集",
                "type": "GUI应用",
                "path": "tools/missing.exe",
            },
        ]
        settings = {
            "python_path": "",
            "java8_path": "missing-java8",
            "java11_path": "missing-java11",
        }
        report = HealthCenter(self.root).scan(
            tools=tools,
            categories=["信息收集"],
            settings=settings,
        )
        ids = {issue.issue_id for issue in report.issues}
        self.assertIn("runtime.missing.python_path", ids)
        self.assertIn("catalog.duplicate_names", ids)
        self.assertIn("catalog.duplicate_paths", ids)
        self.assertIn("catalog.orphan_categories", ids)
        self.assertTrue(any(value.startswith("tool.missing.") for value in ids))

    def test_detects_custom_and_default_interpreter_type_mismatch(self):
        fake_java = self.root / "java.exe"
        fake_java.touch()
        settings = {
            "python_path": str(fake_java),
            "java8_path": str(fake_java),
            "java11_path": str(fake_java),
            "cli_python_interpreters": [
                {"name": "Java 25", "path": str(fake_java)}
            ],
            "cli_default_python": "Java 25",
        }
        report = HealthCenter(self.root).scan(
            tools=[],
            categories=[],
            settings=settings,
        )
        ids = {issue.issue_id for issue in report.issues}
        self.assertIn("runtime.custom_type.cli_python_interpreters.0", ids)
        self.assertIn("runtime.default_python_type", ids)

    def test_stale_staging_cleanup_is_explicit_and_age_guarded(self):
        stale = self.root / "config" / "install_staging" / "old-task"
        stale.mkdir(parents=True)
        (stale / "payload.bin").touch()
        old = time.time() - HealthCenter.STALE_SECONDS - 60
        os.utime(stale, (old, old))
        center = HealthCenter(self.root)
        report = center.scan(tools=[], categories=[], settings={})
        issue = next(
            item for item in report.issues
            if item.fix_action == "clean_staging"
        )
        self.assertIn("已清理", center.apply_fix(issue))
        self.assertFalse(stale.exists())

        young = self.root / "config" / "install_staging" / "young-task"
        young.mkdir(parents=True)
        guarded = HealthIssue(
            "manual",
            "warning",
            "暂存",
            "测试",
            "",
            "",
            "clean_staging",
            {"path": str(young)},
        )
        with self.assertRaises(InstallError):
            center.apply_fix(guarded)
        self.assertTrue(young.exists())

    def test_staging_cleanup_rejects_path_outside_allowlist(self):
        outside = self.root / "outside"
        outside.mkdir()
        issue = HealthIssue(
            "manual",
            "warning",
            "暂存",
            "测试",
            "",
            "",
            "clean_staging",
            {"path": str(outside)},
        )
        with self.assertRaises(InstallError):
            HealthCenter(self.root).apply_fix(issue)
        self.assertTrue(outside.exists())


if __name__ == "__main__":
    unittest.main()
