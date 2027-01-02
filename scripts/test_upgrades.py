#!/usr/bin/env python3
"""차계산랩 업그레이드 컴포넌트 — 오프라인 단위·모의(mock) 테스트.

실제 Claude API 호출·네트워크 없이 다음을 검증한다.
  - 핵심 결론 카드(tldr) / OX 카드(myths) / 인라인 미니 계산기(마운트) / 보조 도식의
    스펙 검증·XSS 이스케이프·본문 숫자 대조·폴백·멱등성
  - generate_post 파이프라인 연동 (call_claude 를 모의 객체로 바꿔 발행 경로 전체 실행, 추가 API 호출 0회 확인)
  - 기존 글 10편의 구성 요소·OG 메타 태그·OG PNG(1200×630)
  - assets/calculators.js 계산식 (quickjs 가 있으면 실제 실행해 대조, 없으면 skip)

실행: python scripts/test_upgrades.py -v
"""
from __future__ import annotations

import html as html_mod
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import site_lib as lib  # noqa: E402
import visuals  # noqa: E402
import upgrades  # noqa: E402
import generate_post as gp  # noqa: E402
import apply_visuals as av  # noqa: E402
import apply_upgrades as au  # noqa: E402
import og  # noqa: E402

try:  # quickjs 는 워크스페이스 캐시에 있을 수 있다
    import quickjs  # type: ignore
except Exception:  # pragma: no cover
    quickjs = None
    _qjs_path = "/workspace/.cache/pyjs"
    if Path(_qjs_path).is_dir():
        sys.path.insert(0, _qjs_path)
        try:
            import quickjs  # type: ignore
        except Exception:
            quickjs = None

ARTICLE_RE = re.compile(r'<article class="card article-body">\n(.*?)\n    </article>', re.DOTALL)

# ── 모의 글 본문 (공백 제외 1,400자 이상, h2 3개, 표 1개) ─────────────

MOCK_BODY = (
    "<p>2027년 자동차세 연납 공제율은 1월 약 4.58%, 3월 약 3.77%, 6월 약 2.5%, 9월 약 1.25%입니다. "
    "1월 연납은 1월 16일부터 2월 1일까지이며, 연세액 290,836원인 1,598cc 차량은 13,300원을 공제받아 277,536원을 냅니다.</p>"
    "<h2>1월 연납 공제율</h2>"
    "<p>" + ("자동차세 연납은 남은 기간의 세액에 연 5%를 적용하고 10원 미만을 절사합니다. " * 45) + "</p>"
    "<table><thead><tr><th>시기</th><th>공제율</th></tr></thead><tbody>"
    "<tr><td>1월</td><td>약 4.58%</td></tr><tr><td>3월</td><td>약 3.77%</td></tr><tr><td>6월</td><td>약 2.5%</td></tr>"
    "</tbody></table>"
    "<h2>신청 방법</h2>"
    "<p>위택스에서 신청하고 기간 안에 납부합니다. 1,598cc 차량 기준 1월 공제액은 13,300원입니다. "
    "기간 안에 납부하지 않으면 공제 없이 정기분으로 과세됩니다.</p>"
    "<h2>정리</h2><p>최종 고지액은 위택스에서 확인하세요.</p>"
)

MOCK_TLDR = {
    "points": ["1월 연납 공제율은 약 4.58%입니다.", "1,598cc 차량은 13,300원을 공제받아 277,536원을 냅니다."],
    "stats": [{"label": "1월 공제율", "value": "약 4.58%"}, {"label": "1,598cc 공제", "value": "13,300원"}],
}
MOCK_MYTHS = [
    {"myth": "자동이체만 걸어 두면 연납 공제가 자동으로 된다.",
     "fact": "자동이체로는 연납 공제가 되지 않으니 위택스에서 직접 신청해야 합니다."}
]
MOCK_VISUAL = {
    "type": "bar_compare",
    "title": "연납 시기별 공제율",
    "caption": "1월이 가장 높고 6월로 갈수록 낮아집니다.",
    "items": [
        {"label": "1월", "value": 4.58, "display": "약 4.58%"},
        {"label": "3월", "value": 3.77, "display": "약 3.77%"},
        {"label": "6월", "value": 2.5, "display": "약 2.5%"},
    ],
}
MOCK_TIMELINE = {
    "type": "timeline",
    "title": "연납 시기별 공제율",
    "caption": "1월이 가장 높고 6월로 갈수록 낮아집니다.",
    "items": [
        {"when": "1월", "label": "1월 연납", "desc": "약 4.58% 공제"},
        {"when": "3월", "label": "3월 연납", "desc": "약 3.77% 공제"},
        {"when": "6월", "label": "6월 연납", "desc": "약 2.5% 공제"},
    ],
}


def _mock_resp(text: str) -> dict:
    return {
        "content": [{"type": "text", "text": text}],
        "usage": {"input_tokens": 100, "output_tokens": 200},
        "stop_reason": "end_turn",
        "model": "mock-model",
    }


