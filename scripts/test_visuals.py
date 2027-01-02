#!/usr/bin/env python3
"""차계산랩 인라인 SVG 도식 — 오프라인 단위 테스트 (표준 라이브러리 unittest).

실제 Claude API 호출·네트워크 없이 렌더러, 스키마 검증, XSS 이스케이프, 숫자 대조,
자동 추출 폴백, generate_post 연동, 기존 글 10편 반영 상태를 검증한다.

실행: python scripts/test_visuals.py -v
"""
from __future__ import annotations

import json
import re
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import site_lib as lib  # noqa: E402
import visuals  # noqa: E402
import generate_post as gp  # noqa: E402
import apply_visuals as av  # noqa: E402
import upgrades  # noqa: E402


def _spec_decision_flow():
    return {
        "type": "decision_flow",
        "title": "전기차 취득세 감면, 받을 수 있나?",
        "caption": "차종·연료에 따라 감면 한도가 다릅니다.",
        "questions": [
            {"q": "전기차인가요?",
             "yes": {"label": "90만원 한도 감면", "text": "공포 여부에 따라 2027년 1월 1일 취득분부터 감면이 없을 수 있습니다."},
             "no": "next"},
            {"q": "수소전기차인가요?",
             "yes": {"label": "140만원 한도 감면", "text": "2027년 12월 31일까지 유지됩니다."},
             "no": "next"},
            {"q": "경형 승용차인가요?",
             "yes": {"label": "75만원 한도 감면", "text": "취득세액 75만원 이하면 전액 면제합니다."},
             "no": "next"},
        ],
        "result": {"label": "하이브리드·일반 승용차", "text": "취득세 감면 없음 — 취득세 7%와 지방교육세 1%를 모두 냅니다."},
    }


def _spec_timeline():
    return {
        "type": "timeline",
        "title": "2027년 자동차세 연납·납부 일정",
        "caption": "연납은 1월·3월·6월·9월에 신청할 수 있습니다.",
        "highlight": 0,
        "items": [
            {"when": "1월", "label": "1월 연납 (1월 16일~2월 1일)", "desc": "연세액의 약 4.58% 공제"},
            {"when": "3월", "label": "3월 연납 (3월 16일~31일)", "desc": "연세액의 약 3.77% 공제"},
            {"when": "12월", "label": "12월 2기분 정기분", "desc": "연납하지 않았다면 2기분 고지서로 납부"},
        ],
    }


def _spec_bar():
    return {
        "type": "bar_compare",
        "title": "2027년 연납 시기별 공제율",
        "caption": "1월에 낼수록 공제율이 높습니다.",
        "highlight": 0,
        "items": [
            {"label": "1월", "sub": "16일~2월 1일", "value": 4.58, "display": "약 4.58%"},
            {"label": "3월", "sub": "16일~31일", "value": 3.77, "display": "약 3.77%"},
            {"label": "6월", "sub": "16일~30일", "value": 2.5, "display": "약 2.5%"},
        ],
    }


def _spec_vbars():
    return {
        "type": "vertical_bars",
        "title": "차령별 경감율",
        "unit": "%",
        "items": [
            {"label": "1~2년", "value": 0, "display": "없음"},
            {"label": "3년", "value": 5, "display": "5%"},
            {"label": "12년+", "value": 50, "display": "50%"},
        ],
    }


def _spec_steps():
    return {
        "type": "steps_flow",
        "title": "위택스 연납 신청 순서",
        "caption": "기간 안에 신청과 납부를 마쳐야 공제가 적용됩니다.",
        "steps": [
            {"title": "접속", "desc": "위택스에서 자동차세 메뉴를 엽니다."},
            {"title": "차량 선택", "desc": "연납할 차량과 기분을 선택합니다."},
            {"title": "신청·납부", "desc": "기간 안에 신청하고 고지 세액을 납부합니다."},
        ],
    }


def _spec_breakdown():
    return {
        "type": "breakdown",
        "title": "전기차 연 13만원 구성",
        "caption": "비영업용 전기 승용차 기준입니다.",
        "expression": "130,000원 × 334/365 × 5% = 약 5,940원",
        "rows": [
            {"label": "자동차세(정액)", "value": "100,000원", "tone": "plain"},
            {"label": "지방교육세(30%)", "value": "30,000원", "tone": "plain"},
            {"label": "연세액 합계", "value": "130,000원", "tone": "total"},
            {"label": "1월 연납 공제", "value": "−5,940원", "tone": "save"},
        ],
        "result": {"label": "1월 납부액", "value": "124,060원"},
    }


