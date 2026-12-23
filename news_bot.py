import html
import json
import math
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
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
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

# 크레딧 절약형 기본 모델 (더 강한 감정 연기를 원하면 "eleven_v4" 등으로 교체 가능)
ELEVENLABS_MODEL = "eleven_flash_v2_5"

# 음성 배속 (너무 빠르면 1.35~1.4로 조절)
AUDIO_SPEED = 1.5
FPS = 24
BGM_VOLUME = 0.11  # 배경음악 크기 (0.08 ~ 0.15 권장)
STOCK_CLIP_SEC = 12  # 스톡 영상 컷 전환 주기(초)

VALID_EMOTIONS = ("neutral", "happy", "angry", "sad", "surprised")
CATEGORIES = ["정치", "경제", "국제", "IT", "사회", "연예"]

# 분야별 스튜디오 폴백 배경 테마 (상단, 하단, 글로우1, 글로우2, 포인트)
CATEGORY_THEMES = {
    "정치": ((10, 22, 46), (20, 32, 64), (220, 53, 69), (56, 130, 246), (255, 193, 7)),
    "경제": ((8, 28, 34), (12, 42, 48), (16, 185, 129), (245, 158, 11), (52, 211, 153)),
    "국제": ((10, 18, 52), (16, 30, 74), (14, 165, 233), (99, 102, 241), (56, 189, 248)),
    "IT": ((18, 14, 48), (30, 20, 72), (139, 92, 246), (6, 182, 212), (167, 139, 250)),
    "사회": ((24, 24, 34), (38, 34, 48), (245, 158, 11), (239, 68, 68), (251, 191, 36)),
    "연예": ((34, 14, 40), (54, 18, 58), (236, 72, 153), (251, 146, 60), (244, 114, 182)),
}
DEFAULT_THEME = ((14, 20, 38), (24, 34, 58), (56, 189, 248), (250, 204, 21), (255, 224, 51))

# Pixabay는 짧고 명확한 1~2단어 영문 키워드 적중률이 높음
CATEGORY_DEFAULT_KEYWORDS = {
    "정치": ["government", "building", "city", "meeting"],
    "경제": ["stock market", "finance", "business", "money"],
    "국제": ["earth", "globe", "cargo ship", "city night"],
    "IT": ["technology", "computer", "network", "data"],
    "사회": ["traffic", "street", "crowd", "seoul"],
    "연예": ["concert", "stage", "camera", "neon"],
}

YOUTUBE_UPLOAD_SCOPE = [_url(("www", "googleapis", "com"), "/auth/youtube.upload")]
RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS

CACHED_ALL_MODELS = None
RESOLVED_FONT_PATH = None
FONT_SEARCH_DONE = False
USED_STOCK_IDS = set()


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
PIXABAY_API_KEY = get_env("PIXABAY_API_KEY", required=False)

client = genai.Client(api_key=GEMINI_API_KEY)


# ============================================================
# 3. 한글 폰트 탐색 / 텍스트 유틸리티
# ============================================================
def resolve_korean_font_path() -> str | None:
    global RESOLVED_FONT_PATH, FONT_SEARCH_DONE
    if FONT_SEARCH_DONE:
        return RESOLVED_FONT_PATH

    FONT_SEARCH_DONE = True
    candidates = [
        "/usr/share/fonts/truetype/nanum/NanumSquareEB.ttf",
        "/usr/share/fonts/truetype/nanum/NanumSquareB.ttf",
        "/usr/share/fonts/truetype/nanum/NanumGothicExtraBold.ttf",
        "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
        "/usr/share/fonts/truetype/nanum/NanumBarunGothicBold.ttf",
        "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansKR-Bold.ttf",
        "/System/Library/Fonts/AppleSDGothicNeo.ttc",
        "C:/Windows/Fonts/malgunbd.ttf",
        "C:/Windows/Fonts/malgun.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            RESOLVED_FONT_PATH = path
            print(f"[폰트] 사용 폰트: {path}")
            return path

    found = []
    for root_dir in ("/usr/share/fonts", "/usr/local/share/fonts"):
        if not os.path.isdir(root_dir):
            continue
        for dirpath, _, filenames in os.walk(root_dir):
            for fname in filenames:
                low = fname.lower()
                if not low.endswith((".ttf", ".otf", ".ttc")):
                    continue
                is_kr = (
                    "nanum" in low
                    or "malgun" in low
                    or "undotum" in low
                    or "pretendard" in low
                    or "gmarket" in low
                    or ("noto" in low and ("cjk" in low or "kr" in low))
                )
                if is_kr:
                    full_p = os.path.join(dirpath, fname)
                    score = 0
                    if "extrabold" in low or "black" in low or "eb" in low:
                        score = 3
                    elif "bold" in low or "b." in low:
                        score = 2
                    elif "gothic" in low or "sans" in low:
                        score = 1
                    found.append((score, full_p))

    if found:
        found.sort(key=lambda x: x[0], reverse=True)
        RESOLVED_FONT_PATH = found[0][1]
        print(f"[폰트] 자동 탐색 폰트: {RESOLVED_FONT_PATH}")
        return RESOLVED_FONT_PATH

    print("[경고] 한글 폰트를 찾지 못했습니다. workflow에 fonts-nanum 설치 여부를 확인하세요.")
    return None


def load_korean_font(size: int):
    path = resolve_korean_font_path()
    if path:
        try:
            return ImageFont.truetype(path, size=size)
        except Exception:
            pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font,
    max_width: int,
    stroke_width: int = 0,
) -> list[str]:
    clean = " ".join(str(text).split())
    if not clean:
        return []
    words = clean.split(" ")
    lines = []
    cur = ""

    for word in words:
        test = word if not cur else f"{cur} {word}"
        width = draw.textbbox((0, 0), test, font=font, stroke_width=stroke_width)[2]
        if width <= max_width:
            cur = test
        else:
            if cur:
                lines.append(cur)
                cur = ""
            if draw.textbbox((0, 0), word, font=font, stroke_width=stroke_width)[2] > max_width:
                piece = ""
                for ch in word:
                    ch_test = piece + ch
                    if draw.textbbox((0, 0), ch_test, font=font, stroke_width=stroke_width)[2] <= max_width:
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


