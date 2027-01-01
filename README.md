# 차계산랩 — 2027 자동차세 연납·취득세·신차 할부 계산기 & 자동 가이드 블로그

- **사이트 주소**: https://ishu4776-spec.github.io/ssang-cip/
- **저장소**: https://github.com/ishu4776-spec/ssang-cip (Public · GitHub Pages 무료 호스팅)
- **운영 방식**: 정적 사이트 + GitHub Actions가 하루 2번(KST 09:00 / 18:00) Claude Haiku로 글을 작성·자체 검토·발행
- **배포**: GitHub Pages는 `gh-pages` 브랜치에서 배포됨. Actions 안에서 `scripts/build_site.py`가 끝날 때 변경분을 커밋해 `main`과 `gh-pages`에 함께 푸시하므로 새 글이 바로 라이브에 올라감 (로컬 실행 시에는 아무 것도 커밋하지 않음)

---

## 1. 무엇이 들어 있나요

| 경로 | 내용 |
| --- | --- |
| `index.html` | 메인. 계산기 3종(자동차세 연납 · 취득세 · 신차 할부) + 최신 글 영역(빌드 스크립트가 자동 갱신) |
| `assets/calculators.js` | 3개 계산기 로직 (외부 라이브러리 없음, 브라우저에서만 계산) |
| `assets/style.css`, `assets/blog.js` | 공통 스타일 · 블로그 카테고리 필터 |
| `blog/index.html` | 전체 글 목록 (빌드 스크립트가 자동 생성) |
| `posts/*.html` | 글별 정적 페이지 (title·description·OG·JSON-LD Article/FAQ·계산기 CTA·면책 포함) |
| `about.html`, `privacy.html`, `contact.html` | 소개 · 개인정보처리방침(AdSense 쿠키 안내 포함) · 문의 |
| `sitemap.xml`, `robots.txt`, `feed.xml` | 빌드 스크립트가 자동 재생성 |
| `data/topics.json` | 발행 대기 주제 큐 (초기 48개, 시드 2편 발행 완료) |
| `data/posts.json` | 발행된 글 메타데이터 인덱스 |
| `data/facts_2027.md` | **사실 확인 시트** — 글 작성·QA가 참고하는 2027년 법령·수치 (기준일 2026-12-29) |
| `scripts/generate_post.py` | 주제 선택 → (필요 시 리필) → Claude 작성 → 자동 QA → 발행/스킵 |
| `scripts/build_site.py` | 블로그 목록 · 최신 글 · sitemap · robots · feed · AdSense/GA4/서치콘솔/네이버 서치어드바이저 코드 자리 갱신 |
| `scripts/site_lib.py` | 공통 렌더링/HTML 정리(허용 태그만 남김)/입출력 |
| `.github/workflows/auto-post.yml` | 하루 2편 자동 발행 워크플로 |
| `.github/workflows/build-site.yml` | 사이트만 다시 빌드 (AdSense 코드 반영 등) |

---

## 2. 자동 발행은 이렇게 돌아갑니다

1. `data/topics.json`에서 미발행 주제 1개 선택
2. **Claude Haiku(`claude-haiku-5-5`) 1차 호출** — 제목·요약·본문 HTML·FAQ를 JSON으로 작성 (공백 제외 1,600~2,200자 목표, 최소 1,400자·최대 3,000자)
3. **같은 모델 2차 호출(QA)** — 제목 중복, 과장·허위 수치, 형식, 분량, 광고성 어투를 검사해 `pass` / `score` / `issues` 반환. 사실 시트의 세율·공식에서 산술적으로 정확히 도출된 계산값·반올림/절사 예시·근사 공제율 표기는 통과시키고, 실제 사실·산술 오류만 엄격히 감점합니다.
   - 작성 프롬프트에 QA 루브릭과 같은 체크리스트(분량·brief 핵심 항목·계산 정확성·표/목록·링크 1회·면책 문단 없음)를 넣어 첫 초안부터 70점 이상을 노립니다.
4. `pass=true`이고 `score≥70`이면 `posts/{slug}.html` 저장 → `data/posts.json` 갱신 → 주제 `published: true`
   - 통과하지 못하면 발행하지 않고 그 주제를 `skipped`로 표시한 뒤 종료 코드 0으로 스킵(다음 주제로 넘어감)
5. `scripts/build_site.py`가 블로그 목록·최신 글·sitemap·feed 갱신 → 변경이 있으면 `github-actions[bot]` 이름으로 커밋·푸시

### 주제 자동 리필 규칙
- 실행할 때 미발행 주제가 **5개 미만**이면 글 작성 전에 Claude Haiku로 **새 주제 15~20개**를 1회 생성해 `data/topics.json`에 추가합니다.
- 이때 기존 글(`data/posts.json`의 제목·슬러그)과 기존 주제(제목·슬러그·키워드)를 함께 넘겨, 정규화 제목 일치·슬러그 일치·키워드/제목 토큰 유사도(65% 이상)로 걸러낸 중복 없는 주제만 `published: false`, `source: "auto-refill"`, `added_at: YYYY-MM-DD`로 저장합니다.
- 리필이 실패해도 기존 주제로 발행을 계속 진행합니다.

