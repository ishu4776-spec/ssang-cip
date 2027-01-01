#!/usr/bin/env python3
"""data/post_upgrades.json 의 업그레이드 컴포넌트(핵심 결론 카드·OX 카드·인라인 미니 계산기·
보조 도식)를 기존 글 posts/{slug}.html 본문에 삽입한다.

- 모든 스펙은 upgrades / visuals 의 validate_* 로 검증하고, 카드·도식에 쓰인 숫자가
  그 글 본문(도식·주입 컴포넌트 제외)에 실제로 있는지 대조한다(지어낸 수치·오타 방지).
- 이 스크립트가 넣은 블록(<!-- UPGRADE:… --> 주석과 보조 도식)을 먼저 모두 걷어낸 뒤
  다시 넣으므로, 여러 번 실행해도 결과가 같은 멱등 스크립트다.
- 기존 본문 텍스트·표·링크와 기본 도식(apply_visuals.py 담당)은 건드리지 않는다.

사용 예
  python scripts/apply_upgrades.py            # 10편에 반영
  python scripts/apply_upgrades.py --check    # 반영돼야 할 변경이 남았는지 확인(없으면 0)
  python scripts/apply_upgrades.py --slug ev-car-tax-flat-130000
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import site_lib as lib  # noqa: E402
import visuals  # noqa: E402
import upgrades  # noqa: E402

SPEC_PATH = lib.DATA_DIR / "post_upgrades.json"
ARTICLE_RE = re.compile(r'(<article class="card article-body">\n)(.*?)(\n    </article>)', re.DOTALL)
OG_LOCALE_LINE = '  <meta property="og:locale" content="ko_KR">\n'
OG_BLOCK_RE = re.compile(r'  <meta property="og:image"[\s\S]*?<meta name="twitter:image"[^>]*>\n?')
CALC_SCRIPT_TAG = '  <script defer src="../assets/calculators.js"></script>\n'


def og_meta_block(post: dict) -> str:
    """site_lib.render_post_page 와 같은 형식의 OG/Twitter 메타 블록."""
    slug = post["slug"]
    title = post.get("title", "")
    summary = post.get("summary", "")
    og_url = f"{lib.BASE_URL}/assets/og/{slug}.png"
    esc_title = lib.html.escape(title, quote=True)
    esc_summary = lib.html.escape(summary, quote=True)
    return (
        f'  <meta property="og:image" content="{og_url}">\n'
        '  <meta property="og:image:width" content="1200">\n'
        '  <meta property="og:image:height" content="630">\n'
        f'  <meta property="og:image:alt" content="{esc_title}">\n'
        '  <meta name="twitter:card" content="summary_large_image">\n'
        f'  <meta name="twitter:title" content="{esc_title}">\n'
        f'  <meta name="twitter:description" content="{esc_summary}">\n'
        f'  <meta name="twitter:image" content="{og_url}">\n'
    )


def sync_head(text: str, post: dict) -> str:
    """글 <head> 에 OG 이미지 메타와 인라인 계산기 스크립트를 멱등하게 반영한다."""
    slug = post["slug"]
    out = OG_BLOCK_RE.sub("", text, count=1)
    og_file = lib.ROOT / "assets" / "og" / f"{slug}.png"
    if og_file.exists() and OG_LOCALE_LINE in out:
        out = out.replace(OG_LOCALE_LINE, OG_LOCALE_LINE + og_meta_block(post), 1)
    if 'src="../assets/calculators.js"' not in out:
        css_line = '  <link rel="stylesheet" href="../assets/style.css">\n'
        if css_line in out:
            out = out.replace(css_line, css_line + CALC_SCRIPT_TAG, 1)
    return out



def load_specs() -> dict:
    if not SPEC_PATH.exists():
        return {"posts": {}}
    with SPEC_PATH.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or not isinstance(data.get("posts"), dict):
        raise ValueError("data/post_upgrades.json 형식이 올바르지 않습니다")
    return data


def build_body(slug: str, entry: dict, body: str) -> tuple[str | None, list[str]]:
    """(새 본문, 문제 목록). 문제가 있으면 새 본문은 None."""
    problems: list[str] = []
    base = upgrades.strip_injected(body)
    plain = lib.strip_tags(visuals.strip_figures(base))

    tldr = None
    if entry.get("tldr") is not None:
        tldr, errs = upgrades.validate_tldr(entry.get("tldr"))
        if not tldr:
            problems.extend(f"tldr: {e}" for e in errs)
        else:
            missing = upgrades.check_text_numbers(upgrades.tldr_texts(tldr), plain)
            if missing:
                problems.append(f"tldr에 본문에 없는 숫자: {', '.join(missing)}")

    myths = None
    if entry.get("myths") is not None:
        myths, errs = upgrades.validate_myths(entry.get("myths"))
        if not myths:
            problems.extend(f"myths: {e}" for e in errs)
        else:
            missing = upgrades.check_text_numbers(upgrades.myths_texts(myths), plain)
            if missing:
                problems.append(f"myths에 본문에 없는 숫자: {', '.join(missing)}")

    calc = None
    if entry.get("calculator") is not None:
        calc, errs = upgrades.validate_calculator(entry.get("calculator"))
        if not calc:
            problems.extend(f"calculator: {e}" for e in errs)

    sec = None
    if entry.get("secondary_visual") is not None:
        sec, errs = visuals.validate_visual(entry.get("secondary_visual"))
        if not sec:
            problems.extend(f"secondary_visual: {e}" for e in errs)
        elif sec["type"] not in visuals.SECONDARY_VISUAL_TYPES:
            problems.append(f"secondary_visual.type은 {', '.join(visuals.SECONDARY_VISUAL_TYPES)} 중 하나여야 합니다: {sec['type']}")
            sec = None
        else:
            missing = visuals.check_numbers(sec, plain)
            if missing:
                problems.append(f"secondary_visual에 본문에 없는 숫자: {', '.join(missing)}")

    if problems:
        return None, problems

    out = base
    insert = entry.get("insert") or {}

    if myths:
        marker = insert.get("ox_before", "")
        new = upgrades.insert_block_before(out, marker, upgrades.render_ox_html(myths))
        if new is None:
            problems.append(f"OX 카드 삽입 위치(ox_before)를 찾지 못했습니다: {marker[:60]!r}")
        else:
            out = new

    if sec:
        marker = insert.get("secondary_before", "")
        new = upgrades.insert_block_before(out, marker, visuals.figure_html(sec, secondary=True))
        if new is None:
            problems.append(f"보조 도식 삽입 위치(secondary_before)를 찾지 못했습니다: {marker[:60]!r}")
        else:
            out = new

    if calc:
        marker = insert.get("calc_before", "")
        new = upgrades.insert_block_before(out, marker, upgrades.render_calc_html(calc))
        if new is None:
            problems.append(f"계산기 삽입 위치(calc_before)를 찾지 못했습니다: {marker[:60]!r}")
        else:
            out = new

    if tldr:
        out = upgrades.insert_block_top(out, upgrades.render_tldr_html(tldr))

    if problems:
        return None, problems
    return out, []


def apply_one(slug: str, entry: dict, post: dict | None = None) -> tuple[bool, list[str]]:
    path = lib.POSTS_DIR / f"{slug}.html"
    if not path.exists():
        return False, [f"posts/{slug}.html 파일이 없습니다"]
    text = path.read_text(encoding="utf-8")
    m = ARTICLE_RE.search(text)
    if not m:
        return False, [f"posts/{slug}.html 에서 article 본문 영역을 찾지 못했습니다"]
    new_body, problems = build_body(slug, entry, m.group(2))
    if problems:
        return False, problems
    new_text = text[:m.start(2)] + new_body + text[m.end(2):]
    if post is not None:
        new_text = sync_head(new_text, post)
    if new_text == text:
        return False, []
    path.write_text(new_text, encoding="utf-8")
    return True, []


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="기존 글에 핵심 결론·OX 카드·인라인 계산기·보조 도식 반영")
    parser.add_argument("--check", action="store_true", help="파일을 쓰지 않고, 변경이 필요한 글만 확인")
    parser.add_argument("--slug", help="특정 슬러그 하나만 처리")
    args = parser.parse_args(argv)

    specs = load_specs()["posts"]
    slugs = [args.slug] if args.slug else list(specs.keys())
    if args.slug and args.slug not in specs:
        print(f"[apply_upgrades] data/post_upgrades.json 에 '{args.slug}' 스펙이 없습니다", file=sys.stderr)
        return 2

    changed: list[str] = []
    unchanged = 0
    problems: list[str] = []
    post_map = {p.get("slug"): p for p in lib.load_posts()}
    for slug in slugs:
        path = lib.POSTS_DIR / f"{slug}.html"
        if not path.exists():
            problems.append(f"{slug}: posts/{slug}.html 파일이 없습니다")
            continue
        text = path.read_text(encoding="utf-8")
        m = ARTICLE_RE.search(text)
        if not m:
            problems.append(f"{slug}: article 본문 영역을 찾지 못했습니다")
            continue
        new_body, errs = build_body(slug, specs[slug], m.group(2))
        if errs:
            problems.extend(f"{slug}: {e}" for e in errs)
            continue
        post = post_map.get(slug)
        if args.check:
            candidate = text[:m.start(2)] + new_body + text[m.end(2):]
            if post is not None:
                candidate = sync_head(candidate, post)
            if candidate != text:
                changed.append(slug)
            else:
                unchanged += 1
        else:
            new_text = text[:m.start(2)] + new_body + text[m.end(2):]
            if post is not None:
                new_text = sync_head(new_text, post)
            if new_text != text:
                path.write_text(new_text, encoding="utf-8")
                changed.append(slug)
            else:
                unchanged += 1

    for p in problems:
        print(f"[error] {p}", file=sys.stderr)
    if args.check:
        print(f"[apply_upgrades --check] 변경 필요 {len(changed)}편, 최신 {unchanged}편, 문제 {len(problems)}건")
        if changed:
            print("  변경 필요: " + ", ".join(changed))
    else:
        print(f"[apply_upgrades] 반영 {len(changed)}편, 변경 없음 {unchanged}편, 문제 {len(problems)}건")
        for s in changed:
            print(f"  + posts/{s}.html")
    return 1 if problems or (args.check and changed) else 0


if __name__ == "__main__":
    raise SystemExit(main())