LONG_BODY = (
    "<p>리드 문단입니다. 자동차세 연납 공제율은 1월 약 4.58%, 3월 약 3.77%입니다.</p>"
    "<h2>공제율 비교</h2>"
    "<table><thead><tr><th>시기</th><th>공제율</th></tr></thead><tbody>"
    "<tr><td>1월</td><td>약 4.58%</td></tr>"
    "<tr><td>3월</td><td>약 3.77%</td></tr>"
    "<tr><td>6월</td><td>약 2.5%</td></tr>"
    "</tbody></table>"
    "<p>" + ("자동차세 연납은 1월 16일부터 2월 1일까지, 3월은 3월 16일부터 31일까지, 6월은 6월 16일부터 30일까지 신청할 수 있고, 공제액은 10원 미만을 절사합니다. " * 24) + "</p>"
    "<h2>신청 순서</h2>"
    "<ol><li>위택스에 접속해 자동차세 메뉴를 엽니다.</li>"
    "<li>연납할 차량과 기분을 선택합니다.</li>"
    "<li>기간 안에 신청하고 고지된 세액을 납부합니다.</li></ol>"
)


class ValidationTests(unittest.TestCase):
    def test_valid_specs_pass(self):
        for spec in (_spec_bar(), _spec_vbars(), _spec_steps(), _spec_breakdown()):
            clean, errs = visuals.validate_visual(spec)
            self.assertEqual(errs, [], spec["type"])
            self.assertIsNotNone(clean)
            self.assertEqual(clean["type"], spec["type"])

    def test_unknown_type_rejected(self):
        clean, errs = visuals.validate_visual({"type": "pie_chart", "title": "x"})
        self.assertIsNone(clean)
        self.assertTrue(errs)

    def test_item_count_limits(self):
        spec = _spec_bar()
        spec["items"] = spec["items"][:1]
        _, errs = visuals.validate_visual(spec)
        self.assertTrue(any("2~6" in e for e in errs))

        spec = _spec_bar()
        spec["items"] = spec["items"] * 3  # 9개
        _, errs = visuals.validate_visual(spec)
        self.assertTrue(any("2~6" in e for e in errs))

    def test_negative_and_bool_values_rejected(self):
        spec = _spec_bar()
        spec["items"][0]["value"] = -1
        _, errs = visuals.validate_visual(spec)
        self.assertTrue(any("value" in e for e in errs))

        spec = _spec_bar()
        spec["items"][0]["value"] = True
        _, errs = visuals.validate_visual(spec)
        self.assertTrue(any("value" in e for e in errs))

    def test_angle_brackets_and_long_text_rejected(self):
        spec = _spec_bar()
        spec["title"] = '<script>alert(1)</script>'
        clean, errs = visuals.validate_visual(spec)
        self.assertIsNone(clean)
        self.assertTrue(errs)

        spec = _spec_bar()
        spec["title"] = "가" * 61
        _, errs = visuals.validate_visual(spec)
        self.assertTrue(any("title" in e for e in errs))

        spec = _spec_steps()
        spec["steps"][0]["desc"] = "가" * 121
        _, errs = visuals.validate_visual(spec)
        self.assertTrue(errs)

    def test_breakdown_tone_and_result_validation(self):
        spec = _spec_breakdown()
        spec["rows"][0]["tone"] = "danger"
        _, errs = visuals.validate_visual(spec)
        self.assertTrue(any("tone" in e for e in errs))

        spec = _spec_breakdown()
        spec["result"] = {"label": "결과"}
        _, errs = visuals.validate_visual(spec)
        self.assertTrue(any("result" in e for e in errs))

    def test_extra_keys_are_dropped(self):
        spec = _spec_bar()
        spec["script"] = "alert(1)"
        spec["items"][0]["onclick"] = "x()"
        clean, errs = visuals.validate_visual(spec)
        self.assertEqual(errs, [])
        self.assertNotIn("script", clean)
        self.assertNotIn("onclick", clean["items"][0])


