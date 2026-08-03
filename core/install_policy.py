"""Policy helpers for safe, one-click installs.

Quick install is deliberately opt-in: only HTTPS sources whose hostname is
explicitly configured by the user may skip the final confirmation dialog.
"""

from __future__ import annotations

from urllib.parse import urlparse


def normalize_trusted_sources(values) -> list[str]:
    """Return normalized host/prefix entries from settings."""
    if isinstance(values, str):
        values = values.replace(",", "\n").splitlines()
    result = []
    for value in values or []:
        item = str(value or "").strip().lower()
        if not item:
            continue
        if "://" in item:
            parsed = urlparse(item)
            item = parsed.netloc or parsed.path
        item = item.split("/", 1)[0].split(":", 1)[0].strip(".")
        if item and item not in result:
            result.append(item)
    return result


def is_trusted_source(source, trusted_sources) -> bool:
    """Match an HTTPS URL against explicitly trusted host names.

    A host entry matches itself and its subdomains (``github.com`` matches
    ``api.github.com``), but never an unrelated suffix such as
    ``github.com.evil.test``.
    """
    url = getattr(source, "url", "") or ""
    parsed = urlparse(url)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.lower().strip(".")
    return any(host == item or host.endswith("." + item)
               for item in normalize_trusted_sources(trusted_sources))


def trusted_source_reason(source, trusted_sources) -> str:
    if is_trusted_source(source, trusted_sources):
        return "来源域名在可信来源列表中"
    return "来源未列入可信来源；将保留人工确认"
