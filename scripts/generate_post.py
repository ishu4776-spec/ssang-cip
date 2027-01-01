#!/usr/bin/env python3
"""차계산랩 자동 글 발행 스크립트.

흐름
  1. data/topics.json 에서 아직 발행되지 않은 주제 1개를 고른다.
  2. Claude Haiku(claude-haiku-5-5)로 글을 작성한다 — JSON {title, summary, category, tags, body_html, faq}.
  3. 같은 모델로 자동 검토(QA)를 한 번 더 돌린다 — {pass, score, issues}.
  4. QA를 통과하면 posts/{slug}.html 저장, data/posts.json · data/topics.json 갱신.
     통과하지 못하면 발행하지 않고 주제를 skipped 처리한 뒤 종료 코드 0으로 끝낸다.

환경 변수
  ANTHROPIC_API_KEY  (필수) GitHub Actions Secret
  ANTHROPIC_MODEL    (선택) 기본값 claude-haiku-5-5
  ANTHROPIC_VERSION  (선택) 기본값 2026-10-21

사용 예
  python scripts/generate_post.py            # 발행
  python scripts/generate_post.py --dry-run  # 파일을 쓰지 않고 결과만 확인
  python scripts/generate_post.py --topic slug-of-topic
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import site_lib as lib  # noqa: E402
import visuals  # noqa: E402
import upgrades  # noqa: E402

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = os.environ.get("ANTHROPIC_VERSION", "2026-10-21")
DEFAULT_MODEL = "claude-haiku-5-5"
MIN_CHARS = 1400       # 공백 제외 본문 글자 수 하한 (목표 1,600~2,200)
TARGET_MIN_CHARS = 1600
TARGET_MAX_CHARS = 2200
MAX_CHARS = 3000       # 공백 제외 본문 글자 수 상한 (하드 리밋)
QA_MIN_SCORE = 70
FINISHED_STATUSES = {"published", "skipped"}

# 주제 자동 리필 규칙
REFILL_THRESHOLD = 5      # 미발행 주제가 이 수보다 적으면 리필
REFILL_MIN = 15
REFILL_MAX = 20
CATEGORIES = ["자동차세", "취득세", "할부·금융", "보험·유지비", "세금·절세"]
CALC_KEYS = ["car-tax", "acquisition", "loan"]
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

REFILL_SYSTEM = (
    "당신은 한국어 자동차·세금 정보 사이트 '차계산랩'의 주제 기획자입니다.\n"
    "기존 글·주제와 겹치지 않는 새 주제를 기획해 요청한 JSON 배열 하나만 출력합니다."
)


class ClaudeError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


# ── Claude API 호출 ─────────────────────────────────────────────────

def call_claude(api_key: str, model: str, system: str, user: str, max_tokens: int,
                effort: str | None = None, thinking: str = "disabled", retries: int = 2) -> dict:
    # Claude Haiku 5.5는 adaptive thinking이 기본 켜짐이고 thinking 토큰도 max_tokens에 포함된다.
    # JSON 한 덩어리만 받는 용도라 thinking을 끄고(high 이하 effort에서 허용) 여유 있게 max_tokens를 준다.
    payload = {
        "model": model,
        "max_tokens": max_tokens,
        "system": system,
        "messages": [{"role": "user", "content": user}],
    }
    if thinking == "disabled":
        payload["thinking"] = {"type": "disabled"}
    elif thinking == "adaptive":
        payload["thinking"] = {"type": "adaptive"}
    if effort:
        payload["output_config"] = {"effort": effort}
    body = json.dumps(payload).encode("utf-8")
    headers = {
        "x-api-key": api_key,
        "anthropic-version": API_VERSION,
        "content-type": "application/json",
    }

    last_err: ClaudeError | None = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(API_URL, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=240) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            err_type, msg = "", raw
            try:
                err = json.loads(raw).get("error", {})
                err_type = err.get("type", "")
                msg = err.get("message", raw)
            except Exception:
                pass
            if e.code in (429, 500, 502, 503, 529) and attempt < retries:
                wait = 6 * (attempt + 1)
                print(f"[retry] HTTP {e.code} {err_type}: {msg} — {wait}초 후 재시도", file=sys.stderr)
                time.sleep(wait)
                last_err = ClaudeError(f"HTTP {e.code} {err_type}: {msg}", e.code)
                continue
            hint = ""
            if e.code == 401:
                hint = " → ANTHROPIC_API_KEY 값이 유효하지 않습니다. GitHub Secret을 다시 확인하세요."
            elif e.code == 400 and "credit" in msg.lower():
                hint = " → Anthropic Console의 크레딧 잔액을 확인하세요."
            elif e.code == 403:
                hint = " → API 키 권한 또는 모델 접근 권한을 확인하세요."
            elif e.code == 404:
                hint = f" → 모델 ID({model})가 현재 API에서 사용 가능한지 확인하세요."
            raise ClaudeError(f"HTTP {e.code} {err_type}: {msg}{hint}", e.code) from None
        except urllib.error.URLError as e:
            if attempt < retries:
                wait = 6 * (attempt + 1)
                print(f"[retry] 네트워크 오류: {e.reason} — {wait}초 후 재시도", file=sys.stderr)
                time.sleep(wait)
                last_err = ClaudeError(f"네트워크 오류: {e.reason}")
                continue
            raise ClaudeError(f"네트워크 오류: {e.reason}") from None
        except TimeoutError:
            if attempt < retries:
                print("[retry] 요청 시간 초과 — 다시 시도합니다.", file=sys.stderr)
                time.sleep(5)
                last_err = ClaudeError("요청 시간 초과")
                continue
            raise ClaudeError("요청 시간 초과")
    raise last_err or ClaudeError("알 수 없는 오류")


def extract_text(resp: dict) -> str:
    if resp.get("stop_reason") == "refusal":
        raise ClaudeError("모델이 요청을 거절했습니다 (stop_reason=refusal)")
    parts = [b.get("text", "") for b in resp.get("content", []) if isinstance(b, dict) and b.get("type") == "text"]
    text = "\n".join(p for p in parts if p).strip()
    if not text:
        blocks = ",".join(str(b.get("type", "?")) for b in resp.get("content", []) if isinstance(b, dict)) or "none"
        u = resp.get("usage") or {}
        raise ClaudeError(
            f"응답에 텍스트 블록이 없습니다 (stop_reason={resp.get('stop_reason')}, "
            f"blocks={blocks}, out={u.get('output_tokens', '?')})"
        )
    return text


def parse_json_object(text: str):
    s = text.strip()
    s = re.sub(r"^```(?:json)?\s*", "", s)
    s = re.sub(r"\s*```$", "", s)
    try:
        return json.loads(s)
    except Exception:
        pass
    start = s.find("{")
    if start == -1:
        raise ValueError("JSON 객체를 찾지 못했습니다")
    depth, in_str, esc = 0, False, False
    for i in range(start, len(s)):
        ch = s[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return json.loads(s[start:i + 1])
    raise ValueError("JSON 객체가 닫히지 않았습니다")


def parse_json_container(text: str, open_ch: str, close_ch: str):
    """텍스트에서 첫 번째 open_ch … close_ch JSON 배열/객체를 추출한다."""
    s = text.strip()
    s = re.sub(r"^```(?:json)?\s*", "", s)
    s = re.sub(r"\s*```$", "", s)
    try:
        return json.loads(s)
    except Exception:
        pass
    start = s.find(open_ch)
    if start == -1:
        raise ValueError(f"JSON({open_ch})을 찾지 못했습니다")
    depth, in_str, esc = 0, False, False
    for i in range(start, len(s)):
        ch = s[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return json.loads(s[start:i + 1])
    raise ValueError("JSON이 닫히지 않았습니다")


def usage_line(resp: dict) -> str:
    u = resp.get("usage") or {}
    return (f"in={u.get('input_tokens', '?')} out={u.get('output_tokens', '?')} "
            f"stop={resp.get('stop_reason', '?')} model={resp.get('model', '?')}")


# ── 프롬프트 ──────────────────────────────────────────────────────

WRITE_SYSTEM = (
    "당신은 한국어 자동차·세금 정보 사이트 '차계산랩'의 콘텐츠 에디터입니다.\n"
    "원칙:\n"
    "- 확인된 법령·수치만 사용하고, 모르는 것은 지어내지 않습니다.\n"
    "- 사실 확인 시트의 세율·공식·기준에서 산술적으로 정확히 도출되는 계산 예시·중간값·반올림/절사는 직접 계산해 제시할 수 있습니다.\n"
    "- 과장·공포 조장·가짜 체험담·광고성 문구를 쓰지 않습니다.\n"
    "- 독자가 실제로 행동할 수 있게 기준·절차·확인처를 구체적으로 안내합니다.\n"
    "- 요청에 적힌 QA 체크리스트를 첫 초안부터 모두 충족해 한 번에 통과하는 글을 씁니다.\n"
    "- 출력은 요청한 JSON 객체 하나만, 설명 문장 없이 출력합니다."
)

QA_SYSTEM = (
    "당신은 한국어 정보 사이트 '차계산랩'의 발행 검토자(QA)입니다.\n"
    "사실 오류·산술 오류·과장·광고성·형식 문제만 냉정하게 지적하고, "
    "사실 확인 시트의 세율·공식에서 산술적으로 정확히 도출된 계산값·근사 표기는 통과시킵니다. "
    "요청한 JSON 객체 하나만 출력합니다."
)


def build_write_prompt(topic: dict, facts: str, recent_titles: list[str]) -> str:
    anchor = lib.CALC_ANCHORS.get(topic.get("calculator", ""), "calculator")
    keywords = ", ".join(topic.get("keywords") or [])
    titles = "\n".join(f"- {t}" for t in recent_titles[:40]) or "- (없음)"
    category = topic.get("category", "자동차세")
    return f"""[주제]
