# 키워드 & 카피 인사이트 자동화 시스템

> 자사몰 고객 리뷰와 성과 데이터를 분석하여, 전환율을 높일 수 있는 핵심 키워드 및 광고 카피를 자동 생성합니다.

**담당자:** 윤태양

---

## 프로젝트 개요

| 항목 | 내용 |
| :--- | :--- |
| 목표 | 고객 리뷰 + 성과 데이터 분석 → 핵심 키워드 및 광고 카피 자동 생성 |
| 핵심 가치 | 마케터의 리서치 공수 시간 단축 및 데이터 기반 소재 제작 |
| 확장 | Instagram 경쟁사/인플루언서 일일 인사이트 파이프라인 |

---

## 프로젝트 구조

```
copy-keyword-automation/
├── main.py                    # 리뷰 분석 파이프라인 (CLI)
├── run_instagram_daily.py     # Instagram 일일 인사이트 (main.py 선행 실행)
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
│   ├── copy_generator.py      # AI 표현 추출 + 카피 생성 (Gemini)
│   ├── notifier.py            # Teams Adaptive Card
│   ├── embedding_store.py     # ko-sroberta 벡터 (신규 표현 탐지)
│   ├── instagram_client.py    # Instagram Graph API
│   ├── instagram_insights.py  # 텍스트 추출 + 주목 영상 선정 (Gemini)
│   ├── instagram_keywords.py  # TF-IDF 키워드 (리뷰 corpus IDF)
│   └── subtitle_extractor.py  # EasyOCR (자막/이미지 텍스트)
├── data/                      # 캐시 (reviews, insta_cache, insta_media)
├── credentials/
└── output/                    # WordCloud 등
```

---

## 상세 워크플로우

### 1. GitHub Actions 일일 실행 (매일 KST 11:00)

*트리거:* 매일 11:00 KST (cron) / workflow_dispatch 수동

|| 단계 || 작업 || 비고 ||
| 0 | checkout → Python 3.12 + deps → HF/embedding 캐시 → ffmpeg → credentials/.env 생성 | 준비 |
| 1 | main.py --source sheets | Instagram 인사이트(선행) → 리뷰 분석 |

*흐름:* main 내부에서 Instagram(실패해도 리뷰 진행) → 리뷰 분석 → Teams 전송

---

### 2. 리뷰 분석 파이프라인 (main.py)

|| Phase || 내용 || 입·출력 ||
| Phase 1: 데이터 로딩 | load_data | csv → sample.csv / sheets → Google Sheets API |
| Phase 1.5: 날짜 필터링 | filter_by_date | 기본: 어제 → today_df, historical_df / --all → full_df |
| Phase 2: 전처리 | preprocess | 특수문자·이모티콘 정리, 5자 미만 제거 |
| Phase 3: NLP 분석 | 등장 빈도 → TF-IDF → 감정별 키워드 → 테마별 특별한 표현 → WordCloud | |
| Phase 3.5a: 일간 특이 키워드 | daily_unusual_keywords | 역사 IDF 대비 → 오늘의 트렌드 키워드 |
| Phase 3.5b: 의미적 신규 표현 | today_reviews → embedding_store.find_novel | ko-sroberta 벡터 비교 |
| Phase 3.5c: AI 인상적 표현 | extract_special_expressions | Gemini |
| Phase 4: AI 카피 | generate_copies | 4개 페르소나 |
| Phase 5: Teams | send_to_teams | Adaptive Card 전송 |

*흐름:* 1 → 1.5 → 2 → 3 → 3.5a(historical_df 사용) / 3.5b(리뷰 전체) / 3.5c → 4 → 5

---

### 3. Instagram 일일 인사이트 (run_instagram_daily.py, main에서 선행 실행)