def _candidate(**extra):
    cand = {
        "title": "2027 자동차세 연납 공제율과 신청 기간 정리",
        "summary": "2027년 자동차세 연납 공제율과 신청 기간, 1,598cc 기준 공제액을 정리한 참고용 가이드입니다. 실제 고지액은 위택스에서 확인하세요.",
        "category": "자동차세",
        "tags": ["자동차세 연납", "공제율"],
        "body_html": MOCK_BODY,
        "faq": [{"q": "질문1", "a": "답1"}, {"q": "질문2", "a": "답2"}],
    }
    cand.update(extra)
    return cand


# ── 1. 핵심 결론 카드(tldr) ─────────────────────────────────────────


class TldrTests(unittest.TestCase):
    def test_valid_tldr(self):
        clean, errs = upgrades.validate_tldr(MOCK_TLDR)
        self.assertEqual(errs, [])
        self.assertEqual(len(clean["points"]), 2)
        self.assertEqual(len(clean["stats"]), 2)

    def test_point_and_stat_limits(self):
        bad = {"points": ["하나만"], "stats": MOCK_TLDR["stats"]}
        clean, errs = upgrades.validate_tldr(bad)
        self.assertIsNone(clean)
        self.assertTrue(any("2~3" in e for e in errs))

        bad = {"points": ["가", "나", "다", "라"], "stats": MOCK_TLDR["stats"]}
        self.assertIsNone(upgrades.validate_tldr(bad)[0])

        bad = {"points": MOCK_TLDR["points"], "stats": [{"label": "하나", "value": "1"}]}
        self.assertIsNone(upgrades.validate_tldr(bad)[0])

    def test_angle_brackets_rejected(self):
        bad = {"points": ["<script>alert(1)</script>", "정상 문장"], "stats": MOCK_TLDR["stats"]}
        clean, errs = upgrades.validate_tldr(bad)
        self.assertIsNone(clean)
        self.assertTrue(errs)

    def test_render_structure_and_escaping(self):
        out = upgrades.render_tldr_html(MOCK_TLDR)
        self.assertTrue(out.startswith("<!-- UPGRADE:TLDR:START -->"))
        self.assertIn('<aside class="tldr-card"', out)
        self.assertIn('<span class="tldr-badge">3초 요약</span>', out)
        self.assertEqual(out.count('<li>'), 2)
        self.assertEqual(out.count('class="tldr-stat"'), 2)
        self.assertIn("약 4.58%", out)

        # 검증을 거치지 않고 직접 넣은 값도 전부 이스케이프돼야 한다
        raw = {"points": ['A & B "q" <img src=x onerror=alert(1)>'], "stats": [{"label": "<b>x</b>", "value": "1 < 2"}]}
        out2 = upgrades.render_tldr_html(raw)
        self.assertNotIn("<img", out2)
        self.assertNotIn("<b>", out2)
        self.assertIn("&lt;img", out2)
        self.assertIn("&amp;", out2)

    def test_badge_from_first_stat(self):
        self.assertEqual(upgrades.tldr_badge(MOCK_TLDR), {"label": "1월 공제율", "value": "약 4.58%"})
        self.assertIsNone(upgrades.tldr_badge(None))


# ── 2. OX 착각 vs 사실 카드 ─────────────────────────────────────────


class OxCardTests(unittest.TestCase):
    def test_valid_myths(self):
        clean, errs = upgrades.validate_myths(MOCK_MYTHS)
        self.assertEqual(errs, [])
        self.assertEqual(len(clean), 1)

    def test_count_limits(self):
        self.assertIsNone(upgrades.validate_myths([])[0])
        three = MOCK_MYTHS * 3
        self.assertIsNone(upgrades.validate_myths(three)[0])

    def test_angle_brackets_rejected(self):
        bad = [{"myth": "<b>착각</b>", "fact": "사실"}]
        clean, errs = upgrades.validate_myths(bad)
        self.assertIsNone(clean)
        self.assertTrue(errs)

    def test_render_contains_ox_marks_and_escapes(self):
        out = upgrades.render_ox_html(MOCK_MYTHS)
        self.assertTrue(out.startswith("<!-- UPGRADE:OX:START -->"))
        self.assertIn('class="ox-card"', out)
        self.assertIn("❌", out)
        self.assertIn("⭕", out)
        self.assertIn("흔한 착각", out)
        self.assertIn("사실", out)
        self.assertEqual(out.count('class="ox-item"'), 1)

        raw = [{"myth": "<script>alert(1)</script>", "fact": "A & B"}]
        out2 = upgrades.render_ox_html(raw)
        self.assertNotIn("<script>", out2)
        self.assertIn("&lt;script&gt;", out2)
        self.assertIn("A &amp; B", out2)


# ── 3. 인라인 미니 계산기 마운트 ────────────────────────────────────


