"""
릴스 영상 조립기 (v2).
  - 콘텐츠 장면: 사진(Ken Burns 줌) 위에 고정 자막/로고 오버레이 + 나레이션
  - 아웃트로 장면: 검정 배경 + 로고(정지) + 나레이션(좋아요/팔로우), 자막 없음
  -> output/reel{idx}/reel.mp4
"""
import os
import re
import sys
import json
import math
import subprocess
from pathlib import Path

import narrate


def tts_text(narration):
    """나레이션에서 <b> 등 HTML 태그·마크다운·글자수 메모 제거 (성우가 기호를 읽지 않도록)"""
    t = re.sub(r'<[^>]+>', '', narration or '')
    t = re.sub(r'\s*\(\s*\d+\s*자\s*\)\s*', '', t)
    t = t.replace("**", "").replace("__", "")
    # 계정 핸들은 자막엔 @glend_kr로 남기되, 성우는 "글렌드"라고만 읽게 한다.
    # (그대로 두면 "골뱅이 글렌드 케이알"로 읽어서 어색함)
    t = re.sub(r'@\s*glend[_\s]*kr', '글렌드', t, flags=re.IGNORECASE)
    t = re.sub(r'@\s*glend', '글렌드', t, flags=re.IGNORECASE)
    return t.strip()

BASE = Path(__file__).parent
POST_INDEX = sys.argv[1] if len(sys.argv) > 1 else "1"
OUT = BASE / "output" / f"reel{POST_INDEX}"
OUT.mkdir(parents=True, exist_ok=True)
MUSIC = BASE / "assets" / "music" / "bg.mp3"

FPS = 30
PAD_SEC = 0.5
MIN_SCENE_SEC = 2.0
OUTRO_SEC = 3.0   # 로고 아웃트로 길이(나레이션 없이 음악만)

from content_io import load_content
content = load_content(f"reel_content_{POST_INDEX}.json")
scenes = content["scenes"]


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print("[ffmpeg 오류]", " ".join(cmd))
        print(r.stderr[-1800:])
        raise SystemExit(1)
    return r


def audio_duration(path):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", path],
        capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


try:
    CUTS = json.loads((OUT / "cuts.json").read_text(encoding="utf-8"))
except Exception:
    CUTS = {}

clip_paths = []
hook_clip_sec = None
for i, scene in enumerate(scenes, start=1):
    is_outro = bool(scene.get("outro"))
    is_hook = (i == 1) and not is_outro
    is_static = is_outro or is_hook   # 후킹/아웃트로는 줌 없이 정지 화면

    # 나레이션 생성 (아웃트로는 무음 트랙)
    narr = OUT / f"narr{i}.mp3"
    if scene.get("silent") or not tts_text(scene.get("narration", "")):
        print(f"[scene{i}] 무음 아웃트로 ({OUTRO_SEC}초)")
        run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
             "-t", f"{OUTRO_SEC:.2f}", "-c:a", "libmp3lame", str(narr)])
    else:
        print(f"[scene{i}] 나레이션 생성... ({narrate.ENGINE})")
        narrate.synthesize(tts_text(scene["narration"]), str(narr))
    dur = max(MIN_SCENE_SEC, audio_duration(str(narr)) + PAD_SEC)
    frames = int(math.ceil(dur * FPS))
    clip = OUT / f"clip{i}.mp4"

    if is_static:
        full = OUT / f"scene{i}_full.png"
        run([
            # 후킹은 그림 한 장을 zoompan이 d프레임으로 늘린다(-loop를 쓰면 입력 프레임마다 d배로 불어난다).
            "ffmpeg", "-y", *(["-i", str(full)] if is_hook else ["-loop", "1", "-t", f"{dur:.2f}", "-i", str(full)]),
            "-i", str(narr),
            # 후킹(첫 장면)은 정지 화면이었다 — 첫 3초에 움직임이 없다. 아주 천천히 다가가는 줌을 준다(2026-12-11).
            "-filter_complex", (f"[0:v]scale=3240:5760,zoompan=z='min(1.0+0.0005*on,1.04)':d={frames}:"
                                f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1080x1920:fps={FPS},setsar=1[v]")
                               if is_hook else f"[0:v]scale=1080:1920,setsar=1,fps={FPS}[v]",
            "-map", "[v]", "-map", "1:a",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "128k", "-shortest", str(clip),
        ])
    else:
        bg = OUT / f"scene{i}_bg.png"
        fg = OUT / f"scene{i}_fg.png"
        for f in (bg, fg):
            if not f.exists():
                print(f"[중단] {f} 없음. 먼저 render_reel.py 실행 필요.")
                raise SystemExit(1)
        # 자막이 두 화면으로 나뉘면(render_reel.py split_subtitle) 넘어가는 순간 배경도 확 당긴다 —
        # 6초 동안 멈춰 있던 화면에 2~4초마다 변화를 준다(2026-12-31, short-form-video 스킬의 pattern interrupt).
        fg2 = OUT / f"scene{i}_fg2.png"
        two = fg2.exists()
        cut = (dur - PAD_SEC) * CUTS.get(str(i), 0.5) if two else dur
        cf = int(cut * FPS)
        # 지터 방지: 큰 해상도로 먼저 확대한 뒤 zoompan(중앙 고정, 흔들림 없음).
        if two:
            zexpr = f"if(lt(on,{cf}),1.0+0.0006*on,1.14+0.0006*(on-{cf}))"
        elif i % 2 == 1:
            zexpr = "min(1.0+0.0009*on,1.12)"   # 줌인
        else:
            zexpr = "max(1.12-0.0009*on,1.0)"   # 줌아웃
        vf = (
            f"[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
            f"scale=3240:5760,"
            f"zoompan=z='{zexpr}':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"s=1080x1920:fps={FPS},setsar=1[z];"
        )
        inputs = ["-i", str(bg), "-loop", "1", "-t", f"{dur:.2f}", "-i", str(fg)]
        if two:
            inputs += ["-loop", "1", "-t", f"{dur:.2f}", "-i", str(fg2)]
            vf += (f"[z][1:v]overlay=0:0:enable='lt(t,{cut:.3f})'[y];"
                   f"[y][2:v]overlay=0:0:enable='gte(t,{cut:.3f})'[v]")
        else:
            vf += "[z][1:v]overlay=0:0[v]"
        run([
            "ffmpeg", "-y", *inputs, "-i", str(narr),
            "-filter_complex", vf,
            "-map", "[v]", "-map", f"{3 if two else 2}:a",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "128k", "-shortest", str(clip),
        ])

    clip_paths.append(clip)
    if is_hook:
        # 대조해야 할 변수는 '배정 라벨'이 아니라 실측 길이다.
        # 후킹이 5초인 줄 알았는데 실제로는 10.4초였던 적이 있어 반드시 실측을 남긴다.
        hook_clip_sec = dur
    print(f"  clip{i} OK ({dur:.1f}s){' [아웃트로]' if is_outro else ''}")

# 장면 이어붙이기
concat_list = OUT / "concat.txt"
concat_list.write_text("".join(f"file '{c.name}'\n" for c in clip_paths), encoding="utf-8")
joined = OUT / "joined.mp4"
run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list),
     "-c", "copy", str(joined)])

