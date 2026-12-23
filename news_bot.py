import os
import re
import json
import html
import textwrap
import calendar
import subprocess
import feedparser
import requests
from io import BytesIO
from datetime import datetime, timedelta, timezone
from PIL import Image, ImageDraw, ImageFont
from pydub import AudioSegment
from google import genai
from google.genai import types
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

# 환경변수
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
ELEVENLABS_API_KEY = os.environ["ELEVENLABS_API_KEY"]
ELEVENLABS_VOICE_ID = os.environ.get("ELEVENLABS_VOICE_ID", "pNInz6obpgDQGcFmaJgB")
TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
YOUTUBE_CLIENT_ID = os.environ["YOUTUBE_CLIENT_ID"]
YOUTUBE_CLIENT_SECRET = os.environ["YOUTUBE_CLIENT_SECRET"]
YOUTUBE_REFRESH_TOKEN = os.environ["YOUTUBE_REFRESH_TOKEN"]

client = genai.Client(api_key=GEMINI_API_KEY)

RSS_FEEDS = {
    "정치": ["https://www.yna.co.kr/rss/politics.xml"],
    "경제": ["https://www.yna.co.kr/rss/economy.xml"],
    "국제": ["https://www.yna.co.kr/rss/international.xml"],
    "IT/과학": ["https://www.yna.co.kr/rss/industry.xml"],
    "사회": ["https://www.yna.co.kr/rss/society.xml"],
    "연예": [
        "https://www.yna.co.kr/rss/entertainment.xml",
        "https://www.yna.co.kr/rss/culture.xml",
    ],
}

FONT_BOLD = "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf"


def clean_html(raw_text):
    if not raw_text:
        return ""
    text = html.unescape(raw_text)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def is_recent_entry(entry, hours=30):
    parsed_time = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed_time:
        return True
    entry_dt = datetime.fromtimestamp(calendar.timegm(parsed_time), tz=timezone.utc)
    return entry_dt >= datetime.now(timezone.utc) - timedelta(hours=hours)


def fetch_yesterday_news(max_per_category=12):
    collected = []
    for category, urls in RSS_FEEDS.items():
        items, seen = [], set()
        for url in urls:
            feed = feedparser.parse(url)
            for entry in feed.entries:
                if len(items) >= max_per_category:
                    break
                if not is_recent_entry(entry, hours=30):
                    continue
                title = clean_html(entry.get("title", ""))
                summary = clean_html(entry.get("summary", ""))[:600]
                if title and title not in seen:
                    seen.add(title)
                    items.append(f"- {title}\n  내용: {summary}")
            if len(items) >= max_per_category:
                break
        if items:
            collected.append(f"\n### [{category}]")
            collected.extend(items)
    return "\n".join(collected)


