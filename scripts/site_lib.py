#!/usr/bin/env python3
"""차계산랩 공통 라이브러리 — HTML 정리, 글 페이지/카드 렌더링, 파일 입출력.

generate_post.py, build_site.py, (시드 글 생성 스크립트)가 함께 사용합니다.
표준 라이브러리만 사용합니다.
"""
from __future__ import annotations

import html
import json
import re
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
POSTS_DIR = ROOT / "posts"
BLOG_DIR = ROOT / "blog"

SITE_NAME = "차계산랩"
SITE_DESC = "2027년 자동차세 연납·취득세·신차 할부 계산기와 자동차 세금 가이드"
BASE_URL = "https://ishu4776-spec.github.io/ssang-cip"
KST = timezone(timedelta(hours=9))

FACT_DATE = "2026년 12월 29일"

CALCULATORS = {
    "car-tax": {
        "anchor": "car-tax",
        "title": "2027 자동차세 연납 계산기",
        "desc": "배기량·최초 등록 연월·연납 시기를 넣으면 차령 경감과 지방교육세까지 반영한 공제액을 바로 계산해 줍니다.",
        "cta": "자동차세 연납 계산해 보기",
    },
    "acquisition": {
        "anchor": "acquisition",
        "title": "2027 취득세 계산기",
        "desc": "차량 가격·차종·친환경차 구분을 넣으면 취득세와 지방교육세, 확인된 감면 한도를 반영해 계산해 줍니다.",
        "cta": "취득세 계산해 보기",
    },
    "loan": {
        "anchor": "loan",
        "title": "신차 할부 월 납입금 계산기",
        "desc": "차량 가격·선수금·연 금리·할부 기간으로 원리금균등 월 납입금과 총 이자를 계산해 줍니다.",
        "cta": "할부 계산해 보기",
    },
}

CALC_ANCHORS = {k: v["anchor"] for k, v in CALCULATORS.items()}

# ── HTML 정리 ────────────────────────────────────────────────────────

ALLOWED_TAGS = {
    "p", "h2", "h3", "h4", "ul", "ol", "li", "strong", "em", "b", "i",
    "blockquote", "table", "thead", "tbody", "tr", "th", "td",
    "br", "hr", "a", "code", "span",
}
VOID_TAGS = {"br", "hr"}
SKIP_CONTENT_TAGS = {"script", "style", "iframe", "object", "embed", "template", "noscript", "svg", "form"}
SAFE_HREF_RE = re.compile(
    r"^(?:https?://[^\s\"'<>]+|\.\.?/[^\s\"'<>]*|#[A-Za-z0-9_\-가-힣]+|index\.html(?:#[A-Za-z0-9_\-가-힣]+)?|/"
    r"|mailto:[^\s\"'<>]+)$"
)


class _Sanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.open_tags: list[str] = []
        self.skip_depth = 0
        self.removed: list[str] = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in SKIP_CONTENT_TAGS:
            self.skip_depth += 1
            self.removed.append(tag)
            return
        if self.skip_depth:
            return
        if tag not in ALLOWED_TAGS:
            self.removed.append(tag)
            return
        if tag in VOID_TAGS:
            self.out.append(f"<{tag}>")
            return
        if tag == "a":
            href = ""
            for k, v in attrs:
                if k.lower() == "href" and v:
                    href = v.strip()
            if not href or not SAFE_HREF_RE.match(href):
                self.removed.append("a(href)")
                # 링크는 허용하지 않지만 안의 텍스트는 살린다
                self.open_tags.append("__a_removed__")
                return
            external = href.startswith("http://") or href.startswith("https://")
            rel = ' rel="nofollow noopener"' if external else ""
            target = ' target="_blank"' if external else ""
            self.out.append(f'<a href="{html.escape(href, quote=True)}"{rel}{target}>')
            self.open_tags.append("a")
            return
        self.out.append(f"<{tag}>")
        self.open_tags.append(tag)

    def handle_startendtag(self, tag, attrs):
        tag = tag.lower()
        if tag in VOID_TAGS and not self.skip_depth:
            self.out.append(f"<{tag}>")
        elif tag not in ALLOWED_TAGS:
            self.removed.append(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in SKIP_CONTENT_TAGS:
            if self.skip_depth:
                self.skip_depth -= 1
            return
        if self.skip_depth:
            return
        if tag == "a" and "__a_removed__" in self.open_tags:
            # 가장 가까운 __a_removed__ 제거
            for i in range(len(self.open_tags) - 1, -1, -1):
                if self.open_tags[i] == "__a_removed__":
                    del self.open_tags[i]
                    return
        if tag in VOID_TAGS:
            return
        if tag in self.open_tags:
            for i in range(len(self.open_tags) - 1, -1, -1):
                if self.open_tags[i] == tag:
                    del self.open_tags[i]
                    self.out.append(f"</{tag}>")
                    return

    def handle_data(self, data):
        if self.skip_depth:
            return
        self.out.append(html.escape(data, quote=False))

    def result(self) -> str:
        # 닫히지 않은 태그 정리
        for tag in reversed(self.open_tags):
            if tag != "__a_removed__":
                self.out.append(f"</{tag}>")
        return "".join(self.out).strip()


def sanitize_html(raw: str) -> tuple[str, list[str]]:
    """허용 태그만 남기고 정리한 HTML과 제거된 태그 목록을 돌려준다."""
    parser = _Sanitizer()
    parser.feed(raw or "")
    parser.close()
    return parser.result(), parser.removed


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data):
        self.parts.append(data)


