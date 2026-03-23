"""
Content Humanizer — makes LLM-generated blog posts sound authentically human.

This module runs AFTER the writer and BEFORE SEO optimization.
It applies multiple techniques to strip AI-tells and inject human patterns:

  1. PHRASE CLEANUP    — removes/replaces 100+ known AI cliché phrases
  2. STRUCTURE VARIETY — breaks up uniform paragraph lengths
  3. SENTENCE MIXING   — varies sentence length (short punchy + long flowing)
  4. CONTRACTION PASS  — converts formal "do not" → "don't" naturally
  5. LLM REWRITE PASS  — sends the cleaned content through a specialized
                          "write like a human blogger" rewrite prompt
  6. AUTHENTICITY SCAN — final check for remaining AI patterns
"""

from __future__ import annotations

import asyncio
import random
import re

from loguru import logger

from autoblog.config import settings
from autoblog.models.schemas import BlogPost


# ──────────────────────────────────────────────
# 1. AI phrase blacklist — phrases that scream "AI wrote this"
# ──────────────────────────────────────────────

_AI_PHRASES: list[tuple[str, str | None]] = [
    # (pattern to find, replacement or None to just delete)
    # Common AI openers / fillers
    ("in today's rapidly evolving", "in the current"),
    ("in today's fast-paced", "in today's"),
    ("in today's digital age", "right now"),
    ("in today's world", "today"),
    ("in the ever-evolving landscape of", "in"),
    ("in the ever-changing landscape of", "in"),
    ("the landscape of", ""),
    ("it's worth noting that", ""),
    ("it is worth noting that", ""),
    ("it's important to note that", ""),
    ("it is important to note that", ""),
    ("it's no secret that", ""),
    ("needless to say", ""),
    ("at the end of the day", "ultimately"),
    ("when it comes to", "with"),
    ("when all is said and done", "ultimately"),
    ("let's dive in", ""),
    ("let's dive into", "here's a look at"),
    ("without further ado", ""),
    ("buckle up", ""),
    ("strap in", ""),
    ("dive deep into", "explore"),
    ("dive into", "look at"),
    ("deep dive", "close look"),
    ("a game-changer", "significant"),
    ("game-changer", "major shift"),
    ("game-changing", "significant"),
    ("groundbreaking", "notable"),
    ("revolutionary", "major"),
    ("paradigm shift", "major change"),
    ("cutting-edge", "advanced"),
    ("bleeding-edge", "latest"),
    ("state-of-the-art", "modern"),
    ("best-in-class", "top-tier"),
    ("world-class", "excellent"),
    ("first-of-its-kind", "novel"),
    ("one-of-a-kind", "unique"),
    ("a testament to", "evidence of"),
    ("stands as a testament to", "shows"),
    ("is a testament to", "shows"),
    ("the power of", "how"),
    ("harness the power of", "use"),
    ("leverage the power of", "use"),
    ("unlock the potential of", "use"),
    ("unleash the potential of", "use"),
    ("tap into", "use"),
    ("pave the way for", "enable"),
    ("paving the way for", "enabling"),
    ("shed light on", "clarify"),
    ("sheds light on", "clarifies"),
    ("shed some light on", "explain"),
    ("navigate the complexities of", "work through"),
    ("navigating the complexities of", "working through"),
    ("a myriad of", "many"),
    ("myriad of", "many"),
    ("a plethora of", "many"),
    ("plethora of", "many"),
    ("a multitude of", "many"),
    ("a wide range of", "various"),
    ("a broad spectrum of", "various"),
    ("in a nutshell", "simply put"),
    ("the bottom line is", "the point is"),
    ("last but not least", "finally"),
    ("in conclusion", "to wrap up"),
    ("to summarize", "so"),
    ("in summary", "overall"),
    ("as we move forward", "going ahead"),
    ("moving forward", "next"),
    ("going forward", "from here"),
    ("the question remains", "we still don't know"),
    ("only time will tell", "we'll see"),
    ("remains to be seen", "isn't clear yet"),
    ("food for thought", "something to consider"),
    ("raises important questions", "brings up questions"),
    ("in this article, we will", "we'll"),
    ("in this blog post, we will", "we'll"),
    ("in this article we will", "we'll"),
    ("in this post we will", "we'll"),
    ("explores how", "looks at how"),
    ("delve into", "look at"),
    ("delves into", "covers"),
    ("comprehensive guide", "guide"),
    ("comprehensive overview", "overview"),
    ("ultimate guide", "guide"),
    ("crucial", "important"),
    ("pivotal", "key"),
    ("paramount", "essential"),
    ("indispensable", "essential"),
    ("a cornerstone of", "central to"),
    ("cornerstone of", "core of"),
    ("at its core", "fundamentally"),
    ("it goes without saying", "clearly"),
    ("it should come as no surprise", "unsurprisingly"),
    ("interestingly enough", "interestingly"),
    ("as a matter of fact", "in fact"),
    ("for all intents and purposes", "essentially"),
    ("by and large", "mostly"),
    ("more often than not", "usually"),
]