|| 단계 || 작업 || 비고 ||
| 수집 | Instagram Graph API → Business Discovery → 당일 게시물 | INSTAGRAM_TARGETS 계정당 |
| 텍스트 추출 | VIDEO: 전사(Gemini) + EasyOCR 자막 / IMAGE: EasyOCR | content_text per post |
| 트렌드 키워드 | TF-IDF (인스타 누적 IDF) → max×IDF^1.5 상위 20개 | instagram_keywords |
| 주목 영상 | Gemini가 마케팅 가치 기준 3~5개 선정 | pick_notable_posts |
| 전송 | send_instagram_daily_insights | Teams: 2열 FactSet 키워드 + 영상별 트렌드 키워드 |

*흐름:* 수집 → 텍스트 추출 → TF-IDF 키워드 → 주목 영상 선정 → Teams 전송

**IDF corpus:** `data/instagram_idf_corpus_tokens.parquet` (인스타 게시물 누적 코퍼스 100%)

---

## 실행 방법

## 사용법 (신규 사용자용)

처음 프로젝트를 받아 실행하는 사람 기준으로, **설정 → 실행** 순서만 모아둔 섹션입니다.

### 1) 사전 준비

- **Python**: 3.12 권장
- **ffmpeg**: 설치 권장 (영상/오디오 처리 시 필요)
- **(Linux) 한글 폰트**: 워드클라우드 출력 시 필요할 수 있음 (`fonts-nanum`)

가상환경(권장):

```bash
python -m venv .venv
# Windows
.venv\\Scripts\\activate
# Mac/Linux
source .venv/bin/activate
```

의존성 설치:

```bash
pip install -r requirements.txt
```

### 2) 필수 설정 파일

#### 2.1 `.env` 생성

프로젝트 루트에 `.env` 파일을 생성하고 아래 항목을 채웁니다.

```bash
# --- Reviews (Google Sheets) ---
GOOGLE_SHEETS_URL=
GOOGLE_SHEETS_WORKSHEET=
GOOGLE_CREDENTIALS_PATH=credentials/service_account.json

# --- AI (Gemini) ---
GEMINI_API_KEY=

# --- Teams ---
TEAMS_WEBHOOK_URL=

# --- Instagram (Business Discovery) ---
INSTAGRAM_ACCESS_TOKEN=
INSTAGRAM_USER_ID=
INSTAGRAM_TARGETS=account1,account2
# VIDEO 텍스트 모드: transcript | ocr | both | gemini
INSTAGRAM_VIDEO_MODE=both

# --- Corpus cutoff (oldest first, by collected_at) ---
INSTAGRAM_IDF_MAX_DOCS=200000
REVIEWS_CORPUS_MAX_DOCS=200000
```

#### 2.2 Google Sheets 서비스 계정 키

- `credentials/service_account.json` 파일이 필요합니다.
- 예시 파일이 있으니 아래처럼 복사해서 시작하세요.

```bash
# Windows (PowerShell)
copy credentials\\service_account.json.example credentials\\service_account.json

# Mac/Linux
cp credentials/service_account.json.example credentials/service_account.json
```

- 해당 서비스 계정 이메일을 **스프레드시트 공유(뷰어 권한)** 에 추가해야 합니다.

### 3) 실행 (권장: 1개 커맨드)

아래 1개 커맨드로 **인스타그램(선행) → 리뷰 분석 → Teams 전송** 순서로 실행됩니다.

```bash
python main.py --source sheets
```

옵션 예시:

```bash
# 전체 리뷰(날짜 필터 없음). 인스타그램은 yesterday로 실행됨
python main.py --source sheets --all

# 오늘 리뷰만
python main.py --source sheets --today-only

# 특정 날짜 리뷰만 (인스타그램도 동일 date_arg로 실행)
python main.py --source sheets --date 2026-03-14

# AI 카피 생성 단계 생략
python main.py --source sheets --no-copy
```

### 4) (선택) 인스타 IDF 코퍼스 부트스트랩

IDF는 `data/instagram_idf_corpus_tokens.parquet`에 누적된 **인스타 게시물 토큰 문서 100%**로 학습합니다.

초기 학습 곡선이 느릴 수 있으므로, 기존에 `data/instagram_tfidf_corpus.parquet`가 이미 쌓여있다면 아래 스크립트로 빠르게 부트스트랩할 수 있습니다.

