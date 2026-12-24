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
# 2. 환경 변수 및 기본 설정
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

VALID_EMOTIONS = ("neutral", "happy", "angry", "sad", "surprised")
CATEGORIES = ["정치", "경제", "국제", "IT", "사회", "연예"]

# 크림 인포그래픽 컬러 팔레트 (고대비 가시성 강화)
CREAM_CENTER = (252, 249, 242)      # #FCF9F2
CREAM_EDGE = (239, 231, 216)        # #EFE7D8
INK_DARK = (18, 20, 26)             # 진한 먹색
INK_MUTED = (78, 82, 94)            # 보조 텍스트
ACCENT_ORANGE = (234, 88, 12)       # #EA580C
ACCENT_ORANGE_DARK = (185, 60, 10)  # 대비표 우측 라벨용 진한 주황
ACCENT_GREEN = (15, 118, 110)       # #0F766E
CARD_WHITE = (255, 255, 255)
CARD_BORDER = (214, 204, 186)

YOUTUBE_UPLOAD_SCOPE = [_url(("www", "googleapis", "com"), "/auth/youtube.upload")]
RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS

CACHED_ALL_MODELS = None
RESOLVED_FONT_PATH = None
FONT_SEARCH_DONE = False
CREAM_BG_CACHE = {}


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
    """모바일 가독성이 뛰어난 GmarketSansBold를 1순위로 확보"""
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