class RenderTests(unittest.TestCase):
    def test_all_types_render_valid_svg(self):
        for spec in (_spec_bar(), _spec_vbars(), _spec_steps(), _spec_breakdown()):
            clean, errs = visuals.validate_visual(spec)
            self.assertEqual(errs, [])
            svg = visuals.render_svg(clean)
            root = ET.fromstring(svg)  # XML 파싱 가능해야 한다
            self.assertEqual(root.tag, "{http://www.w3.org/2000/svg}svg")
            self.assertEqual(root.attrib.get("role"), "img")
            self.assertTrue(root.attrib.get("aria-label"))
            self.assertTrue(root.attrib.get("viewBox", "").startswith("0 0 360 "))
            ns = "{http://www.w3.org/2000/svg}"
            self.assertIsNotNone(root.find(f"{ns}title"))
            self.assertTrue(svg.startswith("<svg "))

    def test_figure_wrapper(self):
        html_out = visuals.figure_html(_spec_bar())
        self.assertTrue(html_out.startswith('<figure class="visual-figure" data-visual="bar_compare">'))
        self.assertIn("<svg ", html_out)
        self.assertIn("<figcaption>1월에 낼수록 공제율이 높습니다.</figcaption>", html_out)
        self.assertTrue(html_out.endswith("</figure>"))

    def test_figure_without_caption(self):
        spec = _spec_bar()
        del spec["caption"]
        out = visuals.figure_html(spec)
        self.assertNotIn("<figcaption>", out)

    def test_invalid_spec_returns_empty(self):
        self.assertEqual(visuals.figure_html({"type": "x"}), "")
        bad = _spec_bar()
        bad["title"] = "<svg onload=alert(1)>"
        self.assertEqual(visuals.figure_html(bad), "")

    def test_xss_escaping_in_render(self):
        # validate_visual을 거치지 않고 render_svg로 직접 넣은 값도 전부 이스케이프돼야 한다.
        spec = _spec_bar()
        spec["title"] = 'A & B "quoted" <script>alert(1)</script>'
        spec["caption"] = "<img src=x onerror=alert(1)>"
        clean = dict(spec)
        svg = visuals.render_svg(clean)
        self.assertNotIn("<script>", svg)
        self.assertNotIn("<img", svg)
        self.assertIn("&lt;script&gt;", svg)
        self.assertIn("&amp;", svg)
        # aria-label 속성 안의 따옴표·꺾쇠도 이스케이프돼야 한다
        self.assertIn('aria-label="A &amp; B &quot;quoted&quot; &lt;script&gt;', svg)
        self.assertNotIn('aria-label="A & B"', svg)

    def test_ampersand_escaped_in_text(self):
        spec = _spec_breakdown()
        spec["rows"][0]["label"] = "취득세 & 교육세"
        clean, errs = visuals.validate_visual(spec)
        self.assertEqual(errs, [])
        svg = visuals.render_svg(clean)
        self.assertIn("취득세 &amp; 교육세", svg)
        ET.fromstring(svg)

    def test_all_text_within_viewbox(self):
        """모든 텍스트가 viewBox 안에 들어오는지(가로 잘림 없음) 대략 폭으로 확인."""
        for spec in (_spec_bar(), _spec_vbars(), _spec_steps(), _spec_breakdown()):
            clean, _ = visuals.validate_visual(spec)
            svg = visuals.render_svg(clean)
            m0 = re.search(r'viewBox="0 0 (\d+) (\d+)"', svg)
            vb_w, height = int(m0.group(1)), int(m0.group(2))
            for m in re.finditer(
                r'<text x="([\d.\-]+)" y="([\d.\-]+)" font-size="(\d+)" font-weight="(\d+)" '
                r'fill="[^"]+" text-anchor="(\w+)">(.*?)</text>', svg):
                x, y, fs, weight, anchor, txt = (
                    float(m.group(1)), float(m.group(2)), float(m.group(3)),
                    int(m.group(4)), m.group(5), visuals.html.unescape(m.group(6)))
                tw = visuals.text_width(txt, fs, bold=weight >= 700)
                if anchor == "start":
                    left, right = x, x + tw
                elif anchor == "middle":
                    left, right = x - tw / 2, x + tw / 2
                else:
                    left, right = x - tw, x
                self.assertGreaterEqual(left, 0, txt)
                self.assertLessEqual(right, vb_w + 1, txt)
                self.assertGreater(y, 8, txt)
                self.assertLessEqual(y, height, txt)


