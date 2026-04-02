# Keyword & Copy Insight Automation System
# 키워드 & 카피 인사이트 자동화 시스템

## Overview
A Python automation pipeline that analyzes customer reviews and Instagram data to generate marketing insights, ad copies, and trend reports. Results are sent to Microsoft Teams via Adaptive Cards.

## Architecture
- **Language**: Python 3.12
- **Entry Points**:
  - `main.py` — Main pipeline (review analysis + Instagram analysis)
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
  - `tfidf_corpus.py` — Parquet-based TF-IDF corpus management

## Key Dependencies
- `kiwipiepy` — Korean morphological analysis
- `sentence-transformers` — Semantic similarity / novelty detection
- `google-generativeai` — Gemini LLM API
- `easyocr` — OCR for images/video frames
- `gspread` / `google-auth` — Google Sheets integration
- `pandas`, `pyarrow` — Data manipulation and Parquet storage
- `pydub` — Audio processing for video analysis
- `wordcloud`, `matplotlib` — Visualization

## Workflow
- **"Start application"**: `python main.py --help` (console output)
  - This is an automation script, not a web app. Run with appropriate flags for actual data processing.

## Usage
```bash
# Run with CSV source (default - uses sample.csv)
python main.py --source csv --all

# Run with Google Sheets
python main.py --source sheets --yesterday

# Run without AI copy generation
python main.py --no-copy

# Analyze specific date
python main.py --date 2026-03-14
```

## Configuration
Copy `.env.example` to `.env` and fill in:
- `GEMINI_API_KEY` — Google Gemini API key (required)
- `GOOGLE_SHEETS_URL` — Google Sheets URL for review data
- `GOOGLE_CREDENTIALS_PATH` — Path to service account JSON (default: `credentials/service_account.json`)
- `TEAMS_WEBHOOK_URL` — Microsoft Teams incoming webhook URL
- `INSTAGRAM_ACCESS_TOKEN`, `INSTAGRAM_USER_ID` — Instagram Graph API credentials
- `PIPELINE_BRANDS_JSON` — Multi-brand configuration (JSON array)

## Required Directories
- `credentials/` — Google service account JSON files (gitignored)
- `data/` — Parquet corpus files and caches (gitignored)
- `output/` — Generated assets like WordClouds (gitignored)

## Scheduling
Originally designed for GitHub Actions with a daily cron job (11:00 KST via `.github/workflows/daily.yml`).