def generate_story_package(news_text):
    today_str = datetime.now(timezone(timedelta(hours=9))).strftime("%Y년 %m월 %d일")
    prompt = f"""
너는 {today_str} 아침, 어제 하루 대한민국과 전 세계에서 벌어진 일들을 한 편의 10분짜리 대서사극(롱폼)과 45초짜리 강렬한 미끼 영상(쇼츠)으로 들려주는 '만담꾼 스토리텔러'야.

[롱폼 미션]
1. 정치, 경제, 국제, IT/과학, 사회, 연예 중 핵심 사건 4~5건(정치·경제·연예 각 1건 이상 필수)을 하나의 거대한 테마로 엮어라.
2. 전체 이야기를 정확히 **6개의 장면(scenes)**으로 나누어라.
   - 장면1: 오프닝 & 오늘의 테마 (emotion: surprised)
   - 장면2: 정치·국제 - 겉뜻 vs 속뜻, 여야 균형 풍자 (emotion: angry)
   - 장면3: 경제·사회 - 지갑과 현실, 구체적 수치 (emotion: sad)
   - 장면4: 분위기 전환 & IT/신기한 소식 (emotion: neutral)
   - 장면5: 화제의 연예 뉴스 - 대중 심리와 유쾌한 비유 (emotion: happy)
   - 장면6: 대서사 클로징 & 댓글 유도 질문 (emotion: neutral)
3. 각 장면의 `narration`은 공백 포함 800~950자(전체 약 5,000~5,500자)로, TTS가 읽을 순수 한국어 대사만 넣어라.
4. 각 장면의 `image_prompt`는 영문 2D 한국 웹툰/애니 배경 프롬프트로 작성해라. ("no text, no letters")

[쇼츠(Shorts) 미션 - 롱폼 유입용]
1. 어제 뉴스 중 가장 충격적이거나 어이없는 핵심 사건 1건을 골라 40~45초 분량(공백 포함 300~380자)의 빠른 호흡 대본(`narration`)을 써라.
2. 마지막 문장은 반드시 **"과연 이 사건의 진짜 속뜻과 결말은? 10분 풀스토리는 아래 재생 버튼을 눌러 바로 확인하세요!"**로 끝내라.

반드시 아래 JSON 형식으로만 응답해라:
{{
  "title": "롱폼 클릭률 높은 유튜브 제목 (50자 이내)",
  "thumbnail_line1": "썸네일 첫째 줄 (10자 이내)",
  "thumbnail_line2": "썸네일 둘째 줄 (10자 이내)",
  "description": "롱폼 설명란 3줄 요약 + 해시태그 8개",
  "tags": ["뉴스스토리텔링", "만담뉴스", "아침뉴스", "시사", "경제", "연예"],
  "scenes": [
    {{
      "scene_title": "짧은 소제목 (15자 이내)",
      "emotion": "surprised",
      "image_prompt": "영문 2D 애니 배경 프롬프트, no text",
      "narration": "TTS가 읽을 순수 한국어 대사"
    }}
  ],
  "shorts": {{
    "title": "쇼츠 강렬한 제목 #Shorts (45자 이내)",
    "hook_text": "쇼츠 화면 상단 굵은 자막 (18자 이내)",
    "emotion": "angry",
    "image_prompt": "쇼츠용 세로 2D 애니 배경 프롬프트, no text",
    "narration": "45초 쇼츠 대본 (마지막에 아래 재생 버튼 클릭 유도 포함)"
  }}
}}

[수집된 전날 뉴스]
{news_text}
"""
    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
        config=types.GenerateContentConfig(response_mime_type="application/json"),
    )
    return json.loads(response.text)


def generate_elevenlabs_audio(text, out_path):
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{ELEVENLABS_VOICE_ID}"
    headers = {"xi-api-key": ELEVENLABS_API_KEY, "Content-Type": "application/json"}
    payload = {
        "text": re.sub(r"[*#`>_]", "", text),
        "model_id": "eleven_flash_v2_5",
        "voice_settings": {"stability": 0.45, "similarity_boost": 0.75, "style": 0.35},
    }
    res = requests.post(url, headers=headers, json=payload, timeout=120)
    res.raise_for_status()
    with open(out_path, "wb") as f:
        f.write(res.content)


def load_character(emotion, mouth_state, max_size):
    path = f"assets/char_{emotion}_{mouth_state}.png"
    if not os.path.exists(path):
        path = f"assets/char_neutral_{mouth_state}.png"
    if not os.path.exists(path):
        return None
    char_img = Image.open(path).convert("RGBA")
    char_img.thumbnail((max_size, max_size))
    return char_img


def generate_bg_image(prompt, aspect_ratio, size):
    try:
        res = client.models.generate_images(
            model="imagen-3.0-generate-002",
            prompt=f"{prompt}, 2D Korean webtoon anime style, cinematic lighting, no text, no watermark",
            config=types.GenerateImagesConfig(number_of_images=1, aspect_ratio=aspect_ratio),
        )
        img = Image.open(BytesIO(res.generated_images[0].image.image_bytes)).convert("RGBA")
        return img.resize(size)
    except Exception as e:
        print(f"배경 이미지 대체 처리: {e}")
        return Image.new("RGBA", size, (18, 24, 38, 255))


def build_longform_frames(scene, prefix):
    base = generate_bg_image(scene["image_prompt"], "16:9", (1920, 1080))
    overlay = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    draw.rectangle([(0, 0), (1920, 110)], fill=(15, 20, 32, 195))
    font_hdr = ImageFont.truetype(FONT_BOLD, 44)
    draw.text((60, 30), f"🎬 {scene['scene_title']}", font=font_hdr, fill=(255, 225, 70, 255))
    base = Image.alpha_composite(base, overlay)

    emotion = scene.get("emotion", "neutral")
    out_paths = {}
    for state in ("closed", "open"):
        frame = base.copy()
        char_img = load_character(emotion, state, 560)
        if char_img:
            frame.alpha_composite(char_img, (1920 - char_img.width - 30, 1080 - char_img.height))
        p = f"{prefix}_{state}.png"
        frame.convert("RGB").save(p)
        out_paths[state] = p
    return out_paths["closed"], out_paths["open"]


