import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from core.ai_install_manager import AIInstallManager
from core.ai_installer import AIInstallEngine, InstallError
from core.catalog_repository import CatalogRepository


class AIInstallManagerTests(unittest.TestCase):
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
        self.manager = AIInstallManager(self.root, self.repository)

    def tearDown(self):
        self.temp.cleanup()

    def install_fixture(self):
        archive = self.root / "Managed.zip"
        with zipfile.ZipFile(archive, "w") as package:
            package.writestr("Managed/Managed.exe", b"MZ-managed")
            package.writestr("Managed/data/rules.json", b"{}")
        plan = self.engine.create_plan(str(archive))
        self.engine.prepare(plan)
        return self.engine.commit(plan, plan.candidates[0], name="Managed Tool")

    def test_lists_health_and_repairs_legacy_metadata(self):
        tool = self.install_fixture()
        snapshot = self.repository.load()
        legacy = dict(snapshot.tools[0])
        for key in ("install_root", "install_size", "install_files", "installed_at"):
            legacy.pop(key, None)
        self.repository.save([legacy], snapshot.categories, expected=snapshot)

        assets = self.manager.list_assets()
        self.assertEqual(len(assets), 1)
        self.assertEqual(assets[0].status, "healthy")
        self.assertEqual(assets[0].file_count, 2)
        repaired = self.manager.repair_metadata(str(tool["name"]))
        self.assertEqual(repaired["install_files"], 2)
        self.assertGreater(repaired["install_size"], 0)
        self.assertTrue(repaired["installed_at"])

    def test_uninstall_removes_card_and_managed_root(self):
        tool = self.install_fixture()
        asset = self.manager.list_assets()[0]
        self.assertTrue(asset.root.exists())
        result = self.manager.uninstall(str(tool["name"]))
        self.assertFalse(result.removed_root.exists())
        self.assertEqual(self.repository.load().tools, [])

    def test_uninstall_catalog_failure_restores_directory(self):
        tool = self.install_fixture()
        asset = self.manager.list_assets()[0]

        def fail_save(*_args, **_kwargs):
            raise OSError("injected save failure")

        self.repository.save = fail_save
        with self.assertRaisesRegex(InstallError, "已尝试恢复"):
            self.manager.uninstall(str(tool["name"]))
        self.assertTrue(asset.root.exists())

    def test_refuses_to_uninstall_non_managed_tool(self):
        snapshot = self.repository.load()
        normal = {
            "name": "Manual Tool",
            "category": "其他工具",
            "type": "GUI应用",
            "path": str(self.root / "manual.exe"),
        }
        self.repository.save([normal], snapshot.categories, expected=snapshot)
        with self.assertRaisesRegex(InstallError, "只允许"):
            self.manager.uninstall("Manual Tool")


if __name__ == "__main__":
    unittest.main()