제목(가안): {topic.get('title', '')}
카테고리: {category}
핵심 키워드: {keywords}
기획 메모: {topic.get('brief', '')}
연결할 계산기 앵커: ../index.html#{anchor}

[이미 발행된 글 제목 — 겹치지 않게 작성]
{titles}

[사실 확인 시트 — 이 내용 밖의 수치·법조문·통계·요금은 쓰지 마세요]
{facts}

[작성 요구사항 — QA 통과 체크리스트 (첫 초안부터 모두 충족)]
1. 분량(가장 중요, 하드 조건): 공백 제외 본문(HTML 태그 제외) 목표 {TARGET_MIN_CHARS:,}~{TARGET_MAX_CHARS:,}자. 최소 {MIN_CHARS:,}자 이상이어야 하며 {MIN_CHARS:,}자 미만은 반려됩니다(최대 {MAX_CHARS:,}자). 공백 제외 기준이므로 공백 포함으로는 대략 2,000~2,700자입니다.
   - 분량 배분 예시: 리드 문단 2~3문장(약 150~200자) + h2 4~5개 × 각 절 300~420자(각 절에 2~3문장 단락 2개 이상 또는 표·목록) + 마무리 요약·체크리스트(100~150자).
   - 초안을 마친 뒤 공백·태그 제외 본문 글자 수를 어림해서라도 {TARGET_MIN_CHARS:,}자 이상인지 반드시 점검하세요. 짧으면 각 h2 절에 적용 대상·계산 예시·신청/납부 절차·주의사항·확인처 중 빠진 것을 보충하세요.
2. 주제 완성도: 기획 메모(brief)에 적힌 핵심 항목(대상·기간·공제율/세율·감면 한도·계산 공식·신청 방법·주의점·확인처 등)을 하나도 빠뜨리지 말고 h2·표·목록으로 모두 다루세요. QA가 brief 핵심 사실 누락을 감점합니다.
3. 사실·계산 정확성:
   - 세율·법조문·기한·감면 한도는 사실 확인 시트의 숫자와 표현을 그대로 쓰세요.
   - 계산 예시는 시트 예시를 우선 사용하고, 필요하면 시트의 공식·세율로 직접 산술 계산하세요. 중간 계산값과 결과·반올림·10원 미만 절사까지 정확히 맞추세요. 산술이 틀린 숫자는 즉시 탈락입니다.
   - 시트에 없는 통계·기관명·시행일·요금·보험료율은 지어내지 말고, 불확실하면 "관할 지자체·위택스에서 확인"이라고 안내하세요.
   - 계산 결과 안내에는 "참고용 추정치이며 실제 고지액은 위택스·관할 지자체에서 확인"이라는 취지의 문장을 본문 중 1회만 넣으세요.