def split_subtitles(text: str, max_chars: int = 34) -> list[str]:
    clean = " ".join(str(text or "").split())
    if not clean:
        return [""]
    raw_sents = re.split(r"(?<=[.!?…])\s+", clean)
    chunks = []
    for sent in raw_sents:
        sent = sent.strip()
        if not sent:
            continue
        if len(sent) <= max_chars:
            chunks.append(sent)
            continue
        clauses = re.split(r"(?<=,)\s+", sent)
        for cl in clauses:
            cl = cl.strip()
            if not cl:
                continue
            if len(cl) <= max_chars:
                chunks.append(cl)
            else:
                words = cl.split(" ")
                cur = ""
                for w in words:
                    cand = w if not cur else f"{cur} {w}"
                    if len(cand) <= max_chars:
                        cur = cand
                    else:
                        if cur:
                            chunks.append(cur)
                        cur = w
                if cur:
                    chunks.append(cur)
    return chunks or [clean[:max_chars]]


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
                clean_title = re.sub(r"\s+-\s+[^-]+$", "", title).strip() if source else title
                items.append(
                    {
                        "title": clean_title or title,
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


def build_ticker_headlines(news_data: dict, pkg: dict) -> list[str]:
    lines = []
    for cat in CATEGORIES:
        rows = news_data.get(cat, [])
        for r in rows[:2]:
            t = str(r.get("title") or "").strip()
            if t:
                lines.append(f"[{cat}] {t[:52]}")
    if not lines:
        for sc in pkg.get("long_scenes", []):
            lines.append(f"[{sc['category']}] {sc['subtitle']}")
    return lines[:10] if lines else [f"{TODAY_STR} 오늘의 핵심 뉴스 만담"]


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
# 6. 하이텐션 만담 대본 + 스톡 키워드 + 2줄 썸네일 문구 생성
# ============================================================
def _fallback_key_points(category: str, news_data: dict, narration: str) -> list[str]:
    pts = []
    for row in news_data.get(category, [])[:3]:
        t = str(row.get("title") or "").strip()
        if t:
            pts.append(t[:28])
    if len(pts) < 3:
        sents = split_subtitles(narration, max_chars=26)
        for s in sents:
            if s and s not in pts:
                pts.append(s[:28])
            if len(pts) >= 3:
                break
    while len(pts) < 3:
        pts.append(f"{category} 주요 쟁점과 향후 전망 점검")
    return pts[:3]


def _normalize_keywords(raw_kws, category: str) -> list[str]:
    kws = []
    if isinstance(raw_kws, list):
        for k in raw_kws:
            clean = re.sub(r"[^a-zA-Z0-9\s-]", "", str(k or "")).strip()
            if clean and clean.lower() not in [x.lower() for x in kws]:
                kws.append(clean[:36])
    for dk in CATEGORY_DEFAULT_KEYWORDS.get(category, ["city", "business"]):
        if len(kws) >= 6:
            break
        if dk.lower() not in [x.lower() for x in kws]:
            kws.append(dk)
    return kws[:6]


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

    prompt = f"""당신은 오늘({TODAY_STR}) 뉴스를 신나고 속 시원하게 풀어주는 유튜브 토크쇼 '만담꾼' 작가입니다.
아래 6대 분야 뉴스를 바탕으로 롱폼 대본(6개 장면)과 쇼츠 대본(1개 장면)을 JSON으로 작성하세요.

[오늘 수집된 뉴스]
{news_summary}

[작성 원칙]
1. 에너지와 리듬(매우 중요):
   - 딱딱한 아나운서 톤을 피하고, 텐션 높은 토크쇼 진행자처럼 생동감 있게 쓰세요!
   - 문장을 짧고 경쾌하게 끊고, '자, 여러분!', '어이구, 잠깐만요!', '이게 도대체 무슨 일입니까?!', '진짜 핵심은 바로 여기 있습니다!' 같은 추임새와 느낌표(!), 물음표(?!)를 자연스럽게 섞어 TTS 억양이 살아나게 만드세요.
   - 무대 지시문, 괄호 지문, 마크다운 기호(*, #) 없이 순수 낭독 대사만 작성하세요.
2. 정치 분야는 특정 진영에 치우치지 않고 양쪽 입장과 쟁점을 균형 있게 풀어내세요.
3. 확인되지 않은 구체적 수치나 사건을 지어내지 말고, 수집된 헤드라인에서 확인 가능한 내용 중심으로 해설하세요.
4. 분량:
   - long_scenes 6개 합계: 공백 포함 약 5,000~5,500자 (장면당 약 830~920자).
   - shorts narration: 공백 포함 약 300~380자 (가장 흥미로운 이슈 1개를 뽑아 풀버전 시청을 유도).
5. 썸네일 문구(2줄 핵심 카피):
   - thumbnail_top: 상단 작은 보조 문구 (예: "오늘 난리 난 이유", 10자 이내)
   - thumbnail_line1: 흰색 1번째 초대형 줄 (공백 포함 7~11자, 예: "요즘 돈 번다는 애들")
   - thumbnail_line2: 노란색 2번째 초대형 줄 (공백 포함 7~11자, 예: "도대체 어떻게 하는 건지")
6. stock_keywords: Pixabay 무료 스톡 영상 검색용 **짧은 영어 키워드 3개** (각 1~2단어, 추상적·분위기 있는 영어, 특정 한국인 이름 금지, 예: ["stock market", "city night", "business"]).
7. emotion 값은 반드시 다음 5개 중 하나만 사용하세요: neutral, happy, angry, sad, surprised

[반드시 아래 JSON 스키마로만 응답]
{{
  "title": "클릭을 유도하는 롱폼 유튜브 제목 (55자 이내)",
  "description": "유튜브 설명글 (요약 + 해시태그 포함)",
  "tags": ["뉴스", "오늘의뉴스", "이슈정리", "만담뉴스"],
  "thumbnail_top": "오늘 핵심 정리",
  "thumbnail_line1": "흰색 첫째 줄 7~11자",
  "thumbnail_line2": "노란 둘째 줄 7~11자",
  "long_scenes": [
    {{
      "category": "정치",
      "subtitle": "화면 상단 배너용 짧은 장면 소제목 (22자 이내)",
      "key_points": ["핵심 요약 1 (24자 이내)", "핵심 요약 2 (24자 이내)", "핵심 요약 3 (24자 이내)"],
      "stock_keywords": ["government", "city", "meeting"],
      "emotion": "neutral",
      "narration": "해당 장면의 하이텐션 낭독 대사"
    }}
  ],
  "shorts": {{
    "title": "쇼츠 제목 (45자 이내)",
    "description": "쇼츠 설명글 (풀버전 안내 포함)",
    "hook_text": "쇼츠 상단 노란 후킹 문구 (20자 이내)",
    "key_point": "쇼츠 핵심 한 줄 요약 (22자 이내)",
    "stock_keywords": ["breaking news", "city night"],
    "emotion": "surprised",
    "narration": "쇼츠 하이텐션 낭독 대사"
  }}
}}

long_scenes 배열은 정확히 6개(정치, 경제, 국제, IT, 사회, 연예 순서)여야 합니다."""

    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        temperature=0.75,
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

        raw_pts = sc.get("key_points")
        if isinstance(raw_pts, list):
            kps = [re.sub(r"[*_#`]+", "", str(x)).strip()[:34] for x in raw_pts if str(x).strip()][:3]
        else:
            kps = []
        if len(kps) < 3:
            kps = _fallback_key_points(cat, news_data, narration)

        normalized_scenes.append(
            {
                "category": cat,
                "subtitle": str(sc.get("subtitle") or f"{cat} 주요 소식").strip(),
                "key_points": kps,
                "stock_keywords": _normalize_keywords(sc.get("stock_keywords"), cat),
                "emotion": emotion,
                "narration": narration,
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
    sh_key_point = str(shorts.get("key_point") or normalized_scenes[0]["subtitle"]).strip()[:28]

    lead_cat = normalized_scenes[0]["category"]
    t_line1 = str(pkg.get("thumbnail_line1") or "").strip()
    t_line2 = str(pkg.get("thumbnail_line2") or "").strip()
    if not t_line1 or not t_line2:
        fallback_sub = normalized_scenes[0]["subtitle"].split()
        mid = max(1, len(fallback_sub) // 2)
        t_line1 = t_line1 or " ".join(fallback_sub[:mid]) or "오늘 터진 핵심 뉴스"
        t_line2 = t_line2 or " ".join(fallback_sub[mid:]) or "진짜 이유 총정리"

    return {
        "title": str(pkg.get("title") or f"{TODAY_STR} 오늘의 핵심 뉴스 만담").strip(),
        "description": str(pkg.get("description") or f"{TODAY_STR} 주요 6대 분야 뉴스 정리").strip(),
        "tags": pkg.get("tags") or ["오늘의뉴스", "뉴스정리", "만담뉴스"],
        "thumbnail_top": str(pkg.get("thumbnail_top") or f"{TODAY_STR[:5]} 핵심 이슈").strip()[:16],
        "thumbnail_line1": t_line1[:16],
        "thumbnail_line2": t_line2[:16],
        "long_scenes": normalized_scenes,
        "shorts": {
            "title": str(shorts.get("title") or f"{TODAY_STR} 핵심 뉴스 한눈에").strip(),
            "description": str(shorts.get("description") or "전체 내용은 풀버전에서 확인하세요.").strip(),
            "hook_text": str(shorts.get("hook_text") or "오늘 난리 난 소식!").strip(),
            "key_point": sh_key_point,
            "stock_keywords": _normalize_keywords(shorts.get("stock_keywords"), lead_cat),
            "emotion": sh_emotion,
            "narration": sh_narration,
        },
    }


# ============================================================
# 7. Pixabay 무료 스톡 영상 자동 수집 및 컷 편집
# ============================================================
def _pick_best_pixabay_url(videos_dict: dict, prefer_portrait: bool) -> str | None:
    if not isinstance(videos_dict, dict):
        return None
    candidates = []
    for tier in ("medium", "large", "small", "tiny"):
        info = videos_dict.get(tier)
        if not isinstance(info, dict):
            continue
        url = str(info.get("url") or "").strip()
        if not url:
            continue
        w = int(info.get("width") or 0)
        h = int(info.get("height") or 0)
        # 4K 대용량 회피 + 720p~1080p 우선 선택
        too_big = 1 if max(w, h) > 2200 else 0
        orient_ok = 1 if ((h >= w) if prefer_portrait else (w >= h)) else 0
        target_w = 720 if prefer_portrait else 1280
        diff = abs(w - target_w)
        candidates.append((orient_ok, -too_big, -diff, url))

    if not candidates:
        return None
    candidates.sort(reverse=True)
    return candidates[0][3]


def search_pixabay_clips(keywords: list[str], prefer_portrait: bool, max_clips: int = 4) -> list[tuple[int, str]]:
    if not PIXABAY_API_KEY:
        return []

    url = _url(("pixabay", "com"), "/api/videos/")
    headers = {"User-Agent": "Mozilla/5.0"}

    # 다단어 키워드가 0건일 때 첫 단어로도 재시도할 수 있게 검색 후보 확장
    search_queue = []
    for kw in keywords:
        clean = " ".join(str(kw or "").split())[:90]
        if clean and clean.lower() not in [q.lower() for q in search_queue]:
            search_queue.append(clean)
        parts = clean.split()
        if len(parts) > 1:
            short_kw = parts[0]
            if len(short_kw) >= 3 and short_kw.lower() not in [q.lower() for q in search_queue]:
                search_queue.append(short_kw)

    picked = []
    for kw in search_queue:
        if len(picked) >= max_clips:
            break
        try:
            params = {
                "key": PIXABAY_API_KEY,
                "q": kw,
                "safesearch": "true",
                "per_page": 8,
            }
            resp = requests.get(url, headers=headers, params=params, timeout=20)
            if resp.status_code != 200:
                print(f"[경고] Pixabay 검색 실패 ({kw}, HTTP {resp.status_code}): {resp.text[:160]}")
                time.sleep(0.5)
                continue
            data = resp.json()
            hits = data.get("hits") or []
            for hit in hits:
                vid = int(hit.get("id") or 0)
                if not vid or vid in USED_STOCK_IDS:
                    continue
                if int(hit.get("duration") or 0) < 4:
                    continue
                v_url = _pick_best_pixabay_url(hit.get("videos") or {}, prefer_portrait=prefer_portrait)
                if v_url:
                    USED_STOCK_IDS.add(vid)
                    picked.append((vid, v_url))
                    if len(picked) >= max_clips:
                        break
            time.sleep(0.3)
        except Exception as e:
            print(f"[경고] Pixabay 검색 예외 ({kw}): {e}")
    return picked


def prepare_pixabay_bg_video(
    keywords: list[str],
    width: int,
    height: int,
    target_dur: float,
    out_prefix: str,
) -> str | None:
    if not PIXABAY_API_KEY:
        return None

    prefer_portrait = height > width
    need_clips = max(2, min(5, int(math.ceil(target_dur / STOCK_CLIP_SEC))))
    clips = search_pixabay_clips(keywords, prefer_portrait=prefer_portrait, max_clips=need_clips)
    if not clips:
        print(f"[안내] Pixabay 일치 영상 없음({keywords[:3]}) → 스튜디오 그래픽 배경 대체")
        return None

    headers = {"User-Agent": "Mozilla/5.0"}
    norm_paths = []
    for idx, (vid, link) in enumerate(clips):
        raw_path = f"{out_prefix}_pb_raw_{idx}.mp4"
        norm_path = f"{out_prefix}_pb_norm_{idx}.mp4"
        try:
            with requests.get(link, headers=headers, stream=True, timeout=45) as r:
                r.raise_for_status()
                with open(raw_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=131072):
                        if chunk:
                            f.write(chunk)
            if not os.path.exists(raw_path) or os.path.getsize(raw_path) < 10000:
                continue

            vf = (
                f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},fps={FPS},setsar=1,"
                "eq=brightness=-0.10:contrast=1.06:saturation=0.88"
            )
            cmd = [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-i", raw_path,
                "-t", str(STOCK_CLIP_SEC),
                "-vf", vf,
                "-an",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24",
                "-pix_fmt", "yuv420p",
                norm_path,
            ]
            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode == 0 and os.path.exists(norm_path):
                norm_paths.append(norm_path)
            else:
                print(f"[경고] 스톡 클립 정규화 실패 (id={vid}): {res.stderr[:200]}")
        except Exception as e:
            print(f"[경고] 스톡 클립 다운로드 실패 (id={vid}): {e}")
        finally:
            if os.path.exists(raw_path):
                try:
                    os.remove(raw_path)
                except OSError:
                    pass

    if not norm_paths:
        return None

    bg_mp4 = f"{out_prefix}_bg_stock.mp4"
    if len(norm_paths) == 1:
        print(f"[스톡 배경 준비 완료] Pixabay 1개 컷 적용 ({keywords[:2]})")
        return norm_paths[0]

    list_txt = f"{out_prefix}_bg_stock_list.txt"
    with open(list_txt, "w", encoding="utf-8") as f:
        for p in norm_paths:
            safe = os.path.abspath(p).replace("'", "'\\''")
            f.write(f"file '{safe}'\n")

    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", list_txt,
        "-c", "copy",
        bg_mp4,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode == 0 and os.path.exists(bg_mp4):
        print(f"[스톡 배경 준비 완료] Pixabay {len(norm_paths)}개 컷 조합 ({keywords[:2]})")
        return bg_mp4
    return norm_paths[0]


# ============================================================
# 8. 폴백용 스튜디오 테마 그래픽 배경 생성
# ============================================================
def _lerp_color(c1, c2, t: float):
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


def create_broadcast_bg(category: str, width: int, height: int) -> Image.Image:
    c_top, c_bot, glow1, glow2, accent = CATEGORY_THEMES.get(category, DEFAULT_THEME)

    gw, gh = 48, 27
    grad = Image.new("RGB", (gw, gh))
    px = grad.load()
    for y in range(gh):
        ty = y / max(gh - 1, 1)
        for x in range(gw):
            tx = x / max(gw - 1, 1)
            mix = 0.65 * ty + 0.35 * tx
            px[x, y] = _lerp_color(c_top, c_bot, mix)
    bg = grad.resize((width, height), resample=Image.BICUBIC).convert("RGBA")

    glow_layer = Image.new("RGBA", (160, 90), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow_layer)
    gd.ellipse((-25, -20, 88, 62), fill=(glow1[0], glow1[1], glow1[2], 125))
    gd.ellipse((86, 18, 190, 110), fill=(glow2[0], glow2[1], glow2[2], 115))
    gd.ellipse((35, 38, 120, 95), fill=(accent[0], accent[1], accent[2], 55))
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(14))
    glow_layer = glow_layer.resize((width, height), resample=Image.BICUBIC)
    bg = Image.alpha_composite(bg, glow_layer)

    deco = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    dd = ImageDraw.Draw(deco)
    step = 90 if width >= height else 80
    for gx in range(0, width, step):
        dd.line([(gx, 0), (gx, height)], fill=(255, 255, 255, 13), width=1)
    for gy in range(0, height, step):
        dd.line([(0, gy), (width, gy)], fill=(255, 255, 255, 13), width=1)

    horizon_y = int(height * 0.56)
    cx = width // 2
    for i in range(-8, 9):
        dd.line(
            [(cx + i * (width // 18), horizon_y), (cx + i * (width // 6), height)],
            fill=(accent[0], accent[1], accent[2], 24),
            width=2,
        )

    r_big = int(min(width, height) * 0.52)
    ring_cx = int(width * 0.80)
    ring_cy = int(height * 0.52)
    dd.ellipse(
        (ring_cx - r_big, ring_cy - r_big, ring_cx + r_big, ring_cy + r_big),
        outline=(accent[0], accent[1], accent[2], 45),
        width=3,
    )
    bg = Image.alpha_composite(bg, deco)
    return bg.convert("RGB")


# ============================================================
# 9. ElevenLabs TTS 생성 (텐션 강화) + FFmpeg 배속 변환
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
            "stability": 0.30,
            "similarity_boost": 0.78,
            "style": 0.65,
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


def speed_up_audio(in_mp3: str, out_wav: str, speed: float = AUDIO_SPEED) -> str:
    filters = []
    remain = float(speed)
    while remain > 2.0:
        filters.append("atempo=2.0")
        remain /= 2.0
    while remain < 0.5:
        filters.append("atempo=0.5")
        remain /= 0.5
    filters.append(f"atempo={remain:.4f}")
    atempo_chain = ",".join(filters)

    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", in_mp3,
        "-filter:a", atempo_chain,
        "-ar", "44100", "-ac", "2",
        "-c:a", "pcm_s16le",
        out_wav,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg 오디오 배속 변환 실패: {res.stderr}")
    return out_wav


# ============================================================
# 10. 캐릭터 탐색 / 투명 HUD 프레임 / 레퍼런스형 칠판 썸네일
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


def _draw_centered_text(draw, box, text, font, fill, stroke_width=0, stroke_fill=(0, 0, 0, 255)):
    x0, y0, x1, y1 = box
    bb = draw.textbbox((0, 0), text, font=font, stroke_width=stroke_width)
    tw = bb[2] - bb[0]
    th = bb[3] - bb[1]
    tx = x0 + (x1 - x0 - tw) // 2 - bb[0]
    ty = y0 + (y1 - y0 - th) // 2 - bb[1]
    draw.text((tx, ty), text, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=stroke_fill)


def build_ticker_assets(headlines: list[str], out_ticker_png: str, out_badge_png: str):
    badge_w, badge_h = 190, 54
    badge = Image.new("RGBA", (badge_w, badge_h), (205, 32, 31, 255))
    bd = ImageDraw.Draw(badge)
    bd.rectangle([(badge_w - 3, 0), (badge_w, badge_h)], fill=(255, 224, 51, 255))
    bf = load_korean_font(28)
    _draw_centered_text(bd, (0, 0, badge_w - 3, badge_h), "LIVE 뉴스", bf, (255, 255, 255, 255))
    badge.save(out_badge_png, format="PNG")

    tf = load_korean_font(28)
    dummy = Image.new("RGBA", (10, 10))
    dd = ImageDraw.Draw(dummy)
    sep = "    ◆    "

    chosen = []
    cur_w = 40
    for hline in headlines:
        piece = hline + sep
        pw = dd.textbbox((0, 0), piece, font=tf)[2]
        if cur_w + pw > 5400 and chosen:
            break
        chosen.append(hline)
        cur_w += pw

    ticker_text = sep.join(chosen) + sep
    tw = max(400, dd.textbbox((0, 0), ticker_text, font=tf)[2] + 60)
    ticker_img = Image.new("RGBA", (tw, badge_h), (0, 0, 0, 0))
    td = ImageDraw.Draw(ticker_img)
    bb = td.textbbox((0, 0), ticker_text, font=tf)
    ty = (badge_h - (bb[3] - bb[1])) // 2 - bb[1]
    td.text((20, ty), ticker_text, font=tf, fill=(255, 245, 200, 255), stroke_width=1, stroke_fill=(0, 0, 0, 200))
    ticker_img.save(out_ticker_png, format="PNG")


def build_progress_bar_png(width: int, height: int, rgb: tuple[int, int, int], out_png: str):
    bar = Image.new("RGBA", (width, height), (rgb[0], rgb[1], rgb[2], 255))
    bar.save(out_png, format="PNG")


def _build_long_card_layer(
    width: int,
    height: int,
    scene_idx: int,
    total_scenes: int,
    category: str,
    subtitle: str,
    key_points: list[str],
    phase: int,
) -> Image.Image:
    _, _, _, _, accent = CATEGORY_THEMES.get(category, DEFAULT_THEME)
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)

    draw.rectangle([(0, 0), (width, 106)], fill=(8, 12, 24, 212))
    draw.rectangle([(0, 102), (width, 106)], fill=(accent[0], accent[1], accent[2], 240))

    pill_font = load_korean_font(30)
    pill_text = f"{scene_idx:02d}/{total_scenes:02d}  {category}"
    pb = draw.textbbox((0, 0), pill_text, font=pill_font)
    pill_w = max(180, (pb[2] - pb[0]) + 42)
    draw.rounded_rectangle([(52, 25), (52 + pill_w, 81)], radius=12, fill=(accent[0], accent[1], accent[2], 245))
    _draw_centered_text(draw, (52, 25, 52 + pill_w, 81), pill_text, pill_font, (12, 16, 26, 255))

    hdr_font = load_korean_font(42)
    hdr_max_w = width - (52 + pill_w + 30) - 270
    hdr_lines = wrap_text(draw, subtitle, hdr_font, hdr_max_w)
    if len(hdr_lines) > 1:
        hdr_font = load_korean_font(34)
        hdr_lines = wrap_text(draw, subtitle, hdr_font, hdr_max_w)
    hdr_text = hdr_lines[0] if hdr_lines else subtitle
    hb = draw.textbbox((0, 0), hdr_text, font=hdr_font)
    draw.text(
        (52 + pill_w + 28, 54 - (hb[3] - hb[1]) // 2 - hb[1]),
        hdr_text,
        font=hdr_font,
        fill=(255, 255, 255, 255),
    )

    ch_font = load_korean_font(26)
    _draw_centered_text(draw, (width - 250, 25, width - 40, 81), TODAY_STR, ch_font, (205, 218, 238, 235))

    # 좌측 반투명 글래스 브리핑 카드
    card_box = (56, 144, 1110, 694)
    draw.rounded_rectangle(card_box, radius=24, fill=(8, 14, 28, 176), outline=(accent[0], accent[1], accent[2], 165), width=3)

    tag_font = load_korean_font(25)
    draw.text((92, 170), "▶ TODAY BRIEFING", font=tag_font, fill=(accent[0], accent[1], accent[2], 255))

    title_font = load_korean_font(42)
    t_lines = wrap_text(draw, subtitle, title_font, 980)
    if len(t_lines) > 2:
        title_font = load_korean_font(36)
        t_lines = wrap_text(draw, subtitle, title_font, 980)[:2]
    ty = 212
    for ln in t_lines:
        draw.text((92, ty), ln, font=title_font, fill=(255, 255, 255, 255), stroke_width=1, stroke_fill=(0, 0, 0, 200))
        lb = draw.textbbox((0, 0), ln, font=title_font)
        ty += (lb[3] - lb[1]) + 12

    draw.line([(92, ty + 8), (1070, ty + 8)], fill=(255, 255, 255, 65), width=2)

    pt_start_y = max(ty + 28, 326)
    pt_h = 96
    pt_gap = 16
    pt_font = load_korean_font(32)
    num_font = load_korean_font(30)

    for i, pt in enumerate(key_points[:3]):
        py0 = pt_start_y + i * (pt_h + pt_gap)
        py1 = py0 + pt_h
        if py1 > 674:
            break

        if phase == 0:
            bg_col = (255, 255, 255, 20)
            bd_col = (255, 255, 255, 48)
            num_bg = (accent[0], accent[1], accent[2], 150)
            txt_col = (220, 230, 245, 225)
        elif i + 1 == phase:
            bg_col = (accent[0], accent[1], accent[2], 68)
            bd_col = (accent[0], accent[1], accent[2], 250)
            num_bg = (accent[0], accent[1], accent[2], 255)
            txt_col = (255, 255, 255, 255)
        elif i + 1 < phase:
            bg_col = (255, 255, 255, 28)
            bd_col = (255, 255, 255, 72)
            num_bg = (85, 108, 140, 220)
            txt_col = (210, 222, 236, 230)
        else:
            bg_col = (0, 0, 0, 52)
            bd_col = (255, 255, 255, 26)
            num_bg = (60, 72, 92, 130)
            txt_col = (135, 148, 170, 165)

        draw.rounded_rectangle([(88, py0), (1076, py1)], radius=16, fill=bg_col, outline=bd_col, width=2)
        draw.rounded_rectangle([(106, py0 + 20), (160, py0 + 76)], radius=12, fill=num_bg)
        _draw_centered_text(draw, (106, py0 + 20, 160, py0 + 76), str(i + 1), num_font, (10, 14, 24, 255))

        pt_lines = wrap_text(draw, pt, pt_font, 880)
        p_text = pt_lines[0] if pt_lines else pt
        pb2 = draw.textbbox((0, 0), p_text, font=pt_font)
        draw.text(
            (182, py0 + (pt_h - (pb2[3] - pb2[1])) // 2 - pb2[1]),
            p_text,
            font=pt_font,
            fill=txt_col,
        )

    draw.rounded_rectangle([(56, 734), (696, 810)], radius=16, fill=(8, 12, 24, 204), outline=(accent[0], accent[1], accent[2], 140), width=2)
    wave_lbl = load_korean_font(22)
    draw.text((714, 758), "VOICE ON AIR", font=wave_lbl, fill=(accent[0], accent[1], accent[2], 245), stroke_width=1, stroke_fill=(0, 0, 0, 200))

    draw.rectangle([(0, 1026), (width, height)], fill=(10, 14, 26, 242))
    draw.rectangle([(0, 1024), (width, 1027)], fill=(accent[0], accent[1], accent[2], 220))
    return layer


def _build_shorts_base_layer(width: int, height: int, hook_text: str, key_point: str) -> Image.Image:
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)

    draw.rectangle([(0, 0), (width, 300)], fill=(8, 12, 24, 214))
    draw.rectangle([(0, 294), (width, 300)], fill=(255, 224, 51, 255))

    hook_font = load_korean_font(74)
    hook_lines = wrap_text(draw, hook_text, hook_font, width - 90, stroke_width=4)
    if len(hook_lines) > 2:
        hook_font = load_korean_font(60)
        hook_lines = wrap_text(draw, hook_text, hook_font, width - 90, stroke_width=3)[:3]

    hs = [draw.textbbox((0, 0), ln, font=hook_font, stroke_width=4)[3] - draw.textbbox((0, 0), ln, font=hook_font, stroke_width=4)[1] for ln in hook_lines]
    total_h = sum(hs) + max(len(hook_lines) - 1, 0) * 18
    cy = 18 + (268 - total_h) // 2
    for ln, lh in zip(hook_lines, hs):
        bb = draw.textbbox((0, 0), ln, font=hook_font, stroke_width=4)
        lw = bb[2] - bb[0]
        draw.text(
            ((width - lw) // 2 - bb[0], cy - bb[1]),
            ln,
            font=hook_font,
            fill=(255, 224, 51, 255),
            stroke_width=4,
            stroke_fill=(0, 0, 0, 255),
        )
        cy += lh + 18

    draw.rounded_rectangle([(60, 330), (1020, 520)], radius=24, fill=(10, 16, 32, 182), outline=(255, 224, 51, 185), width=3)
    tag_f = load_korean_font(28)
    _draw_centered_text(draw, (60, 346, 1020, 396), "▶ 오늘의 핵심 이슈 요약", tag_f, (255, 224, 51, 255))
    kp_f = load_korean_font(44)
    kp_lines = wrap_text(draw, key_point, kp_f, 880)[:2]
    ky = 408 if len(kp_lines) == 2 else 428
    for ln in kp_lines:
        _draw_centered_text(draw, (80, ky, 1000, ky + 52), ln, kp_f, (255, 255, 255, 255))
        ky += 54

    draw.rounded_rectangle([(180, 550), (900, 620)], radius=18, fill=(8, 12, 24, 196), outline=(255, 224, 51, 140), width=2)

    draw.rectangle([(0, 1730), (width, height)], fill=(205, 32, 31, 242))
    cta_font = load_korean_font(46)
    _draw_centered_text(
        draw,
        (0, 1730, width, height),
        "▼ 아래 버튼 눌러 풀버전 보기",
        cta_font,
        (255, 255, 255, 255),
        stroke_width=2,
        stroke_fill=(90, 0, 0, 255),
    )
    return layer


def _draw_subtitle_box(draw: ImageDraw.ImageDraw, mode: str, text: str, width: int):
    if not text.strip():
        return
    if mode == "long":
        box = (56, 836, 1220, 998)
        draw.rounded_rectangle(box, radius=18, fill=(6, 10, 20, 214), outline=(255, 255, 255, 65), width=2)
        sf = load_korean_font(42)
        lines = wrap_text(draw, text, sf, 1090, stroke_width=2)
        if len(lines) > 2:
            sf = load_korean_font(34)
            lines = wrap_text(draw, text, sf, 1090, stroke_width=2)[:2]
        line_hs = [draw.textbbox((0, 0), ln, font=sf, stroke_width=2)[3] - draw.textbbox((0, 0), ln, font=sf, stroke_width=2)[1] for ln in lines]
        total_h = sum(line_hs) + max(len(lines) - 1, 0) * 14
        y = 836 + (162 - total_h) // 2
        for ln, lh in zip(lines, line_hs):
            bb = draw.textbbox((0, 0), ln, font=sf, stroke_width=2)
            draw.text(
                (96 - bb[0], y - bb[1]),
                ln,
                font=sf,
                fill=(255, 255, 255, 255),
                stroke_width=2,
                stroke_fill=(0, 0, 0, 255),
            )
            y += lh + 14
    else:
        box = (50, 1470, width - 50, 1690)
        draw.rounded_rectangle(box, radius=22, fill=(6, 10, 20, 220), outline=(255, 224, 51, 150), width=2)
        sf = load_korean_font(50)
        lines = wrap_text(draw, text, sf, width - 160, stroke_width=3)
        if len(lines) > 2:
            sf = load_korean_font(42)
            lines = wrap_text(draw, text, sf, width - 160, stroke_width=2)[:3]
        line_hs = [draw.textbbox((0, 0), ln, font=sf, stroke_width=3)[3] - draw.textbbox((0, 0), ln, font=sf, stroke_width=3)[1] for ln in lines]
        total_h = sum(line_hs) + max(len(lines) - 1, 0) * 16
        y = 1470 + (220 - total_h) // 2
        for ln, lh in zip(lines, line_hs):
            bb = draw.textbbox((0, 0), ln, font=sf, stroke_width=3)
            lw = bb[2] - bb[0]
            draw.text(
                ((width - lw) // 2 - bb[0], y - bb[1]),
                ln,
                font=sf,
                fill=(255, 255, 255, 255),
                stroke_width=3,
                stroke_fill=(0, 0, 0, 255),
            )
            y += lh + 16


def render_hud_overlay_set(
    width: int,
    height: int,
    closed_png: str,
    open_png: str,
    sub_chunks: list[str],
    out_prefix: str,
    mode: str,
    category: str = "",
    subtitle: str = "",
    key_points: list[str] | None = None,
    scene_idx: int = 1,
    total_scenes: int = 6,
    hook_text: str = "",
    key_point_short: str = "",
) -> dict[tuple[int, bool], str]:
    char_imgs = {}
    for is_open, cpath in ((False, closed_png), (True, open_png)):
        ci = Image.open(cpath).convert("RGBA")
        bounce = -6 if is_open else 0
        if mode == "long":
            ci.thumbnail((650, 830), RESAMPLE)
            cw, ch = ci.size
            pos = (max(0, width - cw - 24), max(0, 1026 - ch + bounce))
        else:
            ci.thumbnail((760, 760), RESAMPLE)
            cw, ch = ci.size
            pos = (max(0, (width - cw) // 2), max(0, 1440 - ch + bounce))
        char_imgs[is_open] = (ci, pos)

    phase_bases = {}
    if mode == "long":
        kps = key_points or []
        for p in range(4):
            phase_bases[p] = _build_long_card_layer(
                width, height, scene_idx, total_scenes, category, subtitle, kps, phase=p
            )
    else:
        phase_bases[0] = _build_shorts_base_layer(width, height, hook_text, key_point_short)

    frame_paths = {}
    n_sub = max(len(sub_chunks), 1)
    for sub_idx, sub_text in enumerate(sub_chunks):
        if mode == "long":
            ratio = sub_idx / n_sub
            if ratio < 0.12:
                phase = 0
            elif ratio < 0.42:
                phase = 1
            elif ratio < 0.72:
                phase = 2
            else:
                phase = 3
        else:
            phase = 0

        sub_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        sd = ImageDraw.Draw(sub_layer)
        _draw_subtitle_box(sd, mode, sub_text, width)
        with_sub = Image.alpha_composite(phase_bases[phase], sub_layer)

        for is_open in (False, True):
            ci, pos = char_imgs[is_open]
            frame = with_sub.copy()
            frame.alpha_composite(ci, pos)
            out_path = f"{out_prefix}_hud_{sub_idx}_{1 if is_open else 0}.png"
            frame.save(out_path, format="PNG", compress_level=1)
            frame_paths[(sub_idx, is_open)] = out_path

    return frame_paths


def _create_chalkboard_bg(width: int, height: int) -> Image.Image:
    for ext in ("png", "jpg", "jpeg"):
        custom = os.path.join(ASSETS_DIR, f"thumb_bg.{ext}")
        if os.path.exists(custom):
            try:
                return ImageOps.fit(Image.open(custom).convert("RGBA"), (width, height), method=RESAMPLE)
            except Exception:
                pass

    gw, gh = 64, 36
    grad = Image.new("RGB", (gw, gh))
    px = grad.load()
    c_center = (62, 102, 92)
    c_edge = (26, 48, 44)
    for y in range(gh):
        dy = (y / max(gh - 1, 1) - 0.38) * 1.45
        for x in range(gw):
            dx = (x / max(gw - 1, 1) - 0.52) * 1.25
            dist = min(1.0, math.sqrt(dx * dx + dy * dy))
            px[x, y] = _lerp_color(c_center, c_edge, dist)
    bg = grad.resize((width, height), resample=Image.BICUBIC).convert("RGBA")

    chalk = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    cd = ImageDraw.Draw(chalk)
    c_line = (225, 240, 232, 58)
    c_soft = (225, 240, 232, 34)

    cd.line([(120, 310), (120, 110)], fill=c_line, width=4)
    cd.line([(120, 310), (430, 310)], fill=c_line, width=4)
    cd.line([(140, 285), (215, 245), (275, 260), (355, 175), (415, 130)], fill=(235, 248, 240, 82), width=5)
    cd.line([(415, 130), (388, 132)], fill=(235, 248, 240, 82), width=5)
    cd.line([(415, 130), (408, 158)], fill=(235, 248, 240, 82), width=5)

    for idx, bh in enumerate((45, 72, 60, 96, 128)):
        bx = 470 + idx * 34
        cd.rectangle([(bx, 295 - bh), (bx + 20, 295)], outline=c_soft, width=3)

    for row in range(4):
        ry = 115 + row * 38
        cd.line([(470, ry), (630 - (row % 2) * 40, ry)], fill=c_soft, width=3)

    cd.ellipse([(325, 138), (445, 212)], outline=(235, 248, 240, 52), width=3)
    cd.arc([(205, 88), (390, 220)], start=190, end=330, fill=c_soft, width=3)

    for row in range(5):
        ry = 120 + row * 42
        cd.line([(1040, ry), (1210 - (row % 3) * 30, ry)], fill=c_soft, width=3)

    chalk = chalk.filter(ImageFilter.GaussianBlur(0.8))
    return Image.alpha_composite(bg, chalk)


def _fit_single_line(draw: ImageDraw.ImageDraw, text: str, max_w: int, max_size: int = 122, min_size: int = 62):
    clean = " ".join(str(text or "").split())
    for fsize in range(max_size, min_size - 1, -4):
        sw = max(8, fsize // 9)
        font = load_korean_font(fsize)
        bb = draw.textbbox((0, 0), clean, font=font, stroke_width=sw)
        tw = bb[2] - bb[0]
        th = bb[3] - bb[1]
        if tw <= max_w:
            return font, sw, tw, th, bb
    font = load_korean_font(min_size)
    sw = max(7, min_size // 9)
    bb = draw.textbbox((0, 0), clean, font=font, stroke_width=sw)
    return font, sw, bb[2] - bb[0], bb[3] - bb[1], bb


def make_thumbnail(
    top_text: str,
    line1_text: str,
    line2_text: str,
    out_path: str,
    border_rgb: tuple[int, int, int] = (229, 25, 35),
) -> str:
    w, h = 1280, 720
    img = _create_chalkboard_bg(w, h)

    try:
        _, open_png = resolve_character_pair("surprised")
        ch_img = Image.open(open_png).convert("RGBA")
        ch_img.thumbnail((600, 690), RESAMPLE)
        cw, ch = ch_img.size
        cx = min(w - cw - 20, int(w * 0.56))
        cy = max(16, h - ch)
        alpha_mask = ch_img.split()[3]
        shadow = Image.new("RGBA", ch_img.size, (0, 0, 0, 155))
        shadow.putalpha(alpha_mask)
        shadow = shadow.filter(ImageFilter.GaussianBlur(10))
        img.alpha_composite(shadow, (max(0, cx - 10), max(0, cy + 8)))
        img.alpha_composite(ch_img, (max(0, cx), max(0, cy)))
    except Exception as e:
        print(f"[경고] 썸네일 캐릭터 합성 건너뜀: {e}")

    scrim = Image.new("RGBA", (1, h), (0, 0, 0, 0))
    spx = scrim.load()
    grad_start = int(h * 0.36)
    for y in range(h):
        if y < grad_start:
            a = 0
        else:
            t = (y - grad_start) / max(h - grad_start - 1, 1)
            a = int(238 * (t ** 1.35))
        spx[0, y] = (6, 8, 12, a)
    scrim = scrim.resize((w, h), resample=Image.BILINEAR)
    img = Image.alpha_composite(img, scrim)

    draw = ImageDraw.Draw(img)

    left_x = 56
    max_w_line1 = 1090
    max_w_line2 = 1020

    f1, sw1, _, h1, bb1 = _fit_single_line(draw, line1_text, max_w=max_w_line1, max_size=118, min_size=64)
    f2, sw2, _, h2, bb2 = _fit_single_line(draw, line2_text, max_w=max_w_line2, max_size=126, min_size=64)

    gap = 18
    bottom_margin = 48
    y2 = h - bottom_margin - h2
    y1 = y2 - gap - h1

    if top_text and top_text.strip():
        tf = load_korean_font(42)
        tsw = 5
        t_clean = top_text.strip()
        tbb = draw.textbbox((0, 0), t_clean, font=tf, stroke_width=tsw)
        ty = max(36, y1 - (tbb[3] - tbb[1]) - 22)
        draw.text(
            (left_x + 4 - tbb[0], ty + 4 - tbb[1]),
            t_clean,
            font=tf,
            fill=(0, 0, 0, 190),
            stroke_width=tsw,
            stroke_fill=(0, 0, 0, 190),
        )
        draw.text(
            (left_x - tbb[0], ty - tbb[1]),
            t_clean,
            font=tf,
            fill=(235, 245, 240, 255),
            stroke_width=tsw,
            stroke_fill=(0, 0, 0, 255),
        )

    x1_draw = left_x - bb1[0]
    y1_draw = y1 - bb1[1]
    draw.text((x1_draw + 7, y1_draw + 8), line1_text, font=f1, fill=(0, 0, 0, 210), stroke_width=sw1, stroke_fill=(0, 0, 0, 210))
    draw.text((x1_draw, y1_draw), line1_text, font=f1, fill=(255, 255, 255, 255), stroke_width=sw1, stroke_fill=(0, 0, 0, 255))

    x2_draw = left_x - bb2[0]
    y2_draw = y2 - bb2[1]
    draw.text((x2_draw + 7, y2_draw + 8), line2_text, font=f2, fill=(0, 0, 0, 210), stroke_width=sw2, stroke_fill=(0, 0, 0, 210))
    draw.text((x2_draw, y2_draw), line2_text, font=f2, fill=(255, 224, 27, 255), stroke_width=sw2, stroke_fill=(0, 0, 0, 255))

    bw = 16
    draw.rectangle([(0, 0), (w - 1, h - 1)], outline=(border_rgb[0], border_rgb[1], border_rgb[2], 255), width=bw)

    img.convert("RGB").save(out_path, format="JPEG", quality=95)
    return out_path


# ============================================================
# 11. 립싱크 + 스톡 배경/HUD 24fps 합성 + BGM 연속 믹싱
# ============================================================
def compute_mouth_and_sub_segments(
    audio_path: str,
    sub_chunks: list[str],
    chunk_ms: int = 80,
) -> tuple[list[tuple[int, bool, float]], float]:
    audio = AudioSegment.from_file(audio_path)
    total_ms = len(audio)
    if total_ms <= 0:
        raise RuntimeError(f"오디오 길이가 0입니다: {audio_path}")

    n_sub = max(len(sub_chunks), 1)
    weights = [max(len(re.sub(r"\s+", "", c)), 1) for c in sub_chunks] if sub_chunks else [1]
    total_w = sum(weights)
    sub_ranges = []
    acc = 0
    for i, w_val in enumerate(weights):
        s_ms = int(total_ms * acc / total_w)
        acc += w_val
        e_ms = total_ms if i == n_sub - 1 else int(total_ms * acc / total_w)
        sub_ranges.append((s_ms, e_ms))

    def find_sub_idx(t_ms: int) -> int:
        for i, (s_ms, e_ms) in enumerate(sub_ranges):
            if s_ms <= t_ms < e_ms:
                return i
        return n_sub - 1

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
    cur_key = None
    cur_ms = 0

    for i, db in enumerate(levels):
        t_start = i * chunk_ms
        dur_ms = min(chunk_ms, total_ms - t_start)
        sub_idx = find_sub_idx(t_start + dur_ms // 2)
        is_open = db >= threshold
        key = (sub_idx, is_open)

        if cur_key is None:
            cur_key = key
            cur_ms = dur_ms
        elif key == cur_key:
            cur_ms += dur_ms
        else:
            segments.append((cur_key[0], cur_key[1], cur_ms / 1000.0))
            cur_key = key
            cur_ms = dur_ms

    if cur_key is not None and cur_ms > 0:
        segments.append((cur_key[0], cur_key[1], cur_ms / 1000.0))

    last_sub, last_open, last_dur = segments[-1]
    segments[-1] = (last_sub, last_open, last_dur + 0.25)
    return segments, total_ms / 1000.0


def render_scene_mp4(
    bg_source: str,
    bg_is_video: bool,
    hud_paths: dict[tuple[int, bool], str],
    segments: list[tuple[int, bool, float]],
    audio_dur: float,
    audio_wav: str,
    out_mp4: str,
    concat_txt: str,
    prog_png: str,
    mode: str,
    ticker_png: str | None = None,
    badge_png: str | None = None,
):
    lines = []
    for sub_idx, is_open, dur in segments:
        target = os.path.abspath(hud_paths[(sub_idx, is_open)]).replace("'", "'\\''")
        lines.append(f"file '{target}'")
        lines.append(f"duration {dur:.3f}")
    last_target = os.path.abspath(hud_paths[(segments[-1][0], segments[-1][1])]).replace("'", "'\\''")
    lines.append(f"file '{last_target}'")

    with open(concat_txt, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    safe_dur = max(audio_dur, 0.1)
    bg_input = ["-stream_loop", "-1", "-i", bg_source] if bg_is_video else ["-loop", "1", "-i", bg_source]

    if mode == "long" and ticker_png and badge_png:
        filter_complex = (
            f"[0:v]fps={FPS},format=rgba[bg];"
            f"[1:v]fps={FPS},format=rgba[hud];"
            "[bg][hud]overlay=x=0:y=0:eof_action=pass[vbase];"
            "[2:a]asplit=2[a_wave][a_out];"
            f"[a_wave]showwaves=s=620x64:mode=cline:rate={FPS}:colors=0xFFE033:scale=sqrt,format=rgba,colorkey=0x000000:0.08:0.05[wave];"
            "[vbase][wave]overlay=x=66:y=740:eof_action=pass[v1];"
            "[v1][4:v]overlay=x='W-mod(t*130\\,W+w)':y=1026:eof_action=pass[v2];"
            "[v2][5:v]overlay=x=0:y=1026:eof_action=pass[v3];"
            f"[v3][3:v]overlay=x='-w+w*min(1\\,t/{safe_dur:.3f})':y=0:eof_action=pass,format=yuv420p[vout]"
        )
        cmd = (
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
            + bg_input
            + [
                "-f", "concat", "-safe", "0", "-i", concat_txt,
                "-i", audio_wav,
                "-loop", "1", "-i", prog_png,
                "-loop", "1", "-i", ticker_png,
                "-loop", "1", "-i", badge_png,
                "-filter_complex", filter_complex,
                "-map", "[vout]", "-map", "[a_out]",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-r", str(FPS), "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
                "-t", f"{safe_dur:.3f}",
                "-movflags", "+faststart",
                out_mp4,
            ]
        )
    else:
        filter_complex = (
            f"[0:v]fps={FPS},format=rgba[bg];"
            f"[1:v]fps={FPS},format=rgba[hud];"
            "[bg][hud]overlay=x=0:y=0:eof_action=pass[vbase];"
            "[2:a]asplit=2[a_wave][a_out];"
            f"[a_wave]showwaves=s=700x60:mode=cline:rate={FPS}:colors=0xFFE033:scale=sqrt,format=rgba,colorkey=0x000000:0.08:0.05[wave];"
            "[vbase][wave]overlay=x=190:y=555:eof_action=pass[v1];"
            f"[v1][3:v]overlay=x='-w+w*min(1\\,t/{safe_dur:.3f})':y=0:eof_action=pass,format=yuv420p[vout]"
        )
        cmd = (
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
            + bg_input
            + [
                "-f", "concat", "-safe", "0", "-i", concat_txt,
                "-i", audio_wav,
                "-loop", "1", "-i", prog_png,
                "-filter_complex", filter_complex,
                "-map", "[vout]", "-map", "[a_out]",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-r", str(FPS), "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
                "-t", f"{safe_dur:.3f}",
                "-movflags", "+faststart",
                out_mp4,
            ]
        )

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


def find_bgm_path() -> str | None:
    for fname in ("bgm.mp3", "bgm.wav", "bgm.m4a", "BGM.mp3"):
        p = os.path.join(ASSETS_DIR, fname)
        if os.path.exists(p):
            return p
    return None


def mix_bgm_into_video(in_mp4: str, out_mp4: str, bgm_path: str | None) -> str:
    if not bgm_path:
        return in_mp4

    filter_norm = (
        f"[0:a]volume=1.0[voice];"
        f"[1:a]volume={BGM_VOLUME:.3f},afade=t=in:st=0:d=1.2[bgm];"
        "[voice][bgm]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]"
    )
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", in_mp4,
        "-stream_loop", "-1", "-i", bgm_path,
        "-filter_complex", filter_norm,
        "-map", "0:v", "-map", "[aout]",
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
        "-shortest", "-movflags", "+faststart",
        out_mp4,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode == 0 and os.path.exists(out_mp4):
        print(f"[BGM 합성 완료] {os.path.basename(out_mp4)}")
        return out_mp4

    filter_compat = (
        f"[0:a]volume=1.8[voice];"
        f"[1:a]volume={BGM_VOLUME * 1.8:.3f},afade=t=in:st=0:d=1.2[bgm];"
        "[voice][bgm]amix=inputs=2:duration=first:dropout_transition=2[aout]"
    )
    cmd[cmd.index(filter_norm)] = filter_compat
    res2 = subprocess.run(cmd, capture_output=True, text=True)
    if res2.returncode == 0 and os.path.exists(out_mp4):
        print(f"[BGM 합성 완료(호환 모드)] {os.path.basename(out_mp4)}")
        return out_mp4

    print(f"[경고] BGM 합성 건너뜀: {res2.stderr[:200]}")
    return in_mp4


# ============================================================
# 12. 유튜브 비공개 업로드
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
# 13. 텔레그램 알림 및 대본 전송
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
        f"=== {TODAY_STR} 만담 뉴스 대본 (배속 {AUDIO_SPEED}x) ===",
        f"롱폼 제목: {pkg['title']}",
        f"썸네일: [{pkg['thumbnail_top']}] {pkg['thumbnail_line1']} / {pkg['thumbnail_line2']}",
        "",
    ]
    for i, sc in enumerate(pkg["long_scenes"], start=1):
        lines.extend(
            [
                f"[장면 {i} - {sc['category']} / {sc['emotion']}] {sc['subtitle']}",
                "핵심 포인트: " + " | ".join(sc["key_points"]),
                "스톡 키워드: " + ", ".join(sc["stock_keywords"]),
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
# 14. 메인 파이프라인
# ============================================================
def main():
    print(f"=== [{TODAY_STR}] 만담 뉴스 봇 실행 시작 (음성 {AUDIO_SPEED}배속) ===")
    resolve_korean_font_path()

    bgm_path = find_bgm_path()
    if bgm_path:
        print(f"[BGM] 사용 파일: {bgm_path}")
    else:
        print("[안내] assets/bgm.mp3 없음 → BGM 없이 진행")

    if PIXABAY_API_KEY:
        print("[스톡 영상] Pixabay API 활성화")
    else:
        print("[안내] PIXABAY_API_KEY 미설정 → 스튜디오 그래픽 배경으로 진행")

    news_data = collect_all_news()

    pkg = generate_story_package(news_data)
    script_txt = save_script_txt(pkg, os.path.join(OUTPUT_DIR, f"script_{DATE_TAG}.txt"))
    total_scenes = len(pkg["long_scenes"])
    print(f"[대본 생성 완료] 롱폼 장면 수: {total_scenes}")

    headlines = build_ticker_headlines(news_data, pkg)
    ticker_png = os.path.join(OUTPUT_DIR, "ticker_strip.png")
    badge_png = os.path.join(OUTPUT_DIR, "ticker_badge.png")
    build_ticker_assets(headlines, ticker_png, badge_png)

    # 롱폼 장면별 생성
    long_mp4_parts = []
    for idx, sc in enumerate(pkg["long_scenes"], start=1):
        print(f"[롱폼 장면 {idx}/{total_scenes}] {sc['category']} ({sc['emotion']})")
        raw_mp3 = os.path.join(OUTPUT_DIR, f"long_{idx}_raw.mp3")
        fast_wav = os.path.join(OUTPUT_DIR, f"long_{idx}_fast.wav")
        synthesize_tts(sc["narration"], raw_mp3)
        speed_up_audio(raw_mp3, fast_wav, speed=AUDIO_SPEED)

        sub_chunks = split_subtitles(sc["narration"], max_chars=34)
        segments, audio_dur = compute_mouth_and_sub_segments(fast_wav, sub_chunks, chunk_ms=80)

        prefix = os.path.join(OUTPUT_DIR, f"long_{idx}")
        stock_mp4 = prepare_pixabay_bg_video(sc["stock_keywords"], 1920, 1080, audio_dur, prefix)
        if stock_mp4:
            bg_source, bg_is_video = stock_mp4, True
        else:
            bg_jpg = f"{prefix}_bg_fallback.jpg"
            create_broadcast_bg(sc["category"], 1920, 1080).save(bg_jpg, format="JPEG", quality=92)
            bg_source, bg_is_video = bg_jpg, False

        closed_png, open_png = resolve_character_pair(sc["emotion"])
        hud_paths = render_hud_overlay_set(
            1920,
            1080,
            closed_png,
            open_png,
            sub_chunks,
            prefix,
            mode="long",
            category=sc["category"],
            subtitle=sc["subtitle"],
            key_points=sc["key_points"],
            scene_idx=idx,
            total_scenes=total_scenes,
        )

        _, _, _, _, accent = CATEGORY_THEMES.get(sc["category"], DEFAULT_THEME)
        prog_png = f"{prefix}_prog.png"
        build_progress_bar_png(1920, 8, accent, prog_png)

        scene_mp4 = f"{prefix}.mp4"
        concat_txt = f"{prefix}_concat.txt"
        render_scene_mp4(
            bg_source,
            bg_is_video,
            hud_paths,
            segments,
            audio_dur,
            fast_wav,
            scene_mp4,
            concat_txt,
            prog_png,
            mode="long",
            ticker_png=ticker_png,
            badge_png=badge_png,
        )
        long_mp4_parts.append(scene_mp4)

    long_raw_mp4 = os.path.join(OUTPUT_DIR, f"long_raw_{DATE_TAG}.mp4")
    concat_mp4_files(
        long_mp4_parts,
        long_raw_mp4,
        os.path.join(OUTPUT_DIR, "long_scenes_list.txt"),
    )
    long_final_mp4 = mix_bgm_into_video(
        long_raw_mp4,
        os.path.join(OUTPUT_DIR, f"long_final_{DATE_TAG}.mp4"),
        bgm_path,
    )
    print(f"[롱폼 완성] {long_final_mp4}")

    # 쇼츠 생성
    sh = pkg["shorts"]
    print(f"[쇼츠 생성] ({sh['emotion']})")
    sh_raw_mp3 = os.path.join(OUTPUT_DIR, "shorts_raw.mp3")
    sh_fast_wav = os.path.join(OUTPUT_DIR, "shorts_fast.wav")
    synthesize_tts(sh["narration"], sh_raw_mp3)
    speed_up_audio(sh_raw_mp3, sh_fast_wav, speed=AUDIO_SPEED)

    sh_subs = split_subtitles(sh["narration"], max_chars=22)
    sh_segments, sh_dur = compute_mouth_and_sub_segments(sh_fast_wav, sh_subs, chunk_ms=80)

    lead_cat = pkg["long_scenes"][0]["category"]
    sh_prefix = os.path.join(OUTPUT_DIR, "shorts")
    sh_stock_mp4 = prepare_pixabay_bg_video(sh["stock_keywords"], 1080, 1920, sh_dur, sh_prefix)
    if sh_stock_mp4:
        sh_bg_source, sh_bg_is_video = sh_stock_mp4, True
    else:
        sh_bg_jpg = f"{sh_prefix}_bg_fallback.jpg"
        create_broadcast_bg(lead_cat, 1080, 1920).save(sh_bg_jpg, format="JPEG", quality=92)
        sh_bg_source, sh_bg_is_video = sh_bg_jpg, False

    sh_closed_png, sh_open_png = resolve_character_pair(sh["emotion"])
    sh_huds = render_hud_overlay_set(
        1080,
        1920,
        sh_closed_png,
        sh_open_png,
        sh_subs,
        sh_prefix,
        mode="shorts",
        hook_text=sh["hook_text"],
        key_point_short=sh["key_point"],
    )

    sh_prog_png = f"{sh_prefix}_prog.png"
    build_progress_bar_png(1080, 10, (255, 224, 51), sh_prog_png)

    sh_raw_mp4 = os.path.join(OUTPUT_DIR, f"shorts_raw_{DATE_TAG}.mp4")
    render_scene_mp4(
        sh_bg_source,
        sh_bg_is_video,
        sh_huds,
        sh_segments,
        sh_dur,
        sh_fast_wav,
        sh_raw_mp4,
        f"{sh_prefix}_concat.txt",
        sh_prog_png,
        mode="shorts",
    )
    sh_final_mp4 = mix_bgm_into_video(
        sh_raw_mp4,
        os.path.join(OUTPUT_DIR, f"shorts_final_{DATE_TAG}.mp4"),
        bgm_path,
    )
    print(f"[쇼츠 완성] {sh_final_mp4}")

    # 레퍼런스형 칠판 + 붉은 테두리 + 흰색/노란색 2줄 대형 썸네일 생성
    thumb_path = make_thumbnail(
        pkg["thumbnail_top"],
        pkg["thumbnail_line1"],
        pkg["thumbnail_line2"],
        os.path.join(OUTPUT_DIR, f"thumbnail_{DATE_TAG}.jpg"),
    )

    # 유튜브 비공개 업로드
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
        f"<b>[{html.escape(TODAY_STR)}] 만담 뉴스 영상 업로드 완료 (비공개 / {AUDIO_SPEED}배속)</b>\n\n"
        f"<b>롱폼:</b> {html.escape(long_title)}\n"
        f"검수 링크: {long_studio_url}\n\n"
        f"<b>쇼츠:</b> {html.escape(shorts_title)}\n"
        f"검수 링크: {shorts_studio_url}\n\n"
        "확인 후 YouTube Studio에서 쇼츠의 '관련 동영상'을 롱폼으로 연결하고 공개 전환하세요."
    )
    send_telegram_message(msg)
    send_telegram_document(script_txt, caption=f"{TODAY_STR} 만담 뉴스 대본 ({AUDIO_SPEED}배속)")
    print("=== 전체 파이프라인 완료 ===")


if __name__ == "__main__":
    main()
