import unittest

from core.llm_client import normalize_profile, normalize_profiles, resolve_api_key, validate_profile


class LLMProfileTests(unittest.TestCase):
    def test_profiles_are_provider_neutral_and_ids_are_unique(self):
        profiles = normalize_profiles([
            {"id": "same", "name": "DeepSeek", "provider": "deepseek", "model": "deepseek-chat"},
            {"id": "same", "name": "Local", "provider": "ollama", "protocol": "ollama", "model": "qwen2.5"},
        ])
        self.assertEqual([item["id"] for item in profiles], ["same", "same-2"])
        self.assertEqual(profiles[0]["base_url"], "https://api.deepseek.com/v1")
        self.assertEqual(profiles[1]["base_url"], "http://127.0.0.1:11434/v1")

    def test_api_key_is_resolved_only_from_named_environment_variable(self):
        profile = normalize_profile({"api_key_env": "ONLYTOOLS_KEY"})
        self.assertEqual(resolve_api_key(profile, {"ONLYTOOLS_KEY": "secret"}), "secret")
        self.assertEqual(resolve_api_key(profile, {}), "")
        self.assertEqual(normalize_profile({"api_key": "secret"})["api_key_env"], "")

    def test_validation_allows_custom_provider_and_rejects_incomplete_profile(self):
        profile = normalize_profile({"provider": "my-gateway", "base_url": "https://example.test/v1", "model": "model-a"})
        self.assertEqual(profile["provider"], "custom")
        self.assertEqual(validate_profile(profile), [])
        self.assertTrue(validate_profile(normalize_profile({"name": "missing"})))


if __name__ == "__main__":
    unittest.main()
