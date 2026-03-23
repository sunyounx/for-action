---
name: 브랜드별 딥링크 라우팅
overview: 브랜드별로 성공 카드(DEEP_LINK/WEBHOOK/NOTIFY)와 오류 알림까지 정확히 분리하고, MENOKIN처럼 review_id가 없는 시트를 위한 안정적 review_id 생성, 브랜드별 copy_persona 프롬프트 분기를 추가하는 구현 계획을 수립합니다.
todos:
  - id: t1_notifier_deep_link_param
    content: "`src/notifier.py`에서 deep_link/웹훅/notify/error를 인자로 받고 AdaptiveCard Action.OpenUrl에 주입하도록 시그니처 확장"
    status: completed
  - id: t2_brand_config_deep_link_field
    content: "`PIPELINE_BRANDS_JSON` 스키마에 브랜드별 deep_link 필드 추가 및 config loader 반영"
    status: completed
  - id: t3_run_instagram_deep_link_wire
    content: "`run_instagram_daily.py`에서 brand deep_link를 받아 `send_instagram_daily_insights(... deep_link=...)`로 전달"
    status: completed
  - id: t4_main_brand_success_and_error_routing
    content: "`main.py`에서 브랜드별 성공(리포트+notify) 및 catch된 오류를 브랜드 deep_link/웹훅으로 라우팅"
    status: completed
  - id: t5_dataloader_deterministic_review_id
    content: "`src/data_loader.py` normalize 단계에서 review_id/id 없을 때 deterministic stable hash 기반 review_id 생성으로 교체"
    status: completed
  - id: t6_brand_copy_persona_prompt_split
    content: "`src/copy_persona.py`/`src/copy_generator.py`에 brand_id 기반 프롬프트/법무 가이드 분기 추가 및 main 호출부에 brand_id 전달"
    status: completed
  - id: t7_two_brand_smoke_test
    content: "올더뮤/메노킨 2브랜드 로컬 스모크: (1) deep_link url 다름 (2) 오류 라우팅 (3) stable review_id (4) brand별 프롬프트 반영"
    status: completed
isProject: false
---

# 브랜드별 딥링크/NOTIFY/에러 + MENOKIN review_id + copy_persona 분기

## 목표

- AGL(올더뮤)와 MENOKIN을 **동일 실행에서 각각**:
  - 리뷰 분석 결과를 해당 브랜드 카드로 전송
  - 인스타그램 일일 인사이트도 해당 브랜드 딥링크/웹훅으로 전송
  - 오류 발생 시에도 해당 브랜드 기준으로 알림
- MENOKIN 시트에 `review_id`가 없더라도, **deterministic(재현 가능)** 한 `review_id/id`를 만들어 corpus dedupe/일간 분리 품질을 개선
- copy_persona(법무 가이드/Tone 포함)가 브랜드별로 다를 수 있으므로, **brand_id에 따라 Gemini 프롬프트를 분기**

## 현재 코드에서 확인된 격차(추가 구현 포인트)

- `src/notifier.py`의 `_apply_labs_channel_actions()`는 전역 `LABS_DEEP_LINK`만 사용 → 브랜드별 딥링크를 인자로 받아야 함.
- `send_error_to_teams()`는 웹훅/딥링크를 인자로 받지 않음 → 오류도 브랜드별로 보내려면 시그니처 확장이 필요.
- `src/data_loader.py`는 `review_id/id`가 없을 때 `__row_{i}`로 생성 → 멀티 브랜드 실행/캐시 환경에서 품질 저하 가능. MENOKIN에 대해 안정 해시 기반 생성이 필요.
- `src/copy_persona.py`/`src/copy_generator.py`는 현재 단일 프롬프트 구성. 브랜드별로 별도 프롬프트 소스가 필요.

## 아키텍처(데이터/호출 흐름)

```mermaid
flowchart TB
  subgraph Main
    MainLoop[main.py: brand loop]
    MainLoop --> LoadReviews[load_data(sheets): normalize + review_id 생성]
    MainLoop --> Instagram[run_instagram_daily: targets fetch]
  end

  LoadReviews --> NLP[run_analysis]
  NLP --> TeamsReport[send_to_teams: brand-specific webhook + deep link]

  Instagram --> InstaInsights[extract_insights_for_posts]
  InstaInsights --> InstaTeams[send_instagram_daily_insights: brand-specific webhook + deep link]

  MainLoop --> ErrorHandler[예외 발생 시 send_error_to_teams: brand-specific webhook + deep link]

  TeamsReport --> AdaptiveCard
  InstaTeams --> AdaptiveCard
```

## 구현 범위와 파일 단위 계획

### 1) 브랜드별 `DEEP_LINK`/웹훅/NOTIFY를 인자로 라우팅

