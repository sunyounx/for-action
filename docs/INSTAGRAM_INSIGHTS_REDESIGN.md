# Instagram 인사이트 생성 로직 전면 개편 계획

> ✅ 구현 완료 (2025-03)

## 목표

1. **TF-IDF 기반 키워드 중심** – 새로운 트렌드 감지
2. **주목할 만한 영상 URL + 이유** – 퍼포먼스 마케터 관점, 광고 심의 준수

---

## 1. 키워드 중심 인사이트 (TF-IDF 스타일)

### 1-1. 단어 단위 파싱

| 미디어 타입 | 텍스트 소스 | 처리 방식 |
|-------------|-------------|-----------|
| **VIDEO** | 캡션 + 음성 전사 + EasyOCR 자막 | Kiwi 형태소 분석 → 명사/형용사 추출 |
| **IMAGE** | 캡션 + EasyOCR(이미지) | 동일 |
| **CAROUSEL** | 캡션 + 각 슬라이드 EasyOCR | 동일 |

- `analyzer.extract_keywords()` 재사용 (Kiwi 기반, 명사 NNG/NNP + 형용사 VA)
- 인스타 전용 stopwords 추가 (예: 인스타, 릴스, 스토리 등)
- **문서(doc)** = 게시물 1건, **용어(term)** = 추출된 단어

### 1-2. 트렌드 감지 기준 (TF-IDF 유사)

| 방식 | 설명 |
|------|------|
| **TF-IDF** | 당일 수집된 N개 게시물을 corpus로, sklearn TfidfVectorizer 적용 |
| **선정 기준** | TF-IDF 점수 상위 15~20개 키워드 (일반 stopwords 제외) |
| **대안** | IDF만 사용해 “여러 게시물에 등장하지만 흔하지 않은” 단어 강조 |

- 리뷰 analyzer의 `_compute_phrase_idf` 로직 참고
- 인스타는 **단어 단위**이므로 `TfidfVectorizer(analyzer=...)` 또는 Kiwi 토큰화 후 CountVectorizer + TfidfTransformer

### 1-3. 단어별 engagement 지표 (정보성)

- **선정에는 사용하지 않음** – 키워드 선정은 TF-IDF만 사용
- **표시용** – 각 키워드가 등장한 게시물들의 engagement 합산/평균

| 지표 | API 제공 여부 | 비고 |
|------|---------------|------|
| 좋아요 | O | like_count |
| 댓글 | O | comments_count |
| 조회수 | △ | Reels 한정, Business Discovery에서 미제공 가능 |
| 공유 | △ | API 미제공 가능 |

- **표시 형식**: `키워드 (♥합계 💬합계)` 또는 `키워드 · 등장 N건 · ♥평균 💬평균`
- 키워드 K가 등장한 게시물 집합 = `posts_containing_k`
- `engagement_sum = sum(like_count + comments_count for post in posts_containing_k)`

---

## 2. 주목할 만한 영상 URL + 이유

### 2-1. 퍼포먼스 마케터 관점

- **선정 기준**: 올더뮤 뮤신(일반식품) 퍼포먼스 마케팅에 활용 가치가 높은 콘텐츠
- **이유 작성**: Gemini 호출 1회
  - 입력: 당일 게시물 목록 (캡션, permalink, engagement, 미디어 타입)
  - 출력: 상위 3~5개 permalink + 각각 “주목할 만한 이유” 1~2문장

### 2-2. 광고 심의 페르소나 준수

- `copy_persona.INSIGHT_LEGAL_GUIDE` 적용
- 기능성·효능 직접 표현 금지, 허용 범위(생기, 빛, 리듬 등) 위주
- 선정 시 식품법 위반 소지 있는 콘텐츠는 제외

---

## 3. 구현 단계

### Phase A: 텍스트 추출 파이프라인 정리

| 작업 | 파일 | 내용 |
|------|------|------|
| A1 | `instagram_insights.py` | VIDEO: 전사 + 자막 추출 함수 분리 (콘텐츠 텍스트만 반환) |
| A2 | `subtitle_extractor.py` | IMAGE용 `extract_text_from_image(path)` 추가 (EasyOCR) |
| A3 | `instagram_insights.py` | 게시물별 `content_text` 생성 (캡션 + 전사 + OCR) |

### Phase B: TF-IDF 키워드 + engagement

| 작업 | 파일 | 내용 |
|------|------|------|
| B1 | `instagram_insights.py` 또는 `instagram_keywords.py` (신규) | Kiwi로 게시물별 단어 추출 |
| B2 | 동일 | TfidfVectorizer 적용, 상위 15~20 키워드 선정 |
| B3 | 동일 | 키워드별 engagement 집계 (like_count, comments_count) |
| B4 | 동일 | 출력: `[(keyword, tfidf_score, like_sum, comment_sum, doc_count), ...]` |

### Phase C: 주목할 만한 영상 선정

| 작업 | 파일 | 내용 |
|------|------|------|
| C1 | `instagram_insights.py` | Gemini 프롬프트: 당일 게시물 → 상위 3~5개 permalink + 이유 |
| C2 | 동일 | `INSIGHT_LEGAL_GUIDE` 포함, 퍼포먼스 마케터 관점 지시 |

### Phase D: Teams 전송 포맷 변경

| 작업 | 파일 | 내용 |
|------|------|------|
| D1 | `notifier.py` | `send_instagram_daily_insights` 시그니처 변경 |
| D2 | 동일 | 섹션 1: 🔑 트렌드 키워드 (키워드 | ♥합계 💬합계) |
| D3 | 동일 | 섹션 2: 🎯 주목할 만한 영상 (URL + 이유) |

---

## 4. 데이터 흐름 (신규)

```
daily_df (당일 게시물)
    │
    ├─► 게시물별 content_text 추출 (캡션 + 전사 + OCR)
    │
    ├─► [1] TF-IDF 키워드
    │       • Kiwi 토큰화 → TfidfVectorizer
    │       • 상위 15~20 키워드
    │       • 키워드별 engagement 집계 (정보성)
    │
    └─► [2] 주목할 만한 영상
            • Gemini: 게시물 목록 → 상위 3~5개 + 이유
            • 식품법 준수 필터
    │
    └─► notifier: 키워드 섹션 + 영상 섹션 → Teams
```

---

## 5. 기존 제거/변경

| 제거 | 이유 |
|------|------|
| `generate_copies_from_content` (인스타용) | 키워드+카피 생성 → TF-IDF 키워드 + 주목 영상으로 대체 |
| `pick_best_insights` | 주목 영상 선정 로직으로 대체 |
| `summarize_media_audio` / `summarize_media_image` | 요약 대신 전사+OCR 텍스트만 사용 |

| 유지 | 용도 |
|------|------|
| `get_audio_transcript` | VIDEO 음성 전사 |
| `extract_subtitles_from_video` | VIDEO 자막 |
| `extract_text_from_image` (신규) | IMAGE OCR |
| `copy_persona.INSIGHT_LEGAL_GUIDE` | 광고 심의 준수 |

---

## 6. 의존성

- 기존: `kiwipiepy`, `scikit-learn`, `easyocr`, `pydub`, `google-generativeai`
- 추가: 없음 (기존 analyzer의 extract_keywords, TfidfVectorizer 활용)