def split_subtitles(text: str, max_chars: int = 28) -> list[str]:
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
    """그림 내부 흰색(자동차, 스마트폰 등)은 보존하고 바깥쪽 흰 여백만 깔끔하게 크롭"""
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
    """steps(1·2·3단계) 카드 내부에 들어갈 플랫 에디토리얼 일러스트 생성 (모델 자동 폴백)"""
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
    """steps 타입 카드의 각 항목(1·2·3)에 일러스트 경로를 미리 생성해 부착"""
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
# 6. 대본 + 인포그래픽 카드 덱 동시 생성 (초등 눈높이 + 풍자)
# ============================================================
def _fallback_cards(category: str, subtitle: str, narration: str) -> list[dict]:
    sents = split_subtitles(narration, max_chars=24)
    p1 = sents[0] if len(sents) > 0 else f"{category} 핵심 배경"
    p2 = sents[len(sents) // 2] if len(sents) > 1 else "내 지갑과 생활에 미치는 영향"
    p3 = sents[-1] if len(sents) > 2 else "앞으로 꼭 체크할 포인트"
    return [
        {
            "type": "twist",
            "top_text": f"오늘 {category} 뉴스, 진짜 핵심은?",
            "bottom_text": subtitle[:24],
        },
        {
            "type": "steps",
            "title": f"{category} 핵심 3단계 정리",
            "items": [p1[:26], p2[:26], p3[:26]],
        },
        {
            "type": "compare",
            "title": "뉴스 헤드라인 vs 실제 체감",
            "left_label": "겉으로 들리는 말",
            "left_text": subtitle[:22],
            "right_label": "내 지갑 현실",
            "right_text": p2[:22],
            "symbol": "≠",
        },
        {
            "type": "check",
            "title": "오늘 꼭 기억할 포인트",
            "items": [p1[:26], p2[:26], p3[:26]],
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
                top_t = str(c.get("top_text") or "").strip()[:30]
                bot_t = str(c.get("bottom_text") or "").strip()[:30]
                if top_t and bot_t:
                    valid.append({"type": "twist", "top_text": top_t, "bottom_text": bot_t})
            elif ctype == "steps":
                title = str(c.get("title") or f"{category} 핵심 3가지").strip()[:28]
                items = [str(x).strip()[:28] for x in (c.get("items") or []) if str(x).strip()][:3]
                if len(items) >= 2:
                    valid.append({"type": "steps", "title": title, "items": items})
            elif ctype == "compare":
                title = str(c.get("title") or "한눈에 비교").strip()[:28]
                ll = str(c.get("left_label") or "기존").strip()[:14]
                lt = str(c.get("left_text") or "").strip()[:28]
                rl = str(c.get("right_label") or "현실").strip()[:14]
                rt = str(c.get("right_text") or "").strip()[:28]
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
                eyebrow = str(c.get("eyebrow") or f"{category} 핵심 키워드").strip()[:24]
                big_t = str(c.get("big_text") or "").strip()[:14]
                cap = str(c.get("caption") or "").strip()[:32]
                if big_t:
                    valid.append({"type": "stat", "eyebrow": eyebrow, "big_text": big_t, "caption": cap})
            elif ctype == "check":
                title = str(c.get("title") or "핵심 요약 체크").strip()[:28]
                items = [str(x).strip()[:30] for x in (c.get("items") or []) if str(x).strip()][:3]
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

    prompt = f"""당신은 오늘({TODAY_STR}) 뉴스를 초등학생 고학년도 웃으면서 이해하게 풀어주는 유튜브 인포그래픽 뉴스쇼 '{CHANNEL_NAME}' 작가입니다.
아래 6대 분야 뉴스를 바탕으로 롱폼 대본(6개 장면)과 각 장면의 인포그래픽 카드 구성, 쇼츠 대본을 JSON으로 작성하세요.

[오늘 수집된 뉴스]
{news_summary}

[작성 원칙]
1. 에너지와 리듬(매우 중요):
  - 딱딱한 아나운서 톤을 피하고, 텐션 높은 토크쇼 만담꾼처럼 생동감 있게 쓰세요.
  - 문장을 짧고 경쾌하게 끊고, '자, 여러분!', '어이구, 잠깐만요!', '이게 말이 됩니까?!', '진짜 핵심은 바로 여기 있습니다!' 같은 추임새와 느낌표(!), 물음표(?!)를 자연스럽게 섞어 TTS 억양이 살아나게 만드세요.
  - 무대 지시문, 괄호 지문, 마크다운 기호(*, #) 없이 순수 낭독 대사만 작성하세요.
2. 초등 고학년 눈높이 & 내 지갑 체감 해설(매우 중요):
  - 어려운 경제·정치·IT 전문 용어(금리 인하, 유동성, 관세, 수율 등)가 나오면 절대 그대로 넘어가지 말고, 초등학교 5~6학년도 한 번에 알아듣게 일상 비유로 바로 풀어주세요.
  - 모든 뉴스마다 반드시 "그래서 나한테 뭐가 좋은데? 내 지갑이랑 무슨 상관인데?"(대출 이자, 장바구니 물가, 월급 등 생활 체감 영향)를 한두 문장씩 꼭 넣으세요.
3. FUN & 사이다 풍자(시청 지속 시간 핵심):
  - 각 장면마다 최소 1~2번은 시청자가 피식 웃거나 무릎을 탁 칠 만한 재치 있는 풍자·반어법·현실 비유를 섞으세요.
  - 단, 특정 개인·단체에 대한 욕설·인신공격·단정적 비방은 금지하고, 황당한 현상·모순·아이러니한 상황을 꼬집어 유튜브 수익 제한(노란딱지)에 안전하게 풍자하세요.
4. 정치 분야는 특정 진영에 치우치지 않고 양쪽 입장과 쟁점을 균형 있게 풀어내세요.
5. 확인되지 않은 구체적 수치나 사건을 지어내지 말고, 수집된 헤드라인에서 확인 가능한 내용 중심으로 해설하세요.
6. 분량:
  - long_scenes 6개 합계: 공백 포함 약 4,500~5,000자 (장면당 약 750~850자).
  - shorts narration: 공백 포함 약 280~350자 (가장 흥미로운 이슈 1개를 뽑아 사이다 풍자 1방 + 쉬운 해설로 풀버전 시청을 유도).
7. 인포그래픽 카드(cards) 구성 규칙(매우 중요):
  - 각 장면의 대사 흐름 순서대로 **정확히 4~5개의 시각 카드**를 배열로 만드세요.
  - 각 장면에는 반드시 **"steps" 카드가 최소 1개 포함**되어야 합니다.
  - 카드 문구는 화면에 크게 들어가므로 **짧고 강렬한 명사형·구어체 요약(18자 안팎)**으로 쓰세요.
  - 사용할 수 있는 카드 type 5가지:
    - "twist": {{"type": "twist", "top_text": "질문 또는 통념 (18자 이내)", "bottom_text": "오렌지색 핵심 반전/결론 (18자 이내)"}}
    - "steps": {{"type": "steps", "title": "카드 묶음 제목 (16자 이내)", "items": ["1번 핵심 (18자 이내)", "2번 핵심 (18자 이내)", "3번 핵심 (18자 이내)"]}}
    - "compare": {{"type": "compare", "title": "비교 제목 (18자 이내)", "left_label": "왼쪽 라벨 (8자 이내)", "left_text": "왼쪽 내용 (20자 이내)", "right_label": "오른쪽 라벨 (8자 이내)", "right_text": "오른쪽 내용 (20자 이내)", "symbol": "VS 또는 ≠"}}
    - "stat": {{"type": "stat", "eyebrow": "위쪽 보조 설명 (18자 이내)", "big_text": "초대형 숫자나 핵심어 (8자 이내)", "caption": "아래쪽 한 줄 해설 (24자 이내)"}}
    - "check": {{"type": "check", "title": "핵심 체크 제목 (18자 이내)", "items": ["체크 1 (22자 이내)", "체크 2 (22자 이내)", "체크 3 (22자 이내)"]}}
8. 썸네일 문구(2줄 핵심 카피):
  - thumbnail_top: 상단 작은 보조 문구 (10자 이내)
  - thumbnail_line1: 흰색 1번째 초대형 줄 (공백 포함 7~11자)
  - thumbnail_line2: 노란색 2번째 초대형 줄 (공백 포함 7~11자)
9. emotion 값은 반드시 다음 5개 중 하나만 사용하세요: neutral, happy, angry, sad, surprised

[반드시 아래 JSON 스키마로만 응답]
{{
  "title": "클릭을 유도하는 롱폼 유튜브 제목 (55자 이내)",
  "description": "유튜브 설명글 (요약 + 해시태그 포함)",
  "tags": ["뉴스", "오늘의뉴스", "핵심만팩트체크", "이슈정리"],
  "thumbnail_top": "오늘 핵심 정리",
  "thumbnail_line1": "흰색 첫째 줄 7~11자",
  "thumbnail_line2": "노란 둘째 줄 7~11자",
  "long_scenes": [
    {{
      "category": "정치",
      "subtitle": "오프닝 화면에 뜰 굵은 장면 제목 (22자 이내)",
      "emotion": "neutral",
      "narration": "해당 장면의 하이텐션 쉬운 해설 + 풍자 낭독 대사",
      "cards": [
        {{"type": "twist", "top_text": "...", "bottom_text": "..."}},
        {{"type": "steps", "title": "...", "items": ["...", "...", "..."]}},
        {{"type": "compare", "title": "...", "left_label": "...", "left_text": "...", "right_label": "...", "right_text": "...", "symbol": "≠"}},
        {{"type": "stat", "eyebrow": "...", "big_text": "...", "caption": "..."}},
        {{"type": "check", "title": "...", "items": ["...", "...", "..."]}}
      ]
    }}
  ],
  "shorts": {{
    "category": "쇼츠에서 다룬 이슈의 정확한 분야 (정치/경제/국제/IT/사회/연예 중 택1)",
    "title": "쇼츠 제목 (45자 이내)",
    "description": "쇼츠 설명글 (풀버전 안내 포함)",
    "hook_text": "쇼츠 오프닝 후킹 제목 (18자 이내)",
    "emotion": "surprised",
    "narration": "쇼츠 하이텐션 쉬운 해설 + 풍자 낭독 대사",
    "cards": [
      {{"type": "twist", "top_text": "...", "bottom_text": "..."}},
      {{"type": "compare", "title": "...", "left_label": "...", "left_text": "...", "right_label": "...", "right_text": "...", "symbol": "VS"}},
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
        cat = str(sc.get("category") or (CATEGORIES[idx] if idx < len(CATEGORIES) else "이슈")).strip()
        emotion = str(sc.get("emotion") or "neutral").strip().lower()
        if emotion not in VALID_EMOTIONS:
            emotion = "neutral"
        narration = re.sub(r"[*_#`]+", "", str(sc.get("narration") or "")).strip()
        if not narration:
            continue
        subtitle = str(sc.get("subtitle") or f"{cat} 주요 소식 핵심 정리").strip()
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
        sh_narration = normalized_scenes[0]["narration"][:320]
    sh_hook = str(shorts.get("hook_text") or "오늘 난리 난 핵심 이슈!").strip()
    sh_cat = str(shorts.get("category") or "").strip()
    if sh_cat not in CATEGORIES:
        sh_cat = normalized_scenes[0]["category"]
    sh_cards = _normalize_cards(shorts.get("cards"), sh_cat, sh_hook, sh_narration)[:3]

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
        "tags": pkg.get("tags") or ["오늘의뉴스", "뉴스정리", CHANNEL_NAME],
        "thumbnail_top": str(pkg.get("thumbnail_top") or f"{TODAY_STR[:5]} 핵심 이슈").strip()[:16],
        "thumbnail_line1": t_line1[:16],
        "thumbnail_line2": t_line2[:16],
        "long_scenes": normalized_scenes,
        "shorts": {
            "category": sh_cat,
            "title": str(shorts.get("title") or f"{TODAY_STR} 핵심 뉴스 한눈에").strip(),
            "description": str(shorts.get("description") or "전체 내용은 풀버전에서 확인하세요.").strip(),
            "hook_text": sh_hook,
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
# 8. 크림 인포그래픽 카드 렌더링 엔진 (초굵은 폰트 + 황금비율 일러스트)
# ============================================================
def _lerp_color(c1, c2, t: float):
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


def get_cream_canvas(width: int, height: int) -> Image.Image:
    key = (width, height)
    if key in CREAM_BG_CACHE:
        return CREAM_BG_CACHE[key].copy()

    gw, gh = (64, 36) if width >= height else (36, 64)
    grad = Image.new("RGB", (gw, gh))
    px = grad.load()
    for y in range(gh):
        dy = (y / max(gh - 1, 1) - 0.5) * 1.45
        for x in range(gw):
            dx = (x / max(gw - 1, 1) - 0.5) * 1.35
            dist = min(1.0, math.sqrt(dx * dx + dy * dy))
            px[x, y] = _lerp_color(CREAM_CENTER, CREAM_EDGE, dist ** 1.35)
    bg = grad.resize((width, height), resample=Image.BICUBIC).convert("RGBA")

    tex = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    td = ImageDraw.Draw(tex)
    step = 48
    for gx in range(24, width, step):
        for gy in range(24, height, step):
            td.ellipse((gx - 1, gy - 1, gx + 1, gy + 1), fill=(180, 168, 150, 26))
    bg = Image.alpha_composite(bg, tex)
    CREAM_BG_CACHE[key] = bg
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


def _draw_centered_text(draw, box, text, font, fill, stroke_width=0, stroke_fill=None):
    x0, y0, x1, y1 = box
    sf = stroke_fill if stroke_fill is not None else fill
    bb = draw.textbbox((0, 0), text, font=font, stroke_width=stroke_width)
    tw = bb[2] - bb[0]
    th = bb[3] - bb[1]
    tx = x0 + (x1 - x0 - tw) // 2 - bb[0]
    ty = y0 + (y1 - y0 - th) // 2 - bb[1]
    draw.text((tx, ty), text, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=sf)


def _draw_wrapped_centered(draw, box, text, font, fill, line_gap=16, max_lines=3, stroke_width=0):
    x0, y0, x1, y1 = box
    max_w = max(40, x1 - x0)
    lines = wrap_text(draw, text, font, max_w, stroke_width=stroke_width)[:max_lines]
    if not lines:
        return
    sizes = []
    for ln in lines:
        bb = draw.textbbox((0, 0), ln, font=font, stroke_width=stroke_width)
        sizes.append((ln, bb[2] - bb[0], bb[3] - bb[1], bb))
    total_h = sum(s[2] for s in sizes) + max(len(sizes) - 1, 0) * line_gap
    cy = y0 + (y1 - y0 - total_h) // 2
    for ln, lw, lh, bb in sizes:
        tx = x0 + (x1 - x0 - lw) // 2 - bb[0]
        draw.text((tx, cy - bb[1]), ln, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=fill)
        cy += lh + line_gap


def _draw_shadow_card(
    img: Image.Image,
    box: tuple[int, int, int, int],
    radius: int = 28,
    fill: tuple = (255, 255, 255, 255),
    outline: tuple | None = (214, 204, 186, 255),
    outline_width: int = 3,
    shadow_offset: tuple[int, int] = (0, 12),
    shadow_alpha: int = 30,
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
        fill=(38, 30, 20, shadow_alpha),
    )
    sh_layer = sh_layer.filter(ImageFilter.GaussianBlur(10))
    img.alpha_composite(sh_layer, (x0 - pad + shadow_offset[0], y0 - pad + shadow_offset[1]))

    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=outline_width if outline else 0)


def _draw_vector_check_badge(draw: ImageDraw.ImageDraw, cx: int, cy: int, r: int = 30, bg_rgb=ACCENT_GREEN):
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(bg_rgb[0], bg_rgb[1], bg_rgb[2], 255))
    pts = [
        (cx - int(r * 0.44), cy + int(r * 0.02)),
        (cx - int(r * 0.12), cy + int(r * 0.34)),
        (cx + int(r * 0.46), cy - int(r * 0.32)),
    ]
    draw.line(pts, fill=(255, 255, 255, 255), width=max(5, r // 5), joint="curve")


def _draw_vector_symbol_badge(draw: ImageDraw.ImageDraw, cx: int, cy: int, r: int, symbol: str):
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(INK_DARK[0], INK_DARK[1], INK_DARK[2], 255))
    if symbol == "≠":
        w_bar = int(r * 0.46)
        gap = int(r * 0.18)
        lw = max(6, r // 7)
        draw.line([(cx - w_bar, cy - gap), (cx + w_bar, cy - gap)], fill=(255, 255, 255, 255), width=lw)
        draw.line([(cx - w_bar, cy + gap), (cx + w_bar, cy + gap)], fill=(255, 255, 255, 255), width=lw)
        draw.line([(cx - int(r * 0.28), cy + int(r * 0.44)), (cx + int(r * 0.28), cy - int(r * 0.44))], fill=(ACCENT_ORANGE[0], ACCENT_ORANGE[1], ACCENT_ORANGE[2], 255), width=lw)
    else:
        vf = load_korean_font(int(r * 0.85))
        _draw_centered_text(draw, (cx - r, cy - r, cx + r, cy + r), "VS", vf, (255, 255, 255, 255), stroke_width=1)


def _draw_top_chrome(img: Image.Image, scene_idx: int, category: str, mode: str):
    w, _ = img.size
    draw = ImageDraw.Draw(img)
    if mode == "long":
        pill_f = load_korean_font(32)
        badge_txt = f"{scene_idx}  {category}"
        bb = draw.textbbox((0, 0), badge_txt, font=pill_f)
        pw = max(168, (bb[2] - bb[0]) + 54)
        draw.rounded_rectangle([(60, 44), (60 + pw, 104)], radius=30, fill=(ACCENT_GREEN[0], ACCENT_GREEN[1], ACCENT_GREEN[2], 255))
        _draw_centered_text(draw, (60, 44, 60 + pw, 104), badge_txt, pill_f, (255, 255, 255, 255), stroke_width=1)

        wm_f = load_korean_font(30)
        wbb = draw.textbbox((0, 0), CHANNEL_NAME, font=wm_f)
        wx = w - (wbb[2] - wbb[0]) - 60
        draw.text((wx, 56), CHANNEL_NAME, font=wm_f, fill=(INK_MUTED[0], INK_MUTED[1], INK_MUTED[2], 240))
    else:
        pill_f = load_korean_font(38)
        badge_txt = f"{CHANNEL_NAME} · {category}"
        bb = draw.textbbox((0, 0), badge_txt, font=pill_f)
        pw = min(w - 88, (bb[2] - bb[0]) + 60)
        x0 = (w - pw) // 2
        draw.rounded_rectangle([(x0, 170), (x0 + pw, 242)], radius=36, fill=(ACCENT_GREEN[0], ACCENT_GREEN[1], ACCENT_GREEN[2], 255))
        _draw_centered_text(draw, (x0, 170, x0 + pw, 242), badge_txt, pill_f, (255, 255, 255, 255), stroke_width=1)


def _draw_pill_subtitle(img: Image.Image, text: str, mode: str):
    clean = " ".join(str(text or "").split())
    if not clean:
        return
    w, h = img.size
    draw = ImageDraw.Draw(img)
    if mode == "long":
        sf = load_korean_font(52)
        lines = wrap_text(draw, clean, sf, 1400, stroke_width=1)
        if len(lines) > 1:
            sf = load_korean_font(44)
            lines = wrap_text(draw, clean, sf, 1420, stroke_width=1)[:2]
        sizes = [(ln, draw.textbbox((0, 0), ln, font=sf, stroke_width=1)) for ln in lines]
        pad_x, pad_y = 44, 20
        box_w = max(bb[2] - bb[0] for _, bb in sizes) + pad_x * 2
        box_h = sum(bb[3] - bb[1] for _, bb in sizes) + max(len(sizes) - 1, 0) * 12 + pad_y * 2
        x0 = 340 + (1540 - box_w) // 2  # 캐릭터 오른쪽 영역 중앙
        y1 = h - 38
        y0 = y1 - box_h
        draw.rounded_rectangle([(x0, y0), (x0 + box_w, y1)], radius=28, fill=(18, 20, 24, 245))
        cy = y0 + pad_y
        for ln, bb in sizes:
            lw = bb[2] - bb[0]
            draw.text((x0 + (box_w - lw) // 2 - bb[0], cy - bb[1]), ln, font=sf, fill=(255, 255, 255, 255), stroke_width=1, stroke_fill=(255, 255, 255, 255))
            cy += (bb[3] - bb[1]) + 12
    else:
        sf = load_korean_font(64)
        lines = wrap_text(draw, clean, sf, w - 240, stroke_width=1)
        if len(lines) > 2:
            sf = load_korean_font(54)
            lines = wrap_text(draw, clean, sf, w - 240, stroke_width=1)[:3]
        sizes = [(ln, draw.textbbox((0, 0), ln, font=sf, stroke_width=1)) for ln in lines]
        pad_x, pad_y = 38, 22
        box_w = max(bb[2] - bb[0] for _, bb in sizes) + pad_x * 2
        box_h = sum(bb[3] - bb[1] for _, bb in sizes) + max(len(sizes) - 1, 0) * 14 + pad_y * 2
        x0 = (w - box_w) // 2
        y1 = 1470  # 쇼츠 앱 하단 UI 위쪽
        y0 = y1 - box_h
        draw.rounded_rectangle([(x0, y0), (x0 + box_w, y1)], radius=28, fill=(18, 20, 24, 245))
        cy = y0 + pad_y
        for ln, bb in sizes:
            lw = bb[2] - bb[0]
            draw.text((x0 + (box_w - lw) // 2 - bb[0], cy - bb[1]), ln, font=sf, fill=(255, 255, 255, 255), stroke_width=1, stroke_fill=(255, 255, 255, 255))
            cy += (bb[3] - bb[1]) + 14


def _render_card_long(
    spec: dict,
    scene_idx: int,
    category: str,
    char_img_info: tuple[Image.Image, tuple[int, int]] | None = None,
) -> Image.Image:
    w, h = 1920, 1080
    ctype = spec["type"]
    # 내용은 투명 레이어에 그린 뒤 배경에 합성
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    if ctype == "opening":
        draw.ellipse((110, 220, 770, 880), fill=(244, 233, 212, 255))
        if char_img_info is not None:
            ci, pos = char_img_info
            img.alpha_composite(ci, pos)
            draw = ImageDraw.Draw(img)

        eyebrow_f = load_korean_font(38)
        draw.text((840, 286), f"오늘의 {category} 핵심 팩트체크", font=eyebrow_f, fill=(ACCENT_ORANGE[0], ACCENT_ORANGE[1], ACCENT_ORANGE[2], 255), stroke_width=1, stroke_fill=(ACCENT_ORANGE[0], ACCENT_ORANGE[1], ACCENT_ORANGE[2], 255))

        title_f = load_korean_font(86)
        t_lines = wrap_text(draw, spec["title"], title_f, 960, stroke_width=2)
        if len(t_lines) > 3:
            title_f = load_korean_font(70)
            t_lines = wrap_text(draw, spec["title"], title_f, 960, stroke_width=2)[:3]
        ty = 360
        for ln in t_lines:
            draw.text((840, ty), ln, font=title_f, fill=(INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), stroke_width=2, stroke_fill=(INK_DARK[0], INK_DARK[1], INK_DARK[2], 255))
            bb = draw.textbbox((0, 0), ln, font=title_f, stroke_width=2)
            ty += (bb[3] - bb[1]) + 24

        draw.rounded_rectangle([(840, ty + 18), (1000, ty + 30)], radius=6, fill=(ACCENT_GREEN[0], ACCENT_GREEN[1], ACCENT_GREEN[2], 255))

    elif ctype == "twist":
        top_f = load_korean_font(74)
        bot_f = load_korean_font(94)
        _draw_wrapped_centered(draw, (120, 210, 1800, 470), spec["top_text"], top_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), line_gap=20, max_lines=2, stroke_width=2)
        draw.rounded_rectangle([(880, 488), (1040, 500)], radius=6, fill=(CARD_BORDER[0], CARD_BORDER[1], CARD_BORDER[2], 255))
        _draw_wrapped_centered(draw, (100, 520, 1820, 825), spec["bottom_text"], bot_f, (ACCENT_ORANGE[0], ACCENT_ORANGE[1], ACCENT_ORANGE[2], 255), line_gap=22, max_lines=2, stroke_width=2)

    elif ctype == "steps":
        title_f = load_korean_font(66)
        _draw_centered_text(draw, (120, 122, 1800, 220), spec["title"], title_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), stroke_width=2)

        items = spec["items"]
        illusts = spec.get("illusts") or []
        reveal = spec.get("reveal", len(items))
        n_total = len(items)
        card_w = 536 if n_total == 3 else 750
        gap = 38
        total_w = card_w * n_total + gap * (n_total - 1)
        start_x = (w - total_w) // 2
        cy0, cy1 = 260, 860  # 카드 높이 600px (상단 배지 15% / 중앙 일러스트 48% / 하단 텍스트 35%)

        num_f = load_korean_font(44)
        body_f = load_korean_font(44)

        for i in range(n_total):
            cx0 = start_x + i * (card_w + gap)
            cx1 = cx0 + card_w
            if i + 1 > reveal:
                draw.rounded_rectangle([(cx0, cy0), (cx1, cy1)], radius=28, fill=(246, 240, 228, 120), outline=(224, 215, 200, 160), width=2)
                continue

            is_active = (i + 1 == reveal)
            accent_c = ACCENT_ORANGE if is_active else ACCENT_GREEN
            border_c = (accent_c[0], accent_c[1], accent_c[2], 255) if is_active else (CARD_BORDER[0], CARD_BORDER[1], CARD_BORDER[2], 255)
            _draw_shadow_card(img, (cx0, cy0, cx1, cy1), radius=28, fill=(255, 255, 255, 255), outline=border_c, outline_width=5 if is_active else 3)
            draw = ImageDraw.Draw(img)

            # 상단 번호 배지 (15% 영역)
            bcx = (cx0 + cx1) // 2
            bcy = cy0 + 58
            draw.ellipse((bcx - 36, bcy - 36, bcx + 36, bcy + 36), fill=(accent_c[0], accent_c[1], accent_c[2], 255))
            _draw_centered_text(draw, (bcx - 36, bcy - 36, bcx + 36, bcy + 36), str(i + 1), num_f, (255, 255, 255, 255), stroke_width=1)

            # 중앙 AI 일러스트 (48% 영역, 좌우 48px 여백)
            illust_path = illusts[i] if i < len(illusts) else None
            has_illust = bool(illust_path and os.path.exists(illust_path))
            if has_illust:
                try:
                    im_il = Image.open(illust_path).convert("RGBA")
                    im_il.thumbnail((card_w - 96, 276), RESAMPLE)
                    iw, ih = im_il.size
                    ix = bcx - iw // 2
                    iy = cy0 + 108 + (276 - ih) // 2
                    img.alpha_composite(im_il, (ix, iy))
                    draw = ImageDraw.Draw(img)
                except Exception as e:
                    print(f"[경고] 일러스트 합성 건너뜀: {e}")
                    has_illust = False

            # 하단 굵은 텍스트 (35% 영역, 일러스트와 18px 이상 간격 확보)
            txt_color = (ACCENT_ORANGE[0], ACCENT_ORANGE[1], ACCENT_ORANGE[2], 255) if is_active else (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255)
            if has_illust:
                _draw_wrapped_centered(draw, (cx0 + 30, cy0 + 402, cx1 - 30, cy1 - 24), items[i], body_f, txt_color, line_gap=14, max_lines=3, stroke_width=1)
            else:
                _draw_wrapped_centered(draw, (cx0 + 30, cy0 + 140, cx1 - 30, cy1 - 36), items[i], load_korean_font(50), txt_color, line_gap=18, max_lines=4, stroke_width=1)

    elif ctype == "compare":
        title_f = load_korean_font(64)
        _draw_centered_text(draw, (120, 128, 1800, 224), spec["title"], title_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), stroke_width=2)

        left_box = (120, 276, 888, 836)
        right_box = (1032, 276, 1800, 836)

        _draw_shadow_card(img, left_box, radius=30, fill=(255, 255, 255, 255), outline=(CARD_BORDER[0], CARD_BORDER[1], CARD_BORDER[2], 255), outline_width=3)
        _draw_shadow_card(img, right_box, radius=30, fill=(ACCENT_ORANGE[0], ACCENT_ORANGE[1], ACCENT_ORANGE[2], 255), outline=None)
        draw = ImageDraw.Draw(img)

        lbl_f = load_korean_font(38)
        txt_f = load_korean_font(58)

        draw.rounded_rectangle([(340, 328), (668, 396)], radius=34, fill=(238, 230, 214, 255))
        _draw_centered_text(draw, (340, 328, 668, 396), spec["left_label"], lbl_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), stroke_width=1)
        _draw_wrapped_centered(draw, (170, 428, 838, 780), spec["left_text"], txt_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), line_gap=20, max_lines=3, stroke_width=1)

        draw.rounded_rectangle([(1252, 328), (1580, 396)], radius=34, fill=(ACCENT_ORANGE_DARK[0], ACCENT_ORANGE_DARK[1], ACCENT_ORANGE_DARK[2], 255))
        _draw_centered_text(draw, (1252, 328, 1580, 396), spec["right_label"], lbl_f, (255, 255, 255, 255), stroke_width=1)
        _draw_wrapped_centered(draw, (1082, 428, 1750, 780), spec["right_text"], txt_f, (255, 255, 255, 255), line_gap=20, max_lines=3, stroke_width=1)

        _draw_vector_symbol_badge(draw, 960, 556, 58, spec.get("symbol", "VS"))

    elif ctype == "stat":
        card_box = (200, 192, 1720, 842)
        _draw_shadow_card(img, card_box, radius=36, fill=(255, 255, 255, 255), outline=(CARD_BORDER[0], CARD_BORDER[1], CARD_BORDER[2], 255), outline_width=4)
        draw = ImageDraw.Draw(img)

        eye_f = load_korean_font(46)
        _draw_centered_text(draw, (260, 244, 1660, 318), spec["eyebrow"], eye_f, (INK_MUTED[0], INK_MUTED[1], INK_MUTED[2], 255), stroke_width=1)

        big_text = spec["big_text"]
        big_f = load_korean_font(176)
        for fsize in (184, 160, 140, 120, 100, 82):
            cand = load_korean_font(fsize)
            if draw.textbbox((0, 0), big_text, font=cand, stroke_width=3)[2] <= 1360:
                big_f = cand
                break
        _draw_centered_text(draw, (240, 336, 1680, 622), big_text, big_f, (ACCENT_GREEN[0], ACCENT_GREEN[1], ACCENT_GREEN[2], 255), stroke_width=3)

        draw.rounded_rectangle([(870, 646), (1050, 656)], radius=5, fill=(ACCENT_ORANGE[0], ACCENT_ORANGE[1], ACCENT_ORANGE[2], 255))
        cap_f = load_korean_font(54)
        _draw_wrapped_centered(draw, (260, 676, 1660, 814), spec["caption"], cap_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), line_gap=16, max_lines=2, stroke_width=1)

    elif ctype == "check":
        title_f = load_korean_font(64)
        _draw_centered_text(draw, (120, 128, 1800, 224), spec["title"], title_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), stroke_width=2)

        items = spec["items"]
        row_h = 158
        gap = 28
        start_y = 268
        item_f = load_korean_font(50)

        for i, it in enumerate(items[:3]):
            ry0 = start_y + i * (row_h + gap)
            ry1 = ry0 + row_h
            _draw_shadow_card(img, (190, ry0, 1730, ry1), radius=26, fill=(255, 255, 255, 255), outline=(CARD_BORDER[0], CARD_BORDER[1], CARD_BORDER[2], 255), outline_width=3)
            draw = ImageDraw.Draw(img)
            _draw_vector_check_badge(draw, 274, (ry0 + ry1) // 2, r=32, bg_rgb=ACCENT_GREEN)
            it_lines = wrap_text(draw, it, item_f, 1340, stroke_width=1)[:2]
            ty = ry0 + (row_h - sum(draw.textbbox((0, 0), ln, font=item_f, stroke_width=1)[3] - draw.textbbox((0, 0), ln, font=item_f, stroke_width=1)[1] for ln in it_lines) - (len(it_lines) - 1) * 10) // 2
            for ln in it_lines:
                bb = draw.textbbox((0, 0), ln, font=item_f, stroke_width=1)
                draw.text((344, ty - bb[1]), ln, font=item_f, fill=(INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), stroke_width=1, stroke_fill=(INK_DARK[0], INK_DARK[1], INK_DARK[2], 255))
                ty += (bb[3] - bb[1]) + 10

    canvas = get_cream_canvas(w, h)
    if ctype == "opening":
        canvas.alpha_composite(img)
    else:
        # 카드 영역을 약 90%로 줄여 왼쪽에 캐릭터 자리를 확보
        content = img.crop((100, 110, 1820, 880)).resize((1540, 689), RESAMPLE)
        canvas.alpha_composite(content, (340, 170))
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
    img = get_cream_canvas(w, h)
    _draw_top_chrome(img, 1, category, mode="shorts")
    draw = ImageDraw.Draw(img)
    ctype = spec["type"]

    if ctype == "opening":
        title_f = load_korean_font(82)
        _draw_wrapped_centered(draw, (64, 270, w - 64, 560), spec["title"], title_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), line_gap=22, max_lines=3, stroke_width=2)
        draw.ellipse((260, 590, w - 260, 1150), fill=(244, 233, 212, 255))
        if char_img_info is not None:
            ci, pos = char_img_info
            img.alpha_composite(ci, pos)

    elif ctype == "twist":
        top_f = load_korean_font(68)
        bot_f = load_korean_font(88)
        _draw_wrapped_centered(draw, (70, 300, w - 70, 640), spec["top_text"], top_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), line_gap=22, max_lines=3, stroke_width=2)
        draw.rounded_rectangle([(450, 680), (630, 694)], radius=7, fill=(CARD_BORDER[0], CARD_BORDER[1], CARD_BORDER[2], 255))
        _draw_wrapped_centered(draw, (70, 730, w - 70, 1140), spec["bottom_text"], bot_f, (ACCENT_ORANGE[0], ACCENT_ORANGE[1], ACCENT_ORANGE[2], 255), line_gap=24, max_lines=3, stroke_width=2)

    elif ctype == "compare":
        title_f = load_korean_font(62)
        _draw_centered_text(draw, (70, 262, w - 70, 352), spec["title"], title_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), stroke_width=2)
        top_box = (72, 375, w - 72, 735)
        bot_box = (72, 785, w - 72, 1145)
        _draw_shadow_card(img, top_box, radius=30, fill=(255, 255, 255, 255), outline=(CARD_BORDER[0], CARD_BORDER[1], CARD_BORDER[2], 255), outline_width=3)
        _draw_shadow_card(img, bot_box, radius=30, fill=(ACCENT_ORANGE[0], ACCENT_ORANGE[1], ACCENT_ORANGE[2], 255), outline=None)
        draw = ImageDraw.Draw(img)

        lbl_f = load_korean_font(38)
        txt_f = load_korean_font(58)
        draw.rounded_rectangle([(340, 400), (w - 340, 464)], radius=32, fill=(238, 230, 214, 255))
        _draw_centered_text(draw, (340, 400, w - 340, 464), spec["left_label"], lbl_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), stroke_width=1)
        _draw_wrapped_centered(draw, (110, 484, w - 110, 715), spec["left_text"], txt_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), line_gap=18, max_lines=3, stroke_width=1)

        draw.rounded_rectangle([(340, 810), (w - 340, 874)], radius=32, fill=(ACCENT_ORANGE_DARK[0], ACCENT_ORANGE_DARK[1], ACCENT_ORANGE_DARK[2], 255))
        _draw_centered_text(draw, (340, 810, w - 340, 874), spec["right_label"], lbl_f, (255, 255, 255, 255), stroke_width=1)
        _draw_wrapped_centered(draw, (110, 894, w - 110, 1125), spec["right_text"], txt_f, (255, 255, 255, 255), line_gap=18, max_lines=3, stroke_width=1)
        _draw_vector_symbol_badge(draw, w // 2, 760, 48, spec.get("symbol", "VS"))

    elif ctype == "stat":
        _draw_shadow_card(img, (72, 290, w - 72, 1140), radius=36, fill=(255, 255, 255, 255), outline=(CARD_BORDER[0], CARD_BORDER[1], CARD_BORDER[2], 255), outline_width=4)
        draw = ImageDraw.Draw(img)
        eye_f = load_korean_font(46)
        _draw_wrapped_centered(draw, (110, 340, w - 110, 470), spec["eyebrow"], eye_f, (INK_MUTED[0], INK_MUTED[1], INK_MUTED[2], 255), max_lines=2, stroke_width=1)
        big_f = load_korean_font(148)
        for fsize in (156, 132, 112, 92, 74):
            cand = load_korean_font(fsize)
            if draw.textbbox((0, 0), spec["big_text"], font=cand, stroke_width=3)[2] <= w - 220:
                big_f = cand
                break
        _draw_centered_text(draw, (100, 500, w - 100, 830), spec["big_text"], big_f, (ACCENT_GREEN[0], ACCENT_GREEN[1], ACCENT_GREEN[2], 255), stroke_width=3)
        cap_f = load_korean_font(52)
        _draw_wrapped_centered(draw, (110, 870, w - 110, 1100), spec["caption"], cap_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), max_lines=3, stroke_width=1)

    else:
        title_f = load_korean_font(62)
        _draw_centered_text(draw, (70, 265, w - 70, 365), spec.get("title", "핵심 정리"), title_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), stroke_width=2)
        items = spec.get("items") or []
        reveal = spec.get("reveal", len(items))
        row_h = 230
        gap = 30
        start_y = 390
        item_f = load_korean_font(50)
        num_f = load_korean_font(42)

        for i, it in enumerate(items[:3]):
            ry0 = start_y + i * (row_h + gap)
            ry1 = ry0 + row_h
            if i + 1 > reveal:
                draw.rounded_rectangle([(72, ry0), (w - 72, ry1)], radius=26, fill=(246, 240, 228, 120), outline=(224, 215, 200, 160), width=2)
                continue
            _draw_shadow_card(img, (72, ry0, w - 72, ry1), radius=26, fill=(255, 255, 255, 255), outline=(CARD_BORDER[0], CARD_BORDER[1], CARD_BORDER[2], 255), outline_width=3)
            draw = ImageDraw.Draw(img)
            if ctype == "steps":
                bc = ACCENT_ORANGE if i + 1 == reveal else ACCENT_GREEN
                draw.ellipse((118, (ry0 + ry1) // 2 - 36, 190, (ry0 + ry1) // 2 + 36), fill=(bc[0], bc[1], bc[2], 255))
                _draw_centered_text(draw, (118, (ry0 + ry1) // 2 - 36, 190, (ry0 + ry1) // 2 + 36), str(i + 1), num_f, (255, 255, 255, 255), stroke_width=1)
            else:
                _draw_vector_check_badge(draw, 154, (ry0 + ry1) // 2, r=34, bg_rgb=ACCENT_GREEN)
            _draw_wrapped_centered(draw, (224, ry0 + 24, w - 110, ry1 - 24), it, item_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), line_gap=16, max_lines=3, stroke_width=1)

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
            pos = (440 - cw // 2, max(120, 960 - ch + bounce))
        else:
            ci.thumbnail((560, 560), RESAMPLE)
            cw, ch = ci.size
            pos = (540 - cw // 2, max(590, 1150 - ch + bounce))
        char_map[is_open] = (ci, pos)

    mini_map = {}
    if mode == "long":
        for is_open, (ci, _) in char_map.items():
            mini = ci.copy()
            mini.thumbnail((320, 430), RESAMPLE)
            mw, mh = mini.size
            mini_map[is_open] = (mini, (180 - mw // 2, 1050 - mh - (4 if is_open else 0)))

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
            slide_bases[(s_idx, False)] = _render_card_shorts(deck[s_idx], category, None)

    opening_cut = max(2, int(round(n_sub * 0.18))) if n_sub >= 4 else 1
    remain_subs = max(1, n_sub - opening_cut)

    frame_paths = {}
    for sub_idx, sub_text in enumerate(sub_chunks):
        if sub_idx < opening_cut:
            for is_open in (False, True):
                frame = slide_bases[(0, is_open)].copy()
                _draw_pill_subtitle(frame, sub_text, mode=mode)
                out_path = f"{out_prefix}_f_{sub_idx}_{1 if is_open else 0}.jpg"
                frame.convert("RGB").save(out_path, format="JPEG", quality=92)
                frame_paths[(sub_idx, is_open)] = out_path
        else:
            rel = sub_idx - opening_cut
            card_offset = min(n_cards - 1, int(rel * n_cards / remain_subs))
            slide_idx = 1 + card_offset
            # 롱폼은 입 모양 2종, 쇼츠 카드는 1종
            states = (False, True) if mode == "long" else (False,)
            for is_open in states:
                frame = slide_bases[(slide_idx, is_open)].copy()
                _draw_pill_subtitle(frame, sub_text, mode=mode)
                out_path = f"{out_prefix}_f_{sub_idx}_{1 if is_open else 0}.jpg"
                frame.convert("RGB").save(out_path, format="JPEG", quality=92)
                frame_paths[(sub_idx, is_open)] = out_path
            if mode != "long":
                frame_paths[(sub_idx, True)] = frame_paths[(sub_idx, False)]

    return frame_paths


# ============================================================
# 9. 칠판 + 붉은 테두리 + 좌우 58:42 분할 2줄 대형 썸네일
# ============================================================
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

    # 오른쪽 42% 영역에 캐릭터 배치 (왼쪽 텍스트와 겹침 방지)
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
        if y < grad_start:
            a = 0
        else:
            t = (y - grad_start) / max(h - grad_start - 1, 1)
            a = int(242 * (t ** 1.3))
        spx[0, y] = (6, 8, 12, a)
    scrim = scrim.resize((w, h), resample=Image.BILINEAR)
    img = Image.alpha_composite(img, scrim)

    draw = ImageDraw.Draw(img)
    left_x = 56
    # 왼쪽 58% 안전 영역(약 680px, 캐릭터 시작점 x=742 앞까지)에 맞춰 글자 크기 자동 피팅 + 하단 안전 여백 확보
    f1, sw1, _, h1, bb1 = _fit_single_line(draw, line1_text, max_w=680, max_size=118, min_size=62)
    f2, sw2, _, h2, bb2 = _fit_single_line(draw, line2_text, max_w=680, max_size=126, min_size=62)

    gap = 20
    y2 = h - 56 - h2
    y1 = y2 - gap - h1

    if top_text and top_text.strip():
        tf = load_korean_font(44)
        tsw = 5
        t_clean = top_text.strip()
        tbb = draw.textbbox((0, 0), t_clean, font=tf, stroke_width=tsw)
        ty = max(38, y1 - (tbb[3] - tbb[1]) - 24)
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
# 10. 립싱크 타이밍 계산 + FFmpeg 고속 인포그래픽 합성 + BGM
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
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", concat_txt,
        "-i", audio_wav,
        "-map", "0:v", "-map", "1:a",
        "-vf", f"fps={FPS},format=yuv420p",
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
        f"=== {TODAY_STR} {CHANNEL_NAME} 인포그래픽 대본 (배속 {AUDIO_SPEED}x) ===",
        f"롱폼 제목: {pkg['title']}",
        f"썸네일: [{pkg['thumbnail_top']}] {pkg['thumbnail_line1']} / {pkg['thumbnail_line2']}",
        "",
    ]
    for i, sc in enumerate(pkg["long_scenes"], start=1):
        card_types = ", ".join(c["type"] for c in sc["cards"])
        lines.extend(
            [
                f"[장면 {i} - {sc['category']} / {sc['emotion']}] {sc['subtitle']}",
                f"인포그래픽 카드 구성: opening -> {card_types}",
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
    print(f"=== [{TODAY_STR}] {CHANNEL_NAME} 크림 인포그래픽 봇 실행 ({AUDIO_SPEED}배속) ===")
    resolve_korean_font_path()
    bgm_path = find_bgm_path()
    print(f"[BGM] {bgm_path if bgm_path else '없음 (음성만 출력)'}")

    news_data = collect_all_news()
    pkg = generate_story_package(news_data)
    script_txt = save_script_txt(pkg, os.path.join(OUTPUT_DIR, f"script_{DATE_TAG}.txt"))
    total_scenes = len(pkg["long_scenes"])

    long_mp4_parts = []
    for idx, sc in enumerate(pkg["long_scenes"], start=1):
        print(f"[롱폼 장면 {idx}/{total_scenes}] {sc['category']} ({sc['emotion']}) - 카드 {len(sc['cards'])}장")
        prefix = os.path.join(OUTPUT_DIR, f"long_{DATE_TAG}_{idx}")

        # steps(1·2·3단계) 카드에만 AI 일러스트 생성 및 부착
        enriched_cards = enrich_steps_with_illustrations(sc["cards"], sc["category"], prefix)

        raw_mp3 = os.path.join(OUTPUT_DIR, f"long_{idx}_raw.mp3")
        fast_wav = os.path.join(OUTPUT_DIR, f"long_{idx}_fast.wav")
        synthesize_tts(sc["narration"], raw_mp3)
        speed_up_audio(raw_mp3, fast_wav, speed=AUDIO_SPEED)

        sub_chunks = split_subtitles(sc["narration"], max_chars=28)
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
    long_final_mp4 = mix_bgm_into_video(long_raw_mp4, os.path.join(OUTPUT_DIR, f"long_final_{DATE_TAG}.mp4"), bgm_path)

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
    sh_final_mp4 = mix_bgm_into_video(sh_raw_mp4, os.path.join(OUTPUT_DIR, f"shorts_final_{DATE_TAG}.mp4"), bgm_path)

    thumb_path = make_thumbnail(
        pkg["thumbnail_top"], pkg["thumbnail_line1"], pkg["thumbnail_line2"],
        os.path.join(OUTPUT_DIR, f"thumbnail_{DATE_TAG}.jpg"),
    )

    youtube = build_youtube_client()
    long_title = sanitize_youtube_title(pkg["title"])
    shorts_title = sanitize_youtube_title(sh["title"], suffix="#Shorts")

    long_id, long_thumb_status, long_err = None, "미시도", None
    shorts_id, shorts_err = None, None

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
        shorts_id, _ = upload_video_private(
            youtube, sh_final_mp4, shorts_title, shorts_desc, list(pkg["tags"]) + ["Shorts"]
        )
    except Exception as e:
        shorts_err = str(e)
        print(f"[경고] 쇼츠 유튜브 업로드 실패: {e}")

    msg_parts = [f"<b>[{html.escape(TODAY_STR)}] {CHANNEL_NAME} 실행 결과 ({AUDIO_SPEED}배속)</b>", ""]
    if long_id:
        msg_parts.extend(
            [
                f"<b>롱폼:</b> {html.escape(long_title)}",
                f"썸네일 등록: {html.escape(long_thumb_status)}",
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
