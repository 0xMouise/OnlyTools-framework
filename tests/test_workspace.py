import unittest

from core.workspace import build_workspace


class WorkspaceTests(unittest.TestCase):
    def test_builds_ranked_sections_and_deduplicated_smart_feed(self):
        tools = [
            {"name": "Favorite", "_tool_id": "a"},
            {"name": "Recent", "_tool_id": "b"},
            {
                "name": "Installed",
                "_tool_id": "c",
                "installed_at": "2026-07-31T10:00:00+00:00",
            },
            {"name": "Broken", "_tool_id": "d"},
            {"name": "Frequent", "_tool_id": "e"},
        ]
        usage = {
            "a": (5, 10.0, True),
            "b": (9, 30.0, False),
            "c": (1, 20.0, False),
            "d": (0, 0.0, False),
            "e": (12, 0.0, False),
        }
        snapshot = build_workspace(
            tools,
            lambda tool: usage[tool["_tool_id"]],
            {"Broken": "missing"},
        )
        self.assertEqual(snapshot.sections["favorites"][0]["name"], "Favorite")
        self.assertEqual(snapshot.sections["recent"][0]["name"], "Recent")
        self.assertEqual(snapshot.sections["frequent"][0]["name"], "Frequent")
        self.assertNotIn(
            "Recent",
            [item["name"] for item in snapshot.sections["frequent"]],
        )
        self.assertEqual(snapshot.sections["installed"][0]["name"], "Installed")
        self.assertEqual(snapshot.sections["unhealthy"][0]["name"], "Broken")
        self.assertEqual(
            len(snapshot.sections["smart"]),
            len({item["_tool_id"] for item in snapshot.sections["smart"]}),
        )
        self.assertEqual(snapshot.metrics["unhealthy"], 1)

    def test_empty_usage_falls_back_to_catalog_order(self):
        tools = [{"name": "A"}, {"name": "B"}]
        snapshot = build_workspace(
            tools,
            lambda _tool: (0, 0.0, False),
        )
        self.assertEqual(
            [item["name"] for item in snapshot.sections["smart"]],
            ["A", "B"],
        )


if __name__ == "__main__":
    unittest.main()
