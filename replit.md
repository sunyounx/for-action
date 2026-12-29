# Keyword & Copy Insight Automation System
# 키워드 & 카피 인사이트 자동화 시스템

## Overview
A Python automation pipeline that analyzes customer reviews and Instagram data to generate marketing insights, ad copies, and trend reports. Results are sent to Microsoft Teams via Adaptive Cards. Runs as a web server with a built-in daily scheduler.

## Architecture
- **Language**: Python 3.12
- **Server**: Flask + Gunicorn (production WSGI)
- **Scheduler**: APScheduler (daily 09:00 KST)
- **Entry Points**:
  - `server.py` — Web server with scheduler (production entrypoint)
  - `main.py` — CLI pipeline (review analysis + Instagram analysis)
  - `run_instagram_daily.py` — Instagram-specific insights pipeline
- **Source Modules** (`src/`):
  - `analyzer.py` — NLP logic (TF-IDF, frequency analysis, trend detection)
  - `config.py` — Environment variables and brand configuration
  - `copy_generator.py` — Gemini LLM-based ad copy generation
  - `data_loader.py` — Google Sheets / CSV ingestion
  - `embedding_store.py` — Vector storage for novelty detection (sentence-transformers)
  - `instagram_client.py` — Instagram Graph API wrapper
  - `instagram_insights.py` — Instagram analysis with Gemini/OCR
  - `notifier.py` — Microsoft Teams webhook/Adaptive Card formatting
  - `preprocessor.py` — Korean text cleaning and preprocessing (kiwipiepy)
  - `tfidf_corpus.py` — TF-IDF corpus management (PostgreSQL DB)
  - `db.py` — PostgreSQL connection pool (TCP keepalive, pool recycle, retry logic)

## Data Storage
All corpus, cache, and embedding data is stored in **PostgreSQL** (Replit built-in DB via `DATABASE_URL`):
- `reviews_corpus` — Tokenized review documents for TF-IDF (per brand_id)
- `instagram_corpus` — Instagram post tokens
- `instagram_idf_corpus` — Instagram IDF learning corpus
- `phrase_vectors` — Serialized sentence-transformer embeddings (pickle/BYTEA)
- `shown_expressions` — Previously shown novel expressions
- `reviews_cache` — Cached review DataFrames (per brand)
- `insta_cache` — Cached Instagram DataFrames

Tables are auto-created on startup via `db.init_tables()`.

## Key Dependencies
- `flask` / `gunicorn` — Web server
- `apscheduler` — Background job scheduling
- `kiwipiepy` — Korean morphological analysis
- `sentence-transformers` — Semantic similarity / novelty detection
- `google-generativeai` — Gemini LLM API
- `easyocr` — OCR for images/video frames
- `gspread` / `google-auth` — Google Sheets integration
- `psycopg2-binary` — PostgreSQL driver
- `pandas`, `pyarrow` — Data manipulation
- `pydub` — Audio processing for video analysis
- `wordcloud`, `matplotlib` — Visualization

## Web Endpoints
- `GET /` — Service status (last run info, server time)
- `GET /health` — Health check
- `POST /run` — Trigger manual pipeline execution

## Workflow
- **"Start application"**: `gunicorn --bind=0.0.0.0:5000 --timeout=300 --workers=1 --threads=2 server:app`

## Deployment
- **Target**: Autoscale
- **Run command**: `gunicorn --bind=0.0.0.0:5000 --timeout=300 --workers=1 --threads=2 server:app`
- **Schedule**: Daily at 10:00 KST pipeline, 09:50 token refresh, 30min DB keepalive ping

## CLI Usage
```bash
python main.py --source csv --all
python main.py --source sheets --yesterday
python main.py --no-copy
python main.py --date 2026-03-14
```

## Configuration
- `GEMINI_API_KEY` — Google Gemini API key (required)
- `GOOGLE_SHEETS_URL` — Google Sheets URL for review data
- `GOOGLE_CREDENTIALS_PATH` — Path to service account JSON (default: `credentials/service_account.json`)
- `TEAMS_WEBHOOK_URL` — Microsoft Teams incoming webhook URL
- `SLACK_BOT_TOKEN` — Slack bot token (Secret). Needed when a brand's `teams_webhook_url` is `slack:<channel id>`:
  cards go as replies under one permanent parent post, plus one short reply per day broadcast to the channel (delete the `slack_threads` row to start a new one). Invite the bot to private channels. `labs` uses this.
- `INSTAGRAM_ACCESS_TOKEN`, `INSTAGRAM_USER_ID` — Instagram Graph API credentials
- `PIPELINE_BRANDS_JSON` — Multi-brand configuration (JSON array)

### Per-brand flags (in `PIPELINE_BRANDS_JSON`)
- `date_offset` — Review target day = N days ago (default 1; labs/houseofb use 2 = 그저께)
- `expressions_to_chat` — Send novel expressions to a separate chat webhook
- `review_expressions_in_instagram` — Merge the TOP 5 review "인상적인 표현" into the brand's
  Instagram Adaptive Card as a SINGLE combined Teams message (no separate review report card).
  Requires `google_sheets_url`/`google_sheets_worksheet`. Used by `houseofb`.
- `chat_webhook_url` — Every card sent to `teams_webhook_url` (channel) — review report, Instagram
  card, combined card, and the `expressions_to_chat` card — is also sent to this webhook (chat).
  Falls back to `expressions_webhook_url` when unset. Skipped with `--no-chat`. `menokin` sets it.