class InlineCalcTests(unittest.TestCase):
    def test_valid_string_and_object_forms(self):
        for raw, expected in (("car-tax", "car-tax"), ("acquisition", "acquisition"),
                              ("installment", "installment"), ("loan", "installment")):
            clean, errs = upgrades.validate_calculator(raw)
            self.assertEqual(errs, [])
            self.assertEqual(clean["type"], expected)
            self.assertIn("defaults", clean)

        clean, errs = upgrades.validate_calculator({"type": "car-tax", "defaults": {"cc": 1999, "month": 3, "vehicle": "ice"}})
        self.assertEqual(errs, [])
        self.assertEqual(clean["defaults"]["cc"], 1999)
        self.assertEqual(clean["defaults"]["month"], 3)

    def test_invalid_types_and_defaults(self):
        self.assertIsNone(upgrades.validate_calculator("nope")[0])
        self.assertIsNone(upgrades.validate_calculator({"type": "x"})[0])
        self.assertIsNone(upgrades.validate_calculator(None)[0])

        # 범위를 벗어난 기본값은 기본 기본값으로 되돌린다(발행은 계속)
        clean, errs = upgrades.validate_calculator({"type": "car-tax", "defaults": {"cc": -5, "month": 2, "vehicle": "truck"}})
        self.assertEqual(errs, [])
        self.assertEqual(clean["defaults"]["cc"], upgrades.DEFAULT_CALC_DEFAULTS["car-tax"]["cc"])
        self.assertEqual(clean["defaults"]["month"], 1)
        self.assertEqual(clean["defaults"]["vehicle"], "ice")

    def test_render_mount_attributes(self):
        clean, _ = upgrades.validate_calculator({"type": "car-tax", "defaults": {"cc": 1598, "month": 1}})
        out = upgrades.render_calc_html(clean)
        self.assertTrue(out.startswith("<!-- UPGRADE:CALC:START -->"))
        self.assertIn('data-inline-calc="car-tax"', out)
        self.assertIn("data-inline-calc-body", out)
        self.assertIn("<noscript>", out)
        m = re.search(r'data-defaults="([^"]+)"', out)
        self.assertIsNotNone(m)
        parsed = json.loads(html_mod.unescape(m.group(1)))
        self.assertEqual(parsed["cc"], 1598)
        self.assertEqual(parsed["month"], 1)
        # 계산 공식은 JS에만 있다(HTML에 계산 로직·인라인 스크립트 없음)
        self.assertNotIn("<script", out)

    def test_auto_calculator_mapping(self):
        self.assertEqual(upgrades.auto_calculator({"calculator": "car-tax"}, "자동차세 연납 안내", "자동차세")["type"], "car-tax")
        self.assertEqual(upgrades.auto_calculator({"calculator": "car-tax"}, "경차 취득세 감면 총정리", "자동차세")["type"], "acquisition")
        self.assertEqual(upgrades.auto_calculator({"calculator": "loan"}, "신차 할부 계산", "할부·금융")["type"], "installment")
        self.assertEqual(upgrades.auto_calculator({"calculator": "acquisition"}, "수입차 취득세", "취득세")["type"], "acquisition")
        # 알 수 없는 값이면 car-tax
        self.assertEqual(upgrades.auto_calculator({"calculator": "??"}, "자동차세 기초", "자동차세")["type"], "car-tax")


# ── 4. 숫자 대조·주입·멱등성 ──────────────────────────────────────────


