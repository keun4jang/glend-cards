"""기사 캡처 시험 — 구글 뉴스 RSS 상위 기사 몇 개를 캡처해 output/newscap/에 저장한다(게시 없음).
Actions → News capture test 에서 수동 실행. news_capture.py를 바꾸는 PR에서도 자동으로 돈다."""
import sys
import urllib.parse
from pathlib import Path

import feedparser
import requests

import news_capture

N = int(sys.argv[1]) if len(sys.argv) > 1 else 5
QUERY = "정부지원금 OR 환급 OR 세금 혜택 OR 신청 마감 when:1d"
url = "https://news.google.com/rss/search?q=" + urllib.parse.quote(QUERY) + "&hl=ko&gl=KR&ceid=KR:ko"
feed = feedparser.parse(requests.get(url, timeout=30, headers={"User-Agent": "Mozilla/5.0"}).content)
out = Path("output/newscap")
out.mkdir(parents=True, exist_ok=True)
ok = 0
for i, e in enumerate(feed.entries[:N], 1):
    print(f"[{i}] {e.title}")
    ok += news_capture.capture(e.link, e.title, str(out / f"cap{i}.png"))
print(f"\n성공 {ok}/{min(N, len(feed.entries))}")
