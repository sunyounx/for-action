# 디비전 적용 — 요구사항 정리

다른 디비전(브랜드·팀)에 붙일 때 **역할을 나눈 정리**입니다.

| 누가 | 무엇을 |
|------|--------|
| **디비전(또는 데이터 담당)** | 주로 **구글 시트** (URL, 탭, 컬럼, 서비스 계정 공유) + 브랜드 문구가 바뀌면 그에 맞는 **텍스트/가이드** |
| **담당자(나)** | **`GEMINI_API_KEY`**, **Teams 웹훅·딥링크**, `.env`/GitHub 시크릿, 인스타 키(쓰면), 서비스 계정 JSON 배치, 코드·프롬프트 반영 |

즉 **제미나이 키·팀즈 알림은 디비전에서 받을 필요 없고**, 전부 담당자가 붙이면 됩니다.

---

## 1. 데이터 (Google Sheets)

**필수로 받을 것**

- 디비전용 **스프레드시트 URL**
- 데이터가 있는 **워크시트(탭) 이름** (정확한 문자열)
- 그 시트에 파이프라인용 **서비스 계정 이메일** 공유(편집자) — 이미 쓰는 SA가 있으면 그 주소만 전달

**시트 헤더 (1행)**

**최소 시트 (자동 매핑됨):** 아래만 있어도 동작합니다. 로더가 표준 컬럼으로 맞춥니다.

| 시트 컬럼 (예) | 파이프라인 표준명 |
|----------------|-------------------|
| `review` (본문) | `content` |
| `Date_`, `날짜`, `review_date` 등 | `date` |
| `review_emotion`, `sentiment` 등 | `감정 분석` |
| `product_id`, `product_name` | 그대로 사용 |

그 외 **표준 스키마**에 있던 컬럼(`acnt_nm`, `review_id`, `user_id` …)은 없으면 빈 값·임시 `id`로 채워져 검증만 통과합니다. 나중에 그 컬럼이 분석에 꼭 필요해지면 시트에 추가하거나 매핑을 늘리면 됩니다.

---

## 2. API·비밀값 — **담당자가 설정** (.env / GitHub 시크릿 등)

디비전에서 API 키·웹훅을 줄 필요 없음. **내 계정/내 팀 채널 기준으로 넣으면 됨.**

**시트 연결 (디비전 시트 URL은 여기에만)**

- `GOOGLE_SHEETS_URL`, `GOOGLE_SHEETS_WORKSHEET`
- 서비스 계정 JSON + `GOOGLE_CREDENTIALS_PATH` (CI면 Base64 시크릿 등)

**Gemini (내 키)**

- `GEMINI_API_KEY` — 디비전용으로 따로 발급할 필요 없이, 담당자 키로 통일해도 됨 (과금·쿼터만 조직 정책에 맞게)

**Teams 알림 (내가 웹훅·링크 발급)**

- `TEAMS_WEBHOOK_URL` — 메인 리포트 카드
- (쓰면) `TEAMS_WEBHOOK_URL_NOTIFY` — 짧은 알림
- (쓰면) `LABS_DEEP_LINK` — 카드 「해당 채널로 이동」

**Instagram 쓸 때만** (역시 담당자/공용 자격으로 설정)

- `INSTAGRAM_ACCESS_TOKEN`, `INSTAGRAM_USER_ID`, `INSTAGRAM_TARGETS`
- (선택) `INSTAGRAM_VIDEO_MODE`

**선택·운영**

- `FFMPEG_PATH`, `INSTAGRAM_IDF_MAX_DOCS`, `REVIEWS_CORPUS_MAX_DOCS`

변수 전체: [`src/config.py`](../src/config.py), 샘플: [`.env.example`](../.env.example)

---

## 3. 브랜드·프롬프트 (코드 반영 요구)

디비전마다 제품·카피 톤·법무 가이드가 다르면 **아래를 그 디비전용으로 바꿀 정보를 요구**하면 됨 (문장/불릿으로 넘겨도 됨).

| 반영 위치 | 무엇을 정해 줄지 |
|-----------|------------------|
| [`src/copy_persona.py`](../src/copy_persona.py) | 제품 요약·법무·톤 (`COPY_PERSONA_PROMPT_BY_BRAND` 등), 인스타 주목 게시물 문구 (`notable_posts_intro_for_brand` / `INSIGHT_LEGAL_GUIDE_BY_BRAND`) |
| [`src/notifier.py`](../src/notifier.py) | Teams에 노출할 **페르소나 표시 이름**이 바뀌면 알려줘야 함 (`copy_generator` 결과 키와 맞춰야 함) |

---

## 4. 인수인계용 한 줄 체크 (복사)

**디비전 쪽**

- [ ] 시트 URL + 탭명 + 서비스 계정 공유
- [ ] 컬럼이 최소 스키마(또는 기존 표준)에 맞는지
- [ ] 브랜드/법무/인스타 관점 문구가 바뀌면 텍스트로 전달

**담당자(나) 쪽**

- [ ] `.env` / 시크릿: `GEMINI_API_KEY`(내 것), `GOOGLE_SHEETS_*`, 자격증명
- [ ] Teams: 웹훅(들) + (선택) `LABS_DEEP_LINK`
- [ ] 인스타 쓰면 토큰·ID·타깃
- [ ] `copy_persona`·프롬프트 등 코드 반영

---

## 5. 멀티 브랜드 (올더뮤 URL + 메노킨 URL 각각 인스타·리뷰·팀즈)

`.env`에 **`PIPELINE_BRANDS_JSON`** (한 줄 JSON 배열)을 넣고 `python main.py --source sheets` 로 실행합니다.

- 브랜드 순서대로 **인스타 일일 인사이트 → 해당 시트 리뷰 분석 → Teams** 가 반복됩니다.
- 각 브랜드에 **`google_sheets_url`** 과 **`instagram_targets`**(계정명 쉼표)를 넣습니다.
- **`teams_webhook_url`** / **`teams_webhook_url_notify`** / **`deep_link`** 를 JSON에 안 넣어도 됩니다. `.env`에 브랜드 `id`의 **대문자 접두어**로 넣으면 자동 병합됩니다.  
  예: `id`가 `older` → `OLDER_WEBHOOK_URL`, `OLDER_WEBHOOK_URL_NOTIFY`, `OLDER_LABS_DEEP_LINK` / `menokin` → `MENOKIN_WEBHOOK_URL`, …  
  (`{ID}_TEAMS_WEBHOOK_URL` 형식도 지원.) JSON에 값이 있으면 JSON이 우선이고, 비어 있을 때만 ENV가 채웁니다. 모두 없으면 전역 `TEAMS_WEBHOOK_URL` / `TEAMS_WEBHOOK_URL_NOTIFY` / `LABS_DEEP_LINK` 로 폴백.
- JSON에 넣을 경우: **`deep_link`** / **`teams_deep_link`** / **`labs_deep_link`** (동일 의미).
- 브랜드별 카피·법무 가이드는 [`src/copy_persona.py`](../src/copy_persona.py)의 `*_BY_BRAND` 딕셔너리에 `id` 키로 추가합니다.
- JSON이 없으면 기존처럼 단일 `.env` 시트·인스타만 사용합니다.

예시는 [`.env.example`](../.env.example) 주석 참고.

---

## 6. 참고

- 인스타 파이프라인: [`docs/INSTAGRAM_PLAN.md`](INSTAGRAM_PLAN.md)
- 일반 실행: [`README.md`](../README.md)
