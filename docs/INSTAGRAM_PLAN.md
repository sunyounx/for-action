# Instagram 연동 계획

> 비즈니스 계정으로 경쟁사/인플루언서를 팔로우한 뒤, Instagram Graph API Business Discovery로 게시물·이미지·메트릭을 수집하여 분석 파이프라인에 통합합니다.

---

## API 가능 범위

**Business Discovery** 중첩 요청으로 다음 필드를 조회할 수 있습니다:

| 필드 | 설명 | 가능 |
|------|------|------|
| id | 게시물 고유 ID | O |
| caption | 본문 (해시태그 포함) | O |
| comments_count | 댓글 수 | O |
| like_count | 좋아요 수 | O |
| media_product_type | FEED, REELS, STORY 등 | O |
| media_type | IMAGE, VIDEO, CAROUSEL_ALBUM | O |
| media_url | 이미지/영상 URL (만료 있음) | O |
| permalink | 게시물 고유 URL | O |
| timestamp | 업로드 시간 (ISO 8601) | O |
| shortcode | 게시물 식별 코드 | O |
| thumbnail_url | 영상 썸네일 URL | O |
| children | 카루셀 하위 미디어 | O |

### 제한사항

- **댓글 내용**: 다른 계정의 댓글 텍스트는 API로 조회 불가. `comments_count`만 가능.
- **팔로우**: API에 팔로우/언팔로우 기능 없음. 수동으로 팔로우 후, API로 해당 계정 조회.
- **대상**: Public **비즈니스/크리에이터** 계정만 가능 (개인 계정 불가).
- **media_url**: 만료 시간 있음 → 수집 직후 이미지 다운로드 후 로컬 저장.

---

## 아키텍처

```mermaid
flowchart TB
    subgraph config [설정]
        TargetAccounts[대상 계정 목록]
        FBApp[Facebook App + Page]
    end

    subgraph insta [Instagram 수집]
        BD[Business Discovery API]
        BD --> Media[미디어: caption, media_url, metrics]
        TargetAccounts --> BD
        FBApp --> BD
    end

    subgraph storage [저장]
        InstaCache[insta_cache.parquet]
        InstaMedia[data/insta_media/]
        Media --> InstaCache
        Media -->|"즉시 다운로드"| InstaMedia
    end

    subgraph analysis [기존 분석]
        Analyzer[analyzer.py]
        CopyGen[copy_generator.py]
        Notifier[notifier.py]
    end

    InstaCache --> Analyzer
    Analyzer --> CopyGen
    CopyGen --> Notifier
```

---

## 구현 단계

### 1. Meta 앱 및 권한 설정