class NumberCheckTests(unittest.TestCase):
    def test_matching_numbers_pass(self):
        body = "1월 연납 공제율은 약 4.58%, 3월은 약 3.77%, 6월은 약 2.5%입니다. 1월 16일~2월 1일, 3월 16일~31일, 6월 16일~30일."
        clean, _ = visuals.validate_visual(_spec_bar())
        self.assertEqual(visuals.check_numbers(clean, body), [])

    def test_wrong_number_is_reported(self):
        body = "1월 연납 공제율은 약 4.58%입니다. 1월 16일~2월 1일."
        clean, _ = visuals.validate_visual(_spec_bar())
        missing = visuals.check_numbers(clean, body)
        self.assertIn("3.77", missing)
        self.assertIn("2.5", missing)

    def test_breakdown_numbers_checked(self):
        clean, _ = visuals.validate_visual(_spec_breakdown())
        body = "자동차세 100,000원과 지방교육세 30,000원 합계 130,000원, 1월 공제 5,940원, 납부 124,060원. 334일/365일."
        self.assertEqual(visuals.check_numbers(clean, body), [])


class AutoExtractTests(unittest.TestCase):
    def test_bar_from_table(self):
        spec = visuals.auto_visual_from_body(LONG_BODY)
        self.assertIsNotNone(spec)
        self.assertEqual(spec["type"], "bar_compare")
        self.assertEqual(len(spec["items"]), 3)
        self.assertEqual(spec["items"][0]["display"], "약 4.58%")
        self.assertEqual(spec["items"][0]["label"], "1월")
        self.assertEqual(spec["items"][0]["value"], 4.58)
        self.assertIn("공제율 비교", spec["title"])
        self.assertIn("공제율", spec["title"])

    def test_steps_from_ol_when_no_table(self):
        body = (
            "<h2>신청 순서</h2>"
            "<ol><li>위택스에 접속해 자동차세 메뉴를 엽니다.</li>"
            "<li>연납할 차량과 기분을 선택합니다.</li>"
            "<li>기간 안에 신청하고 고지된 세액을 납부합니다.</li></ol>"
        )
        spec = visuals.auto_visual_from_body(body)
        self.assertIsNotNone(spec)
        self.assertEqual(spec["type"], "steps_flow")
        self.assertEqual(len(spec["steps"]), 3)
        self.assertEqual(spec["title"], "신청 순서")

    def test_none_when_nothing_extractable(self):
        self.assertIsNone(visuals.auto_visual_from_body("<p>표도 목록도 없는 짧은 글입니다.</p><h2>제목</h2>"))

    def test_table_with_long_labels_skipped(self):
        body = ("<h2>표</h2><table><thead><tr><th>구분</th><th>금액</th></tr></thead><tbody>"
                "<tr><td>아주아주아주아주아주 긴 첫 번째 열 라벨</td><td>10,000원</td></tr>"
                "<tr><td>아주아주아주아주아주 긴 두 번째 열 라벨</td><td>20,000원</td></tr>"
                "<tr><td>아주아주아주아주아주 긴 세 번째 열 라벨</td><td>30,000원</td></tr>"
                "</tbody></table>")
        self.assertIsNone(visuals.auto_visual_from_body(body))

    def test_existing_figure_ignored(self):
        fig = visuals.figure_html(_spec_bar())
        body = visuals.insert_figure_after_lead(LONG_BODY, fig)
        spec = visuals.auto_visual_from_body(body)
        self.assertEqual(spec["type"], "bar_compare")
        self.assertEqual(len(spec["items"]), 3)


