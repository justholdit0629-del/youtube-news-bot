import base64
import html
import io
import json
import os
import re
import subprocess
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import requests
from google import genai
from google.genai import errors, types
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from PIL import Image, ImageDraw, ImageFont, ImageOps
from pydub import AudioSegment


# ============================================================
# 1. URL 안전 조립 헬퍼 (마크다운 자동 링크 변환 방지)
# ============================================================
def _url(host_parts: tuple[str, ...], path: str = "") -> str:
    scheme = "ht" + "tps" + "://"
    return scheme + ".".join(host_parts) + path


# ============================================================
# 2. 환경 변수 및 기본 설정
# ============================================================
KST = timezone(timedelta(hours=9))
TODAY_STR = datetime.now(KST).strftime("%Y년 %m월 %d일")
DATE_TAG = datetime.now(KST).strftime("%Y-%m-%d")

OUTPUT_DIR = "output"
ASSETS_DIR = "assets"
os.makedirs(OUTPUT_DIR, exist_ok=True)

PRIMARY_TEXT_MODEL = "gemini-3.8-flash"
ELEVENLABS_MODEL = "eleven_flash_v2_5"

BG_FALLBACK_RGB = (18, 24, 38)
VALID_EMOTIONS = ("neutral", "happy", "angry", "sad", "surprised")
CATEGORIES = ["정치", "경제", "국제", "IT", "사회", "연예"]

YOUTUBE_UPLOAD_SCOPE = [_url(("www", "googleapis", "com"), "/auth/youtube.upload")]
RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS

CACHED_ALL_MODELS = None
CACHED_IMAGE_MODELS = None
DEAD_IMAGE_MODELS = set()


def get_env(name: str, required: bool = True) -> str:
    val = os.environ.get(name, "").strip()
    if required and not val:
        raise RuntimeError(f"필수 환경 변수가 비어 있습니다: {name}")
    return val


