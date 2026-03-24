"""
AutoBlog — main entry point & orchestrator.

Usage:
  python -m autoblog.main --run-now      Run the full pipeline once immediately
  python -m autoblog.main                Start the scheduler for daily runs
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import inspect
import re
import time
from datetime import datetime
from pathlib import Path

import openai
from loguru import logger

from autoblog.config import settings, setup_logging
from autoblog.models.schemas import SEOOptimizedPost, TopicStatus

# --- Global Token Tracker ---
TOKEN_USAGE: dict[str, int] = collections.defaultdict(int)

_original_create = openai.resources.chat.completions.Completions.create

def _tracked_create(*args, **kwargs):
    frame = inspect.currentframe().f_back
    caller = "unknown"
    while frame:
        name = frame.f_globals.get("__name__", "")
        if name.startswith("autoblog.modules."):
            caller = name.split(".")[-1]
            break
        frame = frame.f_back
        
    resp = _original_create(*args, **kwargs)
    
    if hasattr(resp, "usage") and resp.usage:
        tokens = resp.usage.total_tokens
        TOKEN_USAGE[caller] += tokens
        logger.debug(f"[{caller}] used {tokens:,} tokens")
        
    return resp

openai.resources.chat.completions.Completions.create = _tracked_create
# -----------------------------

# Directory where generated HTML posts are saved
OUTPUT_DIR = Path("output")


def _save_post_as_html(post: SEOOptimizedPost, index: int) -> Path:
    """
    Save post in two formats:
      1. {slug}.html          — body-only HTML (Blogger-ready, paste directly)
      2. {slug}_preview.html  — full page with CSS for browser preview
      3. {slug}_seo.json      — SEO metadata for reference

    Returns the path to the Blogger-ready file.
    """
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # Build filename from slug or sanitised title
    slug = post.seo.slug if post.seo.slug else re.sub(r"[^a-z0-9]+", "-", post.title.lower()).strip("-")
    date_prefix = datetime.now().strftime("%Y%m%d")
    base_name = f"{date_prefix}_{index:02d}_{slug[:50]}"

    # ── 1. Blogger-ready HTML (body content only) ────
    blogger_file = OUTPUT_DIR / f"{base_name}.html"
    blogger_file.write_text(post.content_html, encoding="utf-8")
    logger.info("Blogger HTML saved: {}", blogger_file)

    # ── 2. Browser preview (full page with styling) ──
    preview_file = OUTPUT_DIR / f"{base_name}_preview.html"
    tags_html = ", ".join(post.seo.tags) if post.seo.tags else ""
    lsi_html = ", ".join(post.seo.lsi_keywords) if post.seo.lsi_keywords else ""

    preview_page = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{post.seo.seo_title or post.title}</title>
  <meta name="description" content="{post.seo.meta_description}">
  <style>
    * {{ margin: 0; padding: 0; box-sizing: border-box; }}
    body {{
      font-family: 'Georgia', 'Times New Roman', serif;
      line-height: 1.8;
      color: #333;
      max-width: 800px;
      margin: 0 auto;
      padding: 2rem 1.5rem;
      background: #fafafa;
    }}
    h1 {{ font-size: 2.2rem; margin-bottom: 0.5rem; color: #1a1a1a; line-height: 1.3; }}
    h2 {{ font-size: 1.5rem; margin: 2rem 0 0.8rem; color: #2c3e50; border-bottom: 2px solid #3498db; padding-bottom: 0.3rem; }}
    h3 {{ font-size: 1.2rem; margin: 1.5rem 0 0.5rem; color: #34495e; }}
    p {{ margin-bottom: 1rem; }}
    a {{ color: #2980b9; text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    blockquote {{
      border-left: 4px solid #3498db;
      padding: 0.8rem 1.2rem;
      margin: 1.5rem 0;
      background: #ecf0f1;
      font-style: italic;
    }}
    ul, ol {{ margin: 1rem 0 1rem 2rem; }}
    li {{ margin-bottom: 0.4rem; }}
    strong {{ color: #2c3e50; }}
    hr {{ border: none; border-top: 1px solid #ddd; margin: 2rem 0; }}
    nav.toc {{
      background: #f0f4f8;
      border: 1px solid #d0d9e3;
      border-radius: 8px;
      padding: 1.2rem 1.5rem;
      margin-bottom: 2rem;
    }}
    nav.toc h3 {{ margin: 0 0 0.8rem; font-size: 1.1rem; }}
    nav.toc ul {{ list-style: none; margin: 0; padding: 0; }}
    nav.toc li {{ margin-bottom: 0.3rem; }}
    .sources {{ background: #f8f9fa; padding: 1.5rem; border-radius: 8px; margin-top: 2rem; }}
    .sources ol {{ margin-left: 1.5rem; }}
    .meta {{ background: #eef2f7; border-radius: 8px; padding: 1rem 1.5rem; margin-bottom: 2rem; font-size: 0.9rem; color: #555; }}
    .meta span {{ display: inline-block; margin-right: 1.5rem; }}
    .seo {{ background: #fff3cd; border: 1px solid #ffc107; border-radius: 8px; padding: 1rem 1.5rem; margin-top: 2rem; font-size: 0.85rem; color: #856404; }}
    .seo h4 {{ margin-bottom: 0.5rem; }}
    .seo p {{ margin-bottom: 0.3rem; }}
  </style>
</head>
<body>
  <h1>{post.title}</h1>
  <div class="meta">
    <span>📂 {post.topic.category}</span>
    <span>📝 {post.word_count} words</span>
    <span>⏱️ {max(1, post.word_count // 200)} min read</span>
  </div>
  {post.content_html}
  <div class="seo">
    <h4>🔍 SEO Debug (preview only — not in Blogger file)</h4>
    <p><strong>SEO Title:</strong> {post.seo.seo_title}</p>
    <p><strong>Meta Desc:</strong> {post.seo.meta_description}</p>
    <p><strong>Slug:</strong> /{post.seo.slug}</p>
    <p><strong>Focus KW:</strong> {post.seo.focus_keyword}</p>
    <p><strong>LSI KWs:</strong> {lsi_html}</p>
    <p><strong>Tags:</strong> {tags_html}</p>
    <p><strong>Flesch Score:</strong> {post.seo.flesch_score}</p>
  </div>
</body>
</html>"""

    preview_file.write_text(preview_page, encoding="utf-8")
    logger.info("Preview HTML saved: {}", preview_file)

    # ── 3. SEO metadata JSON ─────────────────────────
    import json
    seo_file = OUTPUT_DIR / f"{base_name}_seo.json"
    seo_data = {
        "title": post.title,
        "seo_title": post.seo.seo_title,
        "seo_title_variants": post.seo.seo_title_variants,
        "meta_description": post.seo.meta_description,
        "slug": post.seo.slug,
        "focus_keyword": post.seo.focus_keyword,
        "lsi_keywords": post.seo.lsi_keywords,
        "tags": post.seo.tags,
        "category": post.topic.category,
        "word_count": post.word_count,
        "flesch_score": post.seo.flesch_score,
        "avg_sentence_length": post.seo.avg_sentence_length,
        "readability_flag": post.seo.readability_flag,
    }
    seo_file.write_text(json.dumps(seo_data, indent=2, ensure_ascii=False), encoding="utf-8")

    return blogger_file


