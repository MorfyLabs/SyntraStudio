from syntra_studio import updater


def test_parse_version():
    assert updater.parse_version("v1.2.3") == (1, 2, 3)
    assert updater.parse_version("1.2.0") == (1, 2)
    assert updater.parse_version("0.1.0-dev5") == (0, 1)
    assert updater.parse_version("lixo") == (0,)


def test_is_newer():
    assert updater.is_newer("v0.2.0", "0.1.0")
    assert updater.is_newer("1.10.0", "1.9.9")
    assert not updater.is_newer("v0.1.0", "0.1.0")
    assert not updater.is_newer("1.0", "1.0.0")
    assert not updater.is_newer("0.0.9", "0.1.0")


def test_parse_release_picks_installer_asset():
    data = {
        "tag_name": "v1.4.0",
        "body": "novidades",
        "html_url": "https://example/rel",
        "assets": [
            {"name": "source.zip", "browser_download_url": "u0", "size": 1},
            {"name": "SyntraStudio-Setup-1.4.0.exe", "browser_download_url": "u1", "size": 1234},
        ],
    }
    r = updater.parse_release(data)
    assert (r.version, r.asset_name, r.asset_url, r.asset_size) == ("1.4.0", "SyntraStudio-Setup-1.4.0.exe", "u1", 1234)


def test_release_without_installer():
    r = updater.parse_release({"tag_name": "v2.0.0", "assets": []})
    assert r.asset_url is None


def _http_error(url, code, headers=None):
    import email.message
    import urllib.error

    msg = email.message.Message()
    for k, v in (headers or {}).items():
        msg[k] = v
    return urllib.error.HTTPError(url, code, "x", msg, None)


def test_rate_limited_api_falls_back_to_the_release_redirect(monkeypatch):
    """403 "rate limit exceeded" da API não vira erro: a versão vem do redirecionamento de /releases/latest."""
    import urllib.request

    def fake_urlopen(req, timeout=0):
        raise _http_error(req.full_url, 403)

    class FakeOpener:
        def open(self, req, timeout=0):
            assert req.full_url == updater.RELEASES_PAGE
            raise _http_error(req.full_url, 302, {"Location": "https://github.com/MorfyLabs/SyntraStudio/releases/tag/v9.9.9"})

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(urllib.request, "build_opener", lambda *a: FakeOpener())
    rel = updater.fetch_latest()
    assert rel.version == "9.9.9" and rel.asset_name == "SyntraStudio-Setup-9.9.9.exe"
    assert rel.asset_url == "https://github.com/MorfyLabs/SyntraStudio/releases/download/v9.9.9/SyntraStudio-Setup-9.9.9.exe"
    assert updater.check_for_update() is not None                      # 9.9.9 é mais nova que a instalada


def test_other_api_errors_still_raise_and_404_means_no_release(monkeypatch):
    import urllib.error
    import urllib.request

    def boom(code):
        def fake(req, timeout=0):
            raise _http_error(req.full_url, code)
        return fake

    monkeypatch.setattr(urllib.request, "urlopen", boom(404))
    assert updater.fetch_latest() is None
    monkeypatch.setattr(urllib.request, "urlopen", boom(500))
    import pytest
    with pytest.raises(urllib.error.HTTPError):
        updater.fetch_latest()
