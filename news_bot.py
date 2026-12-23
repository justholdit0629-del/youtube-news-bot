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

# 방송국 우측 상단 로고 텍스트 (채널명 확정 시 여기만 수정)
CHANNEL_NAME = "팩트체크"
CHANNEL_SUB = "NEWS"

# 캐릭터 연출 모드: "auto"(초반 앵커샷 → 본론 원형 PiP), "pip"(항상 우측하단 원형), "anchor"(항상 좌측 앵커)
CHAR_STYLE = "auto"

PRIMARY_TEXT_MODEL = "gemini-3.8-flash"
ELEVENLABS_MODEL = "eleven_flash_v2_5"

AUDIO_SPEED = 1.3      # 요청하신 1.3배속
FPS = 24
BGM_VOLUME = 0.09      # BGM 파일이 있을 때만 적용
STOCK_CLIP_SEC = 6     # 6초마다 배경 동영상 컷 전환 (방송 뉴스 템포)

VALID_EMOTIONS = ("neutral", "happy", "angry", "sad", "surprised")
CATEGORIES = ["정치", "경제", "국제", "IT", "사회", "연예"]

# 분야별 방송 포인트 컬러 (헤드라인 바 왼쪽 배지 및 폴백 배경용)
CATEGORY_ACCENTS = {
    "정치": (22, 58, 128),    # 딥 네이비
    "경제": (14, 96, 82),     # 딥 에메랄드
    "국제": (20, 72, 145),    # 로열 블루
    "IT": (48, 36, 138),      # 테크 인디고
    "사회": (178, 34, 34),    # 뉴스 레드
    "연예": (142, 36, 108),   # 마젠타 퍼플
}
DEFAULT_ACCENT = (18, 52, 118)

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


def split_subtitles(text: str, max_chars: int = 32) -> list[str]:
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
# 6. 하이텐션 만담 대본 + 스톡 키워드 + 방송 헤드라인 생성
# ============================================================
def _normalize_keywords(raw_kws, category: str) -> list[str]:
    kws = []
    if isinstance(raw_kws, list):
        for k in raw_kws:
            clean = re.sub(r"[^a-zA-Z0-9\s-]", "", str(k or "")).strip()
            if clean and clean.lower() not in [x.lower() for x in kws]:
                kws.append(clean[:36])
    for dk in CATEGORY_DEFAULT_KEYWORDS.get(category, ["city", "business"]):
        if len(kws) >= 8:
            break
        if dk.lower() not in [x.lower() for x in kws]:
            kws.append(dk)
    return kws[:8]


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
   - long_scenes 6개 합계: 공백 포함 약 4,500~5,000자 (장면당 약 750~850자).
   - shorts narration: 공백 포함 약 280~350자 (가장 흥미로운 이슈 1개를 뽑아 풀버전 시청을 유도).
5. 방송 하단 헤드라인(subtitle):
   - MBC·KNN 뉴스 하단 흰색 바에 들어갈 1줄 핵심 뉴스 제목 (공백 포함 20~28자, 예: "인간의 통제를 벗어난 AI··· '체르노빌급 재앙' 경고")
6. 썸네일 문구(2줄 핵심 카피):
   - thumbnail_top: 상단 작은 보조 문구 (예: "오늘 난리 난 이유", 10자 이내)
   - thumbnail_line1: 흰색 1번째 초대형 줄 (공백 포함 7~11자)
   - thumbnail_line2: 노란색 2번째 초대형 줄 (공백 포함 7~11자)
7. stock_keywords: Pixabay 무료 스톡 영상 검색용 **짧은 영어 키워드 5개** (각 1~2단어, 장면 내용에 어울리는 역동적인 배경, 특정 한국인 이름 금지).
8. emotion 값은 반드시 다음 5개 중 하나만 사용하세요: neutral, happy, angry, sad, surprised

