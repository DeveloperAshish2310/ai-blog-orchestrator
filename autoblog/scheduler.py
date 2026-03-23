"""
Scheduler — APScheduler-based job runner for daily pipeline automation.

Jobs:
  1. run_pipeline       — daily at configurable time (default 23:00 IST)
  2. verify_published   — daily at 09:00 IST
  3. health_check       — every 6 hours

Uses AsyncIOScheduler with SQLAlchemy job store for persistence.
All times are in Asia/Kolkata (IST).
"""

from __future__ import annotations

import pytz
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from loguru import logger

from autoblog.config import settings

IST = pytz.timezone("Asia/Kolkata")


def _get_job_store_url() -> str:
    """
    APScheduler's SQLAlchemy job store needs a synchronous DB URL.
    Convert async URL to sync for the job store only.
    """
    url = settings.DATABASE_URL
    if "aiosqlite" in url:
        url = url.replace("sqlite+aiosqlite", "sqlite")
    elif "asyncpg" in url:
        url = url.replace("postgresql+asyncpg", "postgresql")
    return url


def create_scheduler() -> AsyncIOScheduler:
    """Build and configure the scheduler (does NOT start it)."""

    jobstores = {
        "default": SQLAlchemyJobStore(url=_get_job_store_url()),
    }

    scheduler = AsyncIOScheduler(
        jobstores=jobstores,
        timezone=IST,
    )

    # Parse configured times
    run_h, run_m = map(int, settings.PIPELINE_RUN_TIME.split(":"))

    # ── JOB 1: Daily pipeline run ────────────────────
    async def _job_run_pipeline():
        """Wrapper that imports and runs the pipeline (avoids circular imports)."""
        from autoblog.main import run_pipeline
        await run_pipeline()

    scheduler.add_job(
        _job_run_pipeline,
        trigger="cron",
        hour=run_h,
        minute=run_m,
        id="daily_pipeline",
        name="Daily Pipeline Run",
        replace_existing=True,
        misfire_grace_time=3600,
    )
    logger.info("Scheduled daily_pipeline at {:02d}:{:02d} IST", run_h, run_m)

    # ── JOB 2: Verify published posts ────────────────
    async def _job_verify_published():
        """Check scheduled posts that should now be live."""
        from autoblog.modules import database as db
        from autoblog.modules import blogger_publisher as blogger
        from autoblog.modules import telegram_notifier as notify
        import json

        try:
            posts = await db.get_scheduled_posts_due()
            for post_row in posts:
                if post_row.blogger_post_id:
                    is_live = await blogger.verify_post_live(post_row.blogger_post_id)
                    if is_live:
                        await db.update_post_published(post_row.id)
                        tags = json.loads(post_row.tags) if post_row.tags else []
                        await notify.post_published(
                            post_row.title,
                            post_row.blogger_url or "",
                            tags,
                        )
                        logger.info("Verified LIVE: {!r}", post_row.title)
        except Exception as exc:
            logger.error("Verify-published job failed: {}", exc)
            await notify.error_alert("verify_published", str(exc))

    scheduler.add_job(
        _job_verify_published,
        trigger="cron",
        hour=9,
        minute=0,
        id="verify_published",
        name="Verify Published Posts",
        replace_existing=True,
        misfire_grace_time=3600,
    )
    logger.info("Scheduled verify_published at 09:00 IST")

    # ── JOB 3: Health check ──────────────────────────
    async def _job_health_check():
        """Ping Blogger API and DB to verify connectivity."""
        from autoblog.modules import blogger_publisher as blogger
        from autoblog.modules import database as db

        try:
            blog_info = await blogger.get_blog_info()
            logger.info("Health check — Blogger: {}", blog_info.get("status"))

            stats = await db.get_run_stats(days=1)
            logger.info("Health check — DB stats (24h): {}", stats)
        except Exception as exc:
            logger.error("Health check failed: {}", exc)

    scheduler.add_job(
        _job_health_check,
        trigger="interval",
        hours=6,
        id="health_check",
        name="Health Check",
        replace_existing=True,
        misfire_grace_time=1800,
    )
    logger.info("Scheduled health_check every 6 hours")

    return scheduler


def start() -> None:
    """Create, start the scheduler, and block."""
    import asyncio

    scheduler = create_scheduler()
    scheduler.start()
    logger.info("Scheduler running. Press Ctrl+C to exit.")

    try:
        asyncio.get_event_loop().run_forever()
    except (KeyboardInterrupt, SystemExit):
        scheduler.shutdown()
        logger.info("Scheduler shut down cleanly")
