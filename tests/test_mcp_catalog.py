import json
from pathlib import Path
import tempfile
import unittest

from core.mcp_catalog import McpPolicyError, OnlyToolsCatalogService
from core.tool_identity import legacy_fingerprint, stable_tool_id

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_ONLY = json.loads(
    (ROOT / "config" / "tools.json").read_text(encoding="utf-8")
) == []


class McpCatalogTests(unittest.TestCase):
    def _root(self, tools):
        temporary = tempfile.TemporaryDirectory()
        root = Path(temporary.name)
        (root / "config").mkdir()
        (root / "tools").mkdir()
        records = []
        for item in tools:
            record = dict(item)
            entry = root / "tools" / record.pop("entry")
            entry.parent.mkdir(parents=True, exist_ok=True)
            entry.write_bytes(b"fixture")
            record["path"] = str(entry)
            records.append(record)
        (root / "config" / "tools.json").write_text(
            json.dumps({"tools": records}, ensure_ascii=False), encoding="utf-8"
        )
        (root / "config" / "categories.json").write_text(
            json.dumps({"categories": ["信息收集工具", "漏洞扫描与利用工具"]}, ensure_ascii=False),
            encoding="utf-8",
        )
        approved_id = stable_tool_id(legacy_fingerprint(records[0], root))
        (root / "config" / "mcp_policy.json").write_text(
            json.dumps({"mode": "read_only", "approved_tool_ids": [approved_id]}),
            encoding="utf-8",
        )
        self.addCleanup(temporary.cleanup)
        return root, approved_id

    def test_only_static_allowlist_is_returned(self):
        root, approved_id = self._root([
            {"name": "finger", "category": "信息收集工具", "type": "命令行", "entry": "finger.exe", "params": "-h"},
            {"name": "scanner", "category": "漏洞扫描与利用工具", "type": "命令行", "entry": "scan.exe", "params": "-h"},
        ])
        service = OnlyToolsCatalogService(root)
        result = service.list_tools()
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["tool_id"], approved_id)
        self.assertFalse(result["items"][0]["execution_available"])
        self.assertNotIn(str(root), json.dumps(result, ensure_ascii=False))

    def test_unknown_or_excluded_tool_does_not_leak(self):
        root, _ = self._root([
            {"name": "finger", "category": "信息收集工具", "type": "命令行", "entry": "finger.exe", "params": "-h"},
        ])
        result = OnlyToolsCatalogService(root).get_tool("not-approved")
        self.assertEqual(result["error"]["code"], "not_found")
        self.assertNotIn("finger.exe", json.dumps(result, ensure_ascii=False))

    def test_approved_tool_must_keep_safe_invariants(self):
        root, _ = self._root([
            {"name": "gui", "category": "信息收集工具", "type": "GUI应用", "entry": "gui.exe", "params": "-h"},
        ])
        with self.assertRaises(McpPolicyError):
            OnlyToolsCatalogService(root).summary()

    def test_search_and_pagination_are_bounded(self):
        root, _ = self._root([
            {"name": "finger", "category": "信息收集工具", "type": "命令行", "entry": "finger.exe", "params": "-h"},
        ])
        service = OnlyToolsCatalogService(root)
        self.assertEqual(service.search_tools("finger", limit=999)["limit"], 50)
        self.assertEqual(service.search_tools(" ")["error"]["code"], "invalid_query")

    @unittest.skipIf(FRAMEWORK_ONLY, "框架源码版不分发作者的 MCP 工具目录")
    def test_real_policy_is_read_only_and_all_entries_exist(self):
        root = Path(__file__).resolve().parents[1]
        service = OnlyToolsCatalogService(root)
        summary = service.summary()
        listing = service.list_tools(limit=50)
        self.assertEqual(summary["mode"], "read_only")
        self.assertEqual(summary["approved_total"], 26)
        self.assertEqual(listing["total"], 26)
        self.assertTrue(all(item["entry_exists"] for item in listing["items"]))
        self.assertTrue(all(not item["execution_available"] for item in listing["items"]))
        self.assertEqual(summary["profile_counts"]["active_recon"], 14)
        self.assertEqual(summary["profile_counts"]["vulnerability_detection"], 8)

    @unittest.skipIf(FRAMEWORK_ONLY, "框架源码版不分发作者的 MCP 工具目录")
    def test_profile_filter_and_metadata_only_records(self):
        root = Path(__file__).resolve().parents[1]
        service = OnlyToolsCatalogService(root)
        passive = service.list_tools(profile="passive_recon", limit=50)
        self.assertEqual(passive["total"], 3)
        self.assertTrue(all(item["mcp_profile"] == "passive_recon" for item in passive["items"]))
        oneforall = service.search_tools("OneForALL", profile="passive_recon")
        self.assertEqual(oneforall["items"][0]["documentation_level"], "metadata_only")
        self.assertEqual(oneforall["items"][0]["command_examples"], [])

    @unittest.skipIf(FRAMEWORK_ONLY, "框架源码版不分发作者的 MCP 工具目录")
    def test_high_risk_tools_remain_excluded_from_real_search(self):
        root = Path(__file__).resolve().parents[1]
        service = OnlyToolsCatalogService(root)
        for query in ("Mimikatz", "SQLMAP", "Neo-reGeorg", "GoExec", "xlsx_tool"):
            with self.subTest(query=query):
                self.assertEqual(service.search_tools(query)["total"], 0)

    def test_master_switch_blocks_catalog_without_breaking_status(self):
        root, _ = self._root([
            {"name": "finger", "category": "信息收集工具", "type": "命令行", "entry": "finger.exe", "params": "-h"},
        ])
        service = OnlyToolsCatalogService(root)
        service.manager.set_enabled(False)
        result = service.list_tools()
        self.assertFalse(result["enabled"])
        self.assertEqual(result["error"]["code"], "mcp_disabled")


if __name__ == "__main__":
    unittest.main()