### 인라인 SVG 도식 자동 생성 (`scripts/visuals.py`)
- 글 상단에 핵심 숫자를 한눈에 보여 주는 **인라인 SVG 도식**(`<figure class="visual-figure">`)을 1개 넣습니다. 외부 이미지 API·추가 유료 호출은 쓰지 않고, Python 결정론적 렌더러가 구조화 데이터(`visual` JSON)만 받아 SVG로 그립니다(LLM이 원시 SVG를 쓰지 않음, 모든 텍스트 이스케이프).
- 지원 유형 4종: `bar_compare`(가로 막대 비교), `vertical_bars`(세로 막대), `steps_flow`(세로 단계 카드 흐름도), `breakdown`(계산 분해 카드).
- 발행 시 흐름: 작성 JSON의 선택 필드 `visual`이 있으면 스키마 검증(글자 수·개수 제한, 꺾쇠 `<` `>` 금지) → 도식에 쓰인 모든 숫자가 본문에 실제로 있는지 `check_numbers`로 대조 → 통과하면 본문 첫 문단 뒤에 삽입. 없거나 무효·숫자 불일치면 본문의 표(숫자 열)나 `<ol>`에서 결정론적으로 뽑은 자동 도식으로 폴백하므로 발행이 중단되지 않습니다.
- 기존 글 반영: `python scripts/apply_visuals.py` (스펙은 `data/post_visuals.json`, `insert_before` 위치 앞에 멱등 삽입). `--check`로 반영 상태 확인.
- 오프라인 테스트: `python scripts/test_visuals.py` (실제 Claude API 호출 없음).

---

## 3. 아이패드에서 하는 관리 (처음 한 번 · 필요할 때만)

### ✅ Secrets 확인 (처음 한 번)
`Settings → Secrets and variables → Actions → Repository secrets`에 **`ANTHROPIC_API_KEY`**가 있어야 합니다.
- 값은 절대 코드·README·이슈에 적지 말고 GitHub Secret에만 넣으세요.
- 키를 바꾸려면 같은 화면에서 이름 클릭 → Update.
- (선택) 모델을 바꾸고 싶으면 `Settings → Variables` 또는 워크플로의 `ANTHROPIC_MODEL` 값만 바꾸면 됩니다. 기본값 `claude-haiku-5-5`.

### ✅ 바로 글 1편 올려 보기 (수동 실행)
`Actions → Auto Post → Run workflow` → `Run workflow` 버튼.
- 실행이 끝나면 로그에서 `[ok] QA 통과 …`(`[publish]`) 또는 `[skip] …`를 확인하세요.
- 실패(빨간 X) 시 로그 마지막의 `[error]` 줄을 보면 이유가 나옵니다.
  - `401` → API 키 오류, `400 … credit` → Anthropic Console 크레딧 부족, `404` → 모델 ID 확인.

### ✅ 발행 주기 바꾸기
`.github/workflows/auto-post.yml`의 `cron` 한 줄만 수정합니다 (UTC 기준).
- 현재 `'0 0,9 * * *'` = KST 09:00 · 18:00
- 하루 1편(KST 09:00): `'0 0 * * *'`
- 하루 3편(KST 09·13·18시): `'0 0,4,9 * * *'`
- 하루 4편(6시간 간격): `'0 0,6,12,18 * * *'`

### ✅ 주제 추가·관리
`data/topics.json`을 열어 `topics` 배열 끝에 같은 형식으로 추가하면 다음 실행부터 순서대로 사용됩니다.
(`published: true` 또는 `skipped: true`인 주제는 건너뜁니다. 새 주제는 `published: false`로 두세요.)

### ✅ 사실 시트 고치기 (법령이 바뀌었을 때)
`data/facts_2027.md`의 수치를 고치면 이후 작성·QA가 그 내용을 기준으로 씁니다. 계산기 로직(`assets/calculators.js`)과 화면 문구도 함께 확인하세요.

---

## 4. 비용 참고 (2026-12-29 기준)

- **Claude Haiku 5.5 (`claude-haiku-5-5`)**: 입력 $0.10 / 출력 $0.50 per 1M tokens (프롬프트 100K 이하).
  - 하루 2편(월 60편)이면 작성 1회+QA 1회 기준 **월 $0.2~0.5(약 300~700원)** 수준으로, 이전에 안내한 Haiku 4.5 기준(월 1,500~2,700원)보다 훨씬 저렴합니다.
  - 간헐적 주제 리필 호출은 몇 달에 한 번 수준이라 비용 영향이 거의 없습니다.
