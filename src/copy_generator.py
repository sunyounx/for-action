import google.generativeai as genai
import pandas as pd

from src.config import GEMINI_API_KEY

genai.configure(api_key=GEMINI_API_KEY)
model = genai.GenerativeModel("gemini-2.0-flash")

PERSONAS = {
    "20대 여성 인스타그램": "20대 여성이 인스타그램에서 쓸 법한 캐주얼하고 감성적인 말투로 작성해줘. 이모지와 줄임말을 자연스럽게 사용해.",
    "30~40대 여성 블로그": "30~40대 여성이 네이버 블로그에서 솔직하게 후기를 쓰는 말투로 작성해줘. 신뢰감 있고 진정성 있게.",
    "광고 카피라이터": "전문 광고 카피라이터처럼 짧고 임팩트 있는 한 줄 카피를 작성해줘. 소비자의 욕구를 자극하는 문구로.",
    "숏폼 영상 후킹": "틱톡/릴스 숏폼 영상의 첫 3초 후킹 멘트로 작성해줘. 궁금증을 유발하고 스크롤을 멈추게 하는 문구로.",
}


def _build_fewshot_prompt(keywords, phrases_by_theme, persona_name, persona_desc):
    """Few-Shot 프롬프트를 구성합니다."""
    theme_text = ""
    for theme, phrases in phrases_by_theme.items():
        phrase_list = [p["phrase"] if isinstance(p, dict) else p for p in phrases]
        theme_text += f"\n  [{theme}]\n"
        for p in phrase_list[:3]:
            theme_text += f"    - {p}\n"

    keyword_text = ", ".join(keywords[:10])

    prompt = f"""당신은 뷰티/건강기능식품 브랜드의 마케팅 카피를 작성하는 전문가입니다.

아래는 고객 리뷰에서 추출한 핵심 키워드와 테마별 소구 표현입니다.

[ 핵심 키워드 ]
{keyword_text}

[ 테마별 고객 표현 ]
{theme_text}

[ 페르소나 ]
{persona_desc}

위 키워드와 고객 표현을 활용하여, 아래 조건에 맞는 광고 카피 5개를 생성해주세요:

1. 고객의 실제 언어를 살려서 공감을 유도할 것
2. 각 카피는 한 문장 또는 두 문장 이내로 작성
3. 핵심 키워드를 자연스럽게 포함할 것
4. 페르소나({persona_name})에 맞는 톤앤매너를 유지할 것
5. 번호를 매겨서 출력할 것

예시 (참고용):
1. 40대, 피부과 대신 선택한 뮤신 딥글로우 - 탄력이 달라졌어요
2. 오후 2시, 나만의 피부 루틴이 시작됩니다

---

광고 카피 5개:"""

    return prompt


def generate_copies(analysis_results, personas=None):
    """분석 결과를 기반으로 페르소나별 광고 카피를 생성합니다.

    Args:
        analysis_results: run_analysis()의 반환값
        personas: 사용할 페르소나 dict. None이면 전체 PERSONAS 사용.

    Returns:
        {페르소나명: 생성된 카피 텍스트} dict
    """
    if personas is None:
        personas = PERSONAS

    keywords = []
    if "tfidf" in analysis_results and isinstance(analysis_results["tfidf"], pd.DataFrame):
        keywords = analysis_results["tfidf"]["keyword"].tolist()[:10]

    phrases_by_theme = {}
    if "smart_phrases" in analysis_results and isinstance(analysis_results["smart_phrases"], pd.DataFrame):
        df = analysis_results["smart_phrases"]
        for theme in df["theme"].unique():
            subset = df[df["theme"] == theme]
            phrases_by_theme[theme] = subset["phrase"].tolist()[:3]

    if not keywords:
        print("[경고] 키워드가 없어 카피 생성을 건너뜁니다.")
        return {}

    print("=" * 50)
    print("  Phase 4: AI 카피 생성")
    print("=" * 50)

    results = {}
    for persona_name, persona_desc in personas.items():
        print(f"\n  [ {persona_name} ]")
        print(f"  {'─' * 40}")

        prompt = _build_fewshot_prompt(keywords, phrases_by_theme, persona_name, persona_desc)

        import time
        for attempt in range(3):
            try:
                response = model.generate_content(prompt)
                text = response.text.strip()
                results[persona_name] = text
                print(f"{text}\n")
                break
            except Exception as e:
                if "429" in str(e) and attempt < 2:
                    wait = 35 * (attempt + 1)
                    print(f"  [Rate Limit] {wait}초 대기 후 재시도... ({attempt + 1}/3)")
                    time.sleep(wait)
                else:
                    error_msg = str(e).split("\n")[0]
                    results[persona_name] = f"[오류] {error_msg}"
                    print(f"  [오류] {error_msg}\n")
                    break

    return results
