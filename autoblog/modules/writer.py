"""
Writer — LLM-powered blog post generation with structured pipeline.

Uses OpenAI-compatible API (DeepSeek / OpenRouter) for all LLM calls.

Steps:
  1. Generate a detailed outline (JSON)
  2. Write the full draft in HTML
  3. Quality check (word count, fact presence)
  4. HTML cleanup + Table of Contents + Sources section
"""

from __future__ import annotations

import asyncio
import json
import re

from loguru import logger

from autoblog.config import settings
from autoblog.models.schemas import BlogPost, ResearchData, SelectedTopic


# ──────────────────────────────────────────────
# LLM call (OpenAI-compatible: DeepSeek / OpenRouter)
# ──────────────────────────────────────────────

async def _llm_call(prompt: str, system: str = "You are an expert blogger.", max_tokens: int = 8192) -> str:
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
            max_tokens=max_tokens,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
        )
        return resp.choices[0].message.content or ""

    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _call)


# ──────────────────────────────────────────────
# Step 1 — Outline Generation
# ──────────────────────────────────────────────

async def _generate_outline(topic: SelectedTopic, research: ResearchData) -> str:
    """Ask LLM to produce a structured JSON outline for the blog post."""
    prompt = f"""Generate a detailed outline for a 1500–2500 word blog post on the topic:
"{topic.title}"

Category: {topic.category}

Research summary:
{research.summary}

Key facts:
{chr(10).join(f'- {f}' for f in research.facts[:10])}

Requirements:
- Structure: Compelling intro, 4–6 H2 sections, Key Takeaways, Conclusion
- Each H2 section should have 2–3 bullet points describing what to cover
- Include a hook idea for the intro (stat, story, or provocative question)
- Include where to insert specific facts / data points

Return the outline in this JSON format:
{{
  "hook_idea": "...",
  "sections": [
    {{
      "heading": "H2 title",
      "type": "intro|body|takeaways|conclusion",
      "points": ["point 1", "point 2"],
      "facts_to_use": ["relevant fact from research"]
    }}
  ]
}}

Return ONLY valid JSON, no markdown fences."""

    response = await _llm_call(prompt, system="You are a content strategist. Return valid JSON only.")
    return response


# ──────────────────────────────────────────────
# Step 2 — Full Draft
# ──────────────────────────────────────────────

async def _write_draft(
    topic: SelectedTopic,
    research: ResearchData,
    outline: str,
) -> str:
    """Generate the complete blog post HTML."""
    sources_text = "\n".join(
        f"- [{s.title or s.domain}]({s.url})"
        for s in research.sources[:8]
    )

    prompt = f"""Write a complete, engaging, human-sounding blog post following this outline:

OUTLINE:
{outline}

TOPIC: {topic.title}
CATEGORY: {topic.category}

RESEARCH FACTS (use at least 3 of these with inline citations):
{chr(10).join(f'- {f}' for f in research.facts[:15])}

SOURCES (cite these inline where relevant):
{sources_text}

REQUIREMENTS:
- Tone: conversational yet authoritative, like a knowledgeable blogger — NOT robotic
- Length: 1500–2500 words
- Use HTML formatting: <h2>, <h3>, <strong>, <em>, <ul>/<ol>, <blockquote>
- Start with a compelling intro hook (story, stat, or provocative question)
- Include at least 3 specific data points or statistics from the research
- End with a clear call-to-action paragraph
- Include a "Key Takeaways" bullet list section near the end
- NO fluff, NO generic filler sentences, NO obvious AI-sounding phrases
- Write in first person plural ("we") or authoritative third person
- Cite sources inline using: <a href="URL" target="_blank">[Source]</a>
- Do NOT include <html>, <head>, <body> tags — just the article body content
- Do NOT wrap in markdown code fences

Write the full article now:"""

    return await _llm_call(
        prompt,
        system=(
            "You are a world-class blogger who writes engaging, SEO-friendly articles. "
            "Your writing style is clear, specific, data-driven, and enjoyable to read. "
            "You avoid generic AI phrases like 'in today's world', 'it's worth noting', "
            "'dive into', or 'game-changer'. Write naturally and confidently."
        ),
    )


# ──────────────────────────────────────────────
# Step 3 — Quality Check
# ──────────────────────────────────────────────

def _count_words(html: str) -> int:
    """Count words in HTML content (strip tags first)."""
    text = re.sub(r"<[^>]+>", " ", html)
    return len(text.split())


