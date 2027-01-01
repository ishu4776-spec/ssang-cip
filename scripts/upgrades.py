#!/usr/bin/env python3
"""차계산랩 글 업그레이드 컴포넌트 — 핵심 결론 카드(TL;DR), OX 착각 vs 사실 카드,
인라인 미니 계산기 마운트 지점을 검증·렌더링한다.

설계 원칙 (visuals.py 와 동일)
  - LLM은 원시 HTML/SVG/스크립트를 쓰지 않는다. 구조화 JSON 스펙만 받아 Python이 결정론적으로 렌더링한다.
  - 모든 문자열은 꺾쇠(< >)를 거부하고, 출력 시 HTML 이스케이프한다.
  - 스펙에 적힌 숫자는 그 글 본문(태그·도식 제외)에 실제로 있는 숫자만 허용한다(check_text_numbers).
  - 인라인 계산기는 계산식을 복제하지 않고 assets/calculators.js 의 검증된 함수를 그대로 쓴다.
    Python은 마운트 지점(data-inline-calc + data-defaults)만 만들고, JS가 위젯을 렌더링한다.
"""
from __future__ import annotations

import html
import json
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import visuals  # noqa: E402
import site_lib as lib  # noqa: E402

# ── 인라인 계산기 메타 ───────────────────────────────────────────────

CALC_TYPES = ("car-tax", "acquisition", "installment")

CALC_META = {
    "car-tax": {
        "anchor": "car-tax",
        "aria": "미니 자동차세 연납 계산기",
        "tag": "미니 계산기",
        "title": "내 차 자동차세 연납·공제액, 바로 계산",
        "desc": "차량 유형·배기량·최초 등록 연월·연납 시기를 바꾸면 연세액과 공제액이 바로 바뀝니다.",
        "foot": "참고용 추정치 · 실제 고지액은 위택스(wetax.go.kr) 또는 관할 지자체 확인",
    },
    "acquisition": {
        "anchor": "acquisition",
        "aria": "미니 취득세 계산기",
        "tag": "미니 계산기",
        "title": "내 차 취득세·감면 후 납부액, 바로 계산",
        "desc": "차량 가격·차종·친환경차 구분을 고르면 취득세와 지방교육세, 감면액을 계산합니다.",
        "foot": "참고용 추정치 · 실제 세액은 위택스(wetax.go.kr)와 관할 시·군·구청 확인",
    },
    "installment": {
        "anchor": "loan",
        "aria": "미니 신차 할부 계산기",
        "tag": "미니 계산기",
        "title": "신차 할부 월 납입금, 바로 계산",
        "desc": "차량 가격·선수금·연 금리·할부 기간을 바꾸면 월 납입금과 총 이자가 바로 바뀝니다.",
        "foot": "참고용 추정치 · 실제 금리와 조건은 금융사 안내 확인",
    },
}

DEFAULT_CALC_DEFAULTS = {
    "car-tax": {"vehicle": "ice", "cc": 1598, "regYear": 2026, "regMonth": 3, "month": 1},
    "acquisition": {"price": 44000000, "priceMode": "incl", "vehicleType": "passenger", "eco": "none"},
    "installment": {"price": 30000000, "down": 5000000, "ratePct": 5.0, "months": 60},
}

_CALC_WIDGETS = {
    "car-tax": "calcCarTaxAnnual",
    "acquisition": "calcAcquisitionTax",
    "installment": "calcAutoLoan",
}

# ── 공통 정리 헬퍼 ──────────────────────────────────────────────────


def _clean_str(value, maxlen: int) -> str | None:
    """제어문자를 지우고 공백을 정리한다. 꺾쇠(< >)나 과도한 길이는 무효(None)."""
    if value is None or not isinstance(value, str):
        return None
    s = "".join(ch for ch in value if ch == "\n" or ord(ch) >= 32)
    s = re.sub(r"\s+", " ", s).strip()
    if not s or "<" in s or ">" in s or len(s) > maxlen:
        return None
    return s


def _int_in(value, lo: int, hi: int):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    v = float(value)
    if not math.isfinite(v):
        return None
    iv = int(round(v))
    if iv < lo or iv > hi:
        return None
    return iv


