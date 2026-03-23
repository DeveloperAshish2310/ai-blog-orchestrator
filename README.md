# 🤖 AutoBlog — Autonomous Blogging System

A fully autonomous, production-grade blogging system that harvests trending topics,
researches them, writes SEO-optimised blog posts via LLM, and saves Blogger-ready
HTML — with content humanization and Telegram notifications at every step.

---

## ✨ Features

| Module | What it does |
|---|---|
| **Topic Harvester** | Scrapes Reddit, Google Trends, Google News, Hacker News, Dev.to concurrently |
| **Topic Selector** | Fuzzy deduplication, composite scoring, DB-aware filtering, random sampling |
| **Researcher** | Tavily web search → content extraction → LLM fact extraction → summary |
| **Writer** | Structured LLM pipeline: outline → draft → quality check → HTML cleanup |
| **Humanizer** | Strips 100+ AI phrases, adds contractions, LLM rewrite pass, authenticity scan |
| **SEO Optimizer** | Title, meta, slug, keywords, tags, readability — all via LLM |
| **Telegram Notifier** | Real-time alerts for every pipeline stage |
| **Scheduler** | APScheduler with SQLAlchemy persistence, daily runs |

---

## 🏗️ Project Structure

```
auto_blogger/
├── autoblog/
│   ├── main.py                    # Entry point + orchestrator
│   ├── config.py                  # Env vars + pydantic-settings
│   ├── scheduler.py               # APScheduler job runner
│   ├── modules/
│   │   ├── topic_harvester.py     # Concurrent topic fetcher (5 sources)
│   │   ├── topic_selector.py      # Score, dedup, select
│   │   ├── researcher.py          # Tavily search + LLM research
│   │   ├── writer.py              # Blog post writer (LLM)
│   │   ├── humanizer.py           # AI-detect removal + human rewrite
│   │   ├── seo_optimizer.py       # SEO metadata generator
│   │   ├── blogger_publisher.py   # Blogger API integration
│   │   ├── telegram_notifier.py   # Telegram notifications
│   │   └── database.py            # SQLAlchemy ORM + CRUD (PostgreSQL)
│   ├── models/
│   │   └── schemas.py             # Pydantic models
│   ├── credentials/
│   │   └── service_account.json   # Google OAuth2 credentials
│   └── tests/
│       └── test_pipeline.py       # Smoke tests (28 tests)
├── output/                        # Generated posts go here
│   ├── {date}_{slug}.html         # Blogger-ready body HTML
│   ├── {date}_{slug}_preview.html # Full page preview (open in browser)
│   └── {date}_{slug}_seo.json     # SEO metadata
├── requirements.txt
├── .env.example
├── Dockerfile
└── README.md
```

---

## 🚀 Quick Start

### 1. Clone & Setup Virtual Environment

```bash
git clone <repo-url>
cd auto_blogger
python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate     # Linux/Mac
pip install -r requirements.txt
```

### 2. Configure Environment

```bash
cp .env.example .env
# Edit .env with your API keys
```

### 3. Start PostgreSQL (Docker)

```bash
docker run -d \
  --name postgres \
  -e POSTGRES_USER=n8n \
  -e POSTGRES_PASSWORD=strongpassword \
  -e POSTGRES_DB=n8n \
  -p 5432:5432 \
  postgres:16
```

### 4. Run Once (Immediate Test)

```bash
python -m autoblog.main --run-now
```

### 5. Run on Schedule (Daily)

```bash
python -m autoblog.main
```

---

## 📂 Output Format

Each pipeline run generates **3 files per post** in the `output/` directory:

| File | Purpose |
|---|---|
| `{slug}.html` | **Blogger-ready** — body-only HTML, paste directly into Blogger or use with API |
| `{slug}_preview.html` | **Browser preview** — full page with CSS, open in browser to review |
| `{slug}_seo.json` | **SEO metadata** — title, slug, keywords, tags, readability score as JSON |

---

## 🔑 Getting API Credentials

### LLM Providers (pick one)

