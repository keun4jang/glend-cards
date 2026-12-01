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


def cover_title_html(text):
    """커버 제목: 줄별로 글자 수 비례 폰트 축소 (한 줄 6자 기준 150px)"""
    spans = []
    for line in strip_notes(text).split("\n"):
        n = len(re.sub(r'<[^>]+>', '', line))
        size = 165 if n <= 7 else max(92, int(165 * 7 / n))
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


async def render():
    n = len(content["scenes"])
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
                    for (const id of ['bg','overlay','brand-top','subtitle-wrap','hook'])
                        document.getElementById(id).style.display = 'none';
                    const o = document.getElementById('outro');
                    o.style.display = 'flex';
                    document.getElementById('outro-logo').src = logo;
                    if (msg) {
                        o.classList.add('cta');
                        const m = document.getElementById('outro-msg');
                        m.innerHTML = msg;
                        m.style.display = 'block';
                        document.getElementById('outro-cta').style.display = 'flex';
                    }
                }""", [LOGO, msg])
                await page.wait_for_timeout(500)
                await page.evaluate("document.fonts.ready")
                await page.wait_for_timeout(300)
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
                    b.style.opacity = '0.5';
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

            # 2) 전경(옅은 그라데이션 + 로고 + 자막) — 투명 배경
            await page.goto(TEMPLATE)
            # 결론 장면에는 자막 아래 "→ OO에게 공유"가 붙는다(generate_reel.py의 공유 설계)
            share = strip_notes(scene.get("share", ""))
            await page.evaluate("""([logo, sub, title, share, stills]) => {
                for (const id of ['bg','hook','outro'])
                    document.getElementById(id).style.display = 'none';
                if (stills) document.getElementById('card').classList.add('stills');
                document.getElementById('brand-logo').src = logo;
                document.getElementById('subtitle').innerHTML = sub;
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
            }""", [LOGO, subtitle, TITLE, share, bool(still_ok)])
            await page.wait_for_timeout(500)
            await page.evaluate("document.fonts.ready")
            await page.wait_for_timeout(300)
            fg_png = OUTPUT / f"scene{i}_fg.png"
            await page.screenshot(path=str(fg_png), omit_background=True)

            print(f"saved: scene{i}_bg.png + scene{i}_fg.png" + (" (뉴스 장면)" if still_ok else ""))
        await browser.close()


asyncio.run(render())
print("done!")