- 파일: `src/notifier.py`
  - `_apply_labs_channel_actions(card_content)`를 **deep_link 인자**를 받도록 변경
    - 예: `_apply_labs_channel_actions(card_content: dict, deep_link: str | None)`
  - `send_to_teams(...)` 시그니처에
    - `webhook_url: str | None = None`
    - `brand_label: str | None = None`
    - `deep_link: str | None = None`
    를 추가하고 내부에서 `deep_link`를 `_apply_labs_channel_actions`에 주입
  - `send_instagram_daily_insights(...)`, `send_error_to_teams(...)`, `send_simple_notify(...)`도
    - 성공 카드: (brand deep_link + brand webhook)
    - 오류 카드: (brand webhook + brand deep_link)
    - NOTIFY: (brand notify webhook)
    형태로 **인자 주입**이 가능하도록 확장
- 파일: `run_instagram_daily.py`
  - `run_instagram_daily_for_date(..., teams_webhook_url, title_override, instagram_targets, ...)`에 **deep_link 인자**를 추가
  - `send_instagram_daily_insights(... webhook_url=..., deep_link=...)`로 연결
- 파일: `main.py`
  - 브랜드 루프에서 브랜드별
    - `teams_webhook_url` (성공)
    - `teams_webhook_url_notify` (notify)
    - `deep_link` (성공 카드)
    - 그리고 예외 catch에서 `send_error_to_teams(... deep_link ...)`
    로직을 사용하도록 연결
- 설정 스키마(환경변수)
  - `PIPELINE_BRANDS_JSON` 각 객체에 deep_link 필드 추가(예시):
    - `teams_deep_link` 또는 `labs_deep_link`
  - 기존 전역 `LABS_DEEP_LINK`는 fallback으로 유지

### 2) MENOKIN처럼 `review_id`가 없을 때 안정적 생성

- 파일: `src/data_loader.py`
  - `normalize_review_sheet_columns()`에서
    - `review_id/id`가 없는 경우 `__row_{i}` 대신 deterministic id 생성
  - MENOKIN 입력 예시(`product_id, product_name, review, review_emotion, Date_`)를 기준으로,
    - `review_id = stable_hash(product_id + '|' + content + '|' + date + '|' + product_name + '|' + 감정 분석)`
    - 그리고 `id`/`review_id`에 동일 값을 넣기
  - stable 해시 구현은 기존 `hashlib.sha256` 사용
  - 목적: corpus dedupe와 “오늘 리뷰 제외” 로직의 정확도를 개선

### 3) 브랜드별 copy_persona 프롬프트/법무 가이드/Tone 분기

- 파일: `src/copy_persona.py`
  - 기존 단일 프롬프트를 brand_id별로 분리할 수 있는 구조 도입
    - 예: `COPY_PERSONA_PROMPT_BY_BRAND: dict[str, str]`
    - `EXTRACT_LEGAL_GUIDE_BY_BRAND: dict[str, str]`
    - (사용자 제공 페르소나 양식에 맞게) `PERSONAS_BY_BRAND` 또는 persona desc 맵이 필요하면 같이 분리
  - brand_id가 없으면 기존 단일 프롬프트(호환성) 사용
- 파일: `src/copy_generator.py`
  - `generate_copies(analysis_results, personas=None)`에 `brand_id` 인자 추가
  - `extract_special_expressions(...)`에도 `brand_id` 인자 추가
  - Gemini prompt 구성 시
    - `COPY_PERSONA_PROMPT_BY_BRAND[brand_id]`
    - `EXTRACT_LEGAL_GUIDE_BY_BRAND[brand_id]`
    를 사용하도록 변경
- 파일: `main.py`
  - brand 루프에서 `generate_copies`, `extract_special_expressions` 호출 시 `brand_id` 전달

### 4) 검증 플랜(로컬 스모크 + dry-run)

- 파일: (선택) 간단한 디버그 출력/검수
  - 로컬에서 2브랜드(올더뮤/메노킨) 시트 각각으로 실행
  - 확인 항목:
    - Teams 카드에 들어가는 `Action.OpenUrl`의 url이 브랜드별로 다름
    - 성공 카드 뿐 아니라 오류 발생 시에도 brand webhook으로 전송되는지 확인
    - MENOKIN의 `review_id/id`가 stable하게 생성되는지(동일 입력에서 동일 hash인지) 확인
    - Gemini prompt에 브랜드별 법무 가이드/Tone 문구가 반영되는지(프롬프트 로그를 제한적으로 출력)

## 사용자 제공/결정이 필요한 입력

- `PIPELINE_BRANDS_JSON`에 포함할 deep_link 필드명(예: `teams_deep_link` vs `labs_deep_link`)을 확정
- brand별 copy_persona 양식 텍스트(제품 정보/법무 가이드/Tone)
  - “페르소나 양식은 제공”이라고 하셨으므로, 코드가 어떤 shape을 기대하는지에 맞춰 전달

## 리스크/주의

- `review_id` 생성 키를 너무 적게 잡으면 충돌(동일 review 텍스트 반복)이 생길 수 있음 → `product_id + date + content` 조합 권장
- 프롬프트 로그는 민감정보를 포함하지 않도록 요약/필드 제한