def strip_tags(fragment: str) -> str:
    parser = _TextExtractor()
    parser.feed(fragment or "")
    parser.close()
    return " ".join("".join(parser.parts).split())


def text_length(fragment: str) -> int:
    """공백을 제외한 본문 글자 수."""
    return len(re.sub(r"\s+", "", strip_tags(fragment)))


def count_tag(fragment: str, tag: str) -> int:
    return len(re.findall(rf"<{tag}(?:\s|>)", fragment or "", flags=re.IGNORECASE))


# ── 데이터 입출력 ────────────────────────────────────────────────────

def load_json(path: Path, default):
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    tmp.replace(path)


def load_posts() -> list[dict]:
    data = load_json(DATA_DIR / "posts.json", {"posts": []})
    posts = data.get("posts", []) if isinstance(data, dict) else data
    posts = [p for p in posts if isinstance(p, dict) and p.get("slug")]
    posts.sort(key=lambda p: (p.get("date") or p.get("published_date") or "", p.get("slug") or ""), reverse=True)
    return posts


def save_posts(posts: list[dict]) -> None:
    posts = sorted(posts, key=lambda p: (p.get("date") or p.get("published_date") or "", p.get("slug") or ""), reverse=True)
    save_json(DATA_DIR / "posts.json", {"version": 1, "updated_at": datetime.now(KST).isoformat(timespec="seconds"), "posts": posts})


def load_topics() -> dict:
    data = load_json(DATA_DIR / "topics.json", {"version": 1, "topics": []})
    if isinstance(data, list):
        data = {"version": 1, "topics": data}
    data.setdefault("topics", [])
    return data


def save_topics(data: dict) -> None:
    data["updated_at"] = datetime.now(KST).strftime("%Y-%m-%d")
    save_json(DATA_DIR / "topics.json", data)


def load_facts() -> str:
    path = DATA_DIR / "facts_2027.md"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def normalize_title(title: str) -> str:
    return re.sub(r"[\s\W_]+", "", (title or "").lower())


# ── 날짜/이스케이프 ──────────────────────────────────────────────────

def kr_date(iso_date: str) -> str:
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", iso_date or "")
    if not m:
        return iso_date or ""
    return f"{m.group(1)}년 {int(m.group(2))}월 {int(m.group(3))}일"


def json_ld_escape(obj) -> str:
    text = json.dumps(obj, ensure_ascii=False, indent=2)
    return text.replace("</", "<\\/")


def adsense_snippet() -> str:
    """data/adsense_client.txt에 ca-pub-… 한 줄이 있으면 스크립트 태그를 돌려준다."""
    path = DATA_DIR / "adsense_client.txt"
    if not path.exists():
        return ""
    client = path.read_text(encoding="utf-8").strip().splitlines()[0].strip() if path.read_text(encoding="utf-8").strip() else ""
    if not re.fullmatch(r"ca-pub-\d{10,20}", client):
        print("[warn] data/adsense_client.txt 형식이 올바르지 않습니다 (예: ca-pub-1234567890123456). 무시합니다.")
        return ""
    return (
        f'<script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client={client}" '
        'crossorigin="anonymous"></script>'
    )