```bash
python scripts/bootstrap_instagram_idf_corpus_from_existing.py
# 기존 IDF 코퍼스를 지우고 재생성
python scripts/bootstrap_instagram_idf_corpus_from_existing.py --rebuild
```

### 5) (선택) 인스타만 단독 실행

`main.py`가 기본 실행이지만, 인스타만 따로 돌리고 싶으면:

```bash
python run_instagram_daily.py --date yesterday
python run_instagram_daily.py --date today
python run_instagram_daily.py --date 2026-03-14
```

### 6) 자주 겪는 이슈

#### 6.1 Teams 전송이 안 됨
- `.env`의 `TEAMS_WEBHOOK_URL`이 올바른지 확인하세요.

#### 6.2 Instagram 환경변수 누락
- `.env`에 `INSTAGRAM_ACCESS_TOKEN`, `INSTAGRAM_USER_ID`, `INSTAGRAM_TARGETS`가 없으면 인스타 단계가 실패(스킵)할 수 있습니다.\n
  이 경우에도 리뷰 분석은 계속 진행되도록 되어 있습니다.

#### 6.3 코퍼스가 커져서 느려짐
- `.env`의 `INSTAGRAM_IDF_MAX_DOCS`, `REVIEWS_CORPUS_MAX_DOCS`로 상한을 조정하세요.\n
  값이 작을수록 속도는 안정적이지만, 장기 희소성(IDF) 학습에 쓰는 과거 데이터는 줄어듭니다.

### 리뷰 분석 (main.py)

```bash
# 가상환경
.venv/Scripts/activate        # Windows
source .venv/bin/activate      # Mac/Linux

# main.py 실행 시 Instagram 일일 인사이트도 함께 실행됩니다.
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

### Instagram 일일 인사이트 (개별 실행: 선택)

```bash
# 어제 기준 (기본)
python run_instagram_daily.py --date yesterday

# 오늘 기준
python run_instagram_daily.py --date today

# 특정 날짜
python run_instagram_daily.py --date 2026-03-14

# 전체 키워드 CSV 저장 (data/instagram_keywords_YYYY-MM-DD.csv)
python run_instagram_daily.py --date yesterday --save-keywords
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

### 리뷰 분석 (main.py)

| 섹션 | 출처 |
|------|------|
| 핵심 키워드 (TF-IDF) | analyzer.tfidf_analysis (상위 10개) |
| 오늘의 트렌드 키워드 | daily_unusual_keywords (상위 10개) |
| 오늘의 인상적인 표현 | extract_special_expressions (최대 10개) |
| 의미적 신규 표현 | embedding_store.find_novel (최대 10개) |
| AI 생성 카피 | 광고 카피라이터, 숏폼 영상 후킹 (각 3줄) |

### Instagram 일일 인사이트 (run_instagram_daily.py)

| 섹션 | 출처 |
|------|------|
| 트렌드 키워드 | instagram_keywords (미용과_패션.csv `발화` 기반 IDF, 2열 FactSet) |
| 주목할 만한 영상 | pick_notable_posts (Gemini 선정) + permalink |
| 영상별 트렌드 키워드 | 해당 영상 OCR/전사에서 추출한 상위 5개 키워드 (permalink 밑) |

---

## TF-IDF 누적 Corpus (Parquet)

TF-IDF의 **IDF(희소성)** 를 강화하기 위해, 매일 파싱된 **전체 토큰 문서**를 Parquet로 누적 저장합니다.

| 파일 | 내용 | 갱신 시점 |
|------|------|----------|
| `data/instagram_idf_corpus_tokens.parquet` | 인스타 게시물 1건 = 문서 1건 (`doc_id=media_id`, `tokens_doc`) | `main.py`(인스타 선행 단계) 실행 시 누적 |
| `data/instagram_tfidf_corpus.parquet` | (선택) 인스타 게시물 1건 = 문서 1건 (`doc_id=media_id`, `tokens`) | (현재 미사용) |
| `data/reviews_tfidf_corpus.parquet` | 리뷰 1건 = 문서 1건 (`doc_id=review_id` 우선, `tokens`) | `main.py` 실행 시 (날짜 필터된 df 기준) |

