# 키워드 & 카피 인사이트 자동화 시스템

> 자사몰 고객 리뷰와 성과 데이터를 분석하여, 전환율을 높일 수 있는 핵심 키워드 및 광고 카피를 자동 생성합니다.

**담당자:** 윤태양

---

## 프로젝트 개요

| 항목 | 내용 |
| :--- | :--- |
| 목표 | 고객 리뷰 + 성과 데이터 분석 → 핵심 키워드 및 광고 카피 자동 생성 |
| 핵심 가치 | 마케터의 리서치 공수 시간 단축 및 데이터 기반 소재 제작 |
| 확장 예정 | Instagram 경쟁사/인플루언서 일일 인사이트 파이프라인 (완료) |

---

## 프로젝트 구조

```
copy-keyword-automation/
├── main.py                  # 전체 파이프라인 실행 진입점 (CLI 지원)
├── run_daily.bat            # Windows 작업 스케줄러용 배치 스크립트
├── run_instagram_daily.py  # Instagram 일일 인사이트 (GitHub Actions)
├── .github/workflows/
│   └── daily.yml            # GitHub Actions 스케줄러 (매일 KST 10:00)
├── requirements.txt         # Python 의존성
├── .env                     # 환경변수 (git 제외)
├── .env.example             # 환경변수 템플릿
├── sample.csv               # 샘플 리뷰 데이터 (35건)
├── docs/
│   └── INSTAGRAM_PLAN.md    # Instagram 연동 상세 계획
├── src/
│   ├── config.py            # 설정 및 환경변수 관리
│   ├── data_loader.py       # 데이터 로딩 (CSV / Google Sheets) + 날짜 필터링
│   ├── preprocessor.py      # 텍스트 전처리
│   ├── analyzer.py          # NLP 분석 (빈도, TF-IDF, 테마별 표현, 신규 표현, WordCloud)
│   ├── copy_generator.py    # AI 표현 추출 + 카피 생성 (Gemini 2.5 Flash)
│   ├── notifier.py          # Teams Adaptive Card 알림 (분석 결과 + 에러)
│   ├── instagram_client.py  # Instagram Graph API Business Discovery
│   └── instagram_insights.py # 영상/이미지 인사이트 추출 (Gemini Vision + Audio)
├── data/                    # 캐시 (reviews_cache, insta_cache, insta_media)
├── credentials/             # Google 서비스 계정 키 (git 제외)
└── output/                  # 분석 결과물 (WordCloud 등, git 제외)
```

---

## 실행 방법

```bash
# 1. 가상환경 활성화
.venv/Scripts/activate        # Windows
source .venv/bin/activate     # Mac/Linux

# 2. 기본 실행 (CSV, 전체 리뷰)
python main.py

# 3. 어제 리뷰만 분석 (기본값, 매일 자동 실행용)
python main.py --source sheets

# 4. 오늘 리뷰만 분석
python main.py --source sheets --today-only

# 5. 특정 날짜 리뷰만 분석
python main.py --source sheets --date 2026-03-14

# 6. AI 카피 생성 없이 분석만
python main.py --no-copy
```

### 자동 스케줄링

**GitHub Actions (권장)** - PC 꺼져도 매일 KST 10:00 자동 실행

GitHub repo Settings > Secrets에 아래 8개 등록 필요:

| Secret | 값 |
| :--- | :--- |
| `GOOGLE_SHEETS_URL` | 스프레드시트 URL |
| `GOOGLE_SHEETS_WORKSHEET` | 워크시트명 (비워도 됨) |
| `GOOGLE_CREDENTIALS_JSON` | `service_account.json`을 base64 인코딩한 값 |
| `GEMINI_API_KEY` | Gemini API 키 |
| `TEAMS_WEBHOOK_URL` | Teams Webhook URL |
| `INSTAGRAM_ACCESS_TOKEN` | Instagram Long-lived User Access Token |
| `INSTAGRAM_USER_ID` | Instagram Business Account ID |
| `INSTAGRAM_TARGETS` | 대상 계정 username (쉼표 구분, 예: account1,account2) |

