"""
Database layer — async SQLAlchemy ORM with SQLite (default) or Postgres.

Provides:
  • Declarative table models (topics, blog_posts, research_cache, run_logs)
  • Async session factory
  • CRUD helpers used by every other module
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any, Optional, Sequence

from loguru import logger
from rapidfuzz import fuzz
from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
    select,
)
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, relationship

from autoblog.config import settings
from autoblog.models.schemas import (
    PostStatus,
    SEOOptimizedPost,
    TopicStatus,
)


# ──────────────────────────────────────────────
# Base & engine
# ──────────────────────────────────────────────

class Base(DeclarativeBase):
    pass


engine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,
    future=True,
)

async_session_factory = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def init_db() -> None:
    """Create all tables if they don't exist."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("Database tables ensured ({})", settings.DATABASE_URL)


# ──────────────────────────────────────────────
# ORM Models
# ──────────────────────────────────────────────

class TopicRow(Base):
    __tablename__ = "topics"

    id: int = Column(Integer, primary_key=True, autoincrement=True)
    title: str = Column(String(500), nullable=False, index=True)
    source: str = Column(String(50), nullable=False)
    category: str = Column(String(100), default="General")
    score: float = Column(Float, default=0.0)
    raw_url: str | None = Column(Text, nullable=True)
    status: str = Column(
        String(20),
        default=TopicStatus.PENDING.value,
        index=True,
    )
    created_at: datetime = Column(DateTime, default=func.now())
    updated_at: datetime = Column(DateTime, default=func.now(), onupdate=func.now())

    # relationships
    blog_post = relationship("BlogPostRow", back_populates="topic", uselist=False)
    research = relationship("ResearchCacheRow", back_populates="topic", uselist=False)


class BlogPostRow(Base):
    __tablename__ = "blog_posts"

    id: int = Column(Integer, primary_key=True, autoincrement=True)
    topic_id: int = Column(Integer, ForeignKey("topics.id"), nullable=False)
    title: str = Column(String(500), nullable=False)
    slug: str = Column(String(200), nullable=True)
    content_html: str = Column(Text, nullable=False)
    word_count: int = Column(Integer, default=0)
    meta_description: str | None = Column(Text, nullable=True)
    focus_keyword: str | None = Column(String(200), nullable=True)
    tags: str = Column(Text, default="[]")  # JSON array
    blogger_post_id: str | None = Column(String(100), nullable=True)
    blogger_url: str | None = Column(Text, nullable=True)
    scheduled_at: datetime | None = Column(DateTime, nullable=True)
    published_at: datetime | None = Column(DateTime, nullable=True)
    status: str = Column(String(20), default=PostStatus.DRAFT.value, index=True)
    created_at: datetime = Column(DateTime, default=func.now())

    topic = relationship("TopicRow", back_populates="blog_post")


class ResearchCacheRow(Base):
    __tablename__ = "research_cache"

    id: int = Column(Integer, primary_key=True, autoincrement=True)
    topic_id: int = Column(Integer, ForeignKey("topics.id"), nullable=False)
    facts: str = Column(Text, default="[]")    # JSON
    summary: str = Column(Text, default="")
    sources: str = Column(Text, default="[]")  # JSON
    created_at: datetime = Column(DateTime, default=func.now())

    topic = relationship("TopicRow", back_populates="research")


class RunLogRow(Base):
    __tablename__ = "run_logs"

    id: int = Column(Integer, primary_key=True, autoincrement=True)
    run_date: datetime = Column(DateTime, default=func.now())
    topics_fetched: int = Column(Integer, default=0)
    topics_selected: int = Column(Integer, default=0)
    posts_written: int = Column(Integer, default=0)
    posts_published: int = Column(Integer, default=0)
    errors: str = Column(Text, default="[]")  # JSON
    duration_seconds: float = Column(Float, default=0.0)


# ──────────────────────────────────────────────
# CRUD helpers
# ──────────────────────────────────────────────

