"""Tests for the optional You.com research provider (mocked HTTP)."""

import json
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

from models.blog_models import ResearchProvider
from services.blog_writer.research.youcom_provider import YouComResearchProvider as _ProviderAlias
from services.blog_writer.research.youcom_provider import YouComResearchProvider
from services.research import youcom_service
from services.research.core.parameter_optimizer import ParameterOptimizer
from services.research.core.research_context import ProviderPreference, ResearchContext
from services.research.youcom_service import (
    YOUCOM_EXTRACT_URL,
    YOUCOM_MCP_FREE_URL,
    YOUCOM_SEARCH_URL,
    YouComService,
    is_youcom_enabled,
)


SEARCH_PAYLOAD = {
    "results": {
        "web": [
            {
                "url": "https://example.com/a",
                "title": "Example A",
                "description": "Short description A",
                "snippets": ["Snippet one.", "Snippet two."],
                "favicon_url": "https://you.com/favicon?domain=example.com",
            },
            {
                "url": "https://docs.python.org/3/",
                "title": "Python docs",
                "description": "Python documentation",
                "snippets": [],
            },
        ],
        "news": [
            {"url": "https://news.example.org/b", "title": "News B", "description": "News description"},
        ],
    },
    "metadata": {"query": "test"},
}


class FakeResponse:
    def __init__(self, status: int = 200, body: Any = None, text: Optional[str] = None):
        self.status = status
        self._body = body
        self._text = text if text is not None else json.dumps(body)

    async def json(self):
        return self._body

    async def text(self):
        return self._text

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class FakeSession:
    """Records requests and returns queued responses."""

    calls: List[Dict[str, Any]] = []
    responses: List[FakeResponse] = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def get(self, url, **kwargs):
        FakeSession.calls.append({"method": "GET", "url": url, **kwargs})
        return FakeSession.responses.pop(0)

    def post(self, url, **kwargs):
        FakeSession.calls.append({"method": "POST", "url": url, **kwargs})
        return FakeSession.responses.pop(0)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("YDC_API_KEY", "YOUCOM_ENABLED", "YOUCOM_EXTRACT_CONTENT", "EXA_API_KEY", "TAVILY_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    FakeSession.calls = []
    FakeSession.responses = []
    monkeypatch.setattr(youcom_service.aiohttp, "ClientSession", FakeSession)
    yield


def mcp_json(payload: Dict[str, Any], structured: bool = False) -> Dict[str, Any]:
    result: Dict[str, Any] = {"content": [{"type": "text", "text": json.dumps(payload)}], "isError": False}
    if structured:
        result["structuredContent"] = payload
    return {"jsonrpc": "2.0", "id": 1, "result": result}


# ----------------------------------------------------------------------
# Opt-in flag
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "value,expected",
    [(None, False), ("", False), ("false", False), ("0", False), ("true", True), ("TRUE", True), ("1", True), ("yes", True)],
)
def test_opt_in_flag(monkeypatch, value, expected):
    if value is not None:
        monkeypatch.setenv("YOUCOM_ENABLED", value)
    assert is_youcom_enabled() is expected


def test_api_key_alone_does_not_enable(monkeypatch):
    monkeypatch.setenv("YDC_API_KEY", "test-key")
    assert is_youcom_enabled() is False


def test_provider_requires_opt_in():
    with pytest.raises(RuntimeError, match="You.com not enabled"):
        YouComResearchProvider()


# ----------------------------------------------------------------------
# Keyed REST
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_keyed_search_uses_rest_with_api_key(monkeypatch):
    monkeypatch.setenv("YDC_API_KEY", "test-key")
    FakeSession.responses = [FakeResponse(200, SEARCH_PAYLOAD)]

    result = await YouComService().search("python packaging", max_results=5)

    assert result["success"] is True
    assert result["mode"] == "keyed"
    call = FakeSession.calls[0]
    assert call["method"] == "GET"
    assert call["url"] == YOUCOM_SEARCH_URL
    assert call["params"] == {"query": "python packaging", "count": 5}
    assert call["headers"]["X-API-Key"] == "test-key"

    urls = [r["url"] for r in result["results"]]
    assert urls == ["https://example.com/a", "https://docs.python.org/3/", "https://news.example.org/b"]
    first = result["results"][0]
    assert first["content"] == "Snippet one.\nSnippet two."
    assert first["domain"] == "example.com"
    assert result["results"][1]["content"] == "Python documentation"


