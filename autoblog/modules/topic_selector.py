"""
Topic Selector — deduplicates, scores, filters, and picks the best topics.

Pipeline:
  1. Fuzzy-dedup with rapidfuzz (85 % threshold)
  2. Composite scoring (engagement + recency + diversity + noise)
  3. Filter already-written topics from DB
  4. Random sampling from the top-20
  5. Simple keyword-based categorisation
"""

from __future__ import annotations

import asyncio
import random
from datetime import datetime, timezone
from typing import Sequence

from loguru import logger
from rapidfuzz import fuzz

from autoblog.config import settings
from autoblog.models.schemas import RawTopic, SelectedTopic, TopicSource
from autoblog.modules import database as db


# ──────────────────────────────────────────────
# Category classifier (keyword-based)
# ──────────────────────────────────────────────

_CATEGORY_KEYWORDS: dict[str, list[str]] = {
    "AI": [
        "ai", "artificial intelligence", "machine learning", "deep learning",
        "llm", "gpt", "chatgpt", "neural", "openai", "anthropic", "gemini",
        "transformer", "diffusion", "stable diffusion", "midjourney",
    ],
    "Tech": [
        "software", "app", "startup", "programming", "developer", "code",
        "api", "cloud", "saas", "react", "python", "javascript", "github",
        "open source", "linux", "devops", "kubernetes", "docker",
    ],
    "Science": [
        "research", "study", "space", "nasa", "climate", "physics",
        "biology", "chemistry", "quantum", "genome", "crispr", "mars",
    ],
    "Business": [
        "market", "stock", "economy", "finance", "funding", "ipo",
        "revenue", "billion", "million", "ceo", "company", "acquisition",
    ],
    "Health": [
        "health", "medical", "covid", "vaccine", "disease", "fda",
        "mental health", "drug", "cancer", "therapy", "clinical trial",
    ],
    "World": [
        "war", "election", "president", "government", "policy", "law",
        "country", "nation", "conflict", "treaty", "summit",
    ],
}


def _classify(title: str) -> str:
    """Return the best-matching category for a title, or 'General'."""
    lower = title.lower()
    scores: dict[str, int] = {}
    for category, keywords in _CATEGORY_KEYWORDS.items():
        scores[category] = sum(1 for kw in keywords if kw in lower)
    best = max(scores, key=scores.get)  # type: ignore[arg-type]
    return best if scores[best] > 0 else "General"


# ──────────────────────────────────────────────
# Deduplication
# ──────────────────────────────────────────────

def _deduplicate(topics: list[RawTopic], threshold: int = 85) -> list[RawTopic]:
    """
    Remove near-duplicate titles using token_sort_ratio.
    When two topics match, keep the one with the higher score.
    """
    unique: list[RawTopic] = []
    for topic in sorted(topics, key=lambda t: t.score, reverse=True):
        is_dup = False
        for existing in unique:
            if fuzz.token_sort_ratio(topic.title.lower(), existing.title.lower()) >= threshold:
                is_dup = True
                break
        if not is_dup:
            unique.append(topic)
    logger.info("Dedup: {} → {} topics", len(topics), len(unique))
    return unique


# ──────────────────────────────────────────────
# Scoring
# ──────────────────────────────────────────────

def _normalize(value: float, max_val: float) -> float:
    """Min-max normalise a value to [0, 1]."""
    if max_val == 0:
        return 0.0
    return min(value / max_val, 1.0)


def _recency_score(pub: datetime | None) -> float:
    """Score 0-1 based on how recent the topic is (24 h window)."""
    if pub is None:
        return 0.5
    # Ensure timezone-aware
    if pub.tzinfo is None:
        pub = pub.replace(tzinfo=timezone.utc)
    age_hours = (datetime.now(timezone.utc) - pub).total_seconds() / 3600
    # 0 hours → 1.0, 48 hours → 0.0
    return max(0.0, 1.0 - (age_hours / 48.0))


def _score_topics(
    topics: list[RawTopic],
) -> list[tuple[RawTopic, float]]:
    """
    Compute composite score for each topic:
      0.4 × normalised engagement
      0.3 × recency
      0.2 × source diversity bonus
      0.1 × random noise
    """
    if not topics:
        return []

    max_engagement = max(t.score for t in topics) or 1.0

    # Build title→sources map for diversity
    title_sources: dict[str, set[TopicSource]] = {}
    for t in topics:
        key = t.title.lower().strip()
        title_sources.setdefault(key, set()).add(t.source)

    scored: list[tuple[RawTopic, float]] = []
    for t in topics:
        engagement = _normalize(t.score, max_engagement) * 0.4
        recency = _recency_score(t.published_at) * 0.3
        diversity = min(len(title_sources.get(t.title.lower().strip(), set())) / 3.0, 1.0) * 0.2
        noise = random.random() * 0.1
        composite = engagement + recency + diversity + noise
        scored.append((t, round(composite, 4)))

    scored.sort(key=lambda x: x[1], reverse=True)
    return scored


# ──────────────────────────────────────────────
# Public API
# ──────────────────────────────────────────────

async def select(raw_topics: list[RawTopic], override_num_posts: int | None = None) -> list[SelectedTopic]:
    """
    Full selection pipeline:
      dedup → score → DB-filter → sample → categorise.
    Returns up to TOPICS_PER_RUN SelectedTopic objects.
    """
    n = override_num_posts or settings.TOPICS_PER_RUN
    if not raw_topics:
        logger.warning("No raw topics to select from")
        return []

    # Step 1: Dedup
    deduped = _deduplicate(raw_topics)

    # Step 2: Score
    scored = _score_topics(deduped)

    # Step 3: Filter already-processed topics from DB
    filtered: list[tuple[RawTopic, float]] = []
    for topic, score in scored:
        is_dup = await db.is_topic_duplicate(topic.title)
        if not is_dup:
            filtered.append((topic, score))
        else:
            logger.debug("Skipping DB-duplicate: {!r}", topic.title)

    if not filtered:
        logger.warning("All harvested topics are already DB-duplicates! Skipping run to prevent duplicate posts.")
        return []

    # Step 4: Random N from top-20
    pool = filtered[:20]
    sample_size = min(n, len(pool))
    chosen = random.sample(pool, sample_size)

    # Step 5: Categorise and build output
    selected: list[SelectedTopic] = []
    for topic, composite_score in chosen:
        selected.append(
            SelectedTopic(
                title=topic.title,
                source=topic.source,
                score=composite_score,
                category=_classify(topic.title),
                raw_url=topic.url,
                raw_topics=[topic],
            )
        )

    logger.info(
        "Selected {} topics: {}",
        len(selected),
        [t.title[:60] for t in selected],
    )
    return selected
