import json
import os
import time

import google.generativeai as genai
import pandas as pd

from src.config import GEMINI_API_KEY
from src.copy_persona import copy_persona_prompt_for_brand, extract_legal_guide_for_brand

genai.configure(api_key=GEMINI_API_KEY)
model = genai.GenerativeModel("gemini-2.5-flash")
model_fast = genai.GenerativeModel("gemini-2.5-flash")

PERSONAS = {
    "20대 여성 인스타그램": "20대 여성이 인스타그램에서 쓸 법한 캐주얼하고 감성적인 말투. 이모지와 줄임말 자연스럽게 사용.",
    "30~40대 여성 블로그": "30~40대 여성이 네이버 블로그에서 솔직하게 쓰는 후기 말투. 신뢰감 있고 진정성 있게.",
    "광고 카피라이터": "전문 광고 카피라이터처럼 짧고 임팩트 있는 한 줄 카피. 소비자의 욕구를 자극하는 문구.",
    "숏폼 영상 후킹": "틱톡/릴스 숏폼 영상의 첫 3초 후킹 멘트. 궁금증을 유발하고 스크롤을 멈추게 하는 문구.",
}


def _call_gemini(prompt, label="Gemini", generation_config=None, use_model=None):
    """Gemini API를 호출하고, 일시적 Rate Limit 시에만 재시도합니다."""
    target_model = use_model or model
    # 타임아웃이 없으면 응답 없는 호출 하나가 01시 계산 전체를 멈춰 세워 이후 브랜드가 적재되지 않는다.
    request_timeout = max(1.0, float(os.getenv("GEMINI_REQUEST_TIMEOUT_SEC", "90")))
    for attempt in range(3):
        try:
            response = target_model.generate_content(
                prompt, generation_config=generation_config,
                request_options={"timeout": request_timeout},
            )
            return response.text.strip()
        except Exception as e:
            err_str = str(e)
            if "quota" in err_str.lower() or "billing" in err_str.lower():
                print(f"  [{label}] API 쿼터 초과 - 재시도 없이 건너뜁니다.")
                return None
            if "429" in err_str and attempt < 2:
                wait = 10 * (attempt + 1)
                print(f"  [{label}] Rate Limit - {wait}초 대기 후 재시도... ({attempt + 1}/3)")
                time.sleep(wait)
            else:
                print(f"  [{label}] 오류: {err_str.split(chr(10))[0]}")
                return None
    return None


_GENERIC_EXPR_LABELS = {"표현", "**표현**", "인상적인 표현", "**인상적인 표현**"}


def _parse_expression_lines_legacy(text: str) -> list[dict]:
    results = []
    for line in text.split("\n"):
        line = line.strip()
        if not line or not line[0].isdigit():
            continue
        line = line.lstrip("0123456789.)")
        parts = line.split("|", 1)
        expr = parts[0].strip().strip('"').strip("'").strip("*")
        reason = parts[1].strip() if len(parts) > 1 else ""
        if expr in _GENERIC_EXPR_LABELS or expr == "표현":
            if reason:
                expr = reason.strip().strip('"').strip("'")
                reason = ""
            else:
                continue
        if expr:
            results.append({"expression": expr, "reason": reason})
    return results


def _parse_expression_json(text: str) -> list[dict]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        first_nl = cleaned.find("\n")
        last_fence = cleaned.rfind("```", 3)
        if first_nl != -1 and last_fence > first_nl:
            cleaned = cleaned[first_nl + 1:last_fence].strip()
    try:
        data = json.loads(cleaned)
        if isinstance(data, dict) and len(data) == 1:
            val = next(iter(data.values()))
            if isinstance(val, list):
                data = val
        if not isinstance(data, list):
            raise ValueError("not a list")
        results = []
        for item in data:
            if not isinstance(item, dict):
                continue
            expr = str(item.get("expression", "")).strip().strip("*")
            reason = str(item.get("reason", "")).strip()
            if expr and expr not in _GENERIC_EXPR_LABELS:
                results.append({"expression": expr, "reason": reason})
        if results:
            return results
    except (json.JSONDecodeError, ValueError, TypeError) as e:
        print(f"  [표현 파서] JSON 파싱 실패 → 텍스트 fallback: {e}")
    return _parse_expression_lines_legacy(text)