def _check_quality(content: str, research: ResearchData) -> dict:
    """
    Validate the draft meets minimum standards.
    Returns a dict with 'pass' (bool) and 'issues' (list of strings).
    """
    issues: list[str] = []
    wc = _count_words(content)

    if wc < 1200:
        issues.append(f"Word count too low: {wc} (min 1200)")

    # Check that facts are referenced
    facts_found = 0
    content_lower = content.lower()
    for fact in research.facts[:10]:
        # Check if key numbers / phrases from the fact appear in content
        nums = re.findall(r"\d+[\.,]?\d*", fact)
        if any(n in content for n in nums):
            facts_found += 1
    if facts_found < 2:
        issues.append(f"Only {facts_found} facts referenced (min 3 recommended)")

    return {"pass": len(issues) == 0, "issues": issues, "word_count": wc}


async def _regenerate_weak_sections(
    content: str,
    issues: list[str],
    topic: SelectedTopic,
    research: ResearchData,
) -> str:
    """Ask LLM to improve specific weak areas of the draft."""
    prompt = f"""The following blog post draft has quality issues:

ISSUES:
{chr(10).join(f'- {issue}' for issue in issues)}

TOPIC: {topic.title}

ADDITIONAL FACTS TO INCORPORATE:
{chr(10).join(f'- {f}' for f in research.facts[:10])}

CURRENT DRAFT:
{content[:4000]}

Please rewrite and improve the draft to fix these issues. 
- If word count is low, expand sections with more detail and examples.
- If facts are missing, weave in the provided facts naturally.
- Maintain the same HTML formatting and conversational tone.
- Return ONLY the improved HTML content, no explanations."""

    return await _llm_call(prompt)


# ──────────────────────────────────────────────
# Step 4 — HTML Cleanup + TOC
# ──────────────────────────────────────────────

def _build_toc(html: str) -> str:
    """Extract H2 headings and build an HTML table of contents."""
    headings = re.findall(r"<h2[^>]*>(.*?)</h2>", html, re.IGNORECASE)
    if not headings:
        return ""

    toc_items: list[str] = []
    for i, heading in enumerate(headings):
        slug = re.sub(r"[^a-z0-9]+", "-", heading.lower()).strip("-")
        toc_items.append(f'  <li><a href="#{slug}">{heading}</a></li>')
        # Add id to the heading in content
        html = html.replace(
            f"<h2>{heading}</h2>",
            f'<h2 id="{slug}">{heading}</h2>',
            1,
        )

    toc_html = (
        '<nav class="toc">\n'
        "  <h3>📑 Table of Contents</h3>\n"
        "  <ul>\n"
        + "\n".join(toc_items)
        + "\n  </ul>\n</nav>\n\n"
    )
    return toc_html


def _build_sources_section(research: ResearchData) -> str:
    """Build an HTML sources/references section."""
    if not research.sources:
        return ""

    items = []
    for src in research.sources:
        label = src.title or src.domain or "Source"
        items.append(f'  <li><a href="{src.url}" target="_blank" rel="noopener">{label}</a></li>')

    return (
        '\n<hr>\n<section class="sources">\n'
        "  <h3>📚 Sources & References</h3>\n"
        "  <ol>\n"
        + "\n".join(items)
        + "\n  </ol>\n</section>"
    )


def _cleanup_html(content: str, research: ResearchData) -> str:
    """Add TOC, sources section, and clean up the final HTML."""
    # Remove any markdown code fences that LLM might have added
    content = re.sub(r"^```html?\s*\n?", "", content, flags=re.MULTILINE)
    content = re.sub(r"\n?```\s*$", "", content, flags=re.MULTILINE)

    # Build and prepend TOC
    toc = _build_toc(content)

    # Append sources
    sources = _build_sources_section(research)

    return f"{toc}{content}{sources}"


# ──────────────────────────────────────────────
# Public API
# ──────────────────────────────────────────────

async def write(topic: SelectedTopic, research: ResearchData) -> BlogPost:
    """
    Full writing pipeline: outline → draft → quality check → cleanup.
    Returns a complete BlogPost ready for SEO optimisation.
    """
    logger.info("Writing post for: {!r}", topic.title)

    # Step 1 — Outline
    outline = await _generate_outline(topic, research)
    logger.debug("Outline generated for {!r}", topic.title)

    # Step 2 — Full draft
    content = await _write_draft(topic, research, outline)
    logger.debug("Draft written for {!r}", topic.title)

    # Step 3 — Quality check
    quality = _check_quality(content, research)
    if not quality["pass"]:
        logger.warning(
            "Quality issues for {!r}: {}",
            topic.title,
            quality["issues"],
        )
        content = await _regenerate_weak_sections(
            content, quality["issues"], topic, research
        )
        quality = _check_quality(content, research)

    # Step 4 — HTML cleanup
    final_html = _cleanup_html(content, research)
    word_count = _count_words(final_html)

    logger.info(
        "Post complete: {!r} ({} words, quality={})",
        topic.title,
        word_count,
        "PASS" if quality["pass"] else "MARGINAL",
    )

    return BlogPost(
        title=topic.title,
        content_html=final_html,
        word_count=word_count,
        topic=topic,
        research=research,
        outline=outline,
    )