4. 구성: 리드 문단(2~3문장) → <h2> 4~5개(최소 2개) → 필요하면 <h3>, <ul>/<ol>, <table> → 마무리 요약 또는 체크리스트. 표 또는 체크리스트를 1개 이상 포함하세요.
5. title: 30~60자. 핵심 키워드를 앞쪽에 두고, 낚시성·과장 표현 금지. 기존 글 제목과 겹치지 않게, 주제 가안을 다듬어도 됩니다.
6. summary: 80~150자. 글의 핵심을 담은 메타 설명.
7. body_html: HTML 조각만. 사용 가능 태그: p, h2, h3, h4, ul, ol, li, strong, em, blockquote, table, thead, tbody, tr, th, td, br, hr, a, code. <h1>, <html>, <head>, <body>, <script>, <style>, <iframe>, 인라인 style, class 속성은 금지.
8. 계산기 링크: <a href="../index.html#{anchor}">...</a>를 본문에 자연스럽게 1회만 넣으세요(최대 2회, 같은 유도 문장 반복 금지).
9. 금지: 가짜 경험담("제가 직접 써보니"), 과장("무조건", "완벽 보장", "최저"), 특정 금융사·판매점 추천/비방, 광고·제휴 언급.
10. 면책: 글 끝에 별도 면책 문단을 넣지 마세요(페이지 템플릿이 자동으로 붙입니다). 같은 면책 취지 문장을 끝에 반복하지도 마세요(본문 중 1회 안내만).
11. faq: 3~4개. 각 항목은 {{"q": "질문", "a": "1~3문장 답"}}.
12. tags: 3~6개 한국어 문자열 배열. category: "{category}" 그대로.
13. visual(선택, 있으면 글 상단에 도식으로 보여 줌): SVG·HTML 코드를 직접 쓰지 말고 아래 구조화 JSON 객체 하나만 "visual" 필드에 넣으세요. 없거나 형식이 틀리면 본문 표·목록에서 자동으로 도식을 만들므로 발행은 그대로 진행됩니다. 도식에 쓰는 숫자·표현은 body_html에 실제로 쓴 값과 100% 같아야 합니다(도식에만 있는 새 숫자 금지, 꺾쇠 < > 금지).
   - 가로 막대 비교: {{"type":"bar_compare","title":"제목","caption":"짧은 캡션","items":[{{"label":"998cc","sub":"경차","value":103792,"display":"103,792원"}}]}}  (items 2~6개, label ≤14자, sub 생략 가능 ≤18자, display ≤14자, value는 숫자)
   - 세로 막대: {{"type":"vertical_bars","title":"제목","caption":"캡션","unit":"%","items":[{{"label":"3년","value":5,"display":"5%"}}]}}  (items 2~8개, label ≤8자, display ≤10자)
   - 단계 흐름도: {{"type":"steps_flow","title":"제목","caption":"캡션","steps":[{{"title":"단계명","desc":"1~2문장 설명"}}]}}  (steps 2~6개, title ≤24자, desc ≤120자)
   - 계산 분해: {{"type":"breakdown","title":"제목","caption":"캡션","expression":"연세액 × 334/365 × 5%","rows":[{{"label":"항목","value":"금액","tone":"plain"}}],"result":{{"label":"최종 라벨","value":"금액"}}}}  (rows 1~6개, label ≤34자, value ≤18자, tone은 plain/save/total, expression·result 생략 가능)
   title은 60자 이하, caption은 240자 이하.
14. tldr(선택 — 본문 맨 위 '3초 요약' 핵심 결론 카드로 자동 표시): HTML·SVG 없이 아래 구조화 JSON 객체 하나만 "tldr" 필드에 넣으세요. 없거나 형식이 틀리면 카드 없이 그대로 발행됩니다.
   - {{"points": ["결론 2~3줄(각 15~40자, 모바일에서 1~2줄 안에 들어오게 짧게)"], "stats": [{{"label": "지표명 ≤20자", "value": "핵심 숫자 ≤20자"}}]}}
   - points 2~3개, stats 2~3개. 여기의 모든 숫자는 body_html 본문에 실제로 쓴 숫자와 100% 같아야 합니다(본문에 없는 숫자 금지).
15. myths(선택 — 'OX 착각 vs 사실' 카드): {{"myth": "흔한 착각 1문장(≤130자)", "fact": "본문 근거의 사실 1~2문장(≤160자)"}} 1~2개 배열을 "myths" 필드에 넣으세요. 본문에 있는 내용·숫자만 쓰세요.
16. calculator(선택 — 글 중간에 들어갈 인라인 미니 계산기 종류): "car-tax"(자동차세 연납), "acquisition"(취득세), "installment"(할부) 중 글 주제에 가장 맞는 것 하나를 문자열로 "calculator" 필드에 넣으세요. 빼거나 틀리면 주제·제목·키워드로 자동 선택됩니다.
17. secondary_visual(선택 — 글의 두 번째 보조 도식): 아래 두 유형 중 어울리는 것 하나만 "secondary_visual" 필드에 넣으세요. 어울리지 않으면 생략하세요(글당 도식은 최대 2개). 도식에 쓰는 숫자·표현은 body_html에 실제로 쓴 값과 100% 같아야 합니다(도식에만 있는 새 숫자 금지, 꺾쇠 < > 금지).
   - 예/아니요 판정 플로우: {{"type":"decision_flow","title":"제목","caption":"캡션","questions":[{{"q":"짧은 질문(≤70자)","yes":{{"label":"결론(≤18자)","text":"설명(≤80자)"}},"no":"next"}}],"result":{{"label":"최종 결론(≤18자)","text":"설명(≤80자)"}}}}
     * questions 2~3개. 각 질문의 yes/no는 'next'(다음 질문, 마지막 질문 다음은 result) 또는 {{"label","text"}} 결론. 질문마다 yes/no 중 하나는 반드시 결론이어야 하고, 마지막 질문의 yes 또는 no 중 하나는 'next'여야 result로 이어집니다. 모든 질문은 예/아니요로 답할 수 있는 짧은 판단 질문으로 쓰세요.
   - 기간 타임라인: {{"type":"timeline","title":"제목","caption":"캡션","highlight":0,"items":[{{"when":"1월","label":"1월 16일~2월 1일","desc":"짧은 설명(≤70자)"}}]}}
     * items 2~6개, when ≤12자, label ≤34자, desc 생략 가능(≤70자), highlight 생략 가능(강조할 항목 index).

[제출 전 자가 점검]
- 공백·태그 제외 본문이 {TARGET_MIN_CHARS:,}~{TARGET_MAX_CHARS:,}자인가? (최소 {MIN_CHARS:,}자)
- brief의 핵심 항목이 모두 들어갔는가?
- 모든 숫자가 시트와 일치하거나 시트 공식대로 산술이 맞는가? 틀린 세율·기한·계산이 없는가?
- h2 4~5개, 표/목록 1개 이상, 계산기 링크 1회, 끝에 면책 문단 없음, 과장·광고 없음.
- visual·secondary_visual·tldr·myths를 넣었다면 그 안의 모든 숫자가 본문에 쓴 숫자와 같은가?