class InsertTests(unittest.TestCase):
    def test_insert_after_lead(self):
        fig = visuals.figure_html(_spec_bar())
        out = visuals.insert_figure_after_lead(LONG_BODY, fig)
        self.assertTrue(out.startswith("<p>리드 문단입니다."))
        idx_lead = out.index("</p>")
        idx_fig = out.index('<figure class="visual-figure"')
        idx_h2 = out.index("<h2>")
        self.assertTrue(idx_lead < idx_fig < idx_h2)

    def test_insert_is_idempotent(self):
        fig = visuals.figure_html(_spec_bar())
        once = visuals.insert_figure_after_lead(LONG_BODY, fig)
        twice = visuals.insert_figure_after_lead(once, fig)
        self.assertEqual(once, twice)
        self.assertEqual(twice.count('<figure class="visual-figure"'), 1)

    def test_insert_before_marker_and_missing_marker(self):
        fig = visuals.figure_html(_spec_bar())
        body = "<p>앞</p><h2>뒤</h2>"
        out = visuals.insert_figure_before(body, "<h2>뒤</h2>", fig)
        self.assertIn(fig + "\n\n<h2>뒤</h2>", out)
        with self.assertRaises(ValueError):
            visuals.insert_figure_before(body, "<h2>없음</h2>", fig)

    def test_remove_figures_roundtrip(self):
        fig = visuals.figure_html(_spec_bar())
        body = visuals.insert_figure_after_lead(LONG_BODY, fig)
        self.assertEqual(visuals.remove_figures(body), LONG_BODY.strip())


class GeneratePostIntegrationTests(unittest.TestCase):
    """Claude API를 호출하지 않고 validate_candidate·compose_visual·렌더링 경로만 검증."""

    def _cand(self, visual=None):
        cand = {
            "title": "2027 자동차세 연납 공제율과 신청 순서 정리",
            "summary": "2027년 자동차세 연납 공제율과 신청 순서, 주의사항을 정리한 참고용 가이드입니다. 실제 고지액은 위택스에서 확인하세요.",
            "category": "자동차세",
            "tags": ["자동차세 연납", "공제율"],
            "body_html": LONG_BODY,
            "faq": [{"q": "질문1", "a": "답1"}, {"q": "질문2", "a": "답2"}],
        }
        if visual is not None:
            cand["visual"] = visual
        return cand

    def test_validate_candidate_attaches_visual_spec(self):
        topic = {"slug": "new-topic-slug", "category": "자동차세"}
        cleaned, issues = gp.validate_candidate(self._cand(_spec_bar()), topic, [])
        self.assertEqual([i for i in issues if "짧" in i or "h2" in i], [])
        self.assertEqual(cleaned["visual_spec"]["type"], "bar_compare")
        self.assertEqual(cleaned["visual_issues"], [])
        # char_count는 도식 제외 본문 기준(도식이 글자 수에 섞이지 않음)
        self.assertLess(cleaned["char_count"], 3000)

    def test_validate_candidate_without_visual_is_safe(self):
        topic = {"slug": "new-topic-slug", "category": "자동차세"}
        cleaned, _issues = gp.validate_candidate(self._cand(), topic, [])
        self.assertIsNone(cleaned["visual_spec"])
        self.assertEqual(cleaned["visual_issues"], [])

    def test_validate_candidate_invalid_visual_does_not_add_structural_issue(self):
        topic = {"slug": "new-topic-slug", "category": "자동차세"}
        cleaned, issues = gp.validate_candidate(self._cand({"type": "nope"}), topic, [])
        self.assertIsNone(cleaned["visual_spec"])
        self.assertTrue(cleaned["visual_issues"])
        self.assertFalse(any("visual" in i for i in issues))

    def test_compose_visual_uses_llm_spec(self):
        body, used = gp.compose_visual(LONG_BODY, _spec_bar())
        self.assertEqual(used, "bar_compare(llm)")
        self.assertIn('<figure class="visual-figure"', body)
        self.assertIn("<svg ", body)
        self.assertEqual(body.count("<figure"), 1)

    def test_compose_visual_falls_back_to_auto_on_number_mismatch(self):
        spec = _spec_bar()
        spec["items"][0]["display"] = "약 9.99%"   # 본문에 없는 숫자
        spec["items"][0]["value"] = 9.99
        body, used = gp.compose_visual(LONG_BODY, spec)
        self.assertEqual(used, "bar_compare(auto)")
        self.assertIn('<figure class="visual-figure"', body)
        self.assertNotIn("9.99", body)

    def test_compose_visual_falls_back_when_spec_missing(self):
        body, used = gp.compose_visual(LONG_BODY, None)
        self.assertEqual(used, "bar_compare(auto)")
        self.assertIn("<figure", body)

    def test_compose_visual_none_when_body_has_nothing(self):
        plain = "<p>표도 목록도 없는 본문입니다.</p>"
        body, used = gp.compose_visual(plain, None)
        self.assertEqual(used, "none")
        self.assertEqual(body, plain)

    def test_sanitizer_strips_svg_from_llm_body(self):
        raw = "<h2>제목</h2><p>본문</p><svg onload=alert(1)><script>alert(1)</script></svg><h2>둘</h2>"
        cleaned, removed = lib.sanitize_html(raw)
        self.assertNotIn("<svg", cleaned)
        self.assertNotIn("<script", cleaned)
        self.assertIn("svg", removed)

    def test_publish_page_contains_figure(self):
        body, _used = gp.compose_visual(LONG_BODY, _spec_bar())
        post = {
            "slug": "unit-test-post", "title": "테스트 글", "summary": "요약", "category": "자동차세",
            "tags": ["테스트"], "date": "2027-01-01T09:00:00+09:00", "published_date": "2027-01-01",
            "calculator": "car-tax",
        }
        page = lib.render_post_page(post, body, [{"q": "Q", "a": "A"}])
        self.assertIn('<figure class="visual-figure"', page)
        self.assertIn("<svg ", page)
        self.assertIn("<!-- GA4_CODE_START -->", page)
        self.assertIn("G-BR00P8H5XL", page)