def extract_special_expressions(
    df=None,
    phrases=None,
    reviews=None,
    top_n=10,
    brand_id: str | None = None,
):
    """[API 호출 1/2] 어구 또는 리뷰 전체에서 광고에 쓸 만한 인상적인 표현을 선택합니다.

    - reviews: 리뷰 전체 텍스트 리스트 (신규, 테스트용)
    - phrases: 어구 목록 (기존)
    - df: phrases 없을 때 extract_review_phrases로 추출
    """
    # [신규] 리뷰 전체 기반
    legal_guide = extract_legal_guide_for_brand(brand_id)
    if reviews is not None:
        if not reviews:
            return []
        review_block = "\n".join(f"- {r[:500]}" for r in reviews[:80])  # 리뷰당 500자 제한, 최대 80건
        n_items = len(reviews[:80])
        prompt = f"""아래는 뷰티/건강기능식품 고객 리뷰 {n_items}개입니다.
각 리뷰에서 광고 카피 소재로 활용할 수 있는, 인상적이고 독특한 표현(문장 또는 구)을 추출해 최대 {top_n}개 골라주세요.
{legal_guide}
선정 기준:
- "좋아요", "맛있어요", "배송 빨라요", "효과 좋아요" 같은 뻔한 표현은 반드시 제외
- 구체적 경험 묘사 (Before→After 변화, 신체 부위 구체 언급)
- 생생한 비유, 감탄, 감정 표현
- 개인적 스토리가 담긴 문장

반드시 아래 JSON 배열 형식으로만 출력하세요. 다른 텍스트 없이 JSON만 출력하세요:
[{{"expression": "실제 표현 텍스트", "reason": "선정이유"}}, ...]

---
리뷰 목록:
{review_block}"""
        _expr_gen_config = genai.GenerationConfig(response_mime_type="application/json")
        text = _call_gemini(prompt, "표현 추출", generation_config=_expr_gen_config, use_model=model_fast)
        if not text:
            return []
        results = _parse_expression_json(text)
        return results[:top_n]

    # [기존] 어구 단위 기반
    if phrases is None and df is not None:
        from src.analyzer import extract_review_phrases
        phrases = extract_review_phrases(df)

    if not phrases:
        return []

    phrase_block = "\n".join(f"- {p}" for p in phrases[:150])
    n_phrases = len(phrases[:150])
    prompt = f"""아래는 뷰티/건강기능식품 고객 리뷰에서 추출한 어구 {n_phrases}개입니다.
이 중에서 광고 카피 소재로 활용할 수 있는, 인상적이고 독특한 표현을 최대 {top_n}개 골라주세요.
{legal_guide}
중요: 가능한 한 많이 선택해주세요. 어구가 10개 미만이면 뻔한 표현만 제외하고 전부 나열해주세요.

선정 기준:
- "좋아요", "맛있어요", "배송 빨라요", "효과 좋아요" 같은 뻔한 표현은 반드시 제외
- 구체적 경험 묘사 (Before→After 변화, 신체 부위 구체 언급)
- 생생한 비유, 감탄, 감정 표현
- 개인적 스토리가 담긴 문장

반드시 아래 JSON 배열 형식으로만 출력하세요. 다른 텍스트 없이 JSON만 출력하세요:
[{{"expression": "실제 표현 텍스트", "reason": "선정이유"}}, ...]

---
어구 목록:
{phrase_block}"""

    _expr_gen_config = genai.GenerationConfig(response_mime_type="application/json")
    text = _call_gemini(prompt, "표현 추출", generation_config=_expr_gen_config, use_model=model_fast)
    if not text:
        return []

    results = _parse_expression_json(text)
    return results[:top_n]


