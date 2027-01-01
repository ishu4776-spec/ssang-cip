#!/usr/bin/env python3
"""차계산랩 인라인 SVG 도식 렌더러.

LLM이 원시 <svg> 코드를 쓰지 않도록, 검증된 구조화 데이터(visual JSON 스펙)만 받아
결정론적(deterministic)으로 깔끔한 인라인 SVG + <figure class="visual-figure">를 만든다.

지원 도식 유형
  - bar_compare   : 가로 막대 비교 차트 (공제율·연세액 비교 등)
  - vertical_bars : 세로 막대 차트 (차령별 경감율 등)
  - steps_flow    : 세로 단계 흐름도 카드 (신청 순서·계산 순서·절차)
  - breakdown     : 계산 분해 카드 (세액 구성·공식·결과 강조)
  - decision_flow : 예/아니요 판정 플로우차트 (질문 2~3개 → 결론 박스, 세로 중심 레이아웃)
  - timeline      : 기간 타임라인 (연간 일정·시기별 공제율 등, 세로 레일 레이아웃)

설계 원칙
  - 표준 라이브러리만 사용, 외부 API 호출 없음.
  - 모든 문자열은 HTML/XML 이스케이프한다(XSS 방지).
  - viewBox 폭 360 기준으로 모바일(≈390px 화면, 카드 안쪽 ≈300px)에서도 글자가 읽히도록
    큰 글씨와 넉넉한 줄바꿈을 사용하고, 한글 폭을 보수적으로 계산해 겹침·잘림을 막는다.
  - 스펙에 없는 숫자를 만들지 않는다. check_numbers()로 본문에 실제로 있는 숫자만 쓰였는지 검사한다.
"""
from __future__ import annotations

import html
import json
import math
import re
import sys
from html.parser import HTMLParser

# ── 팔레트 (assets/style.css 브랜드 토큰과 동일) ─────────────────────
W = 360
PAD = 10
INK = "#0f172a"
INK2 = "#334155"
MUTED = "#64748b"
LINE = "#e2e8f0"
LINE_STRONG = "#cbd5e1"
ACCENT = "#2563eb"
ACCENT_STRONG = "#1d4ed8"
ACCENT_SOFT = "#eff6ff"
ACCENT_LINE = "#bfdbfe"
BLUE_LIGHT = "#93c5fd"
BLUE_MID = "#3b82f6"
TRACK = "#e2e8f0"
AMBER = "#b45309"
AMBER_SOFT = "#fffbeb"
AMBER_LINE = "#fde68a"
GREEN = "#047857"
GREEN_SOFT = "#ecfdf5"
GREEN_LINE = "#a7f3d0"
SURFACE = "#ffffff"

SVG_FONT = "Pretendard, 'Apple SD Gothic Neo', 'Noto Sans KR', 'Malgun Gothic', sans-serif"

VISUAL_TYPES = ("bar_compare", "vertical_bars", "steps_flow", "breakdown", "decision_flow", "timeline")
# 보조 도식(한 글에 두 번째로 붙는 도식)으로 허용하는 유형
SECONDARY_VISUAL_TYPES = ("decision_flow", "timeline")

# ── 텍스트 폭 추정·줄바꿈 ────────────────────────────────────────────


def _char_w(ch: str, fs: float) -> float:
    """한 글자의 대략적인 진행 폭(px). 한글은 보수적으로 1em으로 본다."""
    o = ord(ch)
    if ch == " ":
        return fs * 0.30
    if ch == "\u00a0":
        return fs * 0.30
    if o < 128:
        if ch.isdigit():
            return fs * 0.60
        if ch.isupper():
            return fs * 0.70
        if ch in ".,:;'`|!·":
            return fs * 0.32
        if ch in "%~-−+/=×÷":
            return fs * 0.62
        if ch in "()[]{}":
            return fs * 0.38
        return fs * 0.56
    if ch in "·":
        return fs * 0.45
    if ch in "()":
        return fs * 0.45
    # 한글·한자·전각 기호 등
    return fs * 1.0


def text_width(s: str, fs: float, bold: bool = False) -> float:
    w = sum(_char_w(c, fs) for c in str(s))
    return w * (1.05 if bold else 1.0)


def wrap_text(text: str, max_px: float, fs: float, bold: bool = False) -> list[str]:
    """공백 기준으로 줄바꿈하고, 한 단어가 너무 길면 글자 단위로 나눈다."""
    s = str(text or "").strip()
    if bold:
        max_px = max_px / 1.05
    lines: list[str] = []
    for para in s.split("\n"):
        words = [w for w in para.split(" ") if w != ""]
        if not words:
            continue
        cur = ""
        for word in words:
            cand = f"{cur} {word}" if cur else word
            if text_width(cand, fs) <= max_px:
                cur = cand
                continue
            if cur:
                lines.append(cur)
                cur = ""
            if text_width(word, fs) <= max_px:
                cur = word
                continue
            # 너무 긴 단어는 글자 단위로 쪼갠다
            piece = ""
            for ch in word:
                if piece and text_width(piece + ch, fs) > max_px:
                    lines.append(piece)
                    piece = ch
                else:
                    piece += ch
            cur = piece
        if cur:
            lines.append(cur)
    return lines


# ── SVG 헬퍼 ────────────────────────────────────────────────────────


def _esc(value) -> str:
    return html.escape(str(value), quote=True)


def _attr(value) -> str:
    return html.escape(str(value), quote=True)


def _text(x, y, s, fs=16, fill=INK, weight=400, anchor="start") -> str:
    return (
        f'<text x="{round(x, 1)}" y="{round(y, 1)}" font-size="{fs}" font-weight="{weight}" '
        f'fill="{fill}" text-anchor="{anchor}">{html.escape(str(s), quote=False)}</text>'
    )


