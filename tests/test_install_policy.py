from types import SimpleNamespace

from core.install_policy import is_trusted_source, normalize_trusted_sources


def source(url):
    return SimpleNamespace(url=url)


def test_normalize_hosts_and_urls():
    assert normalize_trusted_sources(" github.com, https://GitLab.com/downloads ") == [
        "github.com", "gitlab.com"
    ]


def test_trusted_host_and_subdomain():
    assert is_trusted_source(source("https://github.com/a/b.zip"), ["github.com"])
    assert is_trusted_source(source("https://api.github.com/a"), ["github.com"])
    assert not is_trusted_source(source("https://github.com.evil.test/a"), ["github.com"])


def test_only_https_is_trusted():
    assert not is_trusted_source(source("http://github.com/a.zip"), ["github.com"])
    assert not is_trusted_source(source(""), ["github.com"])
