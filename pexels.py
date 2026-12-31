"""
Pexels 배경 사진 검색 — 카드(generate.py)·릴스(generate_reel.py) 공용.

간판·로고 거르기 (2026-10-19 추가):
  10/19 카드 2장(한국 금융권 전자금융사고)에 외국 은행 HSBC 간판이 크게 나왔다.
  검색어가 "bank building exterior"처럼 일반적이면 해외 은행·가게 간판 사진이 1순위로 온다.
  사진 속 글자를 직접 볼 수는 없으니, Pexels가 주는 사진 설명(alt)에 브랜드·간판 단어가 있으면
  건너뛰고 다음 후보를 쓴다. 후보가 전부 걸리면 None — 호출한 쪽이 대체 이미지로 넘어간다.
"""
import datetime
import glob
import os
import re

import requests

CANDIDATES = 40
RECENT_DAYS = 21     # 이 기간에 쓴 사진은 다시 쓰지 않는다

# 사진 설명(alt)에 이런 말이 있으면 쓰지 않는다 — 간판·로고·외국 브랜드·외국 돈
_BLOCK = re.compile(
    r"\b(logo|logos|sign|signs|signage|signboard|storefront|shopfront|billboard|brand|branding|emblem|"
    r"trademark|neon sign|banner|hsbc|citi|citibank|chase|barclays|santander|wells fargo|"
    r"bank of america|jpmorgan|ubs|deutsche|bnp|ing bank|commerzbank|lloyds|natwest|"
    r"visa|mastercard|american express|amex|paypal|western union|starbucks|mcdonald'?s|"
    r"coca[- ]cola|pepsi|apple store|amazon|walmart|ikea|nike|adidas|"
    r"dollars?|euros?|pounds? sterling|us currency|yuan|rupees?)\b", re.I)


# 목록에 없는 은행·가게도 많다(10/19 실측: RHB·BBVA·Caixa Bank가 그대로 통과). 그래서 모양으로도 거른다.
# 은행 건물 외관·입구는 거의 항상 간판이 보인다.
_BANKFRONT = re.compile(r"\bbank(?:'s)? (?:branch|building|facade|entrance|exterior|headquarters|office|tower|sign)|"
                        r"\b(?:facade|entrance|exterior|branch|headquarters|front) of (?:the |a |an )?[\w' ]{0,30}\bbank\b", re.I)
_NAMED_BANK = re.compile(r"\b[A-Z][a-z]+ (?:National |Islamic |Savings |Central )?Bank\b")   # "Caixa Bank" 등 고유명사
_ACRONYM = re.compile(r"\b[A-Z]{2,6}\b")                                                     # "RHB", "BBVA", "CIBC" 등
_ACRONYM_OK = {"ATM", "TV", "LED", "PC", "ID", "QR", "ER", "ICU", "IV", "CPR", "DNA", "GPS", "SUV", "EV",
               "MRI", "CT", "AI", "OK", "UV", "USB", "PDF", "DIY", "BBQ", "SOS", "KTX", "KRW"}


def blocked(photo, query=""):
    """걸린 단어(없으면 빈 문자열). 검색어에 있는 일반 단어는 봐준다 — "warning sign street"는 표지판을 찾는 것이다."""
    allowed = {w.lower() for w in re.findall(r"[A-Za-z]+", query or "")}
    hit = _blocked(photo)
    if hit and all(w.lower() in allowed or w.lower().rstrip("s") in allowed for w in re.findall(r"[A-Za-z]+", hit)):
        return ""
    return hit


def _blocked(photo):
    alt = photo.get("alt") or ""
    text = " ".join([alt, photo.get("url") or ""]).replace("-", " ")
    for rx in (_BLOCK, _BANKFRONT):
        m = rx.search(text)
        if m:
            return m.group(0)
    m = _NAMED_BANK.search(alt)
    if m:
        return m.group(0)
    for m in _ACRONYM.finditer(alt):
        if m.group(0) not in _ACRONYM_OK:
            return m.group(0)
    return ""


# 2026-12-31 점검: 후보 1순위만 쓰니 같은 사진이 돌았다(12월 657장 중 서로 다른 건 401장, 가게 계산대 사진 한 장이 29번).
# "korean won cash desk" 1순위가 외국 간판이 보이는 가게 계산대였다. 최근 쓴 사진을 빼고, 아래 두 가지도 거른다.
#  - 가게·계산대, 글자가 크게 찍힌 서류(카드 제목과 겹쳐 안 읽힘)
#  - 돈을 찾았는데 설명에 돈이 없는 사진, 원화가 아닌 돈
_SHOP_OR_TEXT = re.compile(r"\b(cashiers?|cash register|checkout|counter|shops?|stores?|supermarket|restaurant|cafe|menu|"
                           r"charts?|graphs?|reports?|newspapers?|magazine|poster|lettering|printed|text|words|quote|letters|burnt|burned|burning|torn)\b", re.I)