async def run_pipeline(override_num_posts: int | None = None) -> None:
    """
    Full pipeline: harvest → select → research → write → humanize → SEO → save as HTML.
    Each stage is wrapped in error handling so partial failures don't crash the run.
    """
    from autoblog.modules import database as db
    from autoblog.modules import humanizer
    from autoblog.modules import researcher
    from autoblog.modules import seo_optimizer
    from autoblog.modules import telegram_notifier as notify
    from autoblog.modules import topic_harvester
    from autoblog.modules import topic_selector

    start_time = time.time()
    errors: list[dict] = []

    logger.info("=" * 60)
    logger.info("PIPELINE STARTED (HTML output mode)")
    logger.info("=" * 60)

    await notify.pipeline_started()

    # ── Ensure DB tables exist ───────────────────────
    await db.init_db()

    # ── Step 1: Harvest topics ───────────────────────
    try:
        raw_topics = await topic_harvester.fetch_all_sources()
        logger.info("Harvested {} raw topics", len(raw_topics))
    except Exception as exc:
        logger.error("Harvesting failed: {}", exc)
        await notify.error_alert("topic_harvester", str(exc))
        errors.append({"module": "topic_harvester", "error": str(exc)})
        raw_topics = []

    if not raw_topics:
        logger.warning("No raw topics harvested — aborting pipeline")
        await notify.error_alert("pipeline", "No topics harvested, pipeline aborted")
        return

    # ── Step 2: Select topics ────────────────────────
    try:
        selected = await topic_selector.select(raw_topics, override_num_posts=override_num_posts)
        logger.info("Selected {} topics", len(selected))
        await notify.topics_selected(selected)
    except Exception as exc:
        logger.error("Topic selection failed: {}", exc)
        await notify.error_alert("topic_selector", str(exc))
        errors.append({"module": "topic_selector", "error": str(exc)})
        selected = []

    if not selected:
        logger.warning("No topics selected — aborting pipeline")
        return

    # ── Step 3: Research (concurrent, max 3) ─────────
    try:
        research_results = await researcher.research_all(selected)
        logger.info("Research complete for {} topics", len(research_results))
    except Exception as exc:
        logger.error("Research phase failed: {}", exc)
        await notify.error_alert("researcher", str(exc))
        errors.append({"module": "researcher", "error": str(exc)})
        research_results = []

    if not research_results:
        logger.warning("No research data — aborting pipeline")
        return

    # ── Step 4: Write + Humanize + SEO (sequential for rate limits) ──
    posts: list[SEOOptimizedPost] = []
    for topic, research_data in zip(selected, research_results):
        try:
            # Save topic to DB
            topic_id = await db.save_topic(
                title=topic.title,
                source=topic.source.value,
                category=topic.category,
                score=topic.score,
                raw_url=topic.raw_url,
            )

            # Save research cache
            await db.save_research(
                topic_id=topic_id,
                facts=research_data.facts,
                summary=research_data.summary,
                sources=[s.model_dump() for s in research_data.sources],
            )
            await db.update_topic_status(topic_id, TopicStatus.RESEARCHED)

            # Write blog post
            from autoblog.modules import writer

            blog_post = await writer.write(topic, research_data)

            # Humanize — strip AI patterns, vary structure, add authenticity
            blog_post = await humanizer.humanize(blog_post)

            # SEO optimisation
            seo_post = await seo_optimizer.optimize(blog_post)

            # Save to DB
            post_id = await db.save_post(seo_post, topic_id)
            seo_post.id = post_id
            await db.update_topic_status(topic_id, TopicStatus.WRITTEN)

            await notify.post_written(seo_post)
            posts.append(seo_post)

            logger.info("Post #{} ready: {!r}", len(posts), seo_post.title)

        except Exception as exc:
            logger.error("Write/SEO failed for {!r}: {}", topic.title, exc)
            await notify.error_alert("writer/seo", f"{topic.title}: {exc}")
            errors.append({
                "module": "writer/seo",
                "topic": topic.title,
                "error": str(exc),
            })

    if not posts:
        logger.warning("No posts were written — nothing to save")
        return

    # ── Step 5: Publish & Save ───────────────────────
    from autoblog.modules import blogger_publisher
    
    published_count = 0
    saved_files: list[Path] = []
    
    for i, post in enumerate(posts):
        try:
            # 1. Save HTML copy locally
            filepath = _save_post_as_html(post, index=i + 1)
            saved_files.append(filepath)
            # 2. Publish to Blogger
            if settings.PUBLISH_MODE.upper() == "NOW":
                publish_time = None
                logger.info("Publishing LIVE right now: {!r}", post.title)
            else:
                publish_time = blogger_publisher.schedule_for_next_day(post, offset_index=i)
                logger.info("Publishing/Scheduling {!r} for {}", post.title, publish_time)
            
            result = await blogger_publisher.publish_post(post, publish_time=publish_time)
            
            if result.status == "ERROR":
                raise RuntimeError(f"Blogger API Error: {result.error}")
                
            published_count += 1
            logger.info("Blogger post ID: {} (status: {})", result.post_id, result.status)
            
            if publish_time:
                await notify.post_scheduled(post, publish_time, result)
            else:
                await notify.post_published(post.title, result.post_url, post.seo.tags)
            
        except Exception as exc:
            logger.error("Failed to publish/save {!r}: {}", post.title, exc)
            await notify.error_alert("publishing", f"{post.title}: {exc}")
            errors.append({
                "module": "publishing",
                "topic": post.title,
                "error": str(exc),
            })

    # ── Finalize ─────────────────────────────────────
    duration = time.time() - start_time

    # Log run stats
    await db.save_run_log(
        topics_fetched=len(raw_topics),
        topics_selected=len(selected),
        posts_written=len(posts),
        posts_published=published_count,
        errors=errors,
        duration_seconds=duration,
    )

    await notify.pipeline_complete(
        posts, 
        duration_seconds=duration,
        token_usage=dict(TOKEN_USAGE)
    )

    logger.info("=" * 60)
    logger.info(
        "PIPELINE COMPLETE — {} written, {} published, {} HTML saved, {} errors, {:.1f}s",
        len(posts),
        published_count,
        len(saved_files),
        len(errors),
        duration,
    )
    
    if TOKEN_USAGE:
        total_tokens = sum(TOKEN_USAGE.values())
        logger.info("TOKEN USAGE: {:,} total", total_tokens)
        for step, count in TOKEN_USAGE.items():
            if count > 0:
                logger.info("  • {}: {:,}", step.capitalize(), count)
                
    for f in saved_files:
        logger.info("  📄 {}", f)
    logger.info("=" * 60)


