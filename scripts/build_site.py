#!/usr/bin/env python3
"""차계산랩 정적 사이트 빌드 스크립트.

data/posts.json 을 읽어 다음을 다시 만든다.
  - blog/index.html (전체 글 목록 · 카테고리 필터)
  - index.html 의 최신 글 영역 (<!-- LATEST_POSTS_START --> ~ <!-- LATEST_POSTS_END -->)
  - sitemap.xml, robots.txt, feed.xml
  - 모든 HTML의 AdSense 코드 자리 (data/adsense_client.txt 가 있을 때)
  - 모든 HTML의 GA4 · 서치콘솔 · 네이버 서치어드바이저 자리 (data/ga4_measurement_id.txt · data/gsc_verification.txt · data/naver_verification.txt 가 있을 때)
표준 라이브러리만 사용한다.
"""
from __future__ import annotations

import html
import os
import re
import subprocess
import sys
from datetime import datetime
from email.utils import format_datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import site_lib as lib  # noqa: E402

ROOT = lib.ROOT
LATEST_LIMIT = 6
ADSENSE_RE = re.compile(r"<!-- ADSENSE_CODE_START -->.*?<!-- ADSENSE_CODE_END -->", re.DOTALL)
GA4_RE = re.compile(r"<!-- GA4_CODE_START -->.*?<!-- GA4_CODE_END -->", re.DOTALL)
GSC_RE = re.compile(r"<!-- GSC_VERIFY_START -->.*?<!-- GSC_VERIFY_END -->", re.DOTALL)
NAVER_RE = re.compile(r"<!-- NAVER_VERIFY_START -->.*?<!-- NAVER_VERIFY_END -->", re.DOTALL)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def render_latest_cards(posts: list[dict], prefix: str, limit: int = LATEST_LIMIT) -> str:
    cards = [lib.post_card_html(p, prefix) for p in posts[:limit]]
    if not cards:
        return '<p class="empty-state">아직 발행된 글이 없습니다. 곧 새 가이드가 올라옵니다.</p>'
    return "\n".join(cards)


def write_blog_index(posts: list[dict]) -> None:
    categories = []
    for p in posts:
        c = p.get("category") or "가이드"
        if c not in categories:
            categories.append(c)

    chips = ['<button class="chip" type="button" data-filter="all" aria-pressed="true">전체</button>']
    for c in categories:
        esc = html.escape(c, quote=True)
        chips.append(f'<button class="chip" type="button" data-filter="{esc}" aria-pressed="false">{esc}</button>')

    cards = "\n".join(lib.post_card_html(p, "../") for p in posts)
    if not cards:
        cards = '<p class="empty-state">아직 발행된 글이 없습니다. 곧 새 가이드가 올라옵니다.</p>'

    ld = lib.json_ld_escape({
        "@context": "https://schema.org",
        "@type": "Blog",
        "name": f"{lib.SITE_NAME} 가이드 블로그",
        "url": f"{lib.BASE_URL}/blog/",
        "inLanguage": "ko-KR",
        "description": "2027년 자동차세 연납, 취득세, 신차 할부, 보험·유지비를 법령 기준으로 정리한 가이드 모음",
        "blogPost": [
            {
                "@type": "BlogPosting",
                "headline": p.get("title", ""),
                "url": f"{lib.BASE_URL}/posts/{p['slug']}.html",
                "datePublished": p.get("date") or p.get("published_date"),
            }
            for p in posts[:30]
        ],
    })

    page = f"""<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>가이드 블로그 | {lib.SITE_NAME}</title>
  <meta name="description" content="2027년 자동차세 연납·취득세·신차 할부·보험·유지비를 법령 기준으로 정리한 차계산랩 가이드 모음입니다.">
  <meta name="robots" content="index,follow">
  <link rel="canonical" href="{lib.BASE_URL}/blog/">
  <meta property="og:type" content="website">
  <meta property="og:site_name" content="{lib.SITE_NAME}">
  <meta property="og:title" content="가이드 블로그 | {lib.SITE_NAME}">
  <meta property="og:description" content="자동차 세금·금융 가이드 모음">
  <meta property="og:url" content="{lib.BASE_URL}/blog/">
  <meta name="theme-color" content="#2563eb">
  <link rel="stylesheet" href="../assets/style.css">
  <link rel="alternate" type="application/rss+xml" title="{lib.SITE_NAME} 가이드" href="../feed.xml">
  <script defer src="../assets/blog.js"></script>
  <script type="application/ld+json">
{ld}
  </script>
  {lib.adsense_block()}
  {lib.gsc_block()}
  {lib.naver_block()}
  {lib.ga4_block()}
</head>
<body>
  <a class="skip-link" href="#main">본문으로 바로가기</a>
  {lib.header_html("../", "blog")}
  <main id="main" class="wrap">
    <section class="article-head">
      <span class="tag">가이드 블로그</span>
      <h1>자동차 세금·금융 가이드</h1>
      <p class="summary">2027년 자동차세 연납, 취득세·감면, 신차 할부, 보험·유지비를 법령 기준으로 정리한 글을 모았습니다. 총 {len(posts)}편.</p>
    </section>

    <div class="filter-bar" role="group" aria-label="카테고리 필터">
      {''.join(chips)}
    </div>

    <div class="post-grid" id="post-list">
{cards}
    </div>
    <p class="empty-state" id="filter-empty" hidden>해당 카테고리의 글이 없습니다.</p>
  </main>
  {lib.footer_html("../")}
</body>
</html>
"""
    _write(lib.BLOG_DIR / "index.html", page)


