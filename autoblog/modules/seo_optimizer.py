"""
SEO Optimizer — enriches a BlogPost with full SEO metadata.

Uses OpenAI-compatible API (DeepSeek / OpenRouter) for LLM calls.

Generates:
  1. SEO title (55-60 chars) + 2 A/B variants
  2. Meta description (150-160 chars)
  3. URL slug
  4. Focus keyword + LSI keywords
  5. Tags / labels
  6. Readability check (Flesch + sentence length)
  7. Internal linking suggestions
  8. Featured image prompt
"""

from __future__ import annotations

import asyncio
import json
import re

import textstat
from loguru import logger

from autoblog.config import settings
from autoblog.models.schemas import BlogPost, SEOData, SEOOptimizedPost


# ──────────────────────────────────────────────
# LLM helper (OpenAI-compatible: DeepSeek / OpenRouter)
# ──────────────────────────────────────────────

async def _llm_call(prompt: str, system: str = "You are an SEO expert.") -> str:
    """
    Call the configured LLM provider using the OpenAI Python SDK.
    Works with DeepSeek, OpenRouter, or any OpenAI-compatible endpoint.
    """
    await asyncio.sleep(settings.LLM_DELAY_SECONDS)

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
# Generate all SEO fields in one LLM call
# ──────────────────────────────────────────────

async def _generate_seo_metadata(post: BlogPost) -> dict:
    """Ask the LLM to produce all SEO artefacts in a single structured call."""
    # Strip HTML for context text
    plain_text = re.sub(r"<[^>]+>", " ", post.content_html)
    snippet = plain_text[:3000]

    prompt = f"""Analyze this blog post and generate complete SEO metadata.

TITLE: {post.title}
CATEGORY: {post.topic.category}
CONTENT SNIPPET:
{snippet}

Generate ALL of the following in a single JSON response:

1. "seo_title": An SEO-optimised title (55-60 characters). Include primary keyword naturally. Use power words.
2. "seo_title_variants": Two alternative A/B test titles (array of 2 strings).
3. "meta_description": A compelling meta description (150-160 characters). Must contain primary keyword. End with soft CTA.
4. "slug": URL slug — lowercase, hyphens, no stop words, max 60 chars, include primary keyword.
5. "focus_keyword": The single most important target keyword/phrase.
6. "lsi_keywords": 5-8 LSI (Latent Semantic Indexing) related keywords (array).
7. "tags": 5-8 relevant Blogger labels/tags. Mix broad and specific (array).
8. "internal_linking_suggestions": 2-3 anchor text phrases that could link to related posts (array of objects with "anchor_text" and "suggested_topic").
9. "featured_image_prompt": A detailed DALL-E/Stable Diffusion prompt for the post's thumbnail image. Describe the visual clearly.

Return ONLY valid JSON with these exact keys. No markdown fences."""

    response = await _llm_call(
        prompt,
        system="You are a senior SEO strategist. Return valid JSON only.",
    )

    # Parse JSON from response
    try:
        match = re.search(r'\{.*\}', response, re.DOTALL)
        if match:
            return json.loads(match.group())
    except json.JSONDecodeError:
        logger.warning("Failed to parse SEO JSON, using fallback")

    # Fallback: minimal SEO data
    return {
        "seo_title": post.title[:60],
        "seo_title_variants": [],
        "meta_description": post.title[:160],
        "slug": _generate_slug(post.title),
        "focus_keyword": post.title.split()[0] if post.title else "article",
        "lsi_keywords": [],
        "tags": [post.topic.category],
        "internal_linking_suggestions": [],
        "featured_image_prompt": f"Blog header image for article about {post.title}",
    }


# ──────────────────────────────────────────────
# Slug generator (deterministic fallback)
# ──────────────────────────────────────────────

_STOP_WORDS = {
    "a", "an", "the", "in", "on", "at", "to", "for", "of", "and", "or",
    "but", "is", "are", "was", "were", "be", "been", "being", "have",
    "has", "had", "do", "does", "did", "will", "would", "could", "should",
    "may", "might", "can", "this", "that", "these", "those", "it", "its",
    "with", "from", "by", "as", "into", "through", "about", "than",
}


