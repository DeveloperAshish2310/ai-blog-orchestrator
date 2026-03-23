"""
Topic Harvester — fetches trending topics from multiple sources concurrently.

Sources:
  1. Reddit (PRAW)
  2. Google Trends (pytrends)
  3. Google News (feedparser)
  4. Hacker News (Firebase API)
  5. Dev.to (optional)

Each source has its own async function with retry logic (tenacity).
If any single source fails, it is logged and the pipeline continues.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import aiohttp
import feedparser
from loguru import logger
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from autoblog.config import settings
from autoblog.models.schemas import RawTopic, TopicSource


# ──────────────────────────────────────────────
# Shared aiohttp session helper
# ──────────────────────────────────────────────

async def _get_json(url: str, session: aiohttp.ClientSession, **kwargs) -> Any:
    """GET a URL and return parsed JSON."""
    async with session.get(url, timeout=aiohttp.ClientTimeout(total=30), **kwargs) as resp:
        resp.raise_for_status()
        return await resp.json()


async def _get_text(url: str, session: aiohttp.ClientSession) -> str:
    """GET a URL and return raw text (for RSS feeds)."""
    async with session.get(url, timeout=aiohttp.ClientTimeout(total=30)) as resp:
        resp.raise_for_status()
        return await resp.text()


# ──────────────────────────────────────────────
# SOURCE 1 — Reddit
# ──────────────────────────────────────────────

@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    retry=retry_if_exception_type(Exception),
    reraise=True,
)
async def fetch_reddit() -> list[RawTopic]:
    """
    Fetch hot/trending posts from configured subreddits via Reddit JSON API.
    Uses the public .json endpoint to avoid PRAW sync issues in async context.
    """
    topics: list[RawTopic] = []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=48)
    headers = {"User-Agent": settings.REDDIT_USER_AGENT}

    async with aiohttp.ClientSession(headers=headers) as session:
        for sub in settings.subreddit_list:
            url = f"https://www.reddit.com/r/{sub}/hot.json?limit=25"
            try:
                data = await _get_json(url, session)
                for child in data.get("data", {}).get("children", []):
                    post = child.get("data", {})
                    created = datetime.fromtimestamp(post.get("created_utc", 0), tz=timezone.utc)
                    score = post.get("score", 0)
                    if score < 500 or created < cutoff:
                        continue
                    topics.append(
                        RawTopic(
                            title=post.get("title", ""),
                            source=TopicSource.REDDIT,
                            url=f"https://reddit.com{post.get('permalink', '')}",
                            score=float(score),
                            num_comments=post.get("num_comments", 0),
                            published_at=created,
                            extra={"subreddit": sub},
                        )
                    )
            except Exception as exc:
                logger.warning("Reddit r/{} failed: {}", sub, exc)

    logger.info("Reddit: harvested {} topics", len(topics))
    return topics


# ──────────────────────────────────────────────
# SOURCE 2 — Google Trends (RSS — reliable, no library needed)
# ──────────────────────────────────────────────

async def fetch_google_trends() -> list[RawTopic]:
    """
    Fetch daily trending searches from Google Trends via public RSS feed.
    Uses the official RSS endpoint which is far more reliable than pytrends.
    """
    topics: list[RawTopic] = []

    # Google Trends daily RSS feeds for different regions
    feeds = [
        ("IN", "https://trends.google.com/trending/rss?geo=IN"),
        ("US", "https://trends.google.com/trending/rss?geo=US"),
    ]

    async with aiohttp.ClientSession() as session:
        for geo, feed_url in feeds:
            try:
                xml_text = await _get_text(feed_url, session)
                feed = feedparser.parse(xml_text)
                for entry in feed.entries:
                    title = entry.get("title", "").strip()
                    if not title or len(title) < 3:
                        continue

                    # Approximate traffic from the ht:approx_traffic field if available
                    traffic = entry.get("ht_approx_traffic", "0")
                    try:
                        score = float(traffic.replace(",", "").replace("+", ""))
                    except (ValueError, AttributeError):
                        score = 50.0

                    topics.append(
                        RawTopic(
                            title=title,
                            source=TopicSource.GOOGLE_TRENDS,
                            url=entry.get("link", ""),
                            score=score,
                            published_at=datetime.now(timezone.utc),
                            extra={"region": geo},
                        )
                    )
            except Exception as exc:
                logger.debug("Google Trends RSS ({}) unavailable: {}", geo, exc)

    logger.info("Google Trends: harvested {} topics", len(topics))
    return topics


# ──────────────────────────────────────────────
# SOURCE 3 — Google News (RSS)
# ──────────────────────────────────────────────

@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    retry=retry_if_exception_type(Exception),
    reraise=True,
)
async def fetch_google_news() -> list[RawTopic]:
    """Parse Google News RSS feeds and return articles from the last 24 hours."""
    feeds = [
        "https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN:en",
        "https://news.google.com/rss",
    ]
    topics: list[RawTopic] = []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)

    async with aiohttp.ClientSession() as session:
        for feed_url in feeds:
            try:
                xml_text = await _get_text(feed_url, session)
                feed = feedparser.parse(xml_text)
                for entry in feed.entries:
                    pub = entry.get("published_parsed")
                    if pub:
                        pub_dt = datetime(*pub[:6], tzinfo=timezone.utc)
                    else:
                        pub_dt = datetime.now(timezone.utc)

                    if pub_dt < cutoff:
                        continue

                    topics.append(
                        RawTopic(
                            title=entry.get("title", ""),
                            source=TopicSource.GOOGLE_NEWS,
                            url=entry.get("link", ""),
                            score=30.0,  # no engagement metric available
                            published_at=pub_dt,
                            extra={"source_name": entry.get("source", {}).get("title", "")},
                        )
                    )
            except Exception as exc:
                logger.warning("Google News feed {} failed: {}", feed_url, exc)

    logger.info("Google News: harvested {} topics", len(topics))
    return topics


# ──────────────────────────────────────────────
# SOURCE 4 — Hacker News
# ──────────────────────────────────────────────

@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    retry=retry_if_exception_type(Exception),
    reraise=True,
)
async def fetch_hacker_news() -> list[RawTopic]:
    """Fetch the top 30 stories from HN and keep those with score > 200."""
    topics: list[RawTopic] = []
    base = "https://hacker-news.firebaseio.com/v0"

    async with aiohttp.ClientSession() as session:
        ids: list[int] = await _get_json(f"{base}/topstories.json", session)
        ids = ids[:30]

        # Fetch story details concurrently (batch of 10)
        sem = asyncio.Semaphore(10)

        async def _fetch_story(story_id: int) -> RawTopic | None:
            async with sem:
                try:
                    data = await _get_json(f"{base}/item/{story_id}.json", session)
                    if not data or data.get("score", 0) < 200:
                        return None
                    return RawTopic(
                        title=data.get("title", ""),
                        source=TopicSource.HACKER_NEWS,
                        url=data.get("url", f"https://news.ycombinator.com/item?id={story_id}"),
                        score=float(data.get("score", 0)),
                        num_comments=data.get("descendants", 0),
                        published_at=datetime.fromtimestamp(
                            data.get("time", time.time()), tz=timezone.utc
                        ),
                    )
                except Exception as exc:
                    logger.warning("HN story {} failed: {}", story_id, exc)
                    return None

        results = await asyncio.gather(*[_fetch_story(sid) for sid in ids])
        topics = [t for t in results if t is not None]

    logger.info("Hacker News: harvested {} topics", len(topics))
    return topics


# ──────────────────────────────────────────────
# SOURCE 5 — Dev.to (optional)
# ──────────────────────────────────────────────

@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    retry=retry_if_exception_type(Exception),
    reraise=True,
)
async def fetch_devto() -> list[RawTopic]:
    """Fetch today's top articles from Dev.to."""
    if not settings.ENABLE_DEV_TO:
        return []

    topics: list[RawTopic] = []
    url = "https://dev.to/api/articles?top=1&per_page=15"

    async with aiohttp.ClientSession() as session:
        articles = await _get_json(url, session)
        for art in articles:
            topics.append(
                RawTopic(
                    title=art.get("title", ""),
                    source=TopicSource.DEV_TO,
                    url=art.get("url", ""),
                    score=float(art.get("positive_reactions_count", 0)),
                    num_comments=art.get("comments_count", 0),
                    published_at=datetime.fromisoformat(
                        art.get("published_at", datetime.now(timezone.utc).isoformat())
                    ),
                    extra={"tags": art.get("tag_list", [])},
                )
            )

    logger.info("Dev.to: harvested {} topics", len(topics))
    return topics


# ──────────────────────────────────────────────
# Public entry point
# ──────────────────────────────────────────────

async def fetch_all_sources() -> list[RawTopic]:
    """
    Run all harvesters concurrently and merge results.
    Sources that fail are logged but do not crash the pipeline.
    """
    tasks = [
        ("Reddit", fetch_reddit()),
        ("Google Trends", fetch_google_trends()),
        ("Google News", fetch_google_news()),
        ("Hacker News", fetch_hacker_news()),
        ("Dev.to", fetch_devto()),
    ]

    all_topics: list[RawTopic] = []

    results = await asyncio.gather(
        *[t[1] for t in tasks],
        return_exceptions=True,
    )

    for (name, _), result in zip(tasks, results):
        if isinstance(result, Exception):
            logger.error("Source {} failed entirely: {}", name, result)
        else:
            all_topics.extend(result)

    logger.info(
        "Harvesting complete — {} total raw topics from {} sources",
        len(all_topics),
        sum(1 for r in results if not isinstance(r, Exception)),
    )
    return all_topics
