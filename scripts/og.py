#!/usr/bin/env python3
"""차계산랩 대표 OG 이미지(1200×630 PNG) 결정론적 생성기.

- 외부 유료 API·헤드리스 브라우저 없이 Pillow + 로컬 한글 폰트(Noto Sans CJK KR 등)로 그린다.
- 같은 글·배지 입력이면 항상 같은 PNG 바이트가 나온다(결정론적).
- Pillow 나 한글 폰트가 없는 환경(GitHub Actions 등)에서는 예외 없이 조용히 건너뛴다(skip).
- 글 페이지의 og:image / twitter:image 메타 태그는 assets/og/{slug}.png 가 실제로 있을 때만 붙는다.

사용 예
  python scripts/og.py                 # 없는/바뀐 OG 이미지 생성·갱신
  python scripts/og.py --check         # 누락·불일치만 확인(있으면 exit 1)
  python scripts/og.py --slug some-slug --force
"""
from __future__ import annotations

import argparse
import functools
import io
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import site_lib as lib  # noqa: E402
import upgrades  # noqa: E402

OG_DIR = lib.ROOT / "assets" / "og"
OG_W, OG_H = 1200, 630

INK = "#0f172a"
INK2 = "#334155"
MUTED = "#64748b"
LINE = "#cbd5e1"
ACCENT = "#2563eb"
ACCENT_STRONG = "#1d4ed8"
ACCENT_LINE = "#bfdbfe"
ACCENT_SOFT = "#eff6ff"
SURFACE = "#ffffff"

FONT_CANDIDATES = [
    os.environ.get("OG_FONT_PATH", ""),
    "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJKkr-Regular.otf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansKR-Regular.ttf",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "/usr/share/fonts/truetype/nanum/NanumBarunGothic.ttf",
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
    "C:/Windows/Fonts/malgun.ttf",
]

UPGRADE_SPEC_PATH = lib.DATA_DIR / "post_upgrades.json"


def og_path(slug: str) -> Path:
    return OG_DIR / f"{slug}.png"


def _find_font() -> str | None:
    for p in FONT_CANDIDATES:
        if p and Path(p).is_file():
            return p
    return None


def available() -> bool:
    if _find_font() is None:
        return False
    try:
        import PIL  # noqa: F401
    except Exception:
        return False
    return True


@functools.lru_cache(maxsize=64)
def _font(path: str, size: int):
    from PIL import ImageFont
    return ImageFont.truetype(path, size)


def _safe(value, maxlen: int) -> str:
    s = re.sub(r"\s+", " ", str(value or "")).strip()
    s = "".join(ch for ch in s if ord(ch) >= 32)
    return s[:maxlen]


def _wrap_pil(font, text: str, max_w: float) -> list[str]:
    """공백 기준 줄바꿈. 한 단어가 max_w보다 길면 글자 단위로 나눈다."""
    s = _safe(text, 200)
    words = [w for w in s.split(" ") if w]
    if not words:
        return []
    lines: list[str] = []
    cur = ""
    for word in words:
        cand = f"{cur} {word}" if cur else word
        if font.getlength(cand) <= max_w:
            cur = cand
            continue
        if cur:
            lines.append(cur)
            cur = ""
        if font.getlength(word) <= max_w:
            cur = word
            continue
        piece = ""
        for ch in word:
            if piece and font.getlength(piece + ch) > max_w:
                lines.append(piece)
                piece = ch
            else:
                piece += ch
        cur = piece
    if cur:
        lines.append(cur)
    return lines


def _post_upgrades() -> dict:
    try:
        data = json.loads(UPGRADE_SPEC_PATH.read_text(encoding="utf-8"))
        posts = data.get("posts")
        return posts if isinstance(posts, dict) else {}
    except Exception:
        return {}


def badge_for(post: dict, upgrade_posts: dict | None = None) -> dict:
    """OG 이미지에 넣을 핵심 숫자 배지 1개를 고른다."""
    slug = post.get("slug", "")
    upgrades_map = _post_upgrades() if upgrade_posts is None else upgrade_posts
    entry = upgrades_map.get(slug) or {}
    badge = entry.get("og_badge")
    if not isinstance(badge, dict):
        tldr = entry.get("tldr")
        clean_tldr, _errs = upgrades.validate_tldr(tldr) if isinstance(tldr, dict) else (None, [])
        badge = upgrades.tldr_badge(clean_tldr) or None
    if not isinstance(badge, dict):
        badge = post.get("og_badge") if isinstance(post.get("og_badge"), dict) else None
    if badge and badge.get("value"):
        return {"label": _safe(badge.get("label", "핵심 숫자"), 24), "value": _safe(badge.get("value"), 24)}
    return {"label": "2027년 기준", "value": _safe(post.get("category") or "차계산랩 가이드", 20)}