def update_index_latest(posts: list[dict]) -> bool:
    path = ROOT / "index.html"
    if not path.exists():
        print("[warn] index.html 이 없어 최신 글 영역을 건너뜁니다.")
        return False
    text = path.read_text(encoding="utf-8")
    start = "<!-- LATEST_POSTS_START -->"
    end = "<!-- LATEST_POSTS_END -->"
    if start not in text or end not in text:
        print("[warn] index.html 에 최신 글 마커가 없습니다.")
        return False
    cards = "\n" + render_latest_cards(posts, "") + "\n"
    pattern = re.compile(re.escape(start) + r".*?" + re.escape(end), re.DOTALL)
    new_text = pattern.sub(lambda _m: start + cards + end, text, count=1)
    if new_text != text:
        _write(path, new_text)
        return True
    return False


def write_sitemap(posts: list[dict]) -> None:
    today = datetime.now(lib.KST).strftime("%Y-%m-%d")
    entries = [
        (f"{lib.BASE_URL}/", today),
        (f"{lib.BASE_URL}/blog/", today),
        (f"{lib.BASE_URL}/about.html", today),
        (f"{lib.BASE_URL}/privacy.html", today),
        (f"{lib.BASE_URL}/contact.html", today),
    ]
    for p in posts:
        loc = f"{lib.BASE_URL}/posts/{p['slug']}.html"
        lastmod = p.get("updated_date") or p.get("published_date") or today
        entries.append((loc, lastmod))

    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc, lastmod in entries:
        lines.append("  <url>")
        lines.append(f"    <loc>{html.escape(loc)}</loc>")
        lines.append(f"    <lastmod>{html.escape(lastmod)}</lastmod>")
        lines.append("  </url>")
    lines.append("</urlset>")
    _write(ROOT / "sitemap.xml", "\n".join(lines) + "\n")


def write_robots() -> None:
    text = (
        "User-agent: *\n"
        "Allow: /\n"
        "\n"
        f"Sitemap: {lib.BASE_URL}/sitemap.xml\n"
    )
    _write(ROOT / "robots.txt", text)