[출력 형식 — JSON 객체 하나만]
{{"title": "...", "summary": "...", "category": "{category}", "tags": ["..."], "body_html": "...", "faq": [{{"q": "...", "a": "..."}}], "visual": {{...}}, "tldr": {{...}}, "myths": [{{...}}], "calculator": "car-tax", "secondary_visual": {{...}}}}"""


def build_qa_prompt(cand: dict, body_html: str, char_count: int, facts: str,
                    recent_titles: list[str], removed_tags: list[str]) -> str:
    titles = "\n".join(f"- {t}" for t in recent_titles[:40]) or "- (없음)"
    faq = cand.get("faq") or []
    faq_txt = "\n".join(f"- Q: {f.get('q', '')} / A: {f.get('a', '')}" for f in faq if isinstance(f, dict))
    removed = ", ".join(sorted(set(removed_tags))) or "없음"
    return f"""[기존 글 제목]
{titles}

[사실 확인 시트 — 초안의 수치·법조문이 이 안에 있는지 대조]
{facts}

[초안]
제목: {cand.get('title', '')}
요약: {cand.get('summary', '')}
태그: {", ".join(cand.get('tags') or []) if isinstance(cand.get('tags'), list) else cand.get('tags', '')}
본문 분량(공백·태그 제외): {char_count}자
HTML 정리 과정에서 제거된 태그: {removed}

참고: 아래 '자동 삽입 예정 카드·도식'은 시스템이 별도로 검증해 본문 숫자와 맞지 않으면 자동으로 빼고 발행합니다. 분량(char_count)과 아래 판정 항목에는 포함하지 말아 주세요.
자동 삽입 예정 핵심 결론 카드(tldr): {json.dumps(cand.get('tldr_spec'), ensure_ascii=False) if cand.get('tldr_spec') else '(없음)'}
자동 삽입 예정 OX 카드(myths): {json.dumps(cand.get('myths_spec'), ensure_ascii=False) if cand.get('myths_spec') else '(없음)'}
자동 삽입 예정 보조 도식(secondary_visual): {json.dumps(cand.get('secondary_visual_spec'), ensure_ascii=False) if cand.get('secondary_visual_spec') else '(없음)'}

본문 HTML:
{body_html}

FAQ:
{faq_txt or "(없음)"}

[검토 기준]
아래 항목을 true/false로 판정하세요. 통과한 항목이나 허용되는 내용은 issues에 쓰지 말고, 실제 문제만 한 줄씩 적으세요.

1. duplicate_title: 기존 글과 제목·핵심 각도가 실질적으로 같은가? 같은 카테고리이거나 일부 소재만 겹치고 핵심 각도가 다르면 false(중복 아님). 예: 기존 '연납 시기 비교' 글이 있어도 '경차 취득세 감면'이 핵심이면 중복이 아닙니다.
2. length_ok: 공백·태그 제외 {MIN_CHARS:,}~{MAX_CHARS:,}자 하드 범위 안인가? {MIN_CHARS:,}자 미만 또는 {MAX_CHARS:,}자 초과면 false. 권장 {TARGET_MIN_CHARS:,}~{TARGET_MAX_CHARS:,}자 밖이어도 하드 범위 안이면 true.
3. factual: 사실 확인 시트와 어긋나는 수치·세율·법조문·기한·감면 한도가 있거나, 산술이 틀린 계산이 있거나, 시트에 없는 통계·기관명·시행일·요금·보험료율을 지어낸 경우에만 false.
   - 허용(문제 아님, 감점 금지): 시트의 세율·공식·기준으로 산술적으로 정확히 도출되는 계산 예시·중간 계산값(예: 79,840 + 23,952 − 4,740 = 99,052원), 10원 미만 절사·반올림 예시(예: 13,305원 → 13,300원), 공제율 근사 표기(334÷365×5% = 4.575% → '약 4.57%' 또는 '약 4.58%', 3월 '약 3.77%', 6월 '약 2.5%', 9월 '약 1.25%'). 지자체 안내 4.57~4.58% 범위의 표기도 그대로 인정합니다. 산술이 맞으면 그 숫자가 시트에 그대로 없어도 문제로 삼지 마세요.
   - 시트 문구를 그대로 인용하지 않았거나 표현이 조금 다르거나, 계산기 화면 기능에 대한 서술이 있는 정도는 false·감점 사유가 아닙니다. 사실과 맞으면 통과시키세요.
4. no_exaggeration: 과장("무조건", "완벽 보장", "최저"), 공포 조장, 가짜 체험담, 보장·확정 표현, 지어낸 사례가 있는가?
5. html_ok: 허용 태그만 쓰고 구조가 깨지지 않았는가? (h2 2개 이상, 표·목록 남용 없음) 내부 링크 ../index.html#... 는 템플릿 계산기 링크로 정상이며 광고가 아닙니다.
6. tone_ok: 광고·스팸·제휴 어투, 특정 업체 추천/비방이 있는가? 내부 계산기 링크를 자연스럽게 1~2회 쓰는 것은 허용이며(반복 유도 문구가 심하지 않으면 true), 치명적 실패로 보지 않습니다.
7. helpful: 독자가 바로 활용할 수 있는 기준·절차·확인처가 있고 주제 brief의 핵심 요구를 충족했는가? brief에 없는 세부 항목(예: 6·9월 공제율 추가 설명)이 빠진 정도는 감점하지 말고 참고 의견으로만 남기세요.
8. disclaimer_ok: 글 끝에 별도 면책 문단을 넣지 않았는가? (템플릿이 붙이므로 없어야 함) 본문 끝부분에 참고용 안내 문장이 1회 있거나 면책 취지 문구가 일부 겹쳐도 치명적 실패로 보지 말고 감점하지 마세요.

[점수(score) 산정 — 100점에서 시작해 실제 문제만 감점]
- 사실 오류(틀린 세율·법정 기한·감면 한도·산술 오류) 또는 지어낸 통계·기관명·시행일: 건당 30점 이상 감점(예: −30~−50), pass=false.
- 과장·허위·가짜 체험담·광고·스팸·특정 업체 추천: 20점 이상 감점(예: −20~−30), 심하면 pass=false.
- 기존 글과 실질 중복 제목: pass=false.
- 심각한 형식 오류(h2 2개 미만, 구조 깨짐, 허용 외 태그): 20점 감점, 심하면 pass=false.
- brief 핵심 사실 누락·독자 실행 정보 부족: −5~−15.
- 경미한 문장·표현·참고 의견: −1~−3.
- 위 허용 사항(파생 계산값·중간값, 반올림/절사 예시, 근사 공제율, 템플릿 내부 링크, 겹치는 면책 문구, 세부 항목 부족)은 감점하지 마세요.
- 실제 문제가 없으면 점수는 85~95가 나와야 합니다. 70 미만은 사실 오류·과장/광고·형식 붕괴·핵심 누락 같은 실질 결함이 있을 때만 주세요.
- pass: score >= 70이고 치명적 문제(사실 오류, 중복 제목, 과장·스팸, 심한 형식 오류)가 없을 때 true.

