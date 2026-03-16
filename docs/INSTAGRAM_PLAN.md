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