# Compile patterns for performance (case-insensitive)
_AI_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(re.escape(phrase), re.IGNORECASE), replacement or "")
    for phrase, replacement in _AI_PHRASES
]


def _strip_ai_phrases(html: str) -> str:
    """Remove or replace known AI-giveaway phrases."""
    count = 0
    for pattern, replacement in _AI_PATTERNS:
        html, n = pattern.subn(replacement, html)
        count += n
    if count:
        logger.debug("Stripped/replaced {} AI phrases", count)
    return html


# ──────────────────────────────────────────────
# 2. Contraction pass — make text less formal
# ──────────────────────────────────────────────

_CONTRACTIONS: list[tuple[str, str]] = [
    ("do not", "don't"),
    ("does not", "doesn't"),
    ("did not", "didn't"),
    ("is not", "isn't"),
    ("are not", "aren't"),
    ("was not", "wasn't"),
    ("were not", "weren't"),
    ("will not", "won't"),
    ("would not", "wouldn't"),
    ("could not", "couldn't"),
    ("should not", "shouldn't"),
    ("can not", "can't"),
    ("cannot", "can't"),
    ("have not", "haven't"),
    ("has not", "hasn't"),
    ("had not", "hadn't"),
    ("it is", "it's"),
    ("that is", "that's"),
    ("there is", "there's"),
    ("we are", "we're"),
    ("they are", "they're"),
    ("you are", "you're"),
    ("we have", "we've"),
    ("they have", "they've"),
    ("you have", "you've"),
    ("I am", "I'm"),
    ("let us", "let's"),
    ("we will", "we'll"),
    ("they will", "they'll"),
    ("it will", "it'll"),
    ("who is", "who's"),
    ("what is", "what's"),
]


def _add_contractions(html: str) -> str:
    """
    Randomly convert some formal phrases to contractions.
    We don't convert ALL of them — that would be unnatural too.
    Convert roughly 70% to feel human but not forced.
    """
    for formal, contracted in _CONTRACTIONS:
        # Find all occurrences, randomly skip some
        def _maybe_replace(match: re.Match) -> str:
            if random.random() < 0.7:
                # Preserve original casing of first letter
                original = match.group(0)
                if original[0].isupper():
                    return contracted[0].upper() + contracted[1:]
                return contracted
            return match.group(0)

        html = re.sub(
            re.escape(formal),
            _maybe_replace,
            html,
            flags=re.IGNORECASE,
        )
    return html


# ──────────────────────────────────────────────
# 3. Structure variety — break up uniform paragraphs
# ──────────────────────────────────────────────