class NumberAndComposeTests(unittest.TestCase):
    def test_check_text_numbers(self):
        self.assertEqual(upgrades.check_text_numbers(["약 4.58% 공제", "1,598cc 13,300원"], "공제율 약 4.58%, 1,598cc 차량 13,300원"), [])
        self.assertEqual(upgrades.check_text_numbers(["약 9.99%"], "공제율 약 4.58%"), ["9.99"])

    def test_insert_and_strip_roundtrip(self):
        body = MOCK_BODY
        block = "<!-- UPGRADE:OX:START -->\nX\n<!-- UPGRADE:OX:END -->"
        with_ox = upgrades.insert_block_before(body, "<h2>신청 방법</h2>", block)
        self.assertIsNotNone(with_ox)
        base = upgrades.strip_injected(with_ox)
        self.assertNotIn("UPGRADE:OX", base)
        # 텍스트 내용은 원문과 같고(공백만 정규화), 다시 넣어도 같은 결과(멱등)
        self.assertEqual(re.sub(r"\s+", "", base), re.sub(r"\s+", "", body))
        self.assertEqual(upgrades.strip_injected(base), base)
        again = upgrades.insert_block_before(base, "<h2>신청 방법</h2>", block)
        self.assertEqual(with_ox, again)
        self.assertEqual(upgrades.strip_injected(again), base)

    def test_insert_before_missing_marker_returns_none(self):
        self.assertIsNone(upgrades.insert_block_before(MOCK_BODY, "<h2>없는 제목</h2>", "X"))

    def test_compose_upgrades_full(self):
        topic = {"slug": "mock-slug", "category": "자동차세", "calculator": "car-tax", "keywords": ["자동차세 연납"]}
        cand = {
            "title": "2027 자동차세 연납 공제율 정리", "category": "자동차세",
            "tldr_spec": upgrades.validate_tldr(MOCK_TLDR)[0],
            "myths_spec": upgrades.validate_myths(MOCK_MYTHS)[0],
            "calculator_spec": upgrades.validate_calculator("car-tax")[0],
            "secondary_visual_spec": visuals.validate_visual(MOCK_TIMELINE)[0],
        }
        out, used = upgrades.compose_upgrades(MOCK_BODY, cand, topic)
        self.assertIn("tldr", used)
        self.assertIn("ox", used)
        self.assertIn("calc:car-tax(llm)", used)
        self.assertIn("timeline(secondary)", used)
        self.assertEqual(out.count("<!-- UPGRADE:TLDR:START -->"), 1)
        self.assertEqual(out.count("<!-- UPGRADE:OX:START -->"), 1)
        self.assertEqual(out.count("<!-- UPGRADE:CALC:START -->"), 1)
        self.assertEqual(out.count("visual-figure-secondary"), 1)
        self.assertTrue(out.startswith("<!-- UPGRADE:TLDR:START -->"))
        # 멱등: strip_injected 로 걷어낸 본문의 텍스트는 원문과 같고(공백만 정규화), 다시 걷어내도 같다
        stripped = upgrades.strip_injected(out)
        self.assertEqual(re.sub(r"\s+", "", stripped), re.sub(r"\s+", "", MOCK_BODY))
        self.assertEqual(upgrades.strip_injected(stripped), stripped)
        # 다시 넣어도 같은 결과
        out2, _ = upgrades.compose_upgrades(out, cand, topic)
        self.assertEqual(out, out2)

    def test_compose_upgrades_number_mismatch_skips_only_that_part(self):
        topic = {"slug": "mock-slug", "category": "자동차세", "calculator": "car-tax"}
        bad_tldr = dict(MOCK_TLDR, stats=[{"label": "1월 공제율", "value": "약 9.99%"}])
        cand = {
            "title": "자동차세 연납", "category": "자동차세",
            "tldr_spec": upgrades.validate_tldr(bad_tldr)[0],
            "myths_spec": upgrades.validate_myths(MOCK_MYTHS)[0],
            "calculator_spec": None,
            "secondary_visual_spec": visuals.validate_visual(MOCK_TIMELINE)[0],
        }
        out, used = upgrades.compose_upgrades(MOCK_BODY, cand, topic)
        self.assertNotIn("tldr", used)
        self.assertNotIn("tldr-card", out)
        self.assertNotIn("9.99", out)
        self.assertIn("ox", used)
        self.assertIn("calc:car-tax(auto)", used)

    def test_compose_upgrades_all_missing_still_inserts_auto_calculator(self):
        topic = {"slug": "mock-slug", "category": "자동차세", "calculator": "car-tax"}
        out, used = upgrades.compose_upgrades(MOCK_BODY, {"title": "자동차세 안내", "category": "자동차세"}, topic)
        self.assertEqual(used, ["calc:car-tax(auto)"])
        self.assertIn('data-inline-calc="car-tax"', out)
        self.assertNotIn("tldr-card", out)
        self.assertNotIn("ox-card", out)

    def test_compose_upgrades_without_h2_does_not_crash(self):
        body = "<p>제목도 소제목도 없는 짧은 글입니다.</p>"
        out, used = upgrades.compose_upgrades(body, {"title": "x", "category": "자동차세"}, {"calculator": "car-tax"})
        self.assertEqual(out, body)
        self.assertEqual(used, [])


# ── 5. generate_post 연동 (오프라인 모의 실행) ─────────────────────────


class GeneratePostUpgradeTests(unittest.TestCase):
    def test_validate_candidate_attaches_new_fields_and_excludes_from_char_count(self):
        topic = {"slug": "new-topic-slug", "category": "자동차세", "calculator": "car-tax"}
        cand = _candidate(tldr=MOCK_TLDR, myths=MOCK_MYTHS, calculator="car-tax", secondary_visual=MOCK_TIMELINE)
        cleaned, issues = gp.validate_candidate(cand, topic, [])
        self.assertEqual([i for i in issues if "짧" in i or "h2" in i], [])
        self.assertEqual(cleaned["char_count"], lib.text_length(cleaned["body_html"]))
        self.assertIsNotNone(cleaned["tldr_spec"])
        self.assertIsNotNone(cleaned["myths_spec"])
        self.assertEqual(cleaned["calculator_spec"]["type"], "car-tax")
        self.assertEqual(cleaned["secondary_visual_spec"]["type"], "timeline")

        # 카드·도식·계산기가 본문 글자 수에는 섞이지 않는다
        final, used = gp.compose_upgraded_post(cleaned["body_html"], cleaned, topic)
        self.assertGreater(lib.text_length(final), cleaned["char_count"])
        self.assertIn("tldr", used)
        self.assertIn('<figure class="visual-figure" data-visual="bar_compare">', final)
        self.assertEqual(final.count("<figure"), 2)  # 기본 도식 + 보조 타임라인

    def test_validate_candidate_invalid_optional_fields_do_not_add_structural_issues(self):
        topic = {"slug": "new-topic-slug", "category": "자동차세", "calculator": "car-tax"}
        cand = _candidate(
            tldr={"points": ["하나"], "stats": []},
            myths="not-a-list",
            calculator="nope",
            secondary_visual=MOCK_VISUAL,   # bar_compare 는 보조 도식 유형이 아니다
        )
        cleaned, issues = gp.validate_candidate(cand, topic, [])
        self.assertFalse(any(k in i for i in issues for k in ("tldr", "myths", "calculator", "secondary")))
        self.assertIsNone(cleaned["tldr_spec"])
        self.assertIsNone(cleaned["myths_spec"])
        self.assertIsNone(cleaned["calculator_spec"])
        self.assertIsNone(cleaned["secondary_visual_spec"])
        self.assertTrue(cleaned["secondary_visual_issues"])
        # 이대로도 발행은 된다(자동 계산기 + 자동 도식)
        final, used = gp.compose_upgraded_post(cleaned["body_html"], cleaned, topic)
        self.assertIn("calc:car-tax(auto)", used)
        self.assertEqual(final.count("<figure"), 1)
        self.assertIn('data-visual="bar_compare"', final)  # 표에서 자동 도식 폴백

    def test_write_prompt_contains_optional_field_schema(self):
        prompt = gp.build_write_prompt({"title": "t", "category": "자동차세", "keywords": ["k"], "brief": "b", "calculator": "car-tax"},
                                       "facts", [])
        for token in ('"tldr"', '"myths"', '"calculator"', '"secondary_visual"', "decision_flow", "timeline"):
            self.assertIn(token, prompt)
        # 원시 SVG/스크립트를 쓰지 말라는 지침 유지
        self.assertIn("SVG·HTML 코드를 직접 쓰지 말고", prompt)