def _rect(x, y, w, h, rx=0, fill="#ffffff", stroke="none", sw=0) -> str:
    return (
        f'<rect x="{round(x, 1)}" y="{round(y, 1)}" width="{round(w, 1)}" height="{round(h, 1)}" '
        f'rx="{rx}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
    )


def _line(x1, y1, x2, y2, stroke=LINE, sw=1, dash: str | None = None) -> str:
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return (
        f'<line x1="{round(x1, 1)}" y1="{round(y1, 1)}" x2="{round(x2, 1)}" y2="{round(y2, 1)}" '
        f'stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round"{d}/>'
    )


def _svg(height: int, title: str, aria: str, body: str) -> str:
    return (
        f'<svg role="img" aria-label="{_attr(aria)}" viewBox="0 0 {W} {int(height)}" width="100%" '
        f'preserveAspectRatio="xMidYMid meet" xmlns="http://www.w3.org/2000/svg" '
        f'font-family="{_attr(SVG_FONT)}">'
        f"<title>{html.escape(str(title), quote=False)}</title>{body}</svg>"
    )


def _draw_title(title: str, top: int) -> tuple[list[str], int]:
    lines = wrap_text(title, W - 2 * PAD, 18, bold=True)
    out = []
    for i, line in enumerate(lines):
        out.append(_text(PAD, top + 19 + i * 27, line, 18, INK, 700))
    return out, top + len(lines) * 27


# ── 스키마 검증 ─────────────────────────────────────────────────────


def _clean_str(value, maxlen: int) -> str | None:
    """제어문자를 지우고 공백을 정리한다. HTML 꺾쇠·과도한 길이는 무효(None)."""
    if value is None:
        return None
    if not isinstance(value, str):
        return None
    s = "".join(ch for ch in value if ch == "\n" or ord(ch) >= 32)
    s = re.sub(r"[ \t]+", " ", s.replace("\n", " ")).strip()
    if not s:
        return None
    if "<" in s or ">" in s:
        return None
    if len(s) > maxlen:
        return None
    return s


