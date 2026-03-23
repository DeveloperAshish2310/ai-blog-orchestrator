"""
Telegram Notifier — sends pipeline status updates to a Telegram chat.

Uses python-telegram-bot (async version) for all messaging.
All functions are async and fail silently (log errors, don't crash pipeline).
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from loguru import logger

from autoblog.config import settings
from autoblog.models.schemas import BloggerResult, SEOOptimizedPost, SelectedTopic


# ──────────────────────────────────────────────
# Core send helper
# ──────────────────────────────────────────────

async def _send_message(text: str) -> None:
    """
    Send a message to the configured Telegram chat.
    Uses python-telegram-bot Application for async sending.
    Silently logs errors — never crashes the pipeline.
    """
    if not settings.TELEGRAM_BOT_TOKEN or not settings.TELEGRAM_CHAT_ID:
        logger.debug("Telegram not configured, skipping notification")
        return

    try:
        from telegram import Bot

        bot = Bot(token=settings.TELEGRAM_BOT_TOKEN)
        await bot.send_message(
            chat_id=settings.TELEGRAM_CHAT_ID,
            text=text,
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
        logger.debug("Telegram message sent ({} chars)", len(text))
    except Exception as exc:
        logger.warning("Telegram notification failed: {}", exc)


# ──────────────────────────────────────────────
# Notification functions
# ──────────────────────────────────────────────

async def pipeline_started() -> None:
    """Notify that the pipeline has started."""
    await _send_message(
        "🚀 <b>AutoBlog pipeline started</b>\n"
        "📊 Harvesting topics from Reddit, Google Trends, Google News, "
        "Hacker News, Dev.to..."
    )


async def topics_selected(topics: list[SelectedTopic]) -> None:
    """Notify with the list of selected topics."""
    lines = [f"📝 <b>Selected {len(topics)} topics for today:</b>\n"]
    for i, t in enumerate(topics, 1):
        lines.append(f"  {i}. {t.title[:80]} [{t.category}]")
    await _send_message("\n".join(lines))


async def post_written(post: SEOOptimizedPost) -> None:
    """Notify that a single post has been written."""
    read_time = max(1, post.word_count // 200)
    await _send_message(
        f"✍️ <b>Post written:</b> {post.title[:80]}\n"
        f"📊 {post.word_count} words | {read_time} min read\n"
        f"🔑 Keyword: <i>{post.seo.focus_keyword}</i>"
    )


async def post_scheduled(
    post: SEOOptimizedPost,
    publish_time: datetime,
    result: BloggerResult,
) -> None:
    """Notify that a post has been scheduled on Blogger."""
    time_str = publish_time.strftime("%Y-%m-%d %H:%M IST")
    url = result.post_url or "(pending)"
    await _send_message(
        f"📅 <b>Scheduled:</b> {post.title[:80]}\n"
        f"⏰ Publishes at: {time_str}\n"
        f"🔗 Preview: {url}"
    )


async def post_published(post_title: str, blogger_url: str, tags: list[str]) -> None:
    """Notify that a post is now live."""
    tag_str = ", ".join(tags[:5]) if tags else "—"
    await _send_message(
        f"✅ <b>LIVE:</b> {post_title[:80]}\n"
        f"🔗 {blogger_url}\n"
        f"🏷️ Tags: {tag_str}"
    )


async def pipeline_complete(
    posts: list[SEOOptimizedPost],
    duration_seconds: float = 0.0,
    token_usage: dict[str, int] | None = None,
) -> None:
    """Notify that the full pipeline run is complete."""
    total_words = sum(p.word_count for p in posts)
    dur = f"{duration_seconds:.0f}" if duration_seconds else "?"
    
    msg = (
        f"🎉 <b>Pipeline complete!</b>\n"
        f"✅ {len(posts)} posts scheduled\n"
        f"📊 {total_words:,} total words\n"
    )
    
    if token_usage:
        total_tokens = sum(token_usage.values())
        msg += f"🧠 <b>Tokens:</b> {total_tokens:,}\n"
        for step, count in token_usage.items():
            if count > 0:
                msg += f"  • {step.capitalize()}: {count:,}\n"
    
    msg += f"⏱️ Ran in {dur}s"
    await _send_message(msg)


async def error_alert(module: str, error_message: str) -> None:
    """Alert on a pipeline error."""
    await _send_message(
        f"⚠️ <b>Error in {module}:</b>\n"
        f"<code>{error_message[:500]}</code>\n"
        f"🔧 Check logs for details"
    )