def _num_in(value, lo: float, hi: float):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    v = float(value)
    if not math.isfinite(v) or v < lo or v > hi:
        return None
    return int(v) if v.is_integer() else round(v, 2)


# ── TL;DR 핵심 결론 카드 ────────────────────────────────────────────


def validate_tldr(raw) -> tuple[dict | None, list[str]]:
    """{points: [2~3줄], stats: [{label, value} 2~3개]} 검증."""
    errors: list[str] = []
    if not isinstance(raw, dict):
        return None, ["tldr가 JSON 객체가 아닙니다"]
    points_raw = raw.get("points")
    if not isinstance(points_raw, list) or not (2 <= len(points_raw) <= 3):
        errors.append("tldr.points는 2~3개 문자열 배열이어야 합니다")
        points_raw = []
    points = []
    for i, p in enumerate(points_raw):
        s = _clean_str(p, 130)
        if not s:
            errors.append(f"tldr.points[{i}] 형식 오류(1~130자, 꺾쇠 금지)")
        else:
            points.append(s)
    stats_raw = raw.get("stats")
    if not isinstance(stats_raw, list) or not (2 <= len(stats_raw) <= 3):
        errors.append("tldr.stats는 2~3개 {label, value} 배열이어야 합니다")
        stats_raw = []
    stats = []
    for i, st in enumerate(stats_raw):
        if not isinstance(st, dict):
            errors.append(f"tldr.stats[{i}]가 객체가 아닙니다")
            continue
        label = _clean_str(st.get("label"), 20)
        value = _clean_str(st.get("value"), 20)
        if not label:
            errors.append(f"tldr.stats[{i}].label 형식 오류(1~20자)")
        if not value:
            errors.append(f"tldr.stats[{i}].value 형식 오류(1~20자)")
        if label and value:
            stats.append({"label": label, "value": value})
    if errors:
        return None, errors
    return {"points": points, "stats": stats}, []


def tldr_texts(spec: dict) -> list[str]:
    out = list(spec.get("points", []))
    for st in spec.get("stats", []):
        out.extend([st.get("label", ""), st.get("value", "")])
    return [s for s in out if s]


def render_tldr_html(spec: dict) -> str:
    points = "".join(f"<li>{html.escape(p)}</li>" for p in spec.get("points", []))
    stats = "".join(
        '<div class="tldr-stat"><span class="tldr-stat-label">'
        + html.escape(st["label"])
        + '</span><strong class="tldr-stat-value">'
        + html.escape(st["value"])
        + "</strong></div>"
        for st in spec.get("stats", [])
    )
    return (
        "<!-- UPGRADE:TLDR:START -->\n"
        '<aside class="tldr-card" aria-label="핵심 결론 요약">\n'
        '  <div class="tldr-head"><span class="tldr-badge">3초 요약</span>'
        '<span class="tldr-title">이 글의 핵심 결론</span></div>\n'
        f'  <ul class="tldr-points">{points}</ul>\n'
        f'  <div class="tldr-stats">{stats}</div>\n'
        "</aside>\n"
        "<!-- UPGRADE:TLDR:END -->"
    )


# ── OX 착각 vs 사실 카드 ───────────────────────────────────────────


def validate_myths(raw) -> tuple[list[dict] | None, list[str]]:
    """[{myth, fact}] 1~2쌍 검증."""
    errors: list[str] = []
    if not isinstance(raw, list) or not (1 <= len(raw) <= 2):
        return None, ["myths는 1~2개 {myth, fact} 배열이어야 합니다"]
    out = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            errors.append(f"myths[{i}]가 객체가 아닙니다")
            continue
        myth = _clean_str(item.get("myth"), 130)
        fact = _clean_str(item.get("fact"), 160)
        if not myth:
            errors.append(f"myths[{i}].myth 형식 오류(1~130자, 꺾쇠 금지)")
        if not fact:
            errors.append(f"myths[{i}].fact 형식 오류(1~160자, 꺾쇠 금지)")
        if myth and fact:
            out.append({"myth": myth, "fact": fact})
    if errors:
        return None, errors
    return out, []


