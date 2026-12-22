"""
You.com Research Provider

Optional research provider using You.com search. Opt-in via YOUCOM_ENABLED.
Uses the keyed You.com APIs when YDC_API_KEY is set, otherwise the keyless
You.com MCP endpoint.
"""

import os
from typing import Any, Dict, List
from urllib.parse import urlparse

from loguru import logger
from services.research.youcom_service import YouComService, is_youcom_enabled
from .base_provider import ResearchProvider as BaseProvider


class YouComResearchProvider(BaseProvider):
    """You.com search provider."""

    def __init__(self) -> None:
        if not is_youcom_enabled():
            raise RuntimeError("You.com not enabled (set YOUCOM_ENABLED=true)")
        self.youcom_service = YouComService()
        self.extract_content = os.getenv("YOUCOM_EXTRACT_CONTENT", "").strip().lower() in {"1", "true", "yes", "on"}
        logger.info(f"You.com Research Provider initialized ({self.youcom_service.mode})")

    async def search(
        self,
        prompt: str,
        topic: str,
        industry: str,
        target_audience: str,
        config: Any,
        user_id: str,
    ) -> Dict[str, Any]:
        """Execute You.com search and return standardized results."""
        query = " ".join(part for part in [topic, industry, target_audience] if part and part != "General")
        query = query or topic
        max_sources = min(getattr(config, "max_sources", 10) or 10, 20)

        logger.info(f"[You.com Research] Executing search: {query}")
        result = await self.youcom_service.search(
            query=query,
            max_results=max_sources,
        )
        if not result.get("success"):
            raise RuntimeError(f"You.com search failed: {result.get('error', 'Unknown error')}")

        raw_results = result.get("results", [])[:max_sources]
        if self.extract_content:
            await self._add_extracted_content(raw_results)

        sources = self._transform_sources(raw_results)
        content = self._aggregate_content(raw_results)
        logger.info(f"[You.com Research] Search completed: {len(sources)} sources")

        return {
            "sources": sources,
            "content": content,
            "search_type": "web",
            "provider": "youcom",
            "search_queries": [query],
            "cost": {"total": 0.0},
        }

    def get_provider_enum(self) -> None:
        """You.com is not part of subscription usage tracking."""
        return None

    def estimate_tokens(self) -> int:
        """You.com search is billed per request, not per token."""
        return 0

    async def _add_extracted_content(self, results: List[Dict[str, Any]]) -> None:
        """Fill raw_content with extracted markdown for each result."""
        for result in results:
            extracted = await self.youcom_service.extract(result.get("url", ""))
            if extracted.get("success"):
                result["raw_content"] = extracted.get("markdown")

    def _transform_sources(self, results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Transform You.com results to the ResearchSource dict format."""
        sources = []
        for idx, result in enumerate(results):
            content = result.get("content", "") or ""
            sources.append({
                "title": result.get("title", ""),
                "url": result.get("url", ""),
                "excerpt": content[:500],
                "credibility_score": result.get("relevance_score", 0.5),
                "published_at": result.get("published_date"),
                "index": idx,
                "source_type": self._determine_source_type(result.get("url", "")),
                "content": content,
                "raw_content": result.get("raw_content"),
            })
        return sources

    @staticmethod
    def _determine_source_type(url: str) -> str:
        """Determine source type from URL, matching the Tavily provider."""
        if not url:
            return "web"
        url_lower = url.lower()
        domain = urlparse(url_lower).netloc
        if "arxiv.org" in url_lower or "research" in url_lower or ".edu" in domain:
            return "academic"
        if any(news in domain for news in ["cnn.com", "bbc.com", "reuters.com", "theguardian.com", "nytimes.com"]):
            return "news"
        if "linkedin.com" in domain:
            return "expert"
        if ".gov" in domain:
            return "government"
        return "web"

    @staticmethod
    def _aggregate_content(results: List[Dict[str, Any]]) -> str:
        """Aggregate result content for LLM analysis."""
        parts = []
        for idx, result in enumerate(results):
            content = result.get("raw_content") or result.get("content", "")
            if content:
                parts.append(f"Source {idx + 1}: {content}")
        return "\n\n".join(parts)