def render_png(post: dict, badge: dict | None = None) -> bytes | None:
    """글 하나의 1200×630 OG PNG 바이트. Pillow/폰트가 없으면 None."""
    try:
        from PIL import Image, ImageDraw
    except Exception:
        return None
    font_path = _find_font()
    if not font_path:
        return None

    title = _safe(post.get("title", ""), 90) or lib.SITE_NAME
    category = _safe(post.get("category", "가이드"), 14) or "가이드"
    badge = badge or badge_for(post)

    img = Image.new("RGB", (OG_W, OG_H), "#f6f8fb")
    draw = ImageDraw.Draw(img)

    # 1) 배경: 위→아래 옅은 그라데이션
    top = (246, 248, 251)
    bottom = (232, 240, 255)
    for y in range(OG_H):
        t = y / (OG_H - 1)
        col = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
        draw.line([(0, y), (OG_W, y)], fill=col)

    # 2) 장식 원(오른쪽 위·아래 옅은 블루)
    draw.ellipse((905, -190, 1370, 275), fill="#e4eeff")
    draw.ellipse((1080, 360, 1340, 620), fill="#dbeafe")

    # 3) 상단 브랜드 + 카테고리 태그
    draw.rounded_rectangle((64, 56, 120, 112), radius=14, fill=ACCENT)
    f_mark = _font(font_path, 28)
    draw.text((92, 84), "차", font=f_mark, fill="#ffffff", anchor="mm", stroke_width=1, stroke_fill="#ffffff")
    f_brand = _font(font_path, 34)
    draw.text((136, 96), lib.SITE_NAME, font=f_brand, fill=INK, anchor="ls", stroke_width=1, stroke_fill=INK)

    f_cat = _font(font_path, 26)
    cat_w = f_cat.getlength(category) + 6
    pill_w = int(max(96, cat_w + 44))
    pill_h = 52
    pill_x = OG_W - 64 - pill_w
    pill_y = 58
    draw.rounded_rectangle((pill_x, pill_y, pill_x + pill_w, pill_y + pill_h), radius=26,
                           fill=SURFACE, outline=ACCENT_LINE, width=2)
    draw.text((pill_x + pill_w / 2, pill_y + pill_h / 2 - 1), category, font=f_cat, fill=ACCENT_STRONG,
              anchor="mm", stroke_width=1, stroke_fill=ACCENT_STRONG)

    # 4) 큰 한글 제목 — 영역(약 176~410) 안에 최대 3줄로 들어오는 가장 큰 크기 선택
    title_max_w = OG_W - 64 * 2 - 8
    chosen = None
    for size in (70, 64, 58, 52, 47, 42):
        f_t = _font(font_path, size)
        lines = _wrap_pil(f_t, title, title_max_w)
        line_h = int(round(size * 1.22))
        if len(lines) <= 3 and len(lines) * line_h <= 232:
            chosen = (size, f_t, lines, line_h)
            break
    if chosen is None:
        size = 42
        f_t = _font(font_path, size)
        lines = _wrap_pil(f_t, title, title_max_w)[:3]
        if lines and len("".join(lines)) < len(title.replace(" ", "")):
            lines[-1] = lines[-1][:-1] + "…"
        chosen = (size, f_t, lines, int(round(size * 1.22)))
    size, f_title, title_lines, line_h = chosen
    stroke = 2 if size >= 52 else 1
    y_start = 176
    for i, line in enumerate(title_lines):
        baseline = y_start + size + i * line_h
        draw.text((64, baseline), line, font=f_title, fill=INK, anchor="ls",
                  stroke_width=stroke, stroke_fill=INK)

    # 5) 핵심 숫자 배지 카드
    b_label = _safe(badge.get("label", ""), 24) or "핵심 숫자"
    b_value = _safe(badge.get("value", ""), 24) or category
    f_bl = _font(font_path, 25)
    v_size = 44
    f_bv = _font(font_path, v_size)
    while v_size > 30 and f_bv.getlength(b_value) > 720:
        v_size -= 2
        f_bv = _font(font_path, v_size)
    card_x, card_y, card_h = 64, 438, 94
    card_w = int(min(860, max(360, max(f_bl.getlength(b_label), f_bv.getlength(b_value)) + 76)))
    draw.rounded_rectangle((card_x, card_y, card_x + card_w, card_y + card_h), radius=18,
                           fill=SURFACE, outline=ACCENT_LINE, width=2)
    draw.rounded_rectangle((card_x + 16, card_y + 22, card_x + 23, card_y + card_h - 22), radius=3, fill=ACCENT)
    draw.text((card_x + 40, card_y + 38), b_label, font=f_bl, fill=MUTED, anchor="ls")
    draw.text((card_x + 40, card_y + 82), b_value, font=f_bv, fill=ACCENT_STRONG, anchor="ls",
              stroke_width=1, stroke_fill=ACCENT_STRONG)

    # 6) 하단 브랜딩
    draw.line([(64, 560), (OG_W - 64, 560)], fill=LINE, width=2)
    draw.rounded_rectangle((64, 580, 92, 608), radius=7, fill=ACCENT)
    f_fmark = _font(font_path, 15)
    draw.text((78, 593), "차", font=f_fmark, fill="#ffffff", anchor="mm")
    f_fbrand = _font(font_path, 23)
    draw.text((102, 603), lib.SITE_NAME, font=f_fbrand, fill=INK2, anchor="ls", stroke_width=1, stroke_fill=INK2)
    url = re.sub(r"^https?://", "", lib.BASE_URL).rstrip("/")
    f_url = _font(font_path, 20)
    draw.text((OG_W - 64, 602), url, font=f_url, fill=MUTED, anchor="rs")

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def ensure_post_image(post: dict, force: bool = False) -> Path | None:
    """글 하나의 OG PNG 를 보장한다. Pillow/폰트가 없으면 None(조용히 건너뜀)."""
    png = render_png(post, badge_for(post))
    if png is None:
        return None
    path = og_path(post["slug"])
    if path.exists() and not force and path.read_bytes() == png:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)
    return path


