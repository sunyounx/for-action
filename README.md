# 키워드 & 카피 인사이트 자동화 시스템

> 자사몰 고객 리뷰와 성과 데이터를 분석하여, 전환율을 높일 수 있는 핵심 키워드 및 광고 카피를 자동 생성합니다.

**담당자:** 윤태양

---

## 프로젝트 개요

| 항목 | 내용 |
| :--- | :--- |
| 목표 | 고객 리뷰 + 성과 데이터 분석 → 핵심 키워드 및 광고 카피 자동 생성 |
| 핵심 가치 | 마케터의 리서치 공수 시간 단축 및 데이터 기반 소재 제작 |
| 확장 | Instagram 경쟁사/인플루언서 일일 인사이트 파이프라인 (완료) |

---

## 프로젝트 구조

```
copy-keyword-automation/
├── main.py                    # 리뷰 분석 파이프라인 (CLI)
├── run_instagram_daily.py     # Instagram 일일 인사이트 (별도 실행)
├── run_daily.bat              # Windows 작업 스케줄러용 배치
├── .github/workflows/
│   └── daily.yml              # GitHub Actions (매일 KST 11:00)
├── requirements.txt
├── .env / .env.example
├── sample.csv
├── docs/
│   └── INSTAGRAM_PLAN.md
├── src/
│   ├── config.py              # 환경변수
│   ├── data_loader.py         # CSV / Google Sheets 로딩
│   ├── preprocessor.py        # 텍스트 전처리
│   ├── analyzer.py            # NLP (빈도, TF-IDF, 테마별, 신규 표현)
│   ├── copy_generator.py     # AI 표현 추출 + 카피 생성 (Gemini)
│   ├── notifier.py            # Teams Adaptive Card
│   ├── embedding_store.py     # ko-sroberta 벡터 (신규 표현 탐지)
│   ├── instagram_client.py   # Instagram Graph API
│   └── instagram_insights.py  # Gemini Vision/Audio 인사이트
├── data/                      # 캐시 (reviews, insta_cache, insta_media)
├── credentials/
└── output/                    # WordCloud 등
```

---

## 상세 워크플로우

### 1. GitHub Actions 일일 실행 (매일 KST 11:00)

```mermaid
flowchart TB
    subgraph trigger [트리거]
        Cron[매일 11:00 KST]
        Manual[workflow_dispatch 수동]
    end

    subgraph job1 [Job: analyze]
        Checkout[checkout]
        Setup[Python 3.12 + deps]
        Cache[HF/embedding 캐시]
        FFmpeg[ffmpeg 설치]
        Creds[credentials/.env 생성]
        
        subgraph insta [1. Instagram 일일 인사이트]
            InstaRun[run_instagram_daily.py --date yesterday]
            InstaFetch[fetch_posts_by_date]
            InstaInsight[extract_insights_for_posts]
            InstaPick[pick_top_for_teams]
            InstaTeams[send_instagram_daily_insights]
        end
        
        subgraph review [2. 리뷰 분석]
            MainRun[main.py --source sheets]
            MainTeams[send_to_teams]
        end
    end

    Cron --> job1
    Manual --> job1
    Checkout --> Setup --> Cache --> FFmpeg --> Creds
    Creds --> InstaRun
    InstaRun -->|continue-on-error| MainRun
    MainRun --> MainTeams
```

- **1단계:** Instagram 당일 게시물 수집 → 인사이트 추출 → 베스트 3건 Teams 전송 (실패 시에도 2단계 진행)
- **2단계:** Google Sheets 리뷰 로드 → NLP 분석 → AI 카피 생성 → Teams 전송

---

### 2. 리뷰 분석 파이프라인 (main.py)