def generate_copies(analysis_results, personas=None, brand_id: str | None = None):
    """[API 호출 2/2] 모든 페르소나의 카피를 1회 호출로 생성합니다."""
    if personas is None:
        personas = PERSONAS

    persona_prompt = copy_persona_prompt_for_brand(brand_id)

    keywords = []
    if "tfidf" in analysis_results and isinstance(analysis_results["tfidf"], pd.DataFrame):
        keywords = analysis_results["tfidf"]["keyword"].tolist()[:10]

    phrases_by_theme = {}
    if "smart_phrases" in analysis_results and isinstance(analysis_results["smart_phrases"], pd.DataFrame):
        sp_df = analysis_results["smart_phrases"]
        for theme in sp_df["theme"].unique():
            subset = sp_df[sp_df["theme"] == theme]
            phrases_by_theme[theme] = subset["phrase"].tolist()[:3]

    if not keywords:
        print("[경고] 키워드가 없어 카피 생성을 건너뜁니다.")
        return {}

    keyword_text = ", ".join(keywords[:10])

    theme_text = ""
    for theme, phrases in phrases_by_theme.items():
        phrase_list = [p["phrase"] if isinstance(p, dict) else p for p in phrases]
        theme_text += f"\n  [{theme}]\n"
        for p in phrase_list[:3]:
            theme_text += f"    - {p}\n"

    persona_block = ""
    for name, desc in personas.items():
        persona_block += f"\n### {name}\n설명: {desc}\n"

    prompt = f"""{persona_prompt}
아래는 고객 리뷰에서 추출한 핵심 키워드와 테마별 소구 표현입니다.

[ 핵심 키워드 ]
{keyword_text}

[ 테마별 고객 표현 ]
{theme_text}

아래 {len(personas)}개 페르소나 각각에 맞는 광고 카피를 5개씩 생성해주세요.

조건:
1. 고객의 실제 언어를 살려서 공감을 유도할 것
2. 각 카피는 한 문장 또는 두 문장 이내로 작성
3. 핵심 키워드를 자연스럽게 포함할 것
4. 각 페르소나의 톤앤매너를 철저히 유지할 것

출력 형식 (반드시 이 형식을 지켜주세요):
각 페르소나별로 "### 페르소나명" 헤더 후 번호가 매겨진 카피 5개.

{persona_block}

---

각 페르소나별 광고 카피 5개:"""

    print("=" * 50)
    print("  Phase 4: AI 카피 생성 (통합 1회 호출)")
    print("=" * 50)

    text = _call_gemini(prompt, "카피 생성")
    if not text:
        return {}

    results = _parse_persona_copies(text, list(personas.keys()))

    for persona_name, copy_text in results.items():
        print(f"\n  [ {persona_name} ]")
        print(f"  {'─' * 40}")
        print(f"{copy_text}\n")

    return results


def generate_copies_from_content(content_text: str, personas=None, brand_id: str | None = None):
    """인스타그램 영상 등 단일 콘텐츠(음성+자막)에서 키워드·카피 생성. 리뷰 형식과 동일.

    Returns:
        (full_insight_text, copies_dict) - full_insight_text는 키워드+테마+카피 전체, copies_dict는 페르소나별 카피
    """
    if personas is None:
        personas = PERSONAS

    if not (content_text or content_text.strip()):
        return "", {}

    persona_prompt = copy_persona_prompt_for_brand(brand_id)

    persona_block = ""
    for name, desc in personas.items():
        persona_block += f"\n### {name}\n설명: {desc}\n"

    prompt = f"""{persona_prompt}
아래는 인스타그램 영상의 음성 전사와 화면 자막입니다. 이 내용을 분석하여:

1) 핵심 키워드 10개 추출
2) 테마별(효과·변화, 맛·식감, 패키징·배송, 기타) 소구 표현 2~3개씩 추출
3) 아래 {len(personas)}개 페르소나 각각에 맞는 광고 카피 5개씩 생성

조건:
- 고객의 실제 언어를 살려서 공감을 유도할 것
- 각 카피는 한 문장 또는 두 문장 이내로 작성
- 핵심 키워드를 자연스럽게 포함할 것
- 각 페르소나의 톤앤매너를 철저히 유지할 것

출력 형식 (반드시 이 형식을 지켜주세요):
[ 핵심 키워드 ]
키워드1, 키워드2, 키워드3, ...

[ 테마별 고객 표현 ]
  [ 효과·변화 ]
    - 표현1
  [ 맛·식감 ]
    - 표현2
  ...

{persona_block}

각 페르소나별로 "### 페르소나명" 헤더 후 번호가 매겨진 카피 5개.

---
[ 콘텐츠 ]
{content_text[:4000]}

---
위 형식대로 출력:"""

    text = _call_gemini(prompt, "인스타 카피 생성")
    if not text:
        return "", {}

    copies = _parse_persona_copies(text, list(personas.keys()))
    return text, copies


def _parse_persona_copies(text, persona_names):
    """통합 응답에서 페르소나별 카피를 파싱합니다."""
    results = {}
    lines = text.split("\n")
    current_persona = None
    current_lines = []

    for line in lines:
        stripped = line.strip()
        matched_persona = None
        for name in persona_names:
            if name in stripped and (stripped.startswith("#") or stripped.startswith("**")):
                matched_persona = name
                break

        if matched_persona:
            if current_persona and current_lines:
                results[current_persona] = "\n".join(current_lines).strip()
            current_persona = matched_persona
            current_lines = []
        elif current_persona and stripped:
            current_lines.append(stripped)

    if current_persona and current_lines:
        results[current_persona] = "\n".join(current_lines).strip()

    return results
