"""
You.com API Service for ALwrity

Optional web search and content extraction using You.com.

Two modes, picked from the environment:
- Keyed: when YDC_API_KEY is set, calls the You.com Search and Extract APIs
  (https://ydc-index.io/v1/search and https://ydc-index.io/v1/extract) with an
  X-API-Key header.
- Keyless: when no key is set, calls the free You.com MCP endpoint
  (https://api.you.com/mcp/free) with a stateless JSON-RPC tools/call for
  you-search and you-extract.

The provider is opt-in. It is only offered to the research engine when
YOUCOM_ENABLED is truthy (see is_youcom_enabled).

Dependencies:
- aiohttp (already used by the Tavily and Exa services)
"""

import json
import os
from datetime import datetime
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import aiohttp
from loguru import logger


YOUCOM_SEARCH_URL = "https://ydc-index.io/v1/search"
YOUCOM_EXTRACT_URL = "https://ydc-index.io/v1/extract"
YOUCOM_MCP_FREE_URL = "https://api.you.com/mcp/free"
MCP_REQUEST_ID = 1
REQUEST_TIMEOUT_SECONDS = 60

_TRUTHY = {"1", "true", "yes", "on"}


def is_youcom_enabled() -> bool:
    """Return True when the operator opted in with YOUCOM_ENABLED."""
    return os.getenv("YOUCOM_ENABLED", "").strip().lower() in _TRUTHY