_MONEY = re.compile(r"\b(won|money|currency|banknotes?|bills?|coins?|cash|notes?)\b", re.I)
_FOREIGN_MONEY = re.compile(r"\b(zloty|polish|peso|baht|yen|japanese|rand|rubles?|roubles?|lira|dong|vietnam\w*|rupiah|indonesian?|"
                            r"ringgit|brazilian|reais|krona|kronor|franc|hryvnia|ukrainian|chinese|indian|canadian|australian|british)\b", re.I)


def off_topic(photo, query):
    """걸린 이유(없으면 빈 문자열)."""
    alt = photo.get("alt") or ""
    q = (query or "").lower()
    m = _SHOP_OR_TEXT.search(alt)
    if m and m.group(0).lower().rstrip("s") not in q:
        return m.group(0)
    if re.search(r"\bwon\b", q):
        m = _FOREIGN_MONEY.search(alt)
        if m:
            return m.group(0)
        if not _MONEY.search(alt):
            return "돈이 안 보임"
    return ""


_used = None


def recent_ids():
    """최근 RECENT_DAYS일 아카이브에서 쓴 사진 번호 + 이번 실행에서 쓴 번호."""
    global _used
    if _used is None:
        _used = set()
        base = os.path.join(os.path.dirname(os.path.abspath(__file__)), "archive")
        since = (datetime.date.today() - datetime.timedelta(days=RECENT_DAYS)).isoformat()
        for path in glob.glob(os.path.join(base, "*", "*.json")):
            if os.path.basename(path)[:10] >= since:
                try:
                    with open(path, encoding="utf-8") as f:
                        _used.update(re.findall(r"pexels\.com/photos/(\d+)/", f.read()))
                except OSError:
                    pass
    return _used


def sized_url(photo, w, h):
    """화면 크기에 맞춰 잘라 받은 주소. large2x는 세로 사진이 약 870×1300이라
    릴스(1080×1920)는 1.5배, 카드(2160×2700 렌더)는 2.5배 늘어나 흐릿했다(2026-10-26 점검)."""
    src = photo.get("src") or {}
    orig = src.get("original")
    if not orig:
        return src.get("large2x")
    return f"{orig.split('?')[0]}?auto=compress&cs=tinysrgb&fit=crop&w={w}&h={h}"


def get_photo(query, w=1080, h=1920):
    """세로 사진 URL(w×h로 잘라 받음). 실패하거나 후보가 전부 걸리면 None."""
    try:
        res = requests.get(
            "https://api.pexels.com/v1/search",
            headers={"Authorization": os.getenv("PEXELS_API_KEY", "").strip()},
            params={"query": query, "per_page": CANDIDATES, "orientation": "portrait"},
            timeout=30,
        )
        if res.status_code != 200:
            print(f"  (사진 검색 실패: {query} -> HTTP {res.status_code})")
            return None
        photos = res.json().get("photos", [])
        clean = []
        for i, p in enumerate(photos):
            why = blocked(p, query)
            if why:
                print(f"    - 후보 {i + 1} 건너뜀('{why}'): {(p.get('alt') or '')[:60]}")
                continue
            clean.append(p)
        # 좋은 순서: 새 사진이면서 주제에 맞음 → 주제에는 맞지만 최근에 씀 → 간판만 없는 사진
        used = recent_ids()
        fresh = [p for p in clean if str(p.get("id")) not in used]
        if re.search(r"\bwon\b", (query or "").lower()):     # 원화를 찾았으면 설명에 한국 돈이라고 적힌 사진부터
            korean = [p for p in clean if re.search(r"\bkorean?\b|\bwon\b|\bseoul\b", p.get("alt") or "", re.I)]
            clean = korean or clean
            fresh = [p for p in clean if str(p.get("id")) not in used]
        for pool, strict in ((fresh, True), (clean, True), (fresh, False), (clean, False)):
            for p in pool:
                if strict and off_topic(p, query):
                    continue
                used.add(str(p.get("id")))
                print(f"    사진 {p.get('id')}: {(p.get('alt') or '')[:70]}")
                return sized_url(p, w, h)
        if photos:
            print(f"  (사진 후보 {len(photos)}장이 모두 간판·로고·외국 화폐: {query})")
    except Exception as e:
        print("  (사진 검색 실패:", query, "->", e, ")")
    return None
