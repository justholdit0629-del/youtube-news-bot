import html
import io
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
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps
from pydub import AudioSegment


# ============================================================
# 1. URL 안전 조립 헬퍼 (마크다운 자동 링크 변환 방지)
# ============================================================
def _url(host_parts: tuple[str, ...], path: str = "") -> str:
    scheme = "ht" + "tps" + "://"
    return scheme + ".".join(host_parts) + path


# ============================================================
# 2. 환경 변수, 페르소나 및 6대 코너 테마 설정
# ============================================================
KST = timezone(timedelta(hours=9))
TODAY_STR = datetime.now(KST).strftime("%Y년 %m월 %d일")
DATE_TAG = datetime.now(KST).strftime("%Y-%m-%d")

OUTPUT_DIR = "output"
ASSETS_DIR = "assets"
os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(ASSETS_DIR, exist_ok=True)

CHANNEL_NAME = "핵심만팩트체크"

PRIMARY_TEXT_MODEL = "gemini-3.8-flash"
IMAGE_MODEL_CANDIDATES = (
    "gemini-3.1-flash-image-preview",
    "gemini-3.1-flash-image",
    "gemini-2.5-flash-image",
)
ELEVENLABS_MODEL = "eleven_flash_v2_5"

AUDIO_SPEED = 1.3
FPS = 24
BGM_VOLUME = 0.09
TARGET_LUFS = -14.0

VALID_EMOTIONS = ("neutral", "happy", "angry", "sad", "surprised")
CATEGORIES = ["정치", "경제", "국제", "IT", "사회", "연예"]

# 크리에이터 페르소나 ('내 생각 한 줄' 자동화 기준 — 없는 경험 지어내기 금지)
CREATOR_PROFILE = """
- 기본 정보: 40대 직장인, 두 아이의 부모.
- 현실적인 일상: 항상 대출 이자와 생활비에 쫓겨 투잡까지 뛰고 있고, 가끔 나태해질 때도 있지만 가족을 위해 최대한 열심히 살아가려는 평범한 가장.
- 핵심 관심사: 아이들 교육비와 장바구니 생활비 방어, 부업과 투자로 조금이라도 여유 있는 삶 만들기, 언젠가 파이어족(FIRE)이 되는 것이 목표.
- 시청자와의 관계: 잘난 척하는 전문가가 아니라, 시청자에게 실질적인 도움을 주고 서로 의지할 수 있는 든든하고 따뜻한 형·오빠/선배 같은 존재.
- 말투: 친근하고 공손한 반말 (예: "~할까?", "~하더라", "너라면 어떻게 할 것 같아? 댓글로 알려 줘").
"""

# 6개 파트별 고유 코너 테마 (배경·강조색·캐릭터 좌우 위치 교차)
CORNER_THEMES = {
    "정치": {
        "corner": "양쪽 링",
        "bg_center": (244, 246, 252),
        "bg_edge": (222, 228, 242),
        "dark": False,
        "accent": (30, 64, 175),       # 딥 블루
        "accent2": (220, 38, 38),      # 레드
        "accent2_dark": (165, 24, 24),
        "char_side": "left",
    },
    "경제": {
        "corner": "내 지갑 계기판",
        "bg_center": (252, 249, 242),
        "bg_edge": (238, 229, 212),
        "dark": False,
        "accent": (15, 118, 110),      # 에메랄드
        "accent2": (234, 88, 12),      # 오렌지
        "accent2_dark": (180, 60, 10),
        "char_side": "right",
    },
    "국제": {
        "corner": "세계 지도",
        "bg_center": (240, 248, 255),
        "bg_edge": (212, 232, 250),
        "dark": False,
        "accent": (2, 132, 199),       # 스카이 블루
        "accent2": (234, 88, 12),      # 오렌지
        "accent2_dark": (180, 60, 10),
        "char_side": "left",
    },
    "IT": {
        "corner": "3초 실험실",
        "bg_center": (24, 30, 48),
        "bg_edge": (12, 16, 28),
        "dark": True,                  # 다크 모드 전환으로 시각적 환기
        "accent": (14, 165, 233),      # 시안 블루
        "accent2": (168, 85, 247),     # 퍼플
        "accent2_dark": (126, 34, 206),
        "char_side": "right",
    },
    "사회": {
        "corner": "오늘의 장면",
        "bg_center": (253, 246, 240),
        "bg_edge": (238, 222, 206),
        "dark": False,
        "accent": (180, 83, 9),        # 테라코타/앰버
        "accent2": (15, 118, 110),     # 에메랄드
        "accent2_dark": (12, 92, 86),
        "char_side": "left",
    },
    "연예": {
        "corner": "쉬어가기",
        "bg_center": (255, 248, 240),
        "bg_edge": (254, 226, 214),
        "dark": False,
        "accent": (219, 39, 119),      # 핑크
        "accent2": (245, 158, 11),     # 웜 골드
        "accent2_dark": (180, 110, 8),
        "char_side": "right",
    },
}

YOUTUBE_UPLOAD_SCOPE = [_url(("www", "googleapis", "com"), "/auth/youtube.upload")]
RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS

CACHED_ALL_MODELS = None
RESOLVED_FONT_PATH = None
FONT_SEARCH_DONE = False
THEME_BG_CACHE = {}


def get_theme(category: str) -> dict:
    return CORNER_THEMES.get(category, CORNER_THEMES["경제"])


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
# 3. 초굵은 한글 폰트 자동 다운로드 (GmarketSansBold 1순위)
# ============================================================
def _ensure_bold_korean_font() -> str | None:
    local_candidates = [
        os.path.join(ASSETS_DIR, "GmarketSansBold.ttf"),
        os.path.join(ASSETS_DIR, "Pretendard-ExtraBold.otf"),
        os.path.join(ASSETS_DIR, "NanumSquareEB.ttf"),
    ]
    for p in local_candidates:
        if os.path.exists(p) and os.path.getsize(p) > 50_000:
            return p

    download_targets = [
        (
            os.path.join(ASSETS_DIR, "GmarketSansBold.ttf"),
            _url(
                ("cdn", "jsdelivr", "net"),
                "/gh/webfontworld/gmarket/GmarketSansBold.ttf",
            ),
        ),
        (
            os.path.join(ASSETS_DIR, "Pretendard-ExtraBold.otf"),
            _url(
                ("cdn", "jsdelivr", "net"),
                "/gh/orioncactus/pretendard/packages/pretendard/dist/public/static/Pretendard-ExtraBold.otf",
            ),
        ),
    ]
    for out_path, font_url in download_targets:
        try:
            resp = requests.get(font_url, timeout=25)
            if resp.status_code == 200 and len(resp.content) > 50_000:
                with open(out_path, "wb") as f:
                    f.write(resp.content)
                print(f"[폰트] 초굵은 폰트 다운로드 완료: {out_path}")
                return out_path
        except Exception as e:
            print(f"[경고] 폰트 다운로드 실패 ({os.path.basename(out_path)}): {e}")
    return None


def resolve_korean_font_path() -> str | None:
    global RESOLVED_FONT_PATH, FONT_SEARCH_DONE
    if FONT_SEARCH_DONE:
        return RESOLVED_FONT_PATH

    FONT_SEARCH_DONE = True
    downloaded = _ensure_bold_korean_font()
    if downloaded:
        RESOLVED_FONT_PATH = downloaded
        print(f"[폰트] 사용 폰트: {downloaded}")
        return downloaded

    candidates = [
        "/usr/share/fonts/truetype/nanum/NanumSquareEB.ttf",
        "/usr/share/fonts/truetype/nanum/NanumSquareB.ttf",
        "/usr/share/fonts/truetype/nanum/NanumGothicExtraBold.ttf",
        "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
        "/usr/share/fonts/truetype/nanum/NanumBarunGothicBold.ttf",
        "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansKR-Bold.ttf",
        "/System/Library/Fonts/AppleSDGothicNeo.ttc",
        "C:/Windows/Fonts/malgunbd.ttf",
        "C:/Windows/Fonts/malgun.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            RESOLVED_FONT_PATH = path
            print(f"[폰트] 시스템 폰트 사용: {path}")
            return path

    print("[경고] 한글 폰트를 찾지 못했습니다.")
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


def split_subtitles(text: str, max_chars: int = 26) -> list[str]:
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
        clean = f"{TODAY_STR} 오늘의 핵심 뉴스"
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
# 5. Gemini 모델 목록 캐시, 텍스트 폴백 및 steps 일러스트 생성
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


def _autocrop_white_margin(im: Image.Image, tolerance: int = 14) -> Image.Image:
    """그림 내부 흰색은 보존하고 바깥쪽 흰 여백만 크롭"""
    rgb = im.convert("RGB")
    bg = Image.new("RGB", rgb.size, (255, 255, 255))
    diff = ImageChops.difference(rgb, bg)
    diff = ImageChops.add(diff, diff, 2.0, -tolerance)
    bbox = diff.getbbox()
    if bbox:
        pad = 8
        x0 = max(0, bbox[0] - pad)
        y0 = max(0, bbox[1] - pad)
        x1 = min(rgb.width, bbox[2] + pad)
        y1 = min(rgb.height, bbox[3] + pad)
        rgb = rgb.crop((x0, y0, x1, y1))
    return rgb.convert("RGBA")


def generate_step_illustration(item_text: str, category: str, out_path: str, retries: int = 2) -> str | None:
    """steps(1·2·3단계) 카드 내부 플랫 에디토리얼 일러스트 생성 (모델 자동 폴백)"""
    if os.path.exists(out_path):
        return out_path

    prompt = (
        f"Flat vector editorial infographic spot illustration representing: '{item_text}' (news category: {category}). "
        "Clean crisp dark ink outlines, vibrant modern editorial colors, simple iconic visual metaphor "
        "(such as microchips, glowing rare earth crystals, coins, charts, smartphones, electric cars, globes, or gavels). "
        "Centered isolated subject on a pure solid white background (#FFFFFF). "
        "STRICTLY NO TEXT, NO LETTERS, NO NUMBERS, NO WORDS, NO WATERMARK, NO BORDER."
    )

    for model_name in IMAGE_MODEL_CANDIDATES:
        for attempt in range(retries):
            try:
                res = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_modalities=["IMAGE"],
                    ),
                )
                candidates = getattr(res, "candidates", None) or []
                for cand in candidates:
                    parts = getattr(getattr(cand, "content", None), "parts", None) or []
                    for part in parts:
                        inline = getattr(part, "inline_data", None)
                        if inline and getattr(inline, "data", None):
                            raw_im = Image.open(io.BytesIO(inline.data))
                            clean_im = _autocrop_white_margin(raw_im)
                            clean_im.save(out_path, format="PNG")
                            print(f"[일러스트 생성 완료] ({model_name}) {item_text[:18]} -> {os.path.basename(out_path)}")
                            return out_path
            except Exception as e:
                print(f"[경고] 일러스트 생성 실패 ({model_name}, {attempt + 1}/{retries}, '{item_text[:14]}'): {e}")
                if "404" in str(e) or "NOT_FOUND" in str(e):
                    break
                if attempt < retries - 1:
                    time.sleep(2)

    return None


