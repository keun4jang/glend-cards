"""
뉴스 기사 캡처 — 릴스 첫 장면에 "실제 기사 화면"을 깔기 위한 도구 (2026-11-30, 운영자 제안).

구글 뉴스 RSS 링크를 열어 실제 기사로 넘어간 뒤, 기사 제목이 보이는 위치에서 모바일 화면을 캡처한다.
실패(차단·동의 팝업·제목을 못 찾음)하면 False — 호출한 쪽은 예전 방식(사진 배경)으로 그냥 진행한다. 발행을 막지 않는다.
저작권·이용 허락은 운영자가 맡는다(운영자 지시). 캡션에는 출처(매체명)를 적는다.

  python news_capture.py "<기사 주소>" "<기사 제목>" out.png     # 단독 시험
"""
import os
import re
import sys

VIEW_W, VIEW_H = 450, 520      # 모바일 폭 — 2배로 찍어 900×1040
UA = ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/126.0.0.0 Mobile Safari/537.36")
MIN_MATCH = 8                  # 페이지 제목 요소와 기사 제목이 이만큼(글자) 이어서 같아야 그 기사로 본다


def clean_title(title):
    """RSS 제목 끝의 ' - 매체명'을 떼고 (제목, 매체명)으로."""
    t = (title or "").strip()
    m = re.match(r"^(.*)\s+-\s+([^-]{1,30})$", t)
    return (m.group(1).strip(), m.group(2).strip()) if m else (t, "")


def pick_source(items, source_no, text):
    """모델이 준 번호의 기사를 고르되, 본문(text)과 너무 동떨어지면(번호 착오) None. items: [{title, link, source}]"""
    try:
        item = items[int(source_no) - 1]
    except Exception:
        return None
    if not item.get("link"):
        return None
    norm = lambda t: re.sub(r"[^0-9A-Za-z가-힣]", "", re.sub(r"<[^>]+>", "", t or ""))
    a, b = norm(clean_title(item["title"])[0]), norm(text)
    grams = {a[i:i + 2] for i in range(len(a) - 1)}
    if not grams or sum(1 for g in grams if g in b) / len(grams) < 0.25:
        print(f"  [기사 캡처] 번호 {source_no} 기사가 주제와 안 맞아 건너뜀: {item['title'][:40]}", flush=True)
        return None
    return item


_FIND_HEADLINE = """(title) => {
  const norm = s => (s || '').replace(/[^0-9A-Za-z가-힣]/g, '');
  const want = norm(title);
  const run = (a, b) => {            // 가장 긴 공통 연속 글자 수
    let best = 0;
    const prev = new Array(b.length + 1).fill(0);
    for (let i = 1; i <= a.length; i++) {
      let diag = 0;
      for (let j = 1; j <= b.length; j++) {
        const tmp = prev[j];
        prev[j] = a[i - 1] === b[j - 1] ? diag + 1 : 0;
        if (prev[j] > best) best = prev[j];
        diag = tmp;
      }
    }
    return best;
  };
  let bestEl = null, bestScore = 0;
  for (const el of document.querySelectorAll('h1, h2, h3, [class*="title"], [class*="headline"], [class*="tit"]')) {
    const r = el.getBoundingClientRect();
    if (r.width < 150 || r.height < 16 || r.height > 400) continue;
    const txt = norm(el.innerText).slice(0, 200);
    if (txt.length < 6) continue;
    const s = run(want, txt);
    if (s > bestScore) { bestScore = s; bestEl = el; }
  }
  if (!bestEl) return { score: 0 };
  // 화면을 덮는 고정 팝업·배너를 치운다(동의창, 앱 설치 권유, 하단 광고)
  for (const el of document.querySelectorAll('body *')) {
    const cs = getComputedStyle(el);
    if ((cs.position === 'fixed' || cs.position === 'sticky') && !el.contains(bestEl)) el.style.display = 'none';
  }
  const y = bestEl.getBoundingClientRect().top + window.scrollY;
  window.scrollTo(0, Math.max(0, y - 70));
  return { score: bestScore, text: bestEl.innerText.slice(0, 80) };
}"""


def capture(link, title, out_path, timeout_ms=25000):
    """기사 화면을 out_path(PNG)로 저장. 성공하면 True."""
    if not link:
        return False
    head, _ = clean_title(title)
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print(f"  [기사 캡처] playwright 없음: {e}", flush=True)
        return False
    try:
        with sync_playwright() as p:
            proxy = os.getenv("HTTPS_PROXY") or os.getenv("https_proxy")
            browser = p.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or None,
                                        proxy={"server": proxy} if proxy else None)
            ctx = browser.new_context(viewport={"width": VIEW_W, "height": VIEW_H}, device_scale_factor=2,
                                      user_agent=UA, locale="ko-KR", is_mobile=True, has_touch=True,
                                      ignore_https_errors=bool(proxy))
            page = ctx.new_page()
            try:
                page.goto(link, wait_until="domcontentloaded", timeout=timeout_ms)
                # 구글 뉴스 링크는 자바스크립트로 실제 기사로 넘어간다
                if "news.google.com" in page.url:
                    try:
                        page.wait_for_url(lambda u: "google.com" not in u, timeout=15000)
                        page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
                    except Exception:
                        print("  [기사 캡처] 구글 뉴스에서 기사로 넘어가지 못함", flush=True)
                        return False
                page.wait_for_timeout(2500)
                found = page.evaluate(_FIND_HEADLINE, head)
                if (found or {}).get("score", 0) < min(MIN_MATCH, max(4, len(head) // 2)):
                    print(f"  [기사 캡처] 기사 제목을 화면에서 못 찾음 ({page.url[:70]})", flush=True)
                    return False
                page.wait_for_timeout(1200)   # 스크롤 뒤 늦게 뜨는 사진
                os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
                page.screenshot(path=out_path)
                print(f"  [기사 캡처] OK — {found.get('text', '')[:40]!r} ({page.url[:60]})", flush=True)
                return True
            finally:
                browser.close()
    except Exception as e:
        print(f"  [기사 캡처] 실패: {str(e)[:150]}", flush=True)
        return False


if __name__ == "__main__":
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    sys.exit(0 if capture(sys.argv[1], sys.argv[2], sys.argv[3]) else 1)