def write_feed(posts: list[dict]) -> None:
    now = datetime.now(lib.KST)
    items = []
    for p in posts[:30]:
        date_iso = p.get("date") or f"{p.get('published_date', '')}T09:00:00+09:00"
        try:
            dt = datetime.fromisoformat(date_iso)
        except ValueError:
            dt = now
        url = f"{lib.BASE_URL}/posts/{p['slug']}.html"
        items.append(
            "    <item>\n"
            f"      <title>{html.escape(p.get('title', ''))}</title>\n"
            f"      <link>{html.escape(url)}</link>\n"
            f"      <guid isPermaLink=\"true\">{html.escape(url)}</guid>\n"
            f"      <pubDate>{format_datetime(dt)}</pubDate>\n"
            f"      <category>{html.escape(p.get('category', ''))}</category>\n"
            f"      <description>{html.escape(p.get('summary', ''))}</description>\n"
            "    </item>"
        )
    feed = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0">\n'
        "  <channel>\n"
        f"    <title>{lib.SITE_NAME} 가이드</title>\n"
        f"    <link>{lib.BASE_URL}/blog/</link>\n"
        f"    <description>{html.escape(lib.SITE_DESC)}</description>\n"
        "    <language>ko</language>\n"
        f"    <lastBuildDate>{format_datetime(now)}</lastBuildDate>\n"
        + "\n".join(items)
        + "\n  </channel>\n</rss>\n"
    )
    _write(ROOT / "feed.xml", feed)


def apply_adsense() -> int:
    block = lib.adsense_block()
    changed = 0
    targets = [ROOT / "index.html", ROOT / "about.html", ROOT / "privacy.html", ROOT / "contact.html",
               lib.BLOG_DIR / "index.html"]
    targets += sorted((lib.POSTS_DIR).glob("*.html"))
    for path in targets:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        if "<!-- ADSENSE_CODE_START -->" not in text:
            continue
        new_text = ADSENSE_RE.sub(lambda _m: block, text)
        if new_text != text:
            _write(path, new_text)
            changed += 1
    return changed


def apply_analytics() -> tuple[int, int, int]:
    """GA4 · 서치콘솔 · 네이버 서치어드바이저 코드 자리를 data/*.txt 최신 내용으로 갱신한다. (ga4_updated, gsc_updated, naver_updated)"""
    ga4 = lib.ga4_block()
    gsc = lib.gsc_block()
    naver = lib.naver_block()
    ga4_changed = 0
    gsc_changed = 0
    naver_changed = 0
    targets = [ROOT / "index.html", ROOT / "about.html", ROOT / "privacy.html", ROOT / "contact.html",
               lib.BLOG_DIR / "index.html"]
    targets += sorted((lib.POSTS_DIR).glob("*.html"))
    for path in targets:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        new_text = text
        old_ga4 = GA4_RE.search(text)
        if old_ga4:
            new_text = GA4_RE.sub(lambda _m: ga4, new_text)
            if new_text != text:
                ga4_changed += 1
        old_gsc = GSC_RE.search(new_text)
        if old_gsc:
            before = new_text
            new_text = GSC_RE.sub(lambda _m: gsc, new_text)
            if new_text != before:
                gsc_changed += 1
        old_naver = NAVER_RE.search(new_text)
        if old_naver:
            before = new_text
            new_text = NAVER_RE.sub(lambda _m: naver, new_text)
            if new_text != before:
                naver_changed += 1
        if new_text != text:
            _write(path, new_text)
    return ga4_changed, gsc_changed, naver_changed