class YouComService:
    """Web search and content extraction using You.com."""

    def __init__(self) -> None:
        """Read configuration from the environment."""
        self.api_key: Optional[str] = None
        self.enabled = False
        self._try_initialize()

    def _try_initialize(self) -> None:
        """Refresh the API key and opt-in flag from the current environment."""
        self.api_key = os.getenv("YDC_API_KEY") or None
        self.enabled = is_youcom_enabled()

    @property
    def mode(self) -> str:
        """Return "keyed" when YDC_API_KEY is set, otherwise "keyless"."""
        return "keyed" if self.api_key else "keyless"

    async def search(
        self,
        query: str,
        max_results: int = 10,
        include_domains: Optional[List[str]] = None,
        exclude_domains: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Search the web with You.com.

        Args:
            query: Search query.
            max_results: Maximum number of results to return.
            include_domains: Optional domain allowlist, applied to the results.
            exclude_domains: Optional domain blocklist, applied to the results.

        Returns:
            Dict with "success" and a "results" list in the same shape the
            Tavily service returns (url, domain, title, content, score,
            published_date, favicon).
        """
        self._try_initialize()
        count = max(1, min(int(max_results or 10), 100))
        try:
            if self.api_key:
                payload = await self._keyed_search(query, count)
            else:
                payload = await self._mcp_call("you-search", {"query": query, "count": count})

            results = self._process_search_results(payload, include_domains, exclude_domains)
            logger.info(f"You.com search ({self.mode}) completed: {len(results)} results")
            return {
                "success": True,
                "query": query,
                "results": results,
                "total_results": len(results),
                "mode": self.mode,
                "timestamp": datetime.utcnow().isoformat(),
            }
        except Exception as e:
            logger.error(f"Error in You.com search: {e}")
            return {"success": False, "error": str(e), "results": []}

    async def extract(self, url: str) -> Dict[str, Any]:
        """
        Extract the contents of a single URL as markdown.

        Returns:
            Dict with "success", "url", "title" and "markdown".
        """
        self._try_initialize()
        try:
            if self.api_key:
                payload = await self._keyed_extract(url)
            else:
                payload = await self._mcp_call("you-extract", {"url": url})
                # The keyless tool wraps the extract response in "output".
                if isinstance(payload.get("output"), dict):
                    payload = payload["output"]

            contents = payload.get("contents") or {}
            full_page = contents.get("full_page") or {}
            markdown = full_page.get("markdown") or contents.get("markdown") or ""
            return {
                "success": bool(markdown),
                "url": payload.get("url", url),
                "title": payload.get("title", ""),
                "markdown": markdown,
            }
        except Exception as e:
            logger.warning(f"You.com extract failed for {url}: {e}")
            return {"success": False, "url": url, "error": str(e), "markdown": ""}

    # ------------------------------------------------------------------
    # HTTP
    # ------------------------------------------------------------------

    async def _keyed_search(self, query: str, count: int) -> Dict[str, Any]:
        """GET the keyed Search API."""
        headers = {"X-API-Key": self.api_key or "", "Accept": "application/json"}
        async with aiohttp.ClientSession() as session:
            async with session.get(
                YOUCOM_SEARCH_URL,
                params={"query": query, "count": count},
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS),
            ) as response:
                if response.status != 200:
                    raise RuntimeError(f"You.com Search API error: {response.status} - {await response.text()}")
                return await response.json()

    async def _keyed_extract(self, url: str) -> Dict[str, Any]:
        """POST the keyed Extract API."""
        headers = {"X-API-Key": self.api_key or "", "Content-Type": "application/json"}
        async with aiohttp.ClientSession() as session:
            async with session.post(
                YOUCOM_EXTRACT_URL,
                json={"url": url},
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS),
            ) as response:
                if response.status != 200:
                    raise RuntimeError(f"You.com Extract API error: {response.status} - {await response.text()}")
                return await response.json()

    async def _mcp_call(self, tool: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Send a stateless JSON-RPC tools/call to the keyless MCP endpoint."""
        body = {
            "jsonrpc": "2.0",
            "id": MCP_REQUEST_ID,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        }
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        async with aiohttp.ClientSession() as session:
            async with session.post(
                YOUCOM_MCP_FREE_URL,
                json=body,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS),
            ) as response:
                text = await response.text()
                if response.status != 200:
                    raise RuntimeError(f"You.com MCP error: {response.status} - {text[:200]}")

        message = self._parse_mcp_message(text)
        if "error" in message:
            error = message["error"]
            detail = error.get("message", error) if isinstance(error, dict) else error
            raise RuntimeError(f"You.com MCP error: {detail}")

        result = message.get("result") or {}
        content = result.get("content") or []
        if result.get("isError"):
            detail = content[0].get("text", "") if content else "unknown tool error"
            raise RuntimeError(f"You.com MCP tool error: {detail[:200]}")
        if isinstance(result.get("structuredContent"), dict):
            return result["structuredContent"]
        if content and isinstance(content[0].get("text"), str):
            return json.loads(content[0]["text"])
        raise RuntimeError("You.com MCP reply had no content")

    @staticmethod
    def _parse_mcp_message(body: str) -> Dict[str, Any]:
        """Pick the JSON-RPC response out of a JSON or SSE body."""
        stripped = body.strip()
        if stripped.startswith("{"):
            candidates = [stripped]
        else:
            # An SSE event can spread its payload over several "data:" lines.
            candidates, data_lines = [], []
            for line in body.splitlines() + [""]:
                if line.startswith("data:"):
                    data_lines.append(line[5:].lstrip())
                elif not line.strip() and data_lines:
                    candidates.append("\n".join(data_lines))
                    data_lines = []

        for candidate in candidates:
            try:
                message = json.loads(candidate)
            except ValueError:
                continue
            # Server notifications carry no id and can arrive before the response.
            if isinstance(message, dict) and message.get("id") == MCP_REQUEST_ID and (
                "result" in message or "error" in message
            ):
                return message
        raise RuntimeError("No JSON-RPC response found in You.com MCP reply")

    # ------------------------------------------------------------------
    # Result mapping
    # ------------------------------------------------------------------

    @staticmethod
    def _process_search_results(
        payload: Dict[str, Any],
        include_domains: Optional[List[str]] = None,
        exclude_domains: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Map You.com web and news hits to the Tavily-style result shape."""
        sections = payload.get("results") or {}
        raw = list(sections.get("web") or []) + list(sections.get("news") or [])
        include = [d.lower() for d in include_domains or [] if d]
        exclude = [d.lower() for d in exclude_domains or [] if d]

        results: List[Dict[str, Any]] = []
        seen = set()
        for item in raw:
            url = item.get("url", "")
            if not url or url in seen:
                continue
            domain = urlparse(url).netloc.lower()
            if include and not any(domain == d or domain.endswith("." + d) for d in include):
                continue
            if exclude and any(domain == d or domain.endswith("." + d) for d in exclude):
                continue
            seen.add(url)

            snippets = item.get("snippets") or []
            content = "\n".join(s for s in snippets if s) or item.get("description", "") or ""
            results.append({
                "url": url,
                "domain": domain,
                "title": item.get("title", ""),
                "content": content,
                "description": item.get("description", ""),
                "raw_content": None,
                "score": item.get("score"),
                "relevance_score": item.get("score", 0.5) if item.get("score") is not None else 0.5,
                "favicon": item.get("favicon_url"),
                "published_date": item.get("page_age"),
            })
        return results