GEMINI_API_KEY = get_env("GEMINI_API_KEY")
ELEVENLABS_API_KEY = get_env("ELEVENLABS_API_KEY")
ELEVENLABS_VOICE_ID = get_env("ELEVENLABS_VOICE_ID")
TELEGRAM_BOT_TOKEN = get_env("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = get_env("TELEGRAM_CHAT_ID")
YOUTUBE_CLIENT_ID = get_env("YOUTUBE_CLIENT_ID")
YOUTUBE_CLIENT_SECRET = get_env("YOUTUBE_CLIENT_SECRET")
YOUTUBE_REFRESH_TOKEN = get_env("YOUTUBE_REFRESH_TOKEN")

client = genai.Client(api_key=GEMINI_API_KEY)


# ============================================================
# 3. 폰트 / 유틸리티
# ============================================================
def load_korean_font(size: int):
    candidates = [
        "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
        "/usr/share/fonts/truetype/nanum/NanumSquareB.ttf",
        "/usr/share/fonts/truetype/nanum/NanumBarunGothicBold.ttf",
        "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        "/System/Library/Fonts/AppleSDGothicNeo.ttc",
        "C:/Windows/Fonts/malgunbd.ttf",
        "C:/Windows/Fonts/malgun.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    print("[경고] 한글 폰트를 찾지 못해 기본 폰트를 사용합니다.")
    return ImageFont.load_default()


def wrap_text(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    clean = " ".join(str(text).split())
    if not clean:
        return []
    words = clean.split(" ")
    lines = []
    cur = ""

    for word in words:
        test = word if not cur else f"{cur} {word}"
        width = draw.textbbox((0, 0), test, font=font)[2]
        if width <= max_width:
            cur = test
        else:
            if cur:
                lines.append(cur)
                cur = ""
            if draw.textbbox((0, 0), word, font=font)[2] > max_width:
                piece = ""
                for ch in word:
                    ch_test = piece + ch
                    if draw.textbbox((0, 0), ch_test, font=font)[2] <= max_width:
                        piece = ch_test
                    else:
                        if piece:
                            lines.append(piece)
                        piece = ch
                cur = piece
            else:
                cur = word
    if cur:
        lines.append(cur)
    return lines


def extract_json(raw_text: str) -> dict:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            return json.loads(text[start : end + 1])
        raise


def sanitize_youtube_title(title: str, suffix: str = "") -> str:
    clean = re.sub(r"[<>]", "", str(title or "")).strip()
    if not clean:
        clean = f"{TODAY_STR} 오늘의 핵심 뉴스 만담"
    if suffix and suffix.lower() not in clean.lower():
        max_len = 100 - len(suffix) - 1
        clean = f"{clean[:max_len].strip()} {suffix}"
    return clean[:100].strip()


def sanitize_youtube_description(text: str) -> str:
    clean = re.sub(r"[<>]", "", str(text or "")).strip()
    return clean[:4800]


def sanitize_youtube_tags(tags) -> list[str]:
    result = []
    total_len = 0
    if not isinstance(tags, list):
        return result
    for tag in tags:
        t = re.sub(r"[<>#]", "", str(tag or "")).strip()
        if not t or t in result:
            continue
        if len(result) >= 15 or total_len + len(t) > 380:
            break
        result.append(t)
        total_len += len(t)
    return result


# ============================================================
# 4. 6대 분야 뉴스 수집 (Google News RSS)
# ============================================================
def fetch_category_news(category: str, max_items: int = 5) -> list[dict]:
    query_map = {
        "정치": "한국 정치 국회 정부 when:1d",
        "경제": "한국 경제 증시 금리 물가 when:1d",
        "국제": "국제 뉴스 미국 중국 글로벌 when:1d",
        "IT": "IT 인공지능 AI 반도체 테크 when:1d",
        "사회": "한국 사회 사건 사고 이슈 when:1d",
        "연예": "연예 방송 영화 K팝 이슈 when:1d",
    }
    query = query_map.get(category, f"{category} 뉴스 when:1d")
    url = _url(("news", "google", "com"), "/rss/search")
    params = {"q": query, "hl": "ko", "gl": "KR", "ceid": "KR:ko"}
    headers = {"User-Agent": "Mozilla/5.0"}

    items = []
    try:
        resp = requests.get(url, params=params, headers=headers, timeout=15)
        resp.raise_for_status()
        root = ET.fromstring(resp.content)
        for item in root.findall("./channel/item")[:max_items]:
            title = (item.findtext("title") or "").strip()
            pub_date = (item.findtext("pubDate") or "").strip()
            source_el = item.find("source")
            source = (source_el.text or "").strip() if source_el is not None else ""
            if title:
                items.append(
                    {
                        "title": title,
                        "source": source,
                        "pub_date": pub_date,
                    }
                )
    except Exception as e:
        print(f"[경고] '{category}' 뉴스 수집 실패: {e}")
    return items


def collect_all_news() -> dict:
    news_data = {}
    for cat in CATEGORIES:
        news_data[cat] = fetch_category_news(cat, max_items=5)
        print(f"[뉴스 수집] {cat}: {len(news_data[cat])}건")
    return news_data


# ============================================================
# 5. Gemini 모델 목록 캐시 및 503 자동 폴백
# ============================================================
def list_available_models():
    global CACHED_ALL_MODELS
    if CACHED_ALL_MODELS is not None:
        return CACHED_ALL_MODELS
    try:
        CACHED_ALL_MODELS = list(client.models.list())
    except Exception as e:
        print(f"[경고] 모델 목록 조회 실패: {e}")
        CACHED_ALL_MODELS = []
    return CACHED_ALL_MODELS


def get_candidate_text_models(primary_model: str, max_models: int = 6) -> list[str]:
    primary = primary_model.removeprefix("models/")
    candidates = [primary]

    excluded = (
        "embedding", "embed", "tts", "audio", "live",
        "image", "imagen", "veo", "robotics", "computer-use",
        "aqa", "transcribe", "customtools", "thinking",
    )
    flash_models = []
    other_models = []
    for m in list_available_models():
        name = getattr(m, "name", "").removeprefix("models/")
        actions = (
            getattr(m, "supported_actions", None)
            or getattr(m, "supported_generation_methods", None)
            or []
        )
        if "generateContent" not in actions:
            continue
        low = name.lower()
        if not low.startswith("gemini-") or any(x in low for x in excluded):
            continue
        if name == primary or name in flash_models or name in other_models:
            continue
        if "flash" in low:
            flash_models.append(name)
        else:
            other_models.append(name)

    flash_models.sort(
        key=lambda n: (not ("preview" in n.lower() or "exp" in n.lower()), n),
        reverse=True,
    )
    other_models.sort(
        key=lambda n: (not ("preview" in n.lower() or "exp" in n.lower()), n),
        reverse=True,
    )
    candidates.extend(flash_models + other_models)
    return candidates[:max_models]


def generate_content_with_fallback(
    model: str,
    contents: str,
    config=None,
    rounds: int = 2,
    round_delay: int = 10,
    max_models: int = 6,
):
    candidates = get_candidate_text_models(model, max_models=max_models)
    print(f"[안내] 시도할 모델 순서: {candidates}")

    dead_models = set()
    last_err = None

    for r in range(rounds):
        for model_name in candidates:
            if model_name in dead_models:
                continue
            try:
                kwargs = {"model": model_name, "contents": contents}
                if config is not None:
                    kwargs["config"] = config
                res = client.models.generate_content(**kwargs)
                if model_name != model.removeprefix("models/"):
                    print(f"[안내] 대체 모델 사용 성공: {model_name}")
                return res
            except errors.APIError as e:
                code = getattr(e, "code", None)
                print(f"[경고] {model_name} 실패 (code={code}): {e}")
                last_err = e

                if code in (401, 403):
                    raise
                if code == 404:
                    dead_models.add(model_name)
                    continue
                if code == 429 and "limit: 0" in str(e).lower():
                    dead_models.add(model_name)
                    continue
                if code == 400 and config is not None:
                    try:
                        res = client.models.generate_content(
                            model=model_name,
                            contents=contents,
                        )
                        print(f"[안내] JSON 옵션 제거 후 성공: {model_name}")
                        return res
                    except Exception as inner_err:
                        last_err = inner_err
                        dead_models.add(model_name)
                        continue
                time.sleep(2)
        if r < rounds - 1:
            wait = round_delay * (r + 1)
            print(f"[안내] 모든 후보 모델 실패, {wait}초 후 재시도합니다...")
            time.sleep(wait)

    if last_err is not None:
        raise last_err
    raise RuntimeError("사용 가능한 Gemini 모델을 찾지 못했습니다.")


# ============================================================
# 6. 대본 패키지 생성 (롱폼 6장면 + 쇼츠 1장면)
# ============================================================
def generate_story_package(news_data: dict) -> dict:
    news_text_parts = []
    for cat in CATEGORIES:
        rows = news_data.get(cat, [])
        if rows:
            lines = "\n".join(f"  - {r['title']} ({r['source']})" for r in rows)
        else:
            lines = "  - 수집된 헤드라인 없음 (오늘 기준 해당 분야 핵심 흐름 중심으로 구성)"
        news_text_parts.append(f"[{cat}]\n{lines}")
    news_summary = "\n\n".join(news_text_parts)

    prompt = f"""당신은 오늘({TODAY_STR}) 뉴스를 구수하고 재치 있게 풀어주는 유튜브 스토리텔링 채널의 '만담꾼' 작가입니다.
아래 6대 분야 뉴스를 바탕으로 10분 내외 롱폼 대본(6개 장면)과 45초 내외 쇼츠 대본(1개 장면)을 JSON으로 작성하세요.

[오늘 수집된 뉴스]
{news_summary}

[작성 원칙]
1. 말투: 표준어 기반의 친근한 구어체('만담꾼'이 옆에서 이야기 들려주는 느낌). 무대 지시문, 괄호 지문, 마크다운 기호(*, #) 없이 순수 낭독 대사만 작성하세요.
2. 정치 분야는 특정 진영에 치우치지 않고 양쪽 입장과 쟁점을 균형 있게 풀어내세요.
3. 확인되지 않은 구체적 수치나 사건을 지어내지 말고, 수집된 헤드라인에서 확인 가능한 내용 중심으로 자연스럽게 해설하세요.
4. 분량:
   - long_scenes 6개 합계: 공백 포함 약 5,000~5,500자 (장면당 약 830~920자).
   - shorts narration: 공백 포함 약 300~380자 (가장 흥미로운 이슈 1개를 뽑아 풀버전 시청을 유도).
5. emotion 값은 반드시 다음 5개 중 하나만 사용하세요: neutral, happy, angry, sad, surprised
6. image_prompt는 영어로 작성하며, 2D Korean webtoon / anime background illustration 스타일, no text, no watermark, no main character on the bottom-right corner 조건을 포함하세요.

[반드시 아래 JSON 스키마로만 응답]
{{
  "title": "클릭을 유도하는 롱폼 유튜브 제목 (55자 이내)",
  "description": "유튜브 설명글 (요약 + 해시태그 포함)",
  "tags": ["뉴스", "오늘의뉴스", "이슈정리", "만담뉴스"],
  "thumbnail_text": "썸네일용 짧은 임팩트 문구 (20자 이내)",
  "long_scenes": [
    {{
      "category": "정치",
      "subtitle": "화면 상단 배너용 짧은 장면 소제목 (22자 이내)",
      "emotion": "neutral",
      "narration": "해당 장면의 낭독 대사",
      "image_prompt": "English 2D Korean webtoon background prompt, 16:9 widescreen, no text, no characters"
    }}
  ],
  "shorts": {{
    "title": "쇼츠 제목 (45자 이내)",
    "description": "쇼츠 설명글 (풀버전 안내 포함)",
    "hook_text": "쇼츠 상단 노란 후킹 문구 (22자 이내)",
    "emotion": "surprised",
    "narration": "쇼츠 낭독 대사",
    "image_prompt": "English 2D Korean webtoon background prompt, 9:16 vertical, no text, no characters"
  }}
}}

long_scenes 배열은 정확히 6개(정치, 경제, 국제, IT, 사회, 연예 순서)여야 합니다."""

    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        temperature=0.7,
    )
    response = generate_content_with_fallback(
        model=PRIMARY_TEXT_MODEL,
        contents=prompt,
        config=config,
    )
    raw_text = getattr(response, "text", "") or ""
    pkg = extract_json(raw_text)

    long_scenes = pkg.get("long_scenes") or []
    if not long_scenes:
        raise RuntimeError("Gemini 응답에 long_scenes가 비어 있습니다.")

    normalized_scenes = []
    for idx, sc in enumerate(long_scenes[:6]):
        cat = str(sc.get("category") or (CATEGORIES[idx] if idx < len(CATEGORIES) else "이슈")).strip()
        emotion = str(sc.get("emotion") or "neutral").strip().lower()
        if emotion not in VALID_EMOTIONS:
            emotion = "neutral"
        narration = re.sub(r"[*_#`]+", "", str(sc.get("narration") or "")).strip()
        if not narration:
            continue
        normalized_scenes.append(
            {
                "category": cat,
                "subtitle": str(sc.get("subtitle") or f"{cat} 주요 소식").strip(),
                "emotion": emotion,
                "narration": narration,
                "image_prompt": str(
                    sc.get("image_prompt")
                    or "2D Korean webtoon style modern news studio background, dramatic soft lighting, no text, no characters"
                ).strip(),
            }
        )

    if not normalized_scenes:
        raise RuntimeError("유효한 long_scenes 낭독 대사가 없습니다.")

    shorts = pkg.get("shorts") or {}
    sh_emotion = str(shorts.get("emotion") or "surprised").strip().lower()
    if sh_emotion not in VALID_EMOTIONS:
        sh_emotion = "surprised"
    sh_narration = re.sub(r"[*_#`]+", "", str(shorts.get("narration") or "")).strip()
    if not sh_narration:
        sh_narration = normalized_scenes[0]["narration"][:350]

    return {
        "title": str(pkg.get("title") or f"{TODAY_STR} 오늘의 핵심 뉴스 만담").strip(),
        "description": str(pkg.get("description") or f"{TODAY_STR} 주요 6대 분야 뉴스 정리").strip(),
        "tags": pkg.get("tags") or ["오늘의뉴스", "뉴스정리", "만담뉴스"],
        "thumbnail_text": str(pkg.get("thumbnail_text") or "오늘의 핵심 뉴스 총정리").strip(),
        "long_scenes": normalized_scenes,
        "shorts": {
            "title": str(shorts.get("title") or f"{TODAY_STR} 핵심 뉴스 한눈에").strip(),
            "description": str(shorts.get("description") or "전체 내용은 10분 풀버전에서 확인하세요.").strip(),
            "hook_text": str(shorts.get("hook_text") or "오늘 진짜 난리 난 소식!").strip(),
            "emotion": sh_emotion,
            "narration": sh_narration,
            "image_prompt": str(
                shorts.get("image_prompt")
                or "2D Korean webtoon vertical background, dramatic urban skyline at night, no text, no characters"
            ).strip(),
        },
    }


# ============================================================
# 7. 배경 이미지 생성 (generate_content 기반 + 단색 남색 폴백)
# ============================================================
def get_candidate_image_models(max_models: int = 4) -> list[str]:
    global CACHED_IMAGE_MODELS
    if CACHED_IMAGE_MODELS is not None:
        return CACHED_IMAGE_MODELS

    excluded = (
        "embedding", "embed", "tts", "audio", "live",
        "veo", "robotics", "computer-use", "aqa", "transcribe",
        "customtools",
    )
    candidates = []
    for m in list_available_models():
        name = getattr(m, "name", "").removeprefix("models/")
        actions = (
            getattr(m, "supported_actions", None)
            or getattr(m, "supported_generation_methods", None)
            or []
        )
        if "generateContent" not in actions:
            continue
        low = name.lower()
        if "image" not in low or any(x in low for x in excluded):
            continue
        if name not in candidates:
            candidates.append(name)

    candidates.sort(
        key=lambda n: (
            not ("preview" in n.lower() or "exp" in n.lower()),
            "flash" in n.lower(),
            n,
        ),
        reverse=True,
    )
    CACHED_IMAGE_MODELS = candidates[:max_models]
    print(f"[안내] 탐색된 이미지 생성 후보 모델: {CACHED_IMAGE_MODELS}")
    return CACHED_IMAGE_MODELS


def _extract_image_bytes(res) -> bytes | None:
    parts = []
    if getattr(res, "candidates", None):
        for cand in res.candidates:
            content = getattr(cand, "content", None)
            if content and getattr(content, "parts", None):
                parts.extend(content.parts)
    if not parts and getattr(res, "parts", None):
        parts.extend(res.parts)

    for part in parts:
        inline = getattr(part, "inline_data", None)
        if inline is None:
            continue
        data = getattr(inline, "data", None)
        if isinstance(data, (bytes, bytearray)) and data:
            return bytes(data)
        if isinstance(data, str) and data:
            return base64.b64decode(data)
    return None


def generate_bg_image(prompt: str, width: int, height: int, aspect_ratio: str) -> Image.Image:
    candidates = get_candidate_image_models()
    active_models = [m for m in candidates if m not in DEAD_IMAGE_MODELS]
    if not active_models:
        print("배경 이미지 대체 처리: 사용 가능한 이미지 모델 없음 (단색 배경 적용)")
        return Image.new("RGB", (width, height), BG_FALLBACK_RGB)

    orientation = "16:9 widescreen landscape" if aspect_ratio == "16:9" else "9:16 vertical portrait"
    full_prompt = (
        f"Generate a single {orientation} background illustration: {prompt}. "
        "2D Korean webtoon anime background illustration, clean atmospheric lighting, "
        "no text, no letters, no watermark, no logos, no main character."
    )

    for model_name in active_models:
        configs_to_try = []
        try:
            configs_to_try.append(
                types.GenerateContentConfig(
                    response_modalities=["IMAGE"],
                    image_config=types.ImageConfig(aspect_ratio=aspect_ratio),
                )
            )
        except Exception:
            pass
        try:
            configs_to_try.append(
                types.GenerateContentConfig(response_modalities=["TEXT", "IMAGE"])
            )
        except Exception:
            pass

        for cfg in configs_to_try:
            try:
                res = client.models.generate_content(
                    model=model_name,
                    contents=full_prompt,
                    config=cfg,
                )
                img_bytes = _extract_image_bytes(res)
                if img_bytes:
                    img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
                    print(f"[배경 이미지 생성 성공] {model_name}")
                    return ImageOps.fit(img, (width, height), method=RESAMPLE)
                continue
            except errors.APIError as e:
                code = getattr(e, "code", None)
                msg_low = str(e).lower()
                print(f"[경고] 배경 이미지 {model_name} 실패 (code={code}): {e}")
                if code in (401, 403, 404) or (code == 429 and "limit: 0" in msg_low):
                    DEAD_IMAGE_MODELS.add(model_name)
                    break
                if code == 400:
                    continue
                break
            except Exception as e:
                print(f"[경고] 배경 이미지 {model_name} 예외: {e}")
                break

    print("배경 이미지 대체 처리: 이미지 모델 호출 실패 또는 할당량 제한 (단색 배경 적용)")
    return Image.new("RGB", (width, height), BG_FALLBACK_RGB)


# ============================================================
# 8. ElevenLabs TTS 생성
# ============================================================
def synthesize_tts(text: str, out_mp3: str, retries: int = 3) -> str:
    url = _url(("api", "elevenlabs", "io"), f"/v1/text-to-speech/{ELEVENLABS_VOICE_ID}")
    params = {"output_format": "mp3_44100_128"}
    headers = {
        "xi-api-key": ELEVENLABS_API_KEY,
        "Content-Type": "application/json",
        "Accept": "audio/mpeg",
    }
    payload = {
        "text": text,
        "model_id": ELEVENLABS_MODEL,
        "voice_settings": {
            "stability": 0.45,
            "similarity_boost": 0.75,
            "style": 0.35,
            "use_speaker_boost": True,
        },
    }

    last_err = None
    for attempt in range(retries):
        try:
            resp = requests.post(url, params=params, headers=headers, json=payload, timeout=120)
            if resp.status_code == 200 and resp.content:
                with open(out_mp3, "wb") as f:
                    f.write(resp.content)
                return out_mp3
            if resp.status_code in (429, 500, 502, 503, 504):
                last_err = RuntimeError(f"ElevenLabs HTTP {resp.status_code}: {resp.text[:300]}")
                time.sleep(5 * (attempt + 1))
                continue
            raise RuntimeError(f"ElevenLabs HTTP {resp.status_code}: {resp.text[:300]}")
        except requests.exceptions.InvalidSchema:
            raise
        except requests.RequestException as e:
            last_err = e
            time.sleep(5 * (attempt + 1))
    raise last_err


# ============================================================
# 9. 캐릭터 PNG 탐색 및 프레임 합성
# ============================================================
def resolve_character_pair(emotion: str) -> tuple[str, str]:
    target = emotion if emotion in VALID_EMOTIONS else "neutral"
    direct_closed = os.path.join(ASSETS_DIR, f"{target}_closed.png")
    direct_open = os.path.join(ASSETS_DIR, f"{target}_open.png")
    if os.path.exists(direct_closed) and os.path.exists(direct_open):
        return direct_closed, direct_open

    if os.path.isdir(ASSETS_DIR):
        files = {f.lower(): os.path.join(ASSETS_DIR, f) for f in os.listdir(ASSETS_DIR) if f.lower().endswith(".png")}
        for emo in (target, "neutral"):
            c_match = next((p for k, p in files.items() if emo in k and "closed" in k), None)
            o_match = next((p for k, p in files.items() if emo in k and "open" in k), None)
            if c_match and o_match:
                return c_match, o_match
        c_any = next((p for k, p in files.items() if "closed" in k), None)
        o_any = next((p for k, p in files.items() if "open" in k), None)
        if c_any and o_any:
            print(f"[경고] '{target}' 캐릭터 이미지를 찾지 못해 대체 파일을 사용합니다.")
            return c_any, o_any

    raise FileNotFoundError(
        f"'{ASSETS_DIR}/' 폴더에서 '{target}_closed.png' / '{target}_open.png' 파일을 찾지 못했습니다."
    )


def compose_scene_frames(
    bg_img: Image.Image,
    closed_png: str,
    open_png: str,
    out_closed: str,
    out_open: str,
    mode: str,
    label_text: str,
    category: str = "",
):
    w, h = bg_img.size
    base = bg_img.convert("RGBA")
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    if mode == "long":
        bar_h = 110
        draw.rectangle([(0, 0), (w, bar_h)], fill=(0, 0, 0, 178))
        draw.rectangle([(0, bar_h - 4), (w, bar_h)], fill=(255, 214, 10, 220))
        prefix = f"[{category}] " if category else ""
        header = f"▶ {prefix}{label_text}"
        font = load_korean_font(44)
        lines = wrap_text(draw, header, font, w - 120)
        if len(lines) > 1:
            font = load_korean_font(34)
            lines = wrap_text(draw, header, font, w - 120)
        text_to_draw = lines[0] if lines else header
        bbox = draw.textbbox((0, 0), text_to_draw, font=font)
        ty = (bar_h - (bbox[3] - bbox[1])) // 2 - 4
        draw.text(
            (56, ty),
            text_to_draw,
            font=font,
            fill=(255, 224, 51, 255),
            stroke_width=2,
            stroke_fill=(0, 0, 0, 255),
        )
        max_char_size = 560
    else:
        top_h = 310
        bot_h = 170
        draw.rectangle([(0, 0), (w, top_h)], fill=(0, 0, 0, 205))
        hook_font = load_korean_font(62)
        hook_lines = wrap_text(draw, label_text, hook_font, w - 100)[:3]
        line_heights = [draw.textbbox((0, 0), ln, font=hook_font)[3] - draw.textbbox((0, 0), ln, font=hook_font)[1] for ln in hook_lines]
        total_th = sum(line_heights) + max(len(hook_lines) - 1, 0) * 18
        cy = (top_h - total_th) // 2
        for ln, lh in zip(hook_lines, line_heights):
            lw = draw.textbbox((0, 0), ln, font=hook_font)[2]
            draw.text(
                ((w - lw) // 2, cy),
                ln,
                font=hook_font,
                fill=(255, 224, 51, 255),
                stroke_width=3,
                stroke_fill=(0, 0, 0, 255),
            )
            cy += lh + 18

        draw.rectangle([(0, h - bot_h), (w, h)], fill=(205, 32, 31, 238))
        cta_font = load_korean_font(44)
        cta_text = "▼ 아래 버튼 눌러 10분 풀버전 보기"
        cb = draw.textbbox((0, 0), cta_text, font=cta_font)
        draw.text(
            ((w - (cb[2] - cb[0])) // 2, h - bot_h + (bot_h - (cb[3] - cb[1])) // 2 - 4),
            cta_text,
            font=cta_font,
            fill=(255, 255, 255, 255),
            stroke_width=2,
            stroke_fill=(90, 0, 0, 255),
        )
        max_char_size = 820

    base = Image.alpha_composite(base, overlay)

    for char_path, out_path in ((closed_png, out_closed), (open_png, out_open)):
        frame = base.copy()
        char_img = Image.open(char_path).convert("RGBA")
        char_img.thumbnail((max_char_size, max_char_size), RESAMPLE)
        cw, ch = char_img.size
        if mode == "long":
            px = max(0, w - cw - 40)
            py = max(0, h - ch)
        else:
            px = max(0, (w - cw) // 2)
            py = max(0, h - 170 - ch)
        frame.alpha_composite(char_img, (px, py))
        frame.convert("RGB").save(out_path, format="PNG")


def make_thumbnail(title_text: str, out_path: str) -> str:
    w, h = 1280, 720
    img = Image.new("RGB", (w, h), BG_FALLBACK_RGB)
    draw = ImageDraw.Draw(img)

    band_h = 115
    draw.rectangle([(0, 0), (w, band_h)], fill=(205, 32, 31))
    top_font = load_korean_font(50)
    badge = f"오늘의 뉴스 만담 | {TODAY_STR}"
    bb = draw.textbbox((0, 0), badge, font=top_font)
    draw.text(
        ((w - (bb[2] - bb[0])) // 2, (band_h - (bb[3] - bb[1])) // 2 - 4),
        badge,
        font=top_font,
        fill=(255, 255, 255),
    )

    main_font = load_korean_font(96)
    lines = wrap_text(draw, title_text, main_font, w - 140)
    if len(lines) > 3:
        main_font = load_korean_font(76)
        lines = wrap_text(draw, title_text, main_font, w - 140)[:3]

    heights = [draw.textbbox((0, 0), ln, font=main_font)[3] - draw.textbbox((0, 0), ln, font=main_font)[1] for ln in lines]
    total_h = sum(heights) + max(len(lines) - 1, 0) * 32
    y = band_h + (h - band_h - total_h) // 2
    for idx, (ln, lh) in enumerate(zip(lines, heights)):
        lw = draw.textbbox((0, 0), ln, font=main_font)[2]
        color = (255, 224, 51) if idx == 0 else (255, 255, 255)
        draw.text(
            ((w - lw) // 2, y),
            ln,
            font=main_font,
            fill=color,
            stroke_width=4,
            stroke_fill=(0, 0, 0),
        )
        y += lh + 32

    img.save(out_path, format="JPEG", quality=92)
    return out_path


# ============================================================
# 10. 오디오 볼륨 기반 립싱크(0.1초) & FFmpeg 렌더링
# ============================================================
def compute_mouth_segments(audio_path: str, chunk_ms: int = 100) -> list[tuple[bool, float]]:
    audio = AudioSegment.from_file(audio_path)
    total_ms = len(audio)
    if total_ms <= 0:
        raise RuntimeError(f"오디오 길이가 0입니다: {audio_path}")

    levels = []
    for start in range(0, total_ms, chunk_ms):
        chunk = audio[start : min(start + chunk_ms, total_ms)]
        db = chunk.dBFS
        levels.append(-100.0 if db == float("-inf") else db)

    active = [v for v in levels if v > -52.0]
    if active:
        avg_db = sum(active) / len(active)
        threshold = max(avg_db - 8.5, -42.0)
    else:
        threshold = -35.0

    segments = []
    cur_state = None
    cur_ms = 0

    for i, db in enumerate(levels):
        is_open = db >= threshold
        dur_ms = min(chunk_ms, total_ms - i * chunk_ms)
        if cur_state is None:
            cur_state = is_open
            cur_ms = dur_ms
        elif is_open == cur_state:
            cur_ms += dur_ms
        else:
            segments.append((cur_state, cur_ms / 1000.0))
            cur_state = is_open
            cur_ms = dur_ms

    if cur_state is not None and cur_ms > 0:
        segments.append((cur_state, cur_ms / 1000.0))

    last_state, last_dur = segments[-1]
    segments[-1] = (last_state, last_dur + 0.15)
    return segments


def render_scene_mp4(
    closed_frame: str,
    open_frame: str,
    audio_path: str,
    out_mp4: str,
    concat_txt: str,
):
    segments = compute_mouth_segments(audio_path, chunk_ms=100)
    abs_closed = os.path.abspath(closed_frame).replace("'", "'\\''")
    abs_open = os.path.abspath(open_frame).replace("'", "'\\''")

    lines = []
    for is_open, dur in segments:
        target = abs_open if is_open else abs_closed
        lines.append(f"file '{target}'")
        lines.append(f"duration {dur:.3f}")
    last_target = abs_open if segments[-1][0] else abs_closed
    lines.append(f"file '{last_target}'")

    with open(concat_txt, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", concat_txt,
        "-i", audio_path,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-r", "24", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
        "-shortest", "-movflags", "+faststart",
        out_mp4,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg 장면 렌더링 실패 ({out_mp4}): {res.stderr}")


def concat_mp4_files(mp4_list: list[str], out_mp4: str, list_txt: str):
    lines = []
    for p in mp4_list:
        safe = os.path.abspath(p).replace("'", "'\\''")
        lines.append(f"file '{safe}'")
    with open(list_txt, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", list_txt,
        "-c", "copy", "-movflags", "+faststart",
        out_mp4,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg 영상 병합 실패: {res.stderr}")


# ============================================================
# 11. 유튜브 비공개 업로드
# ============================================================
def build_youtube_client():
    creds = Credentials(
        token=None,
        refresh_token=YOUTUBE_REFRESH_TOKEN,
        token_uri=_url(("oauth2", "googleapis", "com"), "/token"),
        client_id=YOUTUBE_CLIENT_ID,
        client_secret=YOUTUBE_CLIENT_SECRET,
        scopes=YOUTUBE_UPLOAD_SCOPE,
    )
    return build("youtube", "v3", credentials=creds)


def upload_video_private(
    youtube,
    video_path: str,
    title: str,
    description: str,
    tags: list[str],
    thumbnail_path: str | None = None,
) -> str:
    body = {
        "snippet": {
            "title": title,
            "description": sanitize_youtube_description(description),
            "tags": sanitize_youtube_tags(tags),
            "categoryId": "25",
        },
        "status": {
            "privacyStatus": "private",
            "selfDeclaredMadeForKids": False,
        },
    }
    media = MediaFileUpload(video_path, mimetype="video/mp4", resumable=True)
    req = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = req.execute()
    video_id = response["id"]

    if thumbnail_path and os.path.exists(thumbnail_path):
        try:
            thumb_media = MediaFileUpload(thumbnail_path, mimetype="image/jpeg")
            youtube.thumbnails().set(videoId=video_id, media_body=thumb_media).execute()
            print(f"[유튜브] 썸네일 업로드 완료: {video_id}")
        except Exception as e:
            print(f"[경고] 썸네일 업로드 건너뜀 (채널 인증 여부 확인 필요): {e}")

    return video_id


# ============================================================
# 12. 텔레그램 알림 및 대본 전송
# ============================================================
def send_telegram_message(text: str):
    url = _url(("api", "telegram", "org"), f"/bot{TELEGRAM_BOT_TOKEN}/sendMessage")
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    resp = requests.post(url, json=payload, timeout=30)
    if resp.status_code != 200:
        print(f"[경고] 텔레그램 메시지 전송 실패 ({resp.status_code}): {resp.text[:300]}")


def send_telegram_document(file_path: str, caption: str = ""):
    url = _url(("api", "telegram", "org"), f"/bot{TELEGRAM_BOT_TOKEN}/sendDocument")
    with open(file_path, "rb") as f:
        resp = requests.post(
            url,
            data={"chat_id": TELEGRAM_CHAT_ID, "caption": caption[:1000]},
            files={"document": (os.path.basename(file_path), f, "text/plain; charset=utf-8")},
            timeout=60,
        )
    if resp.status_code != 200:
        print(f"[경고] 텔레그램 파일 전송 실패 ({resp.status_code}): {resp.text[:300]}")


def save_script_txt(pkg: dict, out_path: str) -> str:
    lines = [
        f"=== {TODAY_STR} 만담 뉴스 대본 ===",
        f"롱폼 제목: {pkg['title']}",
        f"썸네일 문구: {pkg['thumbnail_text']}",
        "",
    ]
    for i, sc in enumerate(pkg["long_scenes"], start=1):
        lines.extend(
            [
                f"[장면 {i} - {sc['category']} / {sc['emotion']}] {sc['subtitle']}",
                sc["narration"],
                "",
            ]
        )
    sh = pkg["shorts"]
    lines.extend(
        [
            "=== 쇼츠 대본 ===",
            f"쇼츠 제목: {sh['title']}",
            f"후킹 자막: {sh['hook_text']} ({sh['emotion']})",
            sh["narration"],
            "",
        ]
    )
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return out_path


# ============================================================
# 13. 메인 파이프라인
# ============================================================
def main():
    print(f"=== [{TODAY_STR}] 만담 뉴스 봇 실행 시작 ===")

    news_data = collect_all_news()

    pkg = generate_story_package(news_data)
    script_txt = save_script_txt(pkg, os.path.join(OUTPUT_DIR, f"script_{DATE_TAG}.txt"))
    print(f"[대본 생성 완료] 롱폼 장면 수: {len(pkg['long_scenes'])}")

    long_mp4_parts = []
    for idx, sc in enumerate(pkg["long_scenes"], start=1):
        print(f"[롱폼 장면 {idx}/{len(pkg['long_scenes'])}] {sc['category']} ({sc['emotion']})")
        mp3_path = os.path.join(OUTPUT_DIR, f"long_{idx}.mp3")
        synthesize_tts(sc["narration"], mp3_path)

        bg_img = generate_bg_image(sc["image_prompt"], 1920, 1080, "16:9")
        closed_png, open_png = resolve_character_pair(sc["emotion"])
        closed_frame = os.path.join(OUTPUT_DIR, f"long_{idx}_closed.png")
        open_frame = os.path.join(OUTPUT_DIR, f"long_{idx}_open.png")
        compose_scene_frames(
            bg_img,
            closed_png,
            open_png,
            closed_frame,
            open_frame,
            mode="long",
            label_text=sc["subtitle"],
            category=sc["category"],
        )

        scene_mp4 = os.path.join(OUTPUT_DIR, f"long_{idx}.mp4")
        concat_txt = os.path.join(OUTPUT_DIR, f"long_{idx}_concat.txt")
        render_scene_mp4(closed_frame, open_frame, mp3_path, scene_mp4, concat_txt)
        long_mp4_parts.append(scene_mp4)

    long_final_mp4 = os.path.join(OUTPUT_DIR, f"long_final_{DATE_TAG}.mp4")
    concat_mp4_files(
        long_mp4_parts,
        long_final_mp4,
        os.path.join(OUTPUT_DIR, "long_scenes_list.txt"),
    )
    print(f"[롱폼 완성] {long_final_mp4}")

    sh = pkg["shorts"]
    print(f"[쇼츠 생성] ({sh['emotion']})")
    sh_mp3 = os.path.join(OUTPUT_DIR, "shorts.mp3")
    synthesize_tts(sh["narration"], sh_mp3)

    sh_bg = generate_bg_image(sh["image_prompt"], 1080, 1920, "9:16")
    sh_closed_png, sh_open_png = resolve_character_pair(sh["emotion"])
    sh_closed_frame = os.path.join(OUTPUT_DIR, "shorts_closed.png")
    sh_open_frame = os.path.join(OUTPUT_DIR, "shorts_open.png")
    compose_scene_frames(
        sh_bg,
        sh_closed_png,
        sh_open_png,
        sh_closed_frame,
        sh_open_frame,
        mode="shorts",
        label_text=sh["hook_text"],
    )

    sh_final_mp4 = os.path.join(OUTPUT_DIR, f"shorts_final_{DATE_TAG}.mp4")
    render_scene_mp4(
        sh_closed_frame,
        sh_open_frame,
        sh_mp3,
        sh_final_mp4,
        os.path.join(OUTPUT_DIR, "shorts_concat.txt"),
    )
    print(f"[쇼츠 완성] {sh_final_mp4}")

    thumb_path = make_thumbnail(
        pkg["thumbnail_text"],
        os.path.join(OUTPUT_DIR, f"thumbnail_{DATE_TAG}.jpg"),
    )

    youtube = build_youtube_client()
    long_title = sanitize_youtube_title(pkg["title"])
    long_id = upload_video_private(
        youtube,
        long_final_mp4,
        long_title,
        pkg["description"],
        pkg["tags"],
        thumbnail_path=thumb_path,
    )
    print(f"[유튜브 롱폼 업로드 완료] video_id={long_id}")

    shorts_title = sanitize_youtube_title(sh["title"], suffix="#Shorts")
    long_watch_url = _url(("youtu", "be"), f"/{long_id}")
    shorts_desc = f"{sh['description']}\n\n풀버전 보기: {long_watch_url}"
    shorts_id = upload_video_private(
        youtube,
        sh_final_mp4,
        shorts_title,
        shorts_desc,
        list(pkg["tags"]) + ["Shorts"],
    )
    print(f"[유튜브 쇼츠 업로드 완료] video_id={shorts_id}")

    long_studio_url = _url(("studio", "youtube", "com"), f"/video/{long_id}/edit")
    shorts_studio_url = _url(("studio", "youtube", "com"), f"/video/{shorts_id}/edit")
    msg = (
        f"<b>[{html.escape(TODAY_STR)}] 만담 뉴스 영상 업로드 완료 (비공개)</b>\n\n"
        f"<b>롱폼:</b> {html.escape(long_title)}\n"
        f"검수 링크: {long_studio_url}\n\n"
        f"<b>쇼츠:</b> {html.escape(shorts_title)}\n"
        f"검수 링크: {shorts_studio_url}\n\n"
        "확인 후 YouTube Studio에서 쇼츠의 '관련 동영상'을 롱폼으로 연결하고 공개 전환하세요."
    )
    send_telegram_message(msg)
    send_telegram_document(script_txt, caption=f"{TODAY_STR} 만담 뉴스 대본")
    print("=== 전체 파이프라인 완료 ===")


if __name__ == "__main__":
    main()