```mermaid
flowchart TB
    subgraph phase1 [Phase 1: 데이터 로딩]
        Load[load_data]
        Load -->|csv| CSV[sample.csv]
        Load -->|sheets| Sheets[Google Sheets API]
    end

    subgraph phase15 [Phase 1.5: 날짜 필터링]
        Filter[filter_by_date]
        Filter -->|기본: 어제| TodayDF[today_df]
        Filter -->|--all| FullDF[full_df]
        TodayDF --> HistDF[historical_df]
    end

    subgraph phase2 [Phase 2: 전처리]
        Preprocess[preprocess]
    end

    subgraph phase3 [Phase 3: NLP 분석]
        Freq[등장 빈도]
        TFIDF[TF-IDF]
        Sent[감정별 키워드]
        Smart[테마별 특별한 표현]
        WC[WordCloud]
    end

    subgraph phase35a [Phase 3.5a: 일간 특이 키워드]
        Unusual[daily_unusual_keywords]
        Unusual -->|역사 IDF 대비| IDF[오늘의 트렌드 키워드]
    end

    subgraph phase35b [Phase 3.5b: 의미적 신규 표현]
        ExtractPhrase[extract_review_phrases]
        EmbedStore[embedding_store.find_novel]
        ExtractPhrase -->|ko-sroberta| EmbedStore
    end

    subgraph phase35c [Phase 3.5c: AI 인상적 표현]
        LLMExpr[extract_special_expressions]
    end

    subgraph phase4 [Phase 4: AI 카피]
        CopyGen[generate_copies]
    end

    subgraph phase5 [Phase 5: Teams]
        Teams[send_to_teams]
    end

    Load --> Filter
    Filter --> Preprocess
    Preprocess --> Freq
    Freq --> TFIDF --> Sent --> Smart --> WC
    HistDF --> Unusual
    Preprocess --> ExtractPhrase
    ExtractPhrase --> LLMExpr
    LLMExpr --> CopyGen
    CopyGen --> Teams
```

| Phase | 내용 |
|-------|------|
| 1 | CSV 또는 Google Sheets 로딩 |
| 1.5 | 날짜 필터 (기본: 어제, `--all` 시 전체) |
| 2 | 특수문자/이모티콘 정리, 5자 미만 제거 |
| 3 | 빈도, TF-IDF, 감정별, 테마별 표현, WordCloud |
| 3.5a | 역사 대비 일간 특이 키워드 (IDF) |
| 3.5b | 어구 단위 분할 → ko-sroberta 벡터 비교 → 신규 표현 탐지 |
| 3.5c | Gemini로 인상적 표현 추출 |
| 4 | 4개 페르소나별 AI 카피 생성 |
| 5 | Teams Adaptive Card 전송 |

---

### 3. Instagram 일일 인사이트 (run_instagram_daily.py)

```mermaid
flowchart LR
    subgraph fetch [수집]
        API[Instagram Graph API]
        BD[Business Discovery]
        API --> BD
        BD --> Posts[당일 게시물]
    end

    subgraph insight [인사이트]
        Img[이미지: Gemini Vision]
        Vid[영상: ffmpeg 오디오 → Gemini Audio]
        Posts --> Img
        Posts --> Vid
        Img --> Insights[insights dict]
        Vid --> Insights
    end

    subgraph select [선정]
        Pick[pick_top_for_teams]
        Insights --> Pick
        Pick --> Best3[베스트 3건]
    end

    subgraph send [전송]
        Teams[send_instagram_daily_insights]
        Best3 --> Teams
    end
```

- **수집:** `INSTAGRAM_TARGETS` 계정당 당일 게시물, `like_count + comments_count` 정렬
- **인사이트:** 이미지 → Gemini Vision, 영상 → ffmpeg 오디오 추출 후 Gemini Audio
- **선정:** 마케팅 가치 기준 베스트 3 (engagement 무관)
- **전송:** Teams Adaptive Card (이미지 미리보기 + permalink)

---

## 실행 방법

### 리뷰 분석 (main.py)

```bash
# 가상환경
.venv/Scripts/activate        # Windows
source .venv/bin/activate      # Mac/Linux

# 기본: 어제 리뷰 (Sheets)
python main.py --source sheets

# 전체 리뷰
python main.py --source sheets --all

# 오늘 리뷰
python main.py --source sheets --today-only

# 특정 날짜
python main.py --source sheets --date 2026-03-14

# AI 카피 생략
python main.py --no-copy

# 임베딩 초기화 (최초 1회)
python main.py --source sheets --init-embeddings
```