@contextmanager
def _temp_repo():
    """데이터·글 폴더를 임시 디렉터리로 복사하고 site_lib 경로를 잠시 바꾼다."""
    tmp = Path(tempfile.mkdtemp(prefix="chaegyesan-test-"))
    shutil.copytree(lib.DATA_DIR, tmp / "data")
    (tmp / "posts").mkdir()
    (tmp / "assets" / "og").mkdir(parents=True)
    saved = (lib.ROOT, lib.DATA_DIR, lib.POSTS_DIR, lib.BLOG_DIR, og.OG_DIR, og.UPGRADE_SPEC_PATH)
    lib.ROOT = tmp
    lib.DATA_DIR = tmp / "data"
    lib.POSTS_DIR = tmp / "posts"
    lib.BLOG_DIR = tmp / "blog"
    og.OG_DIR = tmp / "assets" / "og"
    og.UPGRADE_SPEC_PATH = tmp / "data" / "post_upgrades.json"
    try:
        yield tmp
    finally:
        (lib.ROOT, lib.DATA_DIR, lib.POSTS_DIR, lib.BLOG_DIR, og.OG_DIR, og.UPGRADE_SPEC_PATH) = saved
        shutil.rmtree(tmp, ignore_errors=True)


class MockedPublishTests(unittest.TestCase):
    """call_claude 를 모의 응답으로 바꿔 generate_post.main 전체 경로를 실행한다(실제 API 0회)."""

    def _pending_topic_slug(self) -> str:
        data = lib.load_topics()
        posts = lib.load_posts()
        topic = gp.pick_topic(data, posts)
        self.assertIsNotNone(topic)
        return topic["slug"]

    def test_full_pipeline_publishes_with_all_components(self):
        with _temp_repo() as tmp:
            slug = self._pending_topic_slug()
            payload = _candidate(
                visual=MOCK_VISUAL, tldr=MOCK_TLDR, myths=MOCK_MYTHS, calculator="car-tax", secondary_visual=MOCK_TIMELINE
            )
            payload["title"] = "2027 자동차세 연납 공제율 한눈에 정리"
            calls = []

            def fake_call(api_key, model, system, user, max_tokens, effort=None, thinking="disabled", retries=2):
                calls.append({"system": system, "user": user, "max_tokens": max_tokens, "thinking": thinking})
                if "발행 검토자(QA)" in system:
                    return _mock_resp(json.dumps({"pass": True, "score": 88, "issues": []}))
                return _mock_resp(json.dumps(payload, ensure_ascii=False))

            with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}), \
                    mock.patch.object(gp, "call_claude", side_effect=fake_call):
                rc = gp.main(["--topic", slug])
            self.assertEqual(rc, 0)
            # 추가 유료 호출 없음: 글 작성 1회 + QA 1회 = 정확히 2회
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[0]["thinking"], "disabled")
            self.assertIn("14. tldr", calls[0]["user"])
            self.assertIn("자동 삽입 예정 핵심 결론 카드", calls[1]["user"])

            post_file = tmp / "posts" / f"{slug}.html"
            self.assertTrue(post_file.exists())
            page = post_file.read_text(encoding="utf-8")
            self.assertIn('class="tldr-card"', page)
            self.assertIn('class="ox-card"', page)
            self.assertIn('data-inline-calc="car-tax"', page)
            self.assertEqual(page.count('<figure class="visual-figure"'), 1)
            self.assertEqual(page.count('visual-figure-secondary'), 1)
            self.assertIn("../assets/calculators.js", page)
            self.assertIn("G-BR00P8H5XL", page)
            if og.available():
                self.assertIn("og:image", page)
                self.assertIn(f"assets/og/{slug}.png", page)
                self.assertTrue((tmp / "assets" / "og" / f"{slug}.png").exists())

            posts = lib.load_posts()
            new_post = next(p for p in posts if p["slug"] == slug)
            self.assertEqual(new_post["og_badge"], {"label": "1월 공제율", "value": "약 4.58%"})
            self.assertEqual(new_post["char_count"], lib.text_length(MOCK_BODY))
            topics = lib.load_topics()
            t = next(t for t in topics["topics"] if t["slug"] == slug)
            self.assertTrue(t.get("published"))

    def test_fallback_when_llm_omits_upgrade_fields_and_visual_invalid(self):
        with _temp_repo() as tmp:
            slug = self._pending_topic_slug()
            payload = _candidate(visual={"type": "nope"})  # tldr·myths·calculator·secondary_visual 없음
            payload["title"] = "2027 자동차세 연납 공제율과 신청 시기 요약"
            payload.pop("tldr", None)

            def fake_call(api_key, model, system, user, max_tokens, effort=None, thinking="disabled", retries=2):
                if "발행 검토자(QA)" in system:
                    return _mock_resp(json.dumps({"pass": True, "score": 85, "issues": []}))
                return _mock_resp(json.dumps(payload, ensure_ascii=False))

            with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}), \
                    mock.patch.object(gp, "call_claude", side_effect=fake_call):
                rc = gp.main(["--topic", slug])
            self.assertEqual(rc, 0)
            page = (tmp / "posts" / f"{slug}.html").read_text(encoding="utf-8")
            self.assertIn('data-inline-calc="car-tax"', page)       # 자동 매핑
            self.assertIn('data-visual="bar_compare"', page)        # 표에서 자동 도식 폴백
            self.assertNotIn('class="tldr-card"', page)
            self.assertNotIn('class="ox-card"', page)
            self.assertEqual(page.count('<figure class="visual-figure"'), 1)


