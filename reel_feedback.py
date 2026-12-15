"""
성과 되먹임 — 우리 채널에서 실제로 오래 본 릴스와 바로 넘긴 릴스의 첫 문장을 뽑아 대본 프롬프트에 넣는다 (2026-12-15).

매주 월요일 harvest.yml이 archive/instagram_posts.csv를 새로 쓰면, 다음 릴스부터 자동으로 새 목록이 들어간다.
CSV(평균 시청)와 archive/YYYY-MM/*-reel*.json(대본)을 캡션 앞부분으로 맞춘다. 비용 0, API 호출 없음.

- 최근 WINDOW_DAYS일, 발행 후 MATURE_DAYS일 이상 지난 릴스만(갓 올린 건 숫자가 덜 찼다).
- 뉴스 영상 장면이 붙은 릴스는 뺀다 — 화면 탓에 시청이 떨어졌던 것(2026-12-11 기록)이라 첫 문장 비교를 흐린다.
- 맞춘 릴스가 MIN_SAMPLES 미만이면 빈 문자열(프롬프트에 아무것도 넣지 않음).

  python reel_feedback.py     # 지금 들어갈 목록 출력
"""
import csv
import datetime as dt
import glob
import json
import os
import re

BASE = os.path.dirname(os.path.abspath(__file__))
WINDOW_DAYS = 60
MATURE_DAYS = 3
MIN_SAMPLES = 12
TOP_N = 5


def _plain(t):
    return re.sub(r"<[^>]+>", "", t or "").strip()


def collect(today=None):
    today = today or dt.date.today()
    csv_path = os.path.join(BASE, "archive", "instagram_posts.csv")
    if not os.path.exists(csv_path):
        return []
    perf = {}
    with open(csv_path, encoding="utf-8") as f:
        for x in csv.DictReader(f):
            if x.get("media_product_type") == "REELS" and x.get("ig_reels_avg_watch_time") and x.get("reach"):
                perf[(x.get("caption") or "")[:25]] = x
    rows = []
    for path in glob.glob(os.path.join(BASE, "archive", "*", "*-reel[0-9]-*.json")):
        name = os.path.basename(path)
        try:
            day = dt.date.fromisoformat(name[:10])
        except ValueError:
            continue
        if not (MATURE_DAYS <= (today - day).days <= WINDOW_DAYS):
            continue
        try:
            c = json.load(open(path, encoding="utf-8")).get("content") or {}
        except Exception:
            continue
        scenes = c.get("scenes") or []
        if not scenes or any(s.get("still") for s in scenes):
            continue
        x = perf.get((c.get("caption") or "")[:25])
        if not x:
            continue
        try:
            watch = float(x["ig_reels_avg_watch_time"]) / 1000
        except ValueError:
            continue
        hook = _plain(scenes[0].get("narration"))
        if hook:
            rows.append({"day": day.isoformat(), "hook": hook, "topic": _plain(c.get("topic")), "watch": watch})
    return rows


def prompt_block(today=None):
    rows = collect(today)
    if len(rows) < MIN_SAMPLES:
        return ""
    rows.sort(key=lambda r: r["watch"], reverse=True)
    top, bottom = rows[:TOP_N], rows[-TOP_N:]
    line = lambda r: f'  - "{r["hook"]}" (평균 {r["watch"]:.1f}초, 주제: {r["topic"][:30]})'
    return ("\n[이 채널 실측 — 최근 {n}편 중 평균 시청 상·하위, 매주 갱신]\n"
            "오래 본 첫 문장:\n{top}\n"
            "바로 넘긴 첫 문장:\n{bottom}\n"
            "첫 문장 형식만이 아니라 주제가 누구에게 해당하는지(대부분의 사람인지, 특정 지역·해외·일부 직군뿐인지)도 함께 비교해서 "
            "'오래 본' 쪽에 가까운 주제와 첫 문장을 골라라. 문장을 그대로 베끼지는 마라.\n").format(
        n=len(rows), top="\n".join(map(line, top)), bottom="\n".join(map(line, bottom)))


if __name__ == "__main__":
    block = prompt_block()
    print(block or f"(표본 부족: {len(collect())}편 < {MIN_SAMPLES}편 — 프롬프트에 넣지 않음)")