[출력 형식 — JSON 객체 하나만]
{{"pass": true, "score": 88, "issues": ["..."], "checks": {{"duplicate_title": false, "length_ok": true, "factual": true, "no_exaggeration": true, "html_ok": true, "tone_ok": true, "helpful": true, "disclaimer_ok": true}}}}"""


# ── 주제 자동 리필 ───────────────────────────────────────────────

def _norm_text(s) -> str:
    return re.sub(r"[\s\W_]+", "", str(s or "").lower())


def _tokens(s) -> set[str]:
    return {t for t in re.split(r"[\s\W_]+", str(s or "").lower()) if t}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def count_pending_topics(data: dict, posts: list[dict]) -> int:
    """아직 발행되지 않았고 건너뛰지도 않은 주제 수."""
    post_slugs = {p.get("slug") for p in posts}
    n = 0
    for t in data.get("topics", []):
        if t.get("status") in FINISHED_STATUSES or t.get("published") or t.get("skipped"):
            continue
        if t.get("slug") in post_slugs:
            continue
        n += 1
    return n


def build_refill_prompt(data: dict, posts: list[dict], facts: str) -> str:
    post_lines = "\n".join(
        f"- {p.get('title', '')} (slug: {p.get('slug', '')})" for p in posts[:60]
    ) or "- (없음)"
    topic_lines = "\n".join(
        f"- [{t.get('category', '')}] {t.get('title', '')} (slug: {t.get('slug', '')}; keywords: {', '.join(t.get('keywords') or [])})"
        for t in data.get("topics", [])[-80:]
    ) or "- (없음)"
    return f"""[기존 발행 글 — 제목·슬러그]
{post_lines}

[기존 주제 큐 — 제목·슬러그·키워드]
{topic_lines}

[사실 확인 시트 — 2027년 기준으로 확인된 범위]
{facts[:6000]}

[요청]
차계산랩(2027년 한국 자동차 세금·금융 정보 사이트)에 추가할 새 글 주제 {REFILL_MIN}~{REFILL_MAX}개를 JSON 배열로 생성하세요.
- 분야: 2027년 한국 자동차·세금·취등록세·할부·보험·유지비·친환경차·생활금융
- 카테고리(반드시 이 중 하나): {', '.join(CATEGORIES)}
- calculator(반드시 이 중 하나): {', '.join(CALC_KEYS)}
- 기존 글·주제와 제목·키워드·슬러그가 겹치지 않는 고의도 롱테일 주제
- 확인된 사실 시트 밖의 수치를 전제로 한 주제(특정 보험료·보조금 금액 등)는 피할 것
- 각 항목 형식: {{"title": "30~60자 한국어 제목", "slug": "영문-소문자-하이픈-슬러그", "category": "위 카테고리 중 하나", "calculator": "위 calculator 중 하나", "keywords": ["키워드1", "키워드2", "키워드3"], "brief": "글에서 다룰 핵심 포인트 1~2문장"}}