async def save_topic(title: str, source: str, category: str, score: float,
                     raw_url: str | None = None) -> int:
    """Insert a topic row and return its id."""
    async with async_session_factory() as session:
        row = TopicRow(
            title=title,
            source=source,
            category=category,
            score=score,
            raw_url=raw_url,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        logger.debug("Saved topic id={} title={!r}", row.id, title)
        return row.id


async def update_topic_status(topic_id: int, status: TopicStatus) -> None:
    """Update the status column of a topic."""
    async with async_session_factory() as session:
        result = await session.execute(
            select(TopicRow).where(TopicRow.id == topic_id)
        )
        row = result.scalar_one_or_none()
        if row:
            row.status = status.value
            await session.commit()


async def save_post(post: SEOOptimizedPost, topic_id: int) -> int:
    """Persist a fully-written, SEO-optimised post."""
    async with async_session_factory() as session:
        row = BlogPostRow(
            topic_id=topic_id,
            title=post.title,
            slug=post.seo.slug,
            content_html=post.content_html,
            word_count=post.word_count,
            meta_description=post.seo.meta_description,
            focus_keyword=post.seo.focus_keyword,
            tags=json.dumps(post.seo.tags),
            status=PostStatus.DRAFT.value,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        logger.info("Saved blog_post id={} title={!r}", row.id, post.title)
        return row.id


async def update_post_scheduled(
    post_id: int,
    blogger_post_id: str,
    blogger_url: str,
    scheduled_at: datetime,
) -> None:
    """Mark a post as scheduled on Blogger."""
    async with async_session_factory() as session:
        result = await session.execute(
            select(BlogPostRow).where(BlogPostRow.id == post_id)
        )
        row = result.scalar_one_or_none()
        if row:
            row.blogger_post_id = blogger_post_id
            row.blogger_url = blogger_url
            row.scheduled_at = scheduled_at
            row.status = PostStatus.SCHEDULED.value
            await session.commit()


async def update_post_published(post_id: int) -> None:
    """Mark a post as live/published."""
    async with async_session_factory() as session:
        result = await session.execute(
            select(BlogPostRow).where(BlogPostRow.id == post_id)
        )
        row = result.scalar_one_or_none()
        if row:
            row.status = PostStatus.PUBLISHED.value
            row.published_at = datetime.utcnow()
            await session.commit()


async def save_research(topic_id: int, facts: list[str], summary: str,
                        sources: list[dict]) -> int:
    """Cache research results for a topic."""
    async with async_session_factory() as session:
        row = ResearchCacheRow(
            topic_id=topic_id,
            facts=json.dumps(facts),
            summary=summary,
            sources=json.dumps(sources),
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return row.id


async def save_run_log(
    topics_fetched: int,
    topics_selected: int,
    posts_written: int,
    posts_published: int,
    errors: list[dict],
    duration_seconds: float,
) -> int:
    """Log a pipeline run."""
    async with async_session_factory() as session:
        row = RunLogRow(
            topics_fetched=topics_fetched,
            topics_selected=topics_selected,
            posts_written=posts_written,
            posts_published=posts_published,
            errors=json.dumps(errors),
            duration_seconds=duration_seconds,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return row.id


# ──────────────────────────────────────────────
# Query helpers
# ──────────────────────────────────────────────

async def get_unpublished_posts() -> Sequence[BlogPostRow]:
    """Return posts with status DRAFT or SCHEDULED (not yet live)."""
    async with async_session_factory() as session:
        result = await session.execute(
            select(BlogPostRow).where(
                BlogPostRow.status.in_([
                    PostStatus.DRAFT.value,
                    PostStatus.SCHEDULED.value,
                ])
            )
        )
        return result.scalars().all()


async def is_topic_duplicate(title: str, days: int = 30, threshold: int = 85) -> bool:
    """
    Check whether a similar topic was already processed in the last `days` days.
    Uses rapidfuzz fuzzy matching against stored titles.
    """
    cutoff = datetime.utcnow() - timedelta(days=days)
    async with async_session_factory() as session:
        result = await session.execute(
            select(TopicRow.title).where(TopicRow.created_at >= cutoff)
        )
        existing_titles: list[str] = [r[0] for r in result.all()]

    for existing in existing_titles:
        if fuzz.token_sort_ratio(title.lower(), existing.lower()) >= threshold:
            logger.debug("Duplicate detected: {!r} ≈ {!r}", title, existing)
            return True
    return False


async def get_scheduled_posts_due() -> Sequence[BlogPostRow]:
    """Posts scheduled in the past that should now be live."""
    now = datetime.utcnow()
    async with async_session_factory() as session:
        result = await session.execute(
            select(BlogPostRow).where(
                BlogPostRow.status == PostStatus.SCHEDULED.value,
                BlogPostRow.scheduled_at <= now,
            )
        )
        return result.scalars().all()


async def get_run_stats(days: int = 7) -> dict[str, Any]:
    """Aggregate stats for the last N days of pipeline runs."""
    cutoff = datetime.utcnow() - timedelta(days=days)
    async with async_session_factory() as session:
        result = await session.execute(
            select(RunLogRow).where(RunLogRow.run_date >= cutoff)
        )
        rows = result.scalars().all()

    total_topics = sum(r.topics_selected for r in rows)
    total_posts = sum(r.posts_written for r in rows)
    total_published = sum(r.posts_published for r in rows)
    total_errors = sum(len(json.loads(r.errors)) for r in rows)

    return {
        "runs": len(rows),
        "total_topics_selected": total_topics,
        "total_posts_written": total_posts,
        "total_posts_published": total_published,
        "total_errors": total_errors,
        "avg_duration_seconds": (
            sum(r.duration_seconds for r in rows) / len(rows) if rows else 0
        ),
    }

async def get_recent_errors(days: int = 7) -> list[dict]:
    """Get the list of errors from recent run logs."""
    cutoff = datetime.utcnow() - timedelta(days=days)
    async with async_session_factory() as session:
        result = await session.execute(
            select(RunLogRow.errors).where(RunLogRow.run_date >= cutoff).order_by(RunLogRow.run_date.desc())
        )
        rows = result.scalars().all()

    all_errors = []
    for error_str in rows:
        if error_str and error_str != "[]":
            try:
                err_list = json.loads(error_str)
                all_errors.extend(err_list)
            except Exception:
                pass
    return all_errors
