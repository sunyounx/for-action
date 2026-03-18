# Instagram 인사이트 파이프라인 성능 개선

> 현재 병목: **순차 처리** + **Gemini 전사** + **EasyOCR(CPU)** + **프레임 과다**

## ✅ 적용 완료 (2025-03)

| 항목 | 변경 |
|------|------|
| 병렬 처리 | `extract_content_for_all_posts` ThreadPoolExecutor (max_workers=3) |
| VIDEO 모드 | `INSTAGRAM_VIDEO_MODE` env: `transcript` \| `ocr` \| `both` \| `gemini`(1회 API, 가장 빠름) |
| OCR 프레임 | fps 1.0→0.5, max_frames 60→15 |
| 미디어 다운로드 | 파일 있으면 스킵 |
| 키워드 제거 리스트 | `data/instagram_keyword_exclude.txt` (한 줄에 한 단어, 직접 편집) |

**CPU 병렬:** ThreadPool 사용. Gemini 대기(I/O) 중 다른 스레드가 EasyOCR 실행. PyTorch 연산 시 GIL 해제 → CPU에서도 병렬 효과.

### 벤치마크 기록

실행 시 콘솔 + `data/instagram_benchmark.txt`에 각 단계 소요 시간 기록:

| 단계 | 설명 |
|------|------|
| fetch_posts_by_date | API 호출 + 미디어 다운로드 |
| extract_insights_for_posts | 텍스트 추출 + TF-IDF + 주목 영상 |
| ├ 텍스트 추출 | 전사 + OCR (병렬) |
| ├ TF-IDF | 키워드 계산 |
| ├ 주목 영상 선정 | Gemini 호출 |
| pick_top_for_teams | notable 선택 |
| send_instagram_daily_insights | Teams 전송 |

---

## 1. 병렬 처리 (효과: ★★★★★)

### 1-1. 게시물별 텍스트 추출 병렬화

**현재:** `extract_content_for_all_posts`가 `for i, row in df.iterrows()` 순차 처리

```python
# instagram_insights.py - 현재
for i, row in df.iterrows():
    text = extract_content_text_for_post(row.to_dict(), DATA_DIR)
```

**개선:** `concurrent.futures.ThreadPoolExecutor` 또는 `ProcessPoolExecutor`

```python
from concurrent.futures import ThreadPoolExecutor, as_completed

def extract_content_for_all_posts(posts_df: pd.DataFrame, max_workers: int = 4) -> pd.DataFrame:
    df = posts_df.copy()
    rows = [row.to_dict() for _, row in df.iterrows()]
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futures = {ex.submit(extract_content_text_for_post, r, DATA_DIR): i for i, r in enumerate(rows)}
        texts = [None] * len(rows)
        for f in as_completed(futures):
            i = futures[f]
            texts[i] = f.result()
    df["content_text"] = texts
    return df
```

- **주의:** Gemini API는 rate limit 있음 → `max_workers=2~3` 권장
- **대안:** VIDEO만 병렬, IMAGE는 순차 (Gemini 호출이 VIDEO에만 있음)

---

### 1-2. 미디어 다운로드 병렬화

**현재:** `_flatten_media` 내 `_download_media` 순차 호출

**개선:** `ThreadPoolExecutor`로 다운로드 병렬화 (I/O bound)

---

## 2. VIDEO 처리 최적화 (효과: ★★★★★)

### 2-1. 전사 vs OCR 선택 / 캡션 우선

**현재:** VIDEO마다 ① 오디오 추출 → ② Gemini 전사 → ③ 60프레임 EasyOCR

**개선 A – 캡션만 사용 (가장 빠름):**
- 캡션에 핵심 키워드 대부분 포함
- `content_text = caption` 만 사용 시 VIDEO 처리 **완전 스킵**
- 옵션: `--caption-only` 플래그

**개선 B – 전사 OR OCR (둘 다 X):**
- 전사와 OCR 중 **하나만** 실행 (둘 다 하지 않음)
- 전사가 품질 좋음 → 전사만 사용, OCR 스킵
- 또는 OCR만 (전사 스킵) → API 비용·시간 절감

**개선 C – OCR 프레임 수 대폭 축소:**
- 현재: `fps=1.0`, `max_frames=60` → 60초 영상 = 60장 OCR
- 변경: `fps=0.5` (2초당 1장), `max_frames=15` → 15장만
- 또는 5초 간격 샘플링 (0초, 5초, 10초, …)

---

### 2-2. Gemini 전사 배치/스트리밍

**현재:** 영상 1개당 upload + generate_content 1회 (순차)

**개선:**
- `genai.upload_file`은 비동기 대기 가능 → 업로드만 먼저 하고 나중에 generate
- 여러 영상 오디오를 한 번에 업로드 후, `generate_content` 병렬 호출 (rate limit 내)

---

### 2-3. 오디오 추출 최적화

**현재:** pydub으로 전체 영상 로드 후 mp3 변환

**개선:**
- ffmpeg 직접 호출: `ffmpeg -i video.mp4 -vn -acodec libmp3lame -ar 16000 -ac 1 -t 60`
- `-t 60`: 최대 60초만 (긴 영상 자르기)
- `-ar 16000`: 전사용으로 16kHz면 충분

---

## 3. EasyOCR 최적화 (효과: ★★★★)

