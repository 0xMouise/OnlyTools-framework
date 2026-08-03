import unittest

from core.command_palette import filter_tools, match_commands, parse_query


class CommandPaletteTests(unittest.TestCase):
    def test_parses_commands_without_treating_them_as_search(self):
        parsed = parse_query("> install")
        self.assertEqual(parsed.mode, "command")
        self.assertEqual(parsed.command_text, "install")
        self.assertEqual(match_commands(parsed.command_text)[0].key, "install")

    def test_parses_chinese_and_english_filters_with_free_text(self):
        parsed = parse_query('fscan 分类:信息收集 type:"命令行" 标签:内网')
        self.assertEqual(parsed.mode, "filter")
        self.assertEqual(parsed.free_text, "fscan")
        self.assertEqual(parsed.filters["category"], ["信息收集"])
        self.assertEqual(parsed.filters["type"], ["命令行"])
        self.assertEqual(parsed.filters["tag"], ["内网"])

    def test_filters_catalog_fields_and_health_alias(self):
        tools = [
            {
                "name": "Fscan",
                "category": "信息收集工具",
                "type": "命令行",
                "tags": ["内网"],
            },
            {
                "name": "Other",
                "category": "其他工具",
                "type": "GUI应用",
                "tags": [],
            },
        ]
        parsed = parse_query("分类:信息收集 类型:命令行 标签:内网")
        self.assertEqual(
            [item["name"] for item in filter_tools(tools, parsed)],
            ["Fscan"],
        )
        broken = parse_query("状态:异常")
        self.assertEqual(
            [item["name"] for item in filter_tools(
                tools,
                broken,
                {"Fscan": "missing", "Other": "ok"},
            )],
            ["Fscan"],
        )

    def test_unknown_command_has_no_suggestion(self):
        self.assertEqual(match_commands("does-not-exist"), [])

    def test_health_command_matches_english_and_chinese_alias(self):
        self.assertEqual(match_commands("health")[0].key, "health")
        self.assertEqual(match_commands("诊断")[0].key, "health")

    def test_ai_command_matches_model_alias(self):
        self.assertEqual(match_commands("ai")[0].key, "ai")
        self.assertEqual(match_commands("模型")[0].key, "ai")


if __name__ == "__main__":
    unittest.main()