def generate_for_post(post: dict, force: bool = False) -> tuple[str, str]:
    """글 하나 처리 → ('written'|'unchanged'|'skipped'|'failed', 메시지)."""
    slug = post.get("slug", "")
    if not slug:
        return "failed", "slug 없음"
    png = render_png(post)
    if png is None:
        return "skipped", "Pillow 또는 한글 폰트 없음 — OG 이미지 생성을 건너뜁니다"
    path = og_path(slug)
    if path.exists() and not force:
        existing = path.read_bytes()
        if existing == png:
            return "unchanged", "이미 최신"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_bytes() == png:
        return "unchanged", "이미 최신"
    path.write_bytes(png)
    return "written", f"{len(png):,} bytes"


def ensure_all(posts: list[dict], force: bool = False) -> dict:
    """모든 글의 OG 이미지를 보장한다(없거나 바뀐 것만 기록). 실패해도 예외를 던지지 않는다."""
    stats = {"written": [], "unchanged": 0, "skipped": 0, "failed": []}
    upgrade_posts = _post_upgrades()
    for post in posts:
        try:
            png = render_png(post, badge_for(post, upgrade_posts))
            if png is None:
                stats["skipped"] += 1
                continue
            slug = post["slug"]
            path = og_path(slug)
            if path.exists() and path.read_bytes() == png:
                stats["unchanged"] += 1
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(png)
            stats["written"].append(slug)
        except Exception as e:  # 절대 빌드·발행을 막지 않는다
            stats["failed"].append(f"{post.get('slug', '?')}: {e}")
    return stats


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="차계산랩 OG 이미지(1200×630 PNG) 생성")
    parser.add_argument("--check", action="store_true", help="파일을 쓰지 않고 누락·불일치만 확인")
    parser.add_argument("--force", action="store_true", help="같은 바이트여도 다시 쓰기")
    parser.add_argument("--slug", help="특정 슬러그 하나만 처리")
    args = parser.parse_args(argv)

    posts = lib.load_posts()
    if args.slug:
        posts = [p for p in posts if p.get("slug") == args.slug]
        if not posts:
            print(f"[og] data/posts.json 에 '{args.slug}' 가 없습니다", file=sys.stderr)
            return 2

    if not available():
        print("[og] Pillow 또는 한글 폰트가 없어 OG 이미지 생성을 건너뜁니다.")
        return 0

    upgrade_posts = _post_upgrades()
    changed: list[str] = []
    unchanged = 0
    failed: list[str] = []
    for post in posts:
        slug = post["slug"]
        try:
            png = render_png(post, badge_for(post, upgrade_posts))
            path = og_path(slug)
            same = path.exists() and path.read_bytes() == png
            if args.check:
                if not same:
                    changed.append(slug)
            else:
                if same and not args.force:
                    unchanged += 1
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(png)
                changed.append(slug)
        except Exception as e:
            failed.append(f"{slug}: {e}")

    for f in failed:
        print(f"[error] {f}", file=sys.stderr)
    if args.check:
        print(f"[og --check] 누락·변경 필요 {len(changed)}개, 최신 {len(posts) - len(changed) - len(failed)}개, 실패 {len(failed)}개")
        if changed:
            print("  변경 필요: " + ", ".join(changed))
    else:
        print(f"[og] 생성·갱신 {len(changed)}개, 변경 없음 {unchanged}개, 실패 {len(failed)}개")
        for s in changed:
            p = og_path(s)
            print(f"  + assets/og/{s}.png ({p.stat().st_size:,} bytes)")
    return 1 if failed or (args.check and changed) else 0


if __name__ == "__main__":
    raise SystemExit(main())
