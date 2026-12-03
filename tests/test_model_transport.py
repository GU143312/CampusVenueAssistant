"""Campus Venue Assistant — Gu LanTian, Sun HaoJun, Liu Chang."""
from app import model_transport as transport


def test_no_proxy_only_environment_falls_back_to_windows(monkeypatch):
    monkeypatch.setattr(transport.sys, "platform", "win32")
    monkeypatch.setattr(transport, "getproxies", lambda: {"no": "localhost"})
    monkeypatch.setattr(transport.urllib.request, "getproxies_registry", lambda: {"https": "http://127.0.0.1:1234"}, raising=False)
    monkeypatch.setattr(transport, "proxy_bypass", lambda host: False)
    monkeypatch.setattr(transport.httpx, "AsyncClient", lambda **kw: kw)
    monkeypatch.setattr(transport, "AsyncOpenAI", lambda **kw: kw)
    result = transport.model_client("fake-test-key")
    assert result["http_client"]["proxy"] == "http://127.0.0.1:1234"
    assert result["max_retries"] == 0


def test_explicit_proxy_and_bypass_take_precedence(monkeypatch):
    monkeypatch.setattr(transport, "getproxies", lambda: {"https": "http://explicit:1234"})
    monkeypatch.setattr(transport.urllib.request, "getproxies_registry", lambda: (_ for _ in ()).throw(AssertionError()), raising=False)
    monkeypatch.setattr(transport, "proxy_bypass", lambda host: False)
    monkeypatch.setattr(transport.httpx, "AsyncClient", lambda **kw: kw)
    monkeypatch.setattr(transport, "AsyncOpenAI", lambda **kw: kw)
    assert transport.model_client("fake-test-key")["http_client"]["proxy"] == "http://explicit:1234"
    monkeypatch.setattr(transport, "proxy_bypass", lambda host: True)
    assert transport.model_client("fake-test-key")["http_client"] is None


def test_deepseek_endpoint_cannot_be_overridden_by_openai_environment(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://untrusted.invalid/v1")
    monkeypatch.setattr(transport, "getproxies", lambda: {"https": "http://explicit:1234"})
    monkeypatch.setattr(transport, "proxy_bypass", lambda host: True)
    monkeypatch.setattr(transport, "AsyncOpenAI", lambda **kw: kw)
    client = transport.model_client("fake-test-key", base_url="https://api.deepseek.com")
    assert client["base_url"] == "https://api.deepseek.com"