```bash
# credentials base64 인코딩 (Linux/Mac)
base64 -w 0 credentials/service_account.json

# Windows PowerShell
[Convert]::ToBase64String([IO.File]::ReadAllBytes("credentials\service_account.json"))
```

Actions 탭에서 수동 실행(Run workflow)도 가능.

**Windows 작업 스케줄러 (대안)** - 사내 PC가 항상 켜져 있을 때

```cmd
schtasks /create /tn "KeywordAutomation" /tr "C:\Users\Echo\Desktop\Project\copy-keyword-automation\run_daily.bat" /sc daily /st 10:00
```

**Instagram 일일 인사이트 (GitHub Actions에 통합)**

- 매일 KST 10:00에 `run_instagram_daily.py` 자동 실행 (daily.yml)
- 당일 게시물 수집 → 전부 인사이트 추출 → Gemini가 마케팅 가치 높은 순 베스트 3 선정 → Teams 전송
- `INSTAGRAM_ACCESS_TOKEN`, `INSTAGRAM_USER_ID`, `INSTAGRAM_TARGETS` 시크릿 추가 필요

---

## 파이프라인

```
Phase 1: 데이터 로딩
  ├── CSV 파일 (sample.csv)
  └── Google Sheets (서비스 계정 인증)
      ↓
Phase 2: 전처리
  ├── 반복 특수문자/이모티콘 정리
  ├── 5자 미만 리뷰 제거
  └── 원문 별도 보존 (content_original)
      ↓
Phase 3: NLP 분석
  ├── 등장 빈도 분석
  ├── TF-IDF 분석
  ├── 감정별 키워드 (긍정/중립/부정)
  ├── 테마별 특별한 표현 (IDF 희귀성 + Generic Stoplist + 자동 분류)
  ├── 역사 대비 신규 표현 탐지 (전체 리뷰 코퍼스 대조)
  └── WordCloud 시각화 (전체/감정별)
      ↓
Phase 3.5: AI 인상적인 표현 추출 (Gemini 1회 호출)
  └── 리뷰 원문에서 광고 소재용 특별한 표현 직접 추출
      ↓
Phase 4: AI 카피 생성 (Gemini 통합 1회 호출)
  ├── 20대 여성 인스타그램
  ├── 30~40대 여성 블로그
  ├── 광고 카피라이터
  └── 숏폼 영상 후킹
      ↓
Phase 5: Teams 알림 (Adaptive Card)
  └── 핵심 키워드 + 인상적 표현 + 신규 표현 + AI 카피
```

---

## 주요 기능 및 방법론

### 1) 키워드 추출 및 분석 (NLP)

| 기법 | 설명 |
| :--- | :--- |
| **단순 등장 빈도** | 가장 많이 언급된 키워드 추출 |
| **TF-IDF** | 해당 소재 & 상품에서 유독 강조되는 키워드 추출 |
| **테마별 스마트 표현** | IDF 희귀성 기반으로 뻔하지 않은 특별한 표현을 테마별로 추출 |
| **역사 대비 신규 표현** | 전체 리뷰(33K+) 코퍼스와 대조하여 오늘 처음 등장한 표현만 탐지 |
| **감성 분석** | 긍정 리뷰의 소구점 & 중립/부정 리뷰의 Pain Point 발굴 |
| **WordCloud** | 분석 결과 시각화 |

### 2) AI 기반 카피 생성 (Gen AI)

| 기법 | 설명 |
| :--- | :--- |
| **AI 인상적 표현 추출** | Gemini로 리뷰 원문에서 광고 소재용 특별한 표현을 직접 추출 |
| **Few-Shot Prompting** | 추출된 키워드 + 테마별 표현을 바탕으로 카피 생성 |
| **Persona Switching** | 4개 페르소나별 톤앤매너 자동 전환 (통합 1회 호출) |
| **RAG** *(추후 개발 예정)* | 과거 성과 카피 데이터를 VectorDB에 적재 → 유사 성공 사례 참고 |

---

## Instagram 일일 인사이트

경쟁사·인플루언서 비즈니스 계정의 당일 게시물을 수집하여 인사이트를 추출하고 Teams로 전송합니다.