def _clean_num(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    v = float(value)
    if not math.isfinite(v) or v < 0:
        return None
    return int(v) if v.is_integer() else round(v, 2)


def validate_visual(raw) -> tuple[dict | None, list[str]]:
    """구조화된 visual 스펙을 검증해 (정리된 스펙 또는 None, 오류 목록)을 돌려준다."""
    errors: list[str] = []
    if not isinstance(raw, dict):
        return None, ["visual 스펙이 JSON 객체가 아닙니다"]

    vtype = raw.get("type")
    if vtype not in VISUAL_TYPES:
        return None, [f"visual.type이 지원 유형({', '.join(VISUAL_TYPES)})이 아닙니다: {vtype!r}"]

    title = _clean_str(raw.get("title"), 60)
    if not title:
        errors.append("visual.title이 필요합니다(1~60자, 꺾쇠 금지)")
    caption = raw.get("caption")
    if caption is not None:
        caption = _clean_str(caption, 240)
        if caption is None:
            errors.append("visual.caption이 너무 길거나 형식이 잘못됐습니다(≤240자)")

    clean: dict = {"type": vtype, "title": title or ""}
    if caption:
        clean["caption"] = caption

    if vtype == "bar_compare":
        items_raw = raw.get("items")
        if not isinstance(items_raw, list) or not (2 <= len(items_raw) <= 6):
            errors.append("bar_compare.items는 2~6개 배열이어야 합니다")
            items_raw = []
        items = []
        for i, it in enumerate(items_raw):
            if not isinstance(it, dict):
                errors.append(f"bar_compare.items[{i}]가 객체가 아닙니다")
                continue
            label = _clean_str(it.get("label"), 14)
            sub = it.get("sub")
            if sub is not None:
                sub = _clean_str(sub, 18)
                if sub is None:
                    errors.append(f"items[{i}].sub 형식 오류(≤18자)")
            display = _clean_str(it.get("display"), 14)
            value = _clean_num(it.get("value"))
            if not label:
                errors.append(f"items[{i}].label 형식 오류(1~14자)")
            if not display:
                errors.append(f"items[{i}].display 형식 오류(1~14자)")
            if value is None:
                errors.append(f"items[{i}].value는 0 이상의 숫자여야 합니다")
            if label and display and value is not None:
                entry = {"label": label, "value": value, "display": display}
                if sub:
                    entry["sub"] = sub
                items.append(entry)
        if items and max(it["value"] for it in items) <= 0:
            errors.append("bar_compare.items 값이 모두 0입니다")
        clean["items"] = items
        hl = raw.get("highlight")
        if hl is not None:
            if isinstance(hl, bool) or not isinstance(hl, int) or not (0 <= hl < len(items)):
                errors.append("bar_compare.highlight는 items 범위의 정수여야 합니다")
            else:
                clean["highlight"] = hl

    elif vtype == "vertical_bars":
        unit = raw.get("unit")
        if unit is not None:
            unit = _clean_str(unit, 4)
            if unit is None:
                errors.append("vertical_bars.unit 형식 오류(≤4자)")
            else:
                clean["unit"] = unit
        items_raw = raw.get("items")
        if not isinstance(items_raw, list) or not (2 <= len(items_raw) <= 8):
            errors.append("vertical_bars.items는 2~8개 배열이어야 합니다")
            items_raw = []
        items = []
        for i, it in enumerate(items_raw):
            if not isinstance(it, dict):
                errors.append(f"vertical_bars.items[{i}]가 객체가 아닙니다")
                continue
            label = _clean_str(it.get("label"), 8)
            display = _clean_str(it.get("display"), 10)
            value = _clean_num(it.get("value"))
            if not label:
                errors.append(f"items[{i}].label 형식 오류(1~8자)")
            if not display:
                errors.append(f"items[{i}].display 형식 오류(1~10자)")
            if value is None:
                errors.append(f"items[{i}].value는 0 이상의 숫자여야 합니다")
            if label and display and value is not None:
                items.append({"label": label, "value": value, "display": display})
        if items and max(it["value"] for it in items) <= 0:
            errors.append("vertical_bars.items 값이 모두 0입니다")
        clean["items"] = items

    elif vtype == "steps_flow":
        steps_raw = raw.get("steps")
        if not isinstance(steps_raw, list) or not (2 <= len(steps_raw) <= 6):
            errors.append("steps_flow.steps는 2~6개 배열이어야 합니다")
            steps_raw = []
        steps = []
        for i, st in enumerate(steps_raw):
            if not isinstance(st, dict):
                errors.append(f"steps_flow.steps[{i}]가 객체가 아닙니다")
                continue
            stitle_raw = st.get("title")
            stitle = _clean_str(stitle_raw, 24) if stitle_raw is not None else None
            if stitle_raw is not None and stitle is None:
                errors.append(f"steps[{i}].title 형식 오류(≤24자, 꺾쇠 금지)")
            desc_raw = st.get("desc")
            desc = _clean_str(desc_raw, 120) if desc_raw is not None else None
            if desc_raw is not None and desc is None:
                errors.append(f"steps[{i}].desc 형식 오류(1~120자, 꺾쇠 금지)")
            if not desc and not stitle:
                errors.append(f"steps[{i}]에 title 또는 desc가 필요합니다")
                continue
            entry = {}
            if stitle:
                entry["title"] = stitle
            if desc:
                entry["desc"] = desc
            steps.append(entry)
        clean["steps"] = steps

    elif vtype == "breakdown":
        expr = raw.get("expression")
        if expr is not None:
            expr = _clean_str(expr, 40)
            if expr is None:
                errors.append("breakdown.expression 형식 오류(≤40자)")
            else:
                clean["expression"] = expr
        rows_raw = raw.get("rows")
        if not isinstance(rows_raw, list) or not (1 <= len(rows_raw) <= 6):
            errors.append("breakdown.rows는 1~6개 배열이어야 합니다")
            rows_raw = []
        rows = []
        for i, row in enumerate(rows_raw):
            if not isinstance(row, dict):
                errors.append(f"breakdown.rows[{i}]가 객체가 아닙니다")
                continue
            label = _clean_str(row.get("label"), 34)
            value = _clean_str(row.get("value"), 18)
            tone = row.get("tone", "plain")
            if tone not in ("plain", "save", "total"):
                errors.append(f"rows[{i}].tone은 plain/save/total 중 하나여야 합니다")
                tone = "plain"
            if not label:
                errors.append(f"rows[{i}].label 형식 오류(1~34자)")
            if not value:
                errors.append(f"rows[{i}].value 형식 오류(1~18자)")
            if label and value:
                rows.append({"label": label, "value": value, "tone": tone})
        clean["rows"] = rows
        result = raw.get("result")
        if result is not None:
            if not isinstance(result, dict):
                errors.append("breakdown.result는 객체여야 합니다")
            else:
                rl = _clean_str(result.get("label"), 22)
                rv = _clean_str(result.get("value"), 16)
                if not rl or not rv:
                    errors.append("breakdown.result에 label(≤22자)·value(≤16자)가 필요합니다")
                else:
                    clean["result"] = {"label": rl, "value": rv}

    elif vtype == "decision_flow":
        questions = _validate_decision_questions(raw.get("questions"), errors)
        clean["questions"] = questions
        result_raw = raw.get("result")
        result = None
        if not isinstance(result_raw, dict):
            errors.append("decision_flow.result는 {label, text} 객체여야 합니다")
        else:
            rl = _clean_str(result_raw.get("label"), 18)
            rt = _clean_str(result_raw.get("text"), 80)
            if not rl or not rt:
                errors.append("decision_flow.result.label(≤18자)·text(≤80자)가 필요합니다")
            else:
                result = {"label": rl, "text": rt}
        if result:
            clean["result"] = result
        # 마지막 질문에서 'next'로 이어지는 분기가 있어야 result에 도달한다
        if questions and result is not None:
            last = questions[-1]
            if last["yes"] != "next" and last["no"] != "next":
                errors.append("decision_flow 마지막 질문의 yes 또는 no 중 하나는 'next'여야 결론(result)으로 이어집니다")

    elif vtype == "timeline":
        items_raw = raw.get("items")
        if not isinstance(items_raw, list) or not (2 <= len(items_raw) <= 6):
            errors.append("timeline.items는 2~6개 배열이어야 합니다")
            items_raw = []
        items = []
        for i, it in enumerate(items_raw):
            if not isinstance(it, dict):
                errors.append(f"timeline.items[{i}]가 객체가 아닙니다")
                continue
            when = _clean_str(it.get("when"), 12)
            label = _clean_str(it.get("label"), 34)
            desc_raw = it.get("desc")
            desc = _clean_str(desc_raw, 70) if desc_raw is not None else None
            if desc_raw is not None and desc is None:
                errors.append(f"timeline.items[{i}].desc 형식 오류(≤70자, 꺾쇠 금지)")
            if not when:
                errors.append(f"timeline.items[{i}].when 형식 오류(1~12자)")
            if not label:
                errors.append(f"timeline.items[{i}].label 형식 오류(1~34자)")
            if when and label:
                entry = {"when": when, "label": label}
                if desc:
                    entry["desc"] = desc
                items.append(entry)
        clean["items"] = items
        hl = raw.get("highlight")
        if hl is not None:
            if isinstance(hl, bool) or not isinstance(hl, int) or not (0 <= hl < len(items)):
                errors.append("timeline.highlight는 items 범위의 정수여야 합니다")
            else:
                clean["highlight"] = hl

    if errors:
        return None, errors
    return clean, []


def _validate_decision_questions(raw, errors: list[str]) -> list[dict]:
    """decision_flow.questions 검증. 각 질문의 yes/no는 'next'(다음 질문/결론으로) 또는 {label, text}(종결)."""
    if not isinstance(raw, list) or not (2 <= len(raw) <= 3):
        errors.append("decision_flow.questions는 2~3개 배열이어야 합니다")
        return []
    questions: list[dict] = []
    for i, q in enumerate(raw):
        if not isinstance(q, dict):
            errors.append(f"decision_flow.questions[{i}]가 객체가 아닙니다")
            continue
        qt = _clean_str(q.get("q"), 70)
        if not qt:
            errors.append(f"decision_flow.questions[{i}].q 형식 오류(1~70자, 꺾쇠 금지)")
        yes = _validate_decision_branch(q.get("yes"), f"questions[{i}].yes", errors)
        no = _validate_decision_branch(q.get("no"), f"questions[{i}].no", errors)
        if yes == "next" and no == "next":
            errors.append(f"decision_flow.questions[{i}]의 yes·no가 모두 next이면 안 됩니다")
            continue
        if qt and yes and no:
            questions.append({"q": qt, "yes": yes, "no": no})
    return questions


def _validate_decision_branch(raw, field: str, errors: list[str]):
    if raw == "next":
        return "next"
    if isinstance(raw, dict):
        label = _clean_str(raw.get("label"), 18)
        text = _clean_str(raw.get("text"), 80)
        if not label:
            errors.append(f"decision_flow.{field}.label 형식 오류(1~18자, 꺾쇠 금지)")
        if not text:
            errors.append(f"decision_flow.{field}.text 형식 오류(1~80자, 꺾쇠 금지)")
        if label and text:
            return {"label": label, "text": text}
        return None
    errors.append(f"decision_flow.{field}는 'next' 또는 {{label, text}} 객체여야 합니다")
    return None


# ── 렌더러 ──────────────────────────────────────────────────────────


def _render_bar_compare(spec: dict) -> tuple[str, str, int]:
    items = spec["items"]
    highlight = spec.get("highlight")
    title = spec["title"]
    title_svg, y = _draw_title(title, PAD)
    body = list(title_svg)
    y += 10

    has_sub = any(it.get("sub") for it in items)
    row_h = 50 if has_sub else 38

    disp_fs = 17
    while disp_fs > 13 and max(text_width(it["display"], disp_fs, bold=True) for it in items) > 96:
        disp_fs -= 1
    max_disp = max(text_width(it["display"], disp_fs, bold=True) for it in items)

    lab_fs = 16
    max_lab = max(text_width(it["label"], lab_fs) for it in items)
    if max_lab > 100:
        lab_fs = max(12, int(lab_fs * 100 / max_lab))
    sub_fs = 15
    while sub_fs > 11 and max((text_width(it.get("sub", ""), sub_fs) for it in items), default=0) > 104:
        sub_fs -= 1

    track_x0 = PAD + 108  # 118
    track_x1 = W - PAD - max_disp - 8
    track_w = max(48.0, track_x1 - track_x0)
    max_v = max(it["value"] for it in items) or 1

    for i, it in enumerate(items):
        ry = y + i * row_h
        bar_top = ry + (16 if has_sub else 12)
        bar_h = 14
        is_hl = highlight == i
        if has_sub:
            body.append(_text(PAD, ry + 17, it["label"], lab_fs, INK, 600))
            if it.get("sub"):
                body.append(_text(PAD, ry + 39, it["sub"], sub_fs, MUTED))
        else:
            body.append(_text(PAD, ry + 25, it["label"], lab_fs, INK, 600))
        body.append(_rect(track_x0, bar_top, track_w, bar_h, rx=bar_h / 2, fill=TRACK))
        bw = round(it["value"] / max_v * track_w)
        if bw > 0:
            bw = max(bar_h, bw)
            body.append(_rect(track_x0, bar_top, min(bw, track_w), bar_h, rx=bar_h / 2,
                              fill=ACCENT_STRONG if is_hl else BLUE_MID))
        base_y = bar_top + bar_h / 2 + disp_fs * 0.36
        body.append(_text(W - PAD, base_y, it["display"], disp_fs,
                          ACCENT_STRONG if is_hl else INK, 700, anchor="end"))

    height = y + len(items) * row_h + PAD - 4
    aria = f"{title} 막대 비교 차트"
    return "".join(body), aria, height


def _nice_ceil(v: float) -> float:
    if v <= 0:
        return 1.0
    mag = 10 ** math.floor(math.log10(v))
    for m in (1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        if m * mag >= v:
            return m * mag
    return 10 * mag


def _fmt_axis(v: float) -> str:
    return f"{int(round(v)):,}" if abs(v - round(v)) < 1e-6 else f"{v:.1f}"


def _render_vertical_bars(spec: dict) -> tuple[str, str, int]:
    items = spec["items"]
    unit = spec.get("unit", "")
    title = spec["title"]
    title_svg, y = _draw_title(title, PAD)
    body = list(title_svg)
    y += 18

    max_v = max(it["value"] for it in items)
    axis_max = _nice_ceil(max_v)
    ticks = [0, axis_max * 0.5, axis_max]
    tick_labels = [f"{_fmt_axis(t)}{unit}" for t in ticks]
    left = 10 + max(text_width(s, 15) for s in tick_labels) + 6
    x0, x1 = left, W - PAD
    plot_top = y + 14
    plot_h = 150
    baseline = plot_top + plot_h

    for t, lab in zip(ticks, tick_labels):
        gy = baseline - (t / axis_max) * plot_h
        body.append(_line(x0, gy, x1, gy, LINE if t else LINE_STRONG, 1))
        body.append(_text(x0 - 6, gy + 5, lab, 15, MUTED, anchor="end"))

    n = len(items)
    slot = (x1 - x0) / n
    bar_w = min(30.0, max(12.0, slot * 0.52))
    colors = ("#93c5fd", "#60a5fa", "#3b82f6", "#2563eb", "#1d4ed8")
    for i, it in enumerate(items):
        cx = x0 + slot * (i + 0.5)
        h = it["value"] / axis_max * plot_h
        by = baseline - h
        t = it["value"] / axis_max if axis_max else 0
        color = "#cbd5e1" if it["value"] <= 0 else colors[min(len(colors) - 1, int(t * (len(colors) - 1) + 0.35))]
        if h <= 0:
            body.append(_line(cx - bar_w / 2, baseline - 1, cx + bar_w / 2, baseline - 1, LINE_STRONG, 2))
        else:
            body.append(_rect(cx - bar_w / 2, by, bar_w, max(h, 4), rx=5, fill=color))
        body.append(_text(cx, by - 7, it["display"], 15, INK, 700, anchor="middle"))
        lfs = 15
        lw = text_width(it["label"], lfs)
        if lw > slot - 6:
            lfs = max(11, int(lfs * (slot - 6) / lw))
        body.append(_text(cx, baseline + 22, it["label"], lfs, INK2, 600, anchor="middle"))

    height = baseline + 34
    aria = f"{title} 세로 막대 차트"
    return "".join(body), aria, height


def _render_steps_flow(spec: dict) -> tuple[str, str, int]:
    steps = spec["steps"]
    title = spec["title"]
    title_svg, y = _draw_title(title, PAD)
    body = list(title_svg)
    y += 10

    text_x = 52
    text_max = W - PAD - text_x - 10  # 288
    n = len(steps)
    for i, st in enumerate(steps):
        tlines = wrap_text(st.get("title", ""), text_max, 16, bold=True) if st.get("title") else []
        dlines = wrap_text(st.get("desc", ""), text_max, 15) if st.get("desc") else []

        cursor = y + 12
        if tlines:
            cursor += len(tlines) * 21 + (3 if dlines else 0)
        if dlines:
            cursor += len(dlines) * 21
        card_h = max(50, (cursor - y) + 11)

        if i > 0:
            body.append(_line(32, y - 9, 32, y + 1, LINE_STRONG, 2))
        last = i == n - 1
        body.append(_rect(PAD, y, W - 2 * PAD, card_h, rx=11,
                          fill=ACCENT_SOFT if last else SURFACE, stroke=ACCENT_LINE if last else LINE, sw=1))
        body.append(f'<circle cx="32" cy="{round(y + 24, 1)}" r="13" fill="{ACCENT}"/>')
        body.append(_text(32, y + 24 + 5.2, str(i + 1), 15, "#ffffff", 700, anchor="middle"))

        cy = y + 12
        for line in tlines:
            body.append(_text(text_x, cy + 17, line, 16, INK, 700))
            cy += 21
        if tlines and dlines:
            cy += 3
        for line in dlines:
            body.append(_text(text_x, cy + 16, line, 15, INK2, 400))
            cy += 21
        y += card_h
        if not last:
            y += 10

    height = y + PAD - 2
    aria = f"{title} 단계 흐름도"
    return "".join(body), aria, height


def _render_breakdown(spec: dict) -> tuple[str, str, int]:
    title = spec["title"]
    title_svg, y = _draw_title(title, PAD)
    body = list(title_svg)
    y += 8

    expr = spec.get("expression")
    if expr:
        elines = wrap_text(expr, W - 2 * PAD - 22, 15, bold=True)
        box_h = len(elines) * 21 + 14
        body.append(_rect(PAD, y, W - 2 * PAD, box_h, rx=9, fill=ACCENT_SOFT))
        for i, line in enumerate(elines):
            body.append(_text(W / 2, y + 7 + 15 + i * 21, line, 15, ACCENT_STRONG, 700, anchor="middle"))
        y += box_h + 8

    rows = spec["rows"]
    for row in rows:
        tone = row.get("tone", "plain")
        llines = wrap_text(row["label"], 200, 15)
        vfs = 16
        while vfs > 12 and text_width(row["value"], vfs, bold=True) > 128:
            vfs -= 1
        vlines = wrap_text(row["value"], 128, vfs, bold=True)
        nlines = max(len(llines), len(vlines))
        rh = nlines * 21 + 12
        if tone == "save":
            body.append(_rect(6, y, W - 12, rh - 2, rx=9, fill=AMBER_SOFT))
            vcolor = AMBER
        elif tone == "total":
            body.append(_rect(6, y, W - 12, rh - 2, rx=9, fill=ACCENT_SOFT))
            vcolor = ACCENT_STRONG
        else:
            vcolor = INK
        for i, line in enumerate(llines):
            body.append(_text(14, y + 18 + i * 21, line, 15, INK2 if tone == "plain" else INK, 600))
        for i, line in enumerate(vlines):
            body.append(_text(W - 14, y + 18 + i * 21, line, vfs, vcolor, 700, anchor="end"))
        if tone == "plain":
            body.append(_line(12, y + rh - 1, W - 12, y + rh - 1, LINE, 1, dash="3 5"))
        y += rh

    result = spec.get("result")
    if result:
        y += 5
        band_h = 44
        body.append(_rect(PAD, y, W - 2 * PAD, band_h, rx=11, fill=ACCENT))
        body.append(_text(22, y + 28, result["label"], 15, "#ffffff", 600))
        rfs = 19
        while rfs > 14 and text_width(result["value"], rfs, bold=True) > 176:
            rfs -= 1
        body.append(_text(W - 22, y + 29, result["value"], rfs, "#ffffff", 800, anchor="end"))
        y += band_h

    height = y + PAD + 2
    aria = f"{title} 계산 분해 카드"
    return "".join(body), aria, height


def _render_decision_flow(spec: dict) -> tuple[str, str, int]:
    """예/아니요 판정 플로우차트 — 질문 카드 → 예/아니요 분기 → 다음 질문 또는 결론 박스.

    모바일 360px에서도 글자가 겹치지 않도록 모든 분기를 세로로 쌓는다.
    """
    title = spec["title"]
    title_svg, y = _draw_title(title, PAD)
    body = list(title_svg)
    y += 10

    box_x = PAD
    box_w = W - 2 * PAD  # 340
    questions = spec["questions"]
    badge_x = box_x + 8            # 18
    badge_col_w = 50               # 배지 영역 폭
    content_x = badge_x + badge_col_w + 4  # 72
    content_right = box_x + box_w - 6      # 344
    content_w = content_right - content_x  # 272
    q_text_x = box_x + 46          # 56
    q_text_max = box_x + box_w - 12 - q_text_x  # 282

    for qi, q in enumerate(questions):
        qlines = wrap_text(q["q"], q_text_max, 16, bold=True)
        qbox_h = 12 + len(qlines) * 22 + 11
        body.append(_rect(box_x, y, box_w, qbox_h, rx=12, fill=ACCENT_SOFT, stroke=ACCENT_LINE, sw=1))
        cy0 = y + 12 + 11
        body.append(f'<circle cx="{round(box_x + 24, 1)}" cy="{round(cy0, 1)}" r="13" fill="{ACCENT}"/>')
        body.append(_text(box_x + 24, cy0 + 4.6, f"Q{qi + 1}", 12, "#ffffff", 700, anchor="middle"))
        for li, line in enumerate(qlines):
            body.append(_text(q_text_x, y + 12 + 17 + li * 22, line, 16, INK, 700))
        y += qbox_h + 6

        for key, badge_text in (("yes", "예"), ("no", "아니요")):
            br = q[key]
            if br == "next":
                body.append(_rect(badge_x, y, badge_col_w, 24, rx=12, fill=ACCENT_SOFT, stroke=ACCENT_LINE, sw=1))
                body.append(_text(badge_x + badge_col_w / 2, y + 17, badge_text, 13, ACCENT_STRONG, 700, anchor="middle"))
                nxt = "다음 질문으로" if qi < len(questions) - 1 else "아래 결론으로"
                body.append(_text(content_x, y + 17, f"↓ {nxt}", 14, MUTED, 600))
                y += 24 + 6
            else:
                if key == "yes":
                    tcolor, tfill, tline = GREEN, GREEN_SOFT, GREEN_LINE
                else:
                    tcolor, tfill, tline = AMBER, AMBER_SOFT, AMBER_LINE
                tlines = wrap_text(br["text"], content_w - 20, 14)
                b_h = 8 + 20 + max(1, len(tlines)) * 19 + 6
                body.append(_rect(badge_x, y, badge_col_w, 24, rx=12, fill=tfill, stroke=tline, sw=1))
                body.append(_text(badge_x + badge_col_w / 2, y + 17, badge_text, 13, tcolor, 700, anchor="middle"))
                body.append(_rect(content_x, y, content_w, b_h, rx=10, fill=tfill, stroke=tline, sw=1))
                body.append(_text(content_x + 10, y + 8 + 15, br["label"], 15, tcolor, 700))
                for li, line in enumerate(tlines):
                    body.append(_text(content_x + 10, y + 8 + 20 + 15 + li * 19, line, 14, INK2, 500))
                y += b_h + 6
        y += 4

    res = spec["result"]
    rlines = wrap_text(res["text"], box_w - 28, 15, bold=True)
    res_h = 12 + 20 + max(1, len(rlines)) * 21 + 10
    body.append(_rect(box_x, y, box_w, res_h, rx=12, fill=ACCENT))
    body.append(_text(box_x + 14, y + 12 + 15, res["label"], 13, "#dbeafe", 700))
    for li, line in enumerate(rlines):
        body.append(_text(box_x + 14, y + 12 + 20 + 16 + li * 21, line, 15, "#ffffff", 700))
    y += res_h + PAD
    height = int(y)
    aria = f"{title} 예/아니요 판정 흐름도"
    return "".join(body), aria, height


def _render_timeline(spec: dict) -> tuple[str, str, int]:
    """기간 타임라인 — 왼쪽 세로 레일 + 점, 오른쪽에 시기·내용·설명을 세로로 쌓는다(모바일 우선)."""
    items = spec["items"]
    highlight = spec.get("highlight")
    title = spec["title"]
    title_svg, y = _draw_title(title, PAD)
    body = list(title_svg)
    y += 12

    rail_x = 24
    content_x = 44
    content_w = W - PAD - content_x  # 306

    rows = []
    for it in items:
        when_w = text_width(it["when"], 15, bold=True)
        first_avail = content_w - when_w - 8
        lab_lines = wrap_text(it["label"], first_avail if first_avail >= 80 else content_w, 15, bold=True)
        desc_lines = wrap_text(it.get("desc", ""), content_w, 14) if it.get("desc") else []
        row_h = 4 + max(1, len(lab_lines)) * 22 + len(desc_lines) * 20 + 12
        rows.append({"when_w": when_w, "lab_lines": lab_lines, "desc_lines": desc_lines, "row_h": row_h})

    top = y
    for i, row in enumerate(rows):
        if highlight == i:
            body.append(_rect(PAD, top - 2, W - 2 * PAD, row["row_h"] - 2, rx=10, fill=ACCENT_SOFT))
        top += row["row_h"]

    dot_ys = []
    top = y
    for row in rows:
        dot_ys.append(top + 4 + 9)
        top += row["row_h"]
    body.append(_line(rail_x, dot_ys[0], rail_x, dot_ys[-1], LINE_STRONG, 2))

    top = y
    for i, (it, row) in enumerate(zip(items, rows)):
        hl = highlight == i
        body.append(f'<circle cx="{rail_x}" cy="{round(dot_ys[i], 1)}" r="{8 if hl else 6}" '
                    f'fill="{ACCENT if hl else BLUE_LIGHT}"/>')
        body.append(_text(content_x, top + 20, it["when"], 15, ACCENT_STRONG if hl else ACCENT, 700))
        lx = content_x + row["when_w"] + 8
        lab_lines = row["lab_lines"]
        if lab_lines:
            body.append(_text(lx, top + 20, lab_lines[0], 15, INK, 700))
        cy = top + 20
        for extra in lab_lines[1:]:
            cy += 22
            body.append(_text(content_x, cy, extra, 15, INK, 700))
        cy += 20
        for dline in row["desc_lines"]:
            body.append(_text(content_x, cy, dline, 14, INK2, 400))
            cy += 20
        top += row["row_h"]

    height = top + PAD - 4
    aria = f"{title} 기간 타임라인"
    return "".join(body), aria, height


_RENDERERS = {
    "bar_compare": _render_bar_compare,
    "vertical_bars": _render_vertical_bars,
    "steps_flow": _render_steps_flow,
    "breakdown": _render_breakdown,
    "decision_flow": _render_decision_flow,
    "timeline": _render_timeline,
}


def render_svg(spec: dict) -> str:
    """검증된 visual 스펙 하나를 인라인 SVG 문자열로 렌더링한다."""
    vtype = spec["type"]
    body, aria, height = _RENDERERS[vtype](spec)
    title = spec["title"] or "차계산랩 도식"
    return _svg(height, title, aria, body)


def figure_html(spec: dict, secondary: bool = False) -> str:
    """검증·렌더링을 마친 <figure class="visual-figure"> 조각. 실패하면 빈 문자열.

    secondary=True 이면 글의 두 번째(보조) 도식으로, class에 visual-figure-secondary를 덧붙여
    기존 첫 번째 도식과 구분한다(기존 primary 도식 셀렉터·테스트와 충돌하지 않게).
    """
    clean, errors = validate_visual(spec)
    if not clean:
        print(f"[visuals] 스펙 무효: {'; '.join(errors)}", file=sys.stderr)
        return ""
    svg = render_svg(clean)
    caption = clean.get("caption", "")
    cap = f"<figcaption>{html.escape(caption, quote=False)}</figcaption>" if caption else ""
    if secondary:
        return (f'<figure class="visual-figure visual-figure-secondary" data-visual="{_attr(clean["type"])}" '
                f'data-role="secondary">{svg}{cap}</figure>')
    return f'<figure class="visual-figure" data-visual="{_attr(clean["type"])}">{svg}{cap}</figure>'


# ── 본문과의 숫자 일치 검사 ─────────────────────────────────────────

_NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
# 모든 도식(기본 + 보조)
_ANY_FIGURE_RE = re.compile(r'\n?<figure class="visual-figure[^>]*>[\s\S]*?</figure>\s*')
# 기본 도식만 (class="visual-figure" 와 바로 닫는 따옴표)
_PRIMARY_FIGURE_RE = re.compile(r'\n?<figure class="visual-figure" [^>]*>[\s\S]*?</figure>\s*')
_FIGURE_RE = _ANY_FIGURE_RE


def _spec_texts(spec: dict) -> list[str]:
    """도식에 표시되는 숫자 포함 문자열 전부."""
    out: list[str] = []
    vtype = spec.get("type")
    if vtype in ("bar_compare", "vertical_bars"):
        for it in spec.get("items", []):
            out.extend([it.get("label", ""), it.get("sub", ""), it.get("display", "")])
    elif vtype == "steps_flow":
        for st in spec.get("steps", []):
            out.extend([st.get("title", ""), st.get("desc", "")])
    elif vtype == "breakdown":
        out.append(spec.get("expression", ""))
        for row in spec.get("rows", []):
            out.extend([row.get("label", ""), row.get("value", "")])
        res = spec.get("result") or {}
        out.extend([res.get("label", ""), res.get("value", "")])
    elif vtype == "decision_flow":
        out.extend([spec.get("title", ""), spec.get("caption", "")])
        for q in spec.get("questions", []):
            out.append(q.get("q", ""))
            for key in ("yes", "no"):
                br = q.get(key)
                if isinstance(br, dict):
                    out.extend([br.get("label", ""), br.get("text", "")])
        res = spec.get("result") or {}
        out.extend([res.get("label", ""), res.get("text", "")])
    elif vtype == "timeline":
        out.extend([spec.get("title", ""), spec.get("caption", "")])
        for it in spec.get("items", []):
            out.extend([it.get("when", ""), it.get("label", ""), it.get("desc", "")])
    return [s for s in out if s]


def _number_tokens(text: str) -> list[str]:
    toks = []
    for m in _NUM_RE.findall(text):
        t = m.replace(",", "").rstrip(".")
        if t and t not in toks:
            toks.append(t)
    return toks


def check_numbers(spec: dict, plain_body: str) -> list[str]:
    """도식에 쓰인 숫자가 본문(태그 제거 텍스트)에 실제로 있는지 확인하고, 없는 토큰 목록을 돌려준다."""
    body_norm = re.sub(r"[\s,]+", "", plain_body or "")
    missing: list[str] = []
    for s in _spec_texts(spec):
        for tok in _number_tokens(s):
            if tok in body_norm:
                continue
            if tok not in missing:
                missing.append(tok)
    return missing


def strip_figures(body_html: str) -> str:
    """기본·보조 도식을 모두 제거한다(텍스트 추출·숫자 대조용)."""
    return _ANY_FIGURE_RE.sub("", body_html or "")


def remove_figures(body_html: str) -> str:
    """기본 도식만 제거한다(보조 도식은 그대로 둔다 — apply_visuals 재삽입용)."""
    return _PRIMARY_FIGURE_RE.sub("", body_html or "").strip()


def insert_figure_after_lead(body_html: str, figure: str) -> str:
    """자동 발행용: 리드 문단(첫 </p>) 바로 뒤에 도식을 넣는다. 없으면 맨 앞에 넣는다."""
    body = strip_figures(body_html).strip()
    idx = body.find("</p>")
    if idx != -1:
        cut = idx + len("</p>")
        return body[:cut] + "\n" + figure + "\n" + body[cut:]
    return figure + "\n" + body


def insert_figure_before(body_html: str, marker: str, figure: str) -> str:
    """기존 글용: marker 문자열 바로 앞에 도식을 넣는다(기존 figure는 제거 후 재삽입)."""
    body = remove_figures(body_html)
    idx = body.find(marker)
    if idx == -1:
        raise ValueError(f"삽입 위치(marker)를 찾지 못했습니다: {marker[:60]!r}")
    prefix = body[:idx]
    sep = "" if (not prefix or prefix.endswith("\n")) else "\n"
    return prefix + sep + figure + "\n\n" + body[idx:]


# ── 표·목록에서 도식 자동 추출 (LLM visual이 없거나 무효일 때의 폴백) ──


class _BodyScan(HTMLParser):
    """본문 HTML에서 표(행·셀), 순서 목록(ol>li), 직전 h2 제목을 뽑는다."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.heading = ""
        self._in_h2 = False
        self._h2_buf: list[str] = []
        self.tables: list[dict] = []
        self.ols: list[dict] = []
        self._table: dict | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._ol: list[str] | None = None
        self._li: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag == "h2":
            self._in_h2 = True
            self._h2_buf = []
        elif tag == "table":
            self._table = {"heading": self.heading, "rows": []}
        elif tag == "tr" and self._table is not None:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag == "ol":
            self._ol = []
        elif tag == "li" and self._ol is not None:
            self._li = []

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "h2" and self._in_h2:
            self._in_h2 = False
            text = " ".join("".join(self._h2_buf).split())
            if text:
                self.heading = text
        elif tag in ("td", "th") and self._cell is not None:
            if self._row is not None:
                self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None and self._table is not None:
            if any(c.strip() for c in self._row):
                self._table["rows"].append(self._row)
            self._row = None
        elif tag == "table" and self._table is not None:
            if self._table["rows"]:
                self.tables.append(self._table)
            self._table = None
        elif tag == "li" and self._li is not None:
            if self._ol is not None:
                txt = " ".join("".join(self._li).split())
                if txt:
                    self._ol.append(txt)
            self._li = None
        elif tag == "ol" and self._ol is not None:
            if self._ol:
                self.ols.append({"heading": self.heading, "items": self._ol})
            self._ol = None

    def handle_data(self, data):
        if self._in_h2:
            self._h2_buf.append(data)
        if self._cell is not None:
            self._cell.append(data)
        if self._li is not None:
            self._li.append(data)


_CELL_NUM_RE = re.compile(r"^(?:약\s*)?(\d[\d,]*(?:\.\d+)?)\s*(원|%|만원|천원)?$")


def _parse_cell_number(cell: str):
    """'103,792원' → (103792.0, '원'), '약 4.58%' → None(자동 추출은 깔끔한 셀만)."""
    s = cell.strip()
    m = _CELL_NUM_RE.match(s)
    if not m:
        return None
    try:
        num = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    unit = m.group(2) or ""
    if unit == "만원":
        num *= 10000
    elif unit == "천원":
        num *= 1000
    return num, (m.group(2) or "")


def auto_visual_from_body(body_html: str) -> dict | None:
    """본문의 첫 표(숫자 열) 또는 순서 목록에서 안전한 도식 스펙을 결정론적으로 만든다."""
    clean_body = strip_figures(body_html)
    scanner = _BodyScan()
    try:
        scanner.feed(clean_body)
        scanner.close()
    except Exception:
        return None

    for table in scanner.tables:
        rows = table["rows"]
        if len(rows) < 4:  # 헤더 1 + 데이터 3 이상
            continue
        header = rows[0]
        data = rows[1:]
        ncols = min(len(r) for r in data)
        if ncols < 2 or len(header) < 2:
            continue
        if len(data) > 6:
            data = data[:6]
        labels_ok = True
        for r in data:
            lab = r[0].strip()
            if not lab or len(lab) > 14:
                labels_ok = False
                break
        if not labels_ok:
            continue
        for j in range(1, min(ncols, len(header))):
            parsed = [_parse_cell_number(r[j]) for r in data]
            if any(p is None for p in parsed):
                continue
            if max(p[0] for p in parsed) <= 0:
                continue
            units = {p[1] for p in parsed}
            if len(units) != 1:
                continue
            displays = [r[j].strip() for r in data]
            if any(len(d) > 14 for d in displays):
                continue
            head = table["heading"] or header[0].strip()
            col_head = header[j].strip()
            title = f"{head} — {col_head}" if col_head and col_head not in head else head
            spec = {
                "type": "bar_compare",
                "title": title[:60],
                "caption": "본문의 수치를 막대 길이로 비교한 도식입니다. 자세한 기준과 금액은 본문과 표에서 확인하세요.",
                "items": [
                    {"label": r[0].strip(), "value": parsed[i][0], "display": displays[i]}
                    for i, r in enumerate(data)
                ],
            }
            clean, _errs = validate_visual(spec)
            if clean:
                return clean

    for ol in scanner.ols:
        items = ol["items"]
        if not (3 <= len(items) <= 6):
            continue
        if any(len(t) < 8 or len(t) > 120 for t in items):
            continue
        spec = {
            "type": "steps_flow",
            "title": (ol["heading"] or "진행 순서")[:60],
            "caption": "본문의 순서를 단계 카드로 정리한 도식입니다.",
            "steps": [{"desc": t} for t in items],
        }
        clean, _errs = validate_visual(spec)
        if clean:
            return clean

    return None


# ── CLI (수동 확인용) ────────────────────────────────────────────────


def _main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("사용법: python scripts/visuals.py <visual.json>   # 스펙 하나를 SVG로 렌더링", file=sys.stderr)
        return 2
    with open(argv[1], "r", encoding="utf-8") as f:
        spec = json.load(f)
    out = figure_html(spec)
    if not out:
        return 1
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))