def myths_texts(myths: list[dict]) -> list[str]:
    out = []
    for m in myths or []:
        out.extend([m.get("myth", ""), m.get("fact", "")])
    return [s for s in out if s]


def render_ox_html(myths: list[dict]) -> str:
    items = []
    for m in myths or []:
        items.append(
            '<div class="ox-item">'
            '<div class="ox-row ox-myth"><span class="ox-mark" aria-hidden="true">❌</span>'
            f'<div class="ox-body"><span class="ox-label">흔한 착각</span><p class="ox-text">{html.escape(m["myth"])}</p></div></div>'
            '<div class="ox-row ox-fact"><span class="ox-mark" aria-hidden="true">⭕</span>'
            f'<div class="ox-body"><span class="ox-label">사실</span><p class="ox-text">{html.escape(m["fact"])}</p></div></div>'
            "</div>"
        )
    return (
        "<!-- UPGRADE:OX:START -->\n"
        '<section class="ox-card" aria-label="흔한 착각과 사실">\n'
        '  <p class="ox-title"><span class="ox-title-badge">OX</span>흔한 착각 vs 사실</p>\n'
        f'  <div class="ox-list">{"".join(items)}</div>\n'
        "</section>\n"
        "<!-- UPGRADE:OX:END -->"
    )


# ── 인라인 미니 계산기 (마운트 지점) ────────────────────────────────


def _clean_calc_defaults(ctype: str, raw) -> dict:
    defaults = dict(DEFAULT_CALC_DEFAULTS[ctype])
    if not isinstance(raw, dict):
        return defaults
    if ctype == "car-tax":
        v = raw.get("vehicle")
        if v in ("ice", "ev"):
            defaults["vehicle"] = v
        for key, lo, hi in (("cc", 0, 10000), ("regYear", 1990, 2027), ("regMonth", 1, 12)):
            iv = _int_in(raw.get(key), lo, hi)
            if iv is not None:
                defaults[key] = iv
        m = _int_in(raw.get("month"), 1, 9)
        if m in (1, 3, 6, 9):
            defaults["month"] = m
    elif ctype == "acquisition":
        iv = _int_in(raw.get("price"), 0, 10_000_000_000)
        if iv is not None:
            defaults["price"] = iv
        if raw.get("priceMode") in ("incl", "excl"):
            defaults["priceMode"] = raw["priceMode"]
        if raw.get("vehicleType") in ("passenger", "compact", "commercial"):
            defaults["vehicleType"] = raw["vehicleType"]
        if raw.get("eco") in ("none", "hybrid", "ev", "hydrogen"):
            defaults["eco"] = raw["eco"]
    elif ctype == "installment":
        for key, lo, hi in (("price", 0, 10_000_000_000), ("down", 0, 10_000_000_000)):
            iv = _int_in(raw.get(key), lo, hi)
            if iv is not None:
                defaults[key] = iv
        rate = _num_in(raw.get("ratePct"), 0, 30)
        if rate is not None:
            defaults["ratePct"] = rate
        months = _int_in(raw.get("months"), 6, 120)
        if months is not None:
            defaults["months"] = months
    return defaults


def validate_calculator(raw) -> tuple[dict | None, list[str]]:
    """문자열('car-tax'|'acquisition'|'loan'→'installment') 또는 {type, defaults} 검증."""
    if raw is None:
        return None, ["calculator가 비어 있습니다"]
    if isinstance(raw, str):
        ctype = raw.strip()
        defaults_raw = None
    elif isinstance(raw, dict):
        ctype = str(raw.get("type", "")).strip()
        defaults_raw = raw.get("defaults")
    else:
        return None, ["calculator는 문자열 또는 {type, defaults} 객체여야 합니다"]
    if ctype == "loan":
        ctype = "installment"
    if ctype not in CALC_TYPES:
        return None, [f"calculator.type은 {', '.join(CALC_TYPES)} 중 하나여야 합니다: {ctype!r}"]
    defaults = _clean_calc_defaults(ctype, defaults_raw)
    return {"type": ctype, "defaults": defaults}, []