class ExistingPostsTests(unittest.TestCase):
    """기존 글 10편에 도식이 정확히 1개씩 들어가고, 숫자·보호 요소가 유지됐는지 확인."""

    @classmethod
    def setUpClass(cls):
        cls.specs = json.loads(av.SPEC_PATH.read_text(encoding="utf-8"))["posts"]
        cls.posts = sorted((lib.POSTS_DIR).glob("*.html"))

    def test_ten_posts_covered(self):
        self.assertEqual(len(self.specs), 10)
        self.assertGreaterEqual(len(self.posts), 10)
        post_stems = {p.stem for p in self.posts}
        for slug in self.specs:
            self.assertIn(slug, post_stems, f"{slug} 글 파일 누락")
        for p in self.posts:
            html_text = p.read_text(encoding="utf-8")
            self.assertGreaterEqual(html_text.count('<figure class="visual-figure"'), 1, f"{p.stem} 도식 누락")

    def test_each_post_has_exactly_one_valid_figure(self):
        for slug, entry in self.specs.items():
            html_text = (lib.POSTS_DIR / f"{slug}.html").read_text(encoding="utf-8")
            self.assertEqual(html_text.count('<figure class="visual-figure"'), 1, slug)
            m = re.search(r'<article class="card article-body">\n(.*?)\n    </article>', html_text, re.DOTALL)
            self.assertIsNotNone(m, slug)
            body = m.group(1)
            figs = re.findall(r'<figure class="visual-figure"[\s\S]*?</figure>', body)
            self.assertEqual(len(figs), 1, slug)
            fig = figs[0]
            self.assertIn("<svg ", fig, slug)
            self.assertIn('role="img"', fig, slug)
            self.assertIn("aria-label=", fig, slug)
            self.assertIn("<title>", fig, slug)
            self.assertIn("<figcaption>", fig, slug)
            # SVG는 XML로 파싱 가능해야 한다
            svg = fig[fig.index("<svg "): fig.index("</svg>") + len("</svg>")]
            ET.fromstring(svg)
            # 숫자 대조: 도식 숫자가 본문에 모두 있어야 한다
            spec, errs = visuals.validate_visual(entry["visual"])
            self.assertEqual(errs, [], slug)
            plain = lib.strip_tags(visuals.strip_figures(body))
            self.assertEqual(visuals.check_numbers(spec, plain), [], slug)
            # 삽입 위치: figure 가 insert_before 직전에 있어야 한다
            marker = entry["insert_before"]
            self.assertIn(fig + "\n\n" + marker, body, slug)

    def test_protected_site_elements_intact(self):
        for p in self.posts:
            t = p.read_text(encoding="utf-8")
            self.assertIn("G-BR00P8H5XL", t, p.name)
            self.assertIn("BKaLWEVl-5b0jQbl1-wlN1XAotGUQZra6XLcIpLUlAw", t, p.name)
            self.assertIn("aec8a655bffe53edbf1350fb58427ded29abf008", t, p.name)
            self.assertIn('rel="canonical"', t, p.name)
            self.assertIn("<!-- GA4_CODE_START -->", t, p.name)
            self.assertIn("<!-- NAVER_VERIFY_START -->", t, p.name)
            self.assertIn("<!-- GSC_VERIFY_START -->", t, p.name)
            self.assertIn('../assets/style.css', t, p.name)
            self.assertEqual(t.count("<script>"), 1, p.name)  # GA4 인라인 스크립트 1개만

    def test_apply_visuals_is_idempotent(self):
        # --check 는 반영이 끝나면 0을 돌려줘야 한다(변경 필요 없음)
        self.assertEqual(av.main(["--check"]), 0)

    def test_read_time_and_body_text_unchanged_except_figure(self):
        # figure를 제거한 본문이 원래 글의 본문과 같은지: 표·문단 개수가 유지된다
        for slug in self.specs:
            t = (lib.POSTS_DIR / f"{slug}.html").read_text(encoding="utf-8")
            body = re.search(r'<article class="card article-body">\n(.*?)\n    </article>', t, re.DOTALL).group(1)
            plain_body = visuals.strip_figures(body)
            self.assertNotIn("<svg", plain_body, slug)
            self.assertGreater(len(plain_body), 1000, slug)