# ── 6. 기존 글 10편 + 자료 보호 확인 ──────────────────────────────────


class ExistingPostsUpgradeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.specs = json.loads((lib.DATA_DIR / "post_upgrades.json").read_text(encoding="utf-8"))["posts"]
        cls.posts = sorted(lib.POSTS_DIR.glob("*.html"))

    def test_ten_posts_covered(self):
        self.assertEqual(len(self.specs), 10)
        self.assertGreaterEqual(len(self.posts), 10)
        post_stems = {p.stem for p in self.posts}
        for slug in self.specs:
            self.assertIn(slug, post_stems, slug)
        for p in self.posts:
            t = p.read_text(encoding="utf-8")
            self.assertEqual(t.count("<!-- UPGRADE:TLDR:START -->"), 1, p.name)
            self.assertEqual(t.count("<!-- UPGRADE:OX:START -->"), 1, p.name)
            self.assertEqual(t.count("<!-- UPGRADE:CALC:START -->"), 1, p.name)

    def test_each_post_has_exactly_one_tldr_ox_calc(self):
        for slug in self.specs:
            t = (lib.POSTS_DIR / f"{slug}.html").read_text(encoding="utf-8")
            self.assertEqual(t.count("<!-- UPGRADE:TLDR:START -->"), 1, slug)
            self.assertEqual(t.count("<!-- UPGRADE:OX:START -->"), 1, slug)
            self.assertEqual(t.count("<!-- UPGRADE:CALC:START -->"), 1, slug)
            self.assertEqual(t.count('class="tldr-card"'), 1, slug)
            self.assertEqual(t.count('class="ox-card"'), 1, slug)
            self.assertEqual(t.count('class="inline-calc"'), 1, slug)
            body = ARTICLE_RE.search(t).group(1)
            # 본문 맨 처음이 핵심 결론 카드
            self.assertTrue(body.startswith("<!-- UPGRADE:TLDR:START -->"), slug)
            self.assertEqual(len(re.findall(r'<li>', body.split("</aside>")[0])), len(self.specs[slug]["tldr"]["points"]), slug)

    def test_tldr_and_myths_specs_valid_and_numbers_in_base_body(self):
        for slug, entry in self.specs.items():
            t = (lib.POSTS_DIR / f"{slug}.html").read_text(encoding="utf-8")
            body = ARTICLE_RE.search(t).group(1)
            base = upgrades.strip_injected(body)
            plain = lib.strip_tags(visuals.strip_figures(base))
            tldr, errs = upgrades.validate_tldr(entry["tldr"])
            self.assertEqual(errs, [], slug)
            self.assertEqual(upgrades.check_text_numbers(upgrades.tldr_texts(tldr), plain), [], slug)
            myths, errs = upgrades.validate_myths(entry["myths"])
            self.assertEqual(errs, [], slug)
            self.assertEqual(upgrades.check_text_numbers(upgrades.myths_texts(myths), plain), [], slug)
            calc, errs = upgrades.validate_calculator(entry["calculator"])
            self.assertEqual(errs, [], slug)
            self.assertIn('data-inline-calc="%s"' % calc["type"], body, slug)
            # 기본값 JSON 이 그대로 들어 있다
            m = re.search(r'data-defaults="([^"]+)"', body)
            self.assertIsNotNone(m, slug)
            self.assertEqual(json.loads(html_mod.unescape(m.group(1))), calc["defaults"], slug)

    def test_apply_upgrades_is_idempotent(self):
        self.assertEqual(au.main(["--check"]), 0)
        for slug in self.specs:
            t = (lib.POSTS_DIR / f"{slug}.html").read_text(encoding="utf-8")
            body = ARTICLE_RE.search(t).group(1)
            rebuilt, errs = au.build_body(slug, self.specs[slug], body)
            self.assertEqual(errs, [], slug)
            self.assertEqual(rebuilt, body, slug)

    def test_sync_head_adds_og_meta_when_missing(self):
        # CI(Pillow 없음)에서 OG 메타 없이 발행된 글도, PNG 가 생긴 뒤 sync_head 로 메타를 채울 수 있어야 한다
        post = next(p for p in lib.load_posts() if p["slug"] == "2027-car-tax-annual-prepay-guide")
        t = (lib.POSTS_DIR / f"{post['slug']}.html").read_text(encoding="utf-8")
        stripped = re.sub(r'  <meta property="og:image"[\s\S]*?<meta name="twitter:image"[^>]*>\n?', '', t, count=1)
        stripped = stripped.replace('  <script defer src="../assets/calculators.js"></script>\n', '')
        self.assertNotIn('property="og:image"', stripped)
        synced = au.sync_head(stripped, post)
        self.assertIn(
            f'<meta property="og:image" content="https://ishu4776-spec.github.io/ssang-cip/assets/og/{post["slug"]}.png">', synced)
        self.assertIn('<meta name="twitter:card" content="summary_large_image">', synced)
        self.assertIn('<script defer src="../assets/calculators.js"></script>', synced)
        self.assertEqual(au.sync_head(synced, post), synced)
        self.assertEqual(synced, t)

    def test_primary_visual_markers_still_intact(self):
        # apply_visuals --check 는 모든 글이 최신(0)이어야 한다
        self.assertEqual(av.main(["--check"]), 0)

    def test_og_meta_and_calculator_script_in_all_posts(self):
        for p in self.posts:
            t = p.read_text(encoding="utf-8")
            slug = p.stem
            expected = f"https://ishu4776-spec.github.io/ssang-cip/assets/og/{slug}.png"
            self.assertIn(f'<meta property="og:image" content="{expected}">', t, slug)
            self.assertIn('<meta property="og:image:width" content="1200">', t, slug)
            self.assertIn('<meta property="og:image:height" content="630">', t, slug)
            self.assertIn('<meta name="twitter:card" content="summary_large_image">', t, slug)
            self.assertIn(f'<meta name="twitter:image" content="{expected}">', t, slug)
            self.assertIn('<script defer src="../assets/calculators.js"></script>', t, slug)
            # 보호 요소 유지
            self.assertIn("G-BR00P8H5XL", t, slug)
            self.assertIn("BKaLWEVl-5b0jQbl1-wlN1XAotGUQZra6XLcIpLUlAw", t, slug)
            self.assertIn("aec8a655bffe53edbf1350fb58427ded29abf008", t, slug)
            self.assertEqual(t.count("<script>"), 1, slug)  # GA4 인라인 스크립트 1개만

    def test_protected_site_files_and_main_calculators_intact(self):
        for name in ("index.html", "about.html", "privacy.html", "contact.html", "sitemap.xml", "feed.xml", "robots.txt"):
            self.assertTrue((lib.ROOT / name).exists(), name)
        index = (lib.ROOT / "index.html").read_text(encoding="utf-8")
        for cid in ('id="ct-payable"', 'id="aq-payable"', 'id="ln-monthly"', 'data-tab="car-tax"',
                    'data-tab="acquisition"', 'data-tab="loan"', 'src="assets/calculators.js"'):
            self.assertIn(cid, index)
        self.assertIn("G-BR00P8H5XL", index)
        workflow = (lib.ROOT / ".github" / "workflows" / "auto-post.yml").read_text(encoding="utf-8")
        self.assertIn("cron: '0 0,9 * * *'", workflow)
        self.assertIn("python scripts/generate_post.py", workflow)
        self.assertIn("python scripts/build_site.py", workflow)