def _generate_slug(title: str) -> str:
    """Create a URL-friendly slug from a title, removing stop words."""
    slug = title.lower()
    slug = re.sub(r"[^a-z0-9\s-]", "", slug)
    words = [w for w in slug.split() if w not in _STOP_WORDS]
    slug = "-".join(words)
    return slug[:60].rstrip("-")


# ──────────────────────────────────────────────
# Readability analysis
# ──────────────────────────────────────────────

def _analyze_readability(html: str) -> dict:
    """Calculate Flesch Reading Ease and average sentence length."""
    plain = re.sub(r"<[^>]+>", " ", html)
    plain = re.sub(r"\s+", " ", plain).strip()

    flesch = textstat.flesch_reading_ease(plain)
    sentences = [s.strip() for s in re.split(r"[.!?]+", plain) if s.strip()]
    avg_sentence_len = (
        sum(len(s.split()) for s in sentences) / len(sentences)
        if sentences
        else 0
    )

    return {
        "flesch_score": round(flesch, 1),
        "avg_sentence_length": round(avg_sentence_len, 1),
        "readability_flag": flesch < 50 or avg_sentence_len > 20,
    }


# ──────────────────────────────────────────────
# Keyword density check
# ──────────────────────────────────────────────

def _check_keyword_density(html: str, keyword: str) -> float:
    """Return keyword density as a percentage."""
    plain = re.sub(r"<[^>]+>", " ", html).lower()
    words = plain.split()
    if not words or not keyword:
        return 0.0
    keyword_lower = keyword.lower()
    occurrences = plain.count(keyword_lower)
    kw_word_count = len(keyword_lower.split())
    density = (occurrences * kw_word_count) / len(words) * 100
    return round(density, 2)


# ──────────────────────────────────────────────
# Public API
# ──────────────────────────────────────────────

async def optimize(post: BlogPost) -> SEOOptimizedPost:
    """
    Run the full SEO optimization pipeline and return an enriched post.
    """
    logger.info("Optimising SEO for: {!r}", post.title)

    # Generate SEO metadata via LLM
    meta = await _generate_seo_metadata(post)

    # Readability analysis
    readability = _analyze_readability(post.content_html)

    # Ensure slug is valid
    slug = meta.get("slug", "")
    if not slug or len(slug) < 3:
        slug = _generate_slug(post.title)

    # Parse internal linking suggestions
    link_suggestions = meta.get("internal_linking_suggestions", [])
    if isinstance(link_suggestions, list):
        parsed_links = []
        for item in link_suggestions:
            if isinstance(item, dict):
                parsed_links.append(item)
            elif isinstance(item, str):
                parsed_links.append({"anchor_text": item, "suggested_topic": ""})
        link_suggestions = parsed_links

    # Check keyword density
    focus_kw = meta.get("focus_keyword", "")
    density = _check_keyword_density(post.content_html, focus_kw)
    if density < 1.0:
        logger.debug("Keyword density for {!r} is {:.1f}% (target 1-2%)", focus_kw, density)

    seo_data = SEOData(
        seo_title=meta.get("seo_title", post.title)[:70],
        seo_title_variants=meta.get("seo_title_variants", []),
        meta_description=meta.get("meta_description", "")[:170],
        slug=slug,
        focus_keyword=focus_kw,
        lsi_keywords=meta.get("lsi_keywords", []),
        tags=meta.get("tags", [post.topic.category]),
        flesch_score=readability["flesch_score"],
        avg_sentence_length=readability["avg_sentence_length"],
        readability_flag=readability["readability_flag"],
        internal_linking_suggestions=link_suggestions,
        featured_image_prompt=meta.get("featured_image_prompt", ""),
    )

    logger.info(
        "SEO done: slug={!r}, keyword={!r}, flesch={}, tags={}",
        seo_data.slug,
        seo_data.focus_keyword,
        seo_data.flesch_score,
        seo_data.tags,
    )

    return SEOOptimizedPost(
        title=post.title,
        content_html=post.content_html,
        word_count=post.word_count,
        topic=post.topic,
        research=post.research,
        outline=post.outline,
        seo=seo_data,
    )
