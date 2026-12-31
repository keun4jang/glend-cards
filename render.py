import asyncio
import os
import json
import re
import sys
from pathlib import Path
from playwright.async_api import async_playwright

BASE = Path(__file__).parent
TEMPLATE = (BASE / "templates" / "card.html").resolve().as_uri()
LOGO = (BASE / "assets" / "logo.png").resolve().as_uri()

POST_INDEX = sys.argv[1] if len(sys.argv) > 1 else "1"
OUTPUT = BASE / "output" / f"post{POST_INDEX}"
OUTPUT.mkdir(parents=True, exist_ok=True)

from content_io import load_content
content = load_content(f"content_{POST_INDEX}.json")

FALLBACK = "https://images.pexels.com/photos/210607/pexels-photo-210607.jpeg"

BASE_FONT = 64   # 기본 본문 폰트 크기(px)
MAX_CHARS = 16   # 이 글자 수까지 기본 크기 유지

TITLE_BASE_FONT = 150  # 카드1 제목 기본 폰트 크기(px)
TITLE_MAX_CHARS = 7    # 이 글자 수까지 기본 크기 유지

SUB_BASE_FONT = 64     # 카드1 부제 기본 폰트 크기(px)
SUB_MAX_CHARS = 16     # 이 글자 수까지 기본 크기 유지 (넘으면 축소해 어색한 줄바꿈 방지)

def strip_char_count_notes(text):
    """Gemini가 실수로 남긴 '(16자)' 같은 글자 수 메모 제거"""
    return re.sub(r'\s*\(\s*\d+\s*자\s*\)\s*$', '', text.strip())

def char_count(line):
    """HTML 태그 제거 후 실제 글자 수"""
    return len(re.sub(r'<[^>]+>', '', line))

def font_size(line):
    """글자 수에 비례해 폰트 크기 축소, 최소 36px"""
    n = char_count(line)
    if n <= MAX_CHARS:
        return BASE_FONT
    return max(36, int(BASE_FONT * MAX_CHARS / n))

def title_font_size(line):
    """카드1 제목 글자 수에 비례해 폰트 크기 축소, 최소 70px"""
    n = char_count(line)
    if n <= TITLE_MAX_CHARS:
        return TITLE_BASE_FONT
    return max(70, int(TITLE_BASE_FONT * TITLE_MAX_CHARS / n))

def sub_font_size(text, base, maxc, minimum):
    """부제 줄: 길면 폰트를 줄여 한 줄에 담기게"""
    n = char_count(text)
    if n <= maxc:
        return base
    return max(minimum, int(base * maxc / n))


def build_sub_html(card1):
    """카드1 부제 HTML — sub1(설명) + sub2(강조 마무리), 포인트 단어는 <b>로 연두.
    구버전(sub 하나)도 호환."""
    sub1 = strip_char_count_notes(card1.get("sub1") or card1.get("sub") or "")
    sub2 = strip_char_count_notes(card1.get("sub2") or "")
    sub1, sub2 = one_highlight([sub1, sub2])
    html = ""
    if sub1:
        size = sub_font_size(sub1, 72, 16, 52)
        html += f'<div class="sub1" style="font-size:{size}px">{sub1}</div>'
    if sub2:
        size = sub_font_size(sub2, 92, 11, 64)
        html += f'<div class="sub2" style="font-size:{size}px">{sub2}</div>'
    return html

def summary_items_html(items):
    """카드4 요약 항목 — "라벨 · 값"을 라벨(작은 연두) 위, 값(큰 흰 글씨) 아래 두 줄로.
    2026-11-23: 한 줄 46px(번호+라벨+값)는 휴대폰에서 안 읽혔다. 값만 크게, 길면 비례 축소."""
    out = []
    for raw in items[:5]:
        t = strip_char_count_notes(raw)
        label, sep, value = t.partition(" · ")
        if not sep:
            label, value = "", t
        n = char_count(re.sub(r"<[^>]+>", "", value))
        size = 58 if n <= 13 else max(42, int(58 * 13 / n))
        lab = f'<span class="sum-label">{label}</span>' if label else ""
        out.append(f'<div class="sum-item">{lab}'
                   f'<span class="sum-text" style="font-size:{size}px">{value}</span></div>')
    return "".join(out)


def sized_lines(lines):
    """각 줄에 font-size 인라인 스타일 적용"""
    return [
        f'<span class="line" style="font-size:{font_size(l)}px">{l}</span>'
        for l in lines
    ]

def sized_title(text):
    """줄바꿈 문자로 나눈 뒤 각 줄에 축소된 font-size 적용 (자동 줄바꿈 방지)"""
    return "".join(
        f'<span class="line" style="font-size:{title_font_size(l)}px">{l}</span>'
        for l in text.split("\n")
    )