def commit_and_push_if_ci() -> None:
    """GitHub Actions에서만: 변경분을 커밋해 main·gh-pages 두 브랜치에 푸시한다.

    GitHub Pages가 `gh-pages` 브랜치에서 배포되도록 자동 활성화된 저장소라서,
    워크플로의 'Commit and push' 스텝이 main에만 푸시하면 새 글이 라이브에 안 올라간다.
    그래서 빌드가 끝난 이 시점에 두 브랜치를 함께 갱신한다(그 뒤 워크플로 스텝은 변경이 없어 그대로 통과).
    GITHUB_ACTIONS 환경변수가 없으면(로컬 실행) 아무 것도 하지 않는다.
    """
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    if not (ROOT / ".git").exists():
        print("[publish] .git 폴더가 없어 git 푸시를 건너뜁니다.")
        return

    def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=ROOT, text=True, capture_output=True, check=check)

    git("add", "-A")
    if git("diff", "--cached", "--quiet", check=False).returncode == 0:
        print("[publish] 변경된 파일이 없어 커밋을 건너뜁니다.")
        return
    stamp = datetime.now(lib.KST).strftime("%Y-%m-%d %H:%M KST")
    git("-c", "user.name=github-actions[bot]",
        "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
        "commit", "-m", f"chore: auto post {stamp}")
    sha = git("rev-parse", "--short", "HEAD").stdout.strip()
    for branch in ("main", "gh-pages"):
        res = git("push", "origin", f"HEAD:{branch}", check=False)
        if res.returncode != 0:
            print(f"[publish] git push origin HEAD:{branch} 실패: {res.stderr.strip()}", file=sys.stderr)
            raise SystemExit(1)
        print(f"[publish] {branch} 푸시 완료 ({sha})")


def ensure_og_images(posts: list[dict]) -> dict:
    """모든 글의 대표 OG 이미지(assets/og/{slug}.png)를 보장한다.

    Pillow·한글 폰트가 없으면 조용히 건너뛰고(빌드는 계속), 어떤 오류도 빌드를 막지 않는다.
    """
    try:
        import og  # noqa: WPS433 (경량 지연 import — Pillow 미설치 환경 대비)
        stats = og.ensure_all(posts)
    except Exception as e:  # pragma: no cover - 방어적
        print(f"[warn] OG 이미지 생성 단계를 건너뜁니다: {e}", file=sys.stderr)
        return {"written": [], "unchanged": 0, "skipped": len(posts), "failed": [str(e)]}
    if stats.get("written"):
        print(f"[build_site] OG 이미지 생성·갱신 {len(stats['written'])}개: {', '.join(stats['written'])}")
    if stats.get("skipped"):
        print(f"[build_site] OG 이미지 건너뜀 {stats['skipped']}개 (Pillow 또는 한글 폰트 없음)")
    for f in stats.get("failed") or []:
        print(f"[warn] OG 이미지 실패: {f}", file=sys.stderr)
    return stats


def sync_og_meta(posts: list[dict]) -> int:
    """OG PNG 가 있는데 글 <head> 에 og:image 메타가 빠져 있으면 채워 넣는다.

    GitHub Actions 에서 Pillow 없이 발행된 글(og:image 메타 없음)을, Pillow 가 있는 환경에서
    build_site.py 를 돌려 PNG 를 만든 뒤 메타 태그까지 맞춰 주기 위한 단계다(멱등).
    """
    try:
        import apply_upgrades as au
    except Exception:
        return 0
    changed = 0
    for p in posts:
        slug = p.get("slug")
        if not slug:
            continue
        path = lib.POSTS_DIR / f"{slug}.html"
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        new_text = au.sync_head(text, p)
        if new_text != text:
            _write(path, new_text)
            changed += 1
    return changed


def main() -> int:
    posts = lib.load_posts()
    write_blog_index(posts)
    update_index_latest(posts)
    write_sitemap(posts)
    write_robots()
    write_feed(posts)
    ads = apply_adsense()
    ga4_updated, gsc_updated, naver_updated = apply_analytics()
    og_stats = ensure_og_images(posts)
    heads = sync_og_meta(posts)
    print(f"[build_site] posts={len(posts)} blog=blog/index.html sitemap=sitemap.xml robots=robots.txt feed=feed.xml adsense_updated={ads} ga4_updated={ga4_updated} gsc_updated={gsc_updated} naver_updated={naver_updated} og_written={len(og_stats.get('written') or [])} og_meta_updated={heads}")
    commit_and_push_if_ci()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
