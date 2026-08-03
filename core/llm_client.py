"""Provider-neutral LLM profile helpers.

The installer can use this boundary later without knowing whether the user
selected DeepSeek, OpenAI, a local Ollama server, or another compatible API.
This module deliberately does not send requests or execute user commands.
"""
from __future__ import annotations

import os
import re
from typing import Any


DEFAULT_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "ollama": "http://127.0.0.1:11434/v1",
    "custom": "",
}
SUPPORTED_PROTOCOLS = ("openai_compatible", "ollama")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{1,127}$")


def normalize_profile(value: Any, index: int = 0) -> dict[str, Any]:
    """Return a safe, portable profile without retaining plaintext secrets."""
    raw = value if isinstance(value, dict) else {}
    provider = str(raw.get("provider", "custom") or "custom").strip().casefold()
    if provider not in DEFAULT_BASE_URLS:
        provider = "custom"
    protocol = str(raw.get("protocol", "openai_compatible") or "openai_compatible").strip().casefold()
    if protocol not in SUPPORTED_PROTOCOLS:
        protocol = "openai_compatible"
    name = str(raw.get("name", "") or "").strip() or f"模型 {index + 1}"
    profile_id = str(raw.get("id", "") or "").strip() or f"profile-{index + 1}"
    base_url = str(raw.get("base_url", "") or "").strip().rstrip("/")
    if not base_url:
        base_url = DEFAULT_BASE_URLS.get(provider, "")
    env_name = str(raw.get("api_key_env", "") or "").strip()
    if env_name and not _ENV_NAME.fullmatch(env_name):
        env_name = ""
    return {
        "id": profile_id,
        "name": name,
        "provider": provider,
        "protocol": protocol,
        "base_url": base_url,
        "model": str(raw.get("model", "") or "").strip(),
        "api_key_env": env_name,
        "enabled": bool(raw.get("enabled", True)),
    }


def normalize_profiles(value: Any) -> list[dict[str, Any]]:
    profiles = value if isinstance(value, list) else []
    output = []
    used = set()
    for index, item in enumerate(profiles):
        profile = normalize_profile(item, index)
        base_id = profile["id"]
        candidate = base_id
        suffix = 2
        while candidate in used:
            candidate = f"{base_id}-{suffix}"
            suffix += 1
        profile["id"] = candidate
        used.add(candidate)
        output.append(profile)
    return output


def resolve_api_key(profile: dict[str, Any], environ: dict[str, str] | None = None) -> str:
    """Read a key only from the named environment variable."""
    env = os.environ if environ is None else environ
    name = str(profile.get("api_key_env", "") or "").strip()
    return str(env.get(name, "") or "") if name else ""


def validate_profile(profile: dict[str, Any]) -> list[str]:
    errors = []
    if not str(profile.get("name", "") or "").strip():
        errors.append("配置名称不能为空")
    if not str(profile.get("base_url", "") or "").strip():
        errors.append("API 地址不能为空")
    if not str(profile.get("model", "") or "").strip():
        errors.append("模型名称不能为空")
    protocol = str(profile.get("protocol", "") or "").casefold()
    if protocol not in SUPPORTED_PROTOCOLS:
        errors.append("协议类型不受支持")
    env_name = str(profile.get("api_key_env", "") or "").strip()
    if env_name and not _ENV_NAME.fullmatch(env_name):
        errors.append("API Key 环境变量名格式不正确")
    return errors