def adsense_block() -> str:
    return f"<!-- ADSENSE_CODE_START -->{adsense_snippet()}<!-- ADSENSE_CODE_END -->"


def _first_line(path: Path) -> str:
    """data/*.txt 에서 첫 비어 있지 않은 줄을 돌려준다. 파일이 없으면 빈 문자열."""
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return ""
    return text.splitlines()[0].strip()


def gsc_snippet() -> str:
    """data/gsc_verification.txt에 인증 토큰(content 값) 한 줄이 있으면 메타 태그를 돌려준다."""
    val = _first_line(DATA_DIR / "gsc_verification.txt")
    if not val:
        return ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,128}", val):
        print("[warn] data/gsc_verification.txt 형식이 올바르지 않습니다 (content 값 토큰 한 줄만, 예: abcDEF123...). 무시합니다.")
        return ""
    return f'<meta name="google-site-verification" content="{val}">'


def gsc_block() -> str:
    return f"<!-- GSC_VERIFY_START -->{gsc_snippet()}<!-- GSC_VERIFY_END -->"


def naver_snippet() -> str:
    """data/naver_verification.txt에 네이버 서치어드바이저 인증 토큰(content 값) 한 줄이 있으면 메타 태그를 돌려준다."""
    val = _first_line(DATA_DIR / "naver_verification.txt")
    if not val:
        return ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,128}", val):
        print("[warn] data/naver_verification.txt 형식이 올바르지 않습니다 (content 값 토큰 한 줄만). 무시합니다.")
        return ""
    return f'<meta name="naver-site-verification" content="{val}">'


def naver_block() -> str:
    return f"<!-- NAVER_VERIFY_START -->{naver_snippet()}<!-- NAVER_VERIFY_END -->"


def ga4_snippet() -> str:
    """data/ga4_measurement_id.txt에 G-… 한 줄이 있으면 GA4 gtag.js 스크립트를 돌려준다."""
    mid = _first_line(DATA_DIR / "ga4_measurement_id.txt")
    if not mid:
        return ""
    if not re.fullmatch(r"G-[A-Z0-9]+", mid):
        print("[warn] data/ga4_measurement_id.txt 형식이 올바르지 않습니다 (예: G-ABC123DEF4). 무시합니다.")
        return ""
    return (
        f'<script async src="https://www.googletagmanager.com/gtag/js?id={mid}"></script>\n'
        "  <script>\n"
        "    window.dataLayer = window.dataLayer || [];\n"
        "    function gtag(){dataLayer.push(arguments);}\n"
        "    gtag('js', new Date());\n"
        f"    gtag('config', '{mid}');\n"
        "  </script>"
    )


def ga4_block() -> str:
    return f"<!-- GA4_CODE_START -->{ga4_snippet()}<!-- GA4_CODE_END -->"


# ── 공통 HTML 조각 ───────────────────────────────────────────────────

def nav_html(prefix: str, current: str = "") -> str:
    def a(href: str, label: str, key: str) -> str:
        cur = ' aria-current="page"' if key == current else ""
        return f'<a href="{prefix}{href}"{cur}>{label}</a>'

    return (
        f'<a class="brand" href="{prefix}index.html" aria-label="{SITE_NAME} 홈">'
        f'<span class="brand-mark" aria-hidden="true">차</span><span>{SITE_NAME}</span></a>'
        '<nav class="site-nav" aria-label="주요 메뉴">'
        + a("index.html#calculator", "계산기", "calc")
        + a("blog/index.html", "가이드 블로그", "blog")
        + a("about.html", "소개", "about")
        + a("privacy.html", "개인정보처리방침", "privacy")
        + a("contact.html", "문의", "contact")
        + "</nav>"
    )


def header_html(prefix: str, current: str = "") -> str:
    return (
        '<header class="site-header"><div class="inner">'
        + nav_html(prefix, current)
        + "</div></header>"
    )


