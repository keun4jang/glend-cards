import asyncio
import os
import json
import re
import sys
from pathlib import Path
from playwright.async_api import async_playwright

BASE = Path(__file__).parent
TEMPLATE = (BASE / "templates" / "reel.html").resolve().as_uri()
LOGO = (BASE / "assets" / "logo.png").resolve().as_uri()

POST_INDEX = sys.argv[1] if len(sys.argv) > 1 else "1"
OUTPUT = BASE / "output" / f"reel{POST_INDEX}"
OUTPUT.mkdir(parents=True, exist_ok=True)

from content_io import load_content
content = load_content(f"reel_content_{POST_INDEX}.json")

FALLBACK = "https://images.pexels.com/photos/210607/pexels-photo-210607.jpeg"
# 화면 상단 고정 제목(짧게). title 없으면 topic 사용.
# 고정 제목은 textContent로 넣어서 <b>가 글자 그대로 보인다(10/30 "심장마비 <b>신호</b>") — 태그를 벗긴다.
TITLE = re.sub(r"<[^>]+>", "", content.get("title") or content.get("topic") or "").strip()


# 첫 장면에 깔 실제 기사 캡처(generate_reel.py가 찍어 둔 것). 없으면 예전처럼 사진 배경만.
_news = content.get("news") or {}
_news_file = Path(os.getenv("NEWS_CAPTURE_FILE") or (BASE / _news.get("capture", "_none_")))
NEWS_IMG = _news_file.resolve().as_uri() if _news_file.is_file() else ""
NEWS_SRC = re.sub(r"<[^>]+>", "", _news.get("source", "")).strip() if NEWS_IMG else ""


def strip_notes(text):
    t = re.sub(r'\s*\(\s*\d+\s*자\s*\)\s*$', '', (text or "").strip())
    return t.replace("**", "").replace("__", "")


def split_subtitle(text):
    """긴 자막을 앞·뒤 두 화면으로 나눈다(2026-12-31). 한 화면이 6초씩 멈춰 있었고 글씨도 작았다.
    <b>…</b>는 쪼개지 않는다. 돌려주는 값: [(글, 이 화면이 끝나는 지점 0~1)]"""
    toks = re.findall(r"\S*<b>.*?</b>\S*|\S+", text)
    plain = lambda t: re.sub(r"<[^>]+>", "", t)
    total = len(plain(text))
    if total <= 22 or len(toks) < 4:
        return [(text, 1.0)]
    best = None
    for i in range(2, len(toks) - 1):
        a = len(plain(" ".join(toks[:i])))
        score = abs(a / total - 0.5)
        if re.search(r"[,.!]$|(?:면|고|서|며|지만|는데|려면|다가|라도|니까|해|돼|때|후|뒤)$", plain(toks[i - 1])):
            score -= 0.20            # 말이 끊기는 자리에서 넘긴다
        if best is None or score < best[0]:
            best = (score, i, a / total)
    _, i, at = best
    return [(" ".join(toks[:i]), round(at, 3)), (" ".join(toks[i:]), 1.0)]


def cover_title_html(text):
    """커버 제목: 줄별로 글자 수 비례 폰트 축소 (한 줄 6자 기준 150px)"""
    spans = []
    lines = strip_notes(text).split("\n")
    # 줄마다 따로 줄이면 정작 중요한 "270만원" 줄이 더 작아졌다 — 가장 긴 줄에 맞춰 모두 같은 크기로(2026-12-31)
    n = max((len(re.sub(r'<[^>]+>', '', ln)) for ln in lines), default=1)
    size = 165 if n <= 7 else max(92, int(165 * 7 / n))
    for line in lines:
        spans.append(f'<span class="line" style="font-size:{size}px">{line}</span>')
    return "".join(spans)


async def render_cover(page):
    """썸네일 커버 — 카드뉴스 1장 스타일. cover 없으면 후킹 문장으로 폴백."""
    cover = content.get("cover") or {}
    c_title = cover.get("title") or TITLE
    bg = (content["scenes"][0].get("bg") if content.get("scenes") else None) or FALLBACK

    await page.goto(TEMPLATE)
    await page.evaluate("""([bg, titleHtml]) => new Promise((resolve) => {
        document.body.style.background = '#000';
        for (const id of ['overlay','brand-top','subtitle-wrap','hook','outro'])
            document.getElementById(id).style.display = 'none';
        const b = document.getElementById('bg');
        b.style.opacity = '1';
        b.style.backgroundImage = `url(${bg})`;
        const ov = document.createElement('div'); ov.className = 'cover-overlay';
        document.getElementById('card').appendChild(ov);
        const c = document.createElement('div'); c.className = 'cover';
        c.innerHTML = `<div class="cover-title">${titleHtml}</div>`;
        document.getElementById('card').appendChild(c);
        const im = new Image();
        const fin = () => resolve();
        im.onload = fin; im.onerror = fin; im.src = bg;
        setTimeout(fin, 12000);
    })""", [bg, cover_title_html(c_title)])
    await page.wait_for_timeout(500)
    await page.evaluate("document.fonts.ready")
    await page.wait_for_timeout(300)
    out = OUTPUT / "cover.png"
    await page.screenshot(path=str(out))
    print(f"saved: {out} (커버 썸네일)")