def _vary_paragraph_structure(html: str) -> str:
    """
    Occasionally split long paragraphs and merge short consecutive ones.
    This prevents the AI-tell of uniform paragraph sizes.
    """
    # Split very long paragraphs (>5 sentences) at a natural point
    def _split_long(match: re.Match) -> str:
        content = match.group(1)
        sentences = re.split(r'(?<=[.!?])\s+', content)
        if len(sentences) > 5:
            # Split roughly in the middle
            mid = len(sentences) // 2
            # Add a slight variation to the split point
            mid += random.randint(-1, 1)
            mid = max(2, min(mid, len(sentences) - 2))
            first_half = ' '.join(sentences[:mid])
            second_half = ' '.join(sentences[mid:])
            return f'<p>{first_half}</p>\n\n<p>{second_half}</p>'
        return match.group(0)

    html = re.sub(r'<p>((?:(?!</p>).)+)</p>', _split_long, html, flags=re.DOTALL)
    return html


# ──────────────────────────────────────────────
# 4. Remove double spaces and clean up whitespace
# ──────────────────────────────────────────────

def _clean_whitespace(html: str) -> str:
    """Remove double spaces, trailing whitespace, extra blank lines."""
    # Collapse multiple spaces (but not in tags)
    html = re.sub(r'(?<=>)\s{2,}(?=\S)', ' ', html)
    html = re.sub(r' {2,}', ' ', html)
    # Remove extra blank lines
    html = re.sub(r'\n{3,}', '\n\n', html)
    return html.strip()


# ──────────────────────────────────────────────
# 5. LLM rewrite pass — the heavy-hitter
# ──────────────────────────────────────────────

async def _llm_humanize(html: str) -> str:
    """
    Send the post through a specialized LLM prompt designed to
    rewrite content in a natural human voice without changing facts.
    """
    # Only send the first ~6000 chars to avoid token limits,
    # process in chunks if needed
    chunks = _split_html_chunks(html, max_chars=5000)
    rewritten_chunks: list[str] = []

    for chunk in chunks:
        prompt = f"""Rewrite the following blog post HTML to sound like it was written by a 
real human blogger — not an AI. Keep ALL facts, data, statistics, and source 
citations exactly as they are. Keep the HTML tags.

RULES:
- Vary sentence length: mix short punchy sentences (5-8 words) with longer ones
- Use occasional informal language, contractions, even mild colloquialisms  
- Add 1-2 brief personal-sounding asides like "honestly," or "look," or "here's the thing"
- Sometimes start sentences with "And" or "But" — real writers do this
- Break the pattern of every paragraph being 3-4 sentences
- Include ONE rhetorical question somewhere that isn't in the intro
- Remove any remaining AI-sounding phrases like "it's worth noting," "in today's digital age," "game-changer," "leveraging," "delve into"
- Don't change factual claims, numbers, quotes, or cited sources
- Don't add new information — only rephrase what's there
- Keep the same HTML structure (h2, h3, p, ul, ol, blockquote, a tags)
- The output should feel like a blog post written by someone with 5+ years of writing experience
- DO NOT add any explanation or commentary — return ONLY the rewritten HTML

CONTENT:
{chunk}"""

        try:
            rewritten = await _llm_call(prompt)
            # Strip any markdown fences the LLM might add
            rewritten = re.sub(r'^```html?\s*\n?', '', rewritten, flags=re.MULTILINE)
            rewritten = re.sub(r'\n?```\s*$', '', rewritten, flags=re.MULTILINE)
            rewritten_chunks.append(rewritten)
        except Exception as exc:
            logger.warning("LLM humanize failed for chunk, keeping original: {}", exc)
            rewritten_chunks.append(chunk)

    return '\n'.join(rewritten_chunks)


def _split_html_chunks(html: str, max_chars: int = 5000) -> list[str]:
    """Split HTML into chunks at heading boundaries, each ≤ max_chars."""
    # Try to split at h2 tags
    sections = re.split(r'(?=<h2)', html)
    chunks: list[str] = []
    current_chunk = ""

    for section in sections:
        if len(current_chunk) + len(section) > max_chars and current_chunk:
            chunks.append(current_chunk)
            current_chunk = section
        else:
            current_chunk += section

    if current_chunk:
        chunks.append(current_chunk)

    return chunks if chunks else [html]