### Instagram 일일 인사이트

```bash
# 어제 기준 (기본)
python run_instagram_daily.py --date yesterday

# 오늘 기준
python run_instagram_daily.py --date today

# 특정 날짜
python run_instagram_daily.py --date 2026-03-14
```

---

## 자동 스케줄링

### GitHub Actions (권장)

- **스케줄:** 매일 KST 11:00 (UTC 02:00)
- **순서:** 1) Instagram 인사이트 → 2) 리뷰 분석

**필요 Secrets (8개):**

| Secret | 설명 |
|--------|------|
| `GOOGLE_SHEETS_URL` | 스프레드시트 URL |
| `GOOGLE_SHEETS_WORKSHEET` | 워크시트명 (비워도 됨) |
| `GOOGLE_CREDENTIALS_JSON` | service_account.json base64 |
| `GEMINI_API_KEY` | Gemini API 키 |
| `TEAMS_WEBHOOK_URL` | Teams Webhook URL |
| `INSTAGRAM_ACCESS_TOKEN` | Long-lived User Access Token |
| `INSTAGRAM_USER_ID` | Instagram Business Account ID |
| `INSTAGRAM_TARGETS` | 대상 username (쉼표 구분) |

```bash
# credentials base64 (Linux/Mac)
base64 -w 0 credentials/service_account.json

# Windows PowerShell
[Convert]::ToBase64String([IO.File]::ReadAllBytes("credentials\service_account.json"))
```

### Windows 작업 스케줄러

```cmd
schtasks /create /tn "KeywordAutomation" /tr "C:\path\to\run_daily.bat" /sc daily /st 11:00
```

---

## Teams 전송 항목

| 섹션 | 출처 |
|------|------|
| 핵심 키워드 (TF-IDF) | analyzer.tfidf_analysis (상위 10개) |
| 오늘의 트렌드 키워드 | daily_unusual_keywords (상위 10개) |
| 오늘의 인상적인 표현 | extract_special_expressions (최대 10개) |
| 의미적 신규 표현 | embedding_store.find_novel (최대 10개) |
| AI 생성 카피 | 광고 카피라이터, 숏폼 영상 후킹 (각 3줄) |

---

## 기술 스택

| 구분 | 기술 |
|------|------|
| NLP | kiwipiepy, scikit-learn, sentence-transformers (ko-sroberta) |
| AI | Gemini 2.5 Flash (카피, 인상적 표현, Vision, Audio) |
| 데이터 | Google Sheets (gspread), CSV, Parquet |
| 알림 | Teams Adaptive Card Webhook |
| 스케줄 | GitHub Actions (매일 KST 11:00) |

---

## 환경변수 (.env)

```
GOOGLE_SHEETS_URL=
GOOGLE_SHEETS_WORKSHEET=
GOOGLE_CREDENTIALS_PATH=credentials/service_account.json
GEMINI_API_KEY=
TEAMS_WEBHOOK_URL=

# Instagram
INSTAGRAM_ACCESS_TOKEN=
INSTAGRAM_USER_ID=
INSTAGRAM_TARGETS=account1,account2
```

### Google Sheets 연동

1. [Google Cloud Console](https://console.cloud.google.com/) → 서비스 계정 생성
2. JSON 키 → `credentials/service_account.json`
3. 스프레드시트 공유에 서비스 계정 이메일 추가 (뷰어)
4. `.env`에 `GOOGLE_SHEETS_URL` 설정

---

## 진행 상태

| 단계 | 상태 |
|------|------|
| 환경 구축 | 완료 |
| 키워드 엔진 | 완료 |
| 카피 생성 엔진 | 완료 (Gemini 2.5 Flash) |
| Teams 연동 | 완료 (Adaptive Card) |
| 날짜 필터 + CLI | 완료 (기본: 어제, --all/--today-only/--date) |
| 자동 스케줄링 | 완료 (GitHub Actions KST 11:00) |
| AI 인상적 표현 + 신규 표현 | 완료 (ko-sroberta 벡터, 유사도 0.55) |
| Instagram 일일 인사이트 | 완료 (Vision/Audio, 베스트 3) |