def footer_html(prefix: str) -> str:
    return (
        '<footer class="site-footer"><div class="inner">'
        f'<nav class="footer-links" aria-label="바닥글 메뉴">'
        f'<a href="{prefix}index.html#calculator">계산기</a>'
        f'<a href="{prefix}blog/index.html">가이드 블로그</a>'
        f'<a href="{prefix}about.html">소개</a>'
        f'<a href="{prefix}privacy.html">개인정보처리방침</a>'
        f'<a href="{prefix}contact.html">문의</a>'
        "</nav>"
        f'<p class="footer-note">{SITE_NAME}은 정부 기관이 아닌 민간 정보 사이트입니다. 모든 계산 결과와 글은 '
        f"{FACT_DATE} 기준 공개된 법령·자료를 토대로 한 참고용 정보이며, 실제 고지·납부액은 위택스(wetax.go.kr) "
        "또는 관할 시·군·구청에서 확인하세요.<br>© 2027 차계산랩</p>"
        "</div></footer>"
    )


POST_DISCLAIMER = (
    f"<strong>참고 안내</strong> · 이 글은 {FACT_DATE} 기준 국가법령정보센터 조문과 공개 자료를 토대로 정리한 "
    "참고용 정보입니다. 세법과 감면 제도는 개정될 수 있고, 지방자치단체 조례에 따라 달라질 수 있습니다. "
    "실제 고지·납부액은 위택스(wetax.go.kr) 또는 관할 시·군·구청에서 확인하세요. 차계산랩은 정부 기관이 아닙니다."
)


def post_card_html(post: dict, prefix: str = "") -> str:
    href = f"{prefix}posts/{html.escape(post['slug'])}.html"
    category = html.escape(post.get("category", "가이드"))
    title = html.escape(post.get("title", ""))
    summary = html.escape(post.get("summary", ""))
    date = kr_date(post.get("published_date") or post.get("date", ""))
    return (
        f'<a class="post-card" href="{href}" data-category="{category}">'
        f'<div class="meta"><span class="tag">{category}</span><span>{date}</span></div>'
        f"<h3>{title}</h3>"
        f"<p>{summary}</p>"
        f'<span class="more">자세히 읽기 →</span>'
        "</a>"
    )


def faq_html(faq: list[dict]) -> str:
    items = []
    for item in faq or []:
        q = html.escape(str(item.get("q", "")).strip())
        a = html.escape(str(item.get("a", "")).strip())
        if not q or not a:
            continue
        items.append(f"<details><summary>{q}</summary><p>{a}</p></details>")
    if not items:
        return ""
    return (
        '<section class="card faq" aria-labelledby="faq-title">'
        '<h2 id="faq-title">자주 묻는 질문</h2>' + "".join(items) + "</section>"
    )