### 3-1. GPU 사용

**현재:** `easyocr.Reader(..., gpu=False)`

**개선:** `gpu=True` (CUDA 있으면)

```python
_ocr_reader = easyocr.Reader(["ko", "en"], gpu=True, verbose=False)
```

- GPU 있으면 5~10배 이상 단축 가능

---

### 3-2. 프레임 해상도 축소

**현재:** ffmpeg `-q:v 2` (고화질)

**개선:** `-vf "scale=640:-1,fps=0.5"` 등으로 해상도·fps 동시 축소
- OCR은 640px 정도로도 충분
- 프레임 수·해상도 줄이면 OCR 시간 감소

---

### 3-3. OCR 결과 캐시

**현재:** 매 실행마다 동일 영상 재처리

**개선:** `media_id` + `content_hash` 기준으로 OCR 결과 캐시 (JSON/SQLite)
- `data/insta_ocr_cache/` 경로에 `{media_id}.json` 저장
- `local_path` 존재 + 캐시 있으면 OCR 스킵

---

## 4. API / 네트워크 (효과: ★★★)

### 4-1. Instagram API

**현재:** `fetch_all_targets`에서 계정마다 `time.sleep(1)`

**개선:**
- `limit_per_account`가 4로 작음 → 필요 시 유지
- 페이지네이션 `time.sleep(0.5)` → 0.3초로 축소 (실패 시 재시도)

---

### 4-2. 미디어 다운로드 스킵

**현재:** `_flatten_media`에서 매번 `_download_media` 호출

**개선:** `save_path` 존재 시 이미 다운로드된 파일 재사용

```python
if save_path.exists():
    local_path = str(save_path.relative_to(DATA_DIR))
else:
    if _download_media(media_url, save_path):
        local_path = ...
```

---

## 5. TF-IDF / 키워드 (효과: ★★)

### 5-1. 리뷰 corpus 로드 캐시

**현재:** `compute_tfidf_keywords` 호출마다 `_load_review_corpus()` → parquet 읽기

**개선:** 모듈 레벨 캐시 (날짜 기준 TTL)

```python
_review_corpus_cache = None
_review_corpus_mtime = 0

def _load_review_corpus():
    global _review_corpus_cache, _review_corpus_mtime
    mtime = REVIEWS_CACHE_PATH.stat().st_mtime if REVIEWS_CACHE_PATH.exists() else 0
    if _review_corpus_cache is not None and mtime == _review_corpus_mtime:
        return _review_corpus_cache
    # ... load ...
    _review_corpus_cache = corpus
    _review_corpus_mtime = mtime
    return corpus
```

---

### 5-2. Kiwi 키워드 캐시

**현재:** `extract_keywords`가 `instagram_keywords.py`에서 매번 호출

**개선:** `analyzer.extract_keywords_cached` 사용 (이미 있음)

---

## 6. 구조적 개선 (효과: ★★★★)

### 6-1. 게시물 수 제한

**현재:** `limit_per_account=4` (fetch_posts_by_date)

**개선:** 이미 4개로 제한됨. VIDEO 비율이 높으면 2~3개로 줄여서 처리량 감소

---

### 6-2. IMAGE만 처리

**현재:** VIDEO + IMAGE 모두 처리

**개선:** `--image-only` 옵션 → IMAGE만 OCR, VIDEO 전사·OCR 스킵
- 당일 게시물이 대부분 IMAGE면 체감 속도 크게 개선

---

### 6-3. 단계별 스킵 옵션

```bash
# 캡션만 사용 (가장 빠름)
python run_instagram_daily.py --caption-only

# 전사만 (OCR 스킵)
python run_instagram_daily.py --no-ocr

# OCR만 (전사 스킵)
python run_instagram_daily.py --no-transcript
```

---

## 7. 구현 우선순위 요약

| 순위 | 항목 | 예상 효과 | 난이도 |
|------|------|----------|--------|
| 1 | VIDEO: 전사 OR OCR만 사용 (둘 다 X) | ★★★★★ | 낮음 |
| 2 | OCR 프레임 수 축소 (60→15) | ★★★★ | 낮음 |
| 3 | 텍스트 추출 병렬화 (ThreadPool) | ★★★★ | 중간 |
| 4 | 미디어 다운로드 스킵 (이미 있으면) | ★★★ | 낮음 |
| 5 | EasyOCR GPU 사용 | ★★★★ | 낮음 (CUDA 필요) |
| 6 | OCR 결과 캐시 | ★★★ | 중간 |
| 7 | 오디오 최대 60초만 추출 | ★★ | 낮음 |
| 8 | 리뷰 corpus 캐시 | ★ | 낮음 |

---

## 8. 예상 체감 시간 (게시물 10건, VIDEO 4건 가정)

| 단계 | 현재 | 개선 후 (1+2+3 적용) |
|------|------|----------------------|
| 미디어 다운로드 | ~30초 | ~15초 (스킵) |
| VIDEO 전사 | ~60초 (4건×15초) | ~30초 (2건만) |
| VIDEO OCR | ~120초 (4건×60프레임) | ~20초 (15프레임) |
| IMAGE OCR | ~20초 | ~20초 |
| TF-IDF + Gemini | ~15초 | ~15초 |
| **합계** | **~5분** | **~1.5분** |