def build_shorts_frames(shorts_pkg, prefix):
    base = generate_bg_image(shorts_pkg["image_prompt"], "9:16", (1080, 1920))
    overlay = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # 상단 후킹 배너
    draw.rectangle([(0, 140), (1080, 420)], fill=(15, 20, 32, 215))
    font_hook = ImageFont.truetype(FONT_BOLD, 68)
    lines = textwrap.wrap(shorts_pkg["hook_text"], width=11)
    y_pos = 190 if len(lines) > 1 else 240
    for line in lines[:2]:
        draw.text((80, y_pos), line, font=font_hook, fill=(255, 225, 60, 255))
        y_pos += 90

    # 하단 롱폼 클릭 유도 배너
    draw.rectangle([(0, 1520), (1080, 1660)], fill=(200, 35, 51, 225))
    font_cta = ImageFont.truetype(FONT_BOLD, 46)
    draw.text((130, 1565), "👇 아래 버튼 눌러 10분 풀버전 보기", font=font_cta, fill=(255, 255, 255, 255))
    base = Image.alpha_composite(base, overlay)

    emotion = shorts_pkg.get("emotion", "angry")
    out_paths = {}
    for state in ("closed", "open"):
        frame = base.copy()
        char_img = load_character(emotion, state, 820)
        if char_img:
            frame.alpha_composite(char_img, ((1080 - char_img.width) // 2, 1520 - char_img.height))
        p = f"{prefix}_{state}.png"
        frame.convert("RGB").save(p)
        out_paths[state] = p
    return out_paths["closed"], out_paths["open"]


def render_lipsync_clip(closed_img, open_img, audio_path, out_clip, width, height):
    """오디오 볼륨을 0.1초 단위로 분석해 말할 때마다 입을 벌리는 립싱크 클립 생성"""
    audio = AudioSegment.from_file(audio_path)
    chunk_ms = 100  # 0.1초 단위
    threshold = max(audio.dBFS - 14, -42.0)

    segments = []
    for i in range(0, len(audio), chunk_ms):
        chunk = audio[i : i + chunk_ms]
        is_open = chunk.dBFS > threshold
        dur_sec = len(chunk) / 1000.0
        if segments and segments[-1][0] == is_open:
            segments[-1][1] += dur_sec
        else:
            segments.append([is_open, dur_sec])

    concat_txt = f"{out_clip}_lip.txt"
    with open(concat_txt, "w", encoding="utf-8") as f:
        for is_open, dur in segments:
            img = open_img if is_open else closed_img
            f.write(f"file '{img}'\n")
            f.write(f"duration {dur:.3f}\n")
        # FFmpeg concat 마지막 프레임 누락 방지
        last_img = open_img if segments[-1][0] else closed_img
        f.write(f"file '{last_img}'\n")

    subprocess.run([
        "ffmpeg", "-y",
        "-f", "concat", "-safe", "0", "-i", concat_txt,
        "-i", audio_path,
        "-vf", f"scale={width}:{height}",
        "-r", "25",
        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k",
        "-shortest", out_clip,
    ], check=True)


def create_thumbnail(line1, line2):
    today_label = datetime.now(timezone(timedelta(hours=9))).strftime("%Y.%m.%d 아침 대서사 뉴스")
    thumb = Image.new("RGB", (1280, 720), color=(18, 24, 38))
    draw = ImageDraw.Draw(thumb)
    draw.rectangle([(0, 0), (1280, 110)], fill=(200, 35, 51))
    font_top = ImageFont.truetype(FONT_BOLD, 46)
    font_main = ImageFont.truetype(FONT_BOLD, 92)
    draw.text((60, 28), f"🔴 {today_label}", font=font_top, fill=(255, 255, 255))
    draw.text((80, 220), line1, font=font_main, fill=(255, 220, 40))
    draw.text((80, 380), line2, font=font_main, fill=(255, 255, 255))
    thumb.save("thumbnail.png")


def get_youtube_client():
    creds = Credentials(
        token=None,
        refresh_token=YOUTUBE_REFRESH_TOKEN,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=YOUTUBE_CLIENT_ID,
        client_secret=YOUTUBE_CLIENT_SECRET,
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    return build("youtube", "v3", credentials=creds)


def upload_video(youtube, file_path, title, description, tags, thumb_path=None):
    body = {
        "snippet": {
            "title": title[:95],
            "description": description,
            "tags": tags,
            "categoryId": "25",
        },
        "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False},
    }
    media = MediaFileUpload(file_path, chunksize=-1, resumable=True, mimetype="video/mp4")
    video_id = youtube.videos().insert(part="snippet,status", body=body, media_body=media).execute()["id"]
    if thumb_path and os.path.exists(thumb_path):
        try:
            youtube.thumbnails().set(
                videoId=video_id,
                media_body=MediaFileUpload(thumb_path, mimetype="image/png"),
            ).execute()
        except Exception as e:
            print("썸네일 적용 건너뜀:", e)
    return video_id


def notify_telegram(pkg, long_id, shorts_id):
    full_script = "\n\n".join([f"[{s['scene_title']}]\n{s['narration']}" for s in pkg["scenes"]])
    full_script += f"\n\n=== [쇼츠 대본] ===\n{pkg['shorts']['narration']}"
    today_file = datetime.now(timezone(timedelta(hours=9))).strftime("%Y%m%d_news_script.txt")
    with open(today_file, "w", encoding="utf-8") as f:
        f.write(f"제목: {pkg['title']}\n\n{full_script}")

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendDocument"
    caption = (
        f"✅ 만담 립싱크 롱폼 + 쇼츠 비공개 업로드 완료!\n\n"
        f"🎥 롱폼: https://studio.youtube.com/video/{long_id}/edit\n"
        f"📱 쇼츠: https://studio.youtube.com/video/{shorts_id}/edit\n\n"
        f"👉 쇼츠 수정 화면 우측 '관련 동영상'에 오늘 롱폼을 연결한 뒤 둘 다 공개하세요!"
    )
    with open(today_file, "rb") as f:
        requests.post(url, data={"chat_id": TELEGRAM_CHAT_ID, "caption": caption}, files={"document": f}).raise_for_status()


if __name__ == "__main__":
    news_data = fetch_yesterday_news()
    if not news_data.strip():
        raise RuntimeError("수집된 뉴스가 없습니다.")

    pkg = generate_story_package(news_data)

    # 1. 롱폼 6개 장면 립싱크 클립 생성 및 합치기
    clip_files = []
    for idx, scene in enumerate(pkg["scenes"]):
        audio_p = f"scene_{idx}.mp3"
        clip_p = f"scene_{idx}.mp4"
        print(f"롱폼 장면 {idx+1}/{len(pkg['scenes'])} 생성 중...")
        generate_elevenlabs_audio(scene["narration"], audio_p)
        closed_img, open_img = build_longform_frames(scene, f"scene_{idx}")
        render_lipsync_clip(closed_img, open_img, audio_p, clip_p, 1920, 1080)
        clip_files.append(clip_p)

    with open("concat_list.txt", "w", encoding="utf-8") as f:
        for cf in clip_files:
            f.write(f"file '{cf}'\n")
    subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "concat_list.txt", "-c", "copy", "video.mp4"], check=True)
    create_thumbnail(pkg["thumbnail_line1"], pkg["thumbnail_line2"])

    # 2. 쇼츠(9:16) 립싱크 영상 생성
    print("쇼츠(9:16) 립싱크 영상 생성 중...")
    generate_elevenlabs_audio(pkg["shorts"]["narration"], "shorts.mp3")
    s_closed, s_open = build_shorts_frames(pkg["shorts"], "shorts")
    render_lipsync_clip(s_closed, s_open, "shorts.mp3", "shorts.mp4", 1080, 1920)

    # 3. 유튜브 업로드 (롱폼 + 쇼츠)
    youtube = get_youtube_client()
    long_id = upload_video(youtube, "video.mp4", pkg["title"], pkg["description"], pkg.get("tags", ["만담뉴스"]), "thumbnail.png")
    shorts_id = upload_video(youtube, "shorts.mp4", pkg["shorts"]["title"], f"{pkg['description']}\n#Shorts", ["Shorts", "만담뉴스", "아침뉴스"])

    notify_telegram(pkg, long_id, shorts_id)
    print(f"전체 완료! 롱폼: {long_id}, 쇼츠: {shorts_id}")
