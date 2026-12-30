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
# 2. 환경 변수 및 기본 설정 + 검증된 썸네일 레고 블록 저장소
# ============================================================
KST = timezone(timedelta(hours=9))
TODAY_STR = datetime.now(KST).strftime("%Y년 %m월 %d일")
DATE_TAG = datetime.now(KST).strftime("%Y-%m-%d")

OUTPUT_DIR = "output"
ASSETS_DIR = "assets"
ICONS_DIR = os.path.join(ASSETS_DIR, "icons")
os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(ASSETS_DIR, exist_ok=True)

CHANNEL_NAME = "핵심만팩트체크"

PRIMARY_TEXT_MODEL = "gemini-3.8-flash"
ELEVENLABS_MODEL = "eleven_flash_v2_5"

# 1.15배속: 추가 TTS 비용 없이 8분 30초~9분대(미드롤/탐색 기준) 사수 + 린 백 청취 피로도 감소
AUDIO_SPEED = 1.15
FPS = 24
BGM_VOLUME = 0.09

VALID_EMOTIONS = ("neutral", "happy", "angry", "sad", "surprised")
CATEGORIES = ["경제", "IT", "국제", "정치", "사회", "연예"]

# 검증된 썸네일 후킹 문구 저장소 (레고 블록 20개)
# 평소 피드에서 5~10배 터진 문구를 발견하면 여기에 한 줄씩 추가해 나만의 저장소로 키우세요.
WINNING_HOOKS = {
    "질서붕괴·반전": [
        "판도가 뒤집혔다",
        "기존 공식 깨졌다",
        "순위가 바뀐 이유",
        "아무도 몰랐던 반전",
        "결국 뒤통수 맞았다",
    ],
    "위기·경고": [
        "지금이 가장 위험",
        "몰락이 시작됐다",
        "버티다 결국 무너져",
        "다들 놓친 직격탄",
        "진짜 위기는 이제",
    ],
    "기회·출구": [
        "지금이 분기점이다",
        "돈이 몰리는 곳",
        "조용히 웃는 곳",
        "새 판이 열렸다",
        "살아남는 유일한 길",
    ],
    "현장·대사": [
        "\"이젠 못 버팁니다\"",
        "\"다들 착각합니다\"",
        "\"진짜는 따로 있다\"",
        "\"이제 시작입니다\"",
        "\"알고 보니 딴판\"",
    ],
}

# 크림 인포그래픽 컬러 팔레트 (본문 카드용)
CREAM_CENTER = (252, 249, 242)      # #FCF9F2
CREAM_EDGE = (239, 231, 216)        # #EFE7D8
INK_DARK = (18, 20, 26)             # 진한 먹색
INK_MUTED = (78, 82, 94)            # 보조 텍스트
ACCENT_ORANGE = (234, 88, 12)       # #EA580C
ACCENT_ORANGE_DARK = (185, 60, 10)  # 대비표 우측 라벨용 진한 주황
ACCENT_GREEN = (15, 118, 110)       # #0F766E
CARD_WHITE = (255, 255, 255)
CARD_BORDER = (214, 204, 186)

# 모바일 홈 피드 고대비 4종 썸네일 테마
THUMB_THEMES = {
    "crisis": {
        "center": (118, 14, 22),
        "edge": (10, 4, 6),
        "badge": (239, 24, 34),
        "line1": (255, 255, 255),
        "line2": (255, 230, 0),
        "border": (239, 24, 34),
    },
    "tech": {
        "center": (12, 54, 118),
        "edge": (5, 10, 24),
        "badge": (0, 174, 255),
        "line1": (255, 255, 255),
        "line2": (255, 238, 16),
        "border": (0, 174, 255),
    },
    "money": {
        "center": (26, 30, 40),
        "edge": (6, 8, 12),
        "badge": (255, 115, 0),
        "line1": (255, 230, 0),
        "line2": (255, 255, 255),
        "border": (255, 196, 0),
    },
    "global": {
        "center": (76, 18, 98),
        "edge": (10, 6, 18),
        "badge": (244, 42, 98),
        "line1": (255, 255, 255),
        "line2": (255, 224, 18),
        "border": (244, 42, 98),
    },
}

THUMB_LAYOUTS = ("split_right", "quote_slash", "top_banner", "bottom_heavy")

# 내 프로필: AI는 여기 적힌 사실만 '내 이야기'로 말할 수 있음 (사람 냄새 유지)
MY_PROFILE = os.environ.get("MY_PROFILE", "").strip() or """- 40대 직장인, 두 아이의 부모
- 대출이자와 생활비에 쫓겨 투잡 중
- 게으른 편이지만 최대한 노력하며 사는 중
- 요즘 관심: 아이들 교육비, 생활비, 부업
- 목표: 여유 있는 삶, 파이어족(경제적 자립 후 조기 은퇴)
- 되고 싶은 모습: 도움이 되고 의지할 수 있는 사람"""

# 코너 이름, 배경색, 단계 카드 배치, 캐릭터 위치
THEMES = {
    "정치": {"corner": "양쪽 링", "bg": (246, 236, 232), "steps": "columns", "side": "left"},
    "경제": {"corner": "내 지갑 계기판", "bg": (232, 243, 232), "steps": "stairs", "side": "right"},
    "국제": {"corner": "세계 흐름", "bg": (229, 239, 248), "steps": "timeline", "side": "left"},
    "IT": {"corner": "3초 실험실", "bg": (237, 233, 250), "steps": "rows", "side": "right"},
    "사회": {"corner": "오늘의 장면", "bg": (249, 240, 222), "steps": "rows", "side": "left"},
    "연예": {"corner": "쉬어가기", "bg": (252, 232, 240), "steps": "stairs", "side": "right"},
}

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
# 4. 6대 분야 뉴스 + 영문 글로벌 경제 뉴스 + 시세 방향성 조회
# ============================================================
def fetch_category_news(category: str, max_items: int = 5) -> list[dict]:
    query_map = {
        "정치": "한국 정치 국회 정부 when:1d",
        "경제": "코스피 증시 환율 금리 물가 부동산 기업 when:1d",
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


def fetch_global_economy_news(max_items: int = 5) -> list[dict]:
    """영문 글로벌 경제·미국 증시 뉴스 수집 (경제 파트에 포함해 번역·해설)"""
    url = _url(("news", "google", "com"), "/rss/search")
    params = {
        "q": "global economy OR US stock market OR Federal Reserve OR Wall Street OR Big Tech when:1d",
        "hl": "en-US",
        "gl": "US",
        "ceid": "US:en",
    }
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
                        "title": f"[영문 글로벌 경제] {clean_title or title}",
                        "source": source,
                        "pub_date": pub_date,
                    }
                )
    except Exception as e:
        print(f"[경고] 영문 글로벌 경제 뉴스 수집 실패: {e}")
    return items


def fetch_market_data() -> str:
    """국내·미국 주요 지수 및 환율의 '방향성(상승/하락/보합)'만 조회 (TTS 숫자 오류 원천 차단)"""
    symbols = (
        ("코스피", "%5EKS11"),
        ("코스닥", "%5EKQ11"),
        ("미국 S&P500", "%5EGSPC"),
        ("미국 나스닥", "%5EIXIC"),
        ("원달러 환율", "KRW=X"),
    )
    lines = []
    for name, symbol in symbols:
        try:
            resp = requests.get(
                _url(("query1", "finance", "yahoo", "com"), f"/v8/finance/chart/{symbol}"),
                params={"range": "10d", "interval": "1d"},
                headers={"User-Agent": "Mozilla/5.0"}, timeout=15,
            )
            resp.raise_for_status()
            r = resp.json()["chart"]["result"][0]
            rows = [(t, c) for t, c in zip(r["timestamp"], r["indicators"]["quote"][0]["close"]) if c]
            (_, prev), (ts, last) = rows[-2], rows[-1]
            day = datetime.fromtimestamp(ts, KST)
            if (datetime.now(KST) - day).days > 5:
                raise ValueError(f"오래된 데이터: {day:%Y-%m-%d}")
            pct = (last / prev - 1) * 100
            if pct >= 1.5:
                trend = "큰 폭으로 상승 마감"
            elif pct >= 0.2:
                trend = "상승 마감"
            elif pct <= -1.5:
                trend = "큰 폭으로 하락 마감"
            elif pct <= -0.2:
                trend = "하락 마감"
            else:
                trend = "보합권 마감"
            lines.append(f"- {name}: {trend} (기준 {day:%m월 %d일})")
        except Exception as e:
            print(f"[경고] 시세 조회 실패 ({name}): {e}")
    return "\n".join(lines)


def collect_all_news() -> dict:
    news_data = {}
    for cat in CATEGORIES:
        news_data[cat] = fetch_category_news(cat, max_items=5)
        if cat == "경제":
            global_items = fetch_global_economy_news(max_items=5)
            news_data[cat].extend(global_items)
            print(f"[뉴스 수집] {cat}: 국내+영문 글로벌 총 {len(news_data[cat])}건")
        else:
            print(f"[뉴스 수집] {cat}: {len(news_data[cat])}건")
    return news_data


# ============================================================
# 5. Gemini 텍스트 모델 폴백 + 로컬 40장 그림 매칭 (이미지 비용 0원)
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


# 키워드 -> 저장된 로컬 PNG 파일명 매핑 (40장)
ICON_KEYWORDS = [
    ("loan.png", ("대출", "주담대", "이자", "빚", "신용", "상환", "DSR")),
    ("rate_up.png", ("금리 인상", "금리 오름", "고금리", "금리 상승", "국고채")),
    ("rate_down.png", ("금리 인하", "금리 내림", "금리 동결", "금리 하락")),
    ("savings.png", ("예금", "적금", "저축", "통장", "시드")),
    ("grocery.png", ("물가", "장바구니", "식비", "마트", "인플레", "밥상", "외식")),
    ("salary.png", ("월급", "연봉", "임금", "직장인", "보너스", "소득")),
    ("tax.png", ("세금", "연말정산", "종부세", "양도세", "과세", "국세")),
    ("real_estate.png", ("집값", "부동산", "아파트", "전세", "월세", "청약", "분양", "리츠")),
    ("utility_bill.png", ("전기", "가스", "난방", "공과금", "요금")),
    ("wallet_alert.png", ("지갑", "생활비", "적자", "비상", "파산", "부담", "부도")),
    ("stock_up.png", ("급등", "폭등", "상승", "랠리", "최고치", "불장", "반등", "상한가")),
    ("stock_down.png", ("급락", "폭락", "하락", "하락장", "조정", "손실", "매도")),
    ("volatility.png", ("급등락", "변동성", "롤러코스터", "출렁", "혼조")),
    ("fx_dollar.png", ("환율", "달러", "원화", "엔화", "외환", "킹달러")),
    ("semi_stock.png", ("엔비디아", "브로드컴", "삼성전자", "하이닉스", "반도체주", "HBM")),
    ("dividend.png", ("배당", "배당주", "ETF", "현금흐름")),
    ("pension.png", ("연금", "노후", "퇴직", "IRP", "ISA")),
    ("fed.png", ("연준", "파월", "FOMC", "중앙은행", "한은", "한국은행")),
    ("earnings.png", ("실적", "매출", "영업이익", "어닝", "흑자", "적자")),
    ("bubble_warn.png", ("거품", "버블", "경고", "리스크", "위기", "과열", "보험료")),
    ("ai.png", ("AI", "인공지능", "챗GPT", "제미나이", "로봇", "자율주행", "빅테크")),
    ("chip.png", ("반도체", "칩", "파운드리", "수율", "TSMC")),
    ("smartphone.png", ("스마트폰", "아이폰", "갤럭시", "애플", "모바일", "앱")),
    ("ev_car.png", ("전기차", "테슬라", "배터리", "현대차", "자동차")),
    ("security.png", ("해킹", "보안", "유출", "사기", "피싱", "개인정보")),
    ("us_china.png", ("미중", "미국", "중국", "갈등", "제재", "패권", "공습", "쿠바")),
    ("trade_tariff.png", ("관세", "무역", "수출", "수입", "공급망")),
    ("oil.png", ("원유", "유가", "기름값", "중동", "OPEC", "에너지")),
    ("assembly.png", ("국회", "법안", "본회의", "의원", "탄핵", "예산")),
    ("gov_announce.png", ("정부", "대통령", "발표", "정책", "부처", "지원금", "공공기관")),
    ("law_court.png", ("법원", "재판", "판결", "검찰", "경찰", "수사", "구속")),
    ("party_clash.png", ("여당", "야당", "여야", "대립", "격돌", "논란")),
    ("accident.png", ("사건", "사고", "화재", "범죄", "피해")),
    ("weather.png", ("날씨", "한파", "폭염", "태풍", "지진", "재난", "미세먼지")),
    ("medical.png", ("의료", "병원", "건강", "의사", "약", "질병", "보험")),
    ("education.png", ("교육", "학교", "아이", "학원", "입시", "수능", "출산")),
    ("broadcast.png", ("방송", "드라마", "영화", "넷플릭스", "예능", "배우")),
    ("music.png", ("음악", "공연", "콘서트", "가수", "K팝", "아이돌", "차트")),
    ("celebration.png", ("결혼", "열애", "축하", "수상", "컴백", "흥행")),
    ("fire_goal.png", ("파이어", "부업", "투잡", "은퇴", "목표", "여유")),
]