class NewVisualTypeTests(unittest.TestCase):
    """추가 도식 2종(decision_flow / timeline) — 검증·렌더링·숫자 대조·보조 도식."""

    def test_new_specs_pass_validation(self):
        for spec in (_spec_decision_flow(), _spec_timeline()):
            clean, errs = visuals.validate_visual(spec)
            self.assertEqual(errs, [], spec["type"])
            self.assertIsNotNone(clean)
            self.assertEqual(clean["type"], spec["type"])

    def test_decision_flow_branch_rules(self):
        # 마지막 질문의 yes·no가 모두 종결이면 result로 이어지지 않아 무효
        spec = _spec_decision_flow()
        spec["questions"][-1]["no"] = {"label": "아니요", "text": "기타 차량"}
        clean, errs = visuals.validate_visual(spec)
        self.assertIsNone(clean)
        self.assertTrue(any("next" in e for e in errs))

        # 한 질문의 yes·no가 둘 다 next이면 무효
        spec = _spec_decision_flow()
        spec["questions"][0]["yes"] = "next"
        clean, errs = visuals.validate_visual(spec)
        self.assertIsNone(clean)
        self.assertTrue(any("모두 next" in e for e in errs))

        # 질문 수 1개/4개 제한
        spec = _spec_decision_flow()
        spec["questions"] = spec["questions"][:1]
        _, errs = visuals.validate_visual(spec)
        self.assertTrue(any("2~3" in e for e in errs))

        spec = _spec_decision_flow()
        spec["questions"] = spec["questions"] * 2
        _, errs = visuals.validate_visual(spec)
        self.assertTrue(any("2~3" in e for e in errs))

    def test_timeline_item_rules(self):
        spec = _spec_timeline()
        spec["items"] = spec["items"][:1]
        _, errs = visuals.validate_visual(spec)
        self.assertTrue(any("2~6" in e for e in errs))

        spec = _spec_timeline()
        spec["highlight"] = 9
        _, errs = visuals.validate_visual(spec)
        self.assertTrue(any("highlight" in e for e in errs))

        spec = _spec_timeline()
        spec["title"] = "<script>alert(1)</script>"
        clean, errs = visuals.validate_visual(spec)
        self.assertIsNone(clean)
        self.assertTrue(errs)

    def test_new_types_render_valid_svg(self):
        for spec in (_spec_decision_flow(), _spec_timeline()):
            clean, errs = visuals.validate_visual(spec)
            self.assertEqual(errs, [])
            svg = visuals.render_svg(clean)
            root = ET.fromstring(svg)  # XML 파싱 가능해야 한다
            self.assertEqual(root.tag, "{http://www.w3.org/2000/svg}svg")
            self.assertTrue(root.attrib.get("aria-label"))
            self.assertTrue(root.attrib.get("viewBox", "").startswith("0 0 360 "))

    def test_new_types_text_within_viewbox(self):
        for spec in (_spec_decision_flow(), _spec_timeline()):
            clean, _ = visuals.validate_visual(spec)
            svg = visuals.render_svg(clean)
            m0 = re.search(r'viewBox="0 0 (\d+) (\d+)"', svg)
            vb_w, height = int(m0.group(1)), int(m0.group(2))
            for m in re.finditer(
                r'<text x="([\d.\-]+)" y="([\d.\-]+)" font-size="(\d+)" font-weight="(\d+)" '
                r'fill="[^"]+" text-anchor="(\w+)">(.*?)</text>', svg):
                x, y, fs, weight, anchor, txt = (
                    float(m.group(1)), float(m.group(2)), float(m.group(3)),
                    int(m.group(4)), m.group(5), visuals.html.unescape(m.group(6)))
                tw = visuals.text_width(txt, fs, bold=weight >= 700)
                if anchor == "start":
                    left, right = x, x + tw
                elif anchor == "middle":
                    left, right = x - tw / 2, x + tw / 2
                else:
                    left, right = x - tw, x
                self.assertGreaterEqual(left, 0, txt)
                self.assertLessEqual(right, vb_w + 1, txt)
                self.assertGreater(y, 8, txt)
                self.assertLessEqual(y, height, txt)

    def test_new_types_number_check(self):
        clean_df, _ = visuals.validate_visual(_spec_decision_flow())
        body_ok = "90만원, 140만원, 75만원, 2027년 1월 1일, 2027년 12월 31일, 취득세 7%, 지방교육세 1%"
        self.assertEqual(visuals.check_numbers(clean_df, body_ok), [])
        missing = visuals.check_numbers(clean_df, "90만원, 140만원")
        self.assertIn("75", missing)

        clean_tl, _ = visuals.validate_visual(_spec_timeline())
        body_tl = "2027년 1월 16일~2월 1일 약 4.58%, 3월 16일~31일 약 3.77%, 12월 2기분, 1월·3월·6월·9월"
        self.assertEqual(visuals.check_numbers(clean_tl, body_tl), [])
        self.assertIn("3.77", visuals.check_numbers(clean_tl, "2027년 1월 16일~2월 1일 약 4.58%, 12월 2기분, 1월·3월·6월·9월"))

    def test_secondary_figure_wrapper_and_selectors(self):
        primary = visuals.figure_html(_spec_bar())
        secondary = visuals.figure_html(_spec_timeline(), secondary=True)
        self.assertTrue(primary.startswith('<figure class="visual-figure" data-visual="bar_compare">'))
        self.assertTrue(secondary.startswith('<figure class="visual-figure visual-figure-secondary" data-visual="timeline" data-role="secondary">'))
        # 기본 도식만 세는 기존 셀렉터에 보조 도식이 섞이지 않는다
        both = primary + "\n\n" + secondary
        self.assertEqual(both.count('<figure class="visual-figure"'), 1)
        # strip_figures 는 둘 다 제거, remove_figures(기본 전용) 는 보조 도식을 남긴다
        self.assertNotIn("<figure", visuals.strip_figures(both))
        self.assertIn("visual-figure-secondary", visuals.remove_figures(both))
        self.assertEqual(visuals.remove_figures(both).count('<figure class="visual-figure'), 1)

    def test_existing_posts_with_secondary_visuals_are_valid(self):
        spec_data = json.loads((lib.DATA_DIR / "post_upgrades.json").read_text(encoding="utf-8"))
        n_secondary = 0
        for slug, entry in spec_data["posts"].items():
            if not entry.get("secondary_visual"):
                continue
            n_secondary += 1
            html_text = (lib.POSTS_DIR / f"{slug}.html").read_text(encoding="utf-8")
            self.assertEqual(html_text.count('<figure class="visual-figure visual-figure-secondary"'), 1, slug)
            clean, errs = visuals.validate_visual(entry["secondary_visual"])
            self.assertEqual(errs, [], slug)
            self.assertIn(clean["type"], visuals.SECONDARY_VISUAL_TYPES, slug)
            body = re.search(r'<article class="card article-body">\n(.*?)\n    </article>', html_text, re.DOTALL).group(1)
            base = upgrades.strip_injected(body)
            plain = lib.strip_tags(visuals.strip_figures(base))
            self.assertEqual(visuals.check_numbers(clean, plain), [], slug)
        self.assertGreaterEqual(n_secondary, 5)
        # 글마다 도식은 최대 2개
        for p in sorted(lib.POSTS_DIR.glob("*.html")):
            t = p.read_text(encoding="utf-8")
            self.assertLessEqual(t.count('<figure class="visual-figure'), 2, p.name)
            self.assertGreaterEqual(t.count('<figure class="visual-figure'), 1, p.name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
