"""
Researcher — deep-researches each selected topic via web search + LLM extraction.

Pipeline per topic:
  1. Web search via Tavily API (https://api.tavily.com/search)
  2. Content extraction (newspaper3k + BeautifulSoup)
  3. LLM fact extraction (chunked, via OpenAI-compatible API)
  4. Summary generation
  5. Source attribution

All topics are researched concurrently with a semaphore (max 3 at a time).
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any
from urllib.parse import urlparse

import aiohttp
from bs4 import BeautifulSoup
from loguru import logger
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from autoblog.config import settings
from autoblog.models.schemas import ResearchData, SelectedTopic, SourceAttribution


# ──────────────────────────────────────────────
# LLM client helper (OpenAI-compatible: DeepSeek / OpenRouter)
# ──────────────────────────────────────────────

async def _llm_call(prompt: str, system: str = "You are a research assistant.") -> str:
    """
    Call the configured LLM provider using the OpenAI Python SDK.
    Works with any OpenAI-compatible API (DeepSeek, OpenRouter, etc.)
    by setting base_url and api_key.
    """
    await asyncio.sleep(settings.LLM_DELAY_SECONDS)  # rate-limit courtesy

    def _call() -> str:
        import openai

        client = openai.OpenAI(
            api_key=settings.LLM_API_KEY,
            base_url=settings.LLM_BASE_URL,
        )
        resp = client.chat.completions.create(
            model=settings.LLM_MODEL,
            max_tokens=4096,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
        )
        return resp.choices[0].message.content or ""

    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _call)


# ──────────────────────────────────────────────
# Step 1 — Web Search via Tavily API
# ──────────────────────────────────────────────

@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    retry=retry_if_exception_type(Exception),
    reraise=True,
)
async def _web_search(query: str, num_results: int = 10) -> list[dict[str, str]]:
    """
    Search the web using the Tavily API.
    Returns a list of dicts with 'url', 'title', and 'content' (snippet).
    """
    if not settings.TAVILY_API_KEY:
        logger.warning("TAVILY_API_KEY not set — skipping web search")
        return []

    payload = {
        "api_key": settings.TAVILY_API_KEY,
        "query": query,
        "search_depth": "advanced",
        "max_results": num_results,
        "include_answer": False,
        "include_raw_content": False,
    }

    async with aiohttp.ClientSession() as session:
        async with session.post(
            "https://api.tavily.com/search",
            json=payload,
            timeout=aiohttp.ClientTimeout(total=30),
        ) as resp:
            resp.raise_for_status()
            data = await resp.json()

    results: list[dict[str, str]] = []
    for item in data.get("results", []):
        results.append({
            "url": item.get("url", ""),
            "title": item.get("title", ""),
            "content": item.get("content", ""),
        })

    logger.debug("Tavily search returned {} results for: {!r}", len(results), query[:60])
    return results


# ──────────────────────────────────────────────
# Step 2 — Content Extraction
# ──────────────────────────────────────────────

async def _extract_article(url: str) -> tuple[str, str]:
    """
    Download and extract main body text from a URL.
    Returns (title, body_text).
    Uses newspaper3k with BeautifulSoup fallback.
    """
    loop = asyncio.get_running_loop()

    def _newspaper(url: str) -> tuple[str, str]:
        from newspaper import Article  # type: ignore[import-untyped]

        art = Article(url)
        art.download()
        art.parse()
        return art.title or "", art.text or ""

    try:
        title, text = await loop.run_in_executor(None, _newspaper, url)
        if len(text) > 200:
            return title, text
    except Exception:
        pass

    # Fallback: raw HTML + BS4
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                url,
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                html = await resp.text()
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header"]):
            tag.decompose()
        title = soup.title.string if soup.title else ""
        body = soup.get_text(separator="\n", strip=True)
        return title or "", body
    except Exception as exc:
        logger.debug("Extraction failed for {}: {}", url, exc)
        return "", ""


async def _extract_multiple(urls: list[str], max_urls: int = 5) -> list[dict[str, str]]:
    """Extract articles from the top N URLs concurrently."""
    sem = asyncio.Semaphore(5)
    extracted: list[dict[str, str]] = []

    async def _safe_extract(url: str) -> dict[str, str] | None:
        async with sem:
            title, text = await _extract_article(url)
            if len(text) < 100:
                return None
            # Skip paywall / login signals
            paywall_keywords = ["subscribe to read", "sign in to continue", "paywall"]
            if any(pw in text.lower()[:500] for pw in paywall_keywords):
                logger.debug("Paywall detected, skipping {}", url)
                return None
            return {"url": url, "title": title, "text": text}

    results = await asyncio.gather(
        *[_safe_extract(u) for u in urls[:max_urls]],
        return_exceptions=True,
    )
    for r in results:
        if isinstance(r, dict):
            extracted.append(r)
    return extracted


# ──────────────────────────────────────────────
# Step 3 — Fact Extraction (LLM)
# ──────────────────────────────────────────────

def _chunk_text(text: str, max_tokens: int = 500) -> list[str]:
    """Split text into roughly equal chunks of ~max_tokens words."""
    words = text.split()
    chunks: list[str] = []
    for i in range(0, len(words), max_tokens):
        chunks.append(" ".join(words[i:i + max_tokens]))
    return chunks


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    retry=retry_if_exception_type(Exception),
    reraise=True,
)
async def _extract_facts(text_chunks: list[str]) -> list[str]:
    """Send text chunks to LLM and aggregate key facts."""
    all_facts: list[str] = []

    for chunk in text_chunks[:6]:  # limit to 6 chunks to control cost
        prompt = (
            "Extract the 10 most important, factual, and specific data points from "
            "this text. Include numbers, statistics, quotes, and expert opinions. "
            "Return ONLY a JSON array of strings, nothing else.\n\n"
            f"TEXT:\n{chunk}"
        )
        try:
            response = await _llm_call(prompt, system="You are a fact-extraction engine. Return valid JSON only.")
            # Parse JSON array from response
            match = re.search(r'\[.*\]', response, re.DOTALL)
            if match:
                facts = json.loads(match.group())
                if isinstance(facts, list):
                    all_facts.extend([str(f) for f in facts])
        except Exception as exc:
            logger.warning("Fact extraction chunk failed: {}", exc)

    # Deduplicate
    seen: set[str] = set()
    unique: list[str] = []
    for f in all_facts:
        if f.lower() not in seen:
            seen.add(f.lower())
            unique.append(f)

    return unique


# ──────────────────────────────────────────────
# Step 4 — Summary Generation
# ──────────────────────────────────────────────

async def _generate_summary(topic_title: str, facts: list[str]) -> str:
    """Generate a concise 200-word research summary via LLM."""
    facts_text = "\n".join(f"- {f}" for f in facts[:15])
    prompt = (
        f"Write a concise 200-word research summary about: {topic_title}\n\n"
        f"Key facts:\n{facts_text}\n\n"
        "Include: what it is, why it matters, key data points, and current status. "
        "Write in a factual, journalistic tone."
    )
    return await _llm_call(prompt)


# ──────────────────────────────────────────────
# Single-topic research
# ──────────────────────────────────────────────

async def research_topic(topic: SelectedTopic) -> ResearchData:
    """Run the full research pipeline for a single topic."""
    logger.info("Researching: {!r}", topic.title)

    # Step 1 — Tavily Search
    query = f"{topic.title} in-depth explanation latest 2024 2025"
    search_results = await _web_search(query)
    urls = [r["url"] for r in search_results if r.get("url")]
    logger.debug("Found {} URLs for {!r}", len(urls), topic.title)

    # Use Tavily snippets as additional context
    tavily_context = "\n".join(
        r.get("content", "") for r in search_results if r.get("content")
    )

    # Step 2 — Extract full content from top URLs
    articles = await _extract_multiple(urls)
    logger.debug("Extracted {} articles for {!r}", len(articles), topic.title)

    # Step 3 — Fact extraction (combine Tavily snippets + extracted articles)
    all_text = tavily_context + " " + " ".join(a["text"] for a in articles)
    chunks = _chunk_text(all_text)
    facts = await _extract_facts(chunks)
    logger.debug("Extracted {} facts for {!r}", len(facts), topic.title)

    # Step 4 — Summary
    summary = await _generate_summary(topic.title, facts)

    # Step 5 — Source attribution
    sources: list[SourceAttribution] = []
    # From extracted articles
    for a in articles:
        sources.append(
            SourceAttribution(
                url=a["url"],
                title=a["title"],
                domain=urlparse(a["url"]).netloc,
            )
        )
    # From Tavily results that weren't extracted
    extracted_urls = {a["url"] for a in articles}
    for r in search_results:
        if r["url"] and r["url"] not in extracted_urls:
            sources.append(
                SourceAttribution(
                    url=r["url"],
                    title=r.get("title", ""),
                    domain=urlparse(r["url"]).netloc,
                )
            )

    return ResearchData(
        topic_title=topic.title,
        facts=facts,
        summary=summary,
        sources=sources,
        raw_text_snippets=chunks[:3],
    )


# ──────────────────────────────────────────────
# Public API — concurrent multi-topic research
# ──────────────────────────────────────────────

async def research_all(topics: list[SelectedTopic]) -> list[ResearchData]:
    """
    Research all topics concurrently, limited to 3 at a time via semaphore.
    Topics that fail are returned with empty data (not skipped).
    """
    sem = asyncio.Semaphore(3)

    async def _safe_research(topic: SelectedTopic) -> ResearchData:
        async with sem:
            try:
                return await research_topic(topic)
            except Exception as exc:
                logger.error("Research failed for {!r}: {}", topic.title, exc)
                return ResearchData(
                    topic_title=topic.title,
                    facts=[],
                    summary=f"Research failed: {exc}",
                    sources=[],
                )

    results = await asyncio.gather(*[_safe_research(t) for t in topics])
    logger.info("Research complete for {} topics", len(results))
    return list(results)