CATEGORY_DEFAULT_ICON = {
    "경제": "wallet_alert.png",
    "IT": "ai.png",
    "국제": "trade_tariff.png",
    "정치": "assembly.png",
    "사회": "gov_announce.png",
    "연예": "broadcast.png",
}


def pick_local_illustration(item_text: str, category: str) -> str | None:
    """저장된 40장 중 키워드에 맞는 그림 선택 (없으면 분야 대표 그림)"""
    text = str(item_text or "")
    for fname, keywords in ICON_KEYWORDS:
        if any(kw.lower() in text.lower() for kw in keywords):
            path = os.path.join(ICONS_DIR, fname)
            if os.path.exists(path):
                return path
    fallback = os.path.join(ICONS_DIR, CATEGORY_DEFAULT_ICON.get(category, "wallet_alert.png"))
    return fallback if os.path.exists(fallback) else None


def enrich_steps_with_illustrations(cards: list[dict], category: str, prefix: str) -> list[dict]:
    """API 호출 없이 로컬 assets/icons/에서 즉시 그림 매칭 (비용 0원)"""
    enriched = []
    for card in cards:
        if card.get("type") == "steps":
            illusts = [pick_local_illustration(txt, category) for txt in (card.get("items") or [])]
            enriched.append({**card, "illusts": illusts})
        else:
            enriched.append(card)
    return enriched


# ============================================================
# 6. 대본 + 카드 덱 + 썸네일 레고 3종 + 커뮤니티 투표 동시 생성
# ============================================================
def _fallback_cards(category: str, subtitle: str, narration: str, min_cards: int = 3) -> list[dict]:
    sents = split_subtitles(narration, max_chars=24)
    p1 = sents[0] if len(sents) > 0 else f"{category} 핵심 사실"
    p2 = sents[len(sents) // 2] if len(sents) > 1 else "내 생활에 미치는 영향"
    p3 = sents[-1] if len(sents) > 2 else "오늘 당장 확인할 실전 기준"
    base = [
        {
            "type": "twist",
            "top_text": f"다들 놓친 {category} 변수",
            "bottom_text": subtitle[:24],
        },
        {
            "type": "check",
            "title": "오늘 당장 확인할 실전 기준",
            "items": [p1[:26], p2[:26], p3[:26]],
        },
    ]
    if min_cards <= 2:
        return base
    return [
        base[0],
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
            "right_label": "실제 체감 현실",
            "right_text": p2[:22],
            "symbol": "≠",
        },
        base[1],
    ]


def _normalize_cards(raw_cards, category: str, subtitle: str, narration: str, min_cards: int = 3) -> list[dict]:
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
                title = str(c.get("title") or "오늘 당장 확인할 기준").strip()[:28]
                items = [str(x).strip()[:30] for x in (c.get("items") or []) if str(x).strip()][:3]
                if len(items) >= 2:
                    valid.append({"type": "check", "title": title, "items": items})

    return valid if len(valid) >= min_cards else _fallback_cards(category, subtitle, narration, min_cards=min_cards)


def _format_winning_hooks_for_prompt() -> str:
    lines = []
    for switch_name, hooks in WINNING_HOOKS.items():
        lines.append(f"  - [{switch_name}]: " + " / ".join(hooks))
    return "\n".join(lines)


