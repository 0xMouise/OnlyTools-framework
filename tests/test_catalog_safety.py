from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys

from core.catalog_operations import remove_category, rename_category
from core.catalog_repository import CatalogRepository, StaleCatalogError
from core.tool_identity import (
    ToolIdentityStore,
    canonical_tool_path,
    legacy_fingerprint,
    portable_tool_path,
)
from core.tool_launcher import ToolLauncher
from core.user_data import UserData as SharedUserData
from core.portable_paths import settings_for_runtime, settings_for_storage
from services.tool_health import ToolHealthChecker


ROOT = Path(__file__).resolve().parents[1]
ONLYSEARCH_ROOT = ROOT / "OnlySearch"
if str(ONLYSEARCH_ROOT) not in sys.path:
    sys.path.insert(0, str(ONLYSEARCH_ROOT))

from foxtools.user_data import UserData


def load_config_module():
    spec = importlib.util.spec_from_file_location(
        "onefox_dev_config",
        ROOT / "config.py",
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class CatalogOperationTests(unittest.TestCase):
    def test_rename_category_updates_tools_without_mutating_inputs(self):
        tools = [
            {"name": "A", "category": "旧分类"},
            {"name": "B", "category": "其他"},
        ]
        categories = ["最近启动", "我的收藏", "旧分类", "其他"]

        updated_tools, updated_categories = rename_category(
            tools,
            categories,
            "旧分类",
            "新分类",
        )

        self.assertEqual("新分类", updated_tools[0]["category"])
        self.assertEqual("其他", updated_tools[1]["category"])
        self.assertIn("新分类", updated_categories)
        self.assertNotIn("旧分类", updated_categories)
        self.assertEqual("旧分类", tools[0]["category"])

    def test_remove_category_moves_tools_to_uncategorized(self):
        tools = [
            {"name": "A", "category": "待删除"},
            {"name": "B", "category": "其他"},
        ]

        updated_tools, updated_categories = remove_category(
            tools,
            ["待删除", "其他"],
            "待删除",
            "未分类",
        )

        self.assertEqual(2, len(updated_tools))
        self.assertEqual("未分类", updated_tools[0]["category"])
        self.assertEqual("其他", updated_tools[1]["category"])
        self.assertEqual(["其他", "未分类"], updated_categories)


class ConfigPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.config = load_config_module()
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.tools_path = root / "tools.json"
        self.categories_path = root / "categories.json"
        self.tools_path.write_text(
            json.dumps([{"name": "old", "category": "old"}]),
            encoding="utf-8",
        )
        self.categories_path.write_text(
            json.dumps({"categories": ["old"]}),
            encoding="utf-8",
        )
        self.config.TOOLS_FILE = str(self.tools_path)
        self.config.CATEGORIES_FILE = str(self.categories_path)

    def tearDown(self):
        self.temp.cleanup()

    def test_save_catalog_writes_both_files_and_removes_private_fields(self):
        tools = [{"name": "new", "category": "new", "_health": "missing"}]

        self.assertTrue(self.config.save_catalog(tools, ["new"]))

        saved_tools = json.loads(self.tools_path.read_text(encoding="utf-8"))
        saved_categories = json.loads(
            self.categories_path.read_text(encoding="utf-8")
        )
        self.assertNotIn("_health", saved_tools[0])
        self.assertEqual(["new"], saved_categories["categories"])

    def test_save_catalog_rolls_back_if_second_replace_fails(self):
        original_tools = self.tools_path.read_bytes()
        original_categories = self.categories_path.read_bytes()
        real_replace = os.replace
        calls = 0

        def fail_second_replace(source, destination):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("injected second-file failure")
            return real_replace(source, destination)

        with patch.object(
            self.config.os,
            "replace",
            side_effect=fail_second_replace,
        ):
            result = self.config.save_catalog(
                [{"name": "new", "category": "new"}],
                ["new"],
            )

        self.assertFalse(result)
        self.assertEqual(original_tools, self.tools_path.read_bytes())
        self.assertEqual(
            original_categories,
            self.categories_path.read_bytes(),
        )


class ReleaseLayoutTests(unittest.TestCase):
    def test_release_mode_uses_expected_tools_directory(self):
        self.assertFalse((ROOT / ".onlytools-readonly").exists())
        if (ROOT / "tools").exists():
            self.assertTrue((ROOT / "tools").is_dir())
        else:
            payload = json.loads((ROOT / "config" / "tools.json").read_text(encoding="utf-8"))
            self.assertEqual(payload, [])


class ToolIdentityTests(unittest.TestCase):
    def test_fingerprint_is_stable_for_portable_tool_paths(self):
        tool_relative = {
            "name": "Example",
            "category": "扫描",
            "path": "/tools/example/tool.exe",
            "type": "GUI应用",
        }
        tool_absolute = {
            **tool_relative,
            "path": str(ROOT / "tools" / "example" / "tool.exe"),
        }
        self.assertEqual(
            legacy_fingerprint(tool_relative, ROOT),
            legacy_fingerprint(tool_absolute, ROOT),
        )
        self.assertEqual(
            "tools/Example/Tool.EXE",
            portable_tool_path(
                str(ROOT / "tools" / "Example" / "Tool.EXE"),
                ROOT,
            ),
        )

    def test_identity_store_is_idempotent_and_tracks_orphans(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "config").mkdir()
            store = ToolIdentityStore(root)
            first_tools = [
                {
                    "name": "A",
                    "category": "分类",
                    "path": "/tools/a.exe",
                    "type": "GUI应用",
                },
                {
                    "name": "B",
                    "category": "分类",
                    "path": "/tools/b.exe",
                    "type": "GUI应用",
                },
            ]
            first = store.sync(first_tools)
            second = store.sync(first_tools)
            self.assertEqual(first, second)

            store.sync(first_tools[:1])
            payload = json.loads(
                (root / "config" / "tool_ids.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(1, len(payload["tools"]))
            self.assertEqual(1, len(payload["orphans"]))

    def test_identity_store_rejects_duplicate_fingerprint(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "config").mkdir()
            tool = {
                "name": "A",
                "category": "分类",
                "path": "/tools/a.exe",
                "type": "GUI应用",
            }
            with self.assertRaises(ValueError):
                ToolIdentityStore(root).sync([dict(tool), dict(tool)])


class CatalogRepositoryTests(unittest.TestCase):
    def create_repository(self, root: Path) -> CatalogRepository:
        (root / "config").mkdir(parents=True)
        (root / "config" / "tools.json").write_text(
            json.dumps(
                [
                    {
                        "name": "A",
                        "category": "分类",
                        "path": "/tools/a.exe",
                        "type": "GUI应用",
                    }
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (root / "config" / "categories.json").write_text(
            json.dumps(
                {"categories": ["最近启动", "我的收藏", "分类"]},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return CatalogRepository(root)

    def test_repository_uses_fixed_root_independent_of_cwd(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = self.create_repository(root)
            original_cwd = Path.cwd()
            try:
                os.chdir(original_cwd.parent)
                snapshot = repository.load()
            finally:
                os.chdir(original_cwd)
            self.assertEqual(1, len(snapshot.tools))
            self.assertEqual(3, len(snapshot.categories))
            self.assertTrue(snapshot.tools[0].get("_tool_id"))

    def test_repository_revision_rejects_stale_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            repository = self.create_repository(Path(directory))
            first = repository.load()
            stale = repository.load()
            updated = repository.save(
                first.tools,
                [*first.categories, "新分类"],
                expected=first,
            )
            self.assertEqual(1, updated.revision)
            with self.assertRaises(StaleCatalogError):
                repository.save(
                    stale.tools,
                    stale.categories,
                    expected=stale,
                )

    def test_repository_save_strips_private_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = self.create_repository(root)
            snapshot = repository.load()
            snapshot.tools[0]["_health"] = "missing"
            saved = repository.save(
                snapshot.tools,
                snapshot.categories,
                expected=snapshot,
            )
            raw = json.loads(
                (root / "config" / "tools.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertNotIn("_health", raw[0])
            self.assertEqual(1, saved.revision)


class FoxToolsUserDataMigrationTests(unittest.TestCase):
    def test_legacy_keys_migrate_to_tool_id_with_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory)
            old_key = "A|分类|/tools/a.exe"
            (data_dir / "usage.json").write_text(
                json.dumps(
                    {
                        old_key: {
                            "count": 3,
                            "last_used": 10,
                            "favorite": True,
                        }
                    }
                ),
                encoding="utf-8",
            )
            (data_dir / "parameters.json").write_text(
                json.dumps(
                    {
                        old_key: {
                            "templates": {"默认": "-h 127.0.0.1"},
                            "history": ["-h 127.0.0.1"],
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (data_dir / "pins.json").write_text(
                json.dumps({"1": old_key}),
                encoding="utf-8",
            )
            user_data = UserData(data_dir)

            changed = user_data.migrate_tool_keys(
                {old_key: "stable-tool-id"}
            )

            self.assertTrue(changed)
            self.assertIn("stable-tool-id", user_data.usage)
            self.assertTrue(
                user_data.usage["stable-tool-id"]["favorite"]
            )
            self.assertEqual(
                "stable-tool-id",
                user_data.pinned_key(1),
            )
            self.assertTrue(
                (
                    data_dir
                    / "usage.json.pre-tool-id.bak"
                ).exists()
            )


class SharedToolLauncherTests(unittest.TestCase):
    def create_root(self, directory: str) -> Path:
        root = Path(directory)
        (root / "config").mkdir()
        (root / "tools").mkdir()
        (root / "python3").mkdir()
        (root / "Java_path" / "Java_8_win" / "bin").mkdir(parents=True)
        (root / "config" / "settings.json").write_text(
            json.dumps(
                {
                    "python_path": "python3/python.exe",
                    "java8_path": "Java_path/Java_8_win/bin",
                }
            ),
            encoding="utf-8",
        )
        (root / "python3" / "python.exe").touch()
        (root / "Java_path" / "Java_8_win" / "bin" / "java.exe").touch()
        return root

    def test_builds_equivalent_gui_plan_for_dict_and_object(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.create_root(directory)
            target = root / "tools" / "demo.exe"
            target.touch()
            launcher = ToolLauncher(root)
            from types import SimpleNamespace

            mapping_plan = launcher.build_plan(
                {
                    "type": "GUI应用",
                    "path": "/tools/demo.exe",
                    "params": "--safe",
                }
            )
            object_plan = launcher.build_plan(
                SimpleNamespace(
                    tool_type="GUI应用",
                    path="/tools/demo.exe",
                    params="--safe",
                )
            )
            self.assertEqual(mapping_plan, object_plan)
            self.assertFalse(mapping_plan.interactive)
            self.assertEqual(str(target), mapping_plan.executable)

    def test_python_java_batch_and_web_plans_are_explicit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.create_root(directory)
            script = root / "tools" / "scan.py"
            jar = root / "tools" / "scan.jar"
            batch = root / "tools" / "scan.cmd"
            for target in (script, jar, batch):
                target.touch()
            launcher = ToolLauncher(root)

            python_plan = launcher.build_plan(
                {"type": "Python", "path": "/tools/scan.py", "params": "-h"}
            )
            java_plan = launcher.build_plan(
                {"type": "JAVA8", "path": "/tools/scan.jar", "params": "-Xmx1g"}
            )
            batch_plan = launcher.build_plan(
                {"type": "批处理", "path": "/tools/scan.cmd", "params": "/?"}
            )
            web_plan = launcher.build_plan(
                {"type": "网页", "url": "example.com"}
            )

            self.assertTrue(python_plan.executable.endswith("python.exe"))
            self.assertEqual(str(script), python_plan.arguments[0])
            self.assertTrue(java_plan.executable.endswith("java.exe"))
            self.assertIn("-jar", java_plan.arguments)
            self.assertEqual("cmd.exe", batch_plan.executable)
            self.assertEqual("/K", batch_plan.arguments[0])
            self.assertEqual("http://example.com", web_plan.web_url)

    def test_launch_uses_argument_array_and_shell_false(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.create_root(directory)
            target = root / "tools" / "demo.exe"
            target.touch()
            with patch("core.tool_launcher.subprocess.Popen") as popen:
                ToolLauncher(root).launch(
                    {"type": "GUI应用", "path": "/tools/demo.exe"}
                )
            args, kwargs = popen.call_args
            self.assertIsInstance(args[0], list)
            self.assertFalse(kwargs["shell"])
            self.assertEqual(str(target), args[0][0])

    def test_readonly_marker_blocks_before_process_creation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.create_root(directory)
            (root / ".onefox-dev-readonly").touch()
            with patch("core.tool_launcher.subprocess.Popen") as popen:
                with self.assertRaises(RuntimeError):
                    ToolLauncher(root).launch(
                        {"type": "网页", "url": "https://example.com"}
                    )
            popen.assert_not_called()


class SharedUserDataTests(unittest.TestCase):
    def test_merges_legacy_foxtools_data_and_keeps_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shared = root / "shared"
            legacy = root / "legacy"
            legacy.mkdir()
            (legacy / "usage.json").write_text(
                json.dumps(
                    {
                        "tool-id": {
                            "count": 4,
                            "last_used": 20,
                            "favorite": True,
                        }
                    }
                ),
                encoding="utf-8",
            )
            state = SharedUserData(shared, legacy_dir=legacy)

            self.assertEqual((4, 20.0), state.usage_for("tool-id"))
            self.assertTrue(state.is_favorite("tool-id"))
            self.assertTrue((legacy / "usage.json").exists())
            self.assertTrue((shared / ".foxtools-data-migrated").exists())

    def test_imports_onefox_favorites_and_recent_order(self):
        with tempfile.TemporaryDirectory() as directory:
            state = SharedUserData(Path(directory))
            with patch("core.user_data.time.time", return_value=100):
                state.import_legacy_onefox(
                    ["favorite-id"],
                    ["newest-id", "older-id"],
                )

            self.assertTrue(state.is_favorite("favorite-id"))
            newest = state.usage_for("newest-id")
            older = state.usage_for("older-id")
            self.assertGreater(newest[1], older[1])
            self.assertEqual(1, newest[0])

    def test_one_state_instance_exposes_launch_and_favorite_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory)
            onefox_side = SharedUserData(data_dir)
            foxtools_side = SharedUserData(data_dir)
            onefox_side.record_launch("stable-id")
            onefox_side.set_favorite("stable-id", True)

            self.assertEqual(1, foxtools_side.usage_for("stable-id")[0])
            self.assertTrue(foxtools_side.is_favorite("stable-id"))


class PortablePathTests(unittest.TestCase):
    def test_old_onefox_bundled_paths_rebase_to_new_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "python3").mkdir()
            (root / "python3" / "python.exe").touch()
            settings = {
                "python_path": r"E:\OneFox\python3\python.exe",
                "java8_path": "",
                "java11_path": "",
            }

            stored = settings_for_storage(settings, root)
            runtime = settings_for_runtime(stored, root)

            self.assertEqual("python3/python.exe", stored["python_path"])
            self.assertEqual(
                str(root / "python3" / "python.exe"),
                runtime["python_path"],
            )

    def test_external_interpreter_remains_absolute(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            external = Path(directory).parent / "external-python.exe"
            settings = {
                "python_path": "",
                "java8_path": "",
                "java11_path": "",
                "cli_python_interpreters": [
                    {"name": "external", "path": str(external)}
                ],
            }
            stored = settings_for_storage(settings, root)
            self.assertEqual(
                str(external),
                stored["cli_python_interpreters"][0]["path"],
            )

    def test_tool_health_root_does_not_depend_on_cwd(self):
        checker = ToolHealthChecker()
        expected = ROOT / "tools" / "example" / "tool.exe"
        self.assertEqual(
            str(expected),
            checker._resolve_path("/tools/example/tool.exe"),
        )


if __name__ == "__main__":
    unittest.main()