async def _llm_call(prompt: str) -> str:
    """Call LLM via OpenAI-compatible API."""
    await asyncio.sleep(settings.LLM_DELAY_SECONDS)

    def _call() -> str:
        import openai

        client = openai.OpenAI(
            api_key=settings.LLM_API_KEY,
            base_url=settings.LLM_BASE_URL,
        )
        resp = client.chat.completions.create(
            model=settings.LLM_MODEL,
            max_tokens=8192,
            temperature=0.9,  # higher temp for more natural variation
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a human blog editor. Your job is to rewrite AI-generated "
                        "text so it reads like natural human writing. You have a casual-but-informed "
                        "style. You never use AI clichés. You write the way a real tech blogger "
                        "with 10 years of experience would write — confident, clear, occasionally "
                        "opinionated, with natural rhythm."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
        )
        return resp.choices[0].message.content or ""

    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _call)


# ──────────────────────────────────────────────
# 6. Authenticity scanner — final check
# ──────────────────────────────────────────────

_REMAINING_AI_TELLS = [
    r"it'?s worth (noting|mentioning)",
    r"(game[\-\s]?changer|paradigm shift)",
    r"(in today's|in the current) (digital|modern|fast[\-\s]?paced) (age|era|world|landscape)",
    r"(delve|dive|plunge) (deep |in)?into",
    r"(harness|leverage|unlock|unleash) the (power|potential)",
    r"(comprehensive|ultimate|definitive) guide",
    r"(buckle up|strap in|without further ado)",
    r"(at the end of the day|when all is said and done)",
    r"(navigate|navigating) the (complexities|intricacies)",
    r"(a myriad|a plethora|a multitude) of",
    r"stands as a testament",
]

_COMPILED_TELLS = [re.compile(p, re.IGNORECASE) for p in _REMAINING_AI_TELLS]


def _scan_remaining_ai_tells(html: str) -> int:
    """Count how many AI-tell patterns still remain in the text."""
    count = 0
    for pattern in _COMPILED_TELLS:
        count += len(pattern.findall(html))
    return count


# ──────────────────────────────────────────────
# Public API
# ──────────────────────────────────────────────

async def humanize(post: BlogPost) -> BlogPost:
    """
    Full humanization pipeline:
      1. Strip AI phrases (regex)
      2. Add contractions
      3. Vary paragraph structure
      4. LLM rewrite pass
      5. Clean whitespace
      6. Scan for remaining AI tells

    Returns a modified BlogPost with humanized content_html.
    """
    logger.info("Humanizing: {!r}", post.title)
    content = post.content_html

    # Step 1 — Strip known AI phrases
    content = _strip_ai_phrases(content)

    # Step 2 — Add contractions
    content = _add_contractions(content)

    # Step 3 — Vary paragraph structure
    content = _vary_paragraph_structure(content)

    # Step 4 — LLM rewrite (the main authenticity pass)
    content = await _llm_humanize(content)

    # Step 5 — Clean up whitespace
    content = _clean_whitespace(content)

    # Step 6 — Scan for remaining AI tells
    remaining = _scan_remaining_ai_tells(content)
    if remaining > 0:
        logger.warning(
            "Post {!r} still has {} AI-tell patterns after humanization",
            post.title,
            remaining,
        )
    else:
        logger.info("Post {!r} passed authenticity scan ✓", post.title)

    # Update word count
    plain = re.sub(r'<[^>]+>', ' ', content)
    new_word_count = len(plain.split())

    return BlogPost(
        title=post.title,
        content_html=content,
        word_count=new_word_count,
        topic=post.topic,
        research=post.research,
        outline=post.outline,
    )