def generate_story_package(news_data: dict, market_data: str = "", feedback: str = "") -> dict:
    news_text_parts = []
    for cat in CATEGORIES:
        rows = news_data.get(cat, [])
        if rows:
            lines = "\n".join(f"  - {r['title']} ({r['source']})" for r in rows)
        else:
            lines = "  - 수집된 헤드라인 없음 (오늘 기준 해당 분야 핵심 흐름 중심으로 구성)"
        news_text_parts.append(f"[{cat}]\n{lines}")
    news_summary = "\n\n".join(news_text_parts)
    market = market_data or "(조회 실패: 시세 흐름을 단정하지 마세요)"
    hooks_text = _format_winning_hooks_for_prompt()

    # 날짜·시간대별로 3가지 터지는 제목 패턴 & 메인 포커스 자동 로테이션
    now_kst = datetime.now(KST)
    rot_idx = (now_kst.timetuple().tm_yday + now_kst.hour // 12) % 6
    VIRAL_ROTATION = [
        (
            "따옴표 현장/대사형",
            "기사 속 핵심 발언·시장 반응을 큰따옴표로 뽑고 뒤에 구체적 대상+진짜 이유 연결 (예: \"빅테크도 위험하다\" 월가가 지금 보험 드는 이유)",
            "영문 글로벌 경제·월가·빅테크 이슈 1순위",
            "crisis",
        ),
        (
            "몰락·반전·충격 서사형",
            "구체적 기업·산업·국가의 판도 변화나 위기를 짚기 (예: 차세대 HBM 전쟁, 삼성·하이닉스 판도 뒤집힌 이유)",
            "IT·반도체·AI·기업 경쟁 이슈 1순위",
            "tech",
        ),
        (
            "대조·비교형",
            "두 구체적 대상이나 현장 간의 극명한 온도차·충돌 부각 (예: 미국은 관세 압박, 한국 수출 기업만 비상 걸린 곳)",
            "국제·무역·환율·지정학 이슈 1순위",
            "global",
        ),
        (
            "따옴표 현장/대사형",
            "생활 현장·소비자·직장인의 체감 반응을 큰따옴표로 뽑아 궁금증 유발 (예: \"가격 내릴 생각 없다\" 장바구니 물가 안 잡히는 곳)",
            "생활 물가·부동산·세금·가계 이슈 1순위",
            "money",
        ),
        (
            "몰락·반전·충격 서사형",
            "조용히 진행 중인 대형 정책·제도 변화나 시장 경고 포착 (예: 174개 공공기관 대이동, 부동산 시장 흔드는 진짜 변수)",
            "국내 정책·금융·부동산·사회 이슈 1순위",
            "crisis",
        ),
        (
            "대조·비교형",
            "다들 주목하는 곳과 실제 돈이 움직이는 곳을 대조 (예: 다들 AI만 볼 때 글로벌 자금이 몰린 의외의 산업)",
            "글로벌 자금 흐름·원자재·산업 판도 이슈 1순위",
            "tech",
        ),
    ]
    picked_pattern, picked_guide, picked_focus, default_thumb_theme = VIRAL_ROTATION[rot_idx]

    prompt = f"""당신은 오늘({TODAY_STR}) 뉴스를 초등학생 고학년도 웃으면서 이해하게 풀어주는 유튜브 인포그래픽 뉴스쇼 '{CHANNEL_NAME}' 작가입니다.
아래 6대 분야 뉴스를 바탕으로 **약 8분 30초~9분 30초 분량의 롱폼 대본(6개 장면)**, 인포그래픽 카드, **15~20초 초압축 쇼츠 대본**, **레고 조립 썸네일 3종**, **커뮤니티 투표 문구**를 JSON으로 작성하세요.

[오늘 수집된 뉴스]
{news_summary}

[시세 데이터]
{market}

[검증된 썸네일 후킹 문구 저장소 (WINNING_HOOKS 레고 블록)]
{hooks_text}

[패디 갤러웨이 도입부 4원칙 & 미스터비스트 구간 설계 — 최우선]
1. **0초~30초 (1번 경제 장면 도입부) 절대 규칙:**
   - **인사·자기소개·채널소개·예고 금지:** "안녕", "오늘은 ~를 알아볼게", "끝까지 봐줘" 절대 금지.
   - **통념 건드리기 + 가장 센 팩트 최전방 배치:** 배경 설명부터 하지 말고, 시청자가 이미 안다고 생각하는 상식을 뒤집는 첫 문장과 기사 속 가장 흥미로운 결과부터 바로 던지세요.
   - **막연한 표현 금지 → 기사 속 검증된 구체적 사실 사용:** "큰 돈이 풀린다", "많이 올랐다" 대신 기사에 실제 나온 굵직한 사실("14조 원", "174개 기관", "3년 만에" 등)을 첫 15초 안에 정확히 꽂으세요. (단, 코스피·나스닥 지수 소수점은 절대 낭독 금지)
   - **제목·썸네일 약속 즉시 확인:** 첫 1~2문장(10초 이내) 안에 제목이 비워둔 빈칸의 핵심 답을 바로 확인시켜 시청자가 "맞는 영상 눌렀네"라고 느끼게 하세요.
2. **3분·6분 재관여(리훅) 설계:**
   - 2번 `IT` 장면(약 3분대)과 4번 `정치`·5번 `사회` 장면(약 6분대)을 시작할 때 `"다음은 IT 소식이야"` 같은 밋밋한 전환 멘트를 절대 쓰지 마세요.
   - 각 장면 첫 문장을 바로 **그 분야의 가장 센 반전 팩트나 호기심 질문**으로 시작해 시청자를 다시 붙잡으세요.
3. **엔딩 뚝 끊기 (시청 지속 그래프 급락 방지):**
   - 마지막 6번 `연예` 장면 끝에 `"여기까지야"`, `"내일 같이 볼 것"`, `"다음에 또 보자"`, `"구독과 좋아요"`, `"마무리할게"` 같은 **끝나는 신호를 절대 넣지 마세요.**
   - 마지막 정보와 `my_line`을 말한 직후 바로 뚝 끊기게 작성하세요.

[제목 & 레고 조립 썸네일 3종 규칙 — 클릭률 핵심]
- **오늘 지정된 제목 패턴:** {picked_pattern}
  - 작성 가이드: {picked_guide}
- **오늘 1순위 메인 소재:** {picked_focus}
- **절대 금지 상투어:** "내 지갑 비상사태", "비상사태", "내 지갑 운명", "총정리", "긴급 점검", "충격", "코스피는 올랐는데", "주가는 올랐는데", "내 통장만", "내 계좌 왜 이래", "금리는 그대로인데 내 대출 이자가 오른 이유"는 **제목·썸네일 어디에도 절대 사용 금지**입니다.
- **제목(`title`, 28자 이내):** 앞 15자 안에 구체적 고유명사(기업·국가·기관·현장) + 궁금증을 남기는 사건/이유.
- **썸네일 3종(A/B/C) '액기스 추출 + 레고 조립' 공식 (매우 중요):**
  - 겉껍데기 요약 대신, 오늘 뉴스가 건드리는 **시청자 심리 스위치(질서붕괴·위기·새 기회·현장 충격)**를 먼저 파악하세요.
  - 제목에 쓴 핵심 단어를 썸네일에 반복하지 마세요!
  - 각 썸네일은 반드시 아래 3단 레고 조립으로 만드세요:
    - `top` (2~6자): 핵심 사건명/고유명사 딱 1개 (예: `미국·쿠바`, `HBM 전쟁`, `배당 14조`)
    - `line1` (5~9자): **오늘 사건의 핵심 액기스** (제목과 다른 단어로, 사건이 기존 상식을 어떻게 건드렸는지 한 줄)
    - `line2` (5~10자): 위 `[WINNING_HOOKS 레고 블록]` 중 오늘 기사의 실제 사실·분위기와 딱 맞는 문구 1개를 **그대로 쓰거나 기사에 맞게 자연스럽게 변형해 조립**하세요. (기사에 없는 '몰락·폭망' 과장 금지)
  - **A안(메인), B안, C안(`thumbnail_alts` 2개)은 반드시 서로 다른 심리 스위치 카테고리**에서 레고 블록을 골라 3장이 완전히 다른 클릭 포인트로 테스트되게 하세요.

[실전 해결책·행동 가이드 규칙 — 필수]
- **"지켜봐야 해", "걱정돼", "잘 풀렸으면 좋겠어", "꼼꼼히 따져봐야 해" 같은 막연한 감상·원론으로 끝내지 마세요.**
- 모든 장면(특히 경제·IT·국제·정치·쇼츠)의 마지막 2~3문장과 `check` 카드에는 시청자가 오늘 당장 써먹을 수 있는 **구체적인 판단 기준이나 생활 대처법 1~2가지**를 반드시 넣으세요.
- 단, 특정 종목·상품의 매수/매도 지시나 목표가·수익 보장은 절대 금지합니다.

[편성 및 8분 30초~9분 30초 분량 원칙 (1.15배속 기준)]
- 순서: 경제·증시(국내+영문 글로벌 경제) → IT·반도체 → 국제 → 정치 → 사회 → 연예
- **지수·숫자 낭독 금지 (매우 중요):**
  - 코스피·코스닥·S&P500·나스닥·환율의 **정확한 지수 숫자나 소수점(%)은 절대 쓰지 마세요.**
  - 반드시 [시세 데이터]의 흐름만 받아서 **"코스피는 상승 마감했고, 코스닥은 하락 마감했어"**, **"미국 증시는 상승으로 마쳤어"**처럼 자연스러운 방향성으로만 말하세요.
  - 소수점이 들어간 복잡한 숫자(예: 100.0, 2,599.53)도 금지하며, 기사에 있는 굵직한 금액·수량만 "14조 원", "174곳", "3년 만에"처럼 읽기 쉽게 쓰세요.
- **경제 장면(국내+글로벌 통합 해설):**
  - `[영문 글로벌 경제]` 외신 헤드라인 중 핵심 이슈 1~2개를 자연스러운 한국어로 번역·해설해 내 대출·생활비와 연결 짓고, 마지막엔 구체적인 대응 기준을 제시하세요.
- **장면별 목표 분량 (공백 포함, 1.15배속 약 8분 30초~9분 30초 달성용):**
  - 경제: **1,450~1,750자** (국내 + 영문 글로벌 경제 번역 해설 포함)
  - IT·국제·정치·사회: **각 750~950자**
  - 연예: **500~650자** (마무리 멘트 없이 뚝 끊기)
- 카드 개수: 경제는 **5개**, 나머지는 **4개** (모든 장면에 "steps" 카드와 실전 행동 가이드용 "check" 카드 포함).

[15~20초 초압축 쇼츠 원칙 — 비구독자 발견 & 반복 재생용]
- category는 "경제"이며, 롱폼 메인 기사와 **완전히 다른** 오늘의 강력한 기사 1개를 고르세요.
- `narration` 분량은 **반드시 110~155자(공백 포함)**로 극단적으로 압축하세요! (1.15배속 기준 약 15~18초)
- 구성: **첫 문장 충격 팩트/통념 반박 → 두 번째 문장 진짜 이유 → 마지막 문장 오늘 확인할 기준 1가지** 후 뚝 끊기.
- `my_line`은 25~45자 초단문 1문장만 쓰세요. 지수 숫자·소수점 금지, '댓글 링크' 언급 금지.
- 쇼츠 카드는 가장 강렬한 **2개**(`twist` 또는 `stat` 1개 + `check` 1개)만 구성하세요.

[커뮤니티 투표 문구(community_poll) 규칙]
- 오늘 롱폼 메인 이슈를 바탕으로 시청자가 클릭 한 번으로 참여할 수 있는 **짧은 투표 질문 1개**와 **선택지 3~4개**를 만드세요.

[작성 원칙 & 사람 냄새(`my_line`)]
1. 말투: 친한 선배가 말하듯 **공손한 반말**로 쓰세요. ('~했대', '~인 거지', '같이 보자')
  - 무대 지시문, 괄호 지문, 마크다운 기호(*, #) 없이 낭독 대사만 작성하세요.
[내 프로필]
{MY_PROFILE}
[내 한마디(my_line) 규칙 — 틀은 빌려도 안의 사람은 내 것]
  - 장면마다 "my_line"을 1~2문장(70자 이내, 쇼츠는 45자 이내), 1인칭 공손한 반말로 쓰세요.
  - 기계적인 요약 대신, 40대 직장인·가장·대출과 생활비를 고민하는 실제 사람의 솔직한 시선을 담으세요.
  - 프로필에 있는 사실만 '내 이야기'로 말하세요. 없는 경험, 금액, 사건, 가족 일화는 절대 지어내지 마세요.
  - 정치는 어느 편도 들지 말고 생활 영향만 말하세요. 특정 종목·상품 투자 권유 금지.
  - narration에는 my_line 내용을 넣지 마세요.
2. 초등 고학년 눈높이 일상 비유 + 노란딱지 안전한 사이다 풍자 유지.
3. 인포그래픽 카드(cards) type 5가지:
    - "twist": {{"type": "twist", "top_text": "통념/질문 (18자 이내)", "bottom_text": "핵심 반전/결론 (18자 이내)"}}
    - "steps": {{"type": "steps", "title": "카드 묶음 제목 (16자 이내)", "items": ["1번 핵심 (18자 이내)", "2번 핵심 (18자 이내)", "3번 핵심 (18자 이내)"]}}
    - "compare": {{"type": "compare", "title": "비교 제목 (18자 이내)", "left_label": "왼쪽 라벨 (8자 이내)", "left_text": "왼쪽 내용 (20자 이내)", "right_label": "오른쪽 라벨 (8자 이내)", "right_text": "오른쪽 내용 (20자 이내)", "symbol": "VS 또는 ≠"}}
    - "stat": {{"type": "stat", "eyebrow": "위쪽 보조 설명 (18자 이내)", "big_text": "초대형 핵심 키워드 (8자 이내)", "caption": "아래쪽 한 줄 해설 (24자 이내)"}}
    - "check": {{"type": "check", "title": "오늘 당장 확인할 기준 (18자 이내)", "items": ["구체적 확인/행동 1 (22자 이내)", "구체적 확인/행동 2 (22자 이내)", "구체적 확인/행동 3 (22자 이내)"]}}
4. emotion 값은 반드시 다음 5개 중 하나만 사용하세요: neutral, happy, angry, sad, surprised

[반드시 아래 JSON 스키마로만 응답]
{{
  "title": "구체적 고유명사가 앞 15자에 들어간 28자 이내 후킹 롱폼 제목",
  "description": "유튜브 설명글 (요약 + 해시태그 포함)",
  "tags": ["뉴스", "오늘의뉴스", "핵심만팩트체크", "경제뉴스", "미국증시"],
  "thumbnail_theme": "{default_thumb_theme}",
  "thumbnail_top": "핵심대상",
  "thumbnail_line1": "A안 사건 액기스(5~9자, 제목과 안 겹치게)",
  "thumbnail_line2": "A안 레고 블록 조립(5~10자)",
  "thumbnail_switch": "질서붕괴·반전",
  "thumbnail_alts": [
    {{"switch": "기회·출구", "top": "핵심대상", "line1": "B안 사건 액기스(5~9자)", "line2": "B안 레고 블록 조립(5~10자)"}},
    {{"switch": "현장·대사", "top": "핵심대상", "line1": "C안 사건 액기스(5~9자)", "line2": "C안 레고 블록 조립(5~10자)"}}
  ],
  "community_poll": {{
    "question": "오늘 메인 이슈에 대한 시청자 투표 질문 (45자 이내)",
    "options": ["선택지 1 (20자 이내)", "선택지 2 (20자 이내)", "선택지 3 (20자 이내)", "선택지 4 (20자 이내)"]
  }},
  "long_scenes": [
    {{
      "category": "경제",
      "subtitle": "오프닝 화면에 뜰 굵은 장면 제목 (22자 이내)",
      "emotion": "neutral",
      "narration": "0초 통념 반박+구체적 팩트 -> 10초 내 제목 답 확인 -> 쉬운 해설 -> 실전 확인 기준 (공손한 반말)",
      "my_line": "솔직한 1인칭 한마디",
      "cards": [
        {{"type": "twist", "top_text": "...", "bottom_text": "..."}},
        {{"type": "steps", "title": "...", "items": ["...", "...", "..."]}},
        {{"type": "compare", "title": "...", "left_label": "...", "left_text": "...", "right_label": "...", "right_text": "...", "symbol": "≠"}},
        {{"type": "stat", "eyebrow": "...", "big_text": "...", "caption": "..."}},
        {{"type": "check", "title": "오늘 당장 확인할 기준", "items": ["...", "...", "..."]}}
      ]
    }}
  ],
  "shorts": {{
    "category": "경제",
    "title": "롱폼과 다른 이슈로 뽑은 25자 이내 후킹 쇼츠 제목",
    "description": "쇼츠 설명글 (풀버전 안내 포함)",
    "hook_text": "쇼츠 제목과 안 겹치는 강렬한 문구 (14자 이내)",
    "emotion": "surprised",
    "narration": "110~155자 초압축 대본: 충격 팩트 -> 이유 -> 확인할 기준 1가지 후 뚝 끊기",
    "my_line": "25~45자 초단문 한마디",
    "cards": [
      {{"type": "twist", "top_text": "...", "bottom_text": "..."}},
      {{"type": "check", "title": "지금 확인할 기준", "items": ["...", "..."]}}
    ]
  }}
}}

long_scenes 배열은 정확히 6개(경제, IT, 국제, 정치, 사회, 연예 순서)여야 합니다."""

    if feedback:
        prompt += "\n\n[이전 대본의 문제 - 반드시 고치고, 근거를 댈 수 없는 내용은 빼세요]\n" + feedback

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
        cards = _normalize_cards(sc.get("cards"), cat, subtitle, narration, min_cards=3)
        my_line = re.sub(r"[*_#`]+", "", str(sc.get("my_line") or "")).strip()[:90]

        normalized_scenes.append(
            {
                "my_line": my_line,
                "category": cat,
                "subtitle": subtitle,
                "emotion": emotion,
                "narration": narration,
                "cards": cards,
            }
        )

    if not normalized_scenes:
        raise RuntimeError("유효한 long_scenes 낭독 대사가 없습니다.")

    normalized_scenes.sort(key=lambda x: CATEGORIES.index(x["category"]) if x["category"] in CATEGORIES else len(CATEGORIES))

    shorts = pkg.get("shorts") or {}
    sh_emotion = str(shorts.get("emotion") or "surprised").strip().lower()
    if sh_emotion not in VALID_EMOTIONS:
        sh_emotion = "surprised"
    sh_narration = re.sub(r"[*_#`]+", "", str(shorts.get("narration") or "")).strip()
    if not sh_narration:
        sh_narration = normalized_scenes[0]["narration"][:145]
    sh_hook = str(shorts.get("hook_text") or "다들 놓친 핵심 변수").strip()
    sh_cat = "경제"
    sh_cards = _normalize_cards(shorts.get("cards"), sh_cat, sh_hook, sh_narration, min_cards=2)[:2]

    thumb_theme = str(pkg.get("thumbnail_theme") or default_thumb_theme).strip().lower()
    if thumb_theme not in THUMB_THEMES:
        thumb_theme = default_thumb_theme

    t_top = str(pkg.get("thumbnail_top") or "핵심 변수").strip()[:8]
    t_line1 = str(pkg.get("thumbnail_line1") or "").strip()
    t_line2 = str(pkg.get("thumbnail_line2") or "").strip()
    t_switch = str(pkg.get("thumbnail_switch") or "질서붕괴·반전").strip()[:12]
    if not t_line1 or not t_line2:
        fallback_sub = normalized_scenes[0]["subtitle"].split()
        mid = max(1, len(fallback_sub) // 2)
        t_line1 = t_line1 or " ".join(fallback_sub[:mid]) or "판도 뒤집힌 변수"
        t_line2 = t_line2 or WINNING_HOOKS["질서붕괴·반전"][0]

    # A/B/C 테스트용 썸네일 후보 2개 정규화 (서로 다른 심리 스위치)
    raw_alts = pkg.get("thumbnail_alts") or []
    default_alt_switches = ["기회·출구", "현장·대사"]
    thumb_alts = []
    if isinstance(raw_alts, list):
        for i_alt, alt in enumerate(raw_alts[:2]):
            if isinstance(alt, dict):
                sw = str(alt.get("switch") or default_alt_switches[i_alt]).strip()[:12]
                a_top = str(alt.get("top") or t_top).strip()[:8]
                a_l1 = str(alt.get("line1") or t_line1).strip()[:13]
                a_l2 = str(alt.get("line2") or WINNING_HOOKS[default_alt_switches[i_alt]][0]).strip()[:13]
                if a_l1 and a_l2:
                    thumb_alts.append({"switch": sw, "top": a_top, "line1": a_l1, "line2": a_l2})
    while len(thumb_alts) < 2:
        sw = default_alt_switches[len(thumb_alts)]
        thumb_alts.append(
            {
                "switch": sw,
                "top": t_top,
                "line1": t_line1[:13],
                "line2": WINNING_HOOKS[sw][0][:13],
            }
        )

    # 커뮤니티 투표 정규화
    raw_poll = pkg.get("community_poll") or {}
    poll_q = str(raw_poll.get("question") or "오늘 가장 체감되는 뉴스 이슈는 무엇인가요?").strip()[:60]
    poll_opts = [str(o).strip()[:28] for o in (raw_poll.get("options") or []) if str(o).strip()][:4]
    if len(poll_opts) < 2:
        poll_opts = ["환율·물가 부담", "금리·대출 이자", "증시·반도체 흐름", "부동산·정책 변화"]

    return {
        "title": str(pkg.get("title") or f"{TODAY_STR} 오늘의 핵심 뉴스").strip(),
        "description": str(pkg.get("description") or f"{TODAY_STR} 주요 6대 분야 뉴스 정리").strip(),
        "tags": pkg.get("tags") or ["오늘의뉴스", "경제뉴스", "미국증시", CHANNEL_NAME],
        "thumbnail_theme": thumb_theme,
        "thumbnail_switch": t_switch,
        "thumbnail_top": t_top,
        "thumbnail_line1": t_line1[:13],
        "thumbnail_line2": t_line2[:13],
        "thumbnail_alts": thumb_alts,
        "community_poll": {"question": poll_q, "options": poll_opts},
        "long_scenes": normalized_scenes,
        "shorts": {
            "category": sh_cat,
            "title": str(shorts.get("title") or f"{TODAY_STR} 핵심 뉴스 한눈에").strip(),
            "description": str(shorts.get("description") or "전체 내용은 풀버전에서 확인하세요.").strip(),
            "hook_text": sh_hook[:16],
            "emotion": sh_emotion,
            "narration": sh_narration,
            "my_line": re.sub(r"[*_#`]+", "", str(shorts.get("my_line") or "")).strip()[:55],
            "cards": sh_cards,
        },
    }


# ============================================================
# 6-2. 자동 검사 (숫자 · 분량 · 도입/엔딩 · 제목/썸네일 중복 · AI 팩트체크)
# ============================================================
LENGTH_RANGE = {
    "경제": (1350, 1950),
    "IT": (680, 1080),
    "국제": (680, 1080),
    "정치": (680, 1080),
    "사회": (680, 1080),
    "연예": (450, 750),
}
SHORTS_LENGTH_RANGE = (90, 210)
NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
BANNED_CLICHES = (
    "내 지갑 비상",
    "비상사태",
    "내 지갑 운명",
    "총정리",
    "긴급 점검",
    "코스피는 올랐는데",
    "주가는 올랐는데",
    "내 통장만",
    "내 계좌 왜 이래",
    "금리는 그대로인데 내 대출 이자가 오른 이유",
)
BANNED_ENDING_SIGNALS = (
    "내일 같이 볼",
    "오늘 준비한 소식은 여기까지",
    "여기까지야",
    "다음에 또 보자",
    "구독과 좋아요",
    "시청해 주셔서",
    "마무리할게",
)


def _korean_roots(text: str) -> set[str]:
    """제목-썸네일 중복 감지용 2글자 이상 핵심 단어 추출"""
    stop = {"진짜", "이유", "오늘", "뉴스", "핵심", "변수", "지금", "다시", "결국"}
    words = re.findall(r"[가-힣A-Za-z0-9]{2,}", str(text or ""))
    roots = set()
    for w in words:
        w_clean = re.sub(r"(은|는|이|가|을|를|도|만|에|의|로|으로|에서|부터|까지)$", "", w)
        if len(w_clean) >= 2 and w_clean not in stop:
            roots.add(w_clean[:2])
    return roots


def _script_texts(pkg: dict) -> list[tuple[str, str]]:
    def flat(v):
        if isinstance(v, str):
            return [v]
        if isinstance(v, dict):
            return [t for k, x in v.items() if k not in ("type", "symbol", "emotion", "category") for t in flat(x)]
        if isinstance(v, list):
            return [t for x in v for t in flat(x)]
        return []

    out = [("제목/썸네일", " / ".join(pkg[k] for k in ("title", "thumbnail_top", "thumbnail_line1", "thumbnail_line2")))]
    out.append(("설명", pkg["description"]))
    out += [(sc["category"], " / ".join(flat(sc))) for sc in pkg["long_scenes"]]
    out.append(("쇼츠", " / ".join(flat(pkg["shorts"]))))
    return out


def check_numbers(pkg: dict, sources: str) -> list[str]:
    """대본의 숫자가 헤드라인·시세·프로필에 있는지 대조 (반올림 및 영문 단위 환산 허용)"""
    allowed = [n.replace(",", "") for n in NUM_RE.findall(sources)]
    values = [float(n) for n in allowed]
    for num, unit in re.findall(r"(\d[\d,]*(?:\.\d+)?)\s?(billion|million|bn)\b", sources, re.I):
        scale = 100 if unit.lower() == "million" else 10
        values.append(round(float(num.replace(",", "")) * scale, 4))
    issues = []
    for where, text in _script_texts(pkg):
        for m in NUM_RE.finditer(text):
            token = m.group().rstrip(",").replace(",", "")
            value = float(token)
            unit = text[m.end():m.end() + 2].strip()
            if value <= 10 and "." not in token and not unit.startswith(("%", "퍼", "조", "억", "만", "천", "원", "배")):
                continue
            digits = len(token.split(".")[1]) if "." in token else 0
            if token in allowed or any(round(v, digits) == value or int(v) == value for v in values):
                continue
            issues.append(f"[{where}] 근거에 없는 숫자: {m.group()}{unit}")
    return list(dict.fromkeys(issues))


def check_rules(pkg: dict, market_data: str) -> list[str]:
    issues = [] if market_data else ["시세 조회 실패: 증시 흐름을 확인할 수 없음"]
    for sc in pkg["long_scenes"]:
        lo, hi = LENGTH_RANGE.get(sc["category"], (0, 10**6))
        if not lo <= len(sc["narration"]) <= hi:
            issues.append(f"[{sc['category']}] 분량 {len(sc['narration'])}자 (기준 {lo}~{hi}자)")
    missing = [c for c in CATEGORIES if c not in [sc["category"] for sc in pkg["long_scenes"]]]
    if missing:
        issues.append(f"빠진 장면: {', '.join(missing)}")

    # 쇼츠 15~20초 초압축 분량 체크
    sh_len = len(pkg["shorts"]["narration"])
    if not SHORTS_LENGTH_RANGE[0] <= sh_len <= SHORTS_LENGTH_RANGE[1]:
        issues.append(f"[쇼츠] 분량 {sh_len}자 (15~20초 기준 {SHORTS_LENGTH_RANGE[0]}~{SHORTS_LENGTH_RANGE[1]}자로 압축하세요)")

    # 0초 도입부 인사/소개 차단
    first_intro = pkg["long_scenes"][0]["narration"][:40]
    if re.search(r"안녕|핵심만팩트체크|알아볼게|정리해\s?볼게|자,\s?여러분", first_intro):
        issues.append(f"[도입부] 0초 금지 멘트 포함('{first_intro[:25]}...') -> 인사/예고 없이 통념 반박과 팩트로 바로 시작하세요")

    # 마지막 장면 엔딩 신호 차단 (뚝 끊기 유지)
    last_tail = f"{pkg['long_scenes'][-1]['narration'][-120:]} {pkg['long_scenes'][-1]['my_line']}"
    for sig in BANNED_ENDING_SIGNALS:
        if sig in last_tail:
            issues.append(f"[엔딩] 끝나는 신호('{sig}') 포함 -> 시청 이탈 방지를 위해 마무리 멘트 없이 뚝 끊으세요")

    # 제목·썸네일 금지 상투어 검사
    alt_str = " / ".join(f"{a['line1']} {a['line2']}" for a in pkg.get("thumbnail_alts", []))
    thumb_all = f"{pkg['title']} / {pkg['thumbnail_top']} / {pkg['thumbnail_line1']} / {pkg['thumbnail_line2']} / {alt_str} / {pkg['shorts']['title']} / {pkg['shorts']['hook_text']}"
    for bad in BANNED_CLICHES:
        if bad in thumb_all:
            issues.append(f"[제목/썸네일] 금지된 상투어 포함: '{bad}' -> 기사 속 구체적 사건·결과로 교체하세요")

    # 제목과 메인 썸네일 1·2줄 핵심 단어 중복 검사
    t_roots = _korean_roots(pkg["title"])
    th_roots = _korean_roots(f"{pkg['thumbnail_line1']} {pkg['thumbnail_line2']}")
    overlap = t_roots & th_roots
    if len(overlap) >= 2:
        issues.append(
            f"[제목/썸네일] 제목과 썸네일 문구가 겹칩니다({', '.join(sorted(overlap))}). "
            "제목의 단어를 반복하지 말고 사건 액기스 + 레고 블록으로 완전히 다르게 바꾸세요."
        )

    for where, text in _script_texts(pkg):
        hit = re.search(r"목표\s?주?가|매수\s?타이밍|매도\s?타이밍|추천\s?종목|수익\s?보장|지금\s?(사세요|사야|팔아야|담아)", text)
        if hit:
            issues.append(f"[{where}] 투자 권유로 보이는 표현: {hit.group()}")
    return issues


def check_with_ai(pkg: dict, sources: str) -> list[str]:
    script = "\n".join(f"[{w}] {t}" for w, t in _script_texts(pkg))
    prompt = f"""당신은 깐깐한 팩트체커입니다. 아래 [근거]만 사용해 [대본]을 검사하세요. 당신의 기억은 근거가 아닙니다.
영문 헤드라인을 한국어로 자연스럽게 번역·요약한 것은 정상입니다.
문제로 볼 것: 근거에 없는 사건·발언·원인 설명, 올랐다/내렸다 방향 오류, 사람·기관 혼동, 종목 추천이나 주가 전망 단정,
기사에 없는 '큰손 매도·급변·손절' 허위 사실, '내 한마디'에 프로필에 없는 개인 경험.
비유, 감상, 일반 용어 설명, 생활 대처 기준, 질문, 그리고 기사 방향에 맞는 썸네일 강조 카피("판도가 뒤집혔다", "지금이 분기점이다" 등)는 문제가 아닙니다.
JSON으로만 답하세요: {{"issues": ["[장면] 문제 문장 - 이유"]}}

[근거]
{sources}

[대본]
{script}"""
    try:
        config = types.GenerateContentConfig(response_mime_type="application/json", temperature=0.0)
        res = generate_content_with_fallback(model=PRIMARY_TEXT_MODEL, contents=prompt, config=config)
        found = extract_json(res.text).get("issues")
        if not isinstance(found, list):
            raise ValueError("issues 항목 없음")
        return [str(x)[:200] for x in found]
    except Exception as e:
        return [f"AI 검사를 실행하지 못함: {str(e)[:100]}"]


def generate_checked_package(news_data: dict) -> tuple[dict, list[str]]:
    market = fetch_market_data()
    headlines = "\n".join(f"- {r['title']}" for rows in news_data.values() for r in rows)
    sources = f"{headlines}\n{market}\n[프로필]\n{MY_PROFILE}\n[오늘] {TODAY_STR}"
    best, feedback = None, ""
    for attempt in range(2):
        try:
            pkg = generate_story_package(news_data, market, feedback)
        except Exception:
            if best:
                break
            raise
        issues = check_rules(pkg, market) + check_numbers(pkg, sources) + check_with_ai(pkg, sources)
        print(f"[자동 검사 {attempt + 1}차] 문제 {len(issues)}건")
        if best is None or len(issues) < len(best[1]):
            best = (pkg, issues)
        if not issues:
            break
        feedback = "\n".join(issues[:30])
    return best


# ============================================================
# 7. ElevenLabs TTS 생성 + 1.15배속 변환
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
# 8. 크림 인포그래픽 카드 렌더링 엔진 (초굵은 폰트 + 로컬 40장 그림)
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


def themed_canvas(width: int, height: int, category: str) -> Image.Image:
    theme = THEMES.get(category)
    base = get_cream_canvas(width, height)
    if not theme:
        return base
    return Image.blend(base, Image.new("RGBA", base.size, theme["bg"] + (255,)), 0.75)


def _white_card(img, box, outline=CARD_BORDER, width=3):
    _draw_shadow_card(img, box, radius=28, fill=(255, 255, 255, 255), outline=outline + (255,), outline_width=width)
    return ImageDraw.Draw(img)


def _draw_steps_variant(img, spec, style):
    """코너별 단계 카드: stairs(계단), timeline(흐름선), rows(가로줄). 1920x1080 좌표"""
    draw = ImageDraw.Draw(img)
    ink = INK_DARK + (255,)
    _draw_centered_text(draw, (120, 122, 1800, 220), spec["title"], load_korean_font(68), ink)
    items = spec["items"]
    illusts = spec.get("illusts") or []
    reveal = spec.get("reveal", len(items))
    for i, text in enumerate(items[:reveal]):
        accent = ACCENT_ORANGE if i + 1 == reveal else ACCENT_GREEN
        if style == "stairs":
            box = (140 + i * 560, 470 - i * 110, 650 + i * 560, 860)
            pic = (box[0] + 40, box[1] + 90, box[2] - 40, box[1] + 260)
            label = (box[0] + 30, box[3] - 150, box[2] - 30, box[3] - 20)
            num = (box[0] + 62, box[1] + 56)
        elif style == "timeline":
            x = 140 + i * 560
            if i:
                draw.line([(x - 70, 340), (x + 130, 340)], fill=ACCENT_GREEN + (255,), width=14)
                draw.polygon([(x + 150, 340), (x + 118, 316), (x + 118, 364)], fill=ACCENT_GREEN + (255,))
            box = (x, 440, x + 510, 860)
            pic = (x + 180, 250, x + 340, 420)
            label = (x + 30, 530, x + 480, 830)
            num = (x + 60, 500)
        else:
            y = 260 + i * 205
            box = (160, y, 1760, y + 180)
            pic = (290, y + 12, 500, y + 168)
            label = (520, y + 10, 1720, y + 170)
            num = (225, y + 90)
        draw = _white_card(img, box, outline=accent, width=5 if i + 1 == reveal else 3)
        cx, cy = num
        draw.ellipse((cx - 36, cy - 36, cx + 36, cy + 36), fill=accent + (255,))
        _draw_centered_text(draw, (cx - 36, cy - 36, cx + 36, cy + 36), str(i + 1), load_korean_font(44), (255, 255, 255, 255))
        path = illusts[i] if i < len(illusts) else None
        if path and os.path.exists(path):
            art = Image.open(path).convert("RGBA")
            art.thumbnail((pic[2] - pic[0], pic[3] - pic[1]), RESAMPLE)
            img.alpha_composite(art, ((pic[0] + pic[2] - art.width) // 2, (pic[1] + pic[3] - art.height) // 2))
            draw = ImageDraw.Draw(img)
        _draw_wrapped_centered(draw, label, text, load_korean_font(48), ink, max_lines=3)


def _draw_ring_compare(img, spec):
    """정치 코너: 좌우가 사선으로 맞붙는 대결 화면"""
    draw = ImageDraw.Draw(img)
    _draw_centered_text(draw, (120, 128, 1800, 224), spec["title"], load_korean_font(68), INK_DARK + (255,))
    draw.polygon([(120, 270), (1010, 270), (870, 850), (120, 850)], fill=ACCENT_GREEN + (255,))
    draw.polygon([(1050, 270), (1800, 270), (1800, 850), (910, 850)], fill=ACCENT_ORANGE + (255,))
    white = (255, 255, 255, 255)
    for label, text, x0, x1 in ((spec["left_label"], spec["left_text"], 160, 850), (spec["right_label"], spec["right_text"], 1070, 1760)):
        _draw_centered_text(draw, (x0, 310, x1, 400), label, load_korean_font(48), white)
        _draw_wrapped_centered(draw, (x0, 420, x1, 800), text, load_korean_font(64), white, line_gap=20)
    _draw_vector_symbol_badge(draw, 960, 560, 80, "VS")


def _draw_speech_twist(img, spec):
    """연예·사회 코너: 말풍선"""
    draw = _white_card(img, (260, 160, 1660, 450), width=4)
    draw.polygon([(420, 448), (520, 448), (400, 530)], fill=(255, 255, 255, 255))
    _draw_wrapped_centered(draw, (300, 180, 1620, 430), spec["top_text"], load_korean_font(72), INK_DARK + (255,), max_lines=2)
    _draw_wrapped_centered(draw, (140, 540, 1780, 850), spec["bottom_text"], load_korean_font(100), ACCENT_ORANGE + (255,), max_lines=2)


def _draw_my_card(mode, scene_idx, category, text, char_img):
    """내 한마디: 캐릭터를 크게, 문장은 말풍선에"""
    w, h = (1920, 1080) if mode == "long" else (1080, 1920)
    img = themed_canvas(w, h, category)
    draw = ImageDraw.Draw(img)
    box = (700, 200, 1840, 830) if mode == "long" else (70, 290, 1010, 800)
    draw = _white_card(img, box, outline=ACCENT_ORANGE, width=6)
    _draw_centered_text(draw, (box[0], box[1] + 30, box[2], box[1] + 110), "내 한마디", load_korean_font(46), ACCENT_ORANGE + (255,))
    _draw_wrapped_centered(draw, (box[0] + 50, box[1] + 130, box[2] - 50, box[3] - 30), text, load_korean_font(64), INK_DARK + (255,), line_gap=22, max_lines=5)
    ci = char_img.copy()
    if mode == "long":
        ci.thumbnail((600, 700), RESAMPLE)
        img.alpha_composite(ci, (370 - ci.width // 2, 930 - ci.height))
    else:
        ci.thumbnail((440, 440), RESAMPLE)
        img.alpha_composite(ci, (540 - ci.width // 2, 1250 - ci.height))
    _draw_top_chrome(img, scene_idx, category, mode=mode)
    return img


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


def _draw_wrapped_centered(draw, box, text, font, fill, line_gap=16, max_lines=3, stroke_width=0, stroke_fill=None):
    x0, y0, x1, y1 = box
    sf = stroke_fill if stroke_fill is not None else fill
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
        draw.text((tx, cy - bb[1]), ln, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=sf)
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
        _draw_centered_text(draw, (cx - r, cy - r, cx + r, cy + r), "VS", vf, (255, 255, 255, 255), stroke_width=0)


def _draw_top_chrome(img: Image.Image, scene_idx: int, category: str, mode: str):
    w, _ = img.size
    draw = ImageDraw.Draw(img)
    if mode == "long":
        pill_f = load_korean_font(32)
        badge_txt = f"{scene_idx}  {THEMES.get(category, {}).get('corner', category)}"
        bb = draw.textbbox((0, 0), badge_txt, font=pill_f)
        pw = max(168, (bb[2] - bb[0]) + 54)
        draw.rounded_rectangle([(60, 44), (60 + pw, 104)], radius=30, fill=(ACCENT_GREEN[0], ACCENT_GREEN[1], ACCENT_GREEN[2], 255))
        _draw_centered_text(draw, (60, 44, 60 + pw, 104), badge_txt, pill_f, (255, 255, 255, 255), stroke_width=0)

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
        _draw_centered_text(draw, (x0, 170, x0 + pw, 242), badge_txt, pill_f, (255, 255, 255, 255), stroke_width=0)


def _draw_pill_subtitle(img: Image.Image, text: str, mode: str):
    clean = " ".join(str(text or "").split())
    if not clean:
        return
    w, h = img.size
    draw = ImageDraw.Draw(img)
    if mode == "long":
        sf = load_korean_font(52)
        lines = wrap_text(draw, clean, sf, 1180, stroke_width=0)
        if len(lines) > 1:
            sf = load_korean_font(44)
            lines = wrap_text(draw, clean, sf, 1180, stroke_width=0)[:2]
        sizes = [(ln, draw.textbbox((0, 0), ln, font=sf, stroke_width=0)) for ln in lines]
        pad_x, pad_y = 44, 20
        box_w = max(bb[2] - bb[0] for _, bb in sizes) + pad_x * 2
        box_h = sum(bb[3] - bb[1] for _, bb in sizes) + max(len(sizes) - 1, 0) * 12 + pad_y * 2
        x0 = (w - box_w) // 2
        y1 = h - 38
        y0 = y1 - box_h
        draw.rounded_rectangle([(x0, y0), (x0 + box_w, y1)], radius=28, fill=(18, 20, 24, 245))
        cy = y0 + pad_y
        for ln, bb in sizes:
            lw = bb[2] - bb[0]
            draw.text((x0 + (box_w - lw) // 2 - bb[0], cy - bb[1]), ln, font=sf, fill=(255, 255, 255, 255), stroke_width=0, stroke_fill=(255, 255, 255, 255))
            cy += (bb[3] - bb[1]) + 12
    else:
        sf = load_korean_font(64)
        lines = wrap_text(draw, clean, sf, w - 240, stroke_width=0)
        if len(lines) > 2:
            sf = load_korean_font(54)
            lines = wrap_text(draw, clean, sf, w - 240, stroke_width=0)[:3]
        sizes = [(ln, draw.textbbox((0, 0), ln, font=sf, stroke_width=0)) for ln in lines]
        pad_x, pad_y = 38, 22
        box_w = max(bb[2] - bb[0] for _, bb in sizes) + pad_x * 2
        box_h = sum(bb[3] - bb[1] for _, bb in sizes) + max(len(sizes) - 1, 0) * 14 + pad_y * 2
        x0 = (w - box_w) // 2
        y1 = 1500
        y0 = y1 - box_h
        draw.rounded_rectangle([(x0, y0), (x0 + box_w, y1)], radius=28, fill=(18, 20, 24, 245))
        cy = y0 + pad_y
        for ln, bb in sizes:
            lw = bb[2] - bb[0]
            draw.text((x0 + (box_w - lw) // 2 - bb[0], cy - bb[1]), ln, font=sf, fill=(255, 255, 255, 255), stroke_width=0, stroke_fill=(255, 255, 255, 255))
            cy += (bb[3] - bb[1]) + 14


def _render_card_long(
    spec: dict,
    scene_idx: int,
    category: str,
    char_img_info: tuple[Image.Image, tuple[int, int]] | None = None,
) -> Image.Image:
    w, h = 1920, 1080
    ctype = spec["type"]
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    if ctype == "opening":
        draw.ellipse((110, 220, 770, 880), fill=(244, 233, 212, 255))
        if char_img_info is not None:
            ci, pos = char_img_info
            img.alpha_composite(ci, pos)
            draw = ImageDraw.Draw(img)

        eyebrow_f = load_korean_font(38)
        draw.text((840, 286), f"오늘의 {category} 핵심 팩트체크", font=eyebrow_f, fill=(ACCENT_ORANGE[0], ACCENT_ORANGE[1], ACCENT_ORANGE[2], 255), stroke_width=0, stroke_fill=(ACCENT_ORANGE[0], ACCENT_ORANGE[1], ACCENT_ORANGE[2], 255))

        title_f = load_korean_font(86)
        t_lines = wrap_text(draw, spec["title"], title_f, 960, stroke_width=0)
        if len(t_lines) > 3:
            title_f = load_korean_font(70)
            t_lines = wrap_text(draw, spec["title"], title_f, 960, stroke_width=0)[:3]
        ty = 360
        for ln in t_lines:
            draw.text((840, ty), ln, font=title_f, fill=(INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), stroke_width=0, stroke_fill=(INK_DARK[0], INK_DARK[1], INK_DARK[2], 255))
            bb = draw.textbbox((0, 0), ln, font=title_f, stroke_width=0)
            ty += (bb[3] - bb[1]) + 24

        draw.rounded_rectangle([(840, ty + 18), (1000, ty + 30)], radius=6, fill=(ACCENT_GREEN[0], ACCENT_GREEN[1], ACCENT_GREEN[2], 255))

    elif ctype == "steps" and THEMES.get(category, {}).get("steps", "columns") != "columns":
        _draw_steps_variant(img, spec, THEMES[category]["steps"])

    elif ctype == "compare" and category == "정치":
        _draw_ring_compare(img, spec)

    elif ctype == "twist" and category in ("연예", "사회"):
        _draw_speech_twist(img, spec)

    elif ctype == "twist":
        top_f = load_korean_font(74)
        bot_f = load_korean_font(94)
        _draw_wrapped_centered(draw, (120, 210, 1800, 470), spec["top_text"], top_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), line_gap=20, max_lines=2, stroke_width=0)
        draw.rounded_rectangle([(880, 488), (1040, 500)], radius=6, fill=(CARD_BORDER[0], CARD_BORDER[1], CARD_BORDER[2], 255))
        _draw_wrapped_centered(draw, (100, 520, 1820, 825), spec["bottom_text"], bot_f, (ACCENT_ORANGE[0], ACCENT_ORANGE[1], ACCENT_ORANGE[2], 255), line_gap=22, max_lines=2, stroke_width=0)

    elif ctype == "steps":
        title_f = load_korean_font(66)
        _draw_centered_text(draw, (120, 122, 1800, 220), spec["title"], title_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), stroke_width=0)

        items = spec["items"]
        illusts = spec.get("illusts") or []
        reveal = spec.get("reveal", len(items))
        n_total = len(items)
        card_w = 536 if n_total == 3 else 750
        gap = 38
        total_w = card_w * n_total + gap * (n_total - 1)
        start_x = (w - total_w) // 2
        cy0, cy1 = 260, 860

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

            bcx = (cx0 + cx1) // 2
            bcy = cy0 + 58
            draw.ellipse((bcx - 36, bcy - 36, bcx + 36, bcy + 36), fill=(accent_c[0], accent_c[1], accent_c[2], 255))
            _draw_centered_text(draw, (bcx - 36, bcy - 36, bcx + 36, bcy + 36), str(i + 1), num_f, (255, 255, 255, 255), stroke_width=0)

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

            txt_color = (ACCENT_ORANGE[0], ACCENT_ORANGE[1], ACCENT_ORANGE[2], 255) if is_active else (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255)
            if has_illust:
                _draw_wrapped_centered(draw, (cx0 + 30, cy0 + 402, cx1 - 30, cy1 - 24), items[i], body_f, txt_color, line_gap=14, max_lines=3, stroke_width=0)
            else:
                _draw_wrapped_centered(draw, (cx0 + 30, cy0 + 140, cx1 - 30, cy1 - 36), items[i], load_korean_font(50), txt_color, line_gap=18, max_lines=4, stroke_width=0)

    elif ctype == "compare":
        title_f = load_korean_font(64)
        _draw_centered_text(draw, (120, 128, 1800, 224), spec["title"], title_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), stroke_width=0)

        left_box = (120, 276, 888, 836)
        right_box = (1032, 276, 1800, 836)

        _draw_shadow_card(img, left_box, radius=30, fill=(255, 255, 255, 255), outline=(CARD_BORDER[0], CARD_BORDER[1], CARD_BORDER[2], 255), outline_width=3)
        _draw_shadow_card(img, right_box, radius=30, fill=(ACCENT_ORANGE[0], ACCENT_ORANGE[1], ACCENT_ORANGE[2], 255), outline=None)
        draw = ImageDraw.Draw(img)

        lbl_f = load_korean_font(38)
        txt_f = load_korean_font(58)

        draw.rounded_rectangle([(340, 328), (668, 396)], radius=34, fill=(238, 230, 214, 255))
        _draw_centered_text(draw, (340, 328, 668, 396), spec["left_label"], lbl_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), stroke_width=0)
        _draw_wrapped_centered(draw, (170, 428, 838, 780), spec["left_text"], txt_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), line_gap=20, max_lines=3, stroke_width=0)

        draw.rounded_rectangle([(1252, 328), (1580, 396)], radius=34, fill=(ACCENT_ORANGE_DARK[0], ACCENT_ORANGE_DARK[1], ACCENT_ORANGE_DARK[2], 255))
        _draw_centered_text(draw, (1252, 328, 1580, 396), spec["right_label"], lbl_f, (255, 255, 255, 255), stroke_width=0)
        _draw_wrapped_centered(draw, (1082, 428, 1750, 780), spec["right_text"], txt_f, (255, 255, 255, 255), line_gap=20, max_lines=3, stroke_width=0)

        _draw_vector_symbol_badge(draw, 960, 556, 58, spec.get("symbol", "VS"))

    elif ctype == "stat":
        card_box = (200, 192, 1720, 842)
        _draw_shadow_card(img, card_box, radius=36, fill=(255, 255, 255, 255), outline=(CARD_BORDER[0], CARD_BORDER[1], CARD_BORDER[2], 255), outline_width=4)
        draw = ImageDraw.Draw(img)

        eye_f = load_korean_font(46)
        _draw_centered_text(draw, (260, 244, 1660, 318), spec["eyebrow"], eye_f, (INK_MUTED[0], INK_MUTED[1], INK_MUTED[2], 255), stroke_width=0)

        big_text = spec["big_text"]
        big_f = load_korean_font(176)
        for fsize in (184, 160, 140, 120, 100, 82):
            cand = load_korean_font(fsize)
            if draw.textbbox((0, 0), big_text, font=cand, stroke_width=0)[2] <= 1360:
                big_f = cand
                break
        _draw_centered_text(draw, (240, 336, 1680, 622), big_text, big_f, (ACCENT_GREEN[0], ACCENT_GREEN[1], ACCENT_GREEN[2], 255), stroke_width=0)

        draw.rounded_rectangle([(870, 646), (1050, 656)], radius=5, fill=(ACCENT_ORANGE[0], ACCENT_ORANGE[1], ACCENT_ORANGE[2], 255))
        cap_f = load_korean_font(54)
        _draw_wrapped_centered(draw, (260, 676, 1660, 814), spec["caption"], cap_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), line_gap=16, max_lines=2, stroke_width=0)

    elif ctype == "check":
        title_f = load_korean_font(64)
        _draw_centered_text(draw, (120, 128, 1800, 224), spec["title"], title_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), stroke_width=0)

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
            it_lines = wrap_text(draw, it, item_f, 1340, stroke_width=0)[:2]
            ty = ry0 + (row_h - sum(draw.textbbox((0, 0), ln, font=item_f, stroke_width=0)[3] - draw.textbbox((0, 0), ln, font=item_f, stroke_width=0)[1] for ln in it_lines) - (len(it_lines) - 1) * 10) // 2
            for ln in it_lines:
                bb = draw.textbbox((0, 0), ln, font=item_f, stroke_width=0)
                draw.text((344, ty - bb[1]), ln, font=item_f, fill=(INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), stroke_width=0, stroke_fill=(INK_DARK[0], INK_DARK[1], INK_DARK[2], 255))
                ty += (bb[3] - bb[1]) + 10

    canvas = themed_canvas(w, h, category)
    if ctype == "opening":
        canvas.alpha_composite(img)
    else:
        right = THEMES.get(category, {}).get("side") == "right"
        content = img.crop((100, 110, 1820, 880)).resize((1540, 689), RESAMPLE)
        canvas.alpha_composite(content, (40 if right else 340, 170))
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
    img = themed_canvas(w, h, category)
    _draw_top_chrome(img, 1, category, mode="shorts")
    draw = ImageDraw.Draw(img)
    ctype = spec["type"]

    if ctype == "opening":
        title_f = load_korean_font(82)
        _draw_wrapped_centered(draw, (64, 270, w - 64, 560), spec["title"], title_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), line_gap=22, max_lines=3, stroke_width=0)
        draw.ellipse((260, 590, w - 260, 1150), fill=(244, 233, 212, 255))
        if char_img_info is not None:
            ci, pos = char_img_info
            img.alpha_composite(ci, pos)

    elif ctype == "twist":
        top_f = load_korean_font(68)
        bot_f = load_korean_font(88)
        _draw_wrapped_centered(draw, (70, 300, w - 70, 640), spec["top_text"], top_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), line_gap=22, max_lines=3, stroke_width=0)
        draw.rounded_rectangle([(450, 680), (630, 694)], radius=7, fill=(CARD_BORDER[0], CARD_BORDER[1], CARD_BORDER[2], 255))
        _draw_wrapped_centered(draw, (70, 730, w - 70, 1140), spec["bottom_text"], bot_f, (ACCENT_ORANGE[0], ACCENT_ORANGE[1], ACCENT_ORANGE[2], 255), line_gap=24, max_lines=3, stroke_width=0)

    elif ctype == "compare":
        title_f = load_korean_font(62)
        _draw_centered_text(draw, (70, 262, w - 70, 352), spec["title"], title_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), stroke_width=0)
        top_box = (72, 375, w - 72, 735)
        bot_box = (72, 785, w - 72, 1145)
        _draw_shadow_card(img, top_box, radius=30, fill=(255, 255, 255, 255), outline=(CARD_BORDER[0], CARD_BORDER[1], CARD_BORDER[2], 255), outline_width=3)
        _draw_shadow_card(img, bot_box, radius=30, fill=(ACCENT_ORANGE[0], ACCENT_ORANGE[1], ACCENT_ORANGE[2], 255), outline=None)
        draw = ImageDraw.Draw(img)

        lbl_f = load_korean_font(38)
        txt_f = load_korean_font(58)
        draw.rounded_rectangle([(340, 400), (w - 340, 464)], radius=32, fill=(238, 230, 214, 255))
        _draw_centered_text(draw, (340, 400, w - 340, 464), spec["left_label"], lbl_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), stroke_width=0)
        _draw_wrapped_centered(draw, (110, 484, w - 110, 715), spec["left_text"], txt_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), line_gap=18, max_lines=3, stroke_width=0)

        draw.rounded_rectangle([(340, 810), (w - 340, 874)], radius=32, fill=(ACCENT_ORANGE_DARK[0], ACCENT_ORANGE_DARK[1], ACCENT_ORANGE_DARK[2], 255))
        _draw_centered_text(draw, (340, 810, w - 340, 874), spec["right_label"], lbl_f, (255, 255, 255, 255), stroke_width=0)
        _draw_wrapped_centered(draw, (110, 894, w - 110, 1125), spec["right_text"], txt_f, (255, 255, 255, 255), line_gap=18, max_lines=3, stroke_width=0)
        _draw_vector_symbol_badge(draw, w // 2, 760, 48, spec.get("symbol", "VS"))

    elif ctype == "stat":
        _draw_shadow_card(img, (72, 290, w - 72, 1140), radius=36, fill=(255, 255, 255, 255), outline=(CARD_BORDER[0], CARD_BORDER[1], CARD_BORDER[2], 255), outline_width=4)
        draw = ImageDraw.Draw(img)
        eye_f = load_korean_font(46)
        _draw_wrapped_centered(draw, (110, 340, w - 110, 470), spec["eyebrow"], eye_f, (INK_MUTED[0], INK_MUTED[1], INK_MUTED[2], 255), max_lines=2, stroke_width=0)
        big_f = load_korean_font(148)
        for fsize in (156, 132, 112, 92, 74):
            cand = load_korean_font(fsize)
            if draw.textbbox((0, 0), spec["big_text"], font=cand, stroke_width=0)[2] <= w - 220:
                big_f = cand
                break
        _draw_centered_text(draw, (100, 500, w - 100, 830), spec["big_text"], big_f, (ACCENT_GREEN[0], ACCENT_GREEN[1], ACCENT_GREEN[2], 255), stroke_width=0)
        cap_f = load_korean_font(52)
        _draw_wrapped_centered(draw, (110, 870, w - 110, 1100), spec["caption"], cap_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), max_lines=3, stroke_width=0)

    else:
        title_f = load_korean_font(62)
        _draw_centered_text(draw, (70, 265, w - 70, 365), spec.get("title", "핵심 정리"), title_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), stroke_width=0)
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
                _draw_centered_text(draw, (118, (ry0 + ry1) // 2 - 36, 190, (ry0 + ry1) // 2 + 36), str(i + 1), num_f, (255, 255, 255, 255), stroke_width=0)
            else:
                _draw_vector_check_badge(draw, 154, (ry0 + ry1) // 2, r=34, bg_rgb=ACCENT_GREEN)
            _draw_wrapped_centered(draw, (224, ry0 + 24, w - 110, ry1 - 24), it, item_f, (INK_DARK[0], INK_DARK[1], INK_DARK[2], 255), line_gap=16, max_lines=3, stroke_width=0)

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
    my_line: str = "",
    my_start: int | None = None,
) -> tuple[dict[tuple[int, bool], str], list[int]]:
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

    right = THEMES.get(category, {}).get("side") == "right"
    mini_map = {}
    for is_open, (ci, _) in char_map.items():
        mini = ci.copy()
        mini.thumbnail((320, 430) if mode == "long" else (260, 260), RESAMPLE)
        mw, mh = mini.size
        lift = 4 if is_open else 0
        if mode == "long":
            mini_map[is_open] = (mini, ((1740 if right else 180) - mw // 2, 1050 - mh - lift))
        else:
            mini_map[is_open] = (mini, ((850 if right else 230) - mw // 2, 1295 - mh - lift))

    def build(slide, is_open):
        if slide == "my":
            return _draw_my_card(mode, scene_idx, category, my_line, char_map[is_open][0])
        spec = deck[slide]
        char = char_map[is_open] if slide == 0 else mini_map[is_open]
        if mode == "long":
            return _render_card_long(spec, scene_idx, category, char)
        if slide == 0:
            return _render_card_shorts(spec, category, char)
        card = _render_card_shorts(spec, category, None)
        frame = themed_canvas(1080, 1920, category)
        frame.alpha_composite(card.crop((0, 250, 1080, 1160)).resize((918, 774), RESAMPLE), (81, 260))
        _draw_top_chrome(frame, 1, category, mode="shorts")
        frame.alpha_composite(*char)
        return frame

    news_n = my_start if (my_line and my_start) else n_sub
    opening_cut = max(1, int(round(news_n * 0.18))) if news_n >= 4 else 1
    opening_cut = min(opening_cut, 2)
    remain_subs = max(1, news_n - opening_cut)

    cache = {}
    frame_paths = {}
    slide_of_sub = []
    for sub_idx, sub_text in enumerate(sub_chunks):
        if my_line and sub_idx >= news_n:
            slide = "my"
        elif sub_idx < opening_cut:
            slide = 0
        else:
            slide = 1 + min(n_cards - 1, int((sub_idx - opening_cut) * n_cards / remain_subs))
        slide_of_sub.append(slide)
        for is_open in (False, True):
            if (slide, is_open) not in cache:
                cache[(slide, is_open)] = build(slide, is_open)
            frame = cache[(slide, is_open)].copy()
            _draw_pill_subtitle(frame, sub_text, mode=mode)
            out_path = f"{out_prefix}_f_{sub_idx}_{1 if is_open else 0}.jpg"
            frame.convert("RGB").save(out_path, format="JPEG", quality=92)
            frame_paths[(sub_idx, is_open)] = out_path

    return frame_paths, slide_of_sub


# ============================================================
# 9. 고대비 4레이아웃 x 4컬러 썸네일 엔진 (레고 조립 A/B/C 3종 생성)
# ============================================================
def _create_themed_thumb_bg(width: int, height: int, theme_key: str) -> Image.Image:
    t = THUMB_THEMES.get(theme_key, THUMB_THEMES["crisis"])
    gw, gh = (64, 36) if width >= height else (36, 64)
    grad = Image.new("RGB", (gw, gh))
    px = grad.load()
    for y in range(gh):
        dy = (y / max(gh - 1, 1) - 0.35) * 1.45
        for x in range(gw):
            dx = (x / max(gw - 1, 1) - 0.72) * 1.35
            dist = min(1.0, math.sqrt(dx * dx + dy * dy))
            px[x, y] = _lerp_color(t["center"], t["edge"], dist ** 1.12)
    bg = grad.resize((width, height), resample=Image.BICUBIC).convert("RGBA")

    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    for i in range(-height, width + height, 110):
        od.line([(i, 0), (i + height // 2, height)], fill=(255, 255, 255, 14), width=2)
    return Image.alpha_composite(bg, overlay)


def _paste_icon_emblem(img: Image.Image, icon_path: str | None, cx: int, cy: int, radius: int, ring_rgb: tuple[int, int, int]):
    if not icon_path or not os.path.exists(icon_path):
        return
    try:
        pad = 30
        sh_size = (radius * 2 + pad * 2, radius * 2 + pad * 2)
        sh = Image.new("RGBA", sh_size, (0, 0, 0, 0))
        sd = ImageDraw.Draw(sh)
        sd.ellipse((pad, pad, pad + radius * 2, pad + radius * 2), fill=(0, 0, 0, 175))
        sh = sh.filter(ImageFilter.GaussianBlur(14))
        img.alpha_composite(sh, (cx - radius - pad, cy - radius - pad + 10))

        draw = ImageDraw.Draw(img)
        draw.ellipse(
            (cx - radius - 10, cy - radius - 10, cx + radius + 10, cy + radius + 10),
            fill=(ring_rgb[0], ring_rgb[1], ring_rgb[2], 255),
        )
        draw.ellipse(
            (cx - radius, cy - radius, cx + radius, cy + radius),
            fill=(255, 255, 255, 255),
        )

        art = Image.open(icon_path).convert("RGBA")
        inner_max = int(radius * 1.54)
        art.thumbnail((inner_max, inner_max), RESAMPLE)
        img.alpha_composite(art, (cx - art.width // 2, cy - art.height // 2))
    except Exception as e:
        print(f"[경고] 썸네일 아이콘 엠블럼 합성 건너뜀: {e}")


def _fit_single_line(draw: ImageDraw.ImageDraw, text: str, max_w: int, max_size: int = 166, min_size: int = 72):
    clean = " ".join(str(text or "").split())
    for fsize in range(max_size, min_size - 1, -4):
        sw = max(10, fsize // 8)
        font = load_korean_font(fsize)
        bb = draw.textbbox((0, 0), clean, font=font, stroke_width=sw)
        tw = bb[2] - bb[0]
        th = bb[3] - bb[1]
        if tw <= max_w:
            return font, sw, tw, th, bb
    font = load_korean_font(min_size)
    sw = max(9, min_size // 8)
    bb = draw.textbbox((0, 0), clean, font=font, stroke_width=sw)
    return font, sw, bb[2] - bb[0], bb[3] - bb[1], bb


def _draw_stroked_text(draw, x, y, text, font, fill, sw, shadow=(7, 9)):
    draw.text((x + shadow[0], y + shadow[1]), text, font=font, fill=(0, 0, 0, 235), stroke_width=sw, stroke_fill=(0, 0, 0, 235))
    draw.text((x, y), text, font=font, fill=fill, stroke_width=sw, stroke_fill=(0, 0, 0, 255))


def make_thumbnail(
    top_text: str,
    line1_text: str,
    line2_text: str,
    out_path: str,
    theme_key: str = "crisis",
    match_hint: str = "",
    layout_key: str | None = None,
) -> tuple[str, str]:
    w, h = 1280, 720
    t = THUMB_THEMES.get(theme_key, THUMB_THEMES["crisis"])
    if layout_key not in THUMB_LAYOUTS:
        idx = (datetime.now(KST).timetuple().tm_yday + datetime.now(KST).hour // 6) % len(THUMB_LAYOUTS)
        layout_key = THUMB_LAYOUTS[idx]

    img = _create_themed_thumb_bg(w, h, theme_key)
    icon_path = pick_local_illustration(f"{match_hint} {line1_text} {line2_text}", "경제")
    draw = ImageDraw.Draw(img)

    if layout_key == "split_right":
        # 1) 좌→우 시선: 좌측 초대형 2줄 + 우측 사선 컬러 패널 위 아이콘
        draw.polygon([(830, 0), (w, 0), (w, h), (740, h)], fill=(t["badge"][0], t["badge"][1], t["badge"][2], 235))
        _paste_icon_emblem(img, icon_path, cx=1030, cy=335, radius=168, ring_rgb=(255, 255, 255))
        draw = ImageDraw.Draw(img)

        if top_text and top_text.strip():
            tf = load_korean_font(60)
            t_clean = top_text.strip()
            tbb = draw.textbbox((0, 0), t_clean, font=tf)
            pw = min(680, (tbb[2] - tbb[0]) + 64)
            ph = (tbb[3] - tbb[1]) + 34
            draw.rounded_rectangle([(56, 54), (56 + pw, 54 + ph)], radius=18, fill=(255, 255, 255, 250))
            _draw_centered_text(draw, (56, 54, 56 + pw, 54 + ph), t_clean, tf, (14, 16, 22, 255))

        f1, sw1, _, h1, bb1 = _fit_single_line(draw, line1_text, max_w=700, max_size=142, min_size=68)
        f2, sw2, _, h2, bb2 = _fit_single_line(draw, line2_text, max_w=700, max_size=152, min_size=68)
        y1 = 235
        y2 = y1 + h1 + 36
        _draw_stroked_text(draw, 56 - bb1[0], y1 - bb1[1], line1_text, f1, t["line1"] + (255,), sw1)
        _draw_stroked_text(draw, 56 - bb2[0], y2 - bb2[1], line2_text, f2, t["line2"] + (255,), sw2)

    elif layout_key == "top_banner":
        # 2) 상단 전체 경고 배너 + 좌측 초대형 2줄 + 우측 아이콘
        banner_h = 136
        draw.rectangle([(0, 0), (w, banner_h)], fill=t["badge"] + (255,))
        b_txt = (top_text or "핵심 이슈").strip()
        _draw_centered_text(draw, (40, 0, w - 40, banner_h), b_txt, load_korean_font(76), (255, 255, 255, 255))

        _paste_icon_emblem(img, icon_path, cx=1050, cy=410, radius=158, ring_rgb=(255, 255, 255))
        draw = ImageDraw.Draw(img)

        f1, sw1, _, h1, bb1 = _fit_single_line(draw, line1_text, max_w=780, max_size=146, min_size=70)
        f2, sw2, _, h2, bb2 = _fit_single_line(draw, line2_text, max_w=780, max_size=156, min_size=70)
        y1 = 220
        y2 = y1 + h1 + 38
        _draw_stroked_text(draw, 60 - bb1[0], y1 - bb1[1], line1_text, f1, t["line1"] + (255,), sw1)
        _draw_stroked_text(draw, 60 - bb2[0], y2 - bb2[1], line2_text, f2, t["line2"] + (255,), sw2)

    elif layout_key == "quote_slash":
        # 3) 속보 매거진 스타일: 좌상단 대형 강조바 + 우상단 아이콘 + 하단 강조 박스 2줄
        draw.rectangle([(56, 56), (78, 196)], fill=t["line2"] + (255,))
        if top_text and top_text.strip():
            draw.text((106, 78), top_text.strip(), font=load_korean_font(76), fill=t["line2"] + (255,))

        _paste_icon_emblem(img, icon_path, cx=1065, cy=180, radius=134, ring_rgb=t["line2"])
        draw = ImageDraw.Draw(img)

        f1, sw1, w1, h1, bb1 = _fit_single_line(draw, line1_text, max_w=w - 110, max_size=152, min_size=72)
        f2, sw2, w2, h2, bb2 = _fit_single_line(draw, line2_text, max_w=w - 110, max_size=162, min_size=72)
        y2 = h - 94 - h2
        y1 = y2 - 28 - h1

        pad_x, pad_y = 32, 16
        bx0 = max(36, (w - w2) // 2 - pad_x)
        bx1 = min(w - 36, (w + w2) // 2 + pad_x)
        draw.rounded_rectangle([(bx0, y2 - pad_y), (bx1, y2 + h2 + pad_y)], radius=18, fill=t["badge"] + (250,))
        _draw_stroked_text(draw, (w - w1) // 2 - bb1[0], y1 - bb1[1], line1_text, f1, (255, 255, 255, 255), sw1)
        _draw_stroked_text(draw, (w - w2) // 2 - bb2[0], y2 - bb2[1], line2_text, f2, (255, 255, 255, 255), sw2)

    else:
        # 4) bottom_heavy: 상단 중앙 아이콘 + 좌상단 굵은 뱃지 + 하단 초대형 2줄
        _paste_icon_emblem(img, icon_path, cx=w // 2, cy=185, radius=138, ring_rgb=t["badge"])
        draw = ImageDraw.Draw(img)

        if top_text and top_text.strip():
            tf = load_korean_font(60)
            t_clean = top_text.strip()
            tbb = draw.textbbox((0, 0), t_clean, font=tf)
            pw = min(460, (tbb[2] - tbb[0]) + 56)
            ph = (tbb[3] - tbb[1]) + 32
            draw.rounded_rectangle([(52, 48), (52 + pw, 48 + ph)], radius=18, fill=t["badge"] + (255,))
            _draw_centered_text(draw, (52, 48, 52 + pw, 48 + ph), t_clean, tf, (255, 255, 255, 255))

        f1, sw1, w1, h1, bb1 = _fit_single_line(draw, line1_text, max_w=w - 104, max_size=154, min_size=72)
        f2, sw2, w2, h2, bb2 = _fit_single_line(draw, line2_text, max_w=w - 104, max_size=164, min_size=72)
        y2 = h - 86 - h2
        y1 = y2 - 24 - h1
        _draw_stroked_text(draw, (w - w1) // 2 - bb1[0], y1 - bb1[1], line1_text, f1, t["line1"] + (255,), sw1)
        _draw_stroked_text(draw, (w - w2) // 2 - bb2[0], y2 - bb2[1], line2_text, f2, t["line2"] + (255,), sw2)

    img.convert("RGB").save(out_path, format="JPEG", quality=95)
    return out_path, layout_key


def make_thumbnail_candidates(pkg: dict, out_dir: str, date_tag: str) -> list[dict]:
    """서로 다른 심리 스위치·레이아웃·컬러의 레고 조립 A/B/C 썸네일 3종 자동 생성"""
    theme_keys = list(THUMB_THEMES.keys())
    base_theme_idx = theme_keys.index(pkg["thumbnail_theme"]) if pkg["thumbnail_theme"] in theme_keys else 0
    base_layout_idx = (datetime.now(KST).timetuple().tm_yday + datetime.now(KST).hour // 6) % len(THUMB_LAYOUTS)

    alts = pkg.get("thumbnail_alts") or []
    specs = [
        ("A", pkg.get("thumbnail_switch", "메인"), pkg["thumbnail_top"], pkg["thumbnail_line1"], pkg["thumbnail_line2"]),
        ("B", alts[0].get("switch", "대안B"), alts[0]["top"], alts[0]["line1"], alts[0]["line2"]),
        ("C", alts[1].get("switch", "대안C"), alts[1]["top"], alts[1]["line1"], alts[1]["line2"]),
    ]

    results = []
    for i, (label, sw_name, top_t, l1, l2) in enumerate(specs):
        th_key = theme_keys[(base_theme_idx + i) % len(theme_keys)]
        ly_key = THUMB_LAYOUTS[(base_layout_idx + i) % len(THUMB_LAYOUTS)]
        out_path = os.path.join(out_dir, f"thumbnail_{date_tag}_{label}.jpg")
        path, used_layout = make_thumbnail(
            top_t, l1, l2, out_path,
            theme_key=th_key,
            match_hint=pkg["title"],
            layout_key=ly_key,
        )
        results.append(
            {
                "label": label,
                "switch": sw_name,
                "path": path,
                "theme": th_key,
                "layout": used_layout,
                "caption": f"[{label}안 · {sw_name} · {th_key}/{used_layout}] {top_t} | {l1} / {l2}",
            }
        )
    return results


def make_shorts_thumbnail(hook: str, category: str, theme_key: str, match_hint: str, out_path: str) -> str:
    w, h = 1080, 1920
    t = THUMB_THEMES.get(theme_key, THUMB_THEMES["money"])
    img = _create_themed_thumb_bg(w, h, theme_key)

    icon_path = pick_local_illustration(f"{match_hint} {hook}", category)
    _paste_icon_emblem(img, icon_path, cx=w // 2, cy=520, radius=215, ring_rgb=t["badge"])

    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([(60, 820), (w - 60, 1340)], radius=44, fill=(10, 12, 18, 240), outline=t["badge"] + (255,), width=10)
    _draw_wrapped_centered(
        draw,
        (100, 850, w - 100, 1310),
        hook,
        load_korean_font(116),
        t["line2"] + (255,),
        line_gap=32,
        max_lines=3,
        stroke_width=8,
        stroke_fill=(0, 0, 0, 255),
    )

    img.convert("RGB").save(out_path, format="JPEG", quality=94)
    return out_path


# ============================================================
# 10. 립싱크 타이밍 계산 + FFmpeg 합성 (효과음·화면 흔들림 완전 제거)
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
    segments[-1] = (last_sub, last_open, last_dur + 0.15)
    return segments, total_ms / 1000.0


def render_scene_mp4(
    frame_paths: dict[tuple[int, bool], str],
    segments: list[tuple[int, bool, float]],
    audio_dur: float,
    audio_wav: str,
    out_mp4: str,
    concat_txt: str,
    cuts: list[float] | None = None,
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
    vf = f"fps={FPS},format=yuv420p"

    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", concat_txt,
        "-i", audio_wav,
        "-vf", vf,
        "-map", "0:v", "-map", "1:a",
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


def normalize_loudness(in_mp4: str, out_mp4: str) -> str:
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", in_mp4,
        "-c:v", "copy", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
        "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-movflags", "+faststart", out_mp4,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    return out_mp4 if res.returncode == 0 else in_mp4


def set_thumbnail_with_retry(youtube, video_id: str, path: str, tries: int = 5) -> str:
    """쇼츠 썸네일은 영상 처리 후에 적용되므로 기다리며 재시도"""
    err = ""
    for attempt in range(tries):
        time.sleep(60)
        try:
            youtube.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(path, mimetype="image/jpeg")).execute()
            return "요청 성공 (Studio에서 확인)"
        except Exception as e:
            err = str(e)
            print(f"[경고] 쇼츠 썸네일 재시도 {attempt + 1}/{tries}: {e}")
    return f"실패 ({err[:100]})"


# ============================================================
# 11. 유튜브 비공개 업로드 및 텔레그램 알림 (썸네일 3종 + 투표 발송)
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


def send_telegram_photo(file_path: str, caption: str = ""):
    url = _url(("api", "telegram", "org"), f"/bot{TELEGRAM_BOT_TOKEN}/sendPhoto")
    with open(file_path, "rb") as f:
        resp = requests.post(
            url,
            data={"chat_id": TELEGRAM_CHAT_ID, "caption": caption[:1000]},
            files={"photo": (os.path.basename(file_path), f, "image/jpeg")},
            timeout=60,
        )
    if resp.status_code != 200:
        print(f"[경고] 텔레그램 이미지 전송 실패 ({resp.status_code}): {resp.text[:300]}")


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
    poll = pkg["community_poll"]
    lines = [
        f"=== {TODAY_STR} {CHANNEL_NAME} 인포그래픽 대본 (배속 {AUDIO_SPEED}x) ===",
        f"롱폼 제목: {pkg['title']}",
        f"썸네일 A안 ({pkg.get('thumbnail_switch', '메인')} / {pkg['thumbnail_theme']}): [{pkg['thumbnail_top']}] {pkg['thumbnail_line1']} / {pkg['thumbnail_line2']}",
        f"썸네일 B안 ({pkg['thumbnail_alts'][0].get('switch', '대안B')}): [{pkg['thumbnail_alts'][0]['top']}] {pkg['thumbnail_alts'][0]['line1']} / {pkg['thumbnail_alts'][0]['line2']}",
        f"썸네일 C안 ({pkg['thumbnail_alts'][1].get('switch', '대안C')}): [{pkg['thumbnail_alts'][1]['top']}] {pkg['thumbnail_alts'][1]['line1']} / {pkg['thumbnail_alts'][1]['line2']}",
        "",
        "=== 커뮤니티 투표 (복붙용) ===",
        f"질문: {poll['question']}",
        *[f"  - {opt}" for opt in poll["options"]],
        "",
    ]
    for i, sc in enumerate(pkg["long_scenes"], start=1):
        card_types = ", ".join(c["type"] for c in sc["cards"])
        lines.extend(
            [
                f"[장면 {i} - {sc['category']} / {sc['emotion']}] {sc['subtitle']}",
                f"인포그래픽 카드 구성: opening -> {card_types}",
                sc["narration"],
                f"내 한마디: {sc['my_line']}",
                "",
            ]
        )
    sh = pkg["shorts"]
    lines.extend(["=== 15~20초 쇼츠 대본 ===", f"쇼츠 분야: {sh['category']}", f"쇼츠 제목: {sh['title']}", sh["narration"], f"내 한마디: {sh['my_line']}", ""])
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return out_path


# ============================================================
# 12. 메인 파이프라인
# ============================================================
def main():
    print(f"=== [{TODAY_STR}] {CHANNEL_NAME} 인포그래픽 봇 실행 ({AUDIO_SPEED}배속) ===")
    resolve_korean_font_path()
    bgm_path = find_bgm_path()
    print(f"[BGM] {bgm_path if bgm_path else '없음 (음성만 출력)'}")

    news_data = collect_all_news()
    pkg, issues = generate_checked_package(news_data)
    script_txt = save_script_txt(pkg, os.path.join(OUTPUT_DIR, f"script_{DATE_TAG}.txt"))
    total_scenes = len(pkg["long_scenes"])

    long_mp4_parts = []
    total_long_sec = 0.0
    for idx, sc in enumerate(pkg["long_scenes"], start=1):
        print(f"[롱폼 장면 {idx}/{total_scenes}] {sc['category']} ({sc['emotion']}) - 카드 {len(sc['cards'])}장")
        prefix = os.path.join(OUTPUT_DIR, f"long_{DATE_TAG}_{idx}")

        enriched_cards = enrich_steps_with_illustrations(sc["cards"], sc["category"], prefix)

        raw_mp3 = os.path.join(OUTPUT_DIR, f"long_{idx}_raw.mp3")
        fast_wav = os.path.join(OUTPUT_DIR, f"long_{idx}_fast.wav")
        full_text = f"{sc['narration']} {sc['my_line']}".strip()
        synthesize_tts(full_text, raw_mp3)
        speed_up_audio(raw_mp3, fast_wav, speed=AUDIO_SPEED)

        news_subs = split_subtitles(sc["narration"], max_chars=28)
        sub_chunks = news_subs + (split_subtitles(sc["my_line"], max_chars=28) if sc["my_line"] else [])
        segments, audio_dur = compute_mouth_and_sub_segments(fast_wav, sub_chunks, chunk_ms=80)
        total_long_sec += audio_dur

        closed_png, open_png = resolve_character_pair(sc["emotion"])
        frame_paths, _ = render_infographic_frames(
            mode="long",
            scene_idx=idx,
            category=sc["category"],
            title=sc["subtitle"],
            cards=enriched_cards,
            closed_png=closed_png,
            open_png=open_png,
            sub_chunks=sub_chunks,
            out_prefix=prefix,
            my_line=sc["my_line"],
            my_start=len(news_subs),
        )

        scene_mp4 = f"{prefix}.mp4"
        render_scene_mp4(frame_paths, segments, audio_dur, fast_wav, scene_mp4, f"{prefix}_concat.txt", cuts=None)
        long_mp4_parts.append(scene_mp4)

    long_raw_mp4 = os.path.join(OUTPUT_DIR, f"long_raw_{DATE_TAG}.mp4")
    concat_mp4_files(long_mp4_parts, long_raw_mp4, os.path.join(OUTPUT_DIR, "long_scenes_list.txt"))
    long_final_mp4 = mix_bgm_into_video(long_raw_mp4, os.path.join(OUTPUT_DIR, f"long_final_{DATE_TAG}.mp4"), bgm_path)

    sh = pkg["shorts"]
    print(f"[쇼츠 생성] {sh['category']} ({sh['emotion']}) - 카드 {len(sh['cards'])}장")
    sh_raw_mp3 = os.path.join(OUTPUT_DIR, "shorts_raw.mp3")
    sh_fast_wav = os.path.join(OUTPUT_DIR, "shorts_fast.wav")
    synthesize_tts(f"{sh['narration']} {sh['my_line']}".strip(), sh_raw_mp3)
    speed_up_audio(sh_raw_mp3, sh_fast_wav, speed=AUDIO_SPEED)

    sh_news = split_subtitles(sh["narration"], max_chars=18)
    sh_subs = sh_news + (split_subtitles(sh["my_line"], max_chars=18) if sh["my_line"] else [])
    sh_segments, sh_dur = compute_mouth_and_sub_segments(sh_fast_wav, sh_subs, chunk_ms=80)

    sh_prefix = os.path.join(OUTPUT_DIR, f"shorts_{DATE_TAG}")
    sh_closed_png, sh_open_png = resolve_character_pair(sh["emotion"])
    sh_frames, _ = render_infographic_frames(
        mode="shorts",
        scene_idx=1,
        category=sh["category"],
        title=sh["hook_text"],
        cards=sh["cards"],
        closed_png=sh_closed_png,
        open_png=sh_open_png,
        sub_chunks=sh_subs,
        out_prefix=sh_prefix,
        my_line=sh["my_line"],
        my_start=len(sh_news),
    )

    sh_raw_mp4 = os.path.join(OUTPUT_DIR, f"shorts_raw_{DATE_TAG}.mp4")
    render_scene_mp4(sh_frames, sh_segments, sh_dur, sh_fast_wav, sh_raw_mp4, f"{sh_prefix}_concat.txt", cuts=None)
    sh_final_mp4 = mix_bgm_into_video(sh_raw_mp4, os.path.join(OUTPUT_DIR, f"shorts_final_{DATE_TAG}.mp4"), bgm_path)

    long_final_mp4 = normalize_loudness(long_final_mp4, os.path.join(OUTPUT_DIR, f"long_loud_{DATE_TAG}.mp4"))
    sh_final_mp4 = normalize_loudness(sh_final_mp4, os.path.join(OUTPUT_DIR, f"shorts_loud_{DATE_TAG}.mp4"))

    # A/B/C 레고 조립 썸네일 3종 생성 (A안을 기본 등록, B·C안은 텔레그램 전송)
    thumb_candidates = make_thumbnail_candidates(pkg, OUTPUT_DIR, DATE_TAG)
    thumb_a = thumb_candidates[0]

    theme_keys = list(THUMB_THEMES.keys())
    sh_theme = theme_keys[(theme_keys.index(pkg["thumbnail_theme"]) + 1) % len(theme_keys)]
    sh_thumb = make_shorts_thumbnail(
        sh["hook_text"],
        sh["category"],
        sh_theme,
        sh["title"],
        os.path.join(OUTPUT_DIR, f"shorts_thumb_{DATE_TAG}.jpg"),
    )

    youtube = build_youtube_client()
    notice = "\n\n※ 정보 제공 목적이며 투자 권유가 아닙니다. 투자 판단과 책임은 본인에게 있습니다."
    pkg["description"] += notice
    sh["description"] += notice
    long_title = sanitize_youtube_title(pkg["title"])
    shorts_title = sanitize_youtube_title(sh["title"], suffix="#Shorts")

    long_id, long_thumb_status, long_err = None, "미시도", None
    shorts_id, shorts_err = None, None
    sh_thumb_status = "미시도"

    try:
        long_id, long_thumb_status = upload_video_private(
            youtube, long_final_mp4, long_title, pkg["description"], pkg["tags"], thumbnail_path=thumb_a["path"]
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
        sh_thumb_status = set_thumbnail_with_retry(youtube, shorts_id, sh_thumb)
    except Exception as e:
        shorts_err = str(e)
        print(f"[경고] 쇼츠 유튜브 업로드 실패: {e}")

    long_mm, long_ss = divmod(int(total_long_sec), 60)
    msg_parts = [
        f"<b>[{html.escape(TODAY_STR)}] {CHANNEL_NAME} 실행 결과 ({AUDIO_SPEED}배속)</b>",
        "",
    ]
    if long_id:
        msg_parts.extend(
            [
                f"<b>롱폼 ({long_mm}분 {long_ss:02d}초):</b> {html.escape(long_title)}",
                f"적용 썸네일 (A안 {html.escape(thumb_a['switch'])} · {html.escape(thumb_a['theme'])}/{html.escape(thumb_a['layout'])}): {html.escape(long_thumb_status)}",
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
                f"<b>쇼츠 ({int(sh_dur)}초 · {html.escape(sh['category'])}):</b> {html.escape(shorts_title)}",
                f"썸네일 ({html.escape(sh_theme)}): {html.escape(sh_thumb_status)}",
                f"검수: {_url(('studio', 'youtube', 'com'), f'/video/{shorts_id}/edit')}",
                "",
            ]
        )
    else:
        msg_parts.extend(
            [
                f"<b>쇼츠 업로드 실패:</b> {html.escape(shorts_title)}",
                f"사유: {html.escape((shorts_err or '')[:220])}",
                "",
            ]
        )

    if issues:
        msg_parts.append(f"<b>자동 검사 확인 필요 ({len(issues)}건):</b>")
        for it in issues[:8]:
            msg_parts.append(f"- {html.escape(str(it)[:120])}")
    else:
        msg_parts.append("<b>자동 검사:</b> 통과 (문제 없음)")

    # 커뮤니티 투표 복붙용 문구 추가
    poll = pkg["community_poll"]
    msg_parts.extend(
        [
            "",
            "<b>[복붙용 커뮤니티 투표 (유튜브 앱 30초 발행)]</b>",
            f"Q. {html.escape(poll['question'])}",
            *[f"{i}. {html.escape(opt)}" for i, opt in enumerate(poll["options"], start=1)],
        ]
    )

    send_telegram_message("\n".join(msg_parts))

    # 레고 조립 썸네일 A/B/C 3종 이미지 모두 텔레그램 발송
    for idx_c, cand in enumerate(thumb_candidates):
        tag = "현재 유튜브 적용됨" if idx_c == 0 else "교체·A/B 테스트용"
        send_telegram_photo(cand["path"], caption=f"{cand['caption']} ({tag})")

    send_telegram_document(script_txt, caption=f"{TODAY_STR} {CHANNEL_NAME} 대본 ({AUDIO_SPEED}배속)")
    print("=== 전체 파이프라인 완료 ===")


if __name__ == "__main__":
    main()