def render_post_page(post: dict, body_html: str, faq: list[dict]) -> str:
    slug = post["slug"]
    title = post.get("title", "")
    summary = post.get("summary", "")
    category = post.get("category", "가이드")
    tags = post.get("tags", []) or []
    published = post.get("published_date") or (post.get("date") or "")[:10]
    date_iso = post.get("date") or f"{published}T09:00:00+09:00"
    calc = CALCULATORS.get(post.get("calculator", ""), CALCULATORS["car-tax"])
    canonical = f"{BASE_URL}/posts/{slug}.html"

    # 대표 OG 이미지(assets/og/{slug}.png)가 실제로 있을 때만 메타 태그를 붙인다.
    # (Pillow·한글 폰트가 없는 CI 환경에서 이미지 없이 깨진 og:image 를 가리키지 않도록)
    og_file = ROOT / "assets" / "og" / f"{slug}.png"
    og_meta = ""
    if og_file.exists():
        og_url = f"{BASE_URL}/assets/og/{slug}.png"
        og_meta = (
            f'  <meta property="og:image" content="{og_url}">\n'
            '  <meta property="og:image:width" content="1200">\n'
            '  <meta property="og:image:height" content="630">\n'
            f'  <meta property="og:image:alt" content="{html.escape(title, quote=True)}">\n'
            '  <meta name="twitter:card" content="summary_large_image">\n'
            f'  <meta name="twitter:title" content="{html.escape(title, quote=True)}">\n'
            f'  <meta name="twitter:description" content="{html.escape(summary, quote=True)}">\n'
            f'  <meta name="twitter:image" content="{og_url}">'
        )

    article_ld = {
        "@context": "https://schema.org",
        "@type": "Article",
        "headline": title,
        "description": summary,
        "datePublished": date_iso,
        "dateModified": post.get("updated_date") and f"{post['updated_date']}T09:00:00+09:00" or date_iso,
        "inLanguage": "ko-KR",
        "mainEntityOfPage": {"@type": "WebPage", "@id": canonical},
        "author": {"@type": "Organization", "name": SITE_NAME, "url": f"{BASE_URL}/"},
        "publisher": {"@type": "Organization", "name": SITE_NAME, "url": f"{BASE_URL}/"},
        "articleSection": category,
        "keywords": ", ".join(tags),
    }
    ld_blocks = [json_ld_escape(article_ld)]

    faq_items = [f for f in (faq or []) if str(f.get("q", "")).strip() and str(f.get("a", "")).strip()]
    if faq_items:
        faq_ld = {
            "@context": "https://schema.org",
            "@type": "FAQPage",
            "mainEntity": [
                {
                    "@type": "Question",
                    "name": str(f["q"]).strip(),
                    "acceptedAnswer": {"@type": "Answer", "text": str(f["a"]).strip()},
                }
                for f in faq_items
            ],
        }
        ld_blocks.append(json_ld_escape(faq_ld))

    ld_html = "\n".join(f'  <script type="application/ld+json">\n{block}\n  </script>' for block in ld_blocks)

    tag_html = "".join(f'<span class="pill">#{html.escape(t)}</span>' for t in tags[:6])
    breadcrumb_ld = {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": SITE_NAME, "item": f"{BASE_URL}/"},
            {"@type": "ListItem", "position": 2, "name": "가이드 블로그", "item": f"{BASE_URL}/blog/"},
            {"@type": "ListItem", "position": 3, "name": title, "item": canonical},
        ],
    }
    ld_html += f'\n  <script type="application/ld+json">\n{json_ld_escape(breadcrumb_ld)}\n  </script>'

    return f"""<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)} | {SITE_NAME}</title>
  <meta name="description" content="{html.escape(summary, quote=True)}">
  <meta name="robots" content="index,follow">
  <link rel="canonical" href="{canonical}">
  <meta property="og:type" content="article">
  <meta property="og:site_name" content="{SITE_NAME}">
  <meta property="og:title" content="{html.escape(title, quote=True)}">
  <meta property="og:description" content="{html.escape(summary, quote=True)}">
  <meta property="og:url" content="{canonical}">
  <meta property="og:locale" content="ko_KR">
{og_meta}
  <meta property="article:published_time" content="{date_iso}">
  <meta property="article:section" content="{html.escape(category, quote=True)}">
  <meta name="theme-color" content="#2563eb">
  <link rel="stylesheet" href="../assets/style.css">
  <script defer src="../assets/calculators.js"></script>
  <link rel="alternate" type="application/rss+xml" title="{SITE_NAME} 가이드" href="../feed.xml">
{ld_html}
  {adsense_block()}
  {gsc_block()}
  {naver_block()}
  {ga4_block()}
</head>
<body>
  <a class="skip-link" href="#main">본문으로 바로가기</a>
  {header_html("../", "blog")}
  <main id="main" class="wrap">
    <div class="article-head">
      <nav class="breadcrumb" aria-label="위치"><a href="../index.html">{SITE_NAME}</a> › <a href="../blog/index.html">가이드 블로그</a> › {html.escape(category)}</nav>
      <span class="tag">{html.escape(category)}</span>
      <h1>{html.escape(title)}</h1>
      <p class="summary">{html.escape(summary)}</p>
      <div class="article-meta"><span>{kr_date(published)}</span><span aria-hidden="true">·</span><span>읽는 시간 약 {max(2, round(text_length(body_html) / 500))}분</span></div>
    </div>

    <article class="card article-body">
{body_html}
    </article>

    {faq_html(faq_items)}

    <aside class="cta-box">
      <div>
        <h2>{html.escape(calc['title'])}</h2>
        <p>{html.escape(calc['desc'])}</p>
      </div>
      <a class="btn" href="../index.html#{calc['anchor']}">{html.escape(calc['cta'])} →</a>
    </aside>

    <div class="disclaimer">{POST_DISCLAIMER}</div>

    <p style="margin:0 0 8px;"><a class="btn ghost" href="../blog/index.html">← 가이드 블로그 전체 글 보기</a></p>
    <div class="hero-meta" style="margin-bottom:26px;">{tag_html}</div>
  </main>
  {footer_html("../")}
</body>
</html>
"""