async def retry_failed_drafts(post_id: int | None = None) -> None:
    """Find DRAFT posts in the DB and try publishing them again to Blogger.
       If post_id is specified, only that specific draft is retried.
    """
    from autoblog.modules import database as db
    from autoblog.modules import blogger_publisher
    from autoblog.modules import telegram_notifier as notify
    from autoblog.models.schemas import PostStatus
    from autoblog.models.schemas import SEOOptimizedPost, SEOData, SelectedTopic, ResearchData, TopicSource
    import json
    
    drafts = await db.get_unpublished_posts()
    only_drafts = [p for p in drafts if p.status == PostStatus.DRAFT.value]
    
    if post_id is not None:
        only_drafts = [p for p in only_drafts if p.id == post_id]
    
    if not only_drafts:
        await notify.error_alert("republish", "No failed drafts found matching that criteria to rescue.")
        return
        
    logger.info("Retrying {} failed drafts...", len(only_drafts))
    
    for i, draft in enumerate(only_drafts):
        try:
            dummy_topic = SelectedTopic(title=draft.title, source=TopicSource.GOOGLE_TRENDS, score=1.0)
            dummy_research = ResearchData(topic_title=draft.title)
            
            seo_post = SEOOptimizedPost(
                id=draft.id,
                title=draft.title,
                content_html=draft.content_html,
                word_count=draft.word_count,
                topic=dummy_topic,
                research=dummy_research,
                seo=SEOData(
                    seo_title=draft.title[:69],
                    tags=json.loads(draft.tags) if draft.tags else [],
                    slug=draft.slug or ""
                )
            )
            
            if settings.PUBLISH_MODE.upper() == "NOW":
                publish_time = None
            else:
                publish_time = blogger_publisher.schedule_for_next_day(seo_post, offset_index=i)
                
            result = await blogger_publisher.publish_post(seo_post, publish_time=publish_time)
            
            if result.status == "ERROR":
                raise RuntimeError(f"Blogger API Error: {result.error}")
                
            if publish_time:
                await db.update_post_scheduled(
                    post_id=draft.id,
                    blogger_post_id=result.post_id,
                    blogger_url=result.post_url,
                    scheduled_at=publish_time
                )
                await notify.post_scheduled(seo_post, publish_time, result)
            else:
                await db.update_post_published(post_id=draft.id)
                await notify.post_published(seo_post.title, result.post_url, seo_post.seo.tags)
                
        except Exception as exc:
            logger.error("Failed to republish {!r}: {}", draft.title, exc)
            await notify.error_alert("republish_retry", f"{draft.title}: {exc}")


def main() -> None:
    """CLI entry point."""
    setup_logging()

    parser = argparse.ArgumentParser(
        description="AutoBlog — Autonomous Blogging System",
    )
    parser.add_argument(
        "--run-now",
        action="store_true",
        help="Run the full pipeline once immediately (don't start scheduler)",
    )
    args = parser.parse_args()

    if args.run_now:
        logger.info("Running pipeline once (--run-now)")
        asyncio.run(run_pipeline())
    else:
        logger.info("Starting scheduler for daily runs")
        from autoblog.scheduler import start

        start()


if __name__ == "__main__":
    main()