- **무료 Gemini로 바꾸고 싶다면**: `scripts/generate_post.py`의 `call_claude()`(요청)와 `extract_text()`(응답 파싱)만 교체하면 됩니다.
  - 엔드포인트: `https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent`, 헤더 `x-goog-api-key: ${{ secrets.GEMINI_API_KEY }}`
  - 나머지(주제 선택·리필·중복 제거·QA·발행)는 그대로 재사용할 수 있습니다. Gemini는 `temperature: 0`, Anthropic은 `temperature`를 보내지 않습니다(현재 API 버전은 샘플링 파라미터를 거부).

---

## 5. 나중에 연결할 것 (애드센스 · 문의 이메일 · 도메인)

### 애드센스 (승인 후)
- 현재는 **가짜 Publisher ID나 광고 코드가 전혀 들어 있지 않습니다.** 모든 페이지 `<head>`에 `<!-- ADSENSE_CODE_START --><!-- ADSENSE_CODE_END -->` 자리만 있습니다.
- 승인 뒤: 저장소에 **`data/adsense_client.txt`** 파일을 새로 만들어 `ca-pub-1234567890123456`처럼 **한 줄만** 적고 커밋 → `Build Site` 워크플로가 자동 실행되어 모든 페이지 `<head>`에 AdSense 스크립트가 삽입됩니다. (수동으로 하려면 `Actions → Build Site → Run workflow`)
- `ads.txt`는 도메인 루트(`ishu4776-spec.github.io/ads.txt`)에 있어야 해서 프로젝트 페이지에는 둘 수 없습니다. 커스텀 도메인을 붙인 뒤 루트 저장소나 도메인에 추가하세요.
- 광고 게재 전에 `privacy.html`의 3항 안내와 `about.html` 운영 문구를 한 번 더 확인해 주세요.

### GA4 · 구글 서치콘솔 · 네이버 서치어드바이저 (코드 자리 준비됨)
- 아직 **가짜 측정 ID·인증 값은 들어 있지 않습니다.** 모든 페이지 `<head>`의 `<!-- ADSENSE_CODE_END -->` 직후에 `<!-- GSC_VERIFY_START --><!-- GSC_VERIFY_END -->` · `<!-- NAVER_VERIFY_START --><!-- NAVER_VERIFY_END -->` · `<!-- GA4_CODE_START --><!-- GA4_CODE_END -->` 빈 자리가 있습니다.
- **GA4**: 저장소에 **`data/ga4_measurement_id.txt`** 파일을 만들어 `G-ABC123DEF4`처럼 측정 ID **한 줄만** 적고 커밋 → 다음 빌드(`build_site.py`) 때 모든 페이지에 gtag.js 스니펫이 삽입됩니다.
- **서치콘솔**: **`data/gsc_verification.txt`** 파일에 메타 태그의 `content` 값(토큰)만 **한 줄** 적고 커밋 → 모든 페이지에 `<meta name="google-site-verification" content="…">` 가 삽입됩니다.
- GA4를 붙일 때 `privacy.html`에 분석 쿠키(GA4) 안내 문구를 함께 추가하세요.
- **네이버 서치어드바이저**: **`data/naver_verification.txt`** 파일에 네이버가 준 `naver-site-verification` 메타 태그의 `content` 값(토큰)만 **한 줄** 적고 커밋 → 모든 페이지에 `<meta name="naver-site-verification" content="…">` 가 삽입됩니다.

### 문의 이메일
- 현재 문의는 `contact.html`의 **GitHub Issues** 링크로 받습니다(가짜 이메일을 넣지 않기 위해서입니다).
- 이메일을 공개하려면 `contact.html`의 `<!-- CONTACT_EMAIL_START -->` ~ `<!-- CONTACT_EMAIL_END -->` 사이를 `mailto:` 링크로 바꾸고, `privacy.html` 10항 문의처에도 같은 주소를 적으면 됩니다.

### 커스텀 도메인
1. `Settings → Pages → Custom domain`에 도메인 입력 → DNS 설정 → `Enforce HTTPS` 체크
2. `scripts/site_lib.py`의 `BASE_URL`을 새 주소로 바꾸고 `Actions → Build Site → Run workflow` (sitemap·canonical·OG가 새 주소로 재생성됨)

---

## 6. 로컬에서 확인하기 (PC에서 작업할 때)

```bash
python3 -m py_compile scripts/site_lib.py scripts/build_site.py scripts/generate_post.py
python3 scripts/build_site.py            # 사이트 재빌드
python3 scripts/generate_post.py --dry-run   # API 호출해 결과만 확인 (파일 저장 안 함)
```

- 계산기는 브라우저에서 `index.html`을 열면 바로 동작합니다.
- `data/facts_2027.md`의 기준일은 **2026-12-29**이며, 특히 **전기차 취득세 감면 한도(2027년 90만원)** 는 2026-12-29 국회 본회의 통과·공포 전 상태입니다. 공포 결과에 따라 계산기 문구·수치를 꼭 갱신하세요.