def render_calc_html(spec: dict) -> str:
    ctype = spec["type"]
    meta = CALC_META[ctype]
    defaults_json = json.dumps(spec.get("defaults") or DEFAULT_CALC_DEFAULTS[ctype], ensure_ascii=False, separators=(",", ":"))
    attr_defaults = html.escape(defaults_json, quote=True)
    return (
        "<!-- UPGRADE:CALC:START -->\n"
        f'<section class="inline-calc" data-inline-calc="{html.escape(ctype)}" data-defaults="{attr_defaults}" '
        f'aria-label="{html.escape(meta["aria"])}">\n'
        '  <div class="inline-calc-head">\n'
        f'    <span class="inline-calc-tag">{html.escape(meta["tag"])}</span>\n'
        f'    <h3 class="inline-calc-title">{html.escape(meta["title"])}</h3>\n'
        f'    <p class="inline-calc-desc">{html.escape(meta["desc"])}</p>\n'
        "  </div>\n"
        '  <div class="inline-calc-body" data-inline-calc-body>\n'
        f'    <noscript><p class="inline-calc-noscript">이 계산기는 자바스크립트가 필요합니다. '
        f'<a href="../index.html#{html.escape(meta["anchor"])}">전체 계산기에서 계산하기 →</a></p></noscript>\n'
        "  </div>\n"
        f'  <p class="inline-calc-foot">{html.escape(meta["foot"])}</p>\n'
        "</section>\n"
        "<!-- UPGRADE:CALC:END -->"
    )


def auto_calculator(topic: dict | None, title: str = "", category: str = "", body_text: str = "") -> dict:
    """LLM calculator 필드가 없거나 무효일 때 주제·제목·키워드로 계산기를 결정론적으로 고른다."""
    topic = topic or {}
    text = " ".join([title or "", category or "", str(topic.get("title") or ""), " ".join(topic.get("keywords") or [])])
    if "취득세" in text:
        ctype = "acquisition"
    elif "할부" in text or "금리" in text:
        ctype = "installment"
    else:
        base = str(topic.get("calculator") or "car-tax")
        ctype = {"car-tax": "car-tax", "acquisition": "acquisition", "loan": "installment"}.get(base, "car-tax")
    return {"type": ctype, "defaults": dict(DEFAULT_CALC_DEFAULTS[ctype])}


# ── 숫자 대조 ──────────────────────────────────────────────────────


def check_text_numbers(texts: list[str], plain_body: str) -> list[str]:
    """컴포넌트에 쓰인 숫자가 본문(태그 제거 텍스트)에 실제로 있는지 확인하고, 없는 토큰 목록을 돌려준다."""
    body_norm = re.sub(r"[\s,]+", "", plain_body or "")
    missing: list[str] = []
    for s in texts or []:
        for tok in visuals._number_tokens(s):
            if tok in body_norm:
                continue
            if tok not in missing:
                missing.append(tok)
    return missing


# ── 본문 주입·제거(멱등) ────────────────────────────────────────────

_INJECTED_RE = re.compile(
    r"\n*<!-- UPGRADE:(?:TLDR|OX|CALC):START -->[\s\S]*?<!-- UPGRADE:(?:TLDR|OX|CALC):END -->\n*"
)
_SECONDARY_FIGURE_RE = re.compile(r'\n*<figure class="visual-figure visual-figure-secondary"[\s\S]*?</figure>\n*')


def strip_injected(body_html: str) -> str:
    """이 모듈이 넣은 컴포넌트(핵심 결론·OX·인라인 계산기·보조 도식)를 모두 제거한 기본 본문."""
    b = _INJECTED_RE.sub("\n\n", body_html or "")
    b = _SECONDARY_FIGURE_RE.sub("\n\n", b)
    b = re.sub(r"\n{3,}", "\n\n", b).strip("\n")
    return b


def insert_block_before(body: str, marker: str, block: str) -> str | None:
    idx = body.find(marker)
    if idx == -1:
        return None
    prefix = body[:idx].rstrip("\n")
    suffix = body[idx:].lstrip("\n")
    return (prefix + "\n\n" if prefix else "") + block + "\n\n" + suffix


def insert_block_top(body: str, block: str) -> str:
    return block + "\n\n" + (body or "").lstrip("\n")