# ── 7. OG 이미지 ───────────────────────────────────────────────────


class OgImageTests(unittest.TestCase):
    def test_all_ten_og_pngs_exist_and_are_1200x630(self):
        posts = lib.load_posts()
        self.assertGreaterEqual(len(posts), 10)
        try:
            from PIL import Image
            has_pil = True
        except Exception:
            has_pil = False
        for post in posts:
            path = og.og_path(post["slug"])
            self.assertTrue(path.exists(), post["slug"])
            self.assertGreater(path.stat().st_size, 8_000, post["slug"])
            self.assertLess(path.stat().st_size, 200_000, post["slug"])
            if has_pil:
                with Image.open(path) as img:
                    self.assertEqual(img.size, (1200, 630), post["slug"])
                    self.assertEqual(img.format, "PNG", post["slug"])

    @unittest.skipUnless(og.available(), "Pillow 또는 한글 폰트 없음")
    def test_render_is_deterministic_and_matches_files(self):
        posts = lib.load_posts()
        for post in posts:
            png1 = og.render_png(post, og.badge_for(post))
            png2 = og.render_png(post, og.badge_for(post))
            self.assertIsNotNone(png1, post["slug"])
            self.assertEqual(png1, png2, post["slug"])
            self.assertEqual(png1, og.og_path(post["slug"]).read_bytes(), post["slug"])
            self.assertTrue(png1.startswith(b"\x89PNG\r\n\x1a\n"))

    @unittest.skipUnless(og.available(), "Pillow 또는 한글 폰트 없음")
    def test_badge_comes_from_tldr_first_stat(self):
        specs = json.loads((lib.DATA_DIR / "post_upgrades.json").read_text(encoding="utf-8"))["posts"]
        for slug, entry in specs.items():
            post = next(p for p in lib.load_posts() if p["slug"] == slug)
            st = entry["tldr"]["stats"][0]
            self.assertEqual(og.badge_for(post), {"label": st["label"], "value": st["value"]}, slug)

    @unittest.skipUnless(og.available(), "Pillow 또는 한글 폰트 없음")
    def test_fallback_badge_and_long_title(self):
        post = {"slug": "fake-slug", "title": "아주 긴 제목 " * 12, "category": "자동차세"}
        badge = og.badge_for(post)
        self.assertEqual(badge["label"], "2027년 기준")
        png = og.render_png(post, badge)
        self.assertIsNotNone(png)
        from PIL import Image
        import io
        with Image.open(io.BytesIO(png)) as img:
            self.assertEqual(img.size, (1200, 630))

    @unittest.skipUnless(og.available(), "Pillow 또는 한글 폰트 없음")
    def test_og_cli_check_ok(self):
        self.assertEqual(og.main(["--check"]), 0)

    def test_og_check_fails_for_unknown_missing(self):
        # 존재하지 않는 슬러그는 오류 코드 2
        with _temp_repo() as tmp:
            self.assertEqual(og.main(["--check", "--slug", "no-such-slug"]), 2)