# 인스타 릴스 화면에서 메뉴·캡션·버튼에 가리는 영역. 글자가 들어가면 로그에 남긴다.
SAFE = {"top": 250, "bottom": 1920 - 420, "right": 1080 - 140}


async def check_safe(page, name):
    bad = await page.evaluate("""(s) => [...document.querySelectorAll('.brand-top,.reel-title span,.subtitle,.hook-text,.news-card,.outro-msg,.outro-cta')]
        .filter(e => e.offsetParent !== null || getComputedStyle(e).position === 'absolute')
        .map(e => [e.className, e.getBoundingClientRect()])
        .filter(([c, r]) => r.width > 0 && r.height > 0 && (r.top < s.top || r.bottom > s.bottom || r.right > s.right + 12))
        .map(([c, r]) => `${c}: 위 ${Math.round(r.top)} 아래 ${Math.round(r.bottom)} 오른쪽 ${Math.round(r.right)}`)""", SAFE)
    for b in bad:
        print(f"  ⚠️ 가림 영역 침범 {name} — {b}")


async def render():
    n = len(content["scenes"])
    cuts = {}     # 장면별 자막이 넘어가는 지점(0~1) — build_reel.py가 읽는다
    async with async_playwright() as p:
        # CHROMIUM_PATH: 로컬·샌드박스에서 이미 깔린 크롬을 쓸 때(design_preview.py). CI에선 비워 둔다.
        browser = await p.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or None)
        page = await browser.new_page(viewport={"width": 1080, "height": 1920}, device_scale_factor=1)
        await render_cover(page)
        for i, scene in enumerate(content["scenes"], start=1):
            is_outro = bool(scene.get("outro"))
            is_hook = (i == 1) and not is_outro

            if is_outro:
                # 성우가 읽는 팔로우 멘트를 화면에도 띄우고 저장·공유·팔로우 버튼을 붙인다.
                # (예전엔 검정 바탕에 로고만 약 7초 — 영상 끝이 빈 화면이었다)
                msg = strip_notes(scene.get("narration", ""))
                await page.goto(TEMPLATE)
                await page.evaluate("""([logo, msg]) => {
                    for (const id of ['bg','overlay','subtitle-wrap','hook'])
                        document.getElementById(id).style.display = 'none';
                    const o = document.getElementById('outro');
                    o.style.display = 'flex';
                    document.getElementById('outro-logo').src = logo;
                    if (msg) {
                        o.classList.add('cta');
                        document.getElementById('outro-logo').style.display = 'none';
                        document.getElementById('brand-top').style.zIndex = 11;
                        const m = document.getElementById('outro-msg');
                        m.innerHTML = msg;
                        m.style.display = 'block';
                        document.getElementById('outro-cta').style.display = 'flex';
                    }
                }""", [LOGO, msg])
                await page.wait_for_timeout(500)
                await page.evaluate("document.fonts.ready")
                await page.wait_for_timeout(300)
                await check_safe(page, f"scene{i}")
                out = OUTPUT / f"scene{i}_full.png"
                await page.screenshot(path=str(out))
                print(f"saved: {out} (아웃트로)")
                continue

            if is_hook:
                # 첫 3초 — 1번 장면 사진을 어둡게 깔고 그 위에 후킹 문구.
                # 회색 단색 배경은 피드에서 로딩 화면처럼 보였다. 사진이 없으면 예전 회색으로 둔다.
                text = strip_notes(scene.get("narration", ""))
                await page.goto(TEMPLATE)
                await page.evaluate("""([logo, txt, bg, news, src]) => new Promise((resolve) => {
                    for (const id of ['overlay','subtitle-wrap','outro'])
                        document.getElementById(id).style.display = 'none';
                    const h = document.getElementById('hook');
                    h.style.display = 'flex';
                    document.getElementById('hook-text').innerHTML = txt;
                    document.getElementById('brand-logo').src = logo;
                    if (news) {
                        // 실제 기사 화면을 카드로 위에, 후킹 문구를 아래에(2026-11-30)
                        h.classList.add('news');
                        const card = document.createElement('div');
                        card.className = 'news-card';
                        card.innerHTML = `<img src="${news}">` + (src ? `<span class="news-src">${src} 보도</span>` : '');
                        h.insertBefore(card, h.firstChild);
                    }
                    const b = document.getElementById('bg');
                    if (!bg) { b.style.display = 'none'; resolve(); return; }
                    h.classList.add('photo');
                    b.style.opacity = '1';
                    b.style.backgroundImage = `url(${bg})`;
                    const img = new Image();
                    let done = false;
                    const finish = () => { if (!done) { done = true; resolve(); } };
                    img.onload = finish;
                    img.onerror = finish;
                    img.src = bg;
                    setTimeout(finish, 12000);
                })""", [LOGO, text, scene.get("bg", ""), NEWS_IMG, NEWS_SRC])
                await page.wait_for_timeout(500)
                await page.evaluate("document.fonts.ready")
                await page.wait_for_timeout(300)
                await check_safe(page, f"scene{i}")
                out = OUTPUT / f"scene{i}_full.png"
                await page.screenshot(path=str(out))
                print(f"saved: {out} (후킹{' + 기사 캡처' if NEWS_IMG else ''})")
                continue

            # 콘텐츠 장면
            bg_url = scene.get("bg", FALLBACK)
            subtitle = strip_notes(scene.get("narration", ""))

            # 1) 배경(사진 50% 불투명, 검정 위) — 사진이 완전히 로드된 뒤 캡처
            await page.goto(TEMPLATE)
            # 뉴스 영상 장면(still)이 있으면: 같은 그림을 흐리게 깔고, 위쪽에 선명한 16:9 화면 + "자료: 방송사"
            still = scene.get("still") or {}
            still_ok = await page.evaluate("""([bg, still, src]) => new Promise((resolve) => {
                document.body.style.background = '#000';
                for (const id of ['overlay','brand-top','subtitle-wrap','hook','outro'])
                    document.getElementById(id).style.display = 'none';
                const b = document.getElementById('bg');
                let done = false;
                const finish = (v) => { if (!done) { done = true; resolve(v); } };
                const plain = () => {
                    b.style.filter = ''; b.style.transform = '';
                    b.style.opacity = '0.85';
                    b.style.backgroundImage = `url(${bg})`;
                    const img = new Image();
                    img.onload = () => finish(false); img.onerror = () => finish(false);
                    img.src = bg;
                };
                if (!still) { plain(); setTimeout(() => finish(false), 12000); return; }
                const im = new Image();
                im.onload = () => {
                    if (im.naturalWidth < 600) { plain(); return; }   // 없는 장면(작은 회색 그림)
                    b.style.opacity = '0.45';
                    b.style.filter = 'blur(28px)';
                    b.style.transform = 'scale(1.15)';
                    b.style.backgroundImage = `url(${still})`;
                    const band = document.createElement('div');
                    band.className = 'still-band';
                    band.innerHTML = `<img src="${still}">` + (src ? `<span class="still-src">자료: ${src}</span>` : '');
                    document.getElementById('card').appendChild(band);
                    setTimeout(() => finish(true), 300);
                };
                im.onerror = plain;
                im.src = still;
                setTimeout(() => finish(false), 15000);
            })""", [bg_url, still.get("url", ""), re.sub(r"<[^>]+>", "", still.get("source", ""))])
            await page.wait_for_timeout(400)
            bg_png = OUTPUT / f"scene{i}_bg.png"
            await page.screenshot(path=str(bg_png))

            parts = split_subtitle(subtitle)
            (OUTPUT / f"scene{i}_fg2.png").unlink(missing_ok=True)
            cuts[str(i)] = parts[0][1]
            for k, (part, _) in enumerate(parts, 1):
                # 2) 전경(옅은 그라데이션 + 로고 + 자막) — 투명 배경
                await page.goto(TEMPLATE)
                # 결론 장면에는 자막 아래 "→ OO에게 공유"가 붙는다(generate_reel.py의 공유 설계)
                share = strip_notes(scene.get("share", ""))
                await page.evaluate("""([logo, sub, title, share, stills]) => {
                    for (const id of ['bg','hook','outro'])
                        document.getElementById(id).style.display = 'none';
                    if (stills) document.getElementById('card').classList.add('stills');
                    document.getElementById('brand-logo').src = logo;
                    const st = document.getElementById('subtitle');
                    st.innerHTML = sub;
                    const len = st.textContent.length;
                    if (len <= 34) st.classList.add('short'); else if (len > 46) st.classList.add('long');
                    if (share) {
                        const s = document.createElement('div');
                        s.className = 'share-cta';
                        s.textContent = share;
                        document.getElementById('subtitle').appendChild(s);
                    }
                    if (title) {
                        document.getElementById('reel-title').style.display = 'flex';
                        document.getElementById('reel-title-text').textContent = title;
                    }
                }""", [LOGO, part, TITLE, share if k == len(parts) else "", bool(still_ok)])
                await page.wait_for_timeout(500)
                await page.evaluate("document.fonts.ready")
                await page.wait_for_timeout(300)
                await check_safe(page, f"scene{i}-{k}")
                fg_png = OUTPUT / (f"scene{i}_fg.png" if k == 1 else f"scene{i}_fg{k}.png")
                await page.screenshot(path=str(fg_png), omit_background=True)

            print(f"saved: scene{i}_bg.png + scene{i}_fg.png" + (" (뉴스 장면)" if still_ok else ""))
        await browser.close()
    (OUTPUT / "cuts.json").write_text(json.dumps(cuts), encoding="utf-8")


asyncio.run(render())
print("done!")
