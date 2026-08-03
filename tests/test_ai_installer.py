import json
import os
from pathlib import Path
import tempfile
import unittest
import zipfile

from core.ai_installer import (
    AIInstallEngine,
    EntryCandidate,
    InstallError,
    SourceKind,
)


def test_install_analysis_recommends_category_and_command():
    assert AIInstallEngine.infer_category("fscan", "https://example.test/fscan.zip") == "漏洞扫描与利用工具"
    candidate = EntryCandidate("bin/tool.py", "Python", 80, [])
    assert AIInstallEngine.command_for_candidate(candidate) == 'python "bin\\tool.py"'
from core.catalog_repository import CatalogRepository


class AIInstallEngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "config").mkdir()
        (self.root / "tools").mkdir()
        (self.root / "config" / "tools.json").write_text(
            "[]",
            encoding="utf-8",
        )
        (self.root / "config" / "categories.json").write_text(
            json.dumps({"categories": ["其他工具"]}, ensure_ascii=False),
            encoding="utf-8",
        )
        self.repository = CatalogRepository(self.root, ["其他工具"])
        self.engine = AIInstallEngine(self.root, self.repository)

    def tearDown(self):
        self.temp.cleanup()

    def make_zip(self, name="DemoTool.zip", files=None):
        archive = self.root / name
        with zipfile.ZipFile(archive, "w") as package:
            for path, content in (files or {"DemoTool/DemoTool.exe": b"MZ"}).items():
                package.writestr(path, content)
        return archive

    def test_parses_github_and_download_commands_without_execution(self):
        github = self.engine.parse_source(
            "git clone https://github.com/example/DemoTool.git"
        )
        self.assertEqual(github.kind, SourceKind.GITHUB)
        self.assertEqual(github.github_repo, "DemoTool")

        direct = self.engine.parse_source(
            "curl.exe -L https://example.test/DemoTool.zip -o demo.zip"
        )
        self.assertEqual(direct.kind, SourceKind.ARCHIVE_URL)
        self.assertEqual(direct.url, "https://example.test/DemoTool.zip")

    def test_rejects_http_and_non_archive_sources(self):
        with self.assertRaisesRegex(InstallError, "HTTPS"):
            self.engine.parse_source("curl http://example.test/tool.zip")
        with self.assertRaisesRegex(InstallError, "ZIP"):
            self.engine.parse_source("https://example.test/install.ps1")

    def test_github_release_prefers_windows_x64_asset(self):
        source = self.engine.parse_source(
            "https://github.com/example/DemoTool/releases/latest"
        )
        self.engine._read_json = lambda _url: {
            "assets": [
                {
                    "name": "demotool-linux-amd64.tar.gz",
                    "browser_download_url": "https://example.test/linux.tar.gz",
                },
                {
                    "name": "demotool-windows-x64.zip",
                    "browser_download_url": "https://example.test/windows.zip",
                },
            ]
        }
        url, name = self.engine._resolve_remote(source)
        self.assertEqual(url, "https://example.test/windows.zip")
        self.assertEqual(name, "demotool-windows-x64.zip")

    def test_safe_extract_rejects_path_traversal(self):
        archive = self.make_zip(
            files={"../escaped.exe": b"MZ"},
        )
        plan = self.engine.create_plan(str(archive))
        with self.assertRaisesRegex(InstallError, "越界路径"):
            self.engine.prepare(plan)
        self.assertFalse((self.root / "escaped.exe").exists())

    @unittest.skipUnless(os.name == "nt", "Windows long-path behavior")
    def test_extracts_windows_paths_longer_than_260_characters(self):
        long_name = "/".join(["nested_segment"] * 20) + "/LongTool.exe"
        archive = self.make_zip(files={long_name: b"MZ"})
        plan = self.engine.create_plan(str(archive))
        self.engine.prepare(plan)
        expected = "/".join(["nested_segment"] * 19) + "/LongTool.exe"
        self.assertEqual(plan.candidates[0].relative_path, expected)
        self.engine.cleanup(plan)

    def test_local_prepare_infers_ranked_entry_and_hash(self):
        archive = self.make_zip(
            files={
                "DemoTool/DemoTool.exe": b"MZ",
                "DemoTool/helpers/test.py": b"print('helper')",
                "DemoTool/run.bat": b"@echo off",
            },
        )
        plan = self.engine.create_plan(str(archive), "信息收集工具")
        self.engine.prepare(plan)
        self.assertEqual(plan.candidates[0].relative_path, "DemoTool.exe")
        self.assertEqual(plan.candidates[0].tool_type, "GUI应用")
        self.assertEqual(len(plan.sha256), 64)
        self.assertTrue(plan.payload_root.exists())
        self.engine.cleanup(plan)

    def test_repairs_gbk_zip_names_and_prefers_newer_main_entry(self):
        info = zipfile.ZipInfo("Gobyºì¶Ó°æ/Goby.exe")
        info.flag_bits = 0
        self.assertEqual(
            self.engine._decode_zip_name(info),
            "Goby红队版/Goby.exe",
        )

        archive = self.make_zip(
            files={
                "Goby红队版/Goby-v2.0.5/Goby.exe": b"MZ-old",
                "Goby红队版/Goby-v2.4.7/Goby.exe": b"MZ-new",
                "Goby红队版/Goby-v2.4.7/npcap-1.74.exe": b"MZ-driver",
                "Goby红队版/Goby-v2.4.7/node_modules/elevate.exe": b"MZ-helper",
                "Goby红队版/Goby-v2.4.7/ChromeSetup.exe": b"MZ-setup",
            },
        )
        plan = self.engine.create_plan(str(archive))
        self.engine.prepare(plan)
        self.assertIn("v2.4.7/Goby.exe", plan.candidates[0].relative_path)
        self.assertGreater(
            plan.candidates[0].score,
            next(item.score for item in plan.candidates if "npcap" in item.relative_path),
        )
        self.engine.cleanup(plan)

    def test_commit_moves_payload_and_saves_catalog(self):
        archive = self.make_zip()
        plan = self.engine.create_plan(str(archive), "信息收集工具")
        self.engine.prepare(plan)
        tool = self.engine.commit(plan, plan.candidates[0], name="Demo Tool")

        installed = (
            self.root / "tools" / "ai_installed" / "DemoTool" / "DemoTool.exe"
        )
        self.assertTrue(installed.exists())
        self.assertEqual(tool["name"], "Demo Tool")
        snapshot = self.repository.load()
        self.assertEqual(len(snapshot.tools), 1)
        self.assertEqual(snapshot.tools[0]["type"], "GUI应用")
        self.assertEqual(snapshot.tools[0]["category"], "信息收集工具")
        self.assertIn("信息收集工具", snapshot.categories)
        self.assertTrue(snapshot.tools[0]["path"].endswith("DemoTool.exe"))
        self.assertEqual(snapshot.tools[0]["install_scope"], "full")
        self.assertGreater(snapshot.tools[0]["install_size"], 0)

    def test_entry_directory_scope_excludes_other_versions(self):
        archive = self.make_zip(
            files={
                "Bundle/v1/OldTool.exe": b"MZ-old",
                "Bundle/v2/NewTool.exe": b"MZ-new",
                "Bundle/docs/readme.txt": b"docs",
            },
        )
        plan = self.engine.create_plan(str(archive))
        self.engine.prepare(plan)
        candidate = next(
            item for item in plan.candidates
            if item.relative_path == "v2/NewTool.exe"
        )
        tool = self.engine.commit(
            plan,
            candidate,
            name="New Tool",
            scope="entry_dir",
        )
        destination = self.root / "tools" / "ai_installed" / "DemoTool"
        self.assertTrue((destination / "NewTool.exe").exists())
        self.assertFalse((destination / "OldTool.exe").exists())
        self.assertFalse((destination / "readme.txt").exists())
        self.assertEqual(tool["install_scope"], "entry_dir")
        self.assertEqual(tool["install_files"], 1)

    def test_duplicate_name_does_not_move_payload(self):
        archive = self.make_zip()
        first = self.engine.create_plan(str(archive))
        self.engine.prepare(first)
        self.engine.commit(first, first.candidates[0], name="Demo")

        second_archive = self.make_zip("Another.zip")
        second = self.engine.create_plan(str(second_archive))
        self.engine.prepare(second)
        with self.assertRaisesRegex(InstallError, "已经存在"):
            self.engine.commit(second, second.candidates[0], name="Demo")
        self.assertTrue(second.payload_root.exists())
        self.engine.cleanup(second)

    def test_catalog_failure_rolls_installed_directory_back(self):
        archive = self.make_zip()
        plan = self.engine.create_plan(str(archive))
        self.engine.prepare(plan)

        def fail_save(*_args, **_kwargs):
            raise OSError("injected catalog failure")

        self.repository.save = fail_save
        with self.assertRaisesRegex(InstallError, "已尝试回滚"):
            self.engine.commit(plan, plan.candidates[0], name="Rollback Demo")

        destination = self.root / "tools" / "ai_installed" / "DemoTool"
        self.assertFalse(destination.exists())
        self.assertTrue(plan.payload_root.exists())
        self.engine.cleanup(plan)


if __name__ == "__main__":
    unittest.main()