# ── 8. 계산기 회귀 확인 (quickjs 로 실제 JS 실행) ─────────────────────


@unittest.skipUnless(quickjs is not None, "quickjs 없음 — JS 실행 테스트 건너뜀")
class CalculatorJsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = quickjs.Context()
        cls.src = (lib.ROOT / "assets" / "calculators.js").read_text(encoding="utf-8")
        cls.ctx.eval(cls.src)

    def _call(self, expr: str):
        return json.loads(self.ctx.eval(f"JSON.stringify({expr})"))

    def test_car_tax_examples_match_articles(self):
        ice1 = self._call('ChaegyesanCalc.calcCarTaxAnnual({vehicle:"ice",cc:1598,regYear:2026,regMonth:3,month:1})')
        self.assertEqual((ice1["annualTotal"], ice1["discount"], ice1["payable"]), (290836, 13300, 277536))
        ice3 = self._call('ChaegyesanCalc.calcCarTaxAnnual({vehicle:"ice",cc:1598,regYear:2026,regMonth:3,month:3})')
        self.assertEqual(ice3["discount"], 10950)
        ev = self._call('ChaegyesanCalc.calcCarTaxAnnual({vehicle:"ev",cc:1598,regYear:2026,regMonth:3,month:1})')
        self.assertEqual((ev["annualTotal"], ev["discount"], ev["payable"]), (130000, 5940, 124060))
        compact = self._call('ChaegyesanCalc.calcCarTaxAnnual({vehicle:"ice",cc:998,regYear:2026,regMonth:3,month:1})')
        self.assertEqual((compact["annualTotal"], compact["discount"]), (103792, 4740))

    def test_acquisition_and_loan_examples(self):
        ev = self._call('ChaegyesanCalc.calcAcquisitionTax({price:44000000,priceMode:"incl",vehicleType:"passenger",eco:"ev"})')
        self.assertEqual((ev["acqTax"], ev["reduction"], ev["payable"]), (2800000, 900000, 2300000))
        compact = self._call('ChaegyesanCalc.calcAcquisitionTax({price:22000000,priceMode:"incl",vehicleType:"compact",eco:"none"})')
        self.assertEqual((compact["acqTax"], compact["reduction"], compact["payable"]), (800000, 750000, 130000))
        loan = self._call('ChaegyesanCalc.calcAutoLoan({price:30000000,down:5000000,ratePct:5,months:60})')
        self.assertEqual(loan["monthly"], 471781)

    def test_inline_widgets_reuse_same_formulas(self):
        # 마운트 함수가 위의 계산 함수를 그대로 호출하는지(공식 복제 금지)
        src = self.src
        self.assertIn("data-inline-calc", src)
        for fn, calc in (("mountCarTax", "calcCarTaxAnnual("), ("mountAcquisition", "calcAcquisitionTax("),
                         ("mountInstallment", "calcAutoLoan(")):
            block = src[src.index("function " + fn):]
            block = block[:block.index("\n  function ", 10)]
            self.assertIn(calc, block, fn)
        self.assertIn("initInlineCalcs", src)

    def test_rate_percent_formatting_avoids_float_noise(self):
        # 0.07 * 100 === 7.000000000000001 같은 부동소수점 잔재가 화면에 찍히지 않도록 formatPct 를 거친다
        self.assertIn("formatPct(res.rate)", self.src)
        self.assertNotIn("(res.rate * 100)", self.src)
        self.assertEqual(self.ctx.eval("(0.07 * 100).toFixed(1).replace(/\\.0$/, '')"), "7")
        self.assertEqual(self.ctx.eval("(0.01 * 100).toFixed(1).replace(/\\.0$/, '')"), "1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