# 배경음악(있으면)
final = OUT / "reel.mp4"
if MUSIC.exists():
    print("배경음악 믹스 중...")
    run([
        "ffmpeg", "-y", "-i", str(joined), "-stream_loop", "-1", "-i", str(MUSIC),
        "-filter_complex",
        "[1:a]volume=0.10[m];[0:a][m]amix=inputs=2:duration=first:dropout_transition=3[a]",
        "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
        "-shortest", str(final),
    ])
else:
    print("(assets/music/bg.mp3 없음 → 나레이션만으로 진행)")
    os.replace(joined, final)

size_mb = final.stat().st_size / 1024 / 1024
total_sec = audio_duration(str(final))
print(f"\n🎬 완성! {final} ({size_mb:.1f}MB, {total_sec:.1f}초)")
_variant = (content.get("length_variant")
            or os.getenv("REEL_LENGTH", "").strip().lower() or "long")
_target = 60 if _variant == "mid" else 90
print(f"[길이 변형] {_variant} (목표 {_target}초)")
if _variant == "mid" and total_sec > 60:
    # mid는 '60초 안에'가 요구사항이라 초과는 미달보다 중요한 신호
    print(f"⚠️ {total_sec:.1f}초 — 60초를 넘었습니다. 나레이션 분량을 줄여야 합니다.")
elif total_sec < _target * 0.85:
    print(f"ℹ️ {total_sec:.0f}초 — {_variant} 목표({_target}초)에 못 미칩니다. 나레이션 분량을 확인하세요.")
if size_mb > 95:
    print("⚠️ 100MB 근접 — GitHub 푸시 제한 주의.")

# 사이드카: 아카이브가 나중에 읽어 성과와 대조한다 (reel_content_*.json은 gitignore라 소멸)
import json as _json
meta_path = OUT / "meta.json"
_meta = {}
if meta_path.exists():
    try: _meta = _json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception: _meta = {}
_meta.update({
    "hook_clip_sec": round(hook_clip_sec, 2) if hook_clip_sec else None,
    "total_sec": round(total_sec, 1),
    "scene_count": len(scenes),
    "length_variant": _variant,
    "hook_text": re.sub(r"<[^>]+>", "", (scenes[0].get("narration") or "")) if scenes else "",
})
meta_path.write_text(_json.dumps(_meta, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"[메타] 후킹 {_meta['hook_clip_sec']}초 / 전체 {_meta['total_sec']}초 / 장면 {_meta['scene_count']}개")