- [Facebook for Developers](https://developers.facebook.com)에서 앱 생성
- **Instagram API with Facebook Login** 사용
- Instagram 비즈니스 계정을 Facebook Page에 연결
- 권한: `instagram_basic`, `pages_read_engagement`, `instagram_manage_insights` (선택)
- Long-lived User Access Token 발급 (60일 만료, 갱신 로직 필요)

### 2. Instagram 수집 모듈 (`src/instagram_client.py`)

- **엔드포인트**: `GET /{ig-user-id}?fields=business_discovery.username({target}){media{id,caption,media_url,like_count,comments_count,media_type,permalink,timestamp,shortcode,thumbnail_url,children}}`
- 대상 계정 목록: `.env`의 `INSTAGRAM_TARGETS=account1,account2`
- 페이지네이션: `media.after(cursor)` 처리
- **media_url 만료 대응**: 수집 직후 이미지 다운로드 → `data/insta_media/{account}/{media_id}.jpg` 저장

### 3. 데이터 스키마 및 캐시

- 저장 형식: Parquet (`data/insta_cache.parquet`)
- 필드: `account`, `media_id`, `caption`, `local_path`, `permalink`, `like_count`, `comments_count`, `media_type`, `timestamp`, `shortcode`, `collected_at`
- `--force-refresh` 시 API 재호출, 그 외에는 캐시 사용 (리뷰 캐시와 동일 패턴)

### 4. 기존 파이프라인 통합

- `main.py`: `--with-instagram` 플래그 추가
- `src/data_loader.py`: Instagram 데이터 로드 함수 추가
- caption을 텍스트 소스로 사용: `preprocess` → `run_analysis` → `extract_review_phrases` 등 기존 함수 재사용
- 리뷰와 인스타 데이터를 병합하거나, 별도 섹션으로 Teams 카드에 표시

### 5. Teams 알림 확장

- `src/notifier.py`: 인스타 기반 키워드/인사이트 섹션 추가
- 예: "경쟁사/인플루언서 트렌드 키워드", "인기 게시물 캡션 샘플"

### 6. 환경 변수

`.env` / `.env.example` 추가:

```
INSTAGRAM_ACCESS_TOKEN=
INSTAGRAM_USER_ID=
INSTAGRAM_TARGETS=competitor1,competitor2,influencer1
```

---

## 팔로우 관련

- API로 팔로우/언팔로우 불가
- 수동으로 경쟁사·인플루언서 팔로우 후, **username만** `INSTAGRAM_TARGETS`에 넣어 Business Discovery로 조회
- 팔로우 여부와 API 조회는 무관 (public 비즈니스 계정이면 조회 가능)

---

## 의존성

- `requests` (이미 있을 가능성 높음)
- `pyarrow` (이미 사용 중)

---

## 주의사항

- `media_url`는 1시간 내 만료. 수집 직후 이미지 저장 필수.
- Rate limit: Graph API 일반 제한 적용. 대상 계정 수·요청 빈도 조절 필요.
- App Review: `instagram_basic` 등 일부 권한은 앱 검수 필요할 수 있음.

---
## TEAMS_NOTIFYT (TEAMS_WEBHOOK_URL_NOTIFY) 미전송 체크

`TEAMS_WEBHOOK_URL_NOTIFY`로 가는 “짧은 알림”은 `main.py`에서 **리뷰 리포트(TEAMS_WEBHOOK_URL) 전송 성공** 이후에만 호출됩니다.

### 1) 호출 자체가 되는지 확인
- `main.py`에서 `send_to_teams()`가 `True`를 반환해야 `send_simple_notify()`가 실행됩니다.
- Phase 5(Teams 전송) 실패/스킵이면 NOTIFYT는 호출되지 않습니다.

### 2) `.env` 파싱 깨짐(가장 흔한 원인)
- `.env`에서 키 이름 뒤/앞에 **공백이 들어가면** `python-dotenv`가 값을 읽지 못할 수 있습니다.
- 반드시 `KEY=value` 형태로 고정하고, `KEY = value`처럼 키에 공백을 넣지 마세요.

예시(권장):
```env
TEAMS_WEBHOOK_URL_NOTIFY=https://...
```

예시(문제 가능):
```env
TEAMS_WEBHOOK_URL_NOTIFY = https://...
```

### 3) Power Automate Flow에서 기대하는 payload 형식 불일치
- 현재 `send_simple_notify()`는 AdaptiveCard JSON을 AdaptiveCard 스키마로 보내서(요청 본문 JSON), Flow가 다른 스키마를 기대하면 4xx/5xx로 실패할 수 있습니다.
- 해결 방향:
  - Flow에서 AdaptiveCard payload를 받도록 구성
  - 또는 필요 시 `send_simple_notify()`에 “단순 텍스트 payload 모드” 옵션을 추가

### 4) Power Automate 실행 로그 확인
- 아래 실행(run)에서 HTTP 응답/바디를 확인해 실제 거절 사유를 찾을 수 있습니다.
- 링크: https://make.powerautomate.com/environments/Default-2a636433-b760-4cff-9c21-5f3123e95910/flows/95921edc-2418-4e09-95df-e91e99ae4c9f/runs/08584276948444080160985976009CU26
