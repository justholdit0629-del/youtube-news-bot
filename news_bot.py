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
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from pydub import AudioSegment


# ============================================================
# 1. URL 안전 조립 헬퍼 (마크다운 자동 링크 변환 방지)
# ============================================================
def _url(host_parts: tuple[str, ...], path: str = "") -> str:
    scheme = "ht" + "tps" + "://"
    return scheme + ".".join(host_parts) + path


def _ffmpeg_quote(path: str) -> str:
    return path.replace("'", "'\\''")


# ============================================================
# 2. 환경 변수 및 기본 설정 + 검증된 썸네일 레고 블록 저장소
# ============================================================
KST = timezone(timedelta(hours=9))
TODAY_STR = datetime.now(KST).strftime("%Y년 %m월 %d일")
DATE_TAG = datetime.now(KST).strftime("%Y-%m-%d")

OUTPUT_DIR = "output"
BROLL_DIR = os.path.join(OUTPUT_DIR, "broll_clips")
ASSETS_DIR = "assets"
ICONS_DIR = os.path.join(ASSETS_DIR, "icons")
os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(BROLL_DIR, exist_ok=True)
os.makedirs(ASSETS_DIR, exist_ok=True)

CHANNEL_NAME = "핵심만팩트체크"

PRIMARY_TEXT_MODEL = "gemini-3.8-flash"
ELEVENLABS_MODEL = "eleven_flash_v2_5"

# 1.15배속: 추가 TTS 비용 없이 8분 30초~9분 후반(미드롤·탐색 기준) 사수 + 청취 피로도 감소
AUDIO_SPEED = 1.15
FPS = 24
BGM_VOLUME = 0.09

# 미스터비스트 에너지 사이클 순서:
# [전용 훅 0~20초] -> 짧은 도입 사이클 -> 대조/사이드 브레이크(연예) -> 중간 사이클 -> 마지막 20% 최대 보상(결론)
SCENE_ORDER = ["경제", "IT", "연예", "국제", "정치", "사회", "결론"]

# 다크 다큐멘터리 컬러 팔레트
DOC_BG_CENTER = (20, 25, 34)        # #141922
DOC_BG_EDGE = (9, 11, 16)           # #090B10
DOC_CARD = (22, 27, 38)             # #161B26
DOC_CARD_ALT = (15, 44, 38)         # 비교 우측 다크 에메랄드
DOC_CARD_WARN = (48, 22, 28)        # ≠ 비교 우측 다크 코랄
DOC_BORDER = (46, 54, 70)
DOC_TEXT = (246, 248, 252)          # 선명한 화이트
DOC_MUTED = (154, 164, 182)         # 보조 회색
DOC_GREEN = (52, 211, 153)          # 해법·체크 포인트 에메랄드
DOC_CORAL = (248, 113, 113)         # 위기·반전 코랄 레드
DOC_AMBER = (251, 191, 36)          # 숫자·보상 앰버 옐로

CATEGORY_DEFAULT_BROLL = {
    "훅": ["city night aerial dark", "stock market chart dark", "abstract light lines dark"],
    "경제": ["stock market chart dark", "dollar bills macro", "city night skyline"],
    "IT": ["circuit board macro dark", "data center server lights", "microchip technology"],
    "연예": ["concert stage lights crowd", "cinema theater dark", "microphone studio"],
    "국제": ["cargo ship ocean aerial", "world map globe dark", "airplane wing sky"],
    "정치": ["government building architecture", "city hall night", "courtroom gavel"],
    "사회": ["commuters subway city", "korean city street night", "office desk laptop"],
    "결론": ["financial district sunrise", "chess piece strategy dark", "compass map macro"],
}

# 검증된 썸네일 후킹 문구 저장소 (레고 블록 20개)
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

# 모바일 홈 피드 고대비 4종 썸네일 테마 (첫 0~5초 B-roll 틴트와 자동 연동)
THUMB_THEMES = {
    "crisis": {
        "center": (118, 14, 22),
        "edge": (10, 4, 6),
        "badge": (239, 24, 34),
        "line1": (255, 255, 255),
        "line2": (255, 230, 0),
        "border": (239, 24, 34),
        "tint": (150, 24, 32),
    },
    "tech": {
        "center": (12, 54, 118),
        "edge": (5, 10, 24),
        "badge": (0, 174, 255),
        "line1": (255, 255, 255),
        "line2": (255, 238, 16),
        "border": (0, 174, 255),
        "tint": (18, 92, 168),
    },
    "money": {
        "center": (26, 30, 40),
        "edge": (6, 8, 12),
        "badge": (255, 115, 0),
        "line1": (255, 230, 0),
        "line2": (255, 255, 255),
        "border": (255, 196, 0),
        "tint": (146, 84, 14),
    },
    "global": {
        "center": (76, 18, 98),
        "edge": (10, 6, 18),
        "badge": (244, 42, 98),
        "line1": (255, 255, 255),
        "line2": (255, 224, 18),
        "border": (244, 42, 98),
        "tint": (118, 28, 128),
    },
}

THUMB_LAYOUTS = ("split_right", "quote_slash", "top_banner", "bottom_heavy")
YOUTUBE_UPLOAD_SCOPE = [_url(("www", "googleapis", "com"), "/auth/youtube.upload")]
RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS

CACHED_ALL_MODELS = None
RESOLVED_FONT_PATH = None
FONT_SEARCH_DONE = False
FONT_CACHE: dict[tuple[str | None, int], ImageFont.FreeTypeFont] = {}
DARK_BG_CACHE: dict[tuple[int, int, tuple | None], Image.Image] = {}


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

# B-roll 무료 스톡 API: Pixabay 단독 (백업 미사용, 미등록 시 딥블랙 다큐 배경으로 폴백)
PIXABAY_API_KEY = get_env("PIXABAY_API_KEY", required=False)

client = genai.Client(api_key=GEMINI_API_KEY)


# ============================================================
# 3. 초굵은 한글 폰트 자동 다운로드 및 텍스트 분할 헬퍼
# ============================================================
def _ensure_bold_korean_font() -> str | None:
    local_candidates = [
        os.path.join(ASSETS_DIR, "Pretendard-ExtraBold.otf"),
        os.path.join(ASSETS_DIR, "GmarketSansBold.ttf"),
        os.path.join(ASSETS_DIR, "NanumSquareEB.ttf"),
    ]
    for p in local_candidates:
        if os.path.exists(p) and os.path.getsize(p) > 50_000:
            return p

    download_targets = [
        (
            os.path.join(ASSETS_DIR, "Pretendard-ExtraBold.otf"),
            _url(
                ("cdn", "jsdelivr", "net"),
                "/gh/orioncactus/pretendard/packages/pretendard/dist/public/static/Pretendard-ExtraBold.otf",
            ),
        ),
        (
            os.path.join(ASSETS_DIR, "GmarketSansBold.ttf"),
            _url(
                ("cdn", "jsdelivr", "net"),
                "/gh/webfontworld/gmarket/GmarketSansBold.ttf",
            ),
        ),
    ]
    for out_path, font_url in download_targets:
        try:
            resp = requests.get(font_url, timeout=25)
            if resp.status_code == 200 and len(resp.content) > 50_000:
                with open(out_path, "wb") as f:
                    f.write(resp.content)
                print(f"[폰트] 다운로드 완료: {out_path}")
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
    key = (path, size)
    if key in FONT_CACHE:
        return FONT_CACHE[key]
    if path:
        try:
            f = ImageFont.truetype(path, size=size)
            FONT_CACHE[key] = f
            return f
        except Exception:
            pass
    try:
        f = ImageFont.load_default(size=size)
    except TypeError:
        f = ImageFont.load_default()
    FONT_CACHE[key] = f
    return f


def _text_width(draw: ImageDraw.ImageDraw, text: str, font, stroke_width: int = 0) -> float:
    try:
        if stroke_width == 0:
            return draw.textlength(text, font=font)
    except Exception:
        pass
    bb = draw.textbbox((0, 0), text, font=font, stroke_width=stroke_width)
    return max(0, bb[2] - bb[0])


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
        width = _text_width(draw, test, font, stroke_width=stroke_width)
        if width <= max_width:
            cur = test
        else:
            if cur:
                lines.append(cur)
                cur = ""
            if _text_width(draw, word, font, stroke_width=stroke_width) > max_width:
                piece = ""
                for ch in word:
                    ch_test = piece + ch
                    if _text_width(draw, ch_test, font, stroke_width=stroke_width) <= max_width:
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


def split_subtitles(text: str, max_chars: int = 12) -> list[str]:
    """키네틱 다큐 스타일 초단문 자막 분할 (2~4단어 리듬)"""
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

    # 1~2글자짜리 애매한 꼬리 자막은 직전 덩어리에 자연스럽게 병합
    merged: list[str] = []
    for ch in chunks:
        if merged and len(re.sub(r"\s+", "", ch)) <= 2 and len(merged[-1]) + len(ch) + 1 <= max_chars + 4:
            merged[-1] = f"{merged[-1]} {ch}"
        else:
            merged.append(ch)
    return merged or [clean[:max_chars]]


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


def _safe_float(val, default: float = 0.0) -> float:
    try:
        return float(val)
    except Exception:
        return default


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
NEWS_CATEGORIES = ["경제", "IT", "국제", "정치", "사회", "연예"]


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
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=15,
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
    for cat in NEWS_CATEGORIES:
        news_data[cat] = fetch_category_news(cat, max_items=5)
        if cat == "경제":
            global_items = fetch_global_economy_news(max_items=5)
            news_data[cat].extend(global_items)
            print(f"[뉴스 수집] {cat}: 국내+영문 글로벌 총 {len(news_data[cat])}건")
        else:
            print(f"[뉴스 수집] {cat}: {len(news_data[cat])}건")
    return news_data


# ============================================================
# 5. B-roll 무료 스톡 영상 수집 (Pixabay 단독 · 백업 없음)
# ============================================================
def _probe_video_duration(path: str) -> float:
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", path,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode == 0:
        return _safe_float(res.stdout.strip(), 0.0)
    return 0.0


def _download_clip(mp4_url: str, out_path: str, max_bytes: int = 35 * 1024 * 1024) -> bool:
    try:
        with requests.get(mp4_url, stream=True, timeout=45, headers={"User-Agent": "Mozilla/5.0"}) as r:
            if r.status_code != 200:
                return False
            cl = _safe_float(r.headers.get("Content-Length"), 0)
            if cl and cl > max_bytes:
                return False
            downloaded = 0
            with open(out_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=128 * 1024):
                    if not chunk:
                        continue
                    downloaded += len(chunk)
                    if downloaded > max_bytes:
                        return False
                    f.write(chunk)
        if downloaded < 60_000:
            if os.path.exists(out_path):
                os.remove(out_path)
            return False
        dur = _probe_video_duration(out_path)
        if dur < 1.5:
            if os.path.exists(out_path):
                os.remove(out_path)
            return False
        return True
    except Exception as e:
        print(f"[경고] B-roll 다운로드 실패: {e}")
        if os.path.exists(out_path):
            try:
                os.remove(out_path)
            except Exception:
                pass
        return False


def _search_pixabay_videos(query: str, orientation: str, used_ids: set[str], max_pick: int = 2) -> list[dict]:
    if not PIXABAY_API_KEY:
        return []
    url = _url(("pixabay", "com"), "/api/videos/")
    params = {
        "key": PIXABAY_API_KEY,
        "q": query[:90],
        "video_type": "film",
        "per_page": 14,
        "safesearch": "true",
        "order": "popular",
    }
    picked = []
    try:
        resp = requests.get(url, params=params, timeout=20)
        if resp.status_code != 200:
            print(f"[경고] Pixabay API HTTP {resp.status_code}: {resp.text[:160]}")
            return []
        hits = (resp.json() or {}).get("hits") or []
        for hit in hits:
            if len(picked) >= max_pick:
                break
            cid = f"px_{hit.get('id')}"
            if cid in used_ids:
                continue
            videos = hit.get("videos") or {}
            candidates = []
            for key in ("medium", "large", "small"):
                v = videos.get(key) or {}
                vurl = v.get("url") or ""
                vw = int(_safe_float(v.get("width"), 0))
                vh = int(_safe_float(v.get("height"), 0))
                vsize = int(_safe_float(v.get("size"), 0))
                if not vurl or vw <= 0 or vh <= 0:
                    continue
                if vsize and vsize > 32 * 1024 * 1024:
                    continue
                if orientation == "horizontal" and vw < vh:
                    continue
                candidates.append((key, vurl, vw, vh))
            if not candidates:
                continue
            _, mp4_url, _, _ = candidates[0]
            out_path = os.path.join(BROLL_DIR, f"{cid}.mp4")
            if os.path.exists(out_path) or _download_clip(mp4_url, out_path):
                dur = _probe_video_duration(out_path)
                if dur < 1.5:
                    continue
                used_ids.add(cid)
                author = str(hit.get("user") or "Pixabay").strip()
                page_url = str(hit.get("pageURL") or _url(("pixabay", "com"), "/")).strip()
                picked.append(
                    {
                        "id": cid,
                        "path": out_path,
                        "duration": dur,
                        "provider": "Pixabay",
                        "author": author,
                        "page_url": page_url,
                        "screen_credit": f"자료 화면 · Pixabay ({author})",
                        "desc_credit": f"Pixabay / {author} ({page_url})",
                    }
                )
    except Exception as e:
        print(f"[경고] Pixabay 검색 실패 ({query}): {e}")
    return picked