def clean_lines(lines):
    return [strip_char_count_notes(l) for l in lines]


def one_highlight(texts):
    """카드 한 장에 연두 강조는 하나만(2026-11-15). 줄마다 칠하면 아무것도 강조되지 않는다 —
    공유 수백 회짜리 참고 카드뉴스는 한 장에 0~1개였다. 숫자가 든 강조를 우선 남기고 나머지는 벗긴다."""
    found = [(i, m) for i, t in enumerate(texts) for m in re.finditer(r"<b>(.*?)</b>", t)]
    if len(found) <= 1:
        return texts
    keep = next(((i, m) for i, m in found if re.search(r"\d", m.group(1))), found[0])
    out = []
    for i, t in enumerate(texts):
        def strip(m, i=i):
            return m.group(0) if (i, m.start()) == (keep[0], keep[1].start()) else m.group(1)
        out.append(re.sub(r"<b>(.*?)</b>", strip, t))
    return out

def clean_multiline(text):
    return "\n".join(strip_char_count_notes(l) for l in text.split("\n"))

# 카드1에 깔 실제 기사 캡처(generate.py가 찍어 둔 것)와 카드2·3의 뉴스 영상 장면. 없으면 예전 사진 배경.
_news = content.get("news") or {}
_news_file = Path(os.getenv("NEWS_CAPTURE_FILE") or (BASE / _news.get("capture", "_none_")))
NEWS_IMG = _news_file.resolve().as_uri() if _news_file.is_file() else ""
NEWS_SRC = re.sub(r"<[^>]+>", "", _news.get("source", "")).strip() if NEWS_IMG else ""


def _still(card):
    st = card.get("still") or {}
    return {"still": st.get("url", ""), "still_src": re.sub(r"<[^>]+>", "", st.get("source", ""))}


CARDS = [
    {"type": "hook", "bg": content["card1"].get("bg", FALLBACK), "news": NEWS_IMG, "news_src": NEWS_SRC,
     "title_html": sized_title(clean_multiline(content["card1"]["title"])),
     "sub_html": build_sub_html(content["card1"])},
    {"type": "analysis", "bg": content["card2"].get("bg", FALLBACK), **_still(content["card2"]),
     "subtitle": clean_multiline(content["card2"]["subtitle"]),
     "lines_html": "".join(sized_lines(one_highlight(clean_lines(content["card2"]["lines"]))))},
    {"type": "insight", "bg": content["card3"].get("bg", FALLBACK), **_still(content["card3"]),
     "title": clean_multiline(content["card3"]["subtitle"]),
     "lines_html": "".join(sized_lines(one_highlight(clean_lines(content["card3"]["lines"]))))},
    {"type": "summary",
     "headline": clean_multiline(content["card4"]["headline"]),
     "items_html": summary_items_html(content["card4"]["items"]),
     "closing": strip_char_count_notes(content["card4"]["closing"])}
    if content.get("card4") else None,
    {"type": "brand"},
]
CARDS = [c for c in CARDS if c]

