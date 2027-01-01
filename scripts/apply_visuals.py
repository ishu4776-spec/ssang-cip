#!/usr/bin/env python3
"""data/post_visuals.json 의 도식 스펙을 기존 글 posts/{slug}.html 본문에 삽입한다.

- 스펙을 visuals.validate_visual 로 검증하고, 도식에 쓰인 숫자가 그 글 본문에 실제로 있는지
  check_numbers 로 대조한다(숫자 오타·지어낸 수치 방지).
- 이미 들어 있는 <figure class="visual-figure"> 는 지우고 insert_before 위치에 다시 넣으므로
  여러 번 실행해도 결과가 같은 멱등 스크립트다.
- 본문 텍스트·표·링크는 건드리지 않고 figure 조각만 추가한다.

사용 예
  python scripts/apply_visuals.py            # 10편에 반영
  python scripts/apply_visuals.py --check    # 반영돼야 할 변경이 남았는지 확인(없으면 0)
  python scripts/apply_visuals.py --slug ev-car-tax-flat-130000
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

SPEC_PATH = lib.DATA_DIR / "post_visuals.json"
ARTICLE_RE = re.compile(r'(<article class="card article-body">\n)(.*?)(\n    </article>)', re.DOTALL)


def load_specs() -> dict:
    if not SPEC_PATH.exists():
        return {"posts": {}}
    with SPEC_PATH.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or not isinstance(data.get("posts"), dict):
        raise ValueError("data/post_visuals.json 형식이 올바르지 않습니다")
    return data


def apply_one(slug: str, entry: dict) -> tuple[bool, list[str]]:
    """(변경 여부, 문제 목록). 문제가 있으면 파일을 쓰지 않는다."""
    path = lib.POSTS_DIR / f"{slug}.html"
    if not path.exists():
        return False, [f"posts/{slug}.html 파일이 없습니다"]
    text = path.read_text(encoding="utf-8")
    m = ARTICLE_RE.search(text)
    if not m:
        return False, [f"posts/{slug}.html 에서 article 본문 영역을 찾지 못했습니다"]

    body = m.group(2)
    plain = lib.strip_tags(visuals.strip_figures(body))
    visual = entry.get("visual")
    spec, errs = visuals.validate_visual(visual)
    if not spec:
        return False, [f"visual 스펙 무효: {'; '.join(errs)}"]
    missing = visuals.check_numbers(spec, plain)
    if missing:
        return False, [f"본문에 없는 숫자가 도식에 있습니다: {', '.join(missing)}"]

    figure = visuals.figure_html(spec)
    if not figure:
        return False, ["도식 렌더링 실패"]
    marker = entry.get("insert_before", "")
    try:
        new_body = visuals.insert_figure_before(body, marker, figure)
    except ValueError as e:
        return False, [str(e)]

    new_text = text[:m.start(2)] + new_body + text[m.end(2):]
    if new_text == text:
        return False, []
    path.write_text(new_text, encoding="utf-8")
    return True, []


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="기존 글에 인라인 SVG 도식 반영")
    parser.add_argument("--check", action="store_true", help="파일을 쓰지 않고, 변경이 필요한 글만 확인")
    parser.add_argument("--slug", help="특정 슬러그 하나만 처리")
    args = parser.parse_args(argv)

    specs = load_specs()["posts"]
    slugs = [args.slug] if args.slug else list(specs.keys())
    if args.slug and args.slug not in specs:
        print(f"[apply_visuals] data/post_visuals.json 에 '{args.slug}' 스펙이 없습니다", file=sys.stderr)
        return 2

    problems: list[str] = []
    changed: list[str] = []
    unchanged = 0
    for slug in slugs:
        entry = specs[slug]
        if args.check:
            # 쓰지 않고 비교만 한다
            before = (lib.POSTS_DIR / f"{slug}.html").read_text(encoding="utf-8") if (lib.POSTS_DIR / f"{slug}.html").exists() else ""
            tmp_ok, errs = _dry_run_compare(slug, entry, before)
            if errs:
                problems.extend(f"{slug}: {e}" for e in errs)
            elif tmp_ok:
                changed.append(slug)
            else:
                unchanged += 1
            continue
        did, errs = apply_one(slug, entry)
        if errs:
            problems.extend(f"{slug}: {e}" for e in errs)
        elif did:
            changed.append(slug)
        else:
            unchanged += 1

    for p in problems:
        print(f"[error] {p}", file=sys.stderr)
    if args.check:
        print(f"[apply_visuals --check] 변경 필요 {len(changed)}편, 최신 {unchanged}편, 문제 {len(problems)}건")
        if changed:
            print("  변경 필요: " + ", ".join(changed))
    else:
        print(f"[apply_visuals] 반영 {len(changed)}편, 변경 없음 {unchanged}편, 문제 {len(problems)}건")
        for s in changed:
            print(f"  + posts/{s}.html")
    return 1 if problems or (args.check and changed) else 0


def _dry_run_compare(slug: str, entry: dict, text: str) -> tuple[bool, list[str]]:
    """파일을 쓰지 않고 apply_one 과 같은 변환 결과를 비교한다."""
    m = ARTICLE_RE.search(text)
    if not m:
        return False, ["article 본문 영역을 찾지 못했습니다"]
    body = m.group(2)
    plain = lib.strip_tags(visuals.strip_figures(body))
    spec, errs = visuals.validate_visual(entry.get("visual"))
    if not spec:
        return False, [f"visual 스펙 무효: {'; '.join(errs)}"]
    missing = visuals.check_numbers(spec, plain)
    if missing:
        return False, [f"본문에 없는 숫자: {', '.join(missing)}"]
    figure = visuals.figure_html(spec)
    try:
        new_body = visuals.insert_figure_before(body, entry.get("insert_before", ""), figure)
    except ValueError as e:
        return False, [str(e)]
    return new_body != body, []


if __name__ == "__main__":
    raise SystemExit(main())