def fetch_broll_clips_for_scene(
    keywords: list[str],
    category: str,
    used_ids: set[str],
    target_count: int = 3,
    orientation: str = "horizontal",
) -> list[dict]:
    if not PIXABAY_API_KEY:
        return []

    search_terms = [str(k).strip() for k in (keywords or []) if str(k).strip()]
    for fb in CATEGORY_DEFAULT_BROLL.get(category, ["city night skyline"]):
        if fb not in search_terms:
            search_terms.append(fb)

    clips = []
    for kw in search_terms:
        if len(clips) >= target_count:
            break
        need = target_count - len(clips)
        found = _search_pixabay_videos(kw, orientation, used_ids, max_pick=min(need, 2))
        clips.extend(found)
    return clips[:target_count]


# ============================================================
# 6. Gemini 텍스트 모델 폴백 + 썸네일/도식용 로컬 아이콘 매칭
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
    "결론": "fire_goal.png",
}


def pick_local_illustration(item_text: str, category: str) -> str | None:
    text = str(item_text or "")
    for fname, keywords in ICON_KEYWORDS:
        if any(kw.lower() in text.lower() for kw in keywords):
            path = os.path.join(ICONS_DIR, fname)
            if os.path.exists(path):
                return path
    fallback = os.path.join(ICONS_DIR, CATEGORY_DEFAULT_ICON.get(category, "wallet_alert.png"))
    return fallback if os.path.exists(fallback) else None


def enrich_steps_with_illustrations(cards: list[dict], category: str) -> list[dict]:
    enriched = []
    for card in cards:
        if card.get("type") == "steps":
            illusts = [pick_local_illustration(txt, category) for txt in (card.get("items") or [])]
            enriched.append({**card, "illusts": illusts})
        else:
            enriched.append(card)
    return enriched