async def render():
    async with async_playwright() as p:
        # CHROMIUM_PATH: 로컬·샌드박스에서 이미 깔린 크롬을 쓸 때(design_preview.py). CI에선 비워 둔다.
        browser = await p.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or None)
        page = await browser.new_page(viewport={"width": 1080, "height": 1350}, device_scale_factor=2)
        for i, c in enumerate(CARDS, start=1):
            await page.goto(TEMPLATE)
            await page.evaluate("""([c, logo]) => {
                const card = document.getElementById('card');
                const bg = document.getElementById('bg');
                const overlay = document.getElementById('overlay');
                const content = document.getElementById('content');
                const area = document.getElementById('body-area');

                // 뉴스 영상 장면: 위쪽에 16:9 화면 + "자료: 방송사", 배경은 같은 그림을 흐리게, 글은 그 아래
                const useStill = () => {
                    if (!c.still) return;
                    card.classList.add('stills');
                    bg.style.backgroundImage = `url(${c.still})`;
                    const band = document.createElement('div');
                    band.className = 'still-band';
                    band.innerHTML = `<img src="${c.still}">` + (c.still_src ? `<span class="still-src">자료: ${c.still_src}</span>` : '');
                    card.appendChild(band);
                };
                if (c.type === 'hook') {
                    bg.style.backgroundImage = `url(${c.bg})`;
                    const newsCard = c.news
                        ? `<div class="news-card"><img src="${c.news}">` + (c.news_src ? `<span class="news-src">${c.news_src} 보도</span>` : '') + `</div>`
                        : '';
                    if (c.news) card.classList.add('news');
                    area.innerHTML = newsCard + `<div class="hook-title">${c.title_html}</div><div class="hook-sub">${c.sub_html}</div>`;
                } else if (c.type === 'analysis') {
                    bg.style.backgroundImage = `url(${c.bg})`;
                    card.classList.add('soft');
                    useStill();
                    area.innerHTML = `<div class="ana-wrap"><div class="ana-subtitle">${c.subtitle.replace(/\\n/g,'<br>')}</div><div class="ana-body">${c.lines_html}</div></div>`;
                } else if (c.type === 'insight') {
                    bg.style.backgroundImage = `url(${c.bg})`;
                    card.classList.add('soft');
                    useStill();
                    area.innerHTML = `<div class="ins-wrap"><div class="ins-title">${c.title.replace(/\\n/g,'<br>')}</div><div class="ins-body">${c.lines_html}</div></div>`;
                } else if (c.type === 'summary') {
                    bg.style.display = 'none';
                    overlay.style.display = 'none';
                    card.style.background = '#CFFF04';
                    area.innerHTML = `<div class="sum-wrap">
                        <div class="sum-headline">${c.headline.replace(/\\n/g,'<br>')}</div>
                        <div class="sum-box">${c.items_html}</div>
                        <div class="sum-closing">${c.closing}</div>
                      </div>`;
                } else if (c.type === 'brand') {
                    // 2026-11-23: 로고만 있던 빈 장 → 마지막 장에서 저장·공유·팔로우를 권한다(릴스 아웃트로와 같은 문법).
                    bg.style.display = 'none';
                    overlay.style.display = 'none';
                    card.style.background = '#0A0C0D';
                    area.innerHTML = `<div class="cta-wrap">
                        <div class="cta-q">도움이 됐다면<br><b>이렇게</b> 써 주세요</div>
                        <div class="cta-list">
                          <div class="cta-row"><span class="cta-k">저장</span><span class="cta-v">필요할 때 4번째 장 다시 보기</span></div>
                          <div class="cta-row"><span class="cta-k">공유</span><span class="cta-v">필요한 사람에게 바로 보내기</span></div>
                          <div class="cta-row"><span class="cta-k">팔로우</span><span class="cta-v">놓치기 쉬운 생활정보 받기</span></div>
                        </div>
                        <div class="cta-brand"><span class="cta-g">G</span><span><b>GLEND</b> @glend_kr</span></div>
                      </div>`;
                }
            }""", [c, LOGO])
            await page.wait_for_timeout(800)
            # 기사 캡처·뉴스 장면 그림이 다 뜬 뒤에 찍는다. 장면 그림이 없는 주소(작은 회색 그림)면 예전 배치로 되돌린다.
            await page.evaluate("""(fallbackBg) => Promise.all([...document.images].map(im => im.complete ? 0 :
                new Promise(r => { im.onload = im.onerror = r; setTimeout(r, 12000); }))).then(() => {
                const im = document.querySelector('.still-band img');
                if (im && im.naturalWidth < 600) {
                    document.querySelector('.still-band').remove();
                    document.getElementById('card').classList.remove('stills');
                    document.getElementById('bg').style.backgroundImage = `url(${fallbackBg})`;
                }
            })""", c.get("bg", ""))
            await page.evaluate("document.fonts.ready")
            await page.wait_for_timeout(800)

            # 오버플로 감시: card.html이 overflow:hidden + white-space:nowrap이라
            # 글자가 넘쳐도 예외 없이 "오른쪽이 잘린 PNG"가 조용히 발행된다.
            # 사람 검수가 없으니 여기서 재지 않으면 발견 경로가 아예 없다.
            over = await page.evaluate("""() => {
                const bad = [];
                document.querySelectorAll('.line, .ana-subtitle, .ins-title, .sub1, .sub2, .sum-headline, .sum-text, .sum-label, .sum-closing, .sum-box, .cta-q, .cta-v, .cta-brand, .hook-sub, .ana-wrap, .ins-wrap').forEach(el => {
                    const r = el.getBoundingClientRect();
                    if (el.scrollWidth > el.clientWidth + 1 || r.right > 1080 || r.bottom > 1350) {
                        bad.push({
                            text: (el.textContent || '').slice(0, 30),
                            scroll: el.scrollWidth, client: el.clientWidth,
                            right: Math.round(r.right), bottom: Math.round(r.bottom),
                        });
                    }
                });
                return bad;
            }""")
            for b in over:
                print(f"  [넘침] card{i} '{b['text']}' "
                      f"(폭 {b['scroll']}>{b['client']}, right={b['right']}, bottom={b['bottom']})")

            out = OUTPUT / f"card{i}.png"
            await page.screenshot(path=str(out))
            print(f"saved: {out}" + (f"  ⚠️ 넘침 {len(over)}건" if over else ""))
        await browser.close()

asyncio.run(render())
print("done!")