**DeepSeek (default):**
1. Sign up at [platform.deepseek.com](https://platform.deepseek.com/)
2. Create API key → set `LLM_API_KEY` in `.env`
3. Keys never expire

**OpenRouter (alternative — access 200+ models):**
1. Sign up at [openrouter.ai](https://openrouter.ai/)
2. Create key → set in `.env`:
```
LLM_PROVIDER=openrouter
LLM_API_KEY=<your key>
LLM_BASE_URL=https://openrouter.ai/api/v1
LLM_MODEL=deepseek/deepseek-chat-v3-0324
```

### Tavily (Web Search)

1. Sign up at [app.tavily.com](https://app.tavily.com/)
2. Copy API key → `TAVILY_API_KEY`
3. Free tier: 1,000 searches/month

### Reddit API

1. Go to [reddit.com/prefs/apps](https://www.reddit.com/prefs/apps)
2. Click **"create another app..."** → select **"script"** type
3. Copy client ID and secret → `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET`
4. Keys never expire

### Google Blogger API

1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Create project → Enable **Blogger API v3**
3. Go to **APIs & Services → Credentials**
4. Create **OAuth 2.0 Client ID** → choose **Desktop app**
5. Download the JSON credentials
6. Save as `autoblog/credentials/service_account.json`
7. Get your Blog ID from Blogger URL: `https://www.blogger.com/blog/posts/<BLOG_ID>`
8. Set `BLOGGER_BLOG_ID` in `.env`

### Telegram Bot

1. Message [@BotFather](https://t.me/BotFather) on Telegram
2. Send `/newbot` → copy the token → `TELEGRAM_BOT_TOKEN`
3. Get your chat ID by messaging the bot, then visit:
   `https://api.telegram.org/bot<TOKEN>/getUpdates`
4. Find `chat.id` → `TELEGRAM_CHAT_ID`
5. Token never expires

---

## ⚙️ Configuration Reference

| Variable | Default | Description |
|---|---|---|
| `LLM_PROVIDER` | `deepseek` | `deepseek` or `openrouter` |
| `LLM_API_KEY` | — | API key for chosen provider |
| `LLM_BASE_URL` | `https://api.deepseek.com` | OpenAI-compatible endpoint |
| `LLM_MODEL` | `deepseek-chat` | Model identifier |
| `TAVILY_API_KEY` | — | Tavily search API key |
| `DATABASE_URL` | `postgresql+asyncpg://n8n:strongpassword@localhost:5432/n8n` | PostgreSQL connection |
| `TOPICS_PER_RUN` | `7` | Number of topics per run |
| `MIN_WORD_COUNT` | `1500` | Minimum blog post word count |
| `MAX_WORD_COUNT` | `2500` | Maximum blog post word count |
| `PIPELINE_RUN_TIME` | `23:00` | Daily pipeline trigger (IST) |
| `PUBLISH_START_TIME` | `08:30` | First post publish slot (IST) |
| `PUBLISH_INTERVAL_MINUTES` | `120` | Gap between scheduled posts |
| `ENABLE_DEV_TO` | `true` | Enable Dev.to topic source |

---

## 🧪 Tests

```bash
python -m pytest autoblog/tests/test_pipeline.py -v
# 28 passed ✅
```

## Test Blogger Credentials

```bash
python -m autoblog.modules.blogger_publisher
```

## Test By Running Pipeline Manually

```bash
python -m autoblog.main --run-now
```



---

## 📋 How It Works

```
┌─────────────┐     ┌───────────────┐     ┌────────────┐
│   Harvest    │────▶│    Select     │────▶│  Research   │
│ (5 sources)  │     │ (dedup+score) │     │ (Tavily)   │
└─────────────┘     └───────────────┘     └─────┬──────┘
                                                │
┌─────────────┐     ┌───────────────┐     ┌─────▼──────┐
│    Save     │◀────│   Humanize    │◀────│   Write    │
│  (HTML+JSON) │     │ (anti-AI)     │     │   (LLM)    │
└──────┬──────┘     └───────────────┘     └────────────┘
       │                    ▲
       │              ┌─────┴──────┐
       │              │    SEO     │
       │              │ (optimize) │
       │              └────────────┘
       ▼
  📱 Telegram
  Notification
```

### Pipeline Flow:

1. **11:00 PM IST** — Pipeline runs automatically
2. **Harvest** — Fetches trending topics from Reddit, Google Trends, Google News, Hacker News, Dev.to
3. **Select** — Deduplicates, scores, filters against DB, picks top 7
4. **Research** — Tavily web search + article extraction + LLM fact extraction
5. **Write** — Structured LLM pipeline: outline → draft → quality check → HTML cleanup
6. **Humanize** — Strips 100+ AI phrases, adds contractions, LLM rewrite pass at high temperature
7. **SEO** — Generates title, meta, slug, keywords, tags, readability analysis
8. **Save** — Body-only HTML (Blogger-ready) + preview + SEO JSON
9. **Notify** — Telegram alerts at each stage

### Content Humanizer:

The humanizer runs 6 passes to make AI-generated content sound authentically human:

| Pass | Technique |
|---|---|
| 1 | Regex strips 100+ AI cliché phrases ("game-changer", "dive into", etc.) |
| 2 | Randomly converts ~70% formal phrases to contractions |
| 3 | Varies paragraph structure (splits long, merges short) |
| 4 | LLM rewrite at temperature 0.9 with anti-AI system prompt |
| 5 | Cleans up whitespace and formatting |
| 6 | Scans for remaining AI-tell patterns and logs warnings |

---

## 🐳 Docker

```bash
docker build -t autoblog .

# Run scheduled (default)
docker run -d --name autoblog --env-file .env autoblog

# Run once
docker run --rm --env-file .env autoblog python -m autoblog.main --run-now
```

---

## 📄 License

MIT License — see [LICENSE](LICENSE) for details.