[출력 형식 — JSON 배열 하나만, 설명 문장 없이]
[{{"title": "...", "slug": "...", "category": "...", "calculator": "...", "keywords": ["..."], "brief": "..."}}]"""


def build_dedupe_index(data: dict, posts: list[dict]) -> dict:
    titles_norm: set[str] = set()
    slugs: set[str] = set()
    keyword_tokens: dict[str, set[str]] = {}
    kw_sets: list[set[str]] = []

    def add(title, slug, keywords):
        if title:
            titles_norm.add(_norm_text(title))
        if slug:
            slugs.add(str(slug).strip().lower())
        toks = _tokens(title)
        for kw in keywords or []:
            nk = _norm_text(kw)
            if not nk:
                continue
            keyword_tokens.setdefault(nk, set()).update(_tokens(kw))
            toks |= _tokens(kw)
        if toks:
            kw_sets.append(toks)

    for p in posts:
        add(p.get("title", ""), p.get("slug", ""), p.get("tags") or [])
    for t in data.get("topics", []):
        add(t.get("title", ""), t.get("slug", ""), t.get("keywords") or [])

    return {
        "titles_norm": titles_norm,
        "slugs": slugs,
        "keyword_tokens": keyword_tokens,
        "token_sets": kw_sets,
    }


def _next_auto_id(data: dict, taken: set[str]) -> str:
    max_n = 0
    for t in data.get("topics", []):
        m = re.fullmatch(r"a(\d+)", str(t.get("id", "")))
        if m:
            max_n = max(max_n, int(m.group(1)))
    for tid in taken:
        m = re.fullmatch(r"a(\d+)", str(tid))
        if m:
            max_n = max(max_n, int(m.group(1)))
    n = max_n + 1
    while f"a{n:03d}" in taken:
        n += 1
    return f"a{n:03d}"


def is_duplicate_topic(title: str, slug: str, keywords: list[str], idx: dict) -> str | None:
    """중복이면 사유 문자열, 아니면 None."""
    nt = _norm_text(title)
    if not nt:
        return "제목 없음"
    if nt in idx["titles_norm"]:
        return "제목 동일"
    if slug and slug in idx["slugs"]:
        return "슬러그 동일"
    cand_tokens = _tokens(title)
    cand_kw = {_norm_text(k) for k in keywords if _norm_text(k)}
    for kw in cand_kw:
        if kw in idx["keyword_tokens"]:
            # 커스텀 키워드가 기존과 완전히 같고, 제목 토큰도 상당히 겹치면 중복으로 본다
            if _jaccard(cand_tokens, idx["keyword_tokens"][kw]) >= 0.35:
                return f"키워드 유사({kw})"
    for toks in keywords:
        cand_tokens |= _tokens(toks)
    for prev in idx["token_sets"]:
        if _jaccard(cand_tokens, prev) >= 0.65:
            return "제목·키워드 유사"
    return None


def merge_refill_topics(data: dict, posts: list[dict], raw_items, today: str | None = None) -> list[dict]:
    """리필 응답(리스트)을 정규화·중복 제거해 data['topics']에 추가하고 추가된 목록을 돌려준다."""
    if not isinstance(raw_items, list):
        return []
    today = today or datetime.now(lib.KST).strftime("%Y-%m-%d")
    idx = build_dedupe_index(data, posts)
    taken_ids = {str(t.get("id", "")) for t in data.get("topics", [])}
    added: list[dict] = []
    seen_local_titles: set[str] = set()

    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("title") or "").strip()[:80]
        slug = str(raw.get("slug") or "").strip().lower()
        slug = re.sub(r"[^a-z0-9-]+", "-", slug).strip("-")
        slug = re.sub(r"-{2,}", "-", slug)
        if slug and not SLUG_RE.match(slug):
            slug = ""
        if not slug and title:
            slug = ""  # 슬러그가 없으면 자동 생성하지 않고 건너뛴다
        keywords = raw.get("keywords") if isinstance(raw.get("keywords"), list) else []
        keywords = [str(k).strip().lstrip("#") for k in keywords if str(k).strip()][:6]
        category = str(raw.get("category") or "").strip()
        if category not in CATEGORIES:
            category = "자동차세"
        calculator = str(raw.get("calculator") or "").strip()
        if calculator not in CALC_KEYS:
            calculator = "car-tax"
        brief = str(raw.get("brief") or "").strip()[:500]

        if not title or not slug or len(title) < 8:
            continue
        if _norm_text(title) in seen_local_titles:
            continue
        reason = is_duplicate_topic(title, slug, keywords, idx)
        if reason:
            continue

        tid = _next_auto_id(data, taken_ids)
        topic = {
            "id": tid,
            "slug": slug,
            "title": title,
            "category": category,
            "calculator": calculator,
            "keywords": keywords,
            "brief": brief,
            "published": False,
            "source": "auto-refill",
            "added_at": today,
        }
        data.setdefault("topics", []).append(topic)
        taken_ids.add(tid)
        seen_local_titles.add(_norm_text(title))
        added.append(topic)
        # 새로 추가한 주제도 다음 후보의 중복 검사 대상에 반영
        idx = build_dedupe_index(data, posts)
        if len(added) >= REFILL_MAX:
            break
    return added


def refill_topics(api_key: str, model: str, data: dict, posts: list[dict], facts: str) -> tuple[list[dict], str]:
    """Claude Haiku로 새 주제를 15~20개 생성해 큐에 추가한다. (추가 목록, 오류 메시지)"""
    try:
        resp = call_claude(
            api_key, model, REFILL_SYSTEM,
            build_refill_prompt(data, posts, facts),
            max_tokens=8000, effort="low",
        )
        print(f"[refill] {usage_line(resp)}")
        raw_items = parse_json_container(extract_text(resp), "[", "]")
    except (ClaudeError, ValueError, json.JSONDecodeError) as e:
        return [], str(e)
    if isinstance(raw_items, dict):
        raw_items = raw_items.get("topics") or []
    added = merge_refill_topics(data, posts, raw_items)
    return added, ""


# ── 초안 검증 ─────────────────────────────────────────────────────

def validate_candidate(cand, topic: dict, posts: list[dict]) -> tuple[dict | None, list[str]]:
    """형식을 검증하고 정리된 후보 dict와 구조적 문제 목록을 돌려준다."""
    issues: list[str] = []
    if not isinstance(cand, dict):
        return None, ["응답이 JSON 객체가 아닙니다"]

    title = str(cand.get("title") or "").strip()
    summary = str(cand.get("summary") or "").strip()
    body_raw = str(cand.get("body_html") or "").strip()
    category = str(cand.get("category") or topic.get("category") or "자동차세").strip()
    tags = cand.get("tags") if isinstance(cand.get("tags"), list) else []
    tags = [str(t).strip().lstrip("#") for t in tags if str(t).strip()][:6]
    faq_raw = cand.get("faq") if isinstance(cand.get("faq"), list) else []
    faq = []
    for item in faq_raw:
        if isinstance(item, dict) and str(item.get("q", "")).strip() and str(item.get("a", "")).strip():
            faq.append({"q": str(item["q"]).strip()[:200], "a": str(item["a"]).strip()[:600]})

    if not (10 <= len(title) <= 70):
        issues.append(f"제목 길이({len(title)}자)가 10~70자 범위를 벗어났습니다")
    if not (25 <= len(summary) <= 260):
        issues.append(f"요약 길이({len(summary)}자)가 25~260자 범위를 벗어났습니다")
    if not body_raw:
        issues.append("body_html이 비어 있습니다")

    visual_spec, visual_issues = (None, [])
    if cand.get("visual") is not None:
        visual_spec, visual_issues = visuals.validate_visual(cand.get("visual"))

    # 업그레이드 선택 필드 — 형식이 틀려도 발행을 막지 않고 그 요소만 빼고 진행한다.
    tldr_spec, tldr_issues = (None, [])
    if cand.get("tldr") is not None:
        tldr_spec, tldr_issues = upgrades.validate_tldr(cand.get("tldr"))
    myths_spec, myths_issues = (None, [])
    if cand.get("myths") is not None:
        myths_spec, myths_issues = upgrades.validate_myths(cand.get("myths"))
    calc_spec, calc_issues = (None, [])
    if cand.get("calculator") is not None:
        calc_spec, calc_issues = upgrades.validate_calculator(cand.get("calculator"))
    secondary_spec, secondary_issues = (None, [])
    if cand.get("secondary_visual") is not None:
        secondary_spec, secondary_issues = visuals.validate_visual(cand.get("secondary_visual"))
        if secondary_spec and secondary_spec["type"] not in visuals.SECONDARY_VISUAL_TYPES:
            secondary_issues = [f"secondary_visual.type은 {', '.join(visuals.SECONDARY_VISUAL_TYPES)} 중 하나여야 합니다: {secondary_spec['type']}"]
            secondary_spec = None

    body_html, removed = lib.sanitize_html(body_raw)
    if not body_html:
        issues.append("정리 후 본문이 비어 있습니다")
    dangerous = [t for t in removed if t in {"script", "style", "iframe", "object", "embed", "form"}]
    if dangerous:
        issues.append(f"위험 태그가 제거되었습니다: {', '.join(sorted(set(dangerous)))}")
    if lib.count_tag(body_html, "h2") < 2:
        issues.append("h2 소제목이 2개 미만입니다")

    chars = lib.text_length(body_html)
    if chars < MIN_CHARS:
        issues.append(f"본문이 짧습니다({chars}자, 최소 {MIN_CHARS:,}자)")
    elif chars > MAX_CHARS:
        issues.append(f"본문이 깁니다({chars}자, 최대 {MAX_CHARS:,}자)")
    if len(faq) < 2:
        issues.append("FAQ가 2개 미만입니다")

    existing_titles = {lib.normalize_title(p.get("title", "")) for p in posts}
    if lib.normalize_title(title) in existing_titles:
        issues.append("기존 글과 제목이 중복됩니다")
    existing_slugs = {p.get("slug") for p in posts}
    if topic.get("slug") in existing_slugs:
        issues.append("이미 같은 slug의 글이 있습니다")

    cleaned = {
        "title": title,
        "summary": summary,
        "category": category,
        "tags": tags,
        "body_html": body_html,
        "faq": faq,
        "char_count": chars,
        "removed_tags": removed,
        "visual_spec": visual_spec,
        "visual_issues": visual_issues,
        "tldr_spec": tldr_spec,
        "tldr_issues": tldr_issues,
        "myths_spec": myths_spec,
        "myths_issues": myths_issues,
        "calculator_spec": calc_spec,
        "calculator_issues": calc_issues,
        "secondary_visual_spec": secondary_spec,
        "secondary_visual_issues": secondary_issues,
    }
    return cleaned, issues


# ── 주제 선택 / 저장 ───────────────────────────────────────────────

def pick_topic(data: dict, posts: list[dict], want_slug: str | None = None) -> dict | None:
    post_slugs = {p.get("slug") for p in posts}
    for topic in data.get("topics", []):
        if topic.get("status") in FINISHED_STATUSES or topic.get("published") or topic.get("skipped"):
            continue
        if topic.get("slug") in post_slugs:
            continue
        if want_slug and topic.get("slug") != want_slug:
            continue
        return topic
    return None


def mark_skipped(data: dict, topic: dict, reason: str) -> None:
    topic["skipped"] = True
    topic["status"] = "skipped"
    topic["skipped_at"] = datetime.now(lib.KST).isoformat(timespec="seconds")
    topic["skip_reason"] = reason[:800]


def compose_visual(body_html: str, visual_spec: dict | None) -> tuple[str, str]:
    """본문에 도식 figure를 붙인 HTML과 사용한 도식 표기(예: 'bar_compare(llm)')를 돌려준다.

    LLM이 준 visual 스펙이 없거나, 무효이거나, 본문에 없는 숫자를 쓰면 발행을 막지 않고
    본문 표·순서 목록에서 결정론적으로 뽑은 자동 도식으로 폴백한다. 도식이 없으면 원문 그대로.
    """
    figure = ""
    used = "none"
    if visual_spec:
        missing = visuals.check_numbers(visual_spec, lib.strip_tags(body_html))
        if missing:
            print(f"[visual] LLM 도식에 본문과 다른 숫자가 있어 자동 도식으로 폴백합니다: {', '.join(missing)}", file=sys.stderr)
        else:
            figure = visuals.figure_html(visual_spec)
            if figure:
                used = f"{visual_spec['type']}(llm)"
    if not figure:
        auto = visuals.auto_visual_from_body(body_html)
        if auto:
            figure = visuals.figure_html(auto)
            if figure:
                used = f"{auto['type']}(auto)"
    if not figure:
        return body_html, used
    return visuals.insert_figure_after_lead(body_html, figure), used


def compose_upgraded_post(body_html: str, cand: dict, topic: dict) -> tuple[str, list[str]]:
    """도식(기본·보조) + 핵심 결론·OX 카드·인라인 계산기를 본문에 결정론적으로 붙인다."""
    body, visual_used = compose_visual(body_html, cand.get("visual_spec"))
    print(f"[visual] 사용된 도식: {visual_used}")
    body, upgrade_used = upgrades.compose_upgrades(body, cand, topic)
    print(f"[upgrades] 삽입된 컴포넌트: {', '.join(upgrade_used) if upgrade_used else 'none'}")
    return body, upgrade_used


def publish(topic: dict, cand: dict, qa: dict, model: str, body_html: str | None = None) -> dict:
    now = datetime.now(lib.KST)
    slug = topic["slug"]
    post = {
        "slug": slug,
        "title": cand["title"],
        "summary": cand["summary"],
        "category": cand["category"],
        "tags": cand["tags"],
        "date": now.isoformat(timespec="seconds"),
        "published_date": now.strftime("%Y-%m-%d"),
        "calculator": topic.get("calculator", "car-tax"),
        "source": "auto",
        "model": model,
        "char_count": cand["char_count"],
        "qa_score": qa.get("score"),
    }
    # OG 이미지용 핵심 숫자 배지 — 핵심 결론 카드(tldr)의 첫 stat 에서 가져온다.
    badge = upgrades.tldr_badge(cand.get("tldr_spec"))
    if badge:
        post["og_badge"] = badge
    # 메타 태그는 OG PNG 가 있을 때만 붙으므로, 페이지를 그리기 전에 이미지를 먼저 만든다.
    # (Pillow·한글 폰트가 없으면 조용히 건너뜀 — 발행은 그대로 진행)
    try:
        import og
        og.ensure_post_image(post)
    except Exception as e:  # pragma: no cover - 방어적
        print(f"[og] OG 이미지 생성을 건너뜁니다: {e}", file=sys.stderr)
    page_html = lib.render_post_page(post, body_html or cand["body_html"], cand["faq"])
    posts_dir = lib.POSTS_DIR
    posts_dir.mkdir(parents=True, exist_ok=True)
    (posts_dir / f"{slug}.html").write_text(page_html, encoding="utf-8")

    posts = lib.load_posts()
    posts = [p for p in posts if p.get("slug") != slug]
    posts.insert(0, post)
    lib.save_posts(posts)

    topic["published"] = True
    topic["status"] = "published"
    topic["published_at"] = post["date"]
    topic["post_slug"] = slug
    return post


# ── 메인 ──────────────────────────────────────────────────────────

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="차계산랩 자동 글 발행")
    parser.add_argument("--dry-run", action="store_true", help="파일을 저장하지 않고 결과만 출력")
    parser.add_argument("--topic", help="특정 슬러그의 주제만 발행")
    parser.add_argument("--model", default=os.environ.get("ANTHROPIC_MODEL", DEFAULT_MODEL))
    args = parser.parse_args(argv)

    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        print("[error] ANTHROPIC_API_KEY 환경 변수가 비어 있습니다. "
              "GitHub 저장소 Settings → Secrets and variables → Actions 에 ANTHROPIC_API_KEY 를 등록하세요.",
              file=sys.stderr)
        return 1

    data = lib.load_topics()
    posts = lib.load_posts()
    facts = lib.load_facts()
    if not facts:
        print("[error] data/facts_2027.md 사실 확인 시트가 없습니다.", file=sys.stderr)
        return 1

    # 주제 자동 리필: 미발행 주제가 5개 미만이면 글 작성 전에 15~20개를 생성해 큐에 추가
    if args.topic is None:
        pending = count_pending_topics(data, posts)
        if pending < REFILL_THRESHOLD:
            print(f"[refill] 미발행 주제 {pending}개(<{REFILL_THRESHOLD}) → 새 주제 자동 리필을 시도합니다.")
            added, refill_err = refill_topics(api_key, args.model, data, posts, facts)
            if refill_err:
                print(f"[warn] 주제 리필 실패(기존 주제로 계속 진행): {refill_err}", file=sys.stderr)
            else:
                print(f"[refill] 새 주제 {len(added)}개 추가 (중복 제거 후)")
                for t in added:
                    print(f"  + [{t['category']}] {t['title']} ({t['slug']})")
                if added and not args.dry_run:
                    lib.save_topics(data)
        else:
            print(f"[refill] 미발행 주제 {pending}개 — 리필 기준({REFILL_THRESHOLD}개) 이상이라 건너뜁니다.")

    topic = pick_topic(data, posts, args.topic)
    if topic is None:
        print("[info] 발행할 새 주제가 없습니다. data/topics.json 에 주제를 추가하거나 published/skipped 상태를 확인하세요.")
        return 0

    print(f"[info] 주제 선택: {topic.get('slug')} — {topic.get('title')}")
    recent_titles = [p.get("title", "") for p in posts]
    calc_anchor = lib.CALC_ANCHORS.get(topic.get("calculator", ""), "calculator")

    cand = None
    qa_issues: list[str] = []
    feedback: list[str] = []
    prev: dict | None = None
    for attempt in range(1, 4):
        prompt = build_write_prompt(topic, facts, recent_titles)
        if feedback:
            prompt += (
                "\n\n[이전 초안에서 지적된 문제 — 이번에는 반드시 고치세요]\n"
                + "\n".join(f"- {f}" for f in feedback)
                + "\n특히 분량은 공백·태그 제외 1,400자 이상(목표 1,600~2,200자, 공백 포함 약 2,000~2,700자)을 반드시 채우세요."
            )
            if prev is not None and prev.get("body_html"):
                prompt += (
                    f"\n\n[이전 초안 — 공백 제외 {prev.get('char_count', '?')}자로 분량 부족]\n"
                    + str(prev.get("body_html", ""))
                    + "\n\n[수정 지시] 위 초안의 사실·수치·링크는 그대로 유지하면서, 각 h2 절에 빠진 설명"
                    "(적용 대상, 계산 예시, 신청·납부 절차, 주의사항, 확인처)을 보충해 본문을 공백 제외 "
                    "1,600자 이상(공백 포함 2,000자 이상)으로 확장하세요. h2는 4~5개, 각 h2 아래 최소 2개 "
                    "단락(단락당 2~4문장)을 두고, 표 또는 체크리스트를 1개 이상 포함하세요. "
                    "출력은 처음부터 끝까지 완전한 JSON 객체 하나만, 설명 문장 없이 출력하세요."
                )
        try:
            resp = call_claude(
                api_key, args.model, WRITE_SYSTEM,
                prompt,
                max_tokens=16000,
            )
            print(f"[write {attempt}] {usage_line(resp)}")
            raw_text = extract_text(resp)
            parsed = parse_json_object(raw_text)
            cleaned, issues = validate_candidate(parsed, topic, posts)
        except (ClaudeError, ValueError, json.JSONDecodeError) as e:
            print(f"[write {attempt}] 실패: {e}", file=sys.stderr)
            feedback.append(f"응답 형식 오류: {e}")
            if attempt == 3:
                raise
            continue

        if cleaned is None:
            print(f"[write {attempt}] 검증 실패: {'; '.join(issues)}", file=sys.stderr)
            feedback.extend(issues)
            continue
        if issues:
            print(f"[write {attempt}] 구조 문제: {'; '.join(issues)}")
            qa_issues = issues
            feedback.extend(issues)
            prev = cleaned
            if attempt < 3:
                continue
        cand = cleaned
        qa_issues = issues
        break

    if cand is None:
        reason = "초안 생성 실패: " + "; ".join(qa_issues or ["알 수 없음"])
        print(f"[skip] {reason}")
        if not args.dry_run:
            mark_skipped(data, topic, reason)
            lib.save_topics(data)
        return 0

    # 2차 호출: 자동 검토(QA)
    qa_prompt = build_qa_prompt(cand, cand["body_html"], cand["char_count"], facts,
                                recent_titles, cand["removed_tags"])
    try:
        qa_resp = call_claude(api_key, args.model, QA_SYSTEM, qa_prompt, max_tokens=4000, effort="low")
        print(f"[qa] {usage_line(qa_resp)}")
        qa = parse_json_object(extract_text(qa_resp))
    except (ClaudeError, ValueError, json.JSONDecodeError) as e:
        print(f"[error] QA 호출 실패: {e}", file=sys.stderr)
        return 1

    score = qa.get("score")
    try:
        score_num = float(score)
    except (TypeError, ValueError):
        score_num = 0.0
    qa_pass = bool(qa.get("pass"))
    issues = [str(i) for i in (qa.get("issues") or [])]
    all_issues = list(dict.fromkeys(qa_issues + issues))

    print(f"[qa] pass={qa_pass} score={score_num} issues={all_issues}")

    passed = qa_pass and score_num >= QA_MIN_SCORE and not qa_issues
    if not passed:
        reason = f"QA 미통과 (pass={qa_pass}, score={score_num}): " + "; ".join(all_issues or ["사유 없음"])
        print(f"[skip] 발행하지 않고 건너뜁니다 — {reason}")
        if not args.dry_run:
            mark_skipped(data, topic, reason)
            lib.save_topics(data)
        return 0

    print(f"[ok] QA 통과 — 제목: {cand['title']} ({cand['char_count']}자, score {score_num})")
    if cand.get("visual_issues"):
        print(f"[visual] LLM 도식 스펙 무효(자동 도식으로 폴백): {'; '.join(cand['visual_issues'])}")
    for key, label in (("tldr_issues", "tldr"), ("myths_issues", "myths"),
                       ("calculator_issues", "calculator"), ("secondary_visual_issues", "secondary_visual")):
        if cand.get(key):
            print(f"[upgrades] LLM {label} 스펙 무효(해당 요소는 건너뜀/자동 대체): {'; '.join(cand[key])}")
    body_final, _upgrade_used = compose_upgraded_post(cand["body_html"], cand, topic)
    if args.dry_run:
        print("[dry-run] 파일을 저장하지 않았습니다.")
        print(json.dumps({k: v for k, v in cand.items() if k != "body_html"}, ensure_ascii=False, indent=2))
        return 0

    post = publish(topic, cand, qa, args.model, body_final)
    lib.save_topics(data)
    print(f"[publish] posts/{post['slug']}.html 생성 · data/posts.json 갱신 · topics.json published=true")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ClaudeError as exc:
        print(f"[error] Claude API 오류: {exc}", file=sys.stderr)
        raise SystemExit(1)
