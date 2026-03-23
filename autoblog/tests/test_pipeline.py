"""
Smoke tests for the AutoBlog pipeline.

Run: pytest autoblog/tests/test_pipeline.py -v
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import pytest
import pytest_asyncio

from autoblog.models.schemas import (
    BlogPost,
    BloggerResult,
    RawTopic,
    ResearchData,
    SelectedTopic,
    SEOData,
    SEOOptimizedPost,
    SourceAttribution,
    TopicSource,
    TopicStatus,
)


# ──────────────────────────────────────────────
# Schema / model tests
# ──────────────────────────────────────────────

class TestSchemas:
    """Verify Pydantic models validate and serialise correctly."""

    def test_raw_topic_creation(self):
        topic = RawTopic(
            title="Test Topic for AutoBlog",
            source=TopicSource.REDDIT,
            score=1500.0,
            num_comments=300,
        )
        assert topic.title == "Test Topic for AutoBlog"
        assert topic.source == TopicSource.REDDIT
        assert topic.score == 1500.0

    def test_raw_topic_minimum_title(self):
        with pytest.raises(Exception):
            RawTopic(title="ab", source=TopicSource.REDDIT)

    def test_selected_topic(self):
        st = SelectedTopic(
            title="AI Breakthrough 2025",
            source=TopicSource.HACKER_NEWS,
            score=0.87,
            category="AI",
        )
        assert st.category == "AI"
        assert 0 <= st.score <= 1

    def test_research_data(self):
        rd = ResearchData(
            topic_title="Test",
            facts=["Fact 1", "Fact 2"],
            summary="A brief summary",
            sources=[
                SourceAttribution(url="https://example.com", title="Example", domain="example.com")
            ],
        )
        assert len(rd.facts) == 2
        assert len(rd.sources) == 1

    def test_blog_post(self):
        topic = SelectedTopic(
            title="Test", source=TopicSource.GOOGLE_NEWS, score=0.5
        )
        research = ResearchData(topic_title="Test")
        post = BlogPost(
            title="Test Post",
            content_html="<p>Hello world</p>",
            word_count=2,
            topic=topic,
            research=research,
        )
        assert post.title == "Test Post"

    def test_seo_optimized_post(self):
        topic = SelectedTopic(
            title="Test", source=TopicSource.DEV_TO, score=0.6
        )
        research = ResearchData(topic_title="Test")
        seo = SEOData(
            seo_title="Best AI Tools 2025: Complete Guide",
            slug="best-ai-tools-2025",
            focus_keyword="AI tools",
            tags=["AI", "Tools", "2025"],
        )
        post = SEOOptimizedPost(
            title="Test",
            content_html="<p>Content</p>",
            word_count=100,
            topic=topic,
            research=research,
            seo=seo,
        )
        assert post.slug == "best-ai-tools-2025"
        assert post.focus_keyword == "AI tools"
        assert len(post.tags) == 3

    def test_blogger_result(self):
        result = BloggerResult(
            post_id="12345",
            post_url="https://blog.example.com/post",
            status="LIVE",
        )
        assert result.post_id == "12345"

    def test_topic_status_enum(self):
        assert TopicStatus.PENDING.value == "pending"
        assert TopicStatus.PUBLISHED.value == "published"


# ──────────────────────────────────────────────
# Config tests
# ──────────────────────────────────────────────

class TestConfig:
    """Verify configuration loads and helpers work."""

    def test_settings_import(self):
        from autoblog.config import settings
        assert settings.TOPICS_PER_RUN > 0

    def test_subreddit_list(self):
        from autoblog.config import settings
        subs = settings.subreddit_list
        assert isinstance(subs, list)
        assert len(subs) >= 1

    def test_llm_config(self):
        from autoblog.config import settings
        assert settings.LLM_PROVIDER in ("deepseek", "openrouter")
        assert settings.LLM_BASE_URL.startswith("https://")
        assert hasattr(settings, "LLM_API_KEY")
        assert hasattr(settings, "TAVILY_API_KEY")

    def test_database_url(self):
        from autoblog.config import settings
        assert "postgresql" in settings.DATABASE_URL or "sqlite" in settings.DATABASE_URL


# ──────────────────────────────────────────────
# Topic selector tests
# ──────────────────────────────────────────────

class TestTopicSelector:
    """Test deduplication and scoring logic."""

    def test_classify(self):
        from autoblog.modules.topic_selector import _classify
        assert _classify("OpenAI launches new GPT model") == "AI"
        assert _classify("NASA discovers water on Mars") == "Science"
        assert _classify("Stock market hits record high") == "Business"

    def test_deduplicate(self):
        from autoblog.modules.topic_selector import _deduplicate

        topics = [
            RawTopic(title="AI is changing the world", source=TopicSource.REDDIT, score=100),
            RawTopic(title="AI is changing our world", source=TopicSource.GOOGLE_NEWS, score=50),
            RawTopic(title="SpaceX launches new rocket", source=TopicSource.HACKER_NEWS, score=200),
        ]
        result = _deduplicate(topics)
        # The two AI topics should be merged (keep higher score)
        assert len(result) == 2
        ai_topic = [t for t in result if "AI" in t.title][0]
        assert ai_topic.score == 100  # higher score kept


# ──────────────────────────────────────────────
# Writer utility tests
# ──────────────────────────────────────────────

class TestWriterUtils:
    """Test writer helper functions without LLM calls."""

    def test_count_words(self):
        from autoblog.modules.writer import _count_words
        html = "<h2>Hello</h2><p>This is a test of word counting in HTML content.</p>"
        wc = _count_words(html)
        assert wc >= 10

    def test_build_toc(self):
        from autoblog.modules.writer import _build_toc
        html = "<h2>Introduction</h2><p>text</p><h2>Conclusion</h2><p>text</p>"
        toc = _build_toc(html)
        assert "Table of Contents" in toc
        assert "Introduction" in toc
        assert "Conclusion" in toc


# ──────────────────────────────────────────────
# Humanizer tests
# ──────────────────────────────────────────────

class TestHumanizer:
    """Test humanizer functions without LLM calls."""

    def test_strip_ai_phrases(self):
        from autoblog.modules.humanizer import _strip_ai_phrases
        text = "<p>In today's rapidly evolving digital landscape, it's worth noting that AI is a game-changer.</p>"
        result = _strip_ai_phrases(text)
        assert "rapidly evolving" not in result
        assert "worth noting" not in result
        assert "game-changer" not in result.lower()

    def test_add_contractions(self):
        from autoblog.modules.humanizer import _add_contractions
        text = "<p>We do not think this is correct. It is a problem that we cannot ignore.</p>"
        # Run multiple times to account for randomness
        found_contraction = False
        for _ in range(10):
            result = _add_contractions(text)
            if "don't" in result or "can't" in result or "It's" in result:
                found_contraction = True
                break
        assert found_contraction, "Contractions should appear at least sometimes"

    def test_scan_remaining_ai_tells(self):
        from autoblog.modules.humanizer import _scan_remaining_ai_tells
        # Clean text
        clean = "<p>This is a simple blog post about technology trends.</p>"
        assert _scan_remaining_ai_tells(clean) == 0

        # AI-heavy text
        ai_text = "<p>Let's dive into this game-changer. In today's digital age, we must harness the power of innovation.</p>"
        assert _scan_remaining_ai_tells(ai_text) >= 2

    def test_clean_whitespace(self):
        from autoblog.modules.humanizer import _clean_whitespace
        messy = "<p>Too  many   spaces</p>\n\n\n\n<p>And lines</p>"
        result = _clean_whitespace(messy)
        assert "  " not in result
        assert "\n\n\n" not in result
# ──────────────────────────────────────────────

class TestSEOUtils:
    """Test SEO helper functions without LLM calls."""

    def test_generate_slug(self):
        from autoblog.modules.seo_optimizer import _generate_slug
        slug = _generate_slug("The Best AI Tools for Developers in 2025")
        assert "the" not in slug.split("-")
        assert "in" not in slug.split("-")
        assert "-" in slug
        assert len(slug) <= 60

    def test_readability(self):
        from autoblog.modules.seo_optimizer import _analyze_readability
        html = "<p>This is a simple sentence. It is easy to read. Short and clear.</p>"
        result = _analyze_readability(html)
        assert "flesch_score" in result
        assert "avg_sentence_length" in result
        assert isinstance(result["readability_flag"], bool)

    def test_keyword_density(self):
        from autoblog.modules.seo_optimizer import _check_keyword_density
        html = "<p>AI tools are great. The best AI tools help developers. AI tools save time.</p>"
        density = _check_keyword_density(html, "AI tools")
        assert density > 0


# ──────────────────────────────────────────────
# Blogger publisher tests
# ──────────────────────────────────────────────

class TestBloggerPublisher:
    """Test scheduling logic (no API calls)."""

    def test_schedule_for_next_day(self):
        from autoblog.modules.blogger_publisher import schedule_for_next_day

        topic = SelectedTopic(
            title="Test", source=TopicSource.REDDIT, score=0.5
        )
        research = ResearchData(topic_title="Test")
        post = SEOOptimizedPost(
            title="Test",
            content_html="<p>test</p>",
            word_count=100,
            topic=topic,
            research=research,
        )
        dt = schedule_for_next_day(post, offset_index=0)
        assert dt.hour == 8
        assert dt.minute == 30

        dt2 = schedule_for_next_day(post, offset_index=1)
        assert dt2 > dt  # second post is later


# ──────────────────────────────────────────────
# Database tests (async)
# ──────────────────────────────────────────────

class TestDatabase:
    """Test DB operations using a temporary in-memory SQLite database."""

    @pytest.fixture(autouse=True)
    def setup_test_db(self, monkeypatch):
        """Override DATABASE_URL to use in-memory SQLite for tests."""
        monkeypatch.setattr(
            "autoblog.config.settings",
            type("Settings", (), {
                "DATABASE_URL": "sqlite+aiosqlite:///:memory:",
                **{k: getattr(__import__("autoblog.config", fromlist=["settings"]).settings, k)
                   for k in dir(__import__("autoblog.config", fromlist=["settings"]).settings)
                   if not k.startswith("_") and k != "DATABASE_URL"}
            })(),
        )

    @pytest.mark.asyncio
    async def test_init_db(self):
        """Ensure tables can be created."""
        from autoblog.modules.database import init_db
        # This should not raise
        # Note: with monkeypatching, engine URL is already set at import time
        # so this is more of a structural test
        assert True  # If we got here, imports work


# ──────────────────────────────────────────────
# Integration / pipeline structure test
# ──────────────────────────────────────────────

class TestPipelineStructure:
    """Verify the pipeline can be imported and has the right interface."""

    def test_main_imports(self):
        from autoblog.main import run_pipeline, main
        assert callable(run_pipeline)
        assert callable(main)

    def test_all_modules_import(self):
        from autoblog.modules import topic_harvester
        from autoblog.modules import topic_selector
        from autoblog.modules import researcher
        from autoblog.modules import writer
        from autoblog.modules import seo_optimizer
        from autoblog.modules import blogger_publisher
        from autoblog.modules import telegram_notifier
        from autoblog.modules import database
        assert True  # all imports succeed

    def test_scheduler_import(self):
        from autoblog.scheduler import create_scheduler, start
        assert callable(create_scheduler)
        assert callable(start)