@pytest.mark.asyncio
async def test_keyed_search_http_error_returns_failure(monkeypatch):
    monkeypatch.setenv("YDC_API_KEY", "test-key")
    FakeSession.responses = [FakeResponse(401, None, text="unauthorized")]

    result = await YouComService().search("anything")

    assert result["success"] is False
    assert "401" in result["error"]


@pytest.mark.asyncio
async def test_keyed_extract(monkeypatch):
    monkeypatch.setenv("YDC_API_KEY", "test-key")
    FakeSession.responses = [
        FakeResponse(200, {"url": "https://example.com/a", "title": "A", "contents": {"full_page": {"markdown": "# A"}}})
    ]

    result = await YouComService().extract("https://example.com/a")

    call = FakeSession.calls[0]
    assert call["url"] == YOUCOM_EXTRACT_URL
    assert call["json"] == {"url": "https://example.com/a"}
    assert call["headers"]["X-API-Key"] == "test-key"
    assert result == {"success": True, "url": "https://example.com/a", "title": "A", "markdown": "# A"}


# ----------------------------------------------------------------------
# Keyless MCP
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_keyless_search_uses_free_mcp():
    FakeSession.responses = [FakeResponse(200, mcp_json(SEARCH_PAYLOAD))]

    result = await YouComService().search("python packaging", max_results=3)

    assert result["success"] is True
    assert result["mode"] == "keyless"
    call = FakeSession.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == YOUCOM_MCP_FREE_URL
    assert call["headers"]["Accept"] == "application/json, text/event-stream"
    assert "X-API-Key" not in call["headers"]
    assert call["json"]["method"] == "tools/call"
    assert call["json"]["params"] == {"name": "you-search", "arguments": {"query": "python packaging", "count": 3}}
    assert len(result["results"]) == 3


@pytest.mark.asyncio
async def test_keyless_search_parses_sse_and_skips_notifications():
    # Pretty-printed JSON spread over several data lines, as SSE allows.
    message = json.dumps(mcp_json(SEARCH_PAYLOAD, structured=True), indent=2)
    data_lines = "".join(f"data: {line}\n" for line in message.splitlines())
    sse = (
        "event: message\n"
        'data: {"jsonrpc": "2.0", "method": "notifications/progress", "params": {}}\n\n'
        "event: message\n"
        f"{data_lines}\n"
    )
    FakeSession.responses = [FakeResponse(200, None, text=sse)]

    result = await YouComService().search("sse")

    assert result["success"] is True
    assert result["results"][0]["title"] == "Example A"


@pytest.mark.asyncio
async def test_keyless_tool_error_returns_failure():
    body = {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "rate limited"}], "isError": True}}
    FakeSession.responses = [FakeResponse(200, body)]

    result = await YouComService().search("x")

    assert result["success"] is False
    assert "rate limited" in result["error"]


@pytest.mark.asyncio
async def test_keyless_jsonrpc_error_returns_failure():
    body = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32601, "message": "Unknown tool"}}
    FakeSession.responses = [FakeResponse(200, body)]

    result = await YouComService().search("x")

    assert result["success"] is False
    assert "Unknown tool" in result["error"]


@pytest.mark.asyncio
async def test_keyless_malformed_body_returns_failure():
    FakeSession.responses = [FakeResponse(200, None, text="not json")]

    result = await YouComService().search("x")

    assert result["success"] is False
    assert "No JSON-RPC response" in result["error"]


@pytest.mark.asyncio
async def test_keyless_extract_unwraps_output():
    payload = {"output": {"url": "https://example.com/a", "title": "A", "contents": {"full_page": {"markdown": "# A"}}}}
    FakeSession.responses = [FakeResponse(200, mcp_json(payload))]

    result = await YouComService().extract("https://example.com/a")

    assert FakeSession.calls[0]["json"]["params"] == {"name": "you-extract", "arguments": {"url": "https://example.com/a"}}
    assert result["success"] is True
    assert result["markdown"] == "# A"