[반드시 아래 JSON 스키마로만 응답]
{{
  "title": "클릭을 유도하는 롱폼 유튜브 제목 (55자 이내)",
  "description": "유튜브 설명글 (요약 + 해시태그 포함)",
  "tags": ["뉴스", "오늘의뉴스", "이슈정리", "팩트체크"],
  "thumbnail_top": "오늘 핵심 정리",
  "thumbnail_line1": "흰색 첫째 줄 7~11자",
  "thumbnail_line2": "노란 둘째 줄 7~11자",
  "long_scenes": [
    {{
      "category": "정치",
      "subtitle": "방송 하단 흰색 바용 뉴스 헤드라인 (20~28자)",
      "stock_keywords": ["government", "city", "meeting", "building", "flag"],
      "emotion": "neutral",
      "narration": "해당 장면의 하이텐션 낭독 대사"
    }}
  ],
  "shorts": {{
    "title": "쇼츠 제목 (45자 이내)",
    "description": "쇼츠 설명글 (풀버전 안내 포함)",
    "hook_text": "쇼츠 상단 후킹 헤드라인 (18자 이내)",
    "stock_keywords": ["breaking news", "city night", "technology"],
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

        normalized_scenes.append(
            {
                "category": cat,
                "subtitle": str(sc.get("subtitle") or f"{cat} 주요 소식 핵심 정리").strip(),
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
        sh_narration = normalized_scenes[0]["narration"][:320]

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
        "tags": pkg.get("tags") or ["오늘의뉴스", "뉴스정리", "팩트체크"],
        "thumbnail_top": str(pkg.get("thumbnail_top") or f"{TODAY_STR[:5]} 핵심 이슈").strip()[:16],
        "thumbnail_line1": t_line1[:16],
        "thumbnail_line2": t_line2[:16],
        "long_scenes": normalized_scenes,
        "shorts": {
            "title": str(shorts.get("title") or f"{TODAY_STR} 핵심 뉴스 한눈에").strip(),
            "description": str(shorts.get("description") or "전체 내용은 풀버전에서 확인하세요.").strip(),
            "hook_text": str(shorts.get("hook_text") or "오늘 난리 난 소식!").strip(),
            "stock_keywords": _normalize_keywords(shorts.get("stock_keywords"), lead_cat),
            "emotion": sh_emotion,
            "narration": sh_narration,
        },
    }


# ============================================================
# 7. Pixabay 무료 스톡 영상 자동 수집 (6초 빠른 컷 전환)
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
        too_big = 1 if max(w, h) > 2200 else 0
        orient_ok = 1 if ((h >= w) if prefer_portrait else (w >= h)) else 0
        target_w = 720 if prefer_portrait else 1280
        diff = abs(w - target_w)
        candidates.append((orient_ok, -too_big, -diff, url))

    if not candidates:
        return None
    candidates.sort(reverse=True)
    return candidates[0][3]


def search_pixabay_clips(keywords: list[str], prefer_portrait: bool, max_clips: int = 6) -> list[tuple[int, str]]:
    if not PIXABAY_API_KEY:
        return []

    url = _url(("pixabay", "com"), "/api/videos/")
    headers = {"User-Agent": "Mozilla/5.0"}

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
                "per_page": 10,
            }
            resp = requests.get(url, headers=headers, params=params, timeout=20)
            if resp.status_code != 200:
                print(f"[경고] Pixabay 검색 실패 ({kw}, HTTP {resp.status_code})")
                time.sleep(0.5)
                continue
            data = resp.json()
            for hit in data.get("hits") or []:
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
            time.sleep(0.25)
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
    need_clips = max(3, min(7, int(math.ceil(target_dur / STOCK_CLIP_SEC))))
    clips = search_pixabay_clips(keywords, prefer_portrait=prefer_portrait, max_clips=need_clips)
    if not clips:
        print(f"[안내] Pixabay 일치 영상 없음({keywords[:3]}) → 방송 스튜디오 그래픽 배경 대체")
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

            # 방송 자료화면처럼 선명한 색감 유지 (불필요한 암전 제거)
            vf = (
                f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},fps={FPS},setsar=1,"
                "eq=contrast=1.05:saturation=1.04"
            )
            cmd = [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-i", raw_path,
                "-t", str(STOCK_CLIP_SEC),
                "-vf", vf,
                "-an",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23",
                "-pix_fmt", "yuv420p",
                norm_path,
            ]
            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode == 0 and os.path.exists(norm_path):
                norm_paths.append(norm_path)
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
        print(f"[스톡 배경 준비 완료] Pixabay {len(norm_paths)}개 컷 조합 ({STOCK_CLIP_SEC}초 간격)")
        return bg_mp4
    return norm_paths[0]


# ============================================================
# 8. 폴백용 깔끔한 방송국 스튜디오 배경
# ============================================================
def _lerp_color(c1, c2, t: float):
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


def create_broadcast_bg(category: str, width: int, height: int) -> Image.Image:
    accent = CATEGORY_ACCENTS.get(category, DEFAULT_ACCENT)
    c_top = (max(8, accent[0] // 3), max(12, accent[1] // 3), max(28, accent[2] // 2))
    c_bot = (6, 10, 22)

    gw, gh = 48, 27
    grad = Image.new("RGB", (gw, gh))
    px = grad.load()
    for y in range(gh):
        ty = y / max(gh - 1, 1)
        for x in range(gw):
            tx = x / max(gw - 1, 1)
            px[x, y] = _lerp_color(c_top, c_bot, 0.7 * ty + 0.3 * tx)
    bg = grad.resize((width, height), resample=Image.BICUBIC).convert("RGBA")

    glow = Image.new("RGBA", (160, 90), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((10, -10, 130, 75), fill=(accent[0], accent[1], accent[2], 140))
    glow = glow.filter(ImageFilter.GaussianBlur(16)).resize((width, height), resample=Image.BICUBIC)
    return Image.alpha_composite(bg, glow).convert("RGB")


# ============================================================
# 9. ElevenLabs TTS 생성 + 1.3배속 변환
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

    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", in_mp3,
        "-filter:a", ",".join(filters),
        "-ar", "44100", "-ac", "2",
        "-c:a", "pcm_s16le",
        out_wav,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg 오디오 배속 변환 실패: {res.stderr}")
    return out_wav


# ============================================================
# 10. 방송국 뉴스 스타일 HUD (MBC/KNN 레퍼런스 기반) + 칠판 썸네일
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


def _make_circular_pip_avatar(char_path: str, diameter: int = 232, bounce: int = 0) -> Image.Image:
    """우측 하단 방송국 원형 PiP 아바타 생성 (안티앨리어싱 원형 마스크)"""
    src = Image.open(char_path).convert("RGBA")
    # 상반신/얼굴이 원 중앙에 예쁘게 들어오도록 상단 기준 크롭
    sw, sh = src.size
    crop_h = int(min(sh, sw * 1.15))
    cropped = src.crop((0, 0, sw, crop_h))
    cropped = ImageOps.fit(cropped, (diameter, diameter), method=RESAMPLE, centering=(0.5, 0.15))

    # 깔끔한 밝은 스튜디오 원형 배경 위에 캐릭터 합성
    circle_bg = Image.new("RGBA", (diameter, diameter), (228, 234, 242, 255))
    circle_bg.alpha_composite(cropped, (0, bounce))

    # 4배 해상도 원형 마스크로 톱니 없는 매끄러운 원형 테두리 생성
    big = diameter * 4
    mask = Image.new("L", (big, big), 0)
    md = ImageDraw.Draw(mask)
    md.ellipse((8, 8, big - 8, big - 8), fill=255)
    mask = mask.resize((diameter, diameter), resample=RESAMPLE)

    out = Image.new("RGBA", (diameter + 16, diameter + 16), (0, 0, 0, 0))
    # 부드러운 그림자
    shadow = Image.new("RGBA", (diameter, diameter), (0, 0, 0, 140))
    shadow.putalpha(mask)
    shadow = shadow.filter(ImageFilter.GaussianBlur(5))
    out.alpha_composite(shadow, (8, 10))

    circle_bg.putalpha(mask)
    out.alpha_composite(circle_bg, (8, 8))

    # 얇고 세련된 화이트 링 테두리
    ring_big = Image.new("RGBA", (big + 64, big + 64), (0, 0, 0, 0))
    rd = ImageDraw.Draw(ring_big)
    rd.ellipse((32, 32, big + 32, big + 32), outline=(255, 255, 255, 235), width=16)
    ring = ring_big.resize((diameter + 16, diameter + 16), resample=RESAMPLE)
    out = Image.alpha_composite(out, ring)
    return out


def _draw_broadcast_chrome_long(
    layer: Image.Image,
    category: str,
    headline: str,
    show_source_tag: bool,
    has_pip_right: bool,
):
    """MBC/KNN 스타일: 우측 상단 방송 로고 + 좌측 상단 자료화면 배지 + 하단 흰색 헤드라인 바"""
    w, h = layer.size
    draw = ImageDraw.Draw(layer)
    accent = CATEGORY_ACCENTS.get(category, DEFAULT_ACCENT)

    # 1) 우측 상단 깔끔한 방송국 워터마크 로고
    logo_f = load_korean_font(44)
    sub_f = load_korean_font(22)
    lbb = draw.textbbox((0, 0), CHANNEL_NAME, font=logo_f)
    lw = lbb[2] - lbb[0]
    lx = w - lw - 54
    ly = 38
    draw.text((lx + 2, ly + 3), CHANNEL_NAME, font=logo_f, fill=(0, 0, 0, 140))
    draw.text((lx, ly), CHANNEL_NAME, font=logo_f, fill=(255, 255, 255, 240))
    sbb = draw.textbbox((0, 0), CHANNEL_SUB, font=sub_f)
    sw = sbb[2] - sbb[0]
    sx = w - sw - 54
    sy = ly + (lbb[3] - lbb[1]) + 8
    draw.text((sx + 2, sy + 2), CHANNEL_SUB, font=sub_f, fill=(0, 0, 0, 140))
    draw.text((sx, sy), CHANNEL_SUB, font=sub_f, fill=(220, 232, 248, 225))

    # 2) 좌측 상단 미니 배지 (KNN 스타일: 카테고리 + 자료화면)
    tag_f = load_korean_font(24)
    cat_label = f" {category} 이슈 "
    cbb = draw.textbbox((0, 0), cat_label, font=tag_f)
    cw = (cbb[2] - cbb[0]) + 24
    draw.rectangle([(54, 42), (54 + cw, 82)], fill=(accent[0], accent[1], accent[2], 235))
    _draw_centered_text(draw, (54, 42, 54 + cw, 82), cat_label, tag_f, (255, 255, 255, 255))

    if show_source_tag:
        src_f = load_korean_font(22)
        draw.rectangle([(54, 88), (168, 122)], fill=(255, 255, 255, 230))
        _draw_centered_text(draw, (54, 88, 168, 122), "자료화면", src_f, (22, 28, 40, 255))

    # 3) 하단 방송국 스타일 흰색 헤드라인 바 (Lower-Third)
    bar_x0 = 54
    bar_x1 = 1665 if has_pip_right else 1866
    bar_y0 = 928
    bar_y1 = 1026

    # 은은한 드롭 섀도우
    draw.rectangle([(bar_x0 + 4, bar_y0 + 6), (bar_x1 + 4, bar_y1 + 6)], fill=(0, 0, 0, 110))
    # 순백색 메인 바
    draw.rectangle([(bar_x0, bar_y0), (bar_x1, bar_y1)], fill=(250, 252, 255, 248))
    # 왼쪽 컬러 로고 블록
    badge_w = 186
    draw.rectangle([(bar_x0, bar_y0), (bar_x0 + badge_w, bar_y1)], fill=(accent[0], accent[1], accent[2], 255))
    # 상단 얇은 포인트 라인
    draw.rectangle([(bar_x0 + badge_w, bar_y0), (bar_x1, bar_y0 + 5)], fill=(accent[0], accent[1], accent[2], 255))

    b_top_f = load_korean_font(30)
    b_bot_f = load_korean_font(22)
    _draw_centered_text(draw, (bar_x0, bar_y0 + 12, bar_x0 + badge_w, bar_y0 + 54), category, b_top_f, (255, 255, 255, 255))
    _draw_centered_text(draw, (bar_x0, bar_y0 + 56, bar_x0 + badge_w, bar_y1 - 8), "FACT CHECK", b_bot_f, (255, 224, 51, 255))

    # 헤드라인 텍스트 (길이에 따라 폰트 크기 자동 맞춤)
    text_x0 = bar_x0 + badge_w + 28
    text_max_w = bar_x1 - text_x0 - 28
    clean_hl = " ".join(str(headline or "").split())
    hl_font = load_korean_font(50)
    for fsize in (52, 48, 44, 40, 36):
        cand_f = load_korean_font(fsize)
        if draw.textbbox((0, 0), clean_hl, font=cand_f)[2] <= text_max_w:
            hl_font = cand_f
            break
    else:
        hl_font = load_korean_font(34)

    hbb = draw.textbbox((0, 0), clean_hl, font=hl_font)
    hy = bar_y0 + (bar_y1 - bar_y0 - (hbb[3] - hbb[1])) // 2 - hbb[1]
    draw.text((text_x0, hy), clean_hl, font=hl_font, fill=(14, 24, 58, 255))


def _draw_broadcast_subtitle_long(layer: Image.Image, text: str, has_pip_right: bool):
    """헤드라인 바 바로 위에 뜨는 깔끔한 방송 자막"""
    clean = " ".join(str(text or "").split())
    if not clean:
        return
    draw = ImageDraw.Draw(layer)
    sf = load_korean_font(40)
    max_w = 1480 if has_pip_right else 1680
    lines = wrap_text(draw, clean, sf, max_w, stroke_width=2)
    if len(lines) > 1:
        sf = load_korean_font(35)
        lines = wrap_text(draw, clean, sf, max_w, stroke_width=2)[:2]

    line_sizes = []
    for ln in lines:
        bb = draw.textbbox((0, 0), ln, font=sf, stroke_width=2)
        line_sizes.append((ln, bb[2] - bb[0], bb[3] - bb[1], bb))

    pad_x, pad_y = 26, 12
    box_w = max(ls[1] for ls in line_sizes) + pad_x * 2
    box_h = sum(ls[2] for ls in line_sizes) + max(len(line_sizes) - 1, 0) * 10 + pad_y * 2

    center_x = 860 if has_pip_right else 960
    x0 = max(54, center_x - box_w // 2)
    y1 = 910
    y0 = y1 - box_h

    draw.rounded_rectangle([(x0, y0), (x0 + box_w, y1)], radius=10, fill=(8, 12, 22, 188))
    cur_y = y0 + pad_y
    for ln, lw, lh, bb in line_sizes:
        tx = x0 + (box_w - lw) // 2 - bb[0]
        draw.text((tx, cur_y - bb[1]), ln, font=sf, fill=(255, 255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0, 230))
        cur_y += lh + 10


def _build_shorts_chrome(width: int, height: int, hook_text: str, category: str) -> Image.Image:
    """쇼츠용 깔끔한 방송국 스타일 (배경 동영상 극대화)"""
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    accent = CATEGORY_ACCENTS.get(category, DEFAULT_ACCENT)

    # 상단 방송 헤드라인 배너
    draw.rectangle([(0, 0), (width, 260)], fill=(10, 16, 30, 210))
    draw.rectangle([(0, 252), (width, 260)], fill=(255, 224, 51, 255))

    badge_f = load_korean_font(28)
    draw.rounded_rectangle([(44, 34), (244, 80)], radius=8, fill=(accent[0], accent[1], accent[2], 255))
    _draw_centered_text(draw, (44, 34, 244, 80), f"{CHANNEL_NAME} {CHANNEL_SUB}", badge_f, (255, 255, 255, 255))

    hook_f = load_korean_font(62)
    lines = wrap_text(draw, hook_text, hook_f, width - 90, stroke_width=3)
    if len(lines) > 2:
        hook_f = load_korean_font(52)
        lines = wrap_text(draw, hook_text, hook_f, width - 90, stroke_width=3)[:2]
    cy = 104 if len(lines) == 2 else 132
    for ln in lines:
        bb = draw.textbbox((0, 0), ln, font=hook_f, stroke_width=3)
        lw = bb[2] - bb[0]
        draw.text(((width - lw) // 2 - bb[0], cy - bb[1]), ln, font=hook_f, fill=(255, 224, 51, 255), stroke_width=3, stroke_fill=(0, 0, 0, 255))
        cy += (bb[3] - bb[1]) + 14

    # 하단 풀버전 안내 얇은 바
    draw.rectangle([(0, 1780), (width, height)], fill=(195, 28, 32, 235))
    cta_f = load_korean_font(42)
    _draw_centered_text(draw, (0, 1780, width, height), "▼ 아래 버튼 눌러 풀버전 보기", cta_f, (255, 255, 255, 255))
    return layer


def _draw_shorts_subtitle(layer: Image.Image, text: str, width: int):
    clean = " ".join(str(text or "").split())
    if not clean:
        return
    draw = ImageDraw.Draw(layer)
    sf = load_korean_font(50)
    lines = wrap_text(draw, clean, sf, width - 140, stroke_width=3)
    if len(lines) > 2:
        sf = load_korean_font(42)
        lines = wrap_text(draw, clean, sf, width - 140, stroke_width=2)[:3]

    line_sizes = []
    for ln in lines:
        bb = draw.textbbox((0, 0), ln, font=sf, stroke_width=3)
        line_sizes.append((ln, bb[2] - bb[0], bb[3] - bb[1], bb))

    pad_x, pad_y = 30, 18
    box_w = max(ls[1] for ls in line_sizes) + pad_x * 2
    box_h = sum(ls[2] for ls in line_sizes) + max(len(line_sizes) - 1, 0) * 14 + pad_y * 2
    x0 = (width - box_w) // 2
    y1 = 1740
    y0 = y1 - box_h

    draw.rounded_rectangle([(x0, y0), (x0 + box_w, y1)], radius=16, fill=(8, 12, 22, 200))
    cur_y = y0 + pad_y
    for ln, lw, lh, bb in line_sizes:
        tx = x0 + (box_w - lw) // 2 - bb[0]
        draw.text((tx, cur_y - bb[1]), ln, font=sf, fill=(255, 255, 255, 255), stroke_width=3, stroke_fill=(0, 0, 0, 255))
        cur_y += lh + 14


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
    hook_text: str = "",
) -> dict[tuple[int, bool], str]:
    frame_paths = {}
    n_sub = max(len(sub_chunks), 1)

    if mode == "long":
        # 앵커용 반신 캐릭터 (좌측 배치, 하단 흰색 바 뒤로 자연스럽게 들어감)
        anchor_chars = {}
        pip_chars = {}
        for is_open, cpath in ((False, closed_png), (True, open_png)):
            bounce = -5 if is_open else 0
            ci = Image.open(cpath).convert("RGBA")
            ci.thumbnail((680, 820), RESAMPLE)
            cw, ch = ci.size
            anchor_chars[is_open] = (ci, (90, max(0, height - ch + 30 + bounce)))
            pip_chars[is_open] = _make_circular_pip_avatar(cpath, diameter=232, bounce=bounce)

        # 두 가지 기본 방송 레이어 캐싱
        anchor_base = {}
        pip_base = {}
        for is_open in (False, True):
            # 1) 앵커 모드: 캐릭터 먼저 → 하단 흰색 바를 캐릭터 위로 덮음 (MBC 뉴스데스크 구도)
            a_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
            ci, pos = anchor_chars[is_open]
            a_layer.alpha_composite(ci, pos)
            _draw_broadcast_chrome_long(a_layer, category, subtitle, show_source_tag=False, has_pip_right=False)
            anchor_base[is_open] = a_layer

            # 2) 원형 PiP 모드: 자료화면 100% 개방 + 하단 흰색 바 + 우측 하단 원형 캐릭터
            p_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
            _draw_broadcast_chrome_long(p_layer, category, subtitle, show_source_tag=True, has_pip_right=True)
            p_layer.alpha_composite(pip_chars[is_open], (width - 248 - 44, height - 248 - 26))
            pip_base[is_open] = p_layer

        for sub_idx, sub_text in enumerate(sub_chunks):
            if CHAR_STYLE == "anchor":
                use_pip = False
            elif CHAR_STYLE == "pip":
                use_pip = True
            else:
                # auto: 초반 25% 앵커 오프닝 → 이후 자료화면 + 원형 PiP
                use_pip = (sub_idx / n_sub) >= 0.25

            for is_open in (False, True):
                frame = (pip_base[is_open] if use_pip else anchor_base[is_open]).copy()
                _draw_broadcast_subtitle_long(frame, sub_text, has_pip_right=use_pip)
                out_path = f"{out_prefix}_hud_{sub_idx}_{1 if is_open else 0}.png"
                frame.save(out_path, format="PNG", compress_level=1)
                frame_paths[(sub_idx, is_open)] = out_path
    else:
        base_chrome = _build_shorts_chrome(width, height, hook_text, category)
        pip_shorts = {
            False: _make_circular_pip_avatar(closed_png, diameter=280, bounce=0),
            True: _make_circular_pip_avatar(open_png, diameter=280, bounce=-5),
        }
        for sub_idx, sub_text in enumerate(sub_chunks):
            for is_open in (False, True):
                frame = base_chrome.copy()
                # 쇼츠는 우측 하단(자막 위)에 깔끔한 원형 캐릭터 배치해 배경 동영상 극대화
                frame.alpha_composite(pip_shorts[is_open], (width - 296 - 36, 1260))
                _draw_shorts_subtitle(frame, sub_text, width)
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
    f1, sw1, _, h1, bb1 = _fit_single_line(draw, line1_text, max_w=1090, max_size=118, min_size=64)
    f2, sw2, _, h2, bb2 = _fit_single_line(draw, line2_text, max_w=1020, max_size=126, min_size=64)

    gap = 18
    y2 = h - 48 - h2
    y1 = y2 - gap - h1

    if top_text and top_text.strip():
        tf = load_korean_font(42)
        tsw = 5
        t_clean = top_text.strip()
        tbb = draw.textbbox((0, 0), t_clean, font=tf, stroke_width=tsw)
        ty = max(36, y1 - (tbb[3] - tbb[1]) - 22)
        draw.text((left_x + 4 - tbb[0], ty + 4 - tbb[1]), t_clean, font=tf, fill=(0, 0, 0, 190), stroke_width=tsw, stroke_fill=(0, 0, 0, 190))
        draw.text((left_x - tbb[0], ty - tbb[1]), t_clean, font=tf, fill=(235, 245, 240, 255), stroke_width=tsw, stroke_fill=(0, 0, 0, 255))

    x1_draw, y1_draw = left_x - bb1[0], y1 - bb1[1]
    draw.text((x1_draw + 7, y1_draw + 8), line1_text, font=f1, fill=(0, 0, 0, 210), stroke_width=sw1, stroke_fill=(0, 0, 0, 210))
    draw.text((x1_draw, y1_draw), line1_text, font=f1, fill=(255, 255, 255, 255), stroke_width=sw1, stroke_fill=(0, 0, 0, 255))

    x2_draw, y2_draw = left_x - bb2[0], y2 - bb2[1]
    draw.text((x2_draw + 7, y2_draw + 8), line2_text, font=f2, fill=(0, 0, 0, 210), stroke_width=sw2, stroke_fill=(0, 0, 0, 210))
    draw.text((x2_draw, y2_draw), line2_text, font=f2, fill=(255, 224, 27, 255), stroke_width=sw2, stroke_fill=(0, 0, 0, 255))

    draw.rectangle([(0, 0), (w - 1, h - 1)], outline=(border_rgb[0], border_rgb[1], border_rgb[2], 255), width=16)
    img.convert("RGB").save(out_path, format="JPEG", quality=95)
    return out_path


# ============================================================
# 11. 립싱크 + 스톡 동영상 배경 24fps 합성 + BGM 선택 믹싱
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
    threshold = max((sum(active) / len(active)) - 8.5, -42.0) if active else -35.0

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
            cur_key, cur_ms = key, dur_ms
        elif key == cur_key:
            cur_ms += dur_ms
        else:
            segments.append((cur_key[0], cur_key[1], cur_ms / 1000.0))
            cur_key, cur_ms = key, dur_ms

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

    filter_complex = (
        f"[0:v]fps={FPS},format=rgba[bg];"
        f"[1:v]fps={FPS},format=rgba[hud];"
        "[bg][hud]overlay=x=0:y=0:eof_action=pass,format=yuv420p[vout]"
    )
    cmd = (
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
        + bg_input
        + [
            "-f", "concat", "-safe", "0", "-i", concat_txt,
            "-i", audio_wav,
            "-filter_complex", filter_complex,
            "-map", "[vout]", "-map", "2:a",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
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
    lines = [f"file '{os.path.abspath(p).replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'" for p in mp4_list]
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
    return in_mp4


# ============================================================
# 12. 유튜브 비공개 업로드 및 텔레그램 알림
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
    response = youtube.videos().insert(part="snippet,status", body=body, media_body=media).execute()
    video_id = response["id"]

    if thumbnail_path and os.path.exists(thumbnail_path):
        try:
            thumb_media = MediaFileUpload(thumbnail_path, mimetype="image/jpeg")
            youtube.thumbnails().set(videoId=video_id, media_body=thumb_media).execute()
            print(f"[유튜브] 썸네일 업로드 완료: {video_id}")
        except Exception as e:
            print(f"[경고] 썸네일 업로드 건너뜀: {e}")
    return video_id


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
        print(f"[경고] 텔레그램 전송 실패 ({resp.status_code}): {resp.text[:300]}")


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
        f"=== {TODAY_STR} {CHANNEL_NAME} 뉴스 대본 (배속 {AUDIO_SPEED}x) ===",
        f"롱폼 제목: {pkg['title']}",
        f"썸네일: [{pkg['thumbnail_top']}] {pkg['thumbnail_line1']} / {pkg['thumbnail_line2']}",
        "",
    ]
    for i, sc in enumerate(pkg["long_scenes"], start=1):
        lines.extend(
            [
                f"[장면 {i} - {sc['category']} / {sc['emotion']}] {sc['subtitle']}",
                "스톡 키워드: " + ", ".join(sc["stock_keywords"]),
                sc["narration"],
                "",
            ]
        )
    sh = pkg["shorts"]
    lines.extend(["=== 쇼츠 대본 ===", f"쇼츠 제목: {sh['title']}", sh["narration"], ""])
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return out_path


# ============================================================
# 13. 메인 파이프라인
# ============================================================
def main():
    print(f"=== [{TODAY_STR}] 방송국 스타일 뉴스 봇 실행 (음성 {AUDIO_SPEED}x / 캐릭터 {CHAR_STYLE}) ===")
    resolve_korean_font_path()
    bgm_path = find_bgm_path()
    print(f"[BGM] {bgm_path if bgm_path else '없음 (음성만 출력)'}")
    print(f"[스톡 영상] {'Pixabay API 활성화' if PIXABAY_API_KEY else '미설정 (스튜디오 배경)'}")

    news_data = collect_all_news()
    pkg = generate_story_package(news_data)
    script_txt = save_script_txt(pkg, os.path.join(OUTPUT_DIR, f"script_{DATE_TAG}.txt"))
    total_scenes = len(pkg["long_scenes"])

    # 롱폼 장면별 생성
    long_mp4_parts = []
    for idx, sc in enumerate(pkg["long_scenes"], start=1):
        print(f"[롱폼 장면 {idx}/{total_scenes}] {sc['category']} ({sc['emotion']})")
        raw_mp3 = os.path.join(OUTPUT_DIR, f"long_{idx}_raw.mp3")
        fast_wav = os.path.join(OUTPUT_DIR, f"long_{idx}_fast.wav")
        synthesize_tts(sc["narration"], raw_mp3)
        speed_up_audio(raw_mp3, fast_wav, speed=AUDIO_SPEED)

        sub_chunks = split_subtitles(sc["narration"], max_chars=32)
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
            1920, 1080, closed_png, open_png, sub_chunks, prefix,
            mode="long", category=sc["category"], subtitle=sc["subtitle"],
        )

        scene_mp4 = f"{prefix}.mp4"
        render_scene_mp4(bg_source, bg_is_video, hud_paths, segments, audio_dur, fast_wav, scene_mp4, f"{prefix}_concat.txt")
        long_mp4_parts.append(scene_mp4)

    long_raw_mp4 = os.path.join(OUTPUT_DIR, f"long_raw_{DATE_TAG}.mp4")
    concat_mp4_files(long_mp4_parts, long_raw_mp4, os.path.join(OUTPUT_DIR, "long_scenes_list.txt"))
    long_final_mp4 = mix_bgm_into_video(long_raw_mp4, os.path.join(OUTPUT_DIR, f"long_final_{DATE_TAG}.mp4"), bgm_path)

    # 쇼츠 생성
    sh = pkg["shorts"]
    print(f"[쇼츠 생성] ({sh['emotion']})")
    sh_raw_mp3 = os.path.join(OUTPUT_DIR, "shorts_raw.mp3")
    sh_fast_wav = os.path.join(OUTPUT_DIR, "shorts_fast.wav")
    synthesize_tts(sh["narration"], sh_raw_mp3)
    speed_up_audio(sh_raw_mp3, sh_fast_wav, speed=AUDIO_SPEED)

    sh_subs = split_subtitles(sh["narration"], max_chars=20)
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
        1080, 1920, sh_closed_png, sh_open_png, sh_subs, sh_prefix,
        mode="shorts", category=lead_cat, hook_text=sh["hook_text"],
    )

    sh_raw_mp4 = os.path.join(OUTPUT_DIR, f"shorts_raw_{DATE_TAG}.mp4")
    render_scene_mp4(sh_bg_source, sh_bg_is_video, sh_huds, sh_segments, sh_dur, sh_fast_wav, sh_raw_mp4, f"{sh_prefix}_concat.txt")
    sh_final_mp4 = mix_bgm_into_video(sh_raw_mp4, os.path.join(OUTPUT_DIR, f"shorts_final_{DATE_TAG}.mp4"), bgm_path)

    thumb_path = make_thumbnail(
        pkg["thumbnail_top"], pkg["thumbnail_line1"], pkg["thumbnail_line2"],
        os.path.join(OUTPUT_DIR, f"thumbnail_{DATE_TAG}.jpg"),
    )

    youtube = build_youtube_client()
    long_title = sanitize_youtube_title(pkg["title"])
    long_id = upload_video_private(youtube, long_final_mp4, long_title, pkg["description"], pkg["tags"], thumbnail_path=thumb_path)

    shorts_title = sanitize_youtube_title(sh["title"], suffix="#Shorts")
    shorts_desc = f"{sh['description']}\n\n풀버전 보기: {_url(('youtu', 'be'), f'/{long_id}')}"
    shorts_id = upload_video_private(youtube, sh_final_mp4, shorts_title, shorts_desc, list(pkg["tags"]) + ["Shorts"])

    msg = (
        f"<b>[{html.escape(TODAY_STR)}] {CHANNEL_NAME} 뉴스 업로드 완료 (비공개 / {AUDIO_SPEED}배속)</b>\n\n"
        f"<b>롱폼:</b> {html.escape(long_title)}\n"
        f"검수: {_url(('studio', 'youtube', 'com'), f'/video/{long_id}/edit')}\n\n"
        f"<b>쇼츠:</b> {html.escape(shorts_title)}\n"
        f"검수: {_url(('studio', 'youtube', 'com'), f'/video/{shorts_id}/edit')}"
    )
    send_telegram_message(msg)
    send_telegram_document(script_txt, caption=f"{TODAY_STR} {CHANNEL_NAME} 대본 ({AUDIO_SPEED}배속)")
    print("=== 전체 파이프라인 완료 ===")


if __name__ == "__main__":
    main()