_H2_RE = re.compile(r"<h2(?:\s[^>]*)?>.*?</h2>", re.DOTALL | re.IGNORECASE)


def list_h2(body: str) -> list[str]:
    return _H2_RE.findall(body or "")


def compose_upgrades(body_html: str, cand: dict, topic: dict | None) -> tuple[str, list[str]]:
    """자동 발행 글 본문에 업그레이드 컴포넌트를 결정론적으로 붙인다.

    cand: validate_candidate 가 만든 정리된 후보 dict (tldr_spec, myths_spec, calculator_spec,
          secondary_visual_spec 포함).
    실패(숫자 불일치·무효 스펙·삽입 지점 없음)한 요소는 발행을 막지 않고 건너뛴다.
    반환: (새 본문 HTML, 실제 삽입한 요소 표기 목록)
    """
    base = strip_injected(body_html)
    plain = lib.strip_tags(visuals.strip_figures(base))
    used: list[str] = []

    h2s = list_h2(base)
    last_h2 = h2s[-1] if h2s else ""
    second_h2 = h2s[1] if len(h2s) >= 2 else last_h2

    # 1) OX 카드 — 두 번째 h2 앞
    myths = cand.get("myths_spec")
    if myths:
        missing = check_text_numbers(myths_texts(myths), plain)
        if missing:
            print(f"[upgrades] OX 카드에 본문과 다른 숫자가 있어 건너뜁니다: {', '.join(missing)}", file=sys.stderr)
        else:
            block = render_ox_html(myths)
            new = insert_block_before(base, second_h2, block) if second_h2 else None
            if new is None:
                print("[upgrades] OX 카드 삽입 지점(h2)을 찾지 못해 건너뜁니다.", file=sys.stderr)
            else:
                base = new
                used.append("ox")

    # 2) 보조 도식 — 마지막 h2 앞
    sec_spec = cand.get("secondary_visual_spec")
    if sec_spec:
        missing = visuals.check_numbers(sec_spec, plain)
        if missing:
            print(f"[upgrades] 보조 도식에 본문과 다른 숫자가 있어 건너뜁니다: {', '.join(missing)}", file=sys.stderr)
        else:
            fig = visuals.figure_html(sec_spec, secondary=True)
            new = insert_block_before(base, last_h2, fig) if (fig and last_h2) else None
            if new is None:
                print("[upgrades] 보조 도식 삽입 지점(h2)을 찾지 못해 건너뜁니다.", file=sys.stderr)
            else:
                base = new
                used.append(f"{sec_spec['type']}(secondary)")

    # 3) 인라인 미니 계산기 — 마지막 h2 앞 (LLM 지정이 없거나 무효면 자동 매핑)
    calc_spec = cand.get("calculator_spec")
    if not calc_spec:
        calc_spec = auto_calculator(topic, cand.get("title", ""), cand.get("category", ""), plain)
        calc_used = f"{calc_spec['type']}(auto)"
    else:
        calc_used = f"{calc_spec['type']}(llm)"
    if calc_spec and calc_spec.get("type") in CALC_TYPES:
        block = render_calc_html(calc_spec)
        new = insert_block_before(base, last_h2, block) if last_h2 else None
        if new is not None:
            base = new
            used.append(f"calc:{calc_used}")

    # 4) 핵심 결론 카드 — 본문 맨 위
    tldr_spec = cand.get("tldr_spec")
    if tldr_spec:
        missing = check_text_numbers(tldr_texts(tldr_spec), plain)
        if missing:
            print(f"[upgrades] 핵심 결론 카드에 본문과 다른 숫자가 있어 건너뜁니다: {', '.join(missing)}", file=sys.stderr)
        else:
            base = insert_block_top(base, render_tldr_html(tldr_spec))
            used.append("tldr")

    return base, used


def tldr_badge(spec: dict | None) -> dict | None:
    """OG 이미지용 핵심 숫자 배지 1개 — 핵심 결론 카드의 첫 번째 stat."""
    if not spec:
        return None
    stats = spec.get("stats") or []
    if not stats:
        return None
    st = stats[0]
    return {"label": st.get("label", ""), "value": st.get("value", "")}