@pytest.mark.asyncio
async def test_domain_filters():
    FakeSession.responses = [FakeResponse(200, mcp_json(SEARCH_PAYLOAD))]
    included = await YouComService().search("x", include_domains=["python.org"])
    assert [r["url"] for r in included["results"]] == ["https://docs.python.org/3/"]

    FakeSession.responses = [FakeResponse(200, mcp_json(SEARCH_PAYLOAD))]
    excluded = await YouComService().search("x", exclude_domains=["example.com"])
    assert [r["url"] for r in excluded["results"]] == ["https://docs.python.org/3/", "https://news.example.org/b"]


# ----------------------------------------------------------------------
# Provider
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_provider_returns_research_shape(monkeypatch):
    monkeypatch.setenv("YOUCOM_ENABLED", "true")
    FakeSession.responses = [FakeResponse(200, mcp_json(SEARCH_PAYLOAD))]
    config = SimpleNamespace(max_sources=10)

    result = await YouComResearchProvider().search("prompt", "python packaging", "software", "developers", config, "u1")

    assert result["provider"] == "youcom"
    assert result["search_queries"] == ["python packaging software developers"]
    assert len(result["sources"]) == 3
    source = result["sources"][0]
    assert source["title"] == "Example A"
    assert source["url"] == "https://example.com/a"
    assert source["excerpt"] == "Snippet one.\nSnippet two."
    assert source["index"] == 0
    assert "Source 1: Snippet one." in result["content"]
    assert FakeSession.calls[0]["json"]["params"]["arguments"]["query"] == "python packaging software developers"


@pytest.mark.asyncio
async def test_provider_extract_content_optional(monkeypatch):
    monkeypatch.setenv("YOUCOM_ENABLED", "true")
    monkeypatch.setenv("YOUCOM_EXTRACT_CONTENT", "true")
    one = {"results": {"web": [SEARCH_PAYLOAD["results"]["web"][0]]}}
    extracted = {"output": {"url": "https://example.com/a", "contents": {"full_page": {"markdown": "# Full page"}}}}
    FakeSession.responses = [FakeResponse(200, mcp_json(one)), FakeResponse(200, mcp_json(extracted))]

    result = await YouComResearchProvider().search("p", "topic", "General", "General", SimpleNamespace(max_sources=5), "u")

    assert result["sources"][0]["raw_content"] == "# Full page"
    assert "Source 1: # Full page" in result["content"]
    assert FakeSession.calls[0]["json"]["params"]["arguments"]["query"] == "topic"


@pytest.mark.asyncio
async def test_provider_raises_on_search_failure(monkeypatch):
    monkeypatch.setenv("YOUCOM_ENABLED", "true")
    FakeSession.responses = [FakeResponse(500, None, text="boom")]

    with pytest.raises(RuntimeError, match="You.com search failed"):
        await YouComResearchProvider().search("p", "topic", "", "", SimpleNamespace(max_sources=5), "u")


# ----------------------------------------------------------------------
# Dispatcher (ParameterOptimizer)
# ----------------------------------------------------------------------


def test_optimizer_selects_youcom_only_when_requested_and_enabled(monkeypatch):
    monkeypatch.setenv("YOUCOM_ENABLED", "true")
    provider, config = ParameterOptimizer().optimize(ResearchContext(query="q", provider_preference=ProviderPreference.YOUCOM))
    assert provider == ResearchProvider.YOUCOM
    assert config.provider == ResearchProvider.YOUCOM


def test_optimizer_falls_back_when_youcom_not_enabled():
    provider, _ = ParameterOptimizer().optimize(ResearchContext(query="q", provider_preference=ProviderPreference.YOUCOM))
    assert provider != ResearchProvider.YOUCOM


def test_optimizer_auto_never_picks_youcom(monkeypatch):
    monkeypatch.setenv("YOUCOM_ENABLED", "true")
    provider, _ = ParameterOptimizer().optimize(ResearchContext(query="q"))
    assert provider in (ResearchProvider.EXA, ResearchProvider.TAVILY, ResearchProvider.GOOGLE)

    monkeypatch.setenv("EXA_API_KEY", "x")
    provider, _ = ParameterOptimizer().optimize(ResearchContext(query="q"))
    assert provider == ResearchProvider.EXA


def test_provider_module_exports():
    assert _ProviderAlias is YouComResearchProvider