def enrich_steps_with_illustrations(cards: list[dict], category: str, prefix: str) -> list[dict]:
    enriched = []
    for c_idx, card in enumerate(cards):
        if card.get("type") == "steps":
            illusts = []
            for i_idx, item_txt in enumerate(card.get("items") or []):
                out_png = f"{prefix}_step_{c_idx}_{i_idx}.png"
                illust_path = generate_step_illustration(item_txt, category, out_png)
                illusts.append(illust_path)
            enriched.append({**card, "illusts": illusts})
        else:
            enriched.append(card)
    return enriched


# ============================================================
# 6. 대본 + '내 생각 한 줄' 자동화 + 코너별 카드 덱 생성
# ============================================================
def _fallback_cards(category: str, subtitle: str, narration: str) -> list[dict]:
    sents = split_subtitles(narration, max_chars=24)
    p1 = sents[0] if len(sents) > 0 else f"{category} 핵심 배경"
    p2 = sents[len(sents) // 2] if len(sents) > 1 else "내 지갑과 생활에 미치는 영향"
    p3 = sents[-1] if len(sents) > 2 else "앞으로 꼭 체크할 포인트"
    return [
        {
            "type": "twist",
            "top_text": f"오늘 {category} 뉴스, 핵심은?",
            "bottom_text": subtitle[:22],
        },
        {
            "type": "steps",
            "title": f"{category} 핵심 3단계",
            "items": [p1[:22], p2[:22], p3[:22]],
        },
        {
            "type": "compare",
            "title": "겉으로 들리는 말 vs 현실",
            "left_label": "뉴스 헤드라인",
            "left_text": subtitle[:20],
            "right_label": "내 지갑 체감",
            "right_text": p2[:20],
            "symbol": "≠",
        },
        {
            "type": "check",
            "title": "오늘 꼭 기억할 포인트",
            "items": [p1[:24], p2[:24], p3[:24]],
        },
    ]


def _normalize_cards(raw_cards, category: str, subtitle: str, narration: str) -> list[dict]:
    valid = []
    if isinstance(raw_cards, list):
        for c in raw_cards:
            if not isinstance(c, dict):
                continue
            ctype = str(c.get("type") or "").strip().lower()
            if ctype == "twist":
                top_t = str(c.get("top_text") or "").strip()[:28]
                bot_t = str(c.get("bottom_text") or "").strip()[:28]
                if top_t and bot_t:
                    valid.append({"type": "twist", "top_text": top_t, "bottom_text": bot_t})
            elif ctype == "steps":
                title = str(c.get("title") or f"{category} 핵심 3가지").strip()[:26]
                items = [str(x).strip()[:26] for x in (c.get("items") or []) if str(x).strip()][:3]
                if len(items) >= 2:
                    valid.append({"type": "steps", "title": title, "items": items})
            elif ctype == "compare":
                title = str(c.get("title") or "한눈에 비교").strip()[:26]
                ll = str(c.get("left_label") or "기존").strip()[:12]
                lt = str(c.get("left_text") or "").strip()[:26]
                rl = str(c.get("right_label") or "현실").strip()[:12]
                rt = str(c.get("right_text") or "").strip()[:26]
                sym = str(c.get("symbol") or "VS").strip()
                if sym not in ("VS", "≠"):
                    sym = "VS"
                if lt and rt:
                    valid.append(
                        {
                            "type": "compare",
                            "title": title,
                            "left_label": ll,
                            "left_text": lt,
                            "right_label": rl,
                            "right_text": rt,
                            "symbol": sym,
                        }
                    )
            elif ctype == "stat":
                eyebrow = str(c.get("eyebrow") or f"{category} 핵심 숫자").strip()[:22]
                big_t = str(c.get("big_text") or "").strip()[:12]
                cap = str(c.get("caption") or "").strip()[:30]
                if big_t:
                    valid.append({"type": "stat", "eyebrow": eyebrow, "big_text": big_t, "caption": cap})
            elif ctype == "check":
                title = str(c.get("title") or "핵심 요약 체크").strip()[:26]
                items = [str(x).strip()[:28] for x in (c.get("items") or []) if str(x).strip()][:3]
                if len(items) >= 2:
                    valid.append({"type": "check", "title": title, "items": items})

    return valid if len(valid) >= 3 else _fallback_cards(category, subtitle, narration)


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

    prompt = f"""당신은 오늘({TODAY_STR}) 뉴스를 친근하고 든든하게 풀어주는 유튜브 채널 '{CHANNEL_NAME}'의 진행자이자 작가입니다.

[진행자 실제 프로필 — 반드시 이 정체성으로 말하세요]
{CREATOR_PROFILE}

[오늘 수집된 뉴스]
{news_summary}

[작성 원칙 — 매우 중요]
1. 말투와 도입부:
  - "자, 여러분!" 같은 뻔한 아나운서·유튜버 오프닝을 절대 쓰지 마세요.
  - 모든 장면과 쇼츠의 **첫 문장은 반드시 시청자에게 건네는 질문이나 공감**으로 바로 시작하세요. (예: "한국은행도 짐 싸야 할까?", "월급은 그대로인데 또 뭐가 올랐을까?")
  - **공손하고 따뜻한 반말**을 유지하세요. (예: "~하더라", "~인 셈이야", "너라면 어느 쪽이야? 댓글로 알려 줘")
  - 무대 지시문, 괄호 지문, 마크다운 기호(*, #) 없이 순수 낭독 대사만 작성하세요.
2. '내 생각 한 줄' 자동화 규칙 (신뢰도 최우선):
  - 각 장면 중간에 진행자의 진솔한 한 줄을 자연스럽게 녹여 넣으세요.
  - 위 [진행자 실제 프로필]에 있는 요소(40대 직장인, 두 아이 교육비, 대출 이자, 투잡, 파이어족 목표 등)와 **진짜로 연결되는 뉴스**에서만 자연스럽게 언급하세요.
  - 프로필에 없는 거짓 경험(예: 안 해본 사업, 없는 사건)은 절대 지어내지 말고, 관련 없는 뉴스는 *"나는 이 부분이 제일 궁금하더라. 너는 어떻게 봐?"*처럼 담백한 질문으로 넘기세요.
  - 정치 뉴스는 절대 한쪽 편을 들지 말고, 양쪽 입장과 우리 생활에 미치는 영향만 객관적으로 짚어주세요.
3. 쉬운 해설 & 생활 체감:
  - 어려운 용어가 나오면 초등 고학년도 이해할 일상 비유로 바로 풀고, 장바구니 물가·대출 이자·교육비·부업 등 생활에 미치는 영향을 짚어주세요.
  - 노란딱지(광고 제한) 방지를 위해 욕설·인신공격·단정적 비방은 금지하고, 재치 있는 현실 풍자 수준으로 안전하게 쓰세요.
  - 확인되지 않은 구체적 수치는 지어내지 말고, 수집된 헤드라인 범위 내에서만 해설하세요.
4. 분량:
  - long_scenes 6개 합계: 공백 포함 약 4,600~5,200자 (장면당 약 780~860자, 8분 이상 롱폼 유지).
  - shorts narration: 공백 포함 약 260~330자 (가장 임팩트 있는 이슈 1개 선택, 첫 문장부터 강렬한 질문, "댓글 링크 클릭" 표현 절대 금지! 대신 "너라면 어떻게 할 것 같아? 댓글로 알려 줘" 또는 "자세한 이야기는 아래 관련 영상에서 확인해 봐"로 마무리).
5. 파트별 코너 특성에 맞춘 카드 구성:
  - 정치(양쪽 링): "compare"(좌우 대결)와 "steps"를 반드시 포함.
  - 경제(내 지갑 계기판): "stat"(핵심 숫자)와 "steps"를 반드시 포함.
  - 국제(세계 지도): "steps"(확산 경로)와 "compare"를 반드시 포함.
  - IT(3초 실험실): "twist"(쉬운 비유)와 "steps"를 반드시 포함.
  - 사회(오늘의 장면): "twist"(핵심 한 문장)와 "steps"를 반드시 포함.
  - 연예(쉬어가기): "twist"와 "check"를 포함해 가볍고 밝게 구성.
  - **shorts cards**: 2~3초마다 화면이 바뀌도록 **정확히 4장**으로 구성하세요 (twist, compare/stat, steps/check 조합).
  - 카드 문구는 화면에 크게 들어가므로 **18자 안팎의 짧고 강렬한 요약**으로 쓰세요.
6. 썸네일 문구:
  - thumbnail_top: 상단 보조 문구 (10자 이내)
  - thumbnail_line1: 흰색 1번째 초대형 줄 (공백 포함 7~10자)
  - thumbnail_line2: 노란색 2번째 초대형 줄 (공백 포함 7~10자)
7. emotion 값은 반드시 5개 중 하나만 사용: neutral, happy, angry, sad, surprised

[반드시 아래 JSON 스키마로만 응답]
{{
  "title": "클릭을 유도하는 롱폼 유튜브 제목 (55자 이내)",
  "description": "유튜브 설명글 (요약 + 해시태그 포함)",
  "tags": ["뉴스", "오늘의뉴스", "핵심만팩트체크", "경제뉴스", "이슈정리"],
  "thumbnail_top": "오늘 핵심 정리",
  "thumbnail_line1": "흰색 첫째 줄 7~10자",
  "thumbnail_line2": "노란 둘째 줄 7~10자",
  "long_scenes": [
    {{
      "category": "정치",
      "subtitle": "오프닝 화면에 뜰 굵은 질문/제목 (20자 이내)",
      "emotion": "neutral",
      "narration": "공손한 반말 + 첫 문장 질문 + 내 생각 한 줄이 담긴 낭독 대사",
      "cards": [
        {{"type": "twist", "top_text": "...", "bottom_text": "..."}},
        {{"type": "steps", "title": "...", "items": ["...", "...", "..."]}},
        {{"type": "compare", "title": "...", "left_label": "...", "left_text": "...", "right_label": "...", "right_text": "...", "symbol": "VS"}},
        {{"type": "stat", "eyebrow": "...", "big_text": "...", "caption": "..."}},
        {{"type": "check", "title": "...", "items": ["...", "...", "..."]}}
      ]
    }}
  ],
  "shorts": {{
    "category": "정치/경제/국제/IT/사회/연예 중 택1",
    "title": "쇼츠 제목 (45자 이내)",
    "description": "쇼츠 설명글",
    "hook_text": "쇼츠 오프닝 후킹 질문 (16자 이내)",
    "thumb_line1": "쇼츠 썸네일 첫째 줄 (8자 이내)",
    "thumb_line2": "쇼츠 썸네일 둘째 줄 (8자 이내)",
    "emotion": "surprised",
    "narration": "쇼츠 공손한 반말 낭독 대사 (댓글 링크 언급 금지)",
    "cards": [
      {{"type": "twist", "top_text": "...", "bottom_text": "..."}},
      {{"type": "compare", "title": "...", "left_label": "...", "left_text": "...", "right_label": "...", "right_text": "...", "symbol": "VS"}},
      {{"type": "stat", "eyebrow": "...", "big_text": "...", "caption": "..."}},
      {{"type": "check", "title": "...", "items": ["...", "...", "..."]}}
    ]
  }}
}}

long_scenes 배열은 정확히 6개(정치, 경제, 국제, IT, 사회, 연예 순서)여야 합니다."""

    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        temperature=0.85,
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
        cat = str(sc.get("category") or (CATEGORIES[idx] if idx < len(CATEGORIES) else "경제")).strip()
        if cat not in CATEGORIES:
            cat = CATEGORIES[idx] if idx < len(CATEGORIES) else "경제"
        emotion = str(sc.get("emotion") or "neutral").strip().lower()
        if emotion not in VALID_EMOTIONS:
            emotion = "neutral"
        narration = re.sub(r"[*_#`]+", "", str(sc.get("narration") or "")).strip()
        if not narration:
            continue
        subtitle = str(sc.get("subtitle") or f"{cat} 오늘의 핵심").strip()
        cards = _normalize_cards(sc.get("cards"), cat, subtitle, narration)

        normalized_scenes.append(
            {
                "category": cat,
                "subtitle": subtitle,
                "emotion": emotion,
                "narration": narration,
                "cards": cards,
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
        sh_narration = normalized_scenes[1]["narration"][:300] if len(normalized_scenes) > 1 else normalized_scenes[0]["narration"][:300]
    sh_hook = str(shorts.get("hook_text") or "오늘 터진 핵심 이슈!").strip()
    sh_cat = str(shorts.get("category") or "").strip()
    if sh_cat not in CATEGORIES:
        sh_cat = normalized_scenes[0]["category"]
    sh_cards = _normalize_cards(shorts.get("cards"), sh_cat, sh_hook, sh_narration)[:4]

    t_line1 = str(pkg.get("thumbnail_line1") or "").strip()
    t_line2 = str(pkg.get("thumbnail_line2") or "").strip()
    if not t_line1 or not t_line2:
        fallback_sub = normalized_scenes[0]["subtitle"].split()
        mid = max(1, len(fallback_sub) // 2)
        t_line1 = t_line1 or " ".join(fallback_sub[:mid]) or "오늘 터진 핵심 뉴스"
        t_line2 = t_line2 or " ".join(fallback_sub[mid:]) or "진짜 이유 총정리"

    sh_t1 = str(shorts.get("thumb_line1") or sh_hook[:8]).strip()[:12]
    sh_t2 = str(shorts.get("thumb_line2") or "핵심만 30초 정리").strip()[:12]

    return {
        "title": str(pkg.get("title") or f"{TODAY_STR} 오늘의 핵심 뉴스").strip(),
        "description": str(pkg.get("description") or f"{TODAY_STR} 주요 6대 분야 뉴스 정리").strip(),
        "tags": pkg.get("tags") or ["오늘의뉴스", "뉴스정리", CHANNEL_NAME],
        "thumbnail_top": str(pkg.get("thumbnail_top") or f"{TODAY_STR[:5]} 핵심 이슈").strip()[:16],
        "thumbnail_line1": t_line1[:16],
        "thumbnail_line2": t_line2[:16],
        "long_scenes": normalized_scenes,
        "shorts": {
            "category": sh_cat,
            "title": str(shorts.get("title") or f"{TODAY_STR} 핵심 뉴스 한눈에").strip(),
            "description": str(shorts.get("description") or "자세한 내용은 관련 영상에서 확인해 보세요.").strip(),
            "hook_text": sh_hook,
            "thumb_line1": sh_t1,
            "thumb_line2": sh_t2,
            "emotion": sh_emotion,
            "narration": sh_narration,
            "cards": sh_cards,
        },
    }


# ============================================================
# 7. ElevenLabs TTS 생성 + 1.3배속 변환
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
# 8. 파트별 6색 코너 렌더링 엔진 (stroke 뭉개짐 완전 제거)
# ============================================================
def _lerp_color(c1, c2, t: float):
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


def get_theme_canvas(width: int, height: int, category: str) -> Image.Image:
    key = (width, height, category)
    if key in THEME_BG_CACHE:
        return THEME_BG_CACHE[key].copy()

    th = get_theme(category)
    gw, gh = (64, 36) if width >= height else (36, 64)
    grad = Image.new("RGB", (gw, gh))
    px = grad.load()
    for y in range(gh):
        dy = (y / max(gh - 1, 1) - 0.5) * 1.45
        for x in range(gw):
            dx = (x / max(gw - 1, 1) - 0.5) * 1.35
            dist = min(1.0, math.sqrt(dx * dx + dy * dy))
            px[x, y] = _lerp_color(th["bg_center"], th["bg_edge"], dist ** 1.35)
    bg = grad.resize((width, height), resample=Image.BICUBIC).convert("RGBA")

    # 코너별 배경 패턴 차별화
    tex = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    td = ImageDraw.Draw(tex)
    if th["dark"]:
        # IT (3초 실험실): 은은한 테크 그리드 라인
        for gx in range(0, width, 80):
            td.line([(gx, 0), (gx, height)], fill=(56, 189, 248, 22), width=1)
        for gy in range(0, height, 80):
            td.line([(0, gy), (width, gy)], fill=(56, 189, 248, 22), width=1)
    elif category == "국제":
        # 국제 (세계 지도): 위도/경도 느낌의 연한 격자
        for gx in range(0, width, 120):
            td.line([(gx, 0), (gx, height)], fill=(2, 132, 199, 24), width=1)
        for gy in range(0, height, 120):
            td.line([(0, gy), (width, gy)], fill=(2, 132, 199, 24), width=1)
    else:
        # 도트 페이퍼 질감
        dot_c = (th["accent"][0], th["accent"][1], th["accent"][2], 24)
        for gx in range(28, width, 52):
            for gy in range(28, height, 52):
                td.ellipse((gx - 2, gy - 2, gx + 2, gy + 2), fill=dot_c)

    bg = Image.alpha_composite(bg, tex)
    THEME_BG_CACHE[key] = bg
    return bg.copy()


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


def _draw_centered_text(draw, box, text, font, fill):
    x0, y0, x1, y1 = box
    bb = draw.textbbox((0, 0), text, font=font)
    tw = bb[2] - bb[0]
    th = bb[3] - bb[1]
    tx = x0 + (x1 - x0 - tw) // 2 - bb[0]
    ty = y0 + (y1 - y0 - th) // 2 - bb[1]
    draw.text((tx, ty), text, font=font, fill=fill)


def _draw_wrapped_centered(draw, box, text, font, fill, line_gap=16, max_lines=3):
    x0, y0, x1, y1 = box
    max_w = max(40, x1 - x0)
    lines = wrap_text(draw, text, font, max_w)[:max_lines]
    if not lines:
        return
    sizes = []
    for ln in lines:
        bb = draw.textbbox((0, 0), ln, font=font)
        sizes.append((ln, bb[2] - bb[0], bb[3] - bb[1], bb))
    total_h = sum(s[2] for s in sizes) + max(len(sizes) - 1, 0) * line_gap
    cy = y0 + (y1 - y0 - total_h) // 2
    for ln, lw, lh, bb in sizes:
        tx = x0 + (x1 - x0 - lw) // 2 - bb[0]
        draw.text((tx, cy - bb[1]), ln, font=font, fill=fill)
        cy += lh + line_gap


def _draw_shadow_card(
    img: Image.Image,
    box: tuple[int, int, int, int],
    radius: int = 28,
    fill: tuple = (255, 255, 255, 255),
    outline: tuple | None = (214, 204, 186, 255),
    outline_width: int = 3,
    shadow_offset: tuple[int, int] = (0, 12),
    shadow_alpha: int = 32,
):
    x0, y0, x1, y1 = box
    pad = 24
    sw = (x1 - x0) + pad * 2
    sh = (y1 - y0) + pad * 2
    sh_layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sh_layer)
    sd.rounded_rectangle(
        [(pad, pad), (pad + (x1 - x0), pad + (y1 - y0))],
        radius=radius,
        fill=(18, 20, 28, shadow_alpha),
    )
    sh_layer = sh_layer.filter(ImageFilter.GaussianBlur(10))
    img.alpha_composite(sh_layer, (x0 - pad + shadow_offset[0], y0 - pad + shadow_offset[1]))

    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=outline_width if outline else 0)


def _draw_vector_check_badge(draw: ImageDraw.ImageDraw, cx: int, cy: int, r: int = 30, bg_rgb=(15, 118, 110)):
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(bg_rgb[0], bg_rgb[1], bg_rgb[2], 255))
    pts = [
        (cx - int(r * 0.44), cy + int(r * 0.02)),
        (cx - int(r * 0.12), cy + int(r * 0.34)),
        (cx + int(r * 0.46), cy - int(r * 0.32)),
    ]
    draw.line(pts, fill=(255, 255, 255, 255), width=max(5, r // 5), joint="curve")


def _draw_vector_symbol_badge(draw: ImageDraw.ImageDraw, cx: int, cy: int, r: int, symbol: str, accent2=(234, 88, 12)):
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(20, 24, 34, 255))
    if symbol == "≠":
        w_bar = int(r * 0.46)
        gap = int(r * 0.18)
        lw = max(6, r // 7)
        draw.line([(cx - w_bar, cy - gap), (cx + w_bar, cy - gap)], fill=(255, 255, 255, 255), width=lw)
        draw.line([(cx - w_bar, cy + gap), (cx + w_bar, cy + gap)], fill=(255, 255, 255, 255), width=lw)
        draw.line([(cx - int(r * 0.28), cy + int(r * 0.44)), (cx + int(r * 0.28), cy - int(r * 0.44))], fill=(accent2[0], accent2[1], accent2[2], 255), width=lw)
    else:
        vf = load_korean_font(int(r * 0.82))
        _draw_centered_text(draw, (cx - r, cy - r, cx + r, cy + r), "VS", vf, (255, 255, 255, 255))


def _draw_top_chrome(img: Image.Image, scene_idx: int, category: str, mode: str):
    w, _ = img.size
    th = get_theme(category)
    ac = th["accent"]
    draw = ImageDraw.Draw(img)
    wm_color = (180, 194, 218, 240) if th["dark"] else (78, 82, 94, 240)

    if mode == "long":
        pill_f = load_korean_font(30)
        badge_txt = f"{scene_idx} {category} · {th['corner']}"
        bb = draw.textbbox((0, 0), badge_txt, font=pill_f)
        pw = max(220, (bb[2] - bb[0]) + 56)
        draw.rounded_rectangle([(60, 42), (60 + pw, 102)], radius=30, fill=(ac[0], ac[1], ac[2], 255))
        _draw_centered_text(draw, (60, 42, 60 + pw, 102), badge_txt, pill_f, (255, 255, 255, 255))

        wm_f = load_korean_font(28)
        wbb = draw.textbbox((0, 0), CHANNEL_NAME, font=wm_f)
        wx = w - (wbb[2] - wbb[0]) - 60
        draw.text((wx, 56), CHANNEL_NAME, font=wm_f, fill=wm_color)
    else:
        pill_f = load_korean_font(34)
        badge_txt = f"{CHANNEL_NAME} · {category} ({th['corner']})"
        bb = draw.textbbox((0, 0), badge_txt, font=pill_f)
        pw = min(w - 90, (bb[2] - bb[0]) + 56)
        x0 = (w - pw) // 2
        draw.rounded_rectangle([(x0, 162), (x0 + pw, 230)], radius=34, fill=(ac[0], ac[1], ac[2], 255))
        _draw_centered_text(draw, (x0, 162, x0 + pw, 230), badge_txt, pill_f, (255, 255, 255, 255))


def _draw_pill_subtitle(img: Image.Image, text: str, mode: str, category: str = "경제"):
    clean = " ".join(str(text or "").split())
    if not clean:
        return
    w, h = img.size
    th = get_theme(category)
    draw = ImageDraw.Draw(img)

    if mode == "long":
        sf = load_korean_font(48)
        lines = wrap_text(draw, clean, sf, 1380)
        if len(lines) > 1:
            sf = load_korean_font(40)
            lines = wrap_text(draw, clean, sf, 1400)[:2]
        sizes = [(ln, draw.textbbox((0, 0), ln, font=sf)) for ln in lines]
        pad_x, pad_y = 42, 18
        box_w = max(bb[2] - bb[0] for _, bb in sizes) + pad_x * 2
        box_h = sum(bb[3] - bb[1] for _, bb in sizes) + max(len(sizes) - 1, 0) * 12 + pad_y * 2
        # 캐릭터 반대편 영역 중앙에 자막 배치
        base_x = 340 if th["char_side"] == "left" else 40
        x0 = base_x + (1540 - box_w) // 2
        y1 = h - 36
        y0 = y1 - box_h
        pill_bg = (10, 14, 24, 245) if not th["dark"] else (255, 255, 255, 245)
        txt_fg = (255, 255, 255, 255) if not th["dark"] else (18, 22, 34, 255)
        draw.rounded_rectangle([(x0, y0), (x0 + box_w, y1)], radius=26, fill=pill_bg)
        cy = y0 + pad_y
        for ln, bb in sizes:
            lw = bb[2] - bb[0]
            draw.text((x0 + (box_w - lw) // 2 - bb[0], cy - bb[1]), ln, font=sf, fill=txt_fg)
            cy += (bb[3] - bb[1]) + 12
    else:
        # 쇼츠: 좌측 하단 미니 캐릭터 옆 말풍선 자막 (우측 유튜브 버튼 & 하단 UI 완벽 회피)
        sf = load_korean_font(46)
        max_w = 520
        lines = wrap_text(draw, clean, sf, max_w)
        if len(lines) > 3:
            sf = load_korean_font(38)
            lines = wrap_text(draw, clean, sf, max_w)[:3]
        sizes = [(ln, draw.textbbox((0, 0), ln, font=sf)) for ln in lines]
        pad_x, pad_y = 30, 20
        box_w = min(600, max(bb[2] - bb[0] for _, bb in sizes) + pad_x * 2)
        box_h = sum(bb[3] - bb[1] for _, bb in sizes) + max(len(sizes) - 1, 0) * 12 + pad_y * 2
        x0 = 330
        y_center = 1280
        y0 = y_center - box_h // 2
        y1 = y0 + box_h
        pill_bg = (18, 20, 26, 245) if not th["dark"] else (255, 255, 255, 245)
        txt_fg = (255, 255, 255, 255) if not th["dark"] else (18, 22, 34, 255)
        # 말풍선 꼬리 (캐릭터 쪽을 향함)
        draw.polygon([(x0 + 4, y_center - 14), (x0 - 20, y_center), (x0 + 4, y_center + 14)], fill=pill_bg)
        draw.rounded_rectangle([(x0, y0), (x0 + box_w, y1)], radius=26, fill=pill_bg)
        cy = y0 + pad_y
        for ln, bb in sizes:
            lw = bb[2] - bb[0]
            draw.text((x0 + (box_w - lw) // 2 - bb[0], cy - bb[1]), ln, font=sf, fill=txt_fg)
            cy += (bb[3] - bb[1]) + 12


def _render_card_long(
    spec: dict,
    scene_idx: int,
    category: str,
    char_img_info: tuple[Image.Image, tuple[int, int]] | None = None,
) -> Image.Image:
    w, h = 1920, 1080
    th = get_theme(category)
    is_dark = th["dark"]
    ac = th["accent"]
    ac2 = th["accent2"]
    ac2_dark = th["accent2_dark"]

    ink_main = (244, 248, 255, 255) if is_dark else (18, 20, 26, 255)
    ink_sub = (164, 178, 204, 255) if is_dark else (78, 82, 94, 255)
    card_bg = (34, 42, 64, 255) if is_dark else (255, 255, 255, 255)
    card_border = (64, 78, 112, 255) if is_dark else (214, 204, 186, 255)
    pill_light = (50, 62, 92, 255) if is_dark else (238, 230, 214, 255)

    ctype = spec["type"]
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    if ctype == "opening":
        # 오프닝도 좌/우 교차 배치
        is_left = (th["char_side"] == "left")
        circle_box = (110, 220, 770, 880) if is_left else (1150, 220, 1810, 880)
        circle_fill = (36, 48, 76, 255) if is_dark else (ac[0], ac[1], ac[2], 32)
        draw.ellipse(circle_box, fill=circle_fill)
        if char_img_info is not None:
            ci, pos = char_img_info
            img.alpha_composite(ci, pos)
            draw = ImageDraw.Draw(img)

        tx_start = 840 if is_left else 120
        eyebrow_f = load_korean_font(36)
        draw.text((tx_start, 280), f"{th['corner']} · 오늘의 {category} 핵심", font=eyebrow_f, fill=(ac2[0], ac2[1], ac2[2], 255))

        title_f = load_korean_font(82)
        t_lines = wrap_text(draw, spec["title"], title_f, 940)
        if len(t_lines) > 3:
            title_f = load_korean_font(66)
            t_lines = wrap_text(draw, spec["title"], title_f, 940)[:3]
        ty = 356
        for ln in t_lines:
            draw.text((tx_start, ty), ln, font=title_f, fill=ink_main)
            bb = draw.textbbox((0, 0), ln, font=title_f)
            ty += (bb[3] - bb[1]) + 24

        draw.rounded_rectangle([(tx_start, ty + 18), (tx_start + 180, ty + 30)], radius=6, fill=(ac[0], ac[1], ac[2], 255))

    elif ctype == "twist":
        top_f = load_korean_font(72)
        bot_f = load_korean_font(90)
        _draw_wrapped_centered(draw, (120, 200, 1800, 460), spec["top_text"], top_f, ink_main, line_gap=20, max_lines=2)
        draw.rounded_rectangle([(880, 482), (1040, 494)], radius=6, fill=card_border)
        _draw_wrapped_centered(draw, (100, 514, 1820, 825), spec["bottom_text"], bot_f, (ac2[0], ac2[1], ac2[2], 255), line_gap=22, max_lines=2)

    elif ctype == "steps":
        title_f = load_korean_font(64)
        _draw_centered_text(draw, (120, 122, 1800, 220), spec["title"], title_f, ink_main)

        items = spec["items"]
        illusts = spec.get("illusts") or []
        reveal = spec.get("reveal", len(items))
        n_total = len(items)
        card_w = 536 if n_total == 3 else 750
        gap = 38
        total_w = card_w * n_total + gap * (n_total - 1)
        start_x = (w - total_w) // 2
        cy0, cy1 = 260, 860

        num_f = load_korean_font(42)
        body_f = load_korean_font(42)

        for i in range(n_total):
            cx0 = start_x + i * (card_w + gap)
            cx1 = cx0 + card_w
            if i + 1 > reveal:
                empty_bg = (30, 36, 56, 130) if is_dark else (246, 240, 228, 120)
                draw.rounded_rectangle([(cx0, cy0), (cx1, cy1)], radius=28, fill=empty_bg, outline=card_border, width=2)
                continue

            is_active = (i + 1 == reveal)
            accent_c = ac2 if is_active else ac
            border_c = (accent_c[0], accent_c[1], accent_c[2], 255) if is_active else card_border
            _draw_shadow_card(img, (cx0, cy0, cx1, cy1), radius=28, fill=card_bg, outline=border_c, outline_width=5 if is_active else 3)
            draw = ImageDraw.Draw(img)

            bcx = (cx0 + cx1) // 2
            bcy = cy0 + 58
            draw.ellipse((bcx - 36, bcy - 36, bcx + 36, bcy + 36), fill=(accent_c[0], accent_c[1], accent_c[2], 255))
            _draw_centered_text(draw, (bcx - 36, bcy - 36, bcx + 36, bcy + 36), str(i + 1), num_f, (255, 255, 255, 255))

            illust_path = illusts[i] if i < len(illusts) else None
            has_illust = bool(illust_path and os.path.exists(illust_path))
            if has_illust:
                try:
                    if is_dark:
                        # 다크 모드 실험실 카드 안에 깔끔한 흰색 스크린 패널 추가
                        draw.rounded_rectangle([(cx0 + 36, cy0 + 106), (cx1 - 36, cy0 + 388)], radius=20, fill=(255, 255, 255, 255))
                    im_il = Image.open(illust_path).convert("RGBA")
                    im_il.thumbnail((card_w - 96, 264), RESAMPLE)
                    iw, ih = im_il.size
                    ix = bcx - iw // 2
                    iy = cy0 + 114 + (264 - ih) // 2
                    img.alpha_composite(im_il, (ix, iy))
                    draw = ImageDraw.Draw(img)
                except Exception as e:
                    print(f"[경고] 일러스트 합성 건너뜀: {e}")
                    has_illust = False

            txt_color = (ac2[0], ac2[1], ac2[2], 255) if is_active else ink_main
            if has_illust:
                _draw_wrapped_centered(draw, (cx0 + 30, cy0 + 402, cx1 - 30, cy1 - 24), items[i], body_f, txt_color, line_gap=14, max_lines=3)
            else:
                _draw_wrapped_centered(draw, (cx0 + 30, cy0 + 140, cx1 - 30, cy1 - 36), items[i], load_korean_font(48), txt_color, line_gap=18, max_lines=4)

    elif ctype == "compare":
        title_f = load_korean_font(62)
        _draw_centered_text(draw, (120, 128, 1800, 224), spec["title"], title_f, ink_main)

        left_box = (120, 276, 888, 836)
        right_box = (1032, 276, 1800, 836)

        _draw_shadow_card(img, left_box, radius=30, fill=card_bg, outline=card_border, outline_width=3)
        _draw_shadow_card(img, right_box, radius=30, fill=(ac2[0], ac2[1], ac2[2], 255), outline=None)
        draw = ImageDraw.Draw(img)

        lbl_f = load_korean_font(36)
        txt_f = load_korean_font(56)

        draw.rounded_rectangle([(340, 328), (668, 396)], radius=34, fill=pill_light)
        _draw_centered_text(draw, (340, 328, 668, 396), spec["left_label"], lbl_f, ink_main)
        _draw_wrapped_centered(draw, (170, 428, 838, 780), spec["left_text"], txt_f, ink_main, line_gap=20, max_lines=3)

        draw.rounded_rectangle([(1252, 328), (1580, 396)], radius=34, fill=(ac2_dark[0], ac2_dark[1], ac2_dark[2], 255))
        _draw_centered_text(draw, (1252, 328, 1580, 396), spec["right_label"], lbl_f, (255, 255, 255, 255))
        _draw_wrapped_centered(draw, (1082, 428, 1750, 780), spec["right_text"], txt_f, (255, 255, 255, 255), line_gap=20, max_lines=3)

        _draw_vector_symbol_badge(draw, 960, 556, 58, spec.get("symbol", "VS"), accent2=ac2)

    elif ctype == "stat":
        card_box = (200, 192, 1720, 842)
        _draw_shadow_card(img, card_box, radius=36, fill=card_bg, outline=card_border, outline_width=4)
        draw = ImageDraw.Draw(img)

        eye_f = load_korean_font(44)
        _draw_centered_text(draw, (260, 244, 1660, 318), spec["eyebrow"], eye_f, ink_sub)

        big_text = spec["big_text"]
        big_f = load_korean_font(172)
        for fsize in (180, 156, 136, 116, 96, 80):
            cand = load_korean_font(fsize)
            if draw.textbbox((0, 0), big_text, font=cand)[2] <= 1360:
                big_f = cand
                break
        _draw_centered_text(draw, (240, 336, 1680, 622), big_text, big_f, (ac[0], ac[1], ac[2], 255))

        draw.rounded_rectangle([(870, 646), (1050, 656)], radius=5, fill=(ac2[0], ac2[1], ac2[2], 255))
        cap_f = load_korean_font(52)
        _draw_wrapped_centered(draw, (260, 676, 1660, 814), spec["caption"], cap_f, ink_main, line_gap=16, max_lines=2)

    elif ctype == "check":
        title_f = load_korean_font(62)
        _draw_centered_text(draw, (120, 128, 1800, 224), spec["title"], title_f, ink_main)

        items = spec["items"]
        row_h = 158
        gap = 28
        start_y = 268
        item_f = load_korean_font(48)

        for i, it in enumerate(items[:3]):
            ry0 = start_y + i * (row_h + gap)
            ry1 = ry0 + row_h
            _draw_shadow_card(img, (190, ry0, 1730, ry1), radius=26, fill=card_bg, outline=card_border, outline_width=3)
            draw = ImageDraw.Draw(img)
            _draw_vector_check_badge(draw, 274, (ry0 + ry1) // 2, r=32, bg_rgb=ac)
            it_lines = wrap_text(draw, it, item_f, 1340)[:2]
            ty = ry0 + (row_h - sum(draw.textbbox((0, 0), ln, font=item_f)[3] - draw.textbbox((0, 0), ln, font=item_f)[1] for ln in it_lines) - (len(it_lines) - 1) * 10) // 2
            for ln in it_lines:
                bb = draw.textbbox((0, 0), ln, font=item_f)
                draw.text((344, ty - bb[1]), ln, font=item_f, fill=ink_main)
                ty += (bb[3] - bb[1]) + 10

    canvas = get_theme_canvas(w, h, category)
    if ctype == "opening":
        canvas.alpha_composite(img)
    else:
        content = img.crop((100, 110, 1820, 880)).resize((1540, 689), RESAMPLE)
        content_x = 340 if th["char_side"] == "left" else 40
        canvas.alpha_composite(content, (content_x, 168))
        if char_img_info is not None:
            ci, pos = char_img_info
            canvas.alpha_composite(ci, pos)
    _draw_top_chrome(canvas, scene_idx, category, mode="long")
    return canvas


def _render_card_shorts(
    spec: dict,
    category: str,
    char_img_info: tuple[Image.Image, tuple[int, int]] | None = None,
) -> Image.Image:
    w, h = 1080, 1920
    th = get_theme(category)
    is_dark = th["dark"]
    ac = th["accent"]
    ac2 = th["accent2"]
    ac2_dark = th["accent2_dark"]

    ink_main = (244, 248, 255, 255) if is_dark else (18, 20, 26, 255)
    ink_sub = (164, 178, 204, 255) if is_dark else (78, 82, 94, 255)
    card_bg = (34, 42, 64, 255) if is_dark else (255, 255, 255, 255)
    card_border = (64, 78, 112, 255) if is_dark else (214, 204, 186, 255)
    pill_light = (50, 62, 92, 255) if is_dark else (238, 230, 214, 255)

    img = get_theme_canvas(w, h, category)
    _draw_top_chrome(img, 1, category, mode="shorts")
    draw = ImageDraw.Draw(img)
    ctype = spec["type"]

    if ctype == "opening":
        title_f = load_korean_font(78)
        _draw_wrapped_centered(draw, (64, 260, w - 64, 540), spec["title"], title_f, ink_main, line_gap=20, max_lines=3)
        circle_fill = (36, 48, 76, 255) if is_dark else (ac[0], ac[1], ac[2], 32)
        draw.ellipse((260, 560, w - 260, 1080), fill=circle_fill)
        if char_img_info is not None:
            ci, pos = char_img_info
            img.alpha_composite(ci, pos)
        return img

    # 본론 카드 구간 (y=250..1040) + 하단 좌측 미니 캐릭터 상시 등장!
    if ctype == "twist":
        top_f = load_korean_font(62)
        bot_f = load_korean_font(78)
        _draw_wrapped_centered(draw, (70, 280, w - 70, 580), spec["top_text"], top_f, ink_main, line_gap=18, max_lines=3)
        draw.rounded_rectangle([(450, 610), (630, 622)], radius=6, fill=card_border)
        _draw_wrapped_centered(draw, (70, 650, w - 70, 1020), spec["bottom_text"], bot_f, (ac2[0], ac2[1], ac2[2], 255), line_gap=20, max_lines=3)

    elif ctype == "compare":
        title_f = load_korean_font(56)
        _draw_centered_text(draw, (70, 252, w - 70, 336), spec["title"], title_f, ink_main)
        top_box = (72, 356, w - 72, 676)
        bot_box = (72, 720, w - 72, 1040)
        _draw_shadow_card(img, top_box, radius=28, fill=card_bg, outline=card_border, outline_width=3)
        _draw_shadow_card(img, bot_box, radius=28, fill=(ac2[0], ac2[1], ac2[2], 255), outline=None)
        draw = ImageDraw.Draw(img)

        lbl_f = load_korean_font(34)
        txt_f = load_korean_font(52)
        draw.rounded_rectangle([(340, 378), (w - 340, 436)], radius=29, fill=pill_light)
        _draw_centered_text(draw, (340, 378, w - 340, 436), spec["left_label"], lbl_f, ink_main)
        _draw_wrapped_centered(draw, (110, 452, w - 110, 656), spec["left_text"], txt_f, ink_main, line_gap=16, max_lines=3)

        draw.rounded_rectangle([(340, 742), (w - 340, 800)], radius=29, fill=(ac2_dark[0], ac2_dark[1], ac2_dark[2], 255))
        _draw_centered_text(draw, (340, 742, w - 340, 800), spec["right_label"], lbl_f, (255, 255, 255, 255))
        _draw_wrapped_centered(draw, (110, 816, w - 110, 1020), spec["right_text"], txt_f, (255, 255, 255, 255), line_gap=16, max_lines=3)
        _draw_vector_symbol_badge(draw, w // 2, 698, 44, spec.get("symbol", "VS"), accent2=ac2)

    elif ctype == "stat":
        _draw_shadow_card(img, (72, 280, w - 72, 1030), radius=34, fill=card_bg, outline=card_border, outline_width=4)
        draw = ImageDraw.Draw(img)
        eye_f = load_korean_font(42)
        _draw_wrapped_centered(draw, (110, 326, w - 110, 440), spec["eyebrow"], eye_f, ink_sub, max_lines=2)
        big_f = load_korean_font(140)
        for fsize in (148, 126, 108, 88, 72):
            cand = load_korean_font(fsize)
            if draw.textbbox((0, 0), spec["big_text"], font=cand)[2] <= w - 220:
                big_f = cand
                break
        _draw_centered_text(draw, (100, 466, w - 100, 760), spec["big_text"], big_f, (ac[0], ac[1], ac[2], 255))
        cap_f = load_korean_font(48)
        _draw_wrapped_centered(draw, (110, 796, w - 110, 996), spec["caption"], cap_f, ink_main, max_lines=3)

    else:
        title_f = load_korean_font(56)
        _draw_centered_text(draw, (70, 254, w - 70, 342), spec.get("title", "핵심 정리"), title_f, ink_main)
        items = spec.get("items") or []
        reveal = spec.get("reveal", len(items))
        row_h = 204
        gap = 26
        start_y = 364
        item_f = load_korean_font(44)
        num_f = load_korean_font(38)

        for i, it in enumerate(items[:3]):
            ry0 = start_y + i * (row_h + gap)
            ry1 = ry0 + row_h
            if i + 1 > reveal:
                empty_bg = (30, 36, 56, 130) if is_dark else (246, 240, 228, 120)
                draw.rounded_rectangle([(72, ry0), (w - 72, ry1)], radius=24, fill=empty_bg, outline=card_border, width=2)
                continue
            _draw_shadow_card(img, (72, ry0, w - 72, ry1), radius=24, fill=card_bg, outline=card_border, outline_width=3)
            draw = ImageDraw.Draw(img)
            if ctype == "steps":
                bc = ac2 if i + 1 == reveal else ac
                draw.ellipse((116, (ry0 + ry1) // 2 - 32, 180, (ry0 + ry1) // 2 + 32), fill=(bc[0], bc[1], bc[2], 255))
                _draw_centered_text(draw, (116, (ry0 + ry1) // 2 - 32, 180, (ry0 + ry1) // 2 + 32), str(i + 1), num_f, (255, 255, 255, 255))
            else:
                _draw_vector_check_badge(draw, 148, (ry0 + ry1) // 2, r=30, bg_rgb=ac)
            _draw_wrapped_centered(draw, (212, ry0 + 20, w - 104, ry1 - 20), it, item_f, ink_main, line_gap=14, max_lines=3)

    # 쇼츠 본론 구간 하단 좌측 미니 캐릭터 합성 (끝까지 등장)
    if char_img_info is not None:
        ci, pos = char_img_info
        img.alpha_composite(ci, pos)

    return img


def expand_slide_deck(title: str, cards: list[dict]) -> list[dict]:
    deck = [{"type": "opening", "title": title}]
    for c in cards:
        if c["type"] == "steps":
            n_items = len(c["items"])
            for r in range(1, n_items + 1):
                deck.append({**c, "reveal": r})
        else:
            deck.append(c)
    return deck


def render_infographic_frames(
    mode: str,
    scene_idx: int,
    category: str,
    title: str,
    cards: list[dict],
    closed_png: str,
    open_png: str,
    sub_chunks: list[str],
    out_prefix: str,
) -> dict[tuple[int, bool], str]:
    th = get_theme(category)
    deck = expand_slide_deck(title, cards)
    n_sub = max(len(sub_chunks), 1)
    n_cards = max(len(deck) - 1, 1)

    char_map = {}
    for is_open, cpath in ((False, closed_png), (True, open_png)):
        ci = Image.open(cpath).convert("RGBA")
        bounce = -6 if is_open else 0
        if mode == "long":
            ci.thumbnail((680, 790), RESAMPLE)
            cw, ch = ci.size
            cx = (440 - cw // 2) if th["char_side"] == "left" else (1480 - cw // 2)
            pos = (cx, max(120, 960 - ch + bounce))
        else:
            ci.thumbnail((520, 520), RESAMPLE)
            cw, ch = ci.size
            pos = (540 - cw // 2, max(560, 1080 - ch + bounce))
        char_map[is_open] = (ci, pos)

    mini_map = {}
    for is_open, (ci, _) in char_map.items():
        mini = ci.copy()
        if mode == "long":
            mini.thumbnail((320, 430), RESAMPLE)
            mw, mh = mini.size
            mx = (180 - mw // 2) if th["char_side"] == "left" else (1740 - mw // 2)
            mini_map[is_open] = (mini, (mx, 1050 - mh - (4 if is_open else 0)))
        else:
            mini.thumbnail((270, 350), RESAMPLE)
            mw, mh = mini.size
            mini_map[is_open] = (mini, (170 - mw // 2, 1460 - mh - (4 if is_open else 0)))

    slide_bases = {}
    if mode == "long":
        slide_bases[(0, False)] = _render_card_long(deck[0], scene_idx, category, char_map[False])
        slide_bases[(0, True)] = _render_card_long(deck[0], scene_idx, category, char_map[True])
        for s_idx in range(1, len(deck)):
            for is_open in (False, True):
                slide_bases[(s_idx, is_open)] = _render_card_long(deck[s_idx], scene_idx, category, mini_map[is_open])
    else:
        slide_bases[(0, False)] = _render_card_shorts(deck[0], category, char_map[False])
        slide_bases[(0, True)] = _render_card_shorts(deck[0], category, char_map[True])
        for s_idx in range(1, len(deck)):
            for is_open in (False, True):
                slide_bases[(s_idx, is_open)] = _render_card_shorts(deck[s_idx], category, mini_map[is_open])

    opening_cut = max(2, int(round(n_sub * 0.16))) if n_sub >= 4 else 1
    remain_subs = max(1, n_sub - opening_cut)

    frame_paths = {}
    for sub_idx, sub_text in enumerate(sub_chunks):
        if sub_idx < opening_cut:
            slide_idx = 0
        else:
            rel = sub_idx - opening_cut
            card_offset = min(n_cards - 1, int(rel * n_cards / remain_subs))
            slide_idx = 1 + card_offset

        for is_open in (False, True):
            frame = slide_bases[(slide_idx, is_open)].copy()
            _draw_pill_subtitle(frame, sub_text, mode=mode, category=category)
            out_path = f"{out_prefix}_f_{sub_idx}_{1 if is_open else 0}.jpg"
            frame.convert("RGB").save(out_path, format="JPEG", quality=92)
            frame_paths[(sub_idx, is_open)] = out_path

    return frame_paths


# ============================================================
# 9. 롱폼(16:9) & 쇼츠(9:16) 썸네일 생성기
# ============================================================
def _create_chalkboard_bg(width: int, height: int) -> Image.Image:
    for ext in ("png", "jpg", "jpeg"):
        custom = os.path.join(ASSETS_DIR, f"thumb_bg.{ext}")
        if os.path.exists(custom):
            try:
                return ImageOps.fit(Image.open(custom).convert("RGBA"), (width, height), method=RESAMPLE)
            except Exception:
                pass

    gw, gh = (64, 36) if width >= height else (36, 64)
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
    cd.line([(120, 310), (120, 110)], fill=c_line, width=4)
    cd.line([(120, 310), (430, 310)], fill=c_line, width=4)
    cd.line([(140, 285), (215, 245), (275, 260), (355, 175), (415, 130)], fill=(235, 248, 240, 82), width=5)
    chalk = chalk.filter(ImageFilter.GaussianBlur(0.8))
    return Image.alpha_composite(bg, chalk)


def _fit_single_line(draw: ImageDraw.ImageDraw, text: str, max_w: int, max_size: int = 122, min_size: int = 58):
    clean = " ".join(str(text or "").split())
    for fsize in range(max_size, min_size - 1, -4):
        sw = max(5, fsize // 14)  # 과도한 외곽선 뭉개짐 방지
        font = load_korean_font(fsize)
        bb = draw.textbbox((0, 0), clean, font=font, stroke_width=sw)
        tw = bb[2] - bb[0]
        th = bb[3] - bb[1]
        if tw <= max_w:
            return font, sw, tw, th, bb
    font = load_korean_font(min_size)
    sw = max(4, min_size // 14)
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
        ch_img.thumbnail((540, 660), RESAMPLE)
        cw, ch = ch_img.size
        cx = min(w - cw - 24, int(w * 0.58))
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
        a = 0 if y < grad_start else int(238 * (((y - grad_start) / max(h - grad_start - 1, 1)) ** 1.3))
        spx[0, y] = (6, 8, 12, a)
    img = Image.alpha_composite(img, scrim.resize((w, h), resample=Image.BILINEAR))

    draw = ImageDraw.Draw(img)
    left_x = 56
    f1, sw1, _, h1, bb1 = _fit_single_line(draw, line1_text, max_w=680, max_size=118, min_size=62)
    f2, sw2, _, h2, bb2 = _fit_single_line(draw, line2_text, max_w=680, max_size=126, min_size=62)

    gap = 20
    y2 = h - 56 - h2
    y1 = y2 - gap - h1

    if top_text and top_text.strip():
        tf = load_korean_font(42)
        tsw = 3
        t_clean = top_text.strip()
        tbb = draw.textbbox((0, 0), t_clean, font=tf, stroke_width=tsw)
        ty = max(38, y1 - (tbb[3] - tbb[1]) - 24)
        draw.text((left_x - tbb[0], ty - tbb[1]), t_clean, font=tf, fill=(235, 245, 240, 255), stroke_width=tsw, stroke_fill=(0, 0, 0, 255))

    x1_draw, y1_draw = left_x - bb1[0], y1 - bb1[1]
    draw.text((x1_draw + 6, y1_draw + 6), line1_text, font=f1, fill=(0, 0, 0, 200), stroke_width=sw1, stroke_fill=(0, 0, 0, 200))
    draw.text((x1_draw, y1_draw), line1_text, font=f1, fill=(255, 255, 255, 255), stroke_width=sw1, stroke_fill=(0, 0, 0, 255))

    x2_draw, y2_draw = left_x - bb2[0], y2 - bb2[1]
    draw.text((x2_draw + 6, y2_draw + 6), line2_text, font=f2, fill=(0, 0, 0, 200), stroke_width=sw2, stroke_fill=(0, 0, 0, 200))
    draw.text((x2_draw, y2_draw), line2_text, font=f2, fill=(255, 224, 27, 255), stroke_width=sw2, stroke_fill=(0, 0, 0, 255))

    draw.rectangle([(0, 0), (w - 1, h - 1)], outline=(border_rgb[0], border_rgb[1], border_rgb[2], 255), width=16)
    img.convert("RGB").save(out_path, format="JPEG", quality=95)
    return out_path


def make_shorts_thumbnail(category: str, line1_text: str, line2_text: str, out_path: str) -> str:
    """쇼츠용 세로형(1080x1920) 고시인성 썸네일"""
    w, h = 1080, 1920
    th = get_theme(category)
    img = _create_chalkboard_bg(w, h)

    try:
        _, open_png = resolve_character_pair("surprised")
        ch_img = Image.open(open_png).convert("RGBA")
        ch_img.thumbnail((820, 960), RESAMPLE)
        cw, ch = ch_img.size
        cx = (w - cw) // 2
        cy = h - ch - 80
        img.alpha_composite(ch_img, (cx, cy))
    except Exception as e:
        print(f"[경고] 쇼츠 썸네일 캐릭터 합성 건너뜀: {e}")

    scrim = Image.new("RGBA", (1, h), (0, 0, 0, 0))
    spx = scrim.load()
    for y in range(h):
        a = int(215 * max(0.0, 1.0 - (y / (h * 0.55))))
        spx[0, y] = (8, 12, 18, a)
    img = Image.alpha_composite(img, scrim.resize((w, h), resample=Image.BILINEAR))

    draw = ImageDraw.Draw(img)
    ac = th["accent"]
    badge_f = load_korean_font(44)
    btxt = f"{CHANNEL_NAME} · {category}"
    bbb = draw.textbbox((0, 0), btxt, font=badge_f)
    bw = (bbb[2] - bbb[0]) + 64
    draw.rounded_rectangle([((w - bw) // 2, 180), ((w + bw) // 2, 260)], radius=40, fill=(ac[0], ac[1], ac[2], 255))
    _draw_centered_text(draw, ((w - bw) // 2, 180, (w + bw) // 2, 260), btxt, badge_f, (255, 255, 255, 255))

    f1, sw1, tw1, h1, bb1 = _fit_single_line(draw, line1_text, max_w=920, max_size=132, min_size=68)
    f2, sw2, tw2, h2, bb2 = _fit_single_line(draw, line2_text, max_w=920, max_size=142, min_size=68)

    y1 = 340
    y2 = y1 + h1 + 30
    x1 = (w - tw1) // 2 - bb1[0]
    x2 = (w - tw2) // 2 - bb2[0]

    draw.text((x1 + 6, y1 + 6 - bb1[1]), line1_text, font=f1, fill=(0, 0, 0, 210), stroke_width=sw1, stroke_fill=(0, 0, 0, 210))
    draw.text((x1, y1 - bb1[1]), line1_text, font=f1, fill=(255, 255, 255, 255), stroke_width=sw1, stroke_fill=(0, 0, 0, 255))

    draw.text((x2 + 6, y2 + 6 - bb2[1]), line2_text, font=f2, fill=(0, 0, 0, 210), stroke_width=sw2, stroke_fill=(0, 0, 0, 210))
    draw.text((x2, y2 - bb2[1]), line2_text, font=f2, fill=(255, 224, 27, 255), stroke_width=sw2, stroke_fill=(0, 0, 0, 255))

    draw.rectangle([(0, 0), (w - 1, h - 1)], outline=(229, 25, 35, 255), width=18)
    img.convert("RGB").save(out_path, format="JPEG", quality=94)
    return out_path


# ============================================================
# 10. 립싱크 타이밍 계산 + FFmpeg 렌더링 + -14 LUFS 음량 정규화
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
    frame_paths: dict[tuple[int, bool], str],
    segments: list[tuple[int, bool, float]],
    audio_dur: float,
    audio_wav: str,
    out_mp4: str,
    concat_txt: str,
):
    merged = []
    for sub_idx, is_open, dur in segments:
        path = os.path.abspath(frame_paths[(sub_idx, is_open)])
        if merged and merged[-1][0] == path:
            merged[-1] = (path, merged[-1][1] + dur)
        else:
            merged.append((path, dur))

    lines = []
    for path, dur in merged:
        safe = path.replace("'", "'\\''")
        lines.append(f"file '{safe}'")
        lines.append(f"duration {dur:.3f}")
    last_safe = merged[-1][0].replace("'", "'\\''")
    lines.append(f"file '{last_safe}'")

    with open(concat_txt, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    safe_dur = max(audio_dur, 0.1)
    # 장면 전환 시 0.25초 부드러운 페이드인 효과 적용
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", concat_txt,
        "-i", audio_wav,
        "-map", "0:v", "-map", "1:a",
        "-vf", f"fps={FPS},fade=t=in:st=0:d=0.25,format=yuv420p",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
        "-r", str(FPS), "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
        "-t", f"{safe_dur:.3f}",
        "-movflags", "+faststart",
        out_mp4,
    ]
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


def mix_bgm_and_normalize_lufs(in_mp4: str, out_mp4: str, bgm_path: str | None) -> str:
    """BGM 믹싱 + 유튜브 표준 -14 LUFS 음량 정규화"""
    loudnorm = f"loudnorm=I={TARGET_LUFS}:TP=-1.5:LRA=11"
    if bgm_path:
        filter_complex = (
            f"[0:a]volume=1.0[voice];"
            f"[1:a]volume={BGM_VOLUME:.3f},afade=t=in:st=0:d=1.2[bgm];"
            f"[voice][bgm]amix=inputs=2:duration=first:dropout_transition=2:normalize=0,{loudnorm}[aout]"
        )
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", in_mp4,
            "-stream_loop", "-1", "-i", bgm_path,
            "-filter_complex", filter_complex,
            "-map", "0:v", "-map", "[aout]",
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
            "-shortest", "-movflags", "+faststart",
            out_mp4,
        ]
    else:
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", in_mp4,
            "-af", loudnorm,
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
            "-movflags", "+faststart",
            out_mp4,
        ]

    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode == 0 and os.path.exists(out_mp4):
        print(f"[음향 마스터링 완료 (-14 LUFS)] {os.path.basename(out_mp4)}")
        return out_mp4
    print(f"[경고] 음향 마스터링 실패, 원본 유지: {res.stderr[:200]}")
    return in_mp4


# ============================================================
# 11. 유튜브 비공개 업로드 및 텔레그램 알림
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
    thumb_wait_sec: int = 0,
) -> tuple[str, str]:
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

    thumb_status = "미지정"
    if thumbnail_path and os.path.exists(thumbnail_path):
        if thumb_wait_sec > 0:
            time.sleep(thumb_wait_sec)
        try:
            thumb_media = MediaFileUpload(thumbnail_path, mimetype="image/jpeg")
            youtube.thumbnails().set(videoId=video_id, media_body=thumb_media).execute()
            thumb_status = "성공"
            print(f"[유튜브] 썸네일 업로드 완료: {video_id}")
        except Exception as e:
            thumb_status = f"실패 ({e})"
            print(f"[경고] 썸네일 업로드 실패: {e}")
    return video_id, thumb_status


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
        f"=== {TODAY_STR} {CHANNEL_NAME} 6색 코너 대본 ({AUDIO_SPEED}배속 / -14 LUFS) ===",
        f"롱폼 제목: {pkg['title']}",
        f"썸네일: [{pkg['thumbnail_top']}] {pkg['thumbnail_line1']} / {pkg['thumbnail_line2']}",
        "",
    ]
    for i, sc in enumerate(pkg["long_scenes"], start=1):
        th = get_theme(sc["category"])
        card_types = ", ".join(c["type"] for c in sc["cards"])
        lines.extend(
            [
                f"[장면 {i} - {sc['category']} ({th['corner']}) / {sc['emotion']}] {sc['subtitle']}",
                f"카드 구성: opening -> {card_types}",
                sc["narration"],
                "",
            ]
        )
    sh = pkg["shorts"]
    lines.extend(["=== 쇼츠 대본 ===", f"쇼츠 분야: {sh['category']}", f"쇼츠 제목: {sh['title']}", sh["narration"], ""])
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return out_path


# ============================================================
# 12. 메인 파이프라인
# ============================================================
def main():
    print(f"=== [{TODAY_STR}] {CHANNEL_NAME} 6색 코너 봇 실행 ({AUDIO_SPEED}배속 / -14 LUFS) ===")
    resolve_korean_font_path()
    bgm_path = find_bgm_path()
    print(f"[BGM] {bgm_path if bgm_path else '없음 (음성만 -14 LUFS 정규화)'}")

    news_data = collect_all_news()
    pkg = generate_story_package(news_data)
    script_txt = save_script_txt(pkg, os.path.join(OUTPUT_DIR, f"script_{DATE_TAG}.txt"))
    total_scenes = len(pkg["long_scenes"])

    long_mp4_parts = []
    for idx, sc in enumerate(pkg["long_scenes"], start=1):
        th = get_theme(sc["category"])
        print(f"[롱폼 장면 {idx}/{total_scenes}] {sc['category']} ({th['corner']}, {sc['emotion']}) - 카드 {len(sc['cards'])}장")
        prefix = os.path.join(OUTPUT_DIR, f"long_{DATE_TAG}_{idx}")

        enriched_cards = enrich_steps_with_illustrations(sc["cards"], sc["category"], prefix)

        raw_mp3 = os.path.join(OUTPUT_DIR, f"long_{idx}_raw.mp3")
        fast_wav = os.path.join(OUTPUT_DIR, f"long_{idx}_fast.wav")
        synthesize_tts(sc["narration"], raw_mp3)
        speed_up_audio(raw_mp3, fast_wav, speed=AUDIO_SPEED)

        sub_chunks = split_subtitles(sc["narration"], max_chars=26)
        segments, audio_dur = compute_mouth_and_sub_segments(fast_wav, sub_chunks, chunk_ms=80)

        closed_png, open_png = resolve_character_pair(sc["emotion"])
        frame_paths = render_infographic_frames(
            mode="long",
            scene_idx=idx,
            category=sc["category"],
            title=sc["subtitle"],
            cards=enriched_cards,
            closed_png=closed_png,
            open_png=open_png,
            sub_chunks=sub_chunks,
            out_prefix=prefix,
        )

        scene_mp4 = f"{prefix}.mp4"
        render_scene_mp4(frame_paths, segments, audio_dur, fast_wav, scene_mp4, f"{prefix}_concat.txt")
        long_mp4_parts.append(scene_mp4)

    long_raw_mp4 = os.path.join(OUTPUT_DIR, f"long_raw_{DATE_TAG}.mp4")
    concat_mp4_files(long_mp4_parts, long_raw_mp4, os.path.join(OUTPUT_DIR, "long_scenes_list.txt"))
    long_final_mp4 = mix_bgm_and_normalize_lufs(long_raw_mp4, os.path.join(OUTPUT_DIR, f"long_final_{DATE_TAG}.mp4"), bgm_path)

    sh = pkg["shorts"]
    print(f"[쇼츠 생성] {sh['category']} ({sh['emotion']}) - 카드 {len(sh['cards'])}장")
    sh_raw_mp3 = os.path.join(OUTPUT_DIR, "shorts_raw.mp3")
    sh_fast_wav = os.path.join(OUTPUT_DIR, "shorts_fast.wav")
    synthesize_tts(sh["narration"], sh_raw_mp3)
    speed_up_audio(sh_raw_mp3, sh_fast_wav, speed=AUDIO_SPEED)

    sh_subs = split_subtitles(sh["narration"], max_chars=18)
    sh_segments, sh_dur = compute_mouth_and_sub_segments(sh_fast_wav, sh_subs, chunk_ms=80)

    sh_prefix = os.path.join(OUTPUT_DIR, f"shorts_{DATE_TAG}")
    sh_closed_png, sh_open_png = resolve_character_pair(sh["emotion"])
    sh_frames = render_infographic_frames(
        mode="shorts",
        scene_idx=1,
        category=sh["category"],
        title=sh["hook_text"],
        cards=sh["cards"],
        closed_png=sh_closed_png,
        open_png=sh_open_png,
        sub_chunks=sh_subs,
        out_prefix=sh_prefix,
    )

    sh_raw_mp4 = os.path.join(OUTPUT_DIR, f"shorts_raw_{DATE_TAG}.mp4")
    render_scene_mp4(sh_frames, sh_segments, sh_dur, sh_fast_wav, sh_raw_mp4, f"{sh_prefix}_concat.txt")
    sh_final_mp4 = mix_bgm_and_normalize_lufs(sh_raw_mp4, os.path.join(OUTPUT_DIR, f"shorts_final_{DATE_TAG}.mp4"), bgm_path)

    thumb_path = make_thumbnail(
        pkg["thumbnail_top"], pkg["thumbnail_line1"], pkg["thumbnail_line2"],
        os.path.join(OUTPUT_DIR, f"thumbnail_{DATE_TAG}.jpg"),
    )
    sh_thumb_path = make_shorts_thumbnail(
        sh["category"], sh["thumb_line1"], sh["thumb_line2"],
        os.path.join(OUTPUT_DIR, f"shorts_thumb_{DATE_TAG}.jpg"),
    )

    youtube = build_youtube_client()
    long_title = sanitize_youtube_title(pkg["title"])
    shorts_title = sanitize_youtube_title(sh["title"], suffix="#Shorts")

    long_id, long_thumb_status, long_err = None, "미시도", None
    shorts_id, sh_thumb_status, shorts_err = None, "미시도", None

    try:
        long_id, long_thumb_status = upload_video_private(
            youtube, long_final_mp4, long_title, pkg["description"], pkg["tags"], thumbnail_path=thumb_path
        )
    except Exception as e:
        long_err = str(e)
        print(f"[경고] 롱폼 유튜브 업로드 실패: {e}")

    try:
        shorts_desc = (
            f"{sh['description']}\n\n풀버전 보기: {_url(('youtu', 'be'), f'/{long_id}')}"
            if long_id
            else sh["description"]
        )
        shorts_id, sh_thumb_status = upload_video_private(
            youtube,
            sh_final_mp4,
            shorts_title,
            shorts_desc,
            list(pkg["tags"]) + ["Shorts"],
            thumbnail_path=sh_thumb_path,
            thumb_wait_sec=5,
        )
    except Exception as e:
        shorts_err = str(e)
        print(f"[경고] 쇼츠 유튜브 업로드 실패: {e}")

    msg_parts = [f"<b>[{html.escape(TODAY_STR)}] {CHANNEL_NAME} 실행 결과 ({AUDIO_SPEED}배속 / -14 LUFS)</b>", ""]
    if long_id:
        msg_parts.extend(
            [
                f"<b>롱폼:</b> {html.escape(long_title)}",
                f"썸네일: {html.escape(long_thumb_status)}",
                f"검수: {_url(('studio', 'youtube', 'com'), f'/video/{long_id}/edit')}",
                f"미리보기: {_url(('youtu', 'be'), f'/{long_id}')}",
                "",
            ]
        )
    else:
        msg_parts.extend(
            [
                f"<b>롱폼 업로드 실패:</b> {html.escape(long_title)}",
                f"사유: {html.escape((long_err or '')[:220])}",
                "",
            ]
        )

    if shorts_id:
        msg_parts.extend(
            [
                f"<b>쇼츠 ({html.escape(sh['category'])}):</b> {html.escape(shorts_title)}",
                f"썸네일: {html.escape(sh_thumb_status)}",
                f"검수: {_url(('studio', 'youtube', 'com'), f'/video/{shorts_id}/edit')}",
            ]
        )
    else:
        msg_parts.extend(
            [
                f"<b>쇼츠 업로드 실패:</b> {html.escape(shorts_title)}",
                f"사유: {html.escape((shorts_err or '')[:220])}",
            ]
        )

    send_telegram_message("\n".join(msg_parts))
    send_telegram_document(script_txt, caption=f"{TODAY_STR} {CHANNEL_NAME} 대본 ({AUDIO_SPEED}배속)")
    print("=== 전체 파이프라인 완료 ===")


if __name__ == "__main__":
    main()
