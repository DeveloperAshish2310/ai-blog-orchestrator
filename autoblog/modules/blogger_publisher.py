"""
Blogger Publisher — publishes posts to Google Blogger API v3.

Uses OAuth2 Desktop (installed app) credentials.
First run opens a browser for one-time consent → saves token.json.
After that, uses the saved refresh token (never expires).

Also provides:
  - schedule_for_next_day()  → calculate publish slot
  - verify_post_live()       → check if post is published
  - get_blog_info()          → health check
  - test_connection()        → CLI test command
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timedelta
from pathlib import Path

import pytz
from loguru import logger
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from autoblog.config import settings
from autoblog.models.schemas import BloggerResult, SEOOptimizedPost

IST = pytz.timezone("Asia/Kolkata")

# Path to save OAuth2 token after first consent
TOKEN_PATH = Path("autoblog/credentials/token.json")
SCOPES = ["https://www.googleapis.com/auth/blogger"]


# ──────────────────────────────────────────────
# OAuth2 Authentication (Installed App / Desktop)
# ──────────────────────────────────────────────

def _get_credentials():
    """
    Get OAuth2 credentials for the Blogger API.
    - First run: opens browser for Google consent → saves token.json
    - Subsequent runs: loads from token.json (refresh token never expires)
    """
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    creds = None
    creds_path = Path(settings.GOOGLE_SERVICE_ACCOUNT_JSON)

    # Load existing token
    if TOKEN_PATH.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)

    # Refresh or create new credentials
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            logger.info("Refreshing expired OAuth2 token...")
            creds.refresh(Request())
        else:
            if not creds_path.exists():
                raise FileNotFoundError(
                    f"OAuth2 credentials not found at {creds_path}. "
                    "Download from Google Cloud Console → APIs & Services → Credentials → OAuth 2.0 Client IDs"
                )
            logger.info("Starting local web server on port 8080 for OAuth2 consent...")
            
            # Allow insecure HTTP transport for localhost redirects
            os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"
            
            from google_auth_oauthlib.flow import InstalledAppFlow
            
            flow = InstalledAppFlow.from_client_secrets_file(
                str(creds_path),
                scopes=SCOPES,
            )
            
            # This automatically opens your browser, listens on port 8080, 
            # and automatically captures the authorization code.
            creds = flow.run_local_server(port=8080)

        # Save the token for next time
        TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
        TOKEN_PATH.write_text(creds.to_json())
        logger.info("OAuth2 token saved to {}", TOKEN_PATH)

    return creds


def _get_blogger_service():
    """Build an authenticated Blogger API v3 service."""
    from googleapiclient.discovery import build

    creds = _get_credentials()
    return build("blogger", "v3", credentials=creds)


# ──────────────────────────────────────────────
# Scheduling logic
# ──────────────────────────────────────────────

def schedule_for_next_day(post: SEOOptimizedPost, offset_index: int = 0) -> datetime:
    """
    Calculate the publish datetime for a post.
    Posts are spaced PUBLISH_INTERVAL_MINUTES apart, starting at PUBLISH_START_TIME IST.
    """
    # Parse start time
    h, m = map(int, settings.PUBLISH_START_TIME.split(":"))
    interval = settings.PUBLISH_INTERVAL_MINUTES

    # Tomorrow at start time + offset
    tomorrow = datetime.now(IST) + timedelta(days=1)
    base = tomorrow.replace(hour=h, minute=m, second=0, microsecond=0)
    publish_time = base + timedelta(minutes=interval * offset_index)

    return publish_time


# ──────────────────────────────────────────────
# Publish post
# ──────────────────────────────────────────────

@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=2, min=5, max=30),
    retry=retry_if_exception_type(Exception),
    reraise=True,
)
async def publish_post(
    post: SEOOptimizedPost,
    publish_time: datetime | None = None,
) -> BloggerResult:
    """
    Publish a post to Blogger. If publish_time is provided, schedule it.
    """
    def _publish():
        service = _get_blogger_service()
        blog_id = settings.BLOGGER_BLOG_ID

        body = {
            "kind": "blogger#post",
            "title": post.seo.seo_title or post.title,
            "content": post.content_html,
            "labels": post.seo.tags,
        }

        if publish_time:
            # Schedule for future — use insert with isDraft=True, then publish
            body["published"] = publish_time.isoformat()
            body["status"] = "SCHEDULED"

        try:
            result = service.posts().insert(
                blogId=blog_id,
                body=body,
                isDraft=bool(publish_time),
            ).execute()

            # If scheduled, publish at the right time
            if publish_time and result.get("id"):
                service.posts().publish(
                    blogId=blog_id,
                    postId=result["id"],
                    publishDate=publish_time.isoformat(),
                ).execute()

            return BloggerResult(
                post_id=result.get("id", ""),
                post_url=result.get("url", ""),
                status=result.get("status", "UNKNOWN"),
                published_at=result.get("published"),
            )

        except Exception as exc:
            error_msg = str(exc)
            logger.error("Blogger API error: {}", error_msg)
            return BloggerResult(
                post_id="",
                post_url="",
                status="ERROR",
                error=error_msg,
            )

    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _publish)


# ──────────────────────────────────────────────
# Health check / verification
# ──────────────────────────────────────────────

async def get_blog_info() -> dict:
    """Fetch blog metadata as a health check."""
    def _fetch():
        service = _get_blogger_service()
        blog = service.blogs().get(blogId=settings.BLOGGER_BLOG_ID).execute()
        return {
            "status": "OK",
            "name": blog.get("name", ""),
            "url": blog.get("url", ""),
            "posts_count": blog.get("posts", {}).get("totalItems", 0),
            "updated": blog.get("updated", ""),
        }

    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _fetch)


async def verify_post_live(post_id: str) -> bool:
    """Check if a specific post is live (published)."""
    def _check():
        service = _get_blogger_service()
        try:
            post = service.posts().get(
                blogId=settings.BLOGGER_BLOG_ID,
                postId=post_id,
            ).execute()
            return post.get("status", "").upper() == "LIVE"
        except Exception:
            return False

    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _check)


# ──────────────────────────────────────────────
# Test connection (CLI command)
# ──────────────────────────────────────────────

async def test_connection() -> None:
    """
    Test the Blogger API connection:
      1. Authenticate (opens browser on first run)
      2. Fetch blog info
      3. Print results

    Run via: python -m autoblog.modules.blogger_publisher
    """
    print("=" * 50)
    print("[TEST] Blogger API Connection")
    print("=" * 50)

    # Step 1: Auth
    print("\n1. Authenticating...")
    try:
        service = _get_blogger_service()
        print("   [OK] Authentication successful!")
        if TOKEN_PATH.exists():
            print(f"   Token saved at: {TOKEN_PATH}")
    except Exception as exc:
        print(f"   [FAIL] Authentication failed: {exc}")
        return

    # Step 2: Fetch blog info
    print("\n2. Fetching blog info...")
    try:
        blog_id = settings.BLOGGER_BLOG_ID
        if not blog_id:
            print("   [FAIL] BLOGGER_BLOG_ID not set in .env")
            return

        blog = service.blogs().get(blogId=blog_id).execute()
        print(f"   [OK] Blog found!")
        print(f"   Name:    {blog.get('name', 'N/A')}")
        print(f"   URL:     {blog.get('url', 'N/A')}")
        print(f"   Posts:   {blog.get('posts', {}).get('totalItems', 0)}")
        print(f"   Updated: {blog.get('updated', 'N/A')}")
    except Exception as exc:
        print(f"   [FAIL] Failed to fetch blog: {exc}")
        return

    # Step 3: List recent posts
    print("\n3. Fetching recent posts...")
    try:
        posts = service.posts().list(
            blogId=blog_id,
            maxResults=5,
            status=["LIVE", "DRAFT", "SCHEDULED"],
        ).execute()

        items = posts.get("items", [])
        if items:
            for p in items:
                status = p.get("status", "?")
                title = p.get("title", "Untitled")[:50]
                print(f"   - [{status}] {title}")
        else:
            print("   (no posts found)")
    except Exception as exc:
        print(f"   [WARN] Could not list posts: {exc}")

    print("\n" + "=" * 50)
    print("[OK] Blogger connection test complete!")
    print("=" * 50)


# ──────────────────────────────────────────────
# CLI entry point
# ──────────────────────────────────────────────

if __name__ == "__main__":
    from autoblog.config import setup_logging
    setup_logging()
    asyncio.run(test_connection())