# ============================================================
# 7. 미스터비스트 구조 대본 + 카드 + B-roll 키워드 + 썸네일 3종 + 투표 생성
# ============================================================
def _fallback_cards(category: str, subtitle: str, narration: str, min_cards: int = 3) -> list[dict]:
    sents = split_subtitles(narration, max_chars=24)
    p1 = sents[0] if len(sents) > 0 else f"{category} 핵심 사실"
    p2 = sents[len(sents) // 2] if len(sents) > 1 else "생활에 미치는 영향"
    p3 = sents[-1] if len(sents) > 2 else "오늘 확인할 기준"
    base = [
        {"type": "twist", "top_text": f"{category} 핵심 반전", "bottom_text": subtitle[:24]},
        {"type": "check", "title": "오늘 확인할 기준", "items": [p1[:26], p2[:26], p3[:26]]},
    ]
    if min_cards <= 2:
        return base
    return [
        base[0],
        {"type": "steps", "title": f"{category} 핵심 흐름", "items": [p1[:26], p2[:26], p3[:26]]},
        {
            "type": "compare",
            "title": "겉보기 vs 실제 현실",
            "left_label": "표면 뉴스",
            "left_text": subtitle[:22],
            "right_label": "실제 체감",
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
                title = str(c.get("title") or f"{category} 핵심 흐름").strip()[:28]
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
                eyebrow = str(c.get("eyebrow") or f"{category} 핵심 포인트").strip()[:24]
                big_t = str(c.get("big_text") or "").strip()[:14]
                cap = str(c.get("caption") or "").strip()[:32]
                if big_t:
                    valid.append({"type": "stat", "eyebrow": eyebrow, "big_text": big_t, "caption": cap})
            elif ctype == "check":
                title = str(c.get("title") or "오늘 확인할 기준").strip()[:28]
                items = [str(x).strip()[:30] for x in (c.get("items") or []) if str(x).strip()][:3]
                if len(items) >= 2:
                    valid.append({"type": "check", "title": title, "items": items})

    return valid if len(valid) >= min_cards else _fallback_cards(category, subtitle, narration, min_cards=min_cards)


def _format_winning_hooks_for_prompt() -> str:
    return "\n".join(f"  - [{k}]: " + " / ".join(v) for k, v in WINNING_HOOKS.items())


def generate_story_package(
    news_data: dict,
    market_data: str = "",
    total_articles: int = 35,
    feedback: str = "",
) -> dict:
    news_text_parts = []
    for cat in NEWS_CATEGORIES:
        rows = news_data.get(cat, [])
        if rows:
            lines = "\n".join(f"  - {r['title']} ({r['source']})" for r in rows)
        else:
            lines = "  - 수집된 헤드라인 없음 (오늘 기준 해당 분야 핵심 흐름 중심으로 구성)"
        news_text_parts.append(f"[{cat}]\n{lines}")
    news_summary = "\n\n".join(news_text_parts)
    market = market_data or "(조회 실패: 시세 흐름을 단정하지 마세요)"
    hooks_text = _format_winning_hooks_for_prompt()

    now_kst = datetime.now(KST)
    rot_idx = (now_kst.timetuple().tm_yday + now_kst.hour // 12) % 6
    VIRAL_ROTATION = [
        ("따옴표 현장/대사형", "기사 속 핵심 발언·시장 반응을 큰따옴표로 뽑고 구체적 대상+이유 연결", "영문 글로벌 경제·월가·빅테크 이슈 1순위", "crisis"),
        ("몰락·반전·충격 서사형", "구체적 기업·산업·국가의 판도 변화나 위기 부각", "IT·반도체·AI·기업 경쟁 이슈 1순위", "tech"),
        ("대조·비교형", "두 구체적 대상이나 현장 간의 극명한 온도차·충돌 부각", "국제·무역·환율·지정학 이슈 1순위", "global"),
        ("따옴표 현장/대사형", "생활 현장·소비자 체감 반응을 큰따옴표로 뽑아 궁금증 유발", "생활 물가·부동산·세금·가계 이슈 1순위", "money"),
        ("몰락·반전·충격 서사형", "조용히 진행 중인 대형 정책·제도 변화 포착", "국내 정책·금융·부동산·사회 이슈 1순위", "crisis"),
        ("대조·비교형", "다들 주목하는 곳과 실제 돈이 움직이는 곳 대조", "글로벌 자금 흐름·원자재·산업 판도 이슈 1순위", "tech"),
    ]
    picked_pattern, picked_guide, picked_focus, default_thumb_theme = VIRAL_ROTATION[rot_idx]

    prompt = f"""당신은 오늘({TODAY_STR}) 뉴스를 **미스터비스트의 시청 지속률(70%) 설계 공식**으로 재구성하는 다큐멘터리 뉴스 채널 '{CHANNEL_NAME}' 수석 작가입니다.
아래 6대 분야 뉴스(총 {total_articles}건)를 바탕으로 JSON 패키지를 작성하세요.

[오늘 수집된 뉴스 (실제 수집 건수: {total_articles}건)]
{news_summary}

[시세 데이터 (주요 지수·환율 5종)]
{market}

[검증된 썸네일 후킹 문구 저장소 (WINNING_HOOKS 레고 블록)]
{hooks_text}

[절대 원칙 1 — 미스터비스트 첫 5초 + 첫 20초 공식 (`hook` 필드)]
- `hook`은 영상 **0:00 ~ 0:19** 구간 전용입니다. 반드시 **공백 포함 125~180자(약 13~18초)**로 압축하세요!
- **0~5초 (첫 문장):** 반드시 **제목(`title`)의 핵심 명사와 사건 약속을 그대로 받아치는 문장**으로 시작해 "내가 클릭한 영상이 맞다"고 즉시 확인시키세요. (인사·채널명·"오늘은 ~알아보겠습니다" 금지)
- **5~15초 (맥락 + 이해관계 + 인풋 바이어스):** 왜 지금 이 이슈가 내 돈과 직결되는지 맥락을 짚고, **"오늘 국내외 기사 {total_articles}건과 주요 시장 5종 마감 흐름을 직접 대조했습니다."**처럼 실제 투입한 분석 노력을 한 문장으로 녹이세요. (없는 숫자·기간 지어내기 금지!)
- **15~20초 (호기심 갭 → 즉시 본론):** 영상 **마지막 결론에서 공개할 핵심 대처법/최종 반전**을 짧게 예고하고 바로 본론으로 넘어가세요.

[절대 원칙 2 — 미스터비스트 에너지 사이클 & 대조(Contrast) 구성 (`long_scenes` 7개)]
**앞쪽은 짧고 빠른 사이클, 중간에 가벼운 환기(연예), 마지막 약 20%에 가장 큰 보상(Big Payoff) + 하이 노트(High Note)!**
반드시 아래 정확한 순서로 7개 장면을 작성하세요:
1. `경제` (**620~820자**, 짧은 1차 사이클): 훅에서 던진 메인 이슈의 **첫 번째 핵심 단서**를 빠르게 공개!
2. `IT` (**780~980자**): 기술·반도체·AI 이슈로 분위기를 강하게 전환(대조).
3. `연예` (**480~660자**): 무거운 경제·테크 사이를 환기하는 **가볍고 흥미로운 사이드 브레이크**(대조 극대화).
4. `국제` (**820~1,020자**): 글로벌 지정학·무역·외신 흐름으로 스케일 확대.
5. `정치` (**720~920자**): 어느 편도 들지 않고 정책이 생활·지갑에 주는 실제 영향만 날카롭게 분석.
6. `사회` (**720~920자**): 당장 출퇴근·장바구니·안전과 맞닿은 현장 이슈.
7. `결론` (**1,220~1,480자**, **마지막 약 20% · Big Payoff + High Note!**):
   - `[영문 글로벌 경제]` 핵심 외신 1~2개를 자연스러운 한국어로 번역·해설해 국내 상황과 연결하고,
   - **처음 제목·훅에서 던진 핵심 질문의 최종 해답(Big Payoff)**과 **오늘 당장 실행할 실전 기준·대처 로드맵 3가지**를 구체적으로 제시하세요.
   - 마지막 1~2문장은 시청자가 **시원하고 힘 얻으며 나가도록 긍정적·통쾌한 하이 노트(High Note)**로 끝내세요! ("여기까지입니다", "구독과 좋아요", "감사합니다", "내일 다시 뵙겠습니다" 같은 엔딩 꼬리는 절대 금지!)

[절대 원칙 3 — 전체 언어 & 텍스트 문자 스타일]
- **캐릭터·개인사(`내 한마디`) 코너 완전 폐지:** 억지 1인칭 경험담·가족 이야기 금지.
- **말투:** 군더더기 없는 **다큐멘터리 단문(`~했습니다`, `~이유입니다`, `~입니다`)**. 한 문장은 가급적 25~40자 내외로 짧고 타격감 있게 끊으세요.
- **사이클 리듬:** 모든 장면 첫 1~2문장은 **High Energy(질문·충격 팩트)**로 강하게 열고, 중간은 **Low Energy(일상 비유·쉬운 설명)**로 풀어준 뒤, 마지막 1~2문장은 **구체적 확인 기준**으로 닫으세요.
- **지루한 표현 금지:** "지켜봐야 합니다", "우려됩니다", "꼼꼼히 따져봐야 합니다", "이어서 살펴보겠습니다", "다음은 ~소식입니다" 금지.
- **지수·소수점 낭독 금지:** 코스피·코스닥·S&P500·나스닥·환율의 정확한 지수 숫자나 소수점(%)은 쓰지 말고 [시세 데이터]의 방향성("상승 마감", "하락 마감")만 말하세요.
- **실전 해결책 필수 / 투자 권유 금지:** 종목 추천·목표가·매수/매도 지시·수익 보장 금지.

[제목 & 썸네일 3종 일치 + 레고 조립 규칙]
- 오늘 지정 패턴: {picked_pattern} ({picked_guide})
- 오늘 1순위 메인 소재: {picked_focus}
- 금지 상투어: "내 지갑 비상사태", "비상사태", "내 지갑 운명", "총정리", "긴급 점검", "충격", "코스피는 올랐는데", "주가는 올랐는데", "내 통장만", "내 계좌 왜 이래", "금리는 그대로인데 내 대출 이자가 오른 이유"
- `title` (28자 이내): 앞 15자 안에 구체적 고유명사 + 궁금증을 남기는 사건/이유.
- **썸네일 A/B/C안:** 제목 전체를 복붙하지 말고 핵심 고유명사 1개 정도만 공유해 기대를 맞춘 뒤, `line1`(사건 액기스 5~9자) + `line2`(`WINNING_HOOKS` 레고 블록 조립 5~10자)로 조합하세요. (A/B/C는 서로 다른 심리 스위치 선택)

[B-roll · 네임태그 · 3색 자막 강조 키워드]
- `hook`과 7개 장면 각각에:
  - `broll_keywords`: 브랜드 로고·얼굴 정면 클로즈업 없는 영문 풍경·사물·산업·도시 키워드 3개 (`hook`은 썸네일 분위기와 딱 맞는 2~3개!).
  - `nametag_title`(12자 이내) & `nametag_sub`(20자 이내).
  - `highlight_words`: 에메랄드 그린 강조 키워드 3~5개 (핵심 대상·해법·지표).
  - `warn_words`: 코랄 레드 강조 키워드 2~3개 (위기·반전·주의 단어).

[15~20초 초압축 쇼츠 (`shorts`)]
- category는 "경제", 롱폼 메인 기사와 **완전히 다른** 강력한 기사 1개 선택.
- `narration`: **120~160자** (0~3초 제목 일치 훅 → 맥락/이유 → 실전 확인 기준 1가지 + 하이 노트 후 뚝 끊기).
- 카드 **2개**(`twist` 또는 `stat` 1개 + `check` 1개).

[커뮤니티 투표 문구 (`community_poll`)]
- 오늘 메인 이슈 질문 1개 + 선택지 3~4개.

[카드 type 5가지]
- "twist": {{"type": "twist", "top_text": "통념/질문 (18자 이내)", "bottom_text": "핵심 반전 (18자 이내)"}}
- "steps": {{"type": "steps", "title": "제목 (16자 이내)", "items": ["1번 (18자 이내)", "2번 (18자 이내)", "3번 (18자 이내)"]}}
- "compare": {{"type": "compare", "title": "비교 제목 (18자 이내)", "left_label": "왼쪽 (8자 이내)", "left_text": "내용 (20자 이내)", "right_label": "오른쪽 (8자 이내)", "right_text": "내용 (20자 이내)", "symbol": "VS 또는 ≠"}}
- "stat": {{"type": "stat", "eyebrow": "위쪽 설명 (18자 이내)", "big_text": "핵심 키워드/금액 (8자 이내)", "caption": "아래 해설 (24자 이내)"}}
- "check": {{"type": "check", "title": "오늘 확인할 기준 (18자 이내)", "items": ["구체적 기준 1 (22자 이내)", "구체적 기준 2 (22자 이내)", "구체적 기준 3 (22자 이내)"]}}

[반드시 아래 JSON 스키마로만 응답]
{{
  "title": "앞 15자에 고유명사가 들어간 28자 이내 롱폼 제목",
  "description": "유튜브 설명글 (요약 + 해시태그 포함)",
  "tags": ["뉴스", "오늘의뉴스", "핵심만팩트체크", "경제뉴스", "미국증시"],
  "thumbnail_theme": "{default_thumb_theme}",
  "thumbnail_switch": "질서붕괴·반전",
  "thumbnail_top": "핵심대상",
  "thumbnail_line1": "A안 사건 액기스(5~9자)",
  "thumbnail_line2": "A안 레고 블록(5~10자)",
  "thumbnail_alts": [
    {{"switch": "기회·출구", "top": "핵심대상", "line1": "B안 사건 액기스(5~9자)", "line2": "B안 레고 블록(5~10자)"}},
    {{"switch": "현장·대사", "top": "핵심대상", "line1": "C안 사건 액기스(5~9자)", "line2": "C안 레고 블록(5~10자)"}}
  ],
  "community_poll": {{
    "question": "투표 질문 (45자 이내)",
    "options": ["선택지 1", "선택지 2", "선택지 3", "선택지 4"]
  }},
  "hook": {{
    "narration": "125~180자 전용 훅: 제목 일치 첫 문장 -> 맥락/이해관계 + 기사 {total_articles}건·시장 5종 대조(인풋 바이어스) -> 결론 보상 호기심 갭",
    "nametag_title": "핵심 대상 (12자 이내)",
    "nametag_sub": "오늘 분석 핵심 (20자 이내)",
    "broll_keywords": ["english hook keyword 1", "english hook keyword 2", "english hook keyword 3"],
    "highlight_words": ["키워드1", "키워드2"],
    "warn_words": ["위험단어1"]
  }},
  "long_scenes": [
    {{
      "category": "경제",
      "subtitle": "장면 핵심 제목 (22자 이내)",
      "nametag_title": "핵심 대상 (12자 이내)",
      "nametag_sub": "짧은 맥락 설명 (20자 이내)",
      "broll_keywords": ["english stock keyword 1", "english stock keyword 2", "english stock keyword 3"],
      "highlight_words": ["핵심단어1", "핵심단어2", "핵심단어3"],
      "warn_words": ["경고단어1", "경고단어2"],
      "narration": "단문 다큐멘터리 해설 대사",
      "cards": [
        {{"type": "twist", "top_text": "...", "bottom_text": "..."}},
        {{"type": "steps", "title": "...", "items": ["...", "...", "..."]}},
        {{"type": "compare", "title": "...", "left_label": "...", "left_text": "...", "right_label": "...", "right_text": "...", "symbol": "≠"}},
        {{"type": "check", "title": "오늘 확인할 기준", "items": ["...", "...", "..."]}}
      ]
    }}
  ],
  "shorts": {{
    "category": "경제",
    "title": "롱폼과 다른 이슈의 25자 이내 쇼츠 제목",
    "description": "쇼츠 설명글",
    "hook_text": "쇼츠 핵심 문구 (14자 이내)",
    "nametag_title": "핵심 대상 (12자 이내)",
    "nametag_sub": "짧은 맥락 (18자 이내)",
    "broll_keywords": ["english stock keyword 1", "english stock keyword 2"],
    "highlight_words": ["핵심단어1", "핵심단어2"],
    "warn_words": ["경고단어1"],
    "narration": "120~160자 초압축 다큐 대본",
    "cards": [
      {{"type": "twist", "top_text": "...", "bottom_text": "..."}},
      {{"type": "check", "title": "지금 확인할 기준", "items": ["...", "..."]}}
    ]
  }}
}}

long_scenes 배열은 정확히 7개(경제, IT, 연예, 국제, 정치, 사회, 결론 순서)여야 합니다. 경제·결론은 카드 4~5개, 나머지는 3~4개로 작성하세요."""

    if feedback:
        prompt += "\n\n[이전 대본의 문제 - 반드시 수정하고 근거 없는 내용은 빼세요]\n" + feedback

    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        temperature=0.78,
    )
    response = generate_content_with_fallback(
        model=PRIMARY_TEXT_MODEL,
        contents=prompt,
        config=config,
    )
    pkg = extract_json(getattr(response, "text", "") or "")

    long_scenes = pkg.get("long_scenes") or []
    if not long_scenes:
        raise RuntimeError("Gemini 응답에 long_scenes가 비어 있습니다.")

    normalized_scenes = []
    for idx, sc in enumerate(long_scenes[:7]):
        cat = str(sc.get("category") or (SCENE_ORDER[idx] if idx < len(SCENE_ORDER) else "이슈")).strip()
        narration = re.sub(r"[*_#`]+", "", str(sc.get("narration") or "")).strip()
        if not narration:
            continue
        subtitle = str(sc.get("subtitle") or f"{cat} 핵심 브리핑").strip()
        nt_title = str(sc.get("nametag_title") or cat).strip()[:16]
        nt_sub = str(sc.get("nametag_sub") or subtitle).strip()[:28]
        broll_kws = [str(k).strip() for k in (sc.get("broll_keywords") or []) if re.search(r"[A-Za-z]", str(k))][:3]
        if not broll_kws:
            broll_kws = CATEGORY_DEFAULT_BROLL.get(cat, ["city night skyline"])
        hl_words = [str(w).strip() for w in (sc.get("highlight_words") or []) if str(w).strip()][:8]
        wn_words = [str(w).strip() for w in (sc.get("warn_words") or []) if str(w).strip()][:6]
        cards = _normalize_cards(sc.get("cards"), cat, subtitle, narration, min_cards=3)

        normalized_scenes.append(
            {
                "category": cat,
                "subtitle": subtitle,
                "nametag_title": nt_title,
                "nametag_sub": nt_sub,
                "broll_keywords": broll_kws,
                "highlight_words": hl_words,
                "warn_words": wn_words,
                "narration": narration,
                "cards": cards,
            }
        )

    if not normalized_scenes:
        raise RuntimeError("유효한 long_scenes 낭독 대사가 없습니다.")

    normalized_scenes.sort(key=lambda x: SCENE_ORDER.index(x["category"]) if x["category"] in SCENE_ORDER else len(SCENE_ORDER))

    # 전용 0~20초 훅 정규화
    raw_hook = pkg.get("hook") or {}
    hook_nar = re.sub(r"[*_#`]+", "", str(raw_hook.get("narration") or "")).strip()
    if not hook_nar:
        hook_nar = (
            f"{str(pkg.get('title') or '').strip()}. "
            f"오늘 국내외 기사 {total_articles}건과 주요 시장 5종 흐름을 직접 대조했습니다. "
            "마지막 결론에서 오늘 바로 챙겨야 할 실전 기준을 공개합니다."
        )
    hook_kws = [str(k).strip() for k in (raw_hook.get("broll_keywords") or []) if re.search(r"[A-Za-z]", str(k))][:3]
    if not hook_kws:
        hook_kws = normalized_scenes[0]["broll_keywords"][:2] + CATEGORY_DEFAULT_BROLL["훅"][:1]
    hook_obj = {
        "category": "훅",
        "subtitle": str(pkg.get("title") or f"{TODAY_STR} 핵심 브리핑").strip()[:26],
        "nametag_title": str(raw_hook.get("nametag_title") or normalized_scenes[0]["nametag_title"]).strip()[:16],
        "nametag_sub": str(raw_hook.get("nametag_sub") or f"기사 {total_articles}건 · 시장 5종 대조").strip()[:28],
        "broll_keywords": hook_kws,
        "highlight_words": [str(w).strip() for w in (raw_hook.get("highlight_words") or []) if str(w).strip()][:6],
        "warn_words": [str(w).strip() for w in (raw_hook.get("warn_words") or []) if str(w).strip()][:4],
        "narration": hook_nar,
        "cards": [],
    }

    shorts = pkg.get("shorts") or {}
    sh_narration = re.sub(r"[*_#`]+", "", str(shorts.get("narration") or "")).strip()
    if not sh_narration:
        sh_narration = normalized_scenes[0]["narration"][:145]
    sh_hook = str(shorts.get("hook_text") or "다들 놓친 핵심 변수").strip()
    sh_kws = [str(k).strip() for k in (shorts.get("broll_keywords") or []) if re.search(r"[A-Za-z]", str(k))][:2]
    if not sh_kws:
        sh_kws = CATEGORY_DEFAULT_BROLL["경제"][:2]
    sh_cards = _normalize_cards(shorts.get("cards"), "경제", sh_hook, sh_narration, min_cards=2)[:2]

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
        thumb_alts.append({"switch": sw, "top": t_top, "line1": t_line1[:13], "line2": WINNING_HOOKS[sw][0][:13]})

    raw_poll = pkg.get("community_poll") or {}
    poll_q = str(raw_poll.get("question") or "오늘 가장 체감되는 뉴스 이슈는 무엇인가요?").strip()[:60]
    poll_opts = [str(o).strip()[:28] for o in (raw_poll.get("options") or []) if str(o).strip()][:4]
    if len(poll_opts) < 2:
        poll_opts = ["환율·물가 부담", "금리·대출 이자", "증시·반도체 흐름", "부동산·정책 변화"]

    return {
        "title": str(pkg.get("title") or f"{TODAY_STR} 오늘의 핵심 뉴스").strip(),
        "description": str(pkg.get("description") or f"{TODAY_STR} 주요 뉴스 다큐 브리핑").strip(),
        "tags": pkg.get("tags") or ["오늘의뉴스", "경제뉴스", "미국증시", CHANNEL_NAME],
        "thumbnail_theme": thumb_theme,
        "thumbnail_switch": t_switch,
        "thumbnail_top": t_top,
        "thumbnail_line1": t_line1[:13],
        "thumbnail_line2": t_line2[:13],
        "thumbnail_alts": thumb_alts,
        "community_poll": {"question": poll_q, "options": poll_opts},
        "hook": hook_obj,
        "long_scenes": normalized_scenes,
        "shorts": {
            "category": "경제",
            "title": str(shorts.get("title") or f"{TODAY_STR} 핵심 뉴스 브리핑").strip(),
            "description": str(shorts.get("description") or "전체 내용은 풀버전에서 확인하세요.").strip(),
            "hook_text": sh_hook[:16],
            "nametag_title": str(shorts.get("nametag_title") or "경제 핵심 브리핑").strip()[:16],
            "nametag_sub": str(shorts.get("nametag_sub") or sh_hook).strip()[:26],
            "broll_keywords": sh_kws,
            "highlight_words": [str(w).strip() for w in (shorts.get("highlight_words") or []) if str(w).strip()][:5],
            "warn_words": [str(w).strip() for w in (shorts.get("warn_words") or []) if str(w).strip()][:4],
            "narration": sh_narration,
            "cards": sh_cards,
        },
    }


# ============================================================
# 7-2. 자동 검사 (미스터비스트 훅·사이클·지루한 구간·숫자·팩트체크)
# ============================================================
LENGTH_RANGE = {
    "경제": (540, 960),
    "IT": (660, 1120),
    "연예": (420, 780),
    "국제": (700, 1150),
    "정치": (620, 1050),
    "사회": (620, 1050),
    "결론": (1080, 1650),
}
HOOK_LENGTH_RANGE = (85, 210)
SHORTS_LENGTH_RANGE = (95, 200)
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
    "내일 다시 뵙",
    "오늘 준비한 소식은 여기까지",
    "여기까지입니다",
    "여기까지야",
    "다음에 또 보자",
    "구독과 좋아요",
    "시청해 주셔서",
    "감사합니다",
    "마무리하겠습니다",
    "마무리할게",
)
DULL_TRANSITIONS = (
    "지켜봐야 합니다",
    "우려됩니다",
    "꼼꼼히 따져봐야 합니다",
    "이어서 살펴보겠습니다",
    "다음은 ",
)


def _korean_roots(text: str) -> set[str]:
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
            return [
                t
                for k, x in v.items()
                if k not in ("type", "symbol", "category", "broll_keywords", "highlight_words", "warn_words")
                for t in flat(x)
            ]
        if isinstance(v, list):
            return [t for x in v for t in flat(x)]
        return []

    out = [
        ("제목/썸네일", " / ".join(pkg[k] for k in ("title", "thumbnail_top", "thumbnail_line1", "thumbnail_line2"))),
        ("훅", pkg["hook"]["narration"]),
        ("설명", pkg["description"]),
    ]
    out += [(sc["category"], " / ".join(flat(sc))) for sc in pkg["long_scenes"]]
    out.append(("쇼츠", " / ".join(flat(pkg["shorts"]))))
    return out


def check_numbers(pkg: dict, sources: str) -> list[str]:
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

    # 1) 전용 훅 (0~20초) 길이·금지어·제목 일치(MrBeast Step 1)
    hook_nar = pkg["hook"]["narration"]
    if not HOOK_LENGTH_RANGE[0] <= len(hook_nar) <= HOOK_LENGTH_RANGE[1]:
        issues.append(f"[훅] 분량 {len(hook_nar)}자 (20초 이내 기준 {HOOK_LENGTH_RANGE[0]}~{HOOK_LENGTH_RANGE[1]}자)")
    if re.search(r"안녕|핵심만팩트체크|알아보겠습니다|정리해\s?드리겠습니다|오늘은\s", hook_nar[:45]):
        issues.append(f"[훅] 첫 5초 금지 인사/예고 포함('{hook_nar[:28]}...') -> 제목 핵심 사건으로 바로 시작하세요")
    if not (_korean_roots(pkg["title"]) & _korean_roots(hook_nar[:80])):
        issues.append("[훅] 첫 문장이 제목의 핵심 단어·약속과 연결되지 않습니다(미스터비스트 1단계 위반)")

    # 2) 7개 에너지 사이클 분량 및 누락 체크
    for sc in pkg["long_scenes"]:
        lo, hi = LENGTH_RANGE.get(sc["category"], (0, 10**6))
        if not lo <= len(sc["narration"]) <= hi:
            issues.append(f"[{sc['category']}] 분량 {len(sc['narration'])}자 (기준 {lo}~{hi}자)")
        for dull in DULL_TRANSITIONS:
            if dull in sc["narration"][-80:] or (dull.strip() == "다음은" and sc["narration"].startswith("다음은")):
                issues.append(f"[{sc['category']}] 지루한/막연한 표현('{dull.strip()}') -> 반전 팩트 또는 구체적 기준 제시로 교체")
    missing = [c for c in SCENE_ORDER if c not in [sc["category"] for sc in pkg["long_scenes"]]]
    if missing:
        issues.append(f"빠진 장면: {', '.join(missing)}")

    # 3) 쇼츠 15~20초 기준
    sh_len = len(pkg["shorts"]["narration"])
    if not SHORTS_LENGTH_RANGE[0] <= sh_len <= SHORTS_LENGTH_RANGE[1]:
        issues.append(f"[쇼츠] 분량 {sh_len}자 (15~20초 기준 {SHORTS_LENGTH_RANGE[0]}~{SHORTS_LENGTH_RANGE[1]}자)")

    # 4) 마지막 결론 하이 노트 보호 (엔딩 꼬리 금지)
    last_tail = pkg["long_scenes"][-1]["narration"][-140:]
    for sig in BANNED_ENDING_SIGNALS:
        if sig in last_tail:
            issues.append(f"[엔딩] 끝나는 신호('{sig}') 포함 -> 하이 노트 직후 마무리 멘트 없이 끝내세요")

    # 5) 제목·썸네일 금지 상투어 및 통째 복붙만 차단 (1~2개 앵커 명사 공유는 기대 일치용으로 허용)
    alt_str = " / ".join(f"{a['line1']} {a['line2']}" for a in pkg.get("thumbnail_alts", []))
    thumb_all = f"{pkg['title']} / {pkg['thumbnail_top']} / {pkg['thumbnail_line1']} / {pkg['thumbnail_line2']} / {alt_str} / {pkg['shorts']['title']} / {pkg['shorts']['hook_text']}"
    for bad in BANNED_CLICHES:
        if bad in thumb_all:
            issues.append(f"[제목/썸네일] 금지된 상투어 포함: '{bad}'")
    overlap = _korean_roots(pkg["title"]) & _korean_roots(f"{pkg['thumbnail_line1']} {pkg['thumbnail_line2']}")
    if len(overlap) >= 3:
        issues.append(f"[제목/썸네일] 제목 문구를 과하게 그대로 복사함({', '.join(sorted(overlap))})")

    for where, text in _script_texts(pkg):
        hit = re.search(r"목표\s?주?가|매수\s?타이밍|매도\s?타이밍|추천\s?종목|수익\s?보장|지금\s?(사세요|사야|팔아야|담아)|내\s?한마디", text)
        if hit:
            issues.append(f"[{where}] 금지 표현: {hit.group()}")
    return issues


def check_with_ai(pkg: dict, sources: str) -> list[str]:
    script = "\n".join(f"[{w}] {t}" for w, t in _script_texts(pkg))
    prompt = f"""당신은 깐깐한 팩트체커입니다. 아래 [근거]만 사용해 [대본]을 검사하세요.
영문 헤드라인을 한국어로 자연스럽게 번역·요약한 것은 정상입니다.
문제로 볼 것: 근거에 없는 사건·발언·원인 설명, 올랐다/내렸다 방향 오류, 사람·기관 혼동, 종목 추천이나 주가 전망 단정,
기사에 없는 '큰손 매도·급변·손절' 허위 사실, 지어낸 1인칭 개인 경험담.
비유, 일반 용어 설명, 실전 대처 기준, 질문, 실제 수집 건수를 밝힌 분석 안내, 기사 방향에 맞는 썸네일 강조 카피는 문제가 아닙니다.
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
    all_rows = [r for rows in news_data.values() for r in rows]
    total_articles = len(all_rows)
    headlines = "\n".join(f"- {r['title']}" for r in all_rows)
    sources = (
        f"{headlines}\n{market}\n"
        f"[실제 분석 자료] 국내외 기사 {total_articles}건, 주요 시장 5종\n"
        f"[오늘] {TODAY_STR}"
    )
    best, feedback = None, ""
    for attempt in range(2):
        try:
            pkg = generate_story_package(news_data, market, total_articles, feedback)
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
# 8. ElevenLabs TTS 생성 + 1.15배속 변환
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
            "stability": 0.42,
            "similarity_boost": 0.78,
            "style": 0.38,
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


def compute_sub_durations(audio_path: str, sub_chunks: list[str]) -> tuple[list[float], float]:
    audio = AudioSegment.from_file(audio_path)
    total_sec = len(audio) / 1000.0
    if total_sec <= 0:
        raise RuntimeError(f"오디오 길이가 0입니다: {audio_path}")
    if not sub_chunks:
        return [total_sec], total_sec
    weights = [max(len(re.sub(r"\s+", "", c)), 1) for c in sub_chunks]
    total_w = sum(weights)
    durs = [total_sec * (w / total_w) for w in weights]
    return durs, total_sec


# ============================================================
# 9. 다크 다큐멘터리 + 3~5초 하드 컷 B-roll + 키네틱 3색 자막 엔진
# ============================================================
def _lerp_color(c1, c2, t: float):
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


def get_dark_canvas(width: int, height: int, tint_rgb: tuple[int, int, int] | None = None) -> Image.Image:
    key = (width, height, tint_rgb)
    if key in DARK_BG_CACHE:
        return DARK_BG_CACHE[key].copy()

    center_c = _lerp_color(DOC_BG_CENTER, tint_rgb, 0.42) if tint_rgb else DOC_BG_CENTER
    gw, gh = (64, 36) if width >= height else (36, 64)
    grad = Image.new("RGB", (gw, gh))
    px = grad.load()
    for y in range(gh):
        dy = (y / max(gh - 1, 1) - 0.45) * 1.5
        for x in range(gw):
            dx = (x / max(gw - 1, 1) - 0.50) * 1.35
            dist = min(1.0, math.sqrt(dx * dx + dy * dy))
            px[x, y] = _lerp_color(center_c, DOC_BG_EDGE, dist ** 1.32)
    bg = grad.resize((width, height), resample=Image.BICUBIC).convert("RGBA")

    grid = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grid)
    step = 64
    for gx in range(32, width, step):
        for gy in range(32, height, step):
            gd.ellipse((gx - 1, gy - 1, gx + 1, gy + 1), fill=(145, 162, 192, 26))
    bg = Image.alpha_composite(bg, grid)
    DARK_BG_CACHE[key] = bg
    return bg.copy()


def _create_broll_scrim(
    width: int,
    height: int,
    mode: str,
    tint_rgb: tuple[int, int, int] | None = None,
) -> Image.Image:
    """실사 B-roll 위 상·하단 다크 그라데이션 (첫 0~5초 훅에서는 썸네일 테마 색감 틴트 적용)"""
    scrim_1d = Image.new("RGBA", (1, height), (0, 0, 0, 0))
    px = scrim_1d.load()
    top_end = int(height * (0.24 if mode == "long" else 0.22))
    bot_start = int(height * (0.58 if mode == "long" else 0.54))
    base_rgb = _lerp_color((6, 8, 12), tint_rgb, 0.35) if tint_rgb else (6, 8, 12)
    for y in range(height):
        if y < top_end:
            ratio = 1.0 - (y / max(top_end, 1))
            a = int(172 * (ratio ** 1.35))
        elif y > bot_start:
            ratio = (y - bot_start) / max(height - bot_start - 1, 1)
            a = int(232 * (ratio ** 1.18))
        else:
            a = 82 if tint_rgb else 44
        px[0, y] = (base_rgb[0], base_rgb[1], base_rgb[2], a)
    return scrim_1d.resize((width, height), resample=Image.BILINEAR)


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


def _draw_vector_check_badge(draw: ImageDraw.ImageDraw, cx: int, cy: int, r: int = 28, bg_rgb=DOC_GREEN):
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=bg_rgb + (255,))
    pts = [
        (cx - int(r * 0.42), cy + int(r * 0.02)),
        (cx - int(r * 0.10), cy + int(r * 0.32)),
        (cx + int(r * 0.44), cy - int(r * 0.30)),
    ]
    draw.line(pts, fill=(10, 14, 18, 255), width=max(5, r // 5), joint="curve")


def _draw_vector_symbol_badge(draw: ImageDraw.ImageDraw, cx: int, cy: int, r: int, symbol: str):
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=DOC_BG_EDGE + (255,), outline=DOC_BORDER + (255,), width=4)
    if symbol == "≠":
        w_bar = int(r * 0.44)
        gap = int(r * 0.18)
        lw = max(6, r // 7)
        draw.line([(cx - w_bar, cy - gap), (cx + w_bar, cy - gap)], fill=DOC_TEXT + (255,), width=lw)
        draw.line([(cx - w_bar, cy + gap), (cx + w_bar, cy + gap)], fill=DOC_TEXT + (255,), width=lw)
        draw.line([(cx - int(r * 0.26), cy + int(r * 0.42)), (cx + int(r * 0.26), cy - int(r * 0.42))], fill=DOC_CORAL + (255,), width=lw)
    else:
        _draw_centered_text(draw, (cx - r, cy - r, cx + r, cy + r), "VS", load_korean_font(int(r * 0.80)), DOC_GREEN + (255,))


def _draw_doc_chrome(
    img: Image.Image,
    source_label: str,
    mode: str,
    show_nametag: bool = False,
    nt_title: str = "",
    nt_sub: str = "",
    accent_rgb: tuple[int, int, int] = DOC_GREEN,
    top_strip_badge: str = "",
):
    w, _ = img.size
    draw = ImageDraw.Draw(img)
    if mode == "long":
        sf = load_korean_font(24)
        sbb = draw.textbbox((0, 0), source_label, font=sf)
        sw = (sbb[2] - sbb[0]) + 28
        draw.rounded_rectangle([(56, 42), (56 + sw, 82)], radius=8, fill=(10, 14, 20, 170))
        draw.text((70 - sbb[0], 62 - (sbb[3] - sbb[1]) // 2 - sbb[1]), source_label, font=sf, fill=(220, 226, 236, 240))

        wf = load_korean_font(26)
        wbb = draw.textbbox((0, 0), CHANNEL_NAME, font=wf)
        draw.text((w - (wbb[2] - wbb[0]) - 56, 48), CHANNEL_NAME, font=wf, fill=(208, 216, 228, 195))

        if show_nametag and nt_title:
            tf = load_korean_font(42)
            sub_f = load_korean_font(28)
            t_w = _text_width(draw, nt_title, tf)
            s_w = _text_width(draw, nt_sub, sub_f) if nt_sub else 0
            box_w = int(min(1080, max(t_w, s_w) + 56))
            box_h = 114 if nt_sub else 72
            bx0, by0 = 56, 110
            draw.rounded_rectangle([(bx0, by0), (bx0 + box_w, by0 + box_h)], radius=10, fill=(10, 13, 18, 190))
            draw.rectangle([(bx0, by0), (bx0 + 8, by0 + box_h)], fill=accent_rgb + (255,))
            draw.text((bx0 + 28, by0 + 16), nt_title, font=tf, fill=DOC_TEXT + (255,))
            if nt_sub:
                draw.text((bx0 + 28, by0 + 68), nt_sub, font=sub_f, fill=DOC_MUTED + (255,))

        # 첫 0~5초 전용: 썸네일 상단 뱃지를 그대로 미러링해 시각적 일치감 강화
        if top_strip_badge:
            bf = load_korean_font(44)
            bbb = draw.textbbox((0, 0), top_strip_badge, font=bf)
            bw = (bbb[2] - bbb[0]) + 54
            bh = (bbb[3] - bbb[1]) + 28
            bx0 = (w - bw) // 2
            by0 = 250
            draw.rounded_rectangle([(bx0, by0), (bx0 + bw, by0 + bh)], radius=14, fill=accent_rgb + (245,))
            _draw_centered_text(draw, (bx0, by0, bx0 + bw, by0 + bh), top_strip_badge, bf, (255, 255, 255, 255))
    else:
        sf = load_korean_font(28)
        sbb = draw.textbbox((0, 0), source_label, font=sf)
        sw = (sbb[2] - sbb[0]) + 32
        draw.rounded_rectangle([(56, 152), (56 + sw, 200)], radius=10, fill=(10, 14, 20, 175))
        draw.text((72 - sbb[0], 176 - (sbb[3] - sbb[1]) // 2 - sbb[1]), source_label, font=sf, fill=(224, 230, 240, 240))

        wf = load_korean_font(28)
        wbb = draw.textbbox((0, 0), CHANNEL_NAME, font=wf)
        draw.text((w - (wbb[2] - wbb[0]) - 56, 160), CHANNEL_NAME, font=wf, fill=(208, 216, 228, 195))

        if show_nametag and nt_title:
            tf = load_korean_font(44)
            sub_f = load_korean_font(30)
            t_w = _text_width(draw, nt_title, tf)
            s_w = _text_width(draw, nt_sub, sub_f) if nt_sub else 0
            box_w = int(min(w - 112, max(t_w, s_w) + 56))
            box_h = 122 if nt_sub else 74
            bx0, by0 = 56, 228
            draw.rounded_rectangle([(bx0, by0), (bx0 + box_w, by0 + box_h)], radius=12, fill=(10, 13, 18, 190))
            draw.rectangle([(bx0, by0), (bx0 + 8, by0 + box_h)], fill=accent_rgb + (255,))
            draw.text((bx0 + 28, by0 + 18), nt_title[:16], font=tf, fill=DOC_TEXT + (255,))
            if nt_sub:
                draw.text((bx0 + 28, by0 + 72), nt_sub[:24], font=sub_f, fill=DOC_MUTED + (255,))


def _pick_word_color(word: str, highlight_words: list[str], warn_words: list[str]) -> tuple[int, int, int]:
    """키네틱 3색 의미 강조: 숫자/금액=앰버, 위기/반전=코랄, 핵심 해법=에메랄드"""
    clean = re.sub(r"[^0-9가-힣A-Za-z%]", "", word)
    if not clean:
        return DOC_TEXT
    if re.search(r"\d+(?:조|억|만|천|원|곳|개|명|년|월|일|배|%|퍼센트|건|종)", clean):
        return DOC_AMBER
    for ww in warn_words:
        ww_clean = re.sub(r"[^0-9가-힣A-Za-z%]", "", str(ww))
        if len(ww_clean) >= 2 and ww_clean in clean:
            return DOC_CORAL
    if any(ch in word for ch in ('"', "“", "”")):
        return DOC_AMBER
    for hw in highlight_words:
        hw_clean = re.sub(r"[^0-9가-힣A-Za-z%]", "", str(hw))
        if len(hw_clean) >= 2 and hw_clean in clean:
            return DOC_GREEN
    return DOC_TEXT


def _draw_kinetic_subtitle(
    img: Image.Image,
    text: str,
    mode: str,
    highlight_words: list[str],
    warn_words: list[str],
    high_energy: bool = False,
):
    """미스터비스트 분석 반영: 짧고 빠른 무박스 키네틱 자막 + 에너지별 크기 조절 + 3색 강조"""
    clean = " ".join(str(text or "").split())
    if not clean:
        return
    w, h = img.size
    draw = ImageDraw.Draw(img)

    if mode == "long":
        max_w = 1580
        fsize = 70 if high_energy else 58
        sf = load_korean_font(fsize)
        lines = wrap_text(draw, clean, sf, max_w, stroke_width=4)
        if len(lines) > 2:
            fsize = 56 if high_energy else 48
            sf = load_korean_font(fsize)
            lines = wrap_text(draw, clean, sf, max_w, stroke_width=4)[:2]
        line_gap = 18
        y_bottom = h - 86 if high_energy else h - 76
    else:
        max_w = w - 140
        fsize = 76 if high_energy else 66
        sf = load_korean_font(fsize)
        lines = wrap_text(draw, clean, sf, max_w, stroke_width=4)
        if len(lines) > 2:
            fsize = 62 if high_energy else 54
            sf = load_korean_font(fsize)
            lines = wrap_text(draw, clean, sf, max_w, stroke_width=4)[:2]
        line_gap = 20
        y_bottom = 1430

    space_w = _text_width(draw, " ", sf, stroke_width=0)
    line_heights = []
    for ln in lines:
        bb = draw.textbbox((0, 0), ln, font=sf, stroke_width=4)
        line_heights.append((bb[3] - bb[1], bb[1]))
    total_h = sum(lh for lh, _ in line_heights) + max(len(lines) - 1, 0) * line_gap
    cy = y_bottom - total_h

    for ln, (lh, top_off) in zip(lines, line_heights):
        words = ln.split(" ")
        word_widths = [_text_width(draw, wd, sf, stroke_width=0) for wd in words]
        total_lw = sum(word_widths) + space_w * max(len(words) - 1, 0)
        cx = (w - total_lw) / 2.0
        for wd, wd_w in zip(words, word_widths):
            color = _pick_word_color(wd, highlight_words, warn_words)
            y_draw = cy - top_off
            draw.text((cx + 4, y_draw + 5), wd, font=sf, fill=(0, 0, 0, 235), stroke_width=4, stroke_fill=(0, 0, 0, 235))
            draw.text((cx, y_draw), wd, font=sf, fill=color + (255,), stroke_width=3, stroke_fill=(0, 0, 0, 240))
            cx += wd_w + space_w
        cy += lh + line_gap


def _draw_dark_card_box(img: Image.Image, box: tuple[int, int, int, int], fill_rgb=DOC_CARD, outline_rgb=DOC_BORDER, width=2, radius=20):
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle(box, radius=radius, fill=fill_rgb + (255,), outline=outline_rgb + (255,), width=width)


def _render_diagram_long(
    spec: dict,
    category: str,
    accent_rgb: tuple[int, int, int] = DOC_GREEN,
    tint_rgb: tuple[int, int, int] | None = None,
) -> Image.Image:
    w, h = 1920, 1080
    img = get_dark_canvas(w, h, tint_rgb=tint_rgb)
    draw = ImageDraw.Draw(img)
    ctype = spec["type"]

    if ctype == "opening":
        draw.rectangle([(180, 310), (194, 665)], fill=accent_rgb + (255,))
        draw.text((238, 318), f"{category} · 핵심 브리핑", font=load_korean_font(40), fill=accent_rgb + (255,))
        tf = load_korean_font(96)
        t_lines = wrap_text(draw, spec["title"], tf, 1460)[:3]
        ty = 402
        for ln in t_lines:
            draw.text((238, ty), ln, font=tf, fill=DOC_TEXT + (255,))
            bb = draw.textbbox((0, 0), ln, font=tf)
            ty += (bb[3] - bb[1]) + 24

    elif ctype == "twist":
        _draw_wrapped_centered(draw, (160, 215, 1760, 435), spec["top_text"], load_korean_font(70), DOC_MUTED + (255,), max_lines=2)
        draw.rounded_rectangle([(860, 464), (1060, 472)], radius=4, fill=DOC_CORAL + (255,))
        _draw_wrapped_centered(draw, (120, 500, 1800, 770), spec["bottom_text"], load_korean_font(96), DOC_AMBER + (255,), max_lines=2)

    elif ctype == "steps":
        _draw_centered_text(draw, (140, 130, 1780, 220), spec["title"], load_korean_font(62), DOC_TEXT + (255,))
        items = spec["items"]
        illusts = spec.get("illusts") or []
        reveal = spec.get("reveal", len(items))
        n_total = len(items)
        card_w = 490 if n_total == 3 else 700
        gap = 88 if n_total == 3 else 110
        total_w = card_w * n_total + gap * (n_total - 1)
        start_x = (w - total_w) // 2
        cy0, cy1 = 290, 760

        for i in range(n_total):
            cx0 = start_x + i * (card_w + gap)
            cx1 = cx0 + card_w
            if i > 0:
                ax0, ax1 = cx0 - gap + 12, cx0 - 12
                ay = (cy0 + cy1) // 2
                col = DOC_GREEN if i + 1 <= reveal else DOC_BORDER
                draw.line([(ax0, ay), (ax1, ay)], fill=col + (255,), width=6)
                draw.polygon([(ax1 + 4, ay), (ax1 - 16, ay - 12), (ax1 - 16, ay + 12)], fill=col + (255,))

            if i + 1 > reveal:
                _draw_dark_card_box(img, (cx0, cy0, cx1, cy1), fill_rgb=(15, 18, 26), outline_rgb=(32, 38, 50), width=2)
                continue

            is_active = (i + 1 == reveal)
            border_c = DOC_GREEN if is_active else DOC_BORDER
            _draw_dark_card_box(img, (cx0, cy0, cx1, cy1), fill_rgb=DOC_CARD, outline_rgb=border_c, width=4 if is_active else 2)
            draw = ImageDraw.Draw(img)

            draw.text((cx0 + 36, cy0 + 28), f"0{i + 1}", font=load_korean_font(44), fill=(DOC_GREEN if is_active else DOC_MUTED) + (255,))
            illust_path = illusts[i] if i < len(illusts) else None
            has_illust = bool(illust_path and os.path.exists(illust_path))
            if has_illust:
                try:
                    art = Image.open(illust_path).convert("RGBA")
                    art.thumbnail((150, 150), RESAMPLE)
                    img.alpha_composite(art, ((cx0 + cx1 - art.width) // 2, cy0 + 96))
                    draw = ImageDraw.Draw(img)
                except Exception:
                    has_illust = False

            txt_col = DOC_TEXT if is_active else (206, 214, 226)
            if has_illust:
                _draw_wrapped_centered(draw, (cx0 + 28, cy0 + 266, cx1 - 28, cy1 - 28), items[i], load_korean_font(42), txt_col + (255,), line_gap=14, max_lines=3)
            else:
                _draw_wrapped_centered(draw, (cx0 + 30, cy0 + 120, cx1 - 30, cy1 - 40), items[i], load_korean_font(48), txt_col + (255,), line_gap=18, max_lines=4)

    elif ctype == "compare":
        _draw_centered_text(draw, (140, 130, 1780, 220), spec["title"], load_korean_font(62), DOC_TEXT + (255,))
        is_neq = spec.get("symbol") == "≠"
        right_bg = DOC_CARD_WARN if is_neq else DOC_CARD_ALT
        right_bd = DOC_CORAL if is_neq else DOC_GREEN
        _draw_dark_card_box(img, (150, 280, 885, 760), fill_rgb=DOC_CARD, outline_rgb=DOC_BORDER, width=2, radius=24)
        _draw_dark_card_box(img, (1035, 280, 1770, 760), fill_rgb=right_bg, outline_rgb=right_bd, width=4, radius=24)
        draw = ImageDraw.Draw(img)

        _draw_centered_text(draw, (200, 325, 835, 395), spec["left_label"], load_korean_font(38), DOC_MUTED + (255,))
        _draw_wrapped_centered(draw, (195, 420, 840, 710), spec["left_text"], load_korean_font(54), DOC_TEXT + (255,), line_gap=20, max_lines=3)
        _draw_centered_text(draw, (1085, 325, 1720, 395), spec["right_label"], load_korean_font(38), right_bd + (255,))
        _draw_wrapped_centered(draw, (1080, 420, 1725, 710), spec["right_text"], load_korean_font(54), DOC_TEXT + (255,), line_gap=20, max_lines=3)
        _draw_vector_symbol_badge(draw, 960, 520, 54, spec.get("symbol", "VS"))

    elif ctype == "stat":
        _draw_dark_card_box(img, (260, 190, 1660, 760), fill_rgb=DOC_CARD, outline_rgb=DOC_AMBER, width=3, radius=28)
        draw = ImageDraw.Draw(img)
        _draw_centered_text(draw, (310, 240, 1610, 310), spec["eyebrow"], load_korean_font(44), DOC_MUTED + (255,))
        big_f = load_korean_font(176)
        for fsize in (180, 156, 136, 116, 96, 80):
            cand = load_korean_font(fsize)
            if _text_width(draw, spec["big_text"], cand) <= 1260:
                big_f = cand
                break
        _draw_centered_text(draw, (290, 330, 1630, 590), spec["big_text"], big_f, DOC_AMBER + (255,))
        draw.rounded_rectangle([(870, 608), (1050, 616)], radius=4, fill=DOC_GREEN + (255,))
        _draw_wrapped_centered(draw, (310, 636, 1610, 738), spec["caption"], load_korean_font(48), DOC_TEXT + (255,), max_lines=2)

    elif ctype == "check":
        _draw_centered_text(draw, (140, 130, 1780, 218), spec["title"], load_korean_font(62), DOC_TEXT + (255,))
        row_h, gap, start_y = 148, 28, 265
        for i, it in enumerate(spec["items"][:3]):
            ry0 = start_y + i * (row_h + gap)
            ry1 = ry0 + row_h
            _draw_dark_card_box(img, (220, ry0, 1700, ry1), fill_rgb=DOC_CARD, outline_rgb=DOC_GREEN if i == 0 else DOC_BORDER, width=2, radius=18)
            draw = ImageDraw.Draw(img)
            _draw_vector_check_badge(draw, 294, (ry0 + ry1) // 2, r=28, bg_rgb=DOC_GREEN)
            it_f = load_korean_font(46)
            lines = wrap_text(draw, it, it_f, 1300)[:2]
            lh_total = sum(draw.textbbox((0, 0), ln, font=it_f)[3] - draw.textbbox((0, 0), ln, font=it_f)[1] for ln in lines) + (len(lines) - 1) * 10
            ty = ry0 + (row_h - lh_total) // 2
            for ln in lines:
                bb = draw.textbbox((0, 0), ln, font=it_f)
                draw.text((356, ty - bb[1]), ln, font=it_f, fill=DOC_TEXT + (255,))
                ty += (bb[3] - bb[1]) + 10

    _draw_doc_chrome(img, f"핵심 도식 · {category}", mode="long", accent_rgb=accent_rgb)
    return img


def _render_diagram_shorts(
    spec: dict,
    category: str,
    accent_rgb: tuple[int, int, int] = DOC_GREEN,
    tint_rgb: tuple[int, int, int] | None = None,
) -> Image.Image:
    w, h = 1080, 1920
    img = get_dark_canvas(w, h, tint_rgb=tint_rgb)
    draw = ImageDraw.Draw(img)
    ctype = spec["type"]

    if ctype == "opening":
        draw.rectangle([(84, 540), (96, 860)], fill=accent_rgb + (255,))
        _draw_wrapped_centered(draw, (124, 520, w - 84, 900), spec["title"], load_korean_font(86), DOC_TEXT + (255,), line_gap=24, max_lines=3)
    elif ctype == "twist":
        _draw_wrapped_centered(draw, (80, 420, w - 80, 680), spec["top_text"], load_korean_font(62), DOC_MUTED + (255,), max_lines=3)
        draw.rounded_rectangle([(440, 716), (640, 726)], radius=5, fill=DOC_CORAL + (255,))
        _draw_wrapped_centered(draw, (80, 760, w - 80, 1120), spec["bottom_text"], load_korean_font(88), DOC_AMBER + (255,), max_lines=3)
    elif ctype == "stat":
        _draw_dark_card_box(img, (80, 420, w - 80, 1120), fill_rgb=DOC_CARD, outline_rgb=DOC_AMBER, width=4, radius=32)
        draw = ImageDraw.Draw(img)
        _draw_wrapped_centered(draw, (120, 470, w - 120, 590), spec["eyebrow"], load_korean_font(44), DOC_MUTED + (255,), max_lines=2)
        big_f = load_korean_font(148)
        for fsize in (152, 132, 112, 92, 74):
            cand = load_korean_font(fsize)
            if _text_width(draw, spec["big_text"], cand) <= w - 240:
                big_f = cand
                break
        _draw_centered_text(draw, (110, 610, w - 110, 880), spec["big_text"], big_f, DOC_AMBER + (255,))
        _draw_wrapped_centered(draw, (120, 910, w - 120, 1080), spec["caption"], load_korean_font(48), DOC_TEXT + (255,), max_lines=3)
    else:
        _draw_centered_text(draw, (80, 360, w - 80, 450), spec.get("title", "지금 확인할 기준"), load_korean_font(62), DOC_TEXT + (255,))
        items = spec.get("items") or []
        row_h, gap, start_y = 210, 34, 490
        for i, it in enumerate(items[:3]):
            ry0 = start_y + i * (row_h + gap)
            ry1 = ry0 + row_h
            _draw_dark_card_box(img, (76, ry0, w - 76, ry1), fill_rgb=DOC_CARD, outline_rgb=DOC_GREEN if i == 0 else DOC_BORDER, width=3, radius=24)
            draw = ImageDraw.Draw(img)
            _draw_vector_check_badge(draw, 152, (ry0 + ry1) // 2, r=32, bg_rgb=DOC_GREEN)
            _draw_wrapped_centered(draw, (216, ry0 + 24, w - 110, ry1 - 24), it, load_korean_font(48), DOC_TEXT + (255,), max_lines=3)

    _draw_doc_chrome(img, f"핵심 도식 · {category}", mode="shorts", accent_rgb=accent_rgb)
    return img


def _render_broll_overlay_png(
    w: int,
    h: int,
    mode: str,
    source_label: str,
    sub_text: str,
    highlight_words: list[str],
    warn_words: list[str],
    out_png: str,
    scrim_cache: dict,
    high_energy: bool = False,
    tint_rgb: tuple[int, int, int] | None = None,
    accent_rgb: tuple[int, int, int] = DOC_GREEN,
    show_nametag: bool = False,
    nt_title: str = "",
    nt_sub: str = "",
    top_strip_badge: str = "",
) -> str:
    key = (w, h, mode, tint_rgb)
    if key not in scrim_cache:
        scrim_cache[key] = _create_broll_scrim(w, h, mode, tint_rgb=tint_rgb)
    ov = scrim_cache[key].copy()
    _draw_doc_chrome(
        ov, source_label, mode=mode, show_nametag=show_nametag,
        nt_title=nt_title, nt_sub=nt_sub, accent_rgb=accent_rgb, top_strip_badge=top_strip_badge,
    )
    _draw_kinetic_subtitle(ov, sub_text, mode=mode, highlight_words=highlight_words, warn_words=warn_words, high_energy=high_energy)
    ov.save(out_png, format="PNG")
    return out_png


def _group_chunks_for_cuts(
    chunk_texts: list[str],
    chunk_durs: list[float],
    target_shot_sec: float = 4.0,
) -> list[tuple[list[str], list[float]]]:
    """미스터비스트 3~5초 컷 전환 리듬: 자막 청크들을 3.5~5초 단위 서브샷으로 분할"""
    groups = []
    cur_t, cur_d, acc = [], [], 0.0
    for txt, dur in zip(chunk_texts, chunk_durs):
        cur_t.append(txt)
        cur_d.append(dur)
        acc += dur
        if acc >= target_shot_sec:
            groups.append((cur_t, cur_d))
            cur_t, cur_d, acc = [], [], 0.0
    if cur_t:
        if groups and acc < 1.8:
            groups[-1][0].extend(cur_t)
            groups[-1][1].extend(cur_d)
        else:
            groups.append((cur_t, cur_d))
    return groups


def _assign_chunks_to_blocks(n_chunks: int, block_defs: list[tuple]) -> list[tuple[tuple, list[int]]]:
    if n_chunks <= 0 or not block_defs:
        return []
    active = list(block_defs)
    while len(active) > n_chunks and len(active) > 1:
        drop_idx = next((i for i in range(len(active) - 1, 0, -1) if active[i][0] == "broll"), len(active) - 1)
        active.pop(drop_idx)

    k = len(active)
    weights = [max(0.2, _safe_float(b[2], 1.0)) for b in active]
    total_w = sum(weights)
    counts = [1] * k
    remain = n_chunks - k
    if remain > 0:
        raw = [remain * w / total_w for w in weights]
        extra = [int(x) for x in raw]
        leftover = remain - sum(extra)
        order = sorted(range(k), key=lambda i: raw[i] - extra[i], reverse=True)
        for i in order[:leftover]:
            extra[i] += 1
        counts = [counts[i] + extra[i] for i in range(k)]

    out = []
    cur = 0
    for b, cnt in zip(active, counts):
        out.append((b, list(range(cur, cur + cnt))))
        cur += cnt
    return out


def _render_video_segment_diagram(
    spec: dict,
    category: str,
    mode: str,
    chunk_texts: list[str],
    chunk_durs: list[float],
    highlight_words: list[str],
    warn_words: list[str],
    seg_prefix: str,
    out_mp4: str,
    high_energy: bool = False,
    accent_rgb: tuple[int, int, int] = DOC_GREEN,
    tint_rgb: tuple[int, int, int] | None = None,
) -> str:
    w, h = (1920, 1080) if mode == "long" else (1080, 1920)
    base_cache = {}
    jpg_paths = []
    is_steps = (mode == "long" and spec["type"] == "steps")
    n_items = len(spec.get("items") or []) if is_steps else 1

    for i, (txt, dur) in enumerate(zip(chunk_texts, chunk_durs)):
        reveal = min(n_items, 1 + int(i * n_items / max(len(chunk_texts), 1))) if is_steps else 1
        if reveal not in base_cache:
            card_spec = {**spec, "reveal": reveal} if is_steps else spec
            base_cache[reveal] = (
                _render_diagram_long(card_spec, category, accent_rgb=accent_rgb, tint_rgb=tint_rgb)
                if mode == "long"
                else _render_diagram_shorts(card_spec, category, accent_rgb=accent_rgb, tint_rgb=tint_rgb)
            )
        frame = base_cache[reveal].copy()
        _draw_kinetic_subtitle(frame, txt, mode=mode, highlight_words=highlight_words, warn_words=warn_words, high_energy=high_energy)
        jpg = f"{seg_prefix}_d_{i}.jpg"
        frame.convert("RGB").save(jpg, format="JPEG", quality=92)
        jpg_paths.append((os.path.abspath(jpg), dur))

    seg_dur = sum(chunk_durs)
    concat_txt = f"{seg_prefix}_d_concat.txt"
    lines = []
    for p, d in jpg_paths:
        lines.append(f"file '{_ffmpeg_quote(p)}'")
        lines.append(f"duration {max(0.05, d):.3f}")
    lines.append(f"file '{_ffmpeg_quote(jpg_paths[-1][0])}'")
    with open(concat_txt, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", concat_txt,
        "-vf", f"scale={w}:{h},setsar=1,fps={FPS},format=yuv420p",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-r", str(FPS), "-pix_fmt", "yuv420p", "-video_track_timescale", "90000",
        "-t", f"{max(0.1, seg_dur):.3f}",
        "-an",
        out_mp4,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"다크 도식 세그먼트 렌더 실패: {res.stderr}")
    return out_mp4


def _render_single_broll_subshot(
    clip: dict,
    start_offset: float,
    framing: str,
    w: int,
    h: int,
    mode: str,
    chunk_texts: list[str],
    chunk_durs: list[float],
    highlight_words: list[str],
    warn_words: list[str],
    scrim_cache: dict,
    high_energy: bool,
    tint_rgb: tuple[int, int, int] | None,
    accent_rgb: tuple[int, int, int],
    show_nametag: bool,
    nt_title: str,
    nt_sub: str,
    top_strip_badge: str,
    sub_prefix: str,
    out_mp4: str,
) -> bool:
    shot_dur = max(0.1, sum(chunk_durs))
    ov_paths = []
    for i, (txt, dur) in enumerate(zip(chunk_texts, chunk_durs)):
        ov_png = f"{sub_prefix}_ov_{i}.png"
        _render_broll_overlay_png(
            w, h, mode, clip["screen_credit"], txt, highlight_words, warn_words,
            ov_png, scrim_cache, high_energy=high_energy, tint_rgb=tint_rgb,
            accent_rgb=accent_rgb, show_nametag=show_nametag, nt_title=nt_title,
            nt_sub=nt_sub, top_strip_badge=top_strip_badge,
        )
        ov_paths.append((os.path.abspath(ov_png), dur))

    # 안전한 오프셋 계산: 구간이 클립 길이 안에 들어가면 seek, 아니면 loop로 안전 재생
    if clip["duration"] >= shot_dur + start_offset + 0.3:
        in_clip = ["-ss", f"{start_offset:.2f}", "-i", clip["path"]]
    else:
        in_clip = ["-stream_loop", "-1", "-i", clip["path"]]

    if len(ov_paths) == 1:
        in_ov = ["-loop", "1", "-t", f"{shot_dur:.3f}", "-i", ov_paths[0][0]]
    else:
        concat_txt = f"{sub_prefix}_ov_concat.txt"
        lines = []
        for p, d in ov_paths:
            lines.append(f"file '{_ffmpeg_quote(p)}'")
            lines.append(f"duration {max(0.05, d):.3f}")
        lines.append(f"file '{_ffmpeg_quote(ov_paths[-1][0])}'")
        with open(concat_txt, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        in_ov = ["-f", "concat", "-safe", "0", "-i", concat_txt]

    # 정적 2-카메라 구도 전환(와이드 1.0x vs 타이트 1.22x): 화면 흔들림 없이 컷 리듬만 생성!
    if framing == "tight":
        sw = (int(w * 1.22) // 2) * 2
        sh = (int(h * 1.22) // 2) * 2
        scale_crop = f"scale={sw}:{sh}:force_original_aspect_ratio=increase,crop={w}:{h}:(iw-{w})*0.5:(ih-{h})*0.42"
    else:
        scale_crop = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"

    filter_complex = (
        f"[0:v]{scale_crop},setsar=1,"
        f"eq=brightness=-0.12:contrast=1.14:saturation=0.58,"
        f"fps={FPS},setpts=PTS-STARTPTS,format=rgba[bg];"
        f"[1:v]fps={FPS},setpts=PTS-STARTPTS,format=rgba[ov];"
        f"[bg][ov]overlay=0:0:eof_action=repeat:format=auto,format=yuv420p[out]"
    )
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        *in_clip,
        *in_ov,
        "-filter_complex", filter_complex,
        "-map", "[out]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-r", str(FPS), "-pix_fmt", "yuv420p", "-video_track_timescale", "90000",
        "-t", f"{shot_dur:.3f}",
        "-an",
        out_mp4,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print(f"[경고] B-roll 서브샷 실패: {res.stderr[:160]}")
        return False
    return True


def _render_video_segment_broll(
    clips: list[dict],
    base_clip_idx: int,
    base_offset: float,
    category: str,
    mode: str,
    chunk_texts: list[str],
    chunk_durs: list[float],
    highlight_words: list[str],
    warn_words: list[str],
    show_nametag: bool,
    nt_title: str,
    nt_sub: str,
    scrim_cache: dict,
    seg_prefix: str,
    out_mp4: str,
    high_energy: bool = False,
    tint_rgb: tuple[int, int, int] | None = None,
    accent_rgb: tuple[int, int, int] = DOC_GREEN,
    top_strip_badge: str = "",
) -> str:
    w, h = (1920, 1080) if mode == "long" else (1080, 1920)
    valid_clips = [c for c in (clips or []) if c and os.path.exists(c["path"])]
    if not valid_clips:
        fb_spec = {"type": "opening", "title": nt_sub or nt_title or category}
        return _render_video_segment_diagram(
            fb_spec, category, mode, chunk_texts, chunk_durs, highlight_words, warn_words,
            seg_prefix, out_mp4, high_energy=high_energy, accent_rgb=accent_rgb, tint_rgb=tint_rgb,
        )

    # 3~5초 단위로 하드 컷 분할 (클립 순환 + 와이드/타이트 정적 2-카메라 교차)
    sub_groups = _group_chunks_for_cuts(chunk_texts, chunk_durs, target_shot_sec=3.8 if high_energy else 4.2)
    sub_mp4s = []
    for s_idx, (stx, sdr) in enumerate(sub_groups):
        clip = valid_clips[(base_clip_idx + s_idx) % len(valid_clips)]
        framing = "tight" if (s_idx % 2 == 1) else "wide"
        offset = base_offset + (s_idx * 2.8)
        sub_prefix = f"{seg_prefix}_sh{s_idx}"
        sub_mp4 = f"{sub_prefix}.mp4"
        use_nt = show_nametag and (s_idx <= 1)
        use_badge = top_strip_badge if (s_idx == 0 and top_strip_badge) else ""
        use_tint = tint_rgb if (s_idx == 0) else None
        ok = _render_single_broll_subshot(
            clip, offset, framing, w, h, mode, stx, sdr, highlight_words, warn_words,
            scrim_cache, high_energy, use_tint, accent_rgb, use_nt, nt_title, nt_sub,
            use_badge, sub_prefix, sub_mp4,
        )
        if not ok:
            fb_spec = {"type": "opening", "title": nt_sub or nt_title or category}
            _render_video_segment_diagram(
                fb_spec, category, mode, stx, sdr, highlight_words, warn_words,
                sub_prefix, sub_mp4, high_energy=high_energy, accent_rgb=accent_rgb, tint_rgb=use_tint,
            )
        sub_mp4s.append(sub_mp4)

    if len(sub_mp4s) == 1:
        os.replace(sub_mp4s[0], out_mp4)
        return out_mp4
    concat_mp4_files(sub_mp4s, out_mp4, f"{seg_prefix}_shlist.txt")
    return out_mp4


def render_hook_segment(
    hook: dict,
    clips: list[dict],
    audio_wav: str,
    out_mp4: str,
    prefix: str,
    scrim_cache: dict,
    thumb_theme: str,
    thumb_top: str,
) -> float:
    """미스터비스트 0~20초 전용 훅: 첫 화면 = 썸네일 색감·뱃지 미러링 + 3~4초 고속 하드 컷"""
    t = THUMB_THEMES.get(thumb_theme, THUMB_THEMES["crisis"])
    sub_chunks = split_subtitles(hook["narration"], max_chars=12)
    sub_durs, audio_dur = compute_sub_durations(audio_wav, sub_chunks)
    padded_durs = list(sub_durs)
    padded_durs[-1] += 0.15

    video_only = f"{prefix}_vonly.mp4"
    _render_video_segment_broll(
        clips=clips,
        base_clip_idx=0,
        base_offset=0.0,
        category="훅",
        mode="long",
        chunk_texts=sub_chunks,
        chunk_durs=padded_durs,
        highlight_words=hook["highlight_words"],
        warn_words=hook["warn_words"],
        show_nametag=True,
        nt_title=hook["nametag_title"],
        nt_sub=hook["nametag_sub"],
        scrim_cache=scrim_cache,
        seg_prefix=prefix,
        out_mp4=video_only,
        high_energy=True,
        tint_rgb=t["tint"],
        accent_rgb=t["badge"],
        top_strip_badge=thumb_top,
    )

    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", video_only,
        "-i", audio_wav,
        "-map", "0:v", "-map", "1:a",
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
        "-t", f"{audio_dur + 0.08:.3f}",
        "-movflags", "+faststart",
        out_mp4,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"훅 오디오 먹싱 실패: {res.stderr}")
    return audio_dur


def render_documentary_scene(
    mode: str,
    scene: dict,
    clips: list[dict],
    audio_wav: str,
    out_mp4: str,
    prefix: str,
    scrim_cache: dict,
    is_final_payoff: bool = False,
    thumb_theme: str = "crisis",
) -> float:
    max_chars = 12 if mode == "long" else 10
    sub_chunks = split_subtitles(scene["narration"], max_chars=max_chars)
    sub_durs, audio_dur = compute_sub_durations(audio_wav, sub_chunks)
    padded_durs = list(sub_durs)
    padded_durs[-1] += 0.20

    t = THUMB_THEMES.get(thumb_theme, THUMB_THEMES["crisis"])
    cards = scene["cards"]
    block_defs = []
    if mode == "long":
        # 실사 B-roll(3~5초 컷 전환) + 딥블랙 도식 교차 리듬 (Consistent Contrast)
        block_defs.append(("broll", {"clip_idx": 0, "offset": 0.0, "nametag": True}, 1.7))
        for ci, card in enumerate(cards):
            wt = 1.7 if card["type"] == "steps" else (1.4 if card["type"] == "check" else 1.0)
            block_defs.append(("diagram", card, wt))
            if ci < len(cards) - 1:
                block_defs.append(("broll", {"clip_idx": ci + 1, "offset": 2.0, "nametag": False}, 1.5))
    else:
        block_defs.append(("broll", {"clip_idx": 0, "offset": 0.0, "nametag": True, "tint": t["tint"]}, 1.6))
        if len(cards) >= 1:
            block_defs.append(("diagram", cards[0], 1.1))
        block_defs.append(("broll", {"clip_idx": 1, "offset": 2.0, "nametag": False, "tint": None}, 1.2))
        if len(cards) >= 2:
            block_defs.append(("diagram", cards[1], 1.3))

    assigned = _assign_chunks_to_blocks(len(sub_chunks), block_defs)
    seg_mp4s = []
    for b_idx, ((kind, payload, _), chunk_idxs) in enumerate(assigned):
        c_texts = [sub_chunks[i] for i in chunk_idxs]
        c_durs = [padded_durs[i] for i in chunk_idxs]
        seg_prefix = f"{prefix}_seg{b_idx}"
        seg_mp4 = f"{seg_prefix}.mp4"
        # 사이클 시작(b_idx==0)과 마지막 Payoff 구간을 하이 에너지 큰 자막으로 구분!
        high_e = (b_idx == 0) or (is_final_payoff and b_idx >= len(assigned) - 1)
        if kind == "broll":
            _render_video_segment_broll(
                clips=clips,
                base_clip_idx=payload["clip_idx"],
                base_offset=payload["offset"],
                category=scene["category"],
                mode=mode,
                chunk_texts=c_texts,
                chunk_durs=c_durs,
                highlight_words=scene["highlight_words"],
                warn_words=scene["warn_words"],
                show_nametag=payload["nametag"],
                nt_title=scene["nametag_title"],
                nt_sub=scene["nametag_sub"],
                scrim_cache=scrim_cache,
                seg_prefix=seg_prefix,
                out_mp4=seg_mp4,
                high_energy=high_e,
                tint_rgb=payload.get("tint"),
                accent_rgb=t["badge"] if (mode == "shorts" and b_idx == 0) else DOC_GREEN,
            )
        else:
            _render_video_segment_diagram(
                spec=payload,
                category=scene["category"],
                mode=mode,
                chunk_texts=c_texts,
                chunk_durs=c_durs,
                highlight_words=scene["highlight_words"],
                warn_words=scene["warn_words"],
                seg_prefix=seg_prefix,
                out_mp4=seg_mp4,
                high_energy=high_e,
                accent_rgb=DOC_AMBER if is_final_payoff else DOC_GREEN,
            )
        seg_mp4s.append(seg_mp4)

    video_only = f"{prefix}_vonly.mp4"
    concat_mp4_files(seg_mp4s, video_only, f"{prefix}_vlist.txt")

    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", video_only,
        "-i", audio_wav,
        "-map", "0:v", "-map", "1:a",
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
        "-t", f"{audio_dur + 0.08:.3f}",
        "-movflags", "+faststart",
        out_mp4,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg 오디오 먹싱 실패 ({out_mp4}): {res.stderr}")
    return audio_dur


# ============================================================
# 10. 고대비 4레이아웃 x 4컬러 썸네일 엔진 (레고 조립 A/B/C 3종)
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
        sh = Image.new("RGBA", (radius * 2 + pad * 2, radius * 2 + pad * 2), (0, 0, 0, 0))
        sd = ImageDraw.Draw(sh)
        sd.ellipse((pad, pad, pad + radius * 2, pad + radius * 2), fill=(0, 0, 0, 175))
        sh = sh.filter(ImageFilter.GaussianBlur(14))
        img.alpha_composite(sh, (cx - radius - pad, cy - radius - pad + 10))

        draw = ImageDraw.Draw(img)
        draw.ellipse((cx - radius - 10, cy - radius - 10, cx + radius + 10, cy + radius + 10), fill=ring_rgb + (255,))
        draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=(255, 255, 255, 255))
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
        if (bb[2] - bb[0]) <= max_w:
            return font, sw, bb[2] - bb[0], bb[3] - bb[1], bb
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
        draw.polygon([(830, 0), (w, 0), (w, h), (740, h)], fill=t["badge"] + (235,))
        _paste_icon_emblem(img, icon_path, cx=1030, cy=335, radius=168, ring_rgb=(255, 255, 255))
        draw = ImageDraw.Draw(img)
        if top_text and top_text.strip():
            tf = load_korean_font(60)
            tbb = draw.textbbox((0, 0), top_text.strip(), font=tf)
            pw = min(680, (tbb[2] - tbb[0]) + 64)
            ph = (tbb[3] - tbb[1]) + 34
            draw.rounded_rectangle([(56, 54), (56 + pw, 54 + ph)], radius=18, fill=(255, 255, 255, 250))
            _draw_centered_text(draw, (56, 54, 56 + pw, 54 + ph), top_text.strip(), tf, (14, 16, 22, 255))
        f1, sw1, _, h1, bb1 = _fit_single_line(draw, line1_text, max_w=700, max_size=142, min_size=68)
        f2, sw2, _, h2, bb2 = _fit_single_line(draw, line2_text, max_w=700, max_size=152, min_size=68)
        y1 = 235
        y2 = y1 + h1 + 36
        _draw_stroked_text(draw, 56 - bb1[0], y1 - bb1[1], line1_text, f1, t["line1"] + (255,), sw1)
        _draw_stroked_text(draw, 56 - bb2[0], y2 - bb2[1], line2_text, f2, t["line2"] + (255,), sw2)

    elif layout_key == "top_banner":
        banner_h = 136
        draw.rectangle([(0, 0), (w, banner_h)], fill=t["badge"] + (255,))
        _draw_centered_text(draw, (40, 0, w - 40, banner_h), (top_text or "핵심 이슈").strip(), load_korean_font(76), (255, 255, 255, 255))
        _paste_icon_emblem(img, icon_path, cx=1050, cy=410, radius=158, ring_rgb=(255, 255, 255))
        draw = ImageDraw.Draw(img)
        f1, sw1, _, h1, bb1 = _fit_single_line(draw, line1_text, max_w=780, max_size=146, min_size=70)
        f2, sw2, _, h2, bb2 = _fit_single_line(draw, line2_text, max_w=780, max_size=156, min_size=70)
        y1 = 220
        y2 = y1 + h1 + 38
        _draw_stroked_text(draw, 60 - bb1[0], y1 - bb1[1], line1_text, f1, t["line1"] + (255,), sw1)
        _draw_stroked_text(draw, 60 - bb2[0], y2 - bb2[1], line2_text, f2, t["line2"] + (255,), sw2)

    elif layout_key == "quote_slash":
        draw.rectangle([(56, 56), (78, 196)], fill=t["line2"] + (255,))
        if top_text and top_text.strip():
            draw.text((106, 78), top_text.strip(), font=load_korean_font(76), fill=t["line2"] + (255,))
        _paste_icon_emblem(img, icon_path, cx=1065, cy=180, radius=134, ring_rgb=t["line2"])
        draw = ImageDraw.Draw(img)
        f1, sw1, w1, h1, bb1 = _fit_single_line(draw, line1_text, max_w=w - 110, max_size=152, min_size=72)
        f2, sw2, w2, h2, bb2 = _fit_single_line(draw, line2_text, max_w=w - 110, max_size=162, min_size=72)
        y2 = h - 94 - h2
        y1 = y2 - 28 - h1
        bx0 = max(36, (w - w2) // 2 - 32)
        bx1 = min(w - 36, (w + w2) // 2 + 32)
        draw.rounded_rectangle([(bx0, y2 - 16), (bx1, y2 + h2 + 16)], radius=18, fill=t["badge"] + (250,))
        _draw_stroked_text(draw, (w - w1) // 2 - bb1[0], y1 - bb1[1], line1_text, f1, (255, 255, 255, 255), sw1)
        _draw_stroked_text(draw, (w - w2) // 2 - bb2[0], y2 - bb2[1], line2_text, f2, (255, 255, 255, 255), sw2)

    else:
        _paste_icon_emblem(img, icon_path, cx=w // 2, cy=185, radius=138, ring_rgb=t["badge"])
        draw = ImageDraw.Draw(img)
        if top_text and top_text.strip():
            tf = load_korean_font(60)
            tbb = draw.textbbox((0, 0), top_text.strip(), font=tf)
            pw = min(460, (tbb[2] - tbb[0]) + 56)
            ph = (tbb[3] - tbb[1]) + 32
            draw.rounded_rectangle([(52, 48), (52 + pw, 48 + ph)], radius=18, fill=t["badge"] + (255,))
            _draw_centered_text(draw, (52, 48, 52 + pw, 48 + ph), top_text.strip(), tf, (255, 255, 255, 255))
        f1, sw1, w1, h1, bb1 = _fit_single_line(draw, line1_text, max_w=w - 104, max_size=154, min_size=72)
        f2, sw2, w2, h2, bb2 = _fit_single_line(draw, line2_text, max_w=w - 104, max_size=164, min_size=72)
        y2 = h - 86 - h2
        y1 = y2 - 24 - h1
        _draw_stroked_text(draw, (w - w1) // 2 - bb1[0], y1 - bb1[1], line1_text, f1, t["line1"] + (255,), sw1)
        _draw_stroked_text(draw, (w - w2) // 2 - bb2[0], y2 - bb2[1], line2_text, f2, t["line2"] + (255,), sw2)

    img.convert("RGB").save(out_path, format="JPEG", quality=95)
    return out_path, layout_key


def make_thumbnail_candidates(pkg: dict, out_dir: str, date_tag: str) -> list[dict]:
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
            top_t, l1, l2, out_path, theme_key=th_key, match_hint=pkg["title"], layout_key=ly_key,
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
        draw, (100, 850, w - 100, 1310), hook, load_korean_font(116), t["line2"] + (255,),
        line_gap=32, max_lines=3, stroke_width=8, stroke_fill=(0, 0, 0, 255),
    )
    img.convert("RGB").save(out_path, format="JPEG", quality=94)
    return out_path


# ============================================================
# 11. FFmpeg 병합 · BGM · 음량 정규화
# ============================================================
def concat_mp4_files(mp4_list: list[str], out_mp4: str, list_txt: str):
    if not mp4_list:
        raise RuntimeError("병합할 mp4 파일 목록이 비어 있습니다.")
    lines = [f"file '{_ffmpeg_quote(os.path.abspath(p))}'" for p in mp4_list]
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
# 12. 유튜브 업로드 & 텔레그램 알림 & 대본/자료제공 저장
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


def format_credits_block(credits: list[tuple[str, dict]]) -> str:
    if not credits:
        return ""
    seen = set()
    lines = ["", "[영상 자료제공]"]
    for cat, clip in credits:
        key = (clip["provider"], clip["page_url"])
        if key in seen:
            continue
        seen.add(key)
        lines.append(f"- {cat}: {clip['desc_credit']}")
    return "\n".join(lines)


def save_script_txt(pkg: dict, long_credits: list[tuple[str, dict]], short_credits: list[tuple[str, dict]], out_path: str) -> str:
    poll = pkg["community_poll"]
    lines = [
        f"=== {TODAY_STR} {CHANNEL_NAME} 미스터비스트 구조 다크 다큐 대본 (배속 {AUDIO_SPEED}x) ===",
        f"롱폼 제목: {pkg['title']}",
        f"썸네일 A안 ({pkg.get('thumbnail_switch', '메인')} / {pkg['thumbnail_theme']}): [{pkg['thumbnail_top']}] {pkg['thumbnail_line1']} / {pkg['thumbnail_line2']}",
        f"썸네일 B안 ({pkg['thumbnail_alts'][0].get('switch', '대안B')}): [{pkg['thumbnail_alts'][0]['top']}] {pkg['thumbnail_alts'][0]['line1']} / {pkg['thumbnail_alts'][0]['line2']}",
        f"썸네일 C안 ({pkg['thumbnail_alts'][1].get('switch', '대안C')}): [{pkg['thumbnail_alts'][1]['top']}] {pkg['thumbnail_alts'][1]['line1']} / {pkg['thumbnail_alts'][1]['line2']}",
        "",
        "=== 커뮤니티 투표 (복붙용) ===",
        f"질문: {poll['question']}",
        *[f"  - {opt}" for opt in poll["options"]],
        "",
        "[전용 훅 0~20초]",
        f"B-roll 키워드: {', '.join(pkg['hook']['broll_keywords'])}",
        pkg["hook"]["narration"],
        "",
    ]
    for i, sc in enumerate(pkg["long_scenes"], start=1):
        card_types = ", ".join(c["type"] for c in sc["cards"])
        lines.extend(
            [
                f"[사이클 {i} - {sc['category']}] {sc['nametag_title']} | {sc['subtitle']}",
                f"도식 카드: {card_types} / B-roll 키워드: {', '.join(sc['broll_keywords'])}",
                sc["narration"],
                "",
            ]
        )
    sh = pkg["shorts"]
    lines.extend(
        [
            "=== 15~20초 쇼츠 대본 ===",
            f"쇼츠 제목: {sh['title']}",
            f"B-roll 키워드: {', '.join(sh['broll_keywords'])}",
            sh["narration"],
            format_credits_block(long_credits + short_credits),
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
    print(f"=== [{TODAY_STR}] {CHANNEL_NAME} 미스터비스트 구조 다크 다큐 봇 실행 ({AUDIO_SPEED}배속) ===")
    resolve_korean_font_path()
    bgm_path = find_bgm_path()
    print(f"[BGM] {bgm_path if bgm_path else '없음 (음성만 출력)'}")
    print(f"[B-roll API] Pixabay={'설정됨' if PIXABAY_API_KEY else '미설정 (딥블랙 다큐 배경 폴백)'}")

    news_data = collect_all_news()
    pkg, issues = generate_checked_package(news_data)

    used_clip_ids: set[str] = set()
    long_credits: list[tuple[str, dict]] = []
    short_credits: list[tuple[str, dict]] = []
    scrim_cache: dict = {}

    long_mp4_parts = []

    # 1) 전용 훅 (0~20초): 첫 문장=제목 일치 + 첫 화면=썸네일 색감·뱃지 미러링
    hook = pkg["hook"]
    print("[전용 훅 0~20초] 생성 시작")
    hook_prefix = os.path.join(OUTPUT_DIR, f"long_{DATE_TAG}_0_hook")
    hook_clips = fetch_broll_clips_for_scene(
        hook["broll_keywords"], "훅", used_clip_ids, target_count=3, orientation="horizontal"
    )
    for c in hook_clips:
        long_credits.append(("오프닝", c))
    hook_mp3 = os.path.join(OUTPUT_DIR, "long_0_hook_raw.mp3")
    hook_wav = os.path.join(OUTPUT_DIR, "long_0_hook_fast.wav")
    synthesize_tts(hook["narration"].strip(), hook_mp3)
    speed_up_audio(hook_mp3, hook_wav, speed=AUDIO_SPEED)
    hook_mp4 = f"{hook_prefix}.mp4"
    hook_dur = render_hook_segment(
        hook, hook_clips, hook_wav, hook_mp4, hook_prefix, scrim_cache,
        thumb_theme=pkg["thumbnail_theme"], thumb_top=pkg["thumbnail_top"],
    )
    total_long_sec = hook_dur
    long_mp4_parts.append(hook_mp4)
    print(f"  -> 훅 길이: {hook_dur:.1f}초 / B-roll {len(hook_clips)}개")

    # 2) 본론 7개 에너지 사이클 (짧은 사이클 앞 -> 연예 환기 -> 마지막 20% 결론 Big Payoff)
    total_scenes = len(pkg["long_scenes"])
    for idx, sc in enumerate(pkg["long_scenes"], start=1):
        print(f"[사이클 {idx}/{total_scenes}] {sc['category']} - 카드 {len(sc['cards'])}장")
        prefix = os.path.join(OUTPUT_DIR, f"long_{DATE_TAG}_{idx}")
        sc["cards"] = enrich_steps_with_illustrations(sc["cards"], sc["category"])

        clips = fetch_broll_clips_for_scene(
            sc["broll_keywords"], sc["category"], used_clip_ids, target_count=3, orientation="horizontal"
        )
        print(f"  -> Pixabay B-roll {len(clips)}개 확보")
        for c in clips:
            long_credits.append((sc["category"], c))

        raw_mp3 = os.path.join(OUTPUT_DIR, f"long_{idx}_raw.mp3")
        fast_wav = os.path.join(OUTPUT_DIR, f"long_{idx}_fast.wav")
        synthesize_tts(sc["narration"].strip(), raw_mp3)
        speed_up_audio(raw_mp3, fast_wav, speed=AUDIO_SPEED)

        scene_mp4 = f"{prefix}.mp4"
        is_payoff = (sc["category"] == "결론") or (idx == total_scenes)
        dur = render_documentary_scene(
            "long", sc, clips, fast_wav, scene_mp4, prefix, scrim_cache,
            is_final_payoff=is_payoff, thumb_theme=pkg["thumbnail_theme"],
        )
        total_long_sec += dur
        long_mp4_parts.append(scene_mp4)

    long_raw_mp4 = os.path.join(OUTPUT_DIR, f"long_raw_{DATE_TAG}.mp4")
    concat_mp4_files(long_mp4_parts, long_raw_mp4, os.path.join(OUTPUT_DIR, "long_scenes_list.txt"))
    long_final_mp4 = mix_bgm_into_video(long_raw_mp4, os.path.join(OUTPUT_DIR, f"long_final_{DATE_TAG}.mp4"), bgm_path)

    # 3) 15~20초 초압축 쇼츠
    sh = pkg["shorts"]
    print(f"[쇼츠 생성] {sh['category']} - 카드 {len(sh['cards'])}장")
    sh_clips = fetch_broll_clips_for_scene(
        sh["broll_keywords"], sh["category"], used_clip_ids, target_count=2, orientation="any"
    )
    print(f"  -> 쇼츠 Pixabay B-roll {len(sh_clips)}개 확보")
    for c in sh_clips:
        short_credits.append(("쇼츠", c))

    sh_raw_mp3 = os.path.join(OUTPUT_DIR, "shorts_raw.mp3")
    sh_fast_wav = os.path.join(OUTPUT_DIR, "shorts_fast.wav")
    synthesize_tts(sh["narration"].strip(), sh_raw_mp3)
    speed_up_audio(sh_raw_mp3, sh_fast_wav, speed=AUDIO_SPEED)

    theme_keys = list(THUMB_THEMES.keys())
    sh_theme = theme_keys[(theme_keys.index(pkg["thumbnail_theme"]) + 1) % len(theme_keys)]

    sh_prefix = os.path.join(OUTPUT_DIR, f"shorts_{DATE_TAG}")
    sh_raw_mp4 = os.path.join(OUTPUT_DIR, f"shorts_raw_{DATE_TAG}.mp4")
    sh_dur = render_documentary_scene(
        "shorts", sh, sh_clips, sh_fast_wav, sh_raw_mp4, sh_prefix, scrim_cache,
        is_final_payoff=True, thumb_theme=sh_theme,
    )
    sh_final_mp4 = mix_bgm_into_video(sh_raw_mp4, os.path.join(OUTPUT_DIR, f"shorts_final_{DATE_TAG}.mp4"), bgm_path)

    long_final_mp4 = normalize_loudness(long_final_mp4, os.path.join(OUTPUT_DIR, f"long_loud_{DATE_TAG}.mp4"))
    sh_final_mp4 = normalize_loudness(sh_final_mp4, os.path.join(OUTPUT_DIR, f"shorts_loud_{DATE_TAG}.mp4"))

    script_txt = save_script_txt(pkg, long_credits, short_credits, os.path.join(OUTPUT_DIR, f"script_{DATE_TAG}.txt"))

    thumb_candidates = make_thumbnail_candidates(pkg, OUTPUT_DIR, DATE_TAG)
    thumb_a = thumb_candidates[0]
    sh_thumb = make_shorts_thumbnail(
        sh["hook_text"], sh["category"], sh_theme, sh["title"],
        os.path.join(OUTPUT_DIR, f"shorts_thumb_{DATE_TAG}.jpg"),
    )

    youtube = build_youtube_client()
    notice = "\n\n※ 정보 제공 목적이며 투자 권유가 아닙니다. 투자 판단과 책임은 본인에게 있습니다."
    long_desc = pkg["description"] + notice + format_credits_block(long_credits)
    sh_desc_base = sh["description"] + notice + format_credits_block(short_credits)
    long_title = sanitize_youtube_title(pkg["title"])
    shorts_title = sanitize_youtube_title(sh["title"], suffix="#Shorts")

    long_id, long_thumb_status, long_err = None, "미시도", None
    shorts_id, shorts_err, sh_thumb_status = None, None, "미시도"

    try:
        long_id, long_thumb_status = upload_video_private(
            youtube, long_final_mp4, long_title, long_desc, pkg["tags"], thumbnail_path=thumb_a["path"]
        )
    except Exception as e:
        long_err = str(e)
        print(f"[경고] 롱폼 유튜브 업로드 실패: {e}")

    try:
        shorts_desc = (
            f"{sh_desc_base}\n\n풀버전 보기: {_url(('youtu', 'be'), f'/{long_id}')}"
            if long_id
            else sh_desc_base
        )
        shorts_id, _ = upload_video_private(
            youtube, sh_final_mp4, shorts_title, shorts_desc, list(pkg["tags"]) + ["Shorts"]
        )
        sh_thumb_status = set_thumbnail_with_retry(youtube, shorts_id, sh_thumb)
    except Exception as e:
        shorts_err = str(e)
        print(f"[경고] 쇼츠 유튜브 업로드 실패: {e}")

    px_cnt = len({c["id"] for _, c in long_credits + short_credits})
    long_mm, long_ss = divmod(int(total_long_sec), 60)

    msg_parts = [
        f"<b>[{html.escape(TODAY_STR)}] {CHANNEL_NAME} 미스터비스트 구조 실행 결과 ({AUDIO_SPEED}배속)</b>",
        f"훅 길이: {hook_dur:.1f}초 | Pixabay B-roll: {px_cnt}개" + (" (미설정·없음 → 딥블랙 배경 폴백)" if px_cnt == 0 else ""),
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
    for idx_c, cand in enumerate(thumb_candidates):
        tag = "현재 유튜브 적용됨" if idx_c == 0 else "교체·A/B 테스트용"
        send_telegram_photo(cand["path"], caption=f"{cand['caption']} ({tag})")
    send_telegram_document(script_txt, caption=f"{TODAY_STR} {CHANNEL_NAME} 다크 다큐 대본 ({AUDIO_SPEED}배속)")
    print("=== 전체 파이프라인 완료 ===")


if __name__ == "__main__":
    main()