| 항목 | 내용 |
| :--- | :--- |
| **API** | Instagram Graph API Business Discovery |
| **수집** | 계정당 최근 4건, 날짜 필터(KST), `like_count + comments_count` 정렬 |
| **저장** | Parquet/CSV (`data/insta_cache`) + 영상·이미지 (`data/insta_media/`) |
| **인사이트** | 이미지: Gemini Vision / 영상: ffmpeg 오디오 추출 → Gemini Audio |
| **Teams** | 마케팅 가치 높은 순 베스트 3 (engagement 무관), 이미지 미리보기 + 링크 |

```bash
# 수동 실행 (어제 기준)
python run_instagram_daily.py --date yesterday

# 오늘 기준
python run_instagram_daily.py --date today
```

---

## 기술 스택

| 구분 | 기술 |
| :--- | :--- |
| **IDE** | Cursor (AI IDE) |
| **언어** | Python 3.12 |
| **NLP** | kiwipiepy (형태소 분석), Scikit-learn (TF-IDF) |
| **시각화** | WordCloud, matplotlib |
| **AI 카피** | Gemini 2.5 Flash (google-generativeai) |
| **데이터** | Google Sheets (gspread) / CSV |
| **알림** | Teams Power Automate Workflow Webhook |
| **스케줄링** | GitHub Actions (매일 KST 10:00) |
| **형상 관리** | Bitbucket (코드) + GitHub (Actions 스케줄러) |

---

## 환경변수 (.env)

```
GOOGLE_SHEETS_URL=            # Google Sheets URL
GOOGLE_SHEETS_WORKSHEET=      # 워크시트명 (비우면 전체 탭)
GOOGLE_CREDENTIALS_PATH=      # 서비스 계정 키 경로
GEMINI_API_KEY=               # Gemini API Key
TEAMS_WEBHOOK_URL=            # Teams Power Automate Workflow Webhook URL

# Instagram 일일 인사이트
INSTAGRAM_ACCESS_TOKEN=       # Long-lived User Access Token
INSTAGRAM_USER_ID=            # Instagram Business Account ID
INSTAGRAM_TARGETS=            # 대상 계정 username (쉼표 구분, 예: competitor1,influencer1)

```

### Google Sheets 연동 (회사에서 설정)

1. [Google Cloud Console](https://console.cloud.google.com/) > 서비스 계정 생성
2. JSON 키 다운로드 → `credentials/service_account.json`에 배치
3. 스프레드시트 공유 설정에 서비스 계정 이메일 추가 (뷰어 권한)
4. `.env`에 `GOOGLE_SHEETS_URL` 입력
5. `python main.py --source sheets` 로 실행

---

## 진행 상태

| 단계 | 상태 |
| :--- | :--- |
| Step 1. 환경 구축 | 완료 |
| Step 2. 키워드 엔진 | 완료 |
| Step 3. 카피 생성 엔진 | 완료 (Gemini 2.5 Flash, 통합 2회 호출) |
| Step 4. Teams 채널 연동 | 완료 (Adaptive Card UI, 에러 알림) |
| Step 5. 날짜 필터링 + CLI | 완료 (기본: 어제, `--all`/`--today-only`/`--date`, `--no-copy`) |
| Step 6. 자동 스케줄링 | 완료 (GitHub Actions, 매일 KST 10:00) |
| Step 7. Google Sheets 실연동 | 완료 (서비스 계정 + gspread) |
| Step 8. Teams 채팅 연동 | 회사에서 Power Automate 플로우 수정 |
| Step 9. AI 카피 인터랙션 | 팀 논의 후 결정 (방법 A/B) |
| Step 10. 검증 및 수정 | 예정 |
| Step 11. AI 표현 추출 + 신규 표현 | 완료 (LLM 직접 추출 + 역사 코퍼스 대조) |
| Step 12. Gemini API 최적화 | 완료 (5회→2회 호출, 쿼터 초과 즉시 건너뜀) |
| Step 13. Instagram 일일 인사이트 | 완료 (fetch_posts_by_date, Gemini Vision/Audio, Teams 최대 3건) |