- **Teams 전송**: 상위 키워드만 표시하지만, **Corpus는 전체 토큰**을 누적합니다.
- **노이즈 관리**: 인스타 쪽은 OCR/전사 노이즈가 누적될 수 있어 `data/instagram_keyword_exclude.txt`를 수시로 조정하세요.
- **용량 관리(필요 시)**: Corpus가 너무 커지면 “최근 N일만 유지” 같은 컷오프 옵션을 추가하는 방식으로 관리할 수 있습니다.

### 초기 시드 (1회 실행)

리뷰/인스타 corpus를 처음 쌓기 전에, **corpus_data**로 1회 시드할 수 있습니다.

| 파일 | 용도 |
|------|------|
| `corpus_data/naver_shopping.txt` | 탭 구분, 2열 = 리뷰 문장 → 리뷰 TF-IDF corpus 시드 |
| (선택) `corpus_data/kowiki-latest-pages-articles.xml.bz2` | 사용하지 않음 |

**1회만 실행하는 시드 스크립트** (프로젝트 루트에서):

```bash
# 리뷰 corpus 시드 (naver_shopping.txt → reviews_tfidf_corpus.parquet)
python scripts/seed_reviews_corpus_from_naver.py

# 인스타 IDF 코퍼스 부트스트랩(기존 instagram_tfidf_corpus가 이미 있다면 추천)
python scripts/bootstrap_instagram_idf_corpus_from_existing.py
```

이후에는 `main.py` 실행 시 리뷰·인스타 데이터만 계속 append됩니다. (개별로 `run_instagram_daily.py`도 실행 가능)

---

## 키워드 추출 (Kiwi)

`analyzer.extract_keywords`는 Kiwi 형태소 분석 결과에서 다음 태그를 키워드로 추출합니다.

| 태그 | 설명 | 예시 |
|------|------|------|
| NNG | 일반명사 | 맛집, 두쫀쿠 |
| NNP | 고유명사 | 샤갈, 레알 |
| SL | 외래어 | TMI, OMG |
| VA | 형용사 | 맛있다, 좋다 |

*NNG, NNP, SL은 `NOUN_TAGS`로 통합 처리. 신조어·외래어도 트렌드 키워드에 포함됩니다.*

---

## 기술 스택

| 구분 | 기술 |
|------|------|
| NLP | kiwipiepy, scikit-learn, sentence-transformers (ko-sroberta) |
| AI | Gemini 2.5 Flash (카피, 인상적 표현, 영상 전사, 주목 영상 선정) |
| OCR | EasyOCR (자막/이미지 텍스트 추출) |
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
# VIDEO: transcript | ocr(속도↑) | both(기본)
# INSTAGRAM_VIDEO_MODE=ocr

# Corpus cutoff (oldest first, by collected_at)
INSTAGRAM_IDF_MAX_DOCS=200000
REVIEWS_CORPUS_MAX_DOCS=200000
```

### Google Sheets 연동

1. [Google Cloud Console](https://console.cloud.google.com/) → 서비스 계정 생성
2. JSON 키 → `credentials/service_account.json`
   - 예시 파일: `credentials/service_account.json.example`
   - 시작용 복사:

```bash
# Windows (PowerShell)
copy credentials\\service_account.json.example credentials\\service_account.json

# Mac/Linux
cp credentials/service_account.json.example credentials/service_account.json
```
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
| AI 인상적 표현 + 신규 표현 | 완료 (ko-sroberta 벡터, 유사도 0.7 기준) |
| Instagram 일일 인사이트 | 완료 (OCR+전사+TF-IDF, 리뷰 IDF, 주목 영상+영상별 키워드) |
| 키워드 추출 태그 확장 | 완료 (NNG, NNP, SL 포함 — 외래어·신조어 키워드 추출) |
