"""
뉴스 영상 캡처 장면 — 릴스 본문 장면의 배경을 스톡 사진 대신 실제 뉴스 영상의 장면으로 (2026-12-01, 운영자 지시).

주제로 유튜브를 검색해 방송사 뉴스 영상을 찾고, 유튜브가 영상마다 자동으로 뽑아 둔 장면 3장(1280×720)을 쓴다.
영상 파일을 내려받지 않는다(Actions 서버에서 막힌다) — 장면 이미지 주소만 쓴다. API 키·비용 없음.
나레이션·자막은 우리가 만든다. 이용 허락은 운영자가 맡는다(운영자 지시). 장면마다 "자료: 방송사"를 표시한다.
못 찾으면 빈 목록 — 호출한 쪽은 예전처럼 Pexels 사진으로 진행한다. 발행을 막지 않는다.

  python news_images.py "전세보증보험료 환급"      # 단독 시험: 찾은 장면 주소 출력
"""
import json
import re
import sys
import urllib.parse

import requests

from recent_topics import POLITICAL   # 정치인·정당이 나오는 영상은 쓰지 않는다(정치 중립 채널)

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/126.0.0.0 Safari/537.36",
      "Accept-Language": "ko-KR,ko;q=0.9"}
# 방송사·통신사 뉴스 채널만 — 개인 유튜버·홍보 채널 영상은 쓰지 않는다
NEWS_CHANNELS = ("KBS", "MBC", "SBS", "YTN", "JTBC", "연합뉴스", "채널A", "TV조선", "TV CHOSUN", "MBN", "OBS", "KNN",
                 "TBC", "MTN", "머니투데이방송", "한국경제TV", "SBS Biz", "뉴스1", "뉴시스", "KTV", "EBS", "CBS",
                 "매일경제TV", "아리랑", "G1", "JIBS", "TJB", "KBC", "UBC", "CJB", "JTV", "LG헬로", "딜라이브", "BBS", "tbs")
MAX_SECONDS = 15 * 60      # 긴 방송·실시간 스트리밍 제외
FRAMES = ("maxres1", "maxres2", "maxres3")   # 유튜브 자동 장면(영상의 약 25·50·75% 지점)


def _seconds(text):
    try:
        parts = [int(p) for p in (text or "").split(":")]
    except ValueError:
        return None
    s = 0
    for p in parts:
        s = s * 60 + p
    return s


def search_videos(query, limit=6):
    """유튜브 검색 결과에서 방송사 뉴스 영상만 [{id, title, channel}] 로."""
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query) + "&gl=KR&hl=ko"   # 러너(미국)에서도 한국 기준 결과가 나오게
    try:
        html = requests.get(url, headers=UA, timeout=25, cookies={"CONSENT": "YES+1", "SOCS": "CAI"}).text
    except Exception as e:
        print(f"  [뉴스 장면] 검색 실패: {str(e)[:100]}", flush=True)
        return []
    m = re.search(r"var ytInitialData = (\{.*?\});</script>", html, re.S)
    if not m:
        print("  [뉴스 장면] 검색 결과를 읽지 못함(차단·동의 화면)", flush=True)
        return []
    try:
        data = json.loads(m.group(1))
    except Exception:
        return []
    found = []

    def walk(o):
        if isinstance(o, dict):
            v = o.get("videoRenderer")
            if isinstance(v, dict) and v.get("videoId"):
                text = lambda k: "".join(r.get("text", "") for r in (v.get(k) or {}).get("runs", []))
                found.append({"id": v["videoId"], "title": text("title"), "channel": text("ownerText").strip(),
                              "seconds": _seconds((v.get("lengthText") or {}).get("simpleText"))})
            for x in o.values():
                walk(x)
        elif isinstance(o, list):
            for x in o:
                walk(x)

    walk(data)
    out = []
    if not found:
        print(f"  [뉴스 장면] 검색 결과 0건: {query[:40]}", flush=True)
    for v in found:
        if v["seconds"] is None or v["seconds"] > MAX_SECONDS:
            continue
        if not any(c.lower() in v["channel"].lower() for c in NEWS_CHANNELS):
            continue
        if POLITICAL.search(v["title"]) or re.search(r"대통령|장관|청문회|의원", v["title"]):
            continue
        if v["id"] not in [o["id"] for o in out]:
            out.append(v)
        if len(out) >= limit:
            break
    return out


MIN_OVERLAP = 4
MIN_WORDS = 2      # 검색어의 서로 다른 낱말 2개 이상이 제목에 걸려야 한다


def _overlap(query, title):
    """검색어와 영상 제목이 겹치는 두 글자 묶음 수. 낱말 하나(회사·기관 이름)만 같으면 0으로 친다.
    12/1 카드: 숙면 매트 카드에 "경동나비엔 … 과징금 5억"(회사 이름만 같은 다른 사건) 장면이 들어갔다."""
    norm = lambda t: re.sub(r"[^0-9A-Za-z가-힣]", "", t or "")
    grams = lambda t: {t[i:i + 2] for i in range(len(t) - 1)}
    tg = grams(norm(title))
    words = [w for w in (norm(x) for x in re.split(r"\s+", query or "")) if len(w) >= 2 and w != "뉴스"]
    hit_words = sum(1 for w in words if grams(w) & tg)
    if hit_words < MIN_WORDS:
        return 0
    return len(grams(norm(query)) & tg)


def _frame_ok(url):
    try:
        r = requests.get(url, headers=UA, timeout=15)
        return r.status_code == 200 and len(r.content) > 8000   # 없는 장면은 404나 1KB짜리 회색 그림
    except Exception:
        return False


def find_stills(queries, want=12):
    """[{url, source, video}] — 영상끼리 번갈아 나오게 섞어서 돌려준다(이웃 장면이 같은 영상이 아니게)."""
    videos = []
    for q in queries:
        q = re.sub(r"<[^>]+>", "", q or "").strip()
        if not q:
            continue
        for v in search_videos(q + " 뉴스"):
            if v["id"] in [x["id"] for x in videos]:
                continue
            # 검색어와 영상 제목이 두 글자 묶음 4개 이상 겹쳐야 같은 사안으로 본다.
            # 12/1 첫 발행분: 보행자보험 릴스에 "DB손보-얼라인 표 대결"(회사 이름만 같음) 장면이 들어갔다.
            if _overlap(q, v["title"]) < MIN_OVERLAP:
                print(f"  [뉴스 장면] 관련 낮아 제외: {v['title'][:40]}", flush=True)
                continue
            videos.append(v)
        if len(videos) * len(FRAMES) >= want:
            break
    per_video = []
    for v in videos[:6]:
        frames = [{"url": f"https://i.ytimg.com/vi/{v['id']}/{f}.jpg", "source": v["channel"], "video": v["id"]}
                  for f in FRAMES]
        frames = [f for f in frames if _frame_ok(f["url"])]
        if frames:
            per_video.append(frames)
            print(f"  [뉴스 장면] {v['channel']} — {v['title'][:44]} ({len(frames)}장)", flush=True)
    stills = []
    for k in range(len(FRAMES)):
        for frames in per_video:
            if k < len(frames):
                stills.append(frames[k])
    return stills[:want]


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    res = find_stills(sys.argv[1:])
    for s in res:
        print(s["source"], s["url"])
    print(f"\n장면 {len(res)}장")
    sys.exit(0 if res else 1)
