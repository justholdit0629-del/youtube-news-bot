import html
import io
import json
import math
import os
import re
import subprocess
import time
import wave
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import requests
from google import genai
from google.genai import errors, types
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps


# ============================================================
# 1. URL 안전 조립 헬퍼 (마크다운 자동 링크 변환 방지)
# ============================================================
def _url(host_parts: tuple[str, ...], path: str = "") -> str:
    scheme = "ht" + "tps" + "://"
    return scheme + ".".join(host_parts) + path


def _ffmpeg_quote(path: str) -> str:
    return path.replace("'", "'\\''")


# ============================================================
# 2. 환경 변수 및 기본 설정
# ============================================================
KST = timezone(timedelta(hours=9))
TODAY_STR = datetime.now(KST).strftime("%Y년 %m월 %d일")
DATE_TAG = datetime.now(KST).strftime("%Y-%m-%d")

OUTPUT_DIR = "output"
ASSETS_DIR = "assets"
ICONS_DIR = os.path.join(ASSETS_DIR, "icons")
PHOTOS_DIR = os.path.join(ASSETS_DIR, "photos")
os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(ASSETS_DIR, exist_ok=True)

CHANNEL_NAME = "핵심만팩트체크"

PRIMARY_TEXT_MODEL = "gemini-3.8-flash"
ELEVENLABS_MODEL = "eleven_flash_v2_5"

# 아빠 1.15배속 / 아이 1.06배속: 아이 목소리가 급하거나 기계처럼 들리지 않게 분리
AUDIO_SPEED = 1.15
CHILD_AUDIO_SPEED = 1.06
FPS = 24
BGM_VOLUME = 0.038

CATEGORIES = ["경제", "IT", "국제", "정치", "사회", "연예"]

# 따뜻한 다크 슬레이트 팔레트 (자막 가독성 유지 + 차가운 다큐 톤 완화)
DOC_BG_CENTER = (32, 40, 54)
DOC_BG_EDGE = (16, 20, 29)
INK_DARK = (18, 20, 26)
INK_MUTED = (82, 88, 100)
ACCENT_ORANGE = (214, 92, 58)
DOC_WHITE = (248, 250, 252)
DOC_GREEN = (110, 231, 183)         # 핵심 해법·지표
DOC_CORAL = (255, 138, 128)         # 위기·반전·주의
DOC_AMBER = (255, 224, 122)         # 숫자·금액·따옴표

# 고대비 4종 썸네일 테마 (과도한 경보색을 부드러운 톤으로 조율)
THUMB_THEMES = {
    "crisis": {
        "center": (112, 34, 44),
        "edge": (20, 12, 16),
        "badge": (224, 72, 68),
        "line1": (255, 255, 255),
        "line2": (255, 228, 102),
        "border": (224, 72, 68),
        "tint": (132, 44, 52),
    },
    "tech": {
        "center": (20, 62, 122),
        "edge": (10, 18, 34),
        "badge": (16, 168, 240),
        "line1": (255, 255, 255),
        "line2": (255, 236, 92),
        "border": (16, 168, 240),
        "tint": (28, 96, 164),
    },
    "money": {
        "center": (36, 42, 56),
        "edge": (14, 18, 26),
        "badge": (240, 130, 32),
        "line1": (255, 230, 96),
        "line2": (255, 255, 255),
        "border": (245, 192, 48),
        "tint": (142, 92, 28),
    },
    "global": {
        "center": (76, 36, 102),
        "edge": (18, 12, 28),
        "badge": (226, 74, 120),
        "line1": (255, 255, 255),
        "line2": (255, 226, 96),
        "border": (226, 74, 120),
        "tint": (112, 48, 128),
    },
}

THUMB_LAYOUTS = ("split_right", "quote_slash", "top_banner", "bottom_heavy")

# 대화형 교육 톤에 맞춘 썸네일 레고 블록 (키 이름 유지)
WINNING_HOOKS = {
    "질서붕괴·반전": [
        "판도가 바뀐 이유",
        "의외로 쉬운 반전",
        "순위가 바뀐 진짜 뜻",
        "다들 놓친 핵심 이유",
        "흐름이 달라졌다",
    ],
    "위기·경고": [
        "지금 꼭 볼 변수",
        "모르면 손해 보는 뜻",
        "우리 집엔 어떤 영향",
        "미리 체크할 포인트",
        "놓치기 쉬운 함정",
    ],
    "기회·출구": [
        "한눈에 풀리는 기준",
        "돈이 움직이는 원리",
        "먼저 챙길 체크리스트",
        "쉽게 이해하는 해법",
        "아이도 아는 핵심 기준",
    ],
    "질문·호기심": [
        "왜 이렇게 달라졌을까",
        "나한텐 뭐가 바뀔까",
        "쉽게 풀어보면 이 뜻",
        "무엇이 달라졌나",
        "아이에게 어떻게 설명할까",
    ],
}

YOUTUBE_UPLOAD_SCOPE = [_url(("www", "googleapis", "com"), "/auth/youtube.upload")]
RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS

CACHED_ALL_MODELS = None
DEAD_MODELS: set[str] = set()
RESOLVED_FONT_PATH = None
FONT_SEARCH_DONE = False
FONT_CACHE: dict[tuple[str | None, int], ImageFont.FreeTypeFont] = {}
DARK_BG_CACHE: dict[tuple[int, int, tuple | None], Image.Image] = {}

# 고정 용어 사전: (비유, 진짜 뜻). 화면 배너와 대본이 같은 설명을 사용
GLOSSARY = {
    "환율": ("돈끼리 바꾸는 가격표", "1달러를 사는 데 드는 원화"),
    "기준금리": ("모든 이자의 출발선", "한국은행 같은 중앙은행이 정하는 금리"),
    "콜금리": ("은행끼리의 하루 이자 비율", "은행들이 아주 짧은 기간 돈을 빌릴 때 쓰는 금리"),
    "콜옵션": ("정해진 값에 살 수 있는 쿠폰", "비싸지면 쓰고 싸지면 안 써도 되는 살 권리"),
    "이자": ("돈을 빌려준 고마움의 값", "원금 말고 추가로 더 돌려주는 돈"),
    "금리": ("돈을 빌리는 비율 표", "빌린 돈에 붙는 이자의 비율"),
    "물가": ("장바구니의 몸무게", "물건값의 전반적인 수준"),
    "인플레이션": ("같은 돈이 홀쭉해지는 것", "물가가 계속 오르는 현상"),
    "주식": ("회사를 작게 자른 조각", "사면 그 회사의 작은 주인"),
    "채권": ("이자가 적힌 차용증", "나라나 회사가 돈을 빌리며 발행"),
    "관세": ("국경 통과료", "수입품에 붙는 세금"),
    "코스피": ("큰 회사들의 평균 성적표", "국내 대표 주식시장 지수"),
    "코스닥": ("성장 기업들의 성적표", "기술·중소기업이 많은 주식시장"),
    "나스닥": ("미국 기술주의 성적표", "기술기업이 많은 미국 주식시장"),
    "국채": ("나라가 쓴 차용증", "정부가 돈을 빌리려고 발행"),
    "메모리 반도체": ("일개미들의 기억 창고", "정보를 저장하는 반도체"),
    "시스템 반도체": ("일개미들의 계산 사무실", "계산하고 명령을 내리는 반도체"),
    "HBM": ("일개미 창고를 쌓은 아파트", "메모리를 여러 층으로 쌓아 빠르게 주고받는 칩"),
    "파운드리": ("칩을 대신 지어주는 공장", "남이 그린 설계도로 반도체를 만들어 주는 일"),
    "반도체": ("일개미가 빼곡한 작은 도시", "정보를 계산하고 저장하는 부품"),
    "인공지능": ("수많은 예시로 공부한 조수", "패턴을 익혀 답을 찾고 글을 쓰는 기술"),
    "부동산": ("움직일 수 없는 땅과 건물", "집이나 상가처럼 자리에 고정된 자산"),
    "추경": ("나라의 추가 가계부", "정해진 예산에 더 보태는 예산"),
    "국제유가": ("기름의 도매 가격표", "원유를 사고파는 값"),
}
JOKE_BLOCK = re.compile(r"사망|숨[진졌]|전쟁|공습|참사|사고|화재|범죄|살해|피해|해고|실직|희생|재난|파산|빚")

# Pixabay 영상 / 위키미디어 커먼즈 사진 설정 (백업 API 없음, Pixabay 단독)
PIXABAY_API_KEY = os.environ.get("PIXABAY_API_KEY", "").strip()
PHOTO_UA = {"User-Agent": "FactCheckNewsBot/1.0 (personal YouTube news bot)"}
CURRENT_PHOTO = None
USED_PHOTOS: set = set()
PHOTO_LOG: list[str] = []

DEFAULT_PHOTO_QUERY = {
    "훅": "Seoul skyline night",
    "경제": "Seoul skyline",
    "IT": "semiconductor wafer",
    "국제": "container port",
    "정치": "National Assembly Korea",
    "사회": "Seoul street",
    "연예": "concert stage",
    "한눈에": "city night aerial",
}
PEOPLE_TAGS = {
    "3d", "animation", "cartoon", "character", "avatar",
    "woman", "man", "girl", "boy", "face", "portrait", "model", "child", "people",
}
MAX_CLIPS = 5          # 장면당 Pixabay 배경 영상 수
CLIP_SECONDS = 8.0     # 잦은 전환은 어지러워서 8초 간격


def get_env(name: str, required: bool = True) -> str:
    val = os.environ.get(name, "").strip()
    if required and not val:
        raise RuntimeError(f"필수 환경 변수가 비어 있습니다: {name}")
    return val


GEMINI_API_KEY = get_env("GEMINI_API_KEY")
ELEVENLABS_API_KEY = get_env("ELEVENLABS_API_KEY")
ELEVENLABS_VOICE_ID = get_env("ELEVENLABS_VOICE_ID")  # 아빠 목소리
ELEVENLABS_CHILD_VOICE_ID = get_env("ELEVENLABS_CHILD_VOICE_ID", required=False)  # 아이 목소리
TELEGRAM_BOT_TOKEN = get_env("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = get_env("TELEGRAM_CHAT_ID")
YOUTUBE_CLIENT_ID = get_env("YOUTUBE_CLIENT_ID")
YOUTUBE_CLIENT_SECRET = get_env("YOUTUBE_CLIENT_SECRET")
YOUTUBE_REFRESH_TOKEN = get_env("YOUTUBE_REFRESH_TOKEN")

client = genai.Client(api_key=GEMINI_API_KEY)


# ============================================================
# 3. 초굵은 한글 폰트 자동 다운로드 & 텍스트 헬퍼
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


def split_subtitles(text: str, max_chars: int = 16) -> list[str]:
    """키네틱 다큐 스타일 짧은 자막 분할 (2~4단어 리듬)"""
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

    # 너무 짧은 1~2글자 꼬리는 직전 자막과 자연스럽게 병합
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


def find_terms(sub_chunks: list[str], used: set, limit: int = 2) -> dict:
    """장면에서 처음 나오는 용어 위치 {자막번호: 용어}. used는 영상 전체 중복 방지"""
    found, count = {}, 0
    for i, chunk in enumerate(sub_chunks):
        for term in GLOSSARY:
            if term in chunk and term not in used and count < limit and i not in found:
                used.add(term)
                if term in ("기준금리", "콜금리"):
                    used.add("금리")
                if term in ("메모리 반도체", "시스템 반도체"):
                    used.add("반도체")
                found[i] = term
                if i + 1 < len(sub_chunks):
                    found.setdefault(i + 1, term)
                count += 1
    return found


# ============================================================
# 4. 6대 분야 뉴스 + 영문 글로벌 + 주목 인물·기업 + 시세 방향성 조회
# ============================================================
HOOK_TARGETS = [
    "Michael Burry", "Warren Buffett", "Jensen Huang",
    "Elon Musk", "Nvidia", "Samsung Electronics", "SK Hynix",
]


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
                items.append({"title": clean_title or title, "source": source, "pub_date": pub_date})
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
    items = []
    try:
        resp = requests.get(url, params=params, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        resp.raise_for_status()
        root = ET.fromstring(resp.content)
        for item in root.findall("./channel/item")[:max_items]:
            title = (item.findtext("title") or "").strip()
            pub_date = (item.findtext("pubDate") or "").strip()
            source_el = item.find("source")
            source = (source_el.text or "").strip() if source_el is not None else ""
            if title:
                clean_title = re.sub(r"\s+-\s+[^-]+$", "", title).strip() if source else title
                items.append({"title": f"[영문 글로벌 경제] {clean_title or title}", "source": source, "pub_date": pub_date})
    except Exception as e:
        print(f"[경고] 영문 글로벌 경제 뉴스 수집 실패: {e}")
    return items


def fetch_hook_news(per_target: int = 3) -> list[dict]:
    url = _url(("news", "google", "com"), "/rss/search")
    items, seen = [], set()
    for name in HOOK_TARGETS:
        params = {
            "q": f'"{name}" (why OR sells OR buys OR says OR warns) when:3d',
            "hl": "en-US",
            "gl": "US",
            "ceid": "US:en",
        }
        try:
            resp = requests.get(url, params=params, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
            resp.raise_for_status()
            for item in ET.fromstring(resp.content).findall("./channel/item")[:per_target]:
                title = (item.findtext("title") or "").strip()
                source = (item.findtext("source") or "").strip()
                if source:
                    title = re.sub(r"\s+-\s+[^-]+$", "", title).strip()
                if title and title not in seen:
                    seen.add(title)
                    items.append({
                        "title": f"[주목 인물·기업] {title}",
                        "source": source,
                        "pub_date": (item.findtext("pubDate") or "").strip(),
                    })
        except Exception as e:
            print(f"[경고] '{name}' 후킹 뉴스 수집 실패: {e}")
    return items


def fetch_market_data() -> str:
    symbols = (
        ("코스피", "%5EKS11"),
        ("코스닥", "%5EKQ11"),
        ("미국 S&P500", "%5EGSPC"),
        ("미국 나스닥", "%5EIXIC"),
    )
    lines = []
    kospi_day = None
    for name, symbol in symbols:
        try:
            resp = requests.get(
                _url(("query1", "finance", "yahoo", "com"), f"/v8/finance/chart/{symbol}"),
                params={"range": "15d", "interval": "1d"},
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=15,
            )
            resp.raise_for_status()
            r = resp.json()["chart"]["result"][0]
            rows = [(t, c) for t, c in zip(r["timestamp"], r["indicators"]["quote"][0]["close"]) if c]
            if rows and time.time() < rows[-1][0] + 6.6 * 3600:  # 장이 안 끝난 값은 '마감'이 아님
                rows = rows[:-1]
            if len(rows) < 2:
                raise ValueError("비교할 마감 행 부족")
            (_, prev), (ts, last) = rows[-2], rows[-1]
            day = datetime.fromtimestamp(ts, KST)
            if (datetime.now(KST) - day).days > 7:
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
            if name == "코스피":
                kospi_day = day.date()
            lines.append(f"- {name}: {trend} (기준 {day:%m월 %d일})")
        except Exception as e:
            print(f"[경고] 시세 조회 실패 ({name}): {e}")
    if lines and kospi_day != datetime.now(KST).date():
        lines.append("- 주의: 오늘 국내 증시의 마감 데이터 없음(휴장 또는 장 마감 전). '오늘 마감'이라고 말하지 말고 기준일을 말할 것")
    if lines:
        lines.append("- 환율은 시세 데이터 없음: 헤드라인에 적힌 날짜와 방향만 말할 것")
    return "\n".join(lines)


def collect_all_news() -> dict:
    news_data = {}
    for cat in CATEGORIES:
        news_data[cat] = fetch_category_news(cat, max_items=5)
        if cat == "경제":
            global_items = fetch_global_economy_news(max_items=5)
            seen_titles = {re.sub(r"^\[[^\]]+\]\s*", "", r["title"]).strip().lower() for r in global_items}
            hook_items = [
                r for r in fetch_hook_news()
                if re.sub(r"^\[[^\]]+\]\s*", "", r["title"]).strip().lower() not in seen_titles
            ]
            news_data[cat].extend(global_items)
            news_data[cat].extend(hook_items)
            print(f"[뉴스 수집] {cat}: 국내+영문 글로벌 총 {len(news_data[cat])}건")
        else:
            print(f"[뉴스 수집] {cat}: {len(news_data[cat])}건")
    return news_data


# ============================================================
# 5. Gemini 텍스트 모델 폴백 + 썸네일용 로컬 아이콘 매칭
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
    candidates = [] if primary in DEAD_MODELS else [primary]

    excluded = (
        "embedding", "embed", "tts", "audio", "live",
        "image", "imagen", "veo", "robotics", "computer-use",
        "aqa", "transcribe", "customtools", "thinking",
    )
    flash_models, other_models = [], []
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
        if name == primary or name in DEAD_MODELS or name in flash_models or name in other_models:
            continue
        if "flash" in low:
            flash_models.append(name)
        else:
            other_models.append(name)

    flash_models.sort(key=lambda n: (not ("preview" in n.lower() or "exp" in n.lower()), n), reverse=True)
    other_models.sort(key=lambda n: (not ("preview" in n.lower() or "exp" in n.lower()), n), reverse=True)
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

    last_err = None
    for r in range(rounds):
        for model_name in candidates:
            if model_name in DEAD_MODELS:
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
                if code == 404 or (code == 429 and "limit: 0" in str(e).lower()):
                    DEAD_MODELS.add(model_name)
                    continue
                if code == 400 and config is not None:
                    try:
                        res = client.models.generate_content(model=model_name, contents=contents)
                        print(f"[안내] JSON 옵션 제거 후 성공: {model_name}")
                        return res
                    except Exception as inner_err:
                        last_err = inner_err
                        DEAD_MODELS.add(model_name)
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
    ("rate_up.png", ("금리 인상", "금리 오름", "고금리", "금리 상승")),
    ("rate_down.png", ("금리 인하", "금리 내림", "금리 하락")),
    ("savings.png", ("예금", "적금", "저축", "통장", "시드")),
    ("grocery.png", ("물가", "장바구니", "식비", "마트", "인플레", "밥상", "외식")),
    ("salary.png", ("월급", "연봉", "임금", "직장인", "보너스", "소득")),
    ("tax.png", ("세금", "연말정산", "종부세", "양도세", "과세", "국세")),
    ("real_estate.png", ("집값", "부동산", "아파트", "전세", "월세", "청약", "분양")),
    ("utility_bill.png", ("전기", "가스", "난방", "공과금", "요금")),
    ("wallet_alert.png", ("지갑", "생활비", "가계 적자", "비상", "파산", "부담")),
    ("stock_up.png", ("급등", "폭등", "상승", "랠리", "최고치", "불장", "반등")),
    ("stock_down.png", ("급락", "폭락", "하락", "하락장", "조정", "손실", "매도")),
    ("volatility.png", ("급등락", "변동성", "롤러코스터", "출렁", "혼조")),
    ("fx_dollar.png", ("환율", "달러", "원화", "엔화", "외환", "킹달러")),
    ("semi_stock.png", ("엔비디아", "브로드컴", "삼성전자", "하이닉스", "반도체주", "HBM")),
    ("dividend.png", ("배당", "배당주", "ETF", "현금흐름")),
    ("pension.png", ("연금", "노후", "퇴직", "IRP", "ISA")),
    ("fed.png", ("연준", "파월", "FOMC", "중앙은행", "한은", "한국은행", "금리 동결")),
    ("earnings.png", ("실적", "매출", "영업이익", "어닝", "흑자", "적자")),
    ("bubble_warn.png", ("거품", "버블", "경고", "리스크", "위기", "과열")),
    ("ai.png", ("AI", "인공지능", "챗GPT", "제미나이", "로봇", "자율주행")),
    ("chip.png", ("반도체", "칩", "파운드리", "수율", "TSMC")),
    ("smartphone.png", ("스마트폰", "아이폰", "갤럭시", "애플", "모바일", "앱")),
    ("ev_car.png", ("전기차", "테슬라", "배터리", "현대차", "자동차")),
    ("security.png", ("해킹", "보안", "유출", "사기", "피싱", "개인정보")),
    ("us_china.png", ("미중", "미국", "중국", "갈등", "제재", "패권")),
    ("trade_tariff.png", ("관세", "무역", "수출", "수입", "공급망")),
    ("oil.png", ("원유", "유가", "기름값", "중동", "OPEC", "에너지")),
    ("assembly.png", ("국회", "법안", "본회의", "의원", "탄핵", "예산")),
    ("gov_announce.png", ("정부", "대통령", "발표", "정책", "부처", "지원금")),
    ("law_court.png", ("법원", "재판", "판결", "검찰", "경찰", "수사", "구속")),
    ("party_clash.png", ("여당", "야당", "여야", "대립", "격돌", "논란")),
    ("accident.png", ("사건", "사고", "화재", "범죄", "피해")),
    ("weather.png", ("날씨", "한파", "폭염", "태풍", "지진", "재난", "미세먼지")),
    ("medical.png", ("의료", "병원", "건강", "의사", "의약", "신약", "약값", "질병", "보험")),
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
    "한눈에": "gov_announce.png",
}


def pick_local_illustration(item_text: str, category: str) -> str | None:
    lowered = str(item_text or "").lower()
    hits = [
        (len(kw), -order, fname)
        for order, (fname, keywords) in enumerate(ICON_KEYWORDS)
        for kw in keywords
        if kw.lower() in lowered
    ]
    for _, _, fname in sorted(hits, reverse=True):
        path = os.path.join(ICONS_DIR, fname)
        if os.path.exists(path):
            return path
    fallback = os.path.join(ICONS_DIR, CATEGORY_DEFAULT_ICON.get(category, "wallet_alert.png"))
    return fallback if os.path.exists(fallback) else None


# ============================================================
# 6. 대본 + 아이 눈높이 5단계 + 썸네일 3종 레고 + 투표 생성
# ============================================================
def _fallback_cards(category: str, subtitle: str, narration: str, min_cards: int = 3) -> list[dict]:
    sents = split_subtitles(narration, max_chars=24)
    p1 = sents[0] if len(sents) > 0 else f"{category} 핵심 배경"
    p2 = sents[len(sents) // 2] if len(sents) > 1 else "생활에 미치는 영향"
    p3 = sents[-1] if len(sents) > 2 else "오늘 확인할 기준"
    base = [
        {"type": "twist", "top_text": f"오늘 {category} 핵심", "bottom_text": subtitle[:24]},
        {"type": "check", "title": "오늘 확인할 기준", "items": [p1[:26], p2[:26], p3[:26]]},
    ]
    if min_cards <= 2:
        return base
    return [
        base[0],
        {"type": "steps", "title": f"{category} 핵심 흐름", "items": [p1[:26], p2[:26], p3[:26]]},
        {
            "type": "compare",
            "title": "겉보기 vs 실제 체감",
            "left_label": "헤드라인",
            "left_text": subtitle[:22],
            "right_label": "체감 포인트",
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
                    valid.append({"type": "compare", "title": title, "left_label": ll, "left_text": lt, "right_label": rl, "right_text": rt, "symbol": sym})
            elif ctype == "stat":
                eyebrow = str(c.get("eyebrow") or f"{category} 핵심 키워드").strip()[:24]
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


def _normalize_lines(raw, fallback: str = "") -> list[dict]:
    lines = []
    for ln in raw if isinstance(raw, list) else []:
        if not isinstance(ln, dict):
            continue
        text = re.sub(r"[*_#`]+", "", str(ln.get("text") or "")).strip()
        if text:
            lines.append({"speaker": "아이" if "아이" in str(ln.get("speaker")) else "아빠", "text": text})
    if not lines:
        text = re.sub(r"[*_#`]+", "", str(fallback or "")).strip()
        if text:
            lines.append({"speaker": "아빠", "text": text})
    return lines


def _join_lines(lines: list[dict]) -> str:
    return " ".join(ln["text"] for ln in lines)


def generate_story_package(
    news_data: dict,
    market_data: str = "",
    total_articles: int = 35,
    feedback: str = "",
) -> dict:
    news_text_parts = []
    for cat in CATEGORIES:
        rows = news_data.get(cat, [])
        lines = "\n".join(f"  - {r['title']} ({r['source']})" for r in rows) if rows else "  - 수집된 헤드라인 없음"
        news_text_parts.append(f"[{cat}]\n{lines}")
    news_summary = "\n\n".join(news_text_parts)
    market = market_data or "(조회 실패: 시세 흐름을 단정하지 마세요)"
    glossary = "\n".join(f"- {k}: {a} ({b})" for k, (a, b) in GLOSSARY.items())
    hooks_text = _format_winning_hooks_for_prompt()

    now_kst = datetime.now(KST)
    rot_idx = (now_kst.timetuple().tm_yday + now_kst.hour // 12) % 6
    VIRAL_ROTATION = [
        ("따옴표 현장/대사형", "기사에 실제 있는 발언만 큰따옴표로 인용 + 대상·이유 (발언이 없으면 따옴표 생략)", "영문 글로벌 경제·월가·빅테크 이슈 1순위", "crisis"),
        ("판도 변화 서사형", "구체적 기업·산업·국가의 판도 변화나 변수 부각", "IT·반도체·AI·기업 경쟁 이슈 1순위", "tech"),
        ("대조·비교형", "두 구체적 대상이나 현장 간의 극명한 온도차·충돌 부각", "국제·무역·환율·지정학 이슈 1순위", "global"),
        ("따옴표 현장/대사형", "생활 물가·부동산·가계에서 실제로 벌어진 변화 (발언은 기사에 있을 때만)", "생활 물가·부동산·세금·가계 이슈 1순위", "money"),
        ("판도 변화 서사형", "진행 중인 대형 정책·제도 변화와 시장 변수 포착", "국내 정책·금융·부동산·사회 이슈 1순위", "crisis"),
        ("대조·비교형", "다들 주목하는 곳과 실제 자금·행동이 쏠리는 곳 대조", "글로벌 자금 흐름·원자재·산업 판도 이슈 1순위", "tech"),
    ]
    picked_pattern, picked_guide, picked_focus, default_thumb_theme = VIRAL_ROTATION[rot_idx]

    prompt = f"""당신은 오늘({TODAY_STR}) 뉴스를 어른도 아이 시선으로 쉽게 이해하고, 들은 그대로 아이에게 설명해 줄 수 있게 풀어주는 다큐멘터리 뉴스 채널 '{CHANNEL_NAME}' 작가입니다.
아래 수집된 뉴스(총 {total_articles}건, **기사 본문이 아닌 헤드라인만 제공됨**)를 바탕으로 JSON을 작성하세요.

[오늘 수집된 뉴스 (총 {total_articles}건)]
{news_summary}

[시세 데이터 (주요 시장 4종)]
{market}

[검증된 썸네일 후킹 문구 저장소 (WINNING_HOOKS 레고 블록)]
{hooks_text}

[용어 사전]
{glossary}

[절대 철칙 — 헤드라인 한계 준수 & 환각 차단 (최우선)]
- 제공된 자료는 **기사 본문이 없는 헤드라인뿐**입니다.
- **헤드라인에 직접 적히지 않은 인물·기업의 속마음, 동기, 협상 배경(예: "자존심 강한 ~가 먼저 고개를 숙인 이유는", "~없이는 불가능함을 인정했기 때문"), 없는 퍼센트(%), 없는 금액·통계를 절대 지어내지 마세요.**
- 헤드라인에 이유가 적혀 있지 않으면 **"구체적인 배경은 헤드라인만으로 아직 확인되지 않았지만, 전한 사실은 ~야"**처럼 사실 범위 안에서만 설명하고, 대신 시청자가 확인할 체크포인트로 연결하세요.
- `[주목 인물·기업]` 헤드라인은 좋은 소재지만 주식과 옵션(콜·풋)을 구분하고, 따라 사거나 팔라고 하지 마세요.
- 큰따옴표 발언은 헤드라인에 실제 적힌 발언(영문은 뜻 그대로 번역)에만 쓰세요.

[진행 방식 — 아빠와 아이의 대화 + 5단계 사고 교육 (필수)]
- 등장인물은 **아이**(초등학생, 궁금한 걸 바로 묻고 가끔 엉뚱하게 되묻기)와 **아빠**(40대 직장인, 두 아이 아빠, 대출 이자와 생활비를 신경 쓰는 평범한 사람) 둘뿐입니다.
- `hook`, 모든 `long_scenes`, `shorts`는 `narration` 대신 `lines` 배열 `[{{"speaker": "아이"|"아빠", "text": "..."}}]`로 쓰세요. 분량 기준은 `text`를 모두 합친 글자 수입니다.
- **핵심 설명 공식 (`질문 → 생각 → 이유 → 원리 → 개념`):**
  1. **질문:** 아이가 뉴스나 일상에서 궁금한 점을 먼저 묻기
  2. **생각:** 아빠가 용어부터 던지지 않고 아이가 먼저 떠올려 보게 되묻기 ("만약 네가 친구한테 돈을 빌려주면 뭘 포기하게 될까?")
  3. **이유:** 그래서 왜 그런 규칙·가격·기술이 필요한지 납득시키기
  4. **원리:** 눈앞에 그려지는 사물 비유 1개로 작동 방식 설명하기 (반도체는 "일개미" 비유: 작은 칩 안에 일개미를 빼곡히 넣어 일하게 하는 경쟁 / 메모리 반도체는 기억 창고 / 시스템 반도체는 계산 사무실 / HBM은 창고를 위로 쌓은 아파트. 회사 설명은 "주로", "강점"처럼 쓰고 "~만 한다"고 단정 금지)
  5. **개념:** 마지막에 진짜 용어 이름 붙이고, 이자(더 주는 돈)와 금리(비율), 옵션(권리)과 의무 같은 경계를 1줄로 정확히 구분하기
- 대화 리듬: `issue` 장면당 **8~12턴** 정도가 적당합니다. 아이 대사는 1~2문장으로 짧게, 아빠 대사는 2~4문장으로 자연스럽게 이어 말하게 하세요(같은 화자가 연속으로 나오지 않게 교차).
- 아이는 아빠에게 반말하되 귀엽고 공손하게, 아빠는 다정하고 차분한 반말.
- 비유는 비유라고 말하고, **비유 속 가상 수량은 아라비아 숫자(100, 1000, 1만 원) 대신 한글 수사(열 마리, 백 마리, 천 마리, 만 원, 백 원)**로 써서 기사 통계와 섞이지 않게 하세요.
- 아빠가 직접 겪은 사건, 우리 집 금액, 투자 성과를 지어내지 마세요. 마지막 `issue`에서는 아이와 아빠가 "예를 들어"로 시작하는 가상 생활 장면을 나누고, 맨 끝에 **아이에게 딱 한 문장** 정리를 담아 주세요.
- O/X 퀴즈는 아빠가 내고 아이가 O 또는 X로 답합니다.

[확인 가능한 문장만 — 실수 방지]
- "누가 / 누구의 것을 / 누구에게서 / 샀는지·빌렸는지"를 헤드라인 그대로 쓰세요. 남의 제품을 사는 것을 "자체" 제품이라고 하지 마세요.
- 보도·관계자발 소식은 "~라는 보도가 나왔어"로 말하고 확정처럼 말하지 마세요.
- 어떤 대상에 대한 전망과 실제 매매를 섞지 마세요.
- 시세 데이터의 [주의] 문장을 반드시 지키세요.

[미스터비스트 구조 — 훅 0~20초 → 짧은 사이클 → 환기(`brief`) → 최종 보상(결론)]
1. **전용 `hook` (0~20초, `lines` 합계 공백 포함 125~180자):**
  - 첫 대사(아이): **제목(`title`)의 핵심 명사·사건 약속을 그대로 이어받는 짧은 질문** (인사·채널명·"오늘은 ~알아볼게" 금지).
  - 아빠 대사: 왜 지금 중요한지 맥락 + **"오늘 국내외 기사 {total_articles}건과 주요 시장 4종 마감 흐름을 대조했어"**처럼 실제 투입한 분석 노력 언급 + 마지막 `issue`에서 공개할 **핵심 체크 기준 3가지와 한 문장 정리** 예고.
2. **`long_scenes` 배열 구성 (반드시 `issue` 3~4개 + `brief` 1개, 총 4~5개):**
  - **순서:** `issue`(앞부분 2~3개: 무슨 일 → 확인된 이유/배경 + 5단계 비유) → **`brief` 1개(가벼운 다른 분야 한눈 정리로 사이드 브레이크·환기)** → **마지막 `issue` 1개(맨 끝 배치! 우리 집 영향 + O/X 퀴즈 + 처음 질문의 정리 + 실전 확인 기준 3가지 + "아이에게 딱 한 문장" + 힘 있고 깔끔한 한 문장 하이 노트!)**
  - `issue` 1번~중간 `issue`에는 '반대로', '그런데' 같은 대비를 넣고, 끝 대사는 다음 장면이 궁금해지는 질문으로 넘기세요.
  - `issue` 2번과 마지막 `issue` 안에 각각 **O/X 퀴즈 1개**를 넣고, 몇 문장 뒤에 근거와 함께 정답을 알려주세요.
  - 마지막 `issue` 끝에는 **"여기까지야", "내일 또 보자", "구독과 좋아요", "감사합니다", "마무리할게"** 같은 엔딩 꼬리를 절대 넣지 마세요.
  - **분량(`lines`의 `text` 합계, 공백 포함):** `issue` 각 **1,000~1,180자**, `brief` **580~820자**.
  - **카드:** `issue`는 4개(`steps` 1개 이상 + `check` 1개 포함). `brief`는 `steps` 2개(각 3항목, `"분야: 핵심"` 형식).

[실전 해결책·확인 기준 규칙 — 필수]
- **"지켜봐야 해", "걱정돼", "잘 풀렸으면 좋겠어", "꼼꼼히 따져봐야 해"** 같은 막연한 감상·원론으로 끝내지 마세요.
- 각 장면 끝과 `check` 카드에는 시청자가 오늘 바로 확인할 **구체적 판단 기준·생활 대처법 1~2가지**를 넣으세요. (특정 종목·상품 매수/매도 지시·목표가·수익 보장 금지)

[15~20초 초압축 쇼츠 (`shorts`)]
- category는 "경제", 롱폼 메인 기사와 **완전히 다른** 강력한 기사 1개 선택.
- `lines`의 `text` 합계는 **120~160자(공백 포함)**로 극단 압축! 구성: `아이의 핵심 질문(제목과 일치) → 아빠의 1줄 비유 + 확인된 사실 → 오늘 확인할 기준 1가지` 후 뚝 끊기.
- 카드 **2개**(`twist` 또는 `stat` 1개 + `check` 1개). 지수 숫자·소수점·'댓글 링크' 금지.

[제목 & 레고 조립 썸네일 3종 규칙]
- 오늘 지정 패턴: {picked_pattern} ({picked_guide})
- 오늘 1순위 메인 소재: {picked_focus}
- 금지 상투어: "내 지갑 비상사태", "비상사태", "내 지갑 운명", "총정리", "긴급 점검", "충격", "코스피는 올랐는데", "주가는 올랐는데", "내 통장만", "내 계좌 왜 이래", "금리는 그대로인데 내 대출 이자가 오른 이유"
- `title` (28자 이내): 앞 15자 안에 구체적 고유명사 + 궁금증을 남기는 사건/이유.
- **썸네일 A/B/C안:** 제목 전체를 복붙하지 말고 고유명사 1개 정도만 공유해 기대를 맞춘 뒤, `top`(2~6자 핵심 대상) + `line1`(사건 액기스 5~9자) + `line2`(`WINNING_HOOKS` 중 기사와 어울리는 레고 블록 5~10자)로 조립하세요. A/B/C는 서로 다른 심리 스위치 선택.

[말투 · 용어 · 웃음(`punchline`) · 지수 규칙]
- 말투: 아빠와 아이의 **차분한 대화체 반말**(`아빠, 그게 뭐야?`, `~했대`, `~인 거지`). 과장된 감탄사(!) 연발·무대지시·괄호지문·마크다운 기호(*, #) 금지.
- 지수·환율의 정확한 숫자와 소수점(%)은 쓰지 말고 [시세 데이터]의 방향만 말하세요. 큰 금액은 "약 230조 원"처럼 풀어서 쓰세요.
- 용어: 장면당 새 용어 2개까지, 처음 나올 때 `비유 → 진짜 뜻 → 우리 집 예시`. [용어 사전]에 있는 비유 그대로 사용.
- `punchline`: 감탄사·느낌표·물음표·새 사실·숫자 없이 **거창한 말 → 소박한 현실 한 줄**의 건조한 반전(45자 이내, 마침표로 끝). 영상 전체 최대 2개, 나머지 장면 빈 문자열. 전쟁·사고·사망·범죄·해고·빚 소재 장면 금지. `lines`에 포함하지 말 것.

[배경 검색어 & 3색 자막 강조 키워드]
- `hook`, 각 `long_scenes`, `shorts` 모두 포함:
  - `photo_subject`: 뉴스 속 실제 장소·건물·제품 영문 이름 (사람 이름 금지, 없으면 빈 문자열)
  - `photo_query`: Pixabay용 영문 풍경·사물 검색어 1~3단어 (얼굴·브랜드 로고 회피)
  - `highlight_words`: 에메랄드 강조 단어 3~5개 (핵심 대상·해법·체크 지표)
  - `warn_words`: 코랄 강조 단어 2~3개 (위기·반전·주의 표현)

[커뮤니티 투표 & 부모용 복붙 요약]
- `community_poll`: 오늘 메인 이슈 기반 짧은 질문 1개 + 선택지 3~4개.
- `kid_one_liner`: 아이에게 오늘 핵심 개념을 딱 한 문장으로 정리해 주는 문장 (32자 이내).
- `dinner_question`: 오늘 저녁 식탁에서 부모가 아이에게 그대로 물어볼 생각거리 질문 1개 (48자 이내).

[반드시 아래 JSON 스키마로만 응답]
{{
  "title": "앞 15자에 고유명사가 들어간 28자 이내 롱폼 제목",
  "description": "유튜브 설명글 (요약 + 해시태그 포함)",
  "tags": ["뉴스", "오늘의뉴스", "핵심만팩트체크", "경제뉴스", "어린이경제"],
  "thumbnail_theme": "{default_thumb_theme}",
  "thumbnail_switch": "질서붕괴·반전",
  "thumbnail_top": "핵심대상",
  "thumbnail_line1": "A안 사건 액기스(5~9자)",
  "thumbnail_line2": "A안 레고 블록(5~10자)",
  "thumbnail_alts": [
    {{"switch": "기회·출구", "top": "핵심대상", "line1": "B안 사건 액기스(5~9자)", "line2": "B안 레고 블록(5~10자)"}},
    {{"switch": "질문·호기심", "top": "핵심대상", "line1": "C안 사건 액기스(5~9자)", "line2": "C안 레고 블록(5~10자)"}}
  ],
  "kid_one_liner": "아이에게 딱 한 문장 (32자 이내)",
  "dinner_question": "오늘 저녁 아이와 나눌 질문 (48자 이내)",
  "community_poll": {{
    "question": "투표 질문 (45자 이내)",
    "options": ["선택지 1", "선택지 2", "선택지 3", "선택지 4"]
  }},
  "hook": {{
    "lines": [{{"speaker": "아이", "text": "제목의 핵심 명사가 들어간 질문"}}, {{"speaker": "아빠", "text": "125~180자(합계): 왜 중요한지 + 기사 {total_articles}건·시장 4종 대조 + 결론 예고"}}],
    "photo_subject": "",
    "photo_query": "financial district night",
    "highlight_words": ["키워드1", "키워드2"],
    "warn_words": ["주의단어1"]
  }},
  "long_scenes": [
    {{
      "role": "issue",
      "category": "경제",
      "punchline": "",
      "subtitle": "오프닝 핵심 제목 (22자 이내)",
      "photo_subject": "",
      "photo_query": "stock chart dark",
      "highlight_words": ["핵심단어1", "핵심단어2"],
      "warn_words": ["경고단어1"],
      "lines": [{{"speaker": "아이", "text": "질문"}}, {{"speaker": "아빠", "text": "생각 유도 -> 이유 -> 비유 원리 -> 개념 (헤드라인 사실 범위 엄수)"}}],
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
    "photo_subject": "",
    "photo_query": "semiconductor wafer",
    "highlight_words": ["핵심단어1", "핵심단어2"],
    "warn_words": ["경고단어1"],
    "lines": [{{"speaker": "아이", "text": "짧은 질문"}}, {{"speaker": "아빠", "text": "합계 120~160자 초압축 답 (헤드라인 사실 범위 엄수)"}}],
    "cards": [
      {{"type": "twist", "top_text": "...", "bottom_text": "..."}},
      {{"type": "check", "title": "지금 확인할 기준", "items": ["...", "..."]}}
    ]
  }}
}}"""

    if feedback:
        prompt += "\n\n[이전 대본의 문제 - 반드시 수정하고 근거 없는 내용·숫자는 빼세요]\n" + feedback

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
    for idx, sc in enumerate(long_scenes[:5]):
        role = "brief" if str(sc.get("role") or "").strip() == "brief" else "issue"
        cat = str(sc.get("category") or ("한눈에" if role == "brief" else CATEGORIES[idx % len(CATEGORIES)])).strip()
        lines = _normalize_lines(sc.get("lines"), sc.get("narration"))
        narration = _join_lines(lines)
        if not narration:
            continue
        subtitle = str(sc.get("subtitle") or f"{cat} 주요 소식 핵심").strip()
        cards = _normalize_cards(sc.get("cards"), cat, subtitle, narration, min_cards=2 if role == "brief" else 3)

        punch = re.sub(r"[*_#`!?…]+|\.{2,}", "", str(sc.get("punchline") or "")).strip().rstrip(".")[:60]
        jokes = sum(1 for x in normalized_scenes if x["punchline"])
        if role == "brief" or jokes >= 2 or JOKE_BLOCK.search(narration):
            punch = ""

        normalized_scenes.append(
            {
                "role": role,
                "category": cat,
                "punchline": punch + "." if punch else "",
                "subtitle": subtitle,
                "photo_subject": str(sc.get("photo_subject") or "").strip()[:60],
                "photo_query": str(sc.get("photo_query") or "").strip()[:60],
                "highlight_words": [str(w).strip() for w in (sc.get("highlight_words") or []) if str(w).strip()][:8],
                "warn_words": [str(w).strip() for w in (sc.get("warn_words") or []) if str(w).strip()][:6],
                "narration": narration,
                "lines": lines,
                "cards": cards,
            }
        )

    if not normalized_scenes:
        raise RuntimeError("유효한 long_scenes 낭독 대사가 없습니다.")

    # 배치 고정: 앞 issue들 -> brief(환기/사이드 브레이크) -> 마지막 issue(Big Payoff)
    issues_list = [s for s in normalized_scenes if s["role"] == "issue"]
    briefs_list = [s for s in normalized_scenes if s["role"] == "brief"]
    if len(issues_list) >= 2 and briefs_list:
        normalized_scenes = issues_list[:-1] + briefs_list + [issues_list[-1]]
    else:
        normalized_scenes = issues_list + briefs_list

    # 전용 훅 (0~20초)
    raw_hook = pkg.get("hook") or {}
    hook_lines = _normalize_lines(raw_hook.get("lines"), raw_hook.get("narration"))
    hook_nar = _join_lines(hook_lines)
    if not hook_nar:
        hook_nar = (
            f"{str(pkg.get('title') or '').strip()}. "
            f"오늘 국내외 기사 {total_articles}건과 주요 시장 4종 마감 흐름을 대조했어. "
            "마지막 결론에서 오늘 바로 확인할 기준 세 가지를 정리해 줄게."
        )
    hook_lines = hook_lines or _normalize_lines(None, hook_nar)
    hook_obj = {
        "role": "hook",
        "category": "훅",
        "punchline": "",
        "subtitle": str(pkg.get("title") or f"{TODAY_STR} 핵심 뉴스").strip()[:26],
        "photo_subject": str(raw_hook.get("photo_subject") or normalized_scenes[0]["photo_subject"]).strip()[:60],
        "photo_query": str(raw_hook.get("photo_query") or normalized_scenes[0]["photo_query"] or DEFAULT_PHOTO_QUERY["훅"]).strip()[:60],
        "highlight_words": [str(w).strip() for w in (raw_hook.get("highlight_words") or []) if str(w).strip()][:6],
        "warn_words": [str(w).strip() for w in (raw_hook.get("warn_words") or []) if str(w).strip()][:4],
        "narration": hook_nar,
        "lines": hook_lines,
        "cards": [],
    }

    shorts = pkg.get("shorts") or {}
    sh_lines = _normalize_lines(shorts.get("lines"), shorts.get("narration") or normalized_scenes[0]["narration"][:145])
    sh_narration = _join_lines(sh_lines)
    sh_hook = str(shorts.get("hook_text") or "다들 놓친 핵심 변수").strip()
    sh_cards = _normalize_cards(shorts.get("cards"), "경제", sh_hook, sh_narration, min_cards=2)[:2]

    thumb_theme = str(pkg.get("thumbnail_theme") or default_thumb_theme).strip().lower()
    if thumb_theme not in THUMB_THEMES:
        thumb_theme = default_thumb_theme

    t_top = str(pkg.get("thumbnail_top") or "핵심 이슈").strip()[:8]
    t_line1 = str(pkg.get("thumbnail_line1") or "").strip()
    t_line2 = str(pkg.get("thumbnail_line2") or "").strip()
    t_switch = str(pkg.get("thumbnail_switch") or "질서붕괴·반전").strip()[:12]
    if not t_line1 or not t_line2:
        parts = normalized_scenes[0]["subtitle"].split()
        mid = max(1, len(parts) // 2)
        t_line1 = t_line1 or " ".join(parts[:mid]) or "판도 바뀐 핵심 변수"
        t_line2 = t_line2 or WINNING_HOOKS["질서붕괴·반전"][0]

    raw_alts = pkg.get("thumbnail_alts") or []
    default_alt_switches = ["기회·출구", "질문·호기심"]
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
    poll_q = str(raw_poll.get("question") or "오늘 가장 눈에 띄는 이슈는 무엇인가요?").strip()[:60]
    poll_opts = [str(o).strip()[:28] for o in (raw_poll.get("options") or []) if str(o).strip()][:4]
    if len(poll_opts) < 2:
        poll_opts = ["환율·물가 부담", "금리·대출 이자", "증시·반도체 흐름", "부동산·정책 변화"]

    kid_one_liner = re.sub(r"[*_#`]+", "", str(pkg.get("kid_one_liner") or normalized_scenes[0]["subtitle"])).strip()[:45]
    dinner_question = re.sub(r"[*_#`]+", "", str(pkg.get("dinner_question") or "오늘 뉴스에서 제일 궁금한 단어를 하나 골라 같이 찾아볼까?")).strip()[:65]

    # 썸네일에는 따옴표를 쓰지 않음 (확인 안 된 문구가 실제 발언처럼 보이는 것 방지)
    unquote = lambda t: re.sub(r'["“”]', "", t).strip()
    t_top, t_line1, t_line2 = unquote(t_top), unquote(t_line1), unquote(t_line2)
    for alt in thumb_alts:
        for k in ("top", "line1", "line2"):
            alt[k] = unquote(alt[k])

    return {
        "title": str(pkg.get("title") or f"{TODAY_STR} 오늘의 핵심 뉴스").strip(),
        "description": str(pkg.get("description") or f"{TODAY_STR} 핵심 주제와 분야별 뉴스 정리").strip(),
        "tags": pkg.get("tags") or ["오늘의뉴스", "경제뉴스", "어린이경제", CHANNEL_NAME],
        "thumbnail_theme": thumb_theme,
        "thumbnail_switch": t_switch,
        "thumbnail_top": t_top,
        "thumbnail_line1": t_line1[:13],
        "thumbnail_line2": t_line2[:13],
        "thumbnail_alts": thumb_alts,
        "kid_one_liner": kid_one_liner,
        "dinner_question": dinner_question,
        "community_poll": {"question": poll_q, "options": poll_opts},
        "hook": hook_obj,
        "long_scenes": normalized_scenes,
        "shorts": {
            "category": "경제",
            "title": str(shorts.get("title") or f"{TODAY_STR} 핵심 뉴스 한눈에").strip(),
            "description": str(shorts.get("description") or "전체 내용은 풀버전에서 확인하세요.").strip(),
            "hook_text": sh_hook[:16],
            "photo_subject": str(shorts.get("photo_subject") or "").strip()[:60],
            "photo_query": str(shorts.get("photo_query") or "").strip()[:60],
            "highlight_words": [str(w).strip() for w in (shorts.get("highlight_words") or []) if str(w).strip()][:5],
            "warn_words": [str(w).strip() for w in (shorts.get("warn_words") or []) if str(w).strip()][:4],
            "narration": sh_narration,
            "lines": sh_lines,
            "cards": sh_cards,
        },
    }


# ============================================================
# 6-2. 자동 검사 (숫자 오탐 수정 · 환각 차단 · 훅/엔딩 · 웹 검증)
# ============================================================
LENGTH_RANGE = {"issue": (950, 1250), "brief": (520, 960)}
HOOK_LENGTH_RANGE = (90, 220)
SHORTS_LENGTH_RANGE = (95, 200)
NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
METAPHOR_UNITS = ("마리", "칸", "층", "조각", "개미")
METAPHOR_ROUNDS = {10, 20, 50, 100, 200, 500, 1000, 10000}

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
                if k not in ("type", "symbol", "category", "photo_subject", "photo_query", "role", "highlight_words", "warn_words", "lines")
                for t in flat(x)
            ]
        if isinstance(v, list):
            return [t for x in v for t in flat(x)]
        return []

    out = [
        ("제목/썸네일", " / ".join(pkg[k] for k in ("title", "thumbnail_top", "thumbnail_line1", "thumbnail_line2"))),
        ("훅", pkg["hook"]["narration"]),
        ("설명", pkg["description"]),
        ("한 문장/질문", f"{pkg.get('kid_one_liner', '')} / {pkg.get('dinner_question', '')}"),
    ]
    out += [(sc["category"], " / ".join(flat(sc))) for sc in pkg["long_scenes"]]
    out.append(("쇼츠", " / ".join(flat(pkg["shorts"]))))
    out.append(("썸네일 B·C안", " / ".join(f"{a['top']} {a['line1']} {a['line2']}" for a in pkg.get("thumbnail_alts", []))))
    poll = pkg.get("community_poll") or {}
    out.append(("투표", " / ".join([poll.get("question", "")] + list(poll.get("options", [])))))
    return out


def _script_texts_for_web(pkg: dict) -> str:
    """웹 검증이 대사 단위로 정확한 sentence를 뽑도록 1줄씩 포맷"""
    rows = [
        f"[제목] {pkg['title']}",
        f"[설명] {pkg['description']}",
        f"[썸네일 A안] {pkg['thumbnail_top']} / {pkg['thumbnail_line1']} / {pkg['thumbnail_line2']}",
    ]
    for ln in pkg["hook"]["lines"]:
        rows.append(f"[훅] {ln['speaker']}: {ln['text']}")
    for sc in pkg["long_scenes"]:
        rows.append(f"[{sc['category']} 제목] {sc['subtitle']}")
        for ln in sc["lines"]:
            rows.append(f"[{sc['category']}] {ln['speaker']}: {ln['text']}")
        if sc.get("punchline"):
            rows.append(f"[{sc['category']} 반전] {sc['punchline']}")
    rows.append(f"[쇼츠 제목] {pkg['shorts']['title']}")
    for ln in pkg["shorts"]["lines"]:
        rows.append(f"[쇼츠] {ln['speaker']}: {ln['text']}")
    return "\n".join(rows)


def check_numbers(pkg: dict, sources: str) -> list[str]:
    """대본 숫자 근거 대조 ('19세기'·비유 수량 오탐 제외 및 million/billion/trillion 환산 보완)"""
    allowed = [n.replace(",", "") for n in NUM_RE.findall(sources)]
    values = [float(n) for n in allowed]
    for num, unit in re.findall(r"(\d[\d,]*(?:\.\d+)?)\s?(trillion|tn|billion|bn|million|mn)\b", sources, re.I):
        val = float(num.replace(",", ""))
        u = unit.lower()
        if u in ("million", "mn"):
            values.extend((round(val * 100, 4), round(val * 0.01, 4)))
        elif u in ("billion", "bn"):
            values.extend((round(val * 10, 4), round(val * 0.001, 4)))
        else:
            values.extend((round(val, 4), round(val * 10000, 4)))
    issues = []
    for where, text in _script_texts(pkg):
        for m in NUM_RE.finditer(text):
            token = m.group().rstrip(",").replace(",", "")
            value = float(token)
            unit = re.split(r"[\s,.!?…()]", text[m.end():m.end() + 6])[0]
            # 일반 시대 표기(예: 19세기, 20세기, 21세기) 오탐 방지
            if unit.startswith("세기") and 1 <= value <= 21 and "." not in token:
                continue
            # 비유 속 가상 수량(예: 일개미 100마리, 1000칸) 오탐 방지
            if "." not in token and int(value) in METAPHOR_ROUNDS and unit.startswith(METAPHOR_UNITS):
                continue
            if value <= 10 and "." not in token and not unit.startswith(("%", "퍼", "조", "억", "만", "천", "원", "배")):
                continue
            digits = len(token.split(".")[1]) if "." in token else 0
            if token in allowed or any(round(v, digits) == value or int(v) == value for v in values):
                continue
            issues.append(f"[{where}] 근거에 없는 숫자: {m.group()}{unit}")
    return list(dict.fromkeys(issues))


def check_rules(pkg: dict, market_data: str) -> list[str]:
    issues = [] if market_data else ["시세 조회 실패: 증시 흐름을 확인할 수 없음"]

    hook_nar = pkg["hook"]["narration"]
    if not pkg["hook"]["lines"]:
        issues.append("[훅] 대사가 비어 있음")
    if not HOOK_LENGTH_RANGE[0] <= len(hook_nar) <= HOOK_LENGTH_RANGE[1]:
        issues.append(f"[훅] 분량 {len(hook_nar)}자 (20초 이내 기준 {HOOK_LENGTH_RANGE[0]}~{HOOK_LENGTH_RANGE[1]}자)")
    if re.search(r"안녕|핵심만팩트체크|알아볼게|정리해\s?볼게|자,\s?여러분|오늘은\s.{0,18}(알아|정리|살펴|이야기)", hook_nar[:55]):
        issues.append(f"[훅] 첫 5초 금지 인사/예고 포함('{hook_nar[:28]}...')")
    if not (_korean_roots(pkg["title"]) & _korean_roots(hook_nar[:90])):
        issues.append("[훅] 첫 문장이 제목의 핵심 명사·약속과 연결되지 않습니다")

    for sc in pkg["long_scenes"]:
        lo, hi = LENGTH_RANGE[sc["role"]]
        if not lo <= len(sc["narration"]) <= hi:
            issues.append(f"[{sc['category']}] 분량 {len(sc['narration'])}자 (기준 {lo}~{hi}자)")
    roles = [sc["role"] for sc in pkg["long_scenes"]]
    if roles.count("issue") < 3:
        issues.append(f"본편 이슈가 {roles.count('issue')}개뿐 (관련 기사가 적은 날인지 확인)")
    if "brief" not in roles:
        issues.append("분야별 한눈 정리 장면이 없음")

    for sc in pkg["long_scenes"]:
        if {ln["speaker"] for ln in sc["lines"]} != {"아이", "아빠"}:
            issues.append(f"[{sc['category']}] 아빠와 아이의 대화가 아님")
    if "예를 들어" not in pkg["long_scenes"][-1]["narration"]:
        issues.append("마지막 장면에 '예를 들어' 생활 장면이 없음")

    if not pkg["shorts"]["lines"]:
        issues.append("[쇼츠] 대사가 비어 있음")
    sh_len = len(pkg["shorts"]["narration"])
    if not SHORTS_LENGTH_RANGE[0] <= sh_len <= SHORTS_LENGTH_RANGE[1]:
        issues.append(f"[쇼츠] 분량 {sh_len}자 (15~20초 기준 {SHORTS_LENGTH_RANGE[0]}~{SHORTS_LENGTH_RANGE[1]}자)")

    last_tail = f"{pkg['long_scenes'][-1]['narration'][-140:]} {pkg['long_scenes'][-1].get('punchline', '')}"
    for sig in BANNED_ENDING_SIGNALS:
        if sig in last_tail:
            issues.append(f"[엔딩] 끝나는 신호('{sig}') 포함 -> 하이 노트 직후 마무리 멘트 없이 끝내세요")

    alt_str = " / ".join(f"{a['line1']} {a['line2']}" for a in pkg.get("thumbnail_alts", []))
    thumb_all = f"{pkg['title']} / {pkg['thumbnail_top']} / {pkg['thumbnail_line1']} / {pkg['thumbnail_line2']} / {alt_str} / {pkg['shorts']['title']} / {pkg['shorts']['hook_text']}"
    for bad in BANNED_CLICHES:
        if bad in thumb_all:
            issues.append(f"[제목/썸네일] 금지 상투어 포함: '{bad}'")
    overlap = _korean_roots(pkg["title"]) & _korean_roots(f"{pkg['thumbnail_line1']} {pkg['thumbnail_line2']}")
    if len(overlap) >= 3:
        issues.append(f"[제목/썸네일] 제목 문구를 과하게 그대로 복사함({', '.join(sorted(overlap))})")

    for where, text in _script_texts(pkg):
        hit = re.search(r"목표\s?주?가|매수\s?타이밍|매도\s?타이밍|추천\s?종목|수익\s?보장|지금\s?(사세요|사야|팔아야|담아)|내\s?한마디|이런\s?하루", text)
        if hit:
            issues.append(f"[{where}] 금지 표현: {hit.group()}")
    return issues


def check_with_ai(pkg: dict, sources: str) -> list[str]:
    script = "\n".join(f"[{w}] {t}" for w, t in _script_texts(pkg))
    prompt = f"""당신은 깐깐한 팩트체커입니다. 아래 [근거]만 사용해 [대본]을 검사하세요. 당신의 기억은 근거가 아닙니다.
영문 헤드라인을 한국어로 자연스럽게 번역·요약한 것은 정상입니다.
문제로 볼 것: 근거에 없는 사건·발언·원인·퍼센트(%), 헤드라인에 적히지 않은 인물/기업의 동기·속마음·협상 배경 추측,
올랐다/내렸다 방향 오류, 사람·기관 혼동, 종목 추천이나 주가 전망 단정,
헤드라인에 없는 큰따옴표 발언, 기사에 없는 '큰손 매도·급변·손절' 과장, 서로 다른 기사를 근거 없이 인과관계로 이은 것.
비유(일개미, 쿠폰 등 가상 예시 포함), 일반 용어 설명, 아이의 질문, O/X 퀴즈, '예를 들어'로 시작하는 가상 생활 장면, 실제 수집 건수 안내, 새 사실 없는 건조한 반전 한 줄(punchline), 실전 확인 기준, 기사 방향에 맞는 썸네일 강조 카피는 문제가 아닙니다.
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


def expand_short_scenes(pkg: dict, sources: str) -> None:
    for sc in pkg["long_scenes"]:
        lo, hi = LENGTH_RANGE[sc["role"]]
        if len(sc["narration"]) >= lo:
            continue
        prompt = f"""아래 아빠·아이 대화 대본을 합계 {lo}~{hi}자(공백 포함)로 늘려 다시 쓰세요. 첫·마지막 대사의 역할은 그대로 두세요.
[근거]에 없는 사건·숫자·발언·동기·원인은 절대 추가하지 말고, 아이의 되묻기·질문→생각→이유→원리→개념 비유·확인 기준으로만 늘리세요. 비유 속 가상 수량은 한글 수사로 쓰세요.
JSON으로만 답하세요: {{"lines": [{{"speaker": "아이", "text": "..."}}]}}

[근거]
{sources}

[대본]
{json.dumps(sc['lines'], ensure_ascii=False)}"""
        try:
            config = types.GenerateContentConfig(response_mime_type="application/json", temperature=0.5)
            res = generate_content_with_fallback(model=PRIMARY_TEXT_MODEL, contents=prompt, config=config)
            lines = _normalize_lines(extract_json(res.text).get("lines"))
            if len(_join_lines(lines)) > len(sc["narration"]):
                sc["lines"], sc["narration"] = lines, _join_lines(lines)
        except Exception as e:
            print(f"[경고] {sc['category']} 분량 보강 실패: {str(e)[:100]}")


def verify_with_web(pkg: dict, market: str, sources: str) -> tuple[bool, list[dict]]:
    """구글 검색으로 대본의 사실 주장을 하나씩 대조. 반환: (검증 실행 여부, 문제 목록)"""
    script = _script_texts_for_web(pkg)
    prompt = f"""당신은 방송 전 팩트체커입니다. 오늘은 {TODAY_STR}(한국 시간)입니다.
[대본]의 사실 주장(사건, 숫자, 날짜, 방향, 누가 누구의 무엇을 샀는지, 누가 한 말인지)을 [수집 근거]와 **Google 검색**으로 확인하세요. 당신의 기억은 근거가 아닙니다.
- 방금 수집된 [수집 근거] 헤드라인에 명시된 사실을 그대로 옮긴 것은 '확인불가'로 잡지 마세요.
- 특히 잡아야 할 것: 휴장일에 '오늘 마감'이라고 하는 오류, 보도·추정 단계를 확정처럼 단정, 남의 제품을 '자체' 제품이라 오역, 헤드라인에 없는 동기·발언·수치 지어내기, 빠진 핵심 때문에 반대로 이해되는 문장.
- 비유(일개미·쿠폰 등), 아이의 질문, O/X 퀴즈, '예를 들어' 가상 장면, 생활 확인 기준은 검사하지 않습니다.
- `sentence`는 반드시 대본의 **한 줄 안에 있는 문장 그대로(앞의 `아이:`/`아빠:`와 `[장면]` 표시는 제외)** 적으세요.
JSON만 출력하세요:
{{"problems": [{{"sentence": "대본 한 줄에 있는 문장 그대로", "verdict": "틀림 또는 확인불가", "reason": "왜", "correct": "확인된 사실", "url": "근거 주소"}}]}}

[수집 근거 및 시세]
{sources}

[시세 상세]
{market}

[대본]
{script}"""
    config = types.GenerateContentConfig(tools=[types.Tool(google_search=types.GoogleSearch())], temperature=0.0)
    for model in get_candidate_text_models(PRIMARY_TEXT_MODEL, max_models=5):
        if model in DEAD_MODELS:
            continue
        try:
            res = client.models.generate_content(model=model, contents=prompt, config=config)
            cand = res.candidates[0] if getattr(res, "candidates", None) else None
            meta = getattr(cand, "grounding_metadata", None) if cand else None
            if not (meta and getattr(meta, "web_search_queries", None)):
                raise ValueError("검색 없이 답변함")
            problems = extract_json(getattr(res, "text", "") or "").get("problems")
            if not isinstance(problems, list):
                raise ValueError("problems 항목 없음")
            return True, [x for x in problems if isinstance(x, dict) and x.get("sentence")]
        except errors.APIError as e:
            code = getattr(e, "code", None)
            print(f"[경고] 웹 검증 실패 ({model}, code={code}): {str(e)[:160]}")
            if code == 404 or (code == 429 and "limit: 0" in str(e).lower()):
                DEAD_MODELS.add(model)
        except Exception as e:
            print(f"[경고] 웹 검증 실패 ({model}): {str(e)[:160]}")
    return False, []


def apply_web_fixes(pkg: dict, problems: list[dict]) -> int:
    """문제 문장만 안전하게 텍스트 필드에서만 교체(또는 삭제). 적용된 치환 건수 반환"""
    prompt = f"""아래 [문제]의 각 문장을 확인된 사실에 맞게 고치세요. 확인불가면 새 문장 없이 빈 문자열로 삭제합니다.
말투와 화자는 유지하고, [문제]에 적힌 확인된 사실 밖의 내용은 추가하지 마세요.
JSON만 출력하세요: {{"replacements": [{{"old": "sentence 값 그대로", "new": "고친 문장"}}]}}

[문제]
{json.dumps(problems, ensure_ascii=False)}"""
    try:
        config = types.GenerateContentConfig(response_mime_type="application/json", temperature=0.0)
        res = generate_content_with_fallback(model=PRIMARY_TEXT_MODEL, contents=prompt, config=config)
        raw_reps = extract_json(getattr(res, "text", "") or "").get("replacements") or []
        reps = [(str(r["old"]).strip(), str(r.get("new") or "").strip()) for r in raw_reps if isinstance(r, dict) and str(r.get("old") or "").strip()]
    except Exception as e:
        print(f"[경고] 자동 수정 실패: {str(e)[:120]}")
        return 0

    changed = 0

    def _replace_text(s: str) -> str:
        nonlocal changed
        out = s
        for old, new in reps:
            if old in out:
                out = out.replace(old, new)
                changed += 1
        return re.sub(r"\s{2,}", " ", out).strip()

    for key in ("title", "description", "thumbnail_top", "thumbnail_line1", "thumbnail_line2", "kid_one_liner", "dinner_question"):
        if isinstance(pkg.get(key), str):
            pkg[key] = _replace_text(pkg[key])

    for alt in pkg.get("thumbnail_alts") or []:
        for k in ("top", "line1", "line2"):
            if isinstance(alt.get(k), str):
                alt[k] = _replace_text(alt[k])

    for sc in [pkg["hook"], pkg["shorts"], *pkg["long_scenes"]]:
        for k in ("title", "description", "subtitle", "hook_text", "punchline"):
            if isinstance(sc.get(k), str):
                sc[k] = _replace_text(sc[k])
        for ln in sc.get("lines") or []:
            ln["text"] = _replace_text(ln["text"])
        sc["lines"] = [ln for ln in sc.get("lines") or [] if ln["text"]]
        sc["narration"] = _join_lines(sc["lines"])
        for c in sc.get("cards") or []:
            for k in ("title", "top_text", "bottom_text", "left_label", "left_text", "right_label", "right_text", "eyebrow", "big_text", "caption"):
                if isinstance(c.get(k), str):
                    c[k] = _replace_text(c[k])
            if isinstance(c.get("items"), list):
                c["items"] = [x for x in (_replace_text(str(it)) for it in c["items"]) if x]

    return changed


def _web_issue_text(x: dict) -> str:
    return f"[웹 검증 {x.get('verdict', '')}] {x.get('sentence', '')} → {x.get('correct') or x.get('reason', '')} {x.get('url', '')}".strip()


def finalize_verification(pkg: dict, market: str, sources: str, issues: list[str]) -> list[str]:
    ran, problems = verify_with_web(pkg, market, sources)
    if ran and problems:
        print(f"[웹 검증] 문제 {len(problems)}건 -> 자동 수정 시도")
        changed = apply_web_fixes(pkg, problems)
        if changed > 0:
            print(f"[웹 검증] {changed}곳 수정 완료 -> 재검증")
            ran2, problems2 = verify_with_web(pkg, market, sources)
            if ran2:
                ran, problems = True, problems2
            else:
                ran = False
                # 재검증 실패 시 원래 problems를 유지해 미검증 상태로 통과되는 것을 방지
            issues = check_rules(pkg, market) + check_numbers(pkg, sources) + [i for i in issues if i.startswith("AI 검사")]
        else:
            print("[웹 검증] 대본에서 문제 문장 일치 치환 실패 -> 보류 처리")

    emptied = any(not sc["lines"] for sc in [pkg["hook"], pkg["shorts"], *pkg["long_scenes"]])
    pkg["hold"] = bool(problems) or emptied or not pkg["title"] or not pkg["shorts"]["title"]
    if not ran:
        return ["⚠️ 웹 검증을 실행하지 못함: 공개 전에 직접 확인 필요"] + [_web_issue_text(x) for x in problems] + issues
    return [_web_issue_text(x) for x in problems] + issues


def generate_checked_package(news_data: dict) -> tuple[dict, list[str]]:
    market = fetch_market_data()
    all_rows = [r for rows in news_data.values() for r in rows]
    total_articles = len(all_rows)
    headlines = "\n".join(f"- {r['title']}" for r in all_rows)
    sources = (
        f"{headlines}\n{market}\n"
        f"[실제 분석 자료] 국내외 기사 {total_articles}건, 주요 시장 4종\n"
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
        expand_short_scenes(pkg, sources)
        issues = check_rules(pkg, market) + check_numbers(pkg, sources) + check_with_ai(pkg, sources)
        print(f"[자동 검사 {attempt + 1}차] 문제 {len(issues)}건")
        if best is None or len(issues) < len(best[1]):
            best = (pkg, issues)
        if not issues:
            break
        feedback = "\n".join(issues[:30])
    pkg, issues = best
    return pkg, finalize_verification(pkg, market, sources, issues)


# ============================================================
# 7. ElevenLabs TTS 생성 + 화자별 배속 변환 + 정확한 자막 싱크
# ============================================================
def synthesize_tts(text: str, out_mp3: str, retries: int = 3, voice_id: str = "", is_child: bool = False) -> str:
    url = _url(("api", "elevenlabs", "io"), f"/v1/text-to-speech/{voice_id or ELEVENLABS_VOICE_ID}")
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
            "stability": 0.62 if is_child else 0.55,
            "similarity_boost": 0.78,
            "style": 0.0,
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


def speed_up_audio(in_mp3: str, out_wav: str, speed: float = AUDIO_SPEED, pitch: float = 1.0) -> str:
    filters = []
    if pitch != 1.0:  # 아이 목소리가 없을 때만: 음높이를 올리고 그만큼 빨라진 속도는 되돌림
        filters += ["aresample=44100", f"asetrate={int(44100 * pitch)}", "aresample=44100"]
    remain = float(speed) / pitch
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


def _wav_duration(path: str) -> float:
    with wave.open(path, "rb") as r:
        return r.getnframes() / float(r.getframerate())


def append_silence(wav_path: str, seconds: float):
    with wave.open(wav_path, "rb") as r:
        params, data = r.getparams(), r.readframes(r.getnframes())
    pad = b"\x00" * (int(params.framerate * seconds) * params.nchannels * params.sampwidth)
    with wave.open(wav_path, "wb") as w:
        w.setparams(params)
        w.writeframes(data + pad)


def _split_part_durs(chunks: list[str], total_sec: float) -> list[float]:
    if not chunks:
        return []
    weights = [max(len(re.sub(r"\s+", "", c)), 1) for c in chunks]
    tw = sum(weights)
    return [total_sec * (w / tw) for w in weights]


def synthesize_scene_audio_and_subs(
    sc: dict,
    prefix: str,
    max_chars: int = 16,
) -> tuple[str, list[str], list[float], float, list[str]]:
    """연속된 같은 화자 대사는 병합해 TTS 호출 최소화. 화자별 배속과 자연스러운 대화 쉼 적용"""
    merged_parts: list[list[str]] = []
    for ln in sc["lines"]:
        spk, txt = ln["speaker"], ln["text"].strip()
        if not txt:
            continue
        if merged_parts and merged_parts[-1][0] == spk:
            merged_parts[-1][1] = f"{merged_parts[-1][1]} {txt}"
        else:
            merged_parts.append([spk, txt])
    parts = [(spk, txt) for spk, txt in merged_parts]
    if sc.get("punchline"):
        parts.append(("아빠", sc["punchline"].strip()))
    if not parts:
        raise RuntimeError(f"음성 합성할 대사가 비어 있습니다: {prefix}")

    wavs, sub_chunks, sub_durs, speakers = [], [], [], []
    total_sec = 0.0
    for n, (speaker, text) in enumerate(parts):
        mp3, wav = f"{prefix}_part{n}.mp3", f"{prefix}_part{n}.wav"
        child = speaker == "아이"
        synthesize_tts(text, mp3, voice_id=ELEVENLABS_CHILD_VOICE_ID if child else "", is_child=child)
        speed_up_audio(
            mp3,
            wav,
            speed=CHILD_AUDIO_SPEED if child else AUDIO_SPEED,
            pitch=1.12 if child and not ELEVENLABS_CHILD_VOICE_ID else 1.0,
        )
        part_sec = _wav_duration(wav)
        if n < len(parts) - 1:
            pause = 0.45 if sc.get("punchline") and n == len(parts) - 2 else 0.32
            append_silence(wav, pause)
            part_sec += pause
            time.sleep(0.15)
        chunks = split_subtitles(text, max_chars=max_chars)
        sub_chunks.extend(chunks)
        sub_durs.extend(_split_part_durs(chunks, part_sec))
        speakers.extend([speaker] * len(chunks))
        wavs.append(wav)
        total_sec += part_sec

    out = f"{prefix}_voice.wav"
    with wave.open(out, "wb") as w:
        for n, path in enumerate(wavs):
            with wave.open(path, "rb") as r:
                if n == 0:
                    w.setparams(r.getparams())
                w.writeframes(r.readframes(r.getnframes()))
    return out, sub_chunks, sub_durs, total_sec, speakers


# ============================================================
# 8. 실사 배경: 내 사진 -> Pixabay 영상(24h 캐시) -> 커먼즈/Pixabay 사진 -> 다크 배경
# ============================================================
def _save_photo(url: str, out_path: str) -> bool:
    resp = requests.get(url, headers=PHOTO_UA, timeout=30)
    resp.raise_for_status()
    Image.open(io.BytesIO(resp.content)).convert("RGB").save(out_path, "JPEG", quality=92)
    return True


def _local_photo(words: str):
    if not os.path.isdir(PHOTOS_DIR):
        return None
    low = words.lower()
    for f in sorted(os.listdir(PHOTOS_DIR)):
        stem, ext = os.path.splitext(f)
        path = os.path.join(PHOTOS_DIR, f)
        key = re.sub(r"[_ -]?\d+$", "", stem).lower()
        if ext.lower() in (".jpg", ".jpeg", ".png") and len(key) >= 2 and key in low and path not in USED_PHOTOS:
            with Image.open(path) as im:
                im.verify()
            USED_PHOTOS.add(path)
            return {"path": path, "label": "자료 사진", "credit": ""}
    return None


def _commons_photo(subject: str, out_path: str):
    if not subject:
        return None
    resp = requests.get(
        _url(("commons", "wikimedia", "org"), "/w/api.php"),
        params={
            "action": "query", "format": "json", "generator": "search",
            "gsrsearch": f"{subject} filetype:bitmap", "gsrnamespace": 6, "gsrlimit": 10,
            "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1920,
        },
        headers=PHOTO_UA, timeout=20,
    )
    resp.raise_for_status()
    pages = (resp.json().get("query") or {}).get("pages") or {}
    words = [w for w in subject.lower().split() if len(w) > 2]
    for page in sorted(pages.values(), key=lambda x: x.get("index", 99)):
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}
        get = lambda k: re.sub(r"<[^>]+>", "", str((meta.get(k) or {}).get("value", ""))).strip()
        lic = get("LicenseShortName")
        ok = re.match(r"(?i)^(cc0|public domain|cc by \d)", lic)
        title = page.get("title", "")
        if (not ok or get("Restrictions") or title in USED_PHOTOS
                or info.get("mime") not in ("image/jpeg", "image/png")
                or info.get("width", 0) < 1280 or info.get("width", 0) < info.get("height", 1)
                or not any(w in title.lower() for w in words)):
            continue
        _save_photo(info.get("thumburl") or info["url"], out_path)
        USED_PHOTOS.add(title)
        author = get("Artist")[:40] or "Wikimedia Commons"
        return {
            "path": out_path,
            "label": f"자료 사진 · {author} / {lic}",
            "credit": f"{author} / {lic} / {info.get('descriptionurl', '')}",
        }
    return None


def _pixabay_search(query: str, orientation: str, video: bool = False) -> list:
    cache_path = os.path.join(ASSETS_DIR, "pixabay_cache.json")
    try:
        with open(cache_path, encoding="utf-8") as f:
            cache = json.load(f)
    except Exception:
        cache = {}
    cache = {k: v for k, v in cache.items() if time.time() - v.get("at", 0) < 86400}
    key = f"{query}|{orientation}|{video}"
    if key not in cache:
        params = {"key": PIXABAY_API_KEY, "q": query[:100], "safesearch": "true", "per_page": 20}
        if not video:
            params.update({"image_type": "photo", "orientation": orientation})
        resp = requests.get(
            _url(("pixabay", "com"), "/api/videos/" if video else "/api/"),
            params=params,
            timeout=20,
        )
        resp.raise_for_status()
        cache[key] = {"at": time.time(), "hits": resp.json().get("hits", [])}
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
    return cache[key]["hits"]


def _pixabay_photo(query: str, out_path: str, portrait: bool):
    if not (PIXABAY_API_KEY and query):
        return None
    hits = _pixabay_search(query, "vertical" if portrait else "horizontal")
    hits = [x for x in hits if x.get("id") not in USED_PHOTOS]
    if not hits:
        return None
    pick = hits[datetime.now(KST).timetuple().tm_yday % min(len(hits), 5)]
    _save_photo(pick["largeImageURL"], out_path)
    USED_PHOTOS.add(pick["id"])
    return {
        "path": out_path,
        "label": "자료 화면 · Pixabay",
        "credit": f"{pick.get('user', '')} / Pixabay / {pick.get('pageURL', '')}",
    }


def find_videos(query: str, out_prefix: str, category: str = "경제", portrait: bool = False):
    """Pixabay 자료 영상(최대 5개). 비율 맞는 클립 우선, 1초 지점 스틸컷 추출. 실패 시 None"""
    if not (PIXABAY_API_KEY and query):
        return None
    paths, credits = [], []
    try:
        hits = _pixabay_search(query, "any", video=True)

        def _clip_dims(h):
            fs = h.get("videos") or {}
            v = next((fs[k] for k in ("medium", "large", "small") if (fs.get(k) or {}).get("url")), {})
            return (v.get("width") or 1, v.get("height") or 1)

        if portrait:
            hits = sorted(hits, key=lambda h: (h.get("id") in USED_PHOTOS, _clip_dims(h)[0] > _clip_dims(h)[1]))
        else:
            hits = sorted(hits, key=lambda h: (h.get("id") in USED_PHOTOS, _clip_dims(h)[0] < _clip_dims(h)[1]))

        for hit in hits:
            if len(paths) >= MAX_CLIPS:
                break
            tags = {t.strip().lower() for t in str(hit.get("tags", "")).split(",")}
            if tags & PEOPLE_TAGS:
                continue
            files = hit.get("videos") or {}
            chosen = next((files[k] for k in ("medium", "large", "small") if (files.get(k) or {}).get("url")), None)
            if not chosen:
                continue
            path = f"{out_prefix}_clip{len(paths)}.mp4"
            try:
                resp = requests.get(chosen["url"], headers=PHOTO_UA, timeout=90)
                resp.raise_for_status()
                with open(path, "wb") as f:
                    f.write(resp.content)
                still = f"{out_prefix}_still{len(paths)}.jpg"
                r = subprocess.run(
                    ["ffmpeg", "-y", "-v", "error", "-ss", "1", "-i", path, "-frames:v", "1", still],
                    capture_output=True,
                )
                if r.returncode != 0 or not os.path.exists(still) or os.path.getsize(still) == 0:
                    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", path, "-frames:v", "1", still], check=True)
                with Image.open(still) as im:
                    im.verify()
            except Exception as e:
                print(f"[경고] 영상 클립 건너뜀: {str(e)[:100]}")
                continue
            paths.append(path)
            USED_PHOTOS.add(hit.get("id"))
            credits.append(f"{hit.get('user', '')} / Pixabay / {hit.get('pageURL', '')}")
    except Exception as e:
        print(f"[경고] 영상 검색 실패: {str(e).replace(PIXABAY_API_KEY, '***')[:120]}")
    if not paths:
        return None
    PHOTO_LOG.append(f"{category}: 영상 {len(paths)}개")
    print(f"[영상] Pixabay {len(paths)}개: {query}")
    return {
        "path": f"{out_prefix}_still0.jpg",
        "videos": paths,
        "label": "자료 영상 · Pixabay",
        "credit": "\n".join(credits),
    }


def build_background(videos: list[str], duration: float, size: tuple[int, int], out_mp4: str) -> str:
    """원본 소리 제거, 8초(CLIP_SECONDS)마다 클립 + 정적 와이드/타이트 2-카메라 교차"""
    w, h = size
    parts, t, i = [], 0.0, 0
    while t < duration + 0.5:
        length = min(CLIP_SECONDS, max(duration + 0.5 - t, 1.0))
        part = f"{out_mp4}.part{i}.mp4"
        if i % 2 == 1:
            sw, sh = (int(w * 1.18) // 2) * 2, (int(h * 1.18) // 2) * 2
            scale_crop = f"scale={sw}:{sh}:force_original_aspect_ratio=increase,crop={w}:{h}:(iw-{w})*0.5:(ih-{h})*0.44"
        else:
            scale_crop = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"
        vf = f"{scale_crop},eq=brightness=-0.03:contrast=1.05:saturation=0.92,fps={FPS},setsar=1,format=yuv420p"
        res = subprocess.run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-stream_loop", "-1", "-i", videos[i % len(videos)], "-t", f"{length:.3f}", "-an",
            "-vf", vf,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-video_track_timescale", "90000", part,
        ], capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"배경 클립 인코딩 실패: {res.stderr[:220]}")
        parts.append(part)
        t += length
        i += 1
    concat_mp4_files(parts, out_mp4, f"{out_mp4}.txt")
    for part in parts:
        try:
            os.remove(part)
        except Exception:
            pass
    return out_mp4


def find_photo(subject: str, query: str, out_path: str, portrait: bool = False, category: str = "경제"):
    steps = (
        ("내 사진", lambda: _local_photo(f"{subject} {query}")),
        ("커먼즈", lambda: _commons_photo(subject, out_path)),
        ("Pixabay", lambda: _pixabay_photo(query, out_path, portrait)),
        ("커먼즈(검색어)", lambda: _commons_photo(query, out_path)),
        ("커먼즈(기본)", lambda: _commons_photo(DEFAULT_PHOTO_QUERY.get(category, "Seoul skyline"), out_path)),
    )
    for name, step in steps:
        try:
            found = step()
            if found:
                print(f"[사진] {name}: {subject or query}")
                PHOTO_LOG.append(f"{category}: {name}")
                return found
        except Exception as e:
            msg = str(e).replace(PIXABAY_API_KEY, "***") if PIXABAY_API_KEY else str(e)
            print(f"[경고] {name} 사진 실패: {msg[:120]}")
    print(f"[사진] 없음, 다크 배경 사용: {subject or query}")
    PHOTO_LOG.append(f"{category}: 없음")
    return None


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
    for gx in range(32, width, 64):
        for gy in range(32, height, 64):
            gd.ellipse((gx - 1, gy - 1, gx + 1, gy + 1), fill=(145, 162, 192, 24))
    bg = Image.alpha_composite(bg, grid)
    DARK_BG_CACHE[key] = bg
    return bg.copy()


def photo_background(path: str | None, width: int, height: int, dim: int = 80, tint_rgb: tuple[int, int, int] | None = None) -> Image.Image:
    base_rgb = _lerp_color((14, 18, 26), tint_rgb, 0.35) if tint_rgb else (14, 18, 26)
    if not path or not os.path.exists(path):
        return get_dark_canvas(width, height, tint_rgb=tint_rgb)
    if CURRENT_PHOTO and CURRENT_PHOTO.get("videos") and path == CURRENT_PHOTO["path"]:
        alpha = 115 if dim >= 60 else (80 if tint_rgb else 56)
        return Image.new("RGBA", (width, height), base_rgb + (alpha,))
    img = ImageOps.fit(Image.open(path).convert("RGB"), (width, height), RESAMPLE).convert("RGBA")
    return Image.alpha_composite(img, Image.new("RGBA", img.size, base_rgb + (dim,)))


# ============================================================
# 9. 다크 다큐 미니멀 오버레이 & 3색 키네틱 무박스 자막 렌더링
# ============================================================
def _draw_centered_text(draw, box, text, font, fill, stroke_width=0, stroke_fill=None):
    x0, y0, x1, y1 = box
    sf = stroke_fill if stroke_fill is not None else fill
    bb = draw.textbbox((0, 0), text, font=font, stroke_width=stroke_width)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    draw.text((x0 + (x1 - x0 - tw) // 2 - bb[0], y0 + (y1 - y0 - th) // 2 - bb[1]),
              text, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=sf)


def _draw_wrapped_centered(draw, box, text, font, fill, line_gap=16, max_lines=3, stroke_width=0, stroke_fill=None):
    x0, y0, x1, y1 = box
    sf = stroke_fill if stroke_fill is not None else fill
    lines = wrap_text(draw, text, font, max(40, x1 - x0), stroke_width=stroke_width)[:max_lines]
    if not lines:
        return
    sizes = []
    for ln in lines:
        bb = draw.textbbox((0, 0), ln, font=font, stroke_width=stroke_width)
        sizes.append((ln, bb[2] - bb[0], bb[3] - bb[1], bb))
    total_h = sum(s[2] for s in sizes) + max(len(sizes) - 1, 0) * line_gap
    cy = y0 + (y1 - y0 - total_h) // 2
    for ln, lw, lh, bb in sizes:
        draw.text((x0 + (x1 - x0 - lw) // 2 - bb[0], cy - bb[1]), ln, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=sf)
        cy += lh + line_gap


def _shadow_text(img: Image.Image, lines: list[str], font, cx: int, top: int, fill=(255, 255, 255, 255), gap: int = 14):
    draw = ImageDraw.Draw(img)
    pos, y = [], top
    for ln in lines:
        bb = draw.textbbox((0, 0), ln, font=font)
        pos.append((cx - (bb[2] - bb[0]) // 2 - bb[0], y - bb[1], ln))
        y += bb[3] - bb[1] + gap
    shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    for x, ty, ln in pos:
        sd.text((x, ty + 4), ln, font=font, fill=(0, 0, 0, 255))
    shadow = shadow.filter(ImageFilter.GaussianBlur(7))
    img.alpha_composite(shadow)
    img.alpha_composite(shadow)
    draw = ImageDraw.Draw(img)
    for x, ty, ln in pos:
        draw.text((x, ty), ln, font=font, fill=fill)


def _draw_top_chrome(img: Image.Image, scene_label: str, mode: str, accent_rgb=(72, 104, 108)):
    w, _ = img.size
    draw = ImageDraw.Draw(img)
    if mode == "long":
        pill_f = load_korean_font(30)
        bb = draw.textbbox((0, 0), scene_label, font=pill_f)
        pw = max(140, (bb[2] - bb[0]) + 48)
        draw.rounded_rectangle([(56, 42), (56 + pw, 94)], radius=10, fill=accent_rgb + (235,))
        _draw_centered_text(draw, (56, 42, 56 + pw, 94), scene_label, pill_f, (255, 255, 255, 255))

        wm_f = load_korean_font(28)
        wbb = draw.textbbox((0, 0), CHANNEL_NAME, font=wm_f)
        wx = w - (wbb[2] - wbb[0]) - 56
        draw.text((wx, 52), CHANNEL_NAME, font=wm_f, fill=(225, 230, 238, 210))
    else:
        pill_f = load_korean_font(34)
        txt = f"{CHANNEL_NAME} · {scene_label}"
        bb = draw.textbbox((0, 0), txt, font=pill_f)
        pw = min(w - 90, (bb[2] - bb[0]) + 54)
        x0 = (w - pw) // 2
        draw.rounded_rectangle([(x0, 152), (x0 + pw, 214)], radius=12, fill=accent_rgb + (235,))
        _draw_centered_text(draw, (x0, 152, x0 + pw, 214), txt, pill_f, (255, 255, 255, 255))


def _draw_photo_label(img: Image.Image, mode: str):
    if not CURRENT_PHOTO:
        return
    draw = ImageDraw.Draw(img)
    font = load_korean_font(24)
    text = CURRENT_PHOTO["label"][:52]
    tw = draw.textbbox((0, 0), text, font=font)[2]
    w = img.size[0]
    x, y = (w - tw - 72, 108) if mode == "long" else ((w - tw) // 2, 236)
    draw.rounded_rectangle([(x - 14, y - 6), (x + tw + 14, y + 32)], radius=8, fill=(10, 12, 18, 195))
    draw.text((x, y), text, font=font, fill=(235, 238, 244, 245))


def _draw_term_banner(img: Image.Image, term: str, mode: str):
    w, _ = img.size
    y = 715 if mode == "long" else 1140
    font = load_korean_font(42 if mode == "long" else 44)
    draw = ImageDraw.Draw(img)
    text = f"{term} = {GLOSSARY[term][0]}"
    bb = draw.textbbox((0, 0), text, font=font)
    half = (bb[2] - bb[0]) // 2 + 28
    draw.rounded_rectangle((w // 2 - half, y - 14, w // 2 + half, y + bb[3] - bb[1] + 16), radius=14, fill=(14, 18, 26, 215))
    draw.text((w // 2 - (bb[2] - bb[0]) // 2 - bb[0], y - bb[1]), text, font=font, fill=DOC_AMBER + (255,))


def _pick_word_color(word: str, highlight_words: list[str], warn_words: list[str], dark_on_light: bool) -> tuple[int, int, int]:
    if dark_on_light:
        return INK_DARK
    clean = re.sub(r"[^0-9가-힣A-Za-z%]", "", word)
    if not clean:
        return DOC_WHITE
    if re.search(r"\d+(?:조|억|만|천|원|곳|개|명|년|월|일|배|%|퍼센트|건|종)", clean):
        return DOC_AMBER
    for ww in warn_words:
        ww_c = re.sub(r"[^0-9가-힣A-Za-z%]", "", str(ww))
        if len(ww_c) >= 2 and ww_c in clean:
            return DOC_CORAL
    if any(ch in word for ch in ('"', "“", "”")):
        return DOC_AMBER
    for hw in highlight_words:
        hw_c = re.sub(r"[^0-9가-힣A-Za-z%]", "", str(hw))
        if len(hw_c) >= 2 and hw_c in clean:
            return DOC_GREEN
    return DOC_WHITE


def _draw_subtitle(
    img: Image.Image,
    text: str,
    mode: str,
    highlight_words: list[str],
    warn_words: list[str],
    high_energy: bool = False,
    speaker: str = "",
):
    _draw_photo_label(img, mode)
    clean = " ".join(str(text or "").split())
    if not clean:
        return
    w, h = img.size
    if mode == "long":
        fsize = 66 if high_energy else 56
        max_w = 1520
        bottom = h - 56
    else:
        fsize = 72 if high_energy else 62
        max_w = w - 160
        bottom = 1480
    font = load_korean_font(fsize)
    draw = ImageDraw.Draw(img)
    lines = wrap_text(draw, clean, font, max_w)[:2]
    heights = [draw.textbbox((0, 0), ln, font=font) for ln in lines]
    gap = 14
    total = sum(b[3] - b[1] for b in heights) + gap * max(len(lines) - 1, 0)
    top_y = bottom - total

    # 밝은 반전 화면 위에서는 진한 먹색 글씨, 어두운 화면은 3색 강조+그림자
    under = img.crop((w // 4, max(0, top_y), w * 3 // 4, min(h, bottom))).convert("L").resize((1, 1)).getpixel((0, 0))
    alpha = img.getpixel((w // 2, max(0, min(h - 1, top_y))))[3]
    dark_on_light = (under > 175 and alpha > 210)
    space_w = _text_width(draw, " ", font)

    shadow = None
    if not dark_on_light:
        shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)

    placements = []
    cy = top_y
    for ln, bb in zip(lines, heights):
        words = ln.split(" ")
        widths = [_text_width(draw, wd, font) for wd in words]
        line_w = sum(widths) + space_w * max(len(words) - 1, 0)
        cx = (w - line_w) / 2.0
        for wd, wd_w in zip(words, widths):
            col = _pick_word_color(wd, highlight_words, warn_words, dark_on_light)
            y_draw = cy - bb[1]
            placements.append((cx, y_draw, wd, col))
            if shadow is not None:
                sd.text((cx, y_draw + 4), wd, font=font, fill=(0, 0, 0, 255))
            cx += wd_w + space_w
        cy += (bb[3] - bb[1]) + gap

    if shadow is not None:
        shadow = shadow.filter(ImageFilter.GaussianBlur(6))
        img.alpha_composite(shadow)
        img.alpha_composite(shadow)
    draw = ImageDraw.Draw(img)
    for cx, y_draw, wd, col in placements:
        draw.text((cx, y_draw), wd, font=font, fill=col + (255,))
    if speaker:
        tag_font = load_korean_font(38 if mode == "long" else 46)
        tw = _text_width(draw, speaker, tag_font) + 56
        th = 58 if mode == "long" else 70
        x0, y0 = (w - tw) / 2.0, top_y - th - 20
        draw.rounded_rectangle([(x0, y0), (x0 + tw, y0 + th)], radius=th // 2,
                               fill=(DOC_AMBER if speaker == "아이" else DOC_GREEN) + (255,))
        _draw_centered_text(draw, (x0, y0, x0 + tw, y0 + th), speaker, tag_font, INK_DARK + (255,))


def _render_photo_cut(
    mode: str,
    scene_label: str,
    title: str,
    accent_rgb=(72, 104, 108),
    tint_rgb: tuple[int, int, int] | None = None,
    badge_text: str = "",
) -> Image.Image:
    w, h = (1920, 1080) if mode == "long" else (1080, 1920)
    img = photo_background(CURRENT_PHOTO["path"] if CURRENT_PHOTO else None, w, h, dim=45, tint_rgb=tint_rgb)
    draw = ImageDraw.Draw(img)
    if badge_text:
        bf = load_korean_font(44 if mode == "long" else 48)
        bbb = draw.textbbox((0, 0), badge_text, font=bf)
        bw, bh = (bbb[2] - bbb[0]) + 52, (bbb[3] - bbb[1]) + 26
        bx0 = (w - bw) // 2
        by0 = 260 if mode == "long" else 560
        draw.rounded_rectangle([(bx0, by0), (bx0 + bw, by0 + bh)], radius=12, fill=accent_rgb + (245,))
        _draw_centered_text(draw, (bx0, by0, bx0 + bw, by0 + bh), badge_text, bf, (255, 255, 255, 255))

    font = load_korean_font(96 if mode == "long" else 88)
    lines = wrap_text(draw, title, font, w - (360 if mode == "long" else 140))[:2]
    _shadow_text(img, lines, font, w // 2, 390 if mode == "long" else 710, gap=28)
    _draw_top_chrome(img, scene_label, mode=mode, accent_rgb=accent_rgb)
    return img


def _draw_marked_lines(img, lines, font, cx, top, base, highlight_words, warn_words, gap=14):
    """그림자 큰 글씨. 핵심 단어는 노랑, 주의 단어는 코랄"""
    draw = ImageDraw.Draw(img)
    space = _text_width(draw, " ", font)
    shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    items, y = [], top
    for ln in lines:
        words = ln.split(" ")
        widths = [_text_width(draw, w, font) for w in words]
        x = cx - (sum(widths) + space * (len(words) - 1)) / 2.0
        bb = draw.textbbox((0, 0), ln, font=font)
        for word, ww in zip(words, widths):
            col = base
            if any(len(str(k)) >= 2 and str(k) in word for k in warn_words):
                col = DOC_CORAL
            elif any(len(str(k)) >= 2 and str(k) in word for k in highlight_words):
                col = DOC_AMBER
            items.append((x, y - bb[1], word, col))
            sd.text((x, y - bb[1] + 5), word, font=font, fill=(0, 0, 0, 255))
            x += ww + space
        y += bb[3] - bb[1] + gap
    shadow = shadow.filter(ImageFilter.GaussianBlur(8))
    img.alpha_composite(shadow)
    img.alpha_composite(shadow)
    draw = ImageDraw.Draw(img)
    for x, ty, word, col in items:
        draw.text((x, ty), word, font=font, fill=col + (255,))


def _pop_layer(layer: Image.Image, scale: float, opacity: float) -> Image.Image:
    """글자 층을 글자 중심 기준으로 확대/축소"""
    box = layer.getbbox()
    out = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    if not box:
        return out
    part = layer.crop(box)
    part = part.resize((max(1, int(part.width * scale)), max(1, int(part.height * scale))), RESAMPLE)
    if opacity < 1:
        part.putalpha(part.getchannel("A").point(lambda a: int(a * opacity)))
    cx, cy = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
    out.paste(part, (cx - part.width // 2, cy - part.height // 2))
    return out


def _render_clean_card(mode: str, scene_label: str, category: str, spec: dict, accent_rgb=(72, 104, 108),
                       highlight_words=(), warn_words=()):
    """반환: (배경+고정 글, 새로 등장하는 글 층)"""
    w, h = (1920, 1080) if mode == "long" else (1080, 1920)
    img = photo_background(CURRENT_PHOTO["path"] if CURRENT_PHOTO else None, w, h, dim=78)
    new_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    kind = spec["type"]
    title = spec.get("title") or spec.get("top_text") or spec.get("eyebrow") or category
    if kind == "twist":
        rows = [spec.get("bottom_text", "")]
    elif kind == "compare":
        rows = [
            f"{spec['left_label']}  ·  {spec['left_text']}",
            spec.get("symbol", "VS"),
            f"{spec['right_label']}  ·  {spec['right_text']}",
        ]
    elif kind == "stat":
        rows = [spec.get("big_text", ""), spec.get("caption", "")]
    else:
        rows = list(spec.get("items") or [])
    visible = spec.get("reveal", len(rows)) if kind == "steps" else len(rows)
    if kind == "steps":
        rows = [f"{i}.  {t}" for i, t in enumerate(rows, start=1)]
    elif kind == "check":
        rows = [f"✓  {t}" for t in rows]

    max_w = w - (240 if mode == "long" else 120)
    draw = ImageDraw.Draw(img)

    def fit(text: str, size: int, floor: int):
        font = load_korean_font(size)
        while size > floor and draw.textbbox((0, 0), text, font=font)[2] > max_w:
            size -= 4
            font = load_korean_font(size)
        return font, wrap_text(draw, text, font, max_w)[:2]

    long = mode == "long"
    y = 116 if long else 380
    font, lines = fit(title, 56 if long else 64, 42)
    _shadow_text(img, lines, font, w // 2, y, fill=DOC_AMBER + (255,))
    if long:
        y += 96 if len(lines) == 1 else 138
    else:
        y += 126 if len(lines) == 1 else 180
    big = kind in ("twist", "stat")
    for i, text in enumerate(rows):
        if big and i == 0:
            size, floor = (148 if long else 132), 86
        elif kind == "compare" and i == 1:
            size, floor = (52 if long else 60), 46
        else:
            size, floor = (74 if long else 82), (46 if long else 58)
        font, lines = fit(text, size, floor)
        if kind == "check":
            base = DOC_GREEN
        elif kind == "compare" and i == 1:
            base = DOC_CORAL
        else:
            base = DOC_WHITE
        if i < visible and lines:
            # steps는 방금 나온 항목만, 나머지 카드는 전부 등장 효과
            is_new = kind != "steps" or i == visible - 1
            _draw_marked_lines(new_layer if is_new else img, lines, font, w // 2, y, base, highlight_words, warn_words, gap=10 if long else 14)
        y += max(len(lines), 1) * (font.size + (10 if long else 12)) + (18 if long else 44)
    _draw_top_chrome(img, scene_label, mode=mode, accent_rgb=accent_rgb)
    return img, new_layer


def expand_slide_deck(title: str, cards: list[dict]) -> list[dict]:
    deck = [{"type": "opening", "title": title}]
    for c in cards:
        if c["type"] == "steps":
            for r in range(1, len(c["items"]) + 1):
                deck.append({**c, "reveal": r})
        else:
            deck.append(c)
    return deck


def render_scene_frames(
    mode: str,
    scene_label: str,
    category: str,
    title: str,
    cards: list[dict],
    sub_chunks: list[str],
    out_prefix: str,
    highlight_words: list[str],
    warn_words: list[str],
    terms: dict | None = None,
    accent_rgb=(72, 104, 108),
    tint_rgb: tuple[int, int, int] | None = None,
    hook_badge: str = "",
    is_hook: bool = False,
    is_final_payoff: bool = False,
    speakers: list[str] | None = None,
) -> list:
    deck = expand_slide_deck(title, cards)
    n_sub = max(len(sub_chunks), 1)
    n_cards = max(len(deck) - 1, 1)
    opening_cut = n_sub if is_hook else min(2, max(1, int(round(n_sub * 0.16))))
    remain_subs = max(1, n_sub - opening_cut)

    cache = {}
    frames = []  # (자막번호, 경로, 시간비율 정보)
    prev_slide = None
    use_png = bool(CURRENT_PHOTO and CURRENT_PHOTO.get("videos"))
    for sub_idx, sub_text in enumerate(sub_chunks):
        slide = 0 if (is_hook or sub_idx < opening_cut) else (1 + min(n_cards - 1, int((sub_idx - opening_cut) * n_cards / remain_subs)))
        if slide not in cache:
            spec = deck[slide]
            if slide == 0:
                base = _render_photo_cut(
                    mode, scene_label, spec["title"],
                    accent_rgb=accent_rgb, tint_rgb=tint_rgb, badge_text=hook_badge,
                )
                cache[slide] = (base, None)
            else:
                cache[slide] = _render_clean_card(
                    mode, scene_label, category, spec, accent_rgb=accent_rgb,
                    highlight_words=highlight_words, warn_words=warn_words,
                )
        base, layer = cache[slide]
        high_e = is_hook or (is_final_payoff and sub_idx >= n_sub - 4)
        # 새 글이 나올 때만 0.17초 '톡' 효과 (이후는 고정)
        steps = [(None, None, None)]
        if layer is not None and slide != prev_slide:
            steps = [(0.82, 0.6, 2 / FPS), (1.07, 1.0, 2 / FPS), (1.0, 1.0, None)]
        prev_slide = slide
        for n, (scale, opacity, dur) in enumerate(steps):
            frame = base.copy()
            if layer is not None:
                frame.alpha_composite(layer if scale in (None, 1.0) else _pop_layer(layer, scale, opacity))
            _draw_subtitle(frame, sub_text, mode=mode, highlight_words=highlight_words, warn_words=warn_words, high_energy=high_e,
                           speaker=speakers[sub_idx] if speakers else "")
            if terms and sub_idx in terms:
                _draw_term_banner(frame, terms[sub_idx], mode)
            if use_png:
                out_path = f"{out_prefix}_f_{sub_idx}_{n}.png"
                frame.save(out_path, format="PNG", compress_level=1)
            else:
                out_path = f"{out_prefix}_f_{sub_idx}_{n}.jpg"
                frame.convert("RGB").save(out_path, format="JPEG", quality=92)
            frames.append((sub_idx, out_path, dur))
    return frames


def render_scene_mp4(
    frames: list,
    sub_durs: list[float],
    audio_dur: float,
    audio_wav: str,
    out_mp4: str,
    concat_txt: str,
    bg_videos: list[str] | None = None,
):
    padded = list(sub_durs)
    if padded:
        padded[-1] += 0.25
    used: dict = {}
    ordered = []
    for sub_idx, path, dur in frames:
        total = max(0.08, padded[sub_idx])
        if dur is None:  # 효과 프레임이 쓴 시간을 뺀 나머지 (자막 싱크 유지)
            dur = max(0.04, total - used.get(sub_idx, 0.0))
        else:
            used[sub_idx] = used.get(sub_idx, 0.0) + dur
        ordered.append((os.path.abspath(path), dur))

    lines = []
    for path, dur in ordered:
        lines.append(f"file '{_ffmpeg_quote(path)}'")
        lines.append(f"duration {dur:.3f}")
    lines.append(f"file '{_ffmpeg_quote(ordered[-1][0])}'")
    with open(concat_txt, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    safe_dur = max(audio_dur + 0.08, 0.1)
    if bg_videos:
        with Image.open(ordered[0][0]) as im:
            first_size = im.size
        bg = build_background(bg_videos, safe_dur, first_size, f"{out_mp4}.bg.mp4")
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", bg,
            "-f", "concat", "-safe", "0", "-i", concat_txt,
            "-i", audio_wav,
            "-filter_complex", f"[1:v]fps={FPS},format=rgba[ov];[0:v][ov]overlay=0:0:eof_action=repeat,format=yuv420p[v]",
            "-map", "[v]", "-map", "2:a",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
            "-r", str(FPS), "-pix_fmt", "yuv420p", "-video_track_timescale", "90000",
            "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
            "-t", f"{safe_dur:.3f}",
            "-movflags", "+faststart",
            out_mp4,
        ]
    else:
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", concat_txt,
            "-i", audio_wav,
            "-vf", f"fps={FPS},format=yuv420p",
            "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
            "-r", str(FPS), "-pix_fmt", "yuv420p", "-video_track_timescale", "90000",
            "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
            "-t", f"{safe_dur:.3f}",
            "-movflags", "+faststart",
            out_mp4,
        ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg 장면 렌더링 실패 ({out_mp4}): {res.stderr}")


# ============================================================
# 10. 고대비 4레이아웃 x 4컬러 썸네일 엔진 (A/B/C 레고 조립 3종)
# ============================================================
def _create_themed_thumb_bg(width: int, height: int, theme_key: str, photo: str | None = None) -> Image.Image:
    t = THUMB_THEMES.get(theme_key, THUMB_THEMES["crisis"])
    if photo and os.path.exists(photo):
        img = ImageOps.fit(Image.open(photo).convert("RGB"), (width, height), RESAMPLE).convert("RGBA")
        tint_layer = Image.new("RGBA", (width, height), t["center"] + (135,))
        return Image.alpha_composite(img, tint_layer)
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
    ov = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    for i in range(-height, width + height, 110):
        od.line([(i, 0), (i + height // 2, height)], fill=(255, 255, 255, 14), width=2)
    return Image.alpha_composite(bg, ov)


def _paste_icon_emblem(img: Image.Image, icon_path: str | None, cx: int, cy: int, radius: int, ring_rgb: tuple[int, int, int]):
    if not icon_path or not os.path.exists(icon_path):
        return
    try:
        pad = 30
        sh = Image.new("RGBA", (radius * 2 + pad * 2, radius * 2 + pad * 2), (0, 0, 0, 0))
        ImageDraw.Draw(sh).ellipse((pad, pad, pad + radius * 2, pad + radius * 2), fill=(0, 0, 0, 175))
        sh = sh.filter(ImageFilter.GaussianBlur(14))
        img.alpha_composite(sh, (cx - radius - pad, cy - radius - pad + 10))
        draw = ImageDraw.Draw(img)
        draw.ellipse((cx - radius - 10, cy - radius - 10, cx + radius + 10, cy + radius + 10), fill=ring_rgb + (255,))
        draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=(255, 255, 255, 255))
        art = Image.open(icon_path).convert("RGBA")
        art.thumbnail((int(radius * 1.54), int(radius * 1.54)), RESAMPLE)
        img.alpha_composite(art, (cx - art.width // 2, cy - art.height // 2))
    except Exception as e:
        print(f"[경고] 썸네일 아이콘 합성 건너뜀: {e}")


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
    photo: str | None = None,
) -> tuple[str, str]:
    w, h = 1280, 720
    t = THUMB_THEMES.get(theme_key, THUMB_THEMES["crisis"])
    if layout_key not in THUMB_LAYOUTS:
        layout_key = THUMB_LAYOUTS[(datetime.now(KST).timetuple().tm_yday + datetime.now(KST).hour // 6) % len(THUMB_LAYOUTS)]

    img = _create_themed_thumb_bg(w, h, theme_key, photo=photo)
    icon_path = None if photo else pick_local_illustration(f"{match_hint} {line1_text} {line2_text}", "경제")
    draw = ImageDraw.Draw(img)

    if layout_key == "split_right":
        draw.polygon([(830, 0), (w, 0), (w, h), (740, h)], fill=t["badge"] + (215,))
        _paste_icon_emblem(img, icon_path, cx=1030, cy=335, radius=160, ring_rgb=(255, 255, 255))
        draw = ImageDraw.Draw(img)
        if top_text and top_text.strip():
            tf = load_korean_font(58)
            tbb = draw.textbbox((0, 0), top_text.strip(), font=tf)
            pw, ph = min(680, (tbb[2] - tbb[0]) + 64), (tbb[3] - tbb[1]) + 34
            draw.rounded_rectangle([(56, 54), (56 + pw, 54 + ph)], radius=18, fill=(255, 255, 255, 250))
            _draw_centered_text(draw, (56, 54, 56 + pw, 54 + ph), top_text.strip(), tf, (14, 16, 22, 255))
        f1, sw1, _, h1, bb1 = _fit_single_line(draw, line1_text, max_w=700, max_size=142, min_size=68)
        f2, sw2, _, h2, bb2 = _fit_single_line(draw, line2_text, max_w=700, max_size=152, min_size=68)
        _draw_stroked_text(draw, 56 - bb1[0], 235 - bb1[1], line1_text, f1, t["line1"] + (255,), sw1)
        _draw_stroked_text(draw, 56 - bb2[0], 235 + h1 + 36 - bb2[1], line2_text, f2, t["line2"] + (255,), sw2)
    elif layout_key == "top_banner":
        banner_h = 136
        draw.rectangle([(0, 0), (w, banner_h)], fill=t["badge"] + (255,))
        _draw_centered_text(draw, (40, 0, w - 40, banner_h), (top_text or "핵심 이슈").strip(), load_korean_font(76), (255, 255, 255, 255))
        _paste_icon_emblem(img, icon_path, cx=1050, cy=410, radius=152, ring_rgb=(255, 255, 255))
        draw = ImageDraw.Draw(img)
        f1, sw1, _, h1, bb1 = _fit_single_line(draw, line1_text, max_w=780 if icon_path else w - 120, max_size=146, min_size=70)
        f2, sw2, _, h2, bb2 = _fit_single_line(draw, line2_text, max_w=780 if icon_path else w - 120, max_size=156, min_size=70)
        _draw_stroked_text(draw, 60 - bb1[0], 220 - bb1[1], line1_text, f1, t["line1"] + (255,), sw1)
        _draw_stroked_text(draw, 60 - bb2[0], 220 + h1 + 38 - bb2[1], line2_text, f2, t["line2"] + (255,), sw2)
    elif layout_key == "quote_slash":
        draw.rectangle([(56, 56), (78, 196)], fill=t["line2"] + (255,))
        if top_text and top_text.strip():
            draw.text((106, 78), top_text.strip(), font=load_korean_font(76), fill=t["line2"] + (255,))
        _paste_icon_emblem(img, icon_path, cx=1065, cy=180, radius=130, ring_rgb=t["line2"])
        draw = ImageDraw.Draw(img)
        f1, sw1, w1, h1, bb1 = _fit_single_line(draw, line1_text, max_w=w - 110, max_size=152, min_size=72)
        f2, sw2, w2, h2, bb2 = _fit_single_line(draw, line2_text, max_w=w - 110, max_size=162, min_size=72)
        y2 = h - 94 - h2
        y1 = y2 - 28 - h1
        bx0, bx1 = max(36, (w - w2) // 2 - 32), min(w - 36, (w + w2) // 2 + 32)
        draw.rounded_rectangle([(bx0, y2 - 16), (bx1, y2 + h2 + 16)], radius=18, fill=t["badge"] + (250,))
        _draw_stroked_text(draw, (w - w1) // 2 - bb1[0], y1 - bb1[1], line1_text, f1, (255, 255, 255, 255), sw1)
        _draw_stroked_text(draw, (w - w2) // 2 - bb2[0], y2 - bb2[1], line2_text, f2, (255, 255, 255, 255), sw2)
    else:
        _paste_icon_emblem(img, icon_path, cx=w // 2, cy=185, radius=132, ring_rgb=t["badge"])
        draw = ImageDraw.Draw(img)
        if top_text and top_text.strip():
            tf = load_korean_font(60)
            tbb = draw.textbbox((0, 0), top_text.strip(), font=tf)
            pw, ph = min(460, (tbb[2] - tbb[0]) + 56), (tbb[3] - tbb[1]) + 32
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


def make_thumbnail_candidates(pkg: dict, out_dir: str, date_tag: str, photos: list[str] | None = None) -> list[dict]:
    theme_keys = list(THUMB_THEMES.keys())
    base_theme_idx = theme_keys.index(pkg["thumbnail_theme"]) if pkg["thumbnail_theme"] in theme_keys else 0
    base_layout_idx = (datetime.now(KST).timetuple().tm_yday + datetime.now(KST).hour // 6) % len(THUMB_LAYOUTS)
    alts = pkg.get("thumbnail_alts") or []
    specs = [
        ("A", pkg.get("thumbnail_switch", "메인"), pkg["thumbnail_top"], pkg["thumbnail_line1"], pkg["thumbnail_line2"]),
        ("B", alts[0].get("switch", "대안B"), alts[0]["top"], alts[0]["line1"], alts[0]["line2"]),
        ("C", alts[1].get("switch", "대안C"), alts[1]["top"], alts[1]["line1"], alts[1]["line2"]),
    ]
    valid_photos = [p for p in (photos or []) if p and os.path.exists(p)]

    results = []
    for i, (label, sw_name, top_t, l1, l2) in enumerate(specs):
        th_key = theme_keys[(base_theme_idx + i) % len(theme_keys)]
        ly_key = THUMB_LAYOUTS[(base_layout_idx + i) % len(THUMB_LAYOUTS)]
        p_use = valid_photos[i % len(valid_photos)] if valid_photos else None
        out_path = os.path.join(out_dir, f"thumbnail_{date_tag}_{label}.jpg")
        path, used_layout = make_thumbnail(
            top_t, l1, l2, out_path, theme_key=th_key, match_hint=pkg["title"], layout_key=ly_key, photo=p_use,
        )
        results.append({
            "label": label,
            "switch": sw_name,
            "path": path,
            "theme": th_key,
            "layout": used_layout,
            "caption": f"[{label}안 · {sw_name} · {th_key}/{used_layout}] {top_t} | {l1} / {l2}",
        })
    return results


def make_shorts_thumbnail(hook: str, category: str, theme_key: str, match_hint: str, out_path: str, photo: str | None = None) -> str:
    w, h = 1080, 1920
    t = THUMB_THEMES.get(theme_key, THUMB_THEMES["money"])
    img = _create_themed_thumb_bg(w, h, theme_key, photo=photo)
    icon_path = None if photo else pick_local_illustration(f"{match_hint} {hook}", category)
    _paste_icon_emblem(img, icon_path, cx=w // 2, cy=520, radius=210, ring_rgb=t["badge"])

    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([(60, 820), (w - 60, 1340)], radius=44, fill=(10, 12, 18, 235), outline=t["badge"] + (255,), width=10)
    _draw_wrapped_centered(
        draw, (100, 850, w - 100, 1310), hook, load_korean_font(112), t["line2"] + (255,),
        line_gap=32, max_lines=3, stroke_width=8, stroke_fill=(0, 0, 0, 255),
    )
    img.convert("RGB").save(out_path, format="JPEG", quality=94)
    return out_path


# ============================================================
# 11. FFmpeg 병합 · BGM 자동 더킹 · 음량 정규화 · 업로드 · 텔레그램
# ============================================================
def concat_mp4_files(mp4_list: list[str], out_mp4: str, list_txt: str):
    if not mp4_list:
        raise RuntimeError("병합할 mp4 파일 목록이 비어 있습니다.")
    lines = [f"file '{_ffmpeg_quote(os.path.abspath(p))}'" for p in mp4_list]
    with open(list_txt, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    res = subprocess.run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", list_txt,
        "-c", "copy", "-movflags", "+faststart", out_mp4,
    ], capture_output=True, text=True)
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
        f"[0:a]aformat=sample_rates=44100:channel_layouts=stereo,asplit=2[voice_main][voice_sc];"
        f"[1:a]aformat=sample_rates=44100:channel_layouts=stereo,"
        f"lowpass=f=2800,volume={BGM_VOLUME:.3f},afade=t=in:st=0:d=1.5[bgm_soft];"
        f"[bgm_soft][voice_sc]sidechaincompress=threshold=0.02:ratio=5:attack=30:release=500[bgm_duck];"
        f"[voice_main][bgm_duck]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]"
    )
    res = subprocess.run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", in_mp4, "-stream_loop", "-1", "-i", bgm_path,
        "-filter_complex", filter_norm,
        "-map", "0:v", "-map", "[aout]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
        "-shortest", "-movflags", "+faststart", out_mp4,
    ], capture_output=True, text=True)
    if res.returncode == 0 and os.path.exists(out_mp4):
        print(f"[BGM 자동 더킹 합성 완료] {os.path.basename(out_mp4)}")
        return out_mp4
    print(f"[경고] BGM 합성 실패, 음성만 유지: {res.stderr[:200]}")
    return in_mp4


def normalize_loudness(in_mp4: str, out_mp4: str) -> str:
    res = subprocess.run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", in_mp4,
        "-c:v", "copy", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
        "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-movflags", "+faststart", out_mp4,
    ], capture_output=True, text=True)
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
    video_id = youtube.videos().insert(part="snippet,status", body=body, media_body=media).execute()["id"]

    thumb_status = "미지정"
    if thumbnail_path and os.path.exists(thumbnail_path):
        try:
            youtube.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(thumbnail_path, mimetype="image/jpeg")).execute()
            thumb_status = "성공"
            print(f"[유튜브] 썸네일 업로드 완료: {video_id}")
        except Exception as e:
            thumb_status = f"실패 ({e})"
            print(f"[경고] 썸네일 업로드 실패: {e}")
    return video_id, thumb_status


def send_telegram_message(text: str):
    url = _url(("api", "telegram", "org"), f"/bot{TELEGRAM_BOT_TOKEN}/sendMessage")
    resp = requests.post(url, json={"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}, timeout=30)
    if resp.status_code != 200:
        print(f"[경고] 텔레그램 전송 실패 ({resp.status_code}): {resp.text[:300]}")


def send_telegram_photo(file_path: str, caption: str = ""):
    url = _url(("api", "telegram", "org"), f"/bot{TELEGRAM_BOT_TOKEN}/sendPhoto")
    with open(file_path, "rb") as f:
        resp = requests.post(url, data={"chat_id": TELEGRAM_CHAT_ID, "caption": caption[:1000]}, files={"photo": (os.path.basename(file_path), f, "image/jpeg")}, timeout=60)
    if resp.status_code != 200:
        print(f"[경고] 텔레그램 이미지 전송 실패 ({resp.status_code}): {resp.text[:300]}")


def send_telegram_document(file_path: str, caption: str = ""):
    url = _url(("api", "telegram", "org"), f"/bot{TELEGRAM_BOT_TOKEN}/sendDocument")
    with open(file_path, "rb") as f:
        resp = requests.post(url, data={"chat_id": TELEGRAM_CHAT_ID, "caption": caption[:1000]}, files={"document": (os.path.basename(file_path), f, "text/plain; charset=utf-8")}, timeout=60)
    if resp.status_code != 200:
        print(f"[경고] 텔레그램 파일 전송 실패 ({resp.status_code}): {resp.text[:300]}")


def save_script_txt(pkg: dict, issues: list[str], out_path: str) -> str:
    poll = pkg["community_poll"]
    lines = [
        f"=== {TODAY_STR} {CHANNEL_NAME} 아빠·아이 대화 대본 (아빠 {AUDIO_SPEED}x / 아이 {CHILD_AUDIO_SPEED}x) ===",
        f"롱폼 제목: {pkg['title']}",
        f"썸네일 A안 ({pkg['thumbnail_switch']} / {pkg['thumbnail_theme']}): [{pkg['thumbnail_top']}] {pkg['thumbnail_line1']} / {pkg['thumbnail_line2']}",
        f"썸네일 B안 ({pkg['thumbnail_alts'][0]['switch']}): [{pkg['thumbnail_alts'][0]['top']}] {pkg['thumbnail_alts'][0]['line1']} / {pkg['thumbnail_alts'][0]['line2']}",
        f"썸네일 C안 ({pkg['thumbnail_alts'][1]['switch']}): [{pkg['thumbnail_alts'][1]['top']}] {pkg['thumbnail_alts'][1]['line1']} / {pkg['thumbnail_alts'][1]['line2']}",
        "",
        "=== 부모용 복붙 요약 ===",
        f"아이에게 딱 한 문장: {pkg.get('kid_one_liner', '')}",
        f"오늘 저녁 아이와 나눌 질문: {pkg.get('dinner_question', '')}",
        "",
        "=== 커뮤니티 투표 (복붙용) ===",
        f"Q. {poll['question']}",
        *[f"  - {opt}" for opt in poll["options"]],
        "",
        "[전용 훅 0~20초]",
        *[f"{ln['speaker']}: {ln['text']}" for ln in pkg["hook"]["lines"]],
        "",
    ]
    for i, sc in enumerate(pkg["long_scenes"], start=1):
        card_types = ", ".join(c["type"] for c in sc["cards"])
        lines.extend([
            f"[장면 {i} - {sc['role']} / {sc['category']}] {sc['subtitle']}",
            f"카드 구성: opening -> {card_types}",
            *[f"{ln['speaker']}: {ln['text']}" for ln in sc["lines"]],
            f"반전 한 줄: {sc['punchline']}" if sc["punchline"] else "",
            "",
        ])
    sh = pkg["shorts"]
    lines.extend([
        "=== 15~20초 쇼츠 대본 ===",
        f"쇼츠 제목: {sh['title']}",
        *[f"{ln['speaker']}: {ln['text']}" for ln in sh["lines"]],
        "",
        "=== 자동 검사 결과 ===",
        "\n".join(issues) if issues else "통과",
        "",
    ])
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(ln for ln in lines if ln is not None))
    return out_path


# ============================================================
# 12. 메인 파이프라인
# ============================================================
def main():
    print(f"=== [{TODAY_STR}] {CHANNEL_NAME} 아빠·아이 대화 봇 실행 (아빠 {AUDIO_SPEED}x / 아이 {CHILD_AUDIO_SPEED}x) ===")
    resolve_korean_font_path()
    bgm_path = find_bgm_path()
    print(f"[BGM] {bgm_path if bgm_path else '없음 (음성만 출력)'}")

    news_data = collect_all_news()
    pkg, issues = generate_checked_package(news_data)
    script_txt = save_script_txt(pkg, issues, os.path.join(OUTPUT_DIR, f"script_{DATE_TAG}.txt"))

    if pkg.get("hold"):  # 틀렸거나 확인 안 된 문장이 남으면 음성·영상·업로드를 하지 않음
        head = "<b>⛔ 업로드 보류: 확인 안 된 문장이 남아 있어요</b>\n다시 실행하면 새 대본을 만들어요.\n"
        send_telegram_message(head + "\n".join(f"- {html.escape(str(i)[:250])}" for i in issues[:10]))
        send_telegram_document(script_txt, caption=f"{TODAY_STR} 보류된 대본")
        return

    global CURRENT_PHOTO
    long_mp4_parts = []
    used_terms: set = set()
    credits: list[str] = []
    thumb_photos: list[str] = []
    total_long_sec = 0.0
    t_cfg = THUMB_THEMES.get(pkg["thumbnail_theme"], THUMB_THEMES["crisis"])

    # 1) 전용 훅 (0~20초): 첫 문장 제목 일치 + 썸네일 테마 색감/뱃지 미러링
    hook = pkg["hook"]
    print("[전용 훅 0~20초] 생성 시작")
    hook_prefix = os.path.join(OUTPUT_DIR, f"long_{DATE_TAG}_0_hook")
    hook_wav, hook_subs, hook_durs, hook_dur, hook_spk = synthesize_scene_audio_and_subs(hook, hook_prefix, max_chars=14)
    CURRENT_PHOTO = (
        find_videos(hook["photo_query"], hook_prefix, "훅")
        or find_photo(hook["photo_subject"], hook["photo_query"], f"{hook_prefix}_photo.jpg", category="훅")
    )
    if CURRENT_PHOTO:
        credits.append(CURRENT_PHOTO["credit"])
        thumb_photos.append(CURRENT_PHOTO["path"])
    hook_frames = render_scene_frames(
        mode="long",
        scene_label="핵심 오프닝",
        category="훅",
        title=hook["subtitle"],
        cards=[],
        sub_chunks=hook_subs,
        out_prefix=hook_prefix,
        highlight_words=hook["highlight_words"],
        warn_words=hook["warn_words"],
        terms=None,
        accent_rgb=t_cfg["badge"],
        tint_rgb=t_cfg["tint"],
        hook_badge=pkg["thumbnail_top"],
        is_hook=True,
        speakers=hook_spk,
    )
    hook_mp4 = f"{hook_prefix}.mp4"
    render_scene_mp4(hook_frames, hook_durs, hook_dur, hook_wav, hook_mp4, f"{hook_prefix}_concat.txt",
                     bg_videos=(CURRENT_PHOTO or {}).get("videos"))
    long_mp4_parts.append(hook_mp4)
    total_long_sec += hook_dur
    print(f"  -> 훅 길이: {hook_dur:.1f}초")

    # 2) 본론 장면 (앞 issue들 -> brief 환기 -> 마지막 issue Big Payoff)
    total_scenes = len(pkg["long_scenes"])
    for idx, sc in enumerate(pkg["long_scenes"], start=1):
        print(f"[롱폼 장면 {idx}/{total_scenes}] {sc['role']} / {sc['category']} - 카드 {len(sc['cards'])}장")
        prefix = os.path.join(OUTPUT_DIR, f"long_{DATE_TAG}_{idx}")
        fast_wav, sub_chunks, sub_durs, audio_dur, spk = synthesize_scene_audio_and_subs(sc, prefix, max_chars=16)

        CURRENT_PHOTO = (
            find_videos(sc["photo_query"], prefix, sc["category"])
            or find_photo(sc["photo_subject"], sc["photo_query"], f"{prefix}_photo.jpg", category=sc["category"])
        )
        if CURRENT_PHOTO:
            credits.append(CURRENT_PHOTO["credit"])
            if len(thumb_photos) < 3:
                thumb_photos.append(CURRENT_PHOTO["path"])

        is_payoff = (idx == total_scenes and sc["role"] == "issue")
        label = "한눈에 정리" if sc["role"] == "brief" else f"{idx} · {sc['category']}"
        frame_paths = render_scene_frames(
            mode="long",
            scene_label=label,
            category=sc["category"],
            title=sc["subtitle"],
            cards=sc["cards"],
            sub_chunks=sub_chunks,
            out_prefix=prefix,
            highlight_words=sc["highlight_words"],
            warn_words=sc["warn_words"],
            terms=find_terms(sub_chunks, used_terms),
            accent_rgb=ACCENT_ORANGE if is_payoff else (72, 104, 108),
            is_final_payoff=is_payoff,
            speakers=spk,
        )
        scene_mp4 = f"{prefix}.mp4"
        render_scene_mp4(frame_paths, sub_durs, audio_dur, fast_wav, scene_mp4, f"{prefix}_concat.txt",
                         bg_videos=(CURRENT_PHOTO or {}).get("videos"))
        long_mp4_parts.append(scene_mp4)
        total_long_sec += audio_dur

    long_raw_mp4 = os.path.join(OUTPUT_DIR, f"long_raw_{DATE_TAG}.mp4")
    concat_mp4_files(long_mp4_parts, long_raw_mp4, os.path.join(OUTPUT_DIR, "long_scenes_list.txt"))
    long_final_mp4 = mix_bgm_into_video(long_raw_mp4, os.path.join(OUTPUT_DIR, f"long_final_{DATE_TAG}.mp4"), bgm_path)

    # 3) 15~20초 초압축 쇼츠
    sh = pkg["shorts"]
    print(f"[쇼츠 생성] {sh['category']} - 카드 {len(sh['cards'])}장")
    sh_prefix = os.path.join(OUTPUT_DIR, f"shorts_{DATE_TAG}")
    sh_wav, sh_subs, sh_durs, sh_dur, sh_spk = synthesize_scene_audio_and_subs(sh, sh_prefix, max_chars=12)

    CURRENT_PHOTO = (
        find_videos(sh["photo_query"], sh_prefix, "쇼츠", portrait=True)
        or find_photo(sh["photo_subject"], sh["photo_query"], f"{sh_prefix}_photo.jpg", portrait=True, category="쇼츠")
    )
    sh_videos = (CURRENT_PHOTO or {}).get("videos")
    sh_photo, sh_credit = (CURRENT_PHOTO["path"], CURRENT_PHOTO["credit"]) if CURRENT_PHOTO else (None, "")

    theme_keys = list(THUMB_THEMES.keys())
    sh_theme = theme_keys[(theme_keys.index(pkg["thumbnail_theme"]) + 1) % len(theme_keys)]
    sh_frames = render_scene_frames(
        mode="shorts",
        scene_label=sh["category"],
        category=sh["category"],
        title=sh["hook_text"],
        cards=sh["cards"],
        sub_chunks=sh_subs,
        out_prefix=sh_prefix,
        highlight_words=sh["highlight_words"],
        warn_words=sh["warn_words"],
        terms=find_terms(sh_subs, set(), limit=1),
        accent_rgb=THUMB_THEMES[sh_theme]["badge"],
        tint_rgb=THUMB_THEMES[sh_theme]["tint"],
        is_final_payoff=True,
        speakers=sh_spk,
    )
    sh_raw_mp4 = os.path.join(OUTPUT_DIR, f"shorts_raw_{DATE_TAG}.mp4")
    render_scene_mp4(sh_frames, sh_durs, sh_dur, sh_wav, sh_raw_mp4, f"{sh_prefix}_concat.txt", bg_videos=sh_videos)
    sh_final_mp4 = mix_bgm_into_video(sh_raw_mp4, os.path.join(OUTPUT_DIR, f"shorts_final_{DATE_TAG}.mp4"), bgm_path)

    long_final_mp4 = normalize_loudness(long_final_mp4, os.path.join(OUTPUT_DIR, f"long_loud_{DATE_TAG}.mp4"))
    sh_final_mp4 = normalize_loudness(sh_final_mp4, os.path.join(OUTPUT_DIR, f"shorts_loud_{DATE_TAG}.mp4"))

    CURRENT_PHOTO = None
    thumb_candidates = make_thumbnail_candidates(pkg, OUTPUT_DIR, DATE_TAG, photos=thumb_photos)
    thumb_a = thumb_candidates[0]
    sh_thumb = make_shorts_thumbnail(
        sh["hook_text"], sh["category"], sh_theme, sh["title"],
        os.path.join(OUTPUT_DIR, f"shorts_thumb_{DATE_TAG}.jpg"), photo=sh_photo,
    )

    youtube = build_youtube_client()
    notice = "\n\n※ 정보 제공 목적이며 투자 권유가 아닙니다. 투자 판단과 책임은 본인에게 있습니다."
    pkg["description"] += (
        f"\n\n[아이에게 딱 한 문장]\n{pkg['kid_one_liner']}"
        f"\n\n[오늘 저녁 아이와 나눌 질문]\n{pkg['dinner_question']}"
        + notice
    )
    sh["description"] += notice
    long_credits = list(dict.fromkeys(
        ln.strip() for c in credits if c for ln in c.splitlines() if ln.strip()
    ))
    if long_credits:
        pkg["description"] += "\n\n[사진·영상 출처]\n" + "\n".join(long_credits)
    if sh_credit:
        sh["description"] += "\n\n[사진·영상 출처]\n" + sh_credit

    long_title = sanitize_youtube_title(pkg["title"])
    shorts_title = sanitize_youtube_title(sh["title"], suffix="#Shorts")

    long_id, long_thumb_status, long_err = None, "미시도", None
    shorts_id, shorts_err, sh_thumb_status = None, None, "미시도"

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
            if long_id else sh["description"]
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
        f"<b>[{html.escape(TODAY_STR)}] {CHANNEL_NAME} 실행 결과 (아빠 {AUDIO_SPEED}x / 아이 {CHILD_AUDIO_SPEED}x)</b>",
        f"훅 길이: {hook_dur:.1f}초 | 롱폼: {long_mm}분 {long_ss:02d}초 | 쇼츠: {int(sh_dur)}초",
        "",
    ]
    if long_id:
        msg_parts.extend([
            f"<b>롱폼:</b> {html.escape(long_title)}",
            f"적용 썸네일 (A안 {html.escape(thumb_a['switch'])} · {html.escape(thumb_a['theme'])}/{html.escape(thumb_a['layout'])}): {html.escape(long_thumb_status)}",
            f"검수: {_url(('studio', 'youtube', 'com'), f'/video/{long_id}/edit')}",
            f"미리보기: {_url(('youtu', 'be'), f'/{long_id}')}",
            "",
        ])
    else:
        msg_parts.extend([
            f"<b>롱폼 업로드 실패:</b> {html.escape(long_title)}",
            f"사유: {html.escape((long_err or '')[:220])}",
            "",
        ])

    if shorts_id:
        msg_parts.extend([
            f"<b>쇼츠 ({html.escape(sh['category'])}):</b> {html.escape(shorts_title)}",
            f"썸네일 ({html.escape(sh_theme)}): {html.escape(sh_thumb_status)}",
            f"검수: {_url(('studio', 'youtube', 'com'), f'/video/{shorts_id}/edit')}",
            "",
        ])
    else:
        msg_parts.extend([
            f"<b>쇼츠 업로드 실패:</b> {html.escape(shorts_title)}",
            f"사유: {html.escape((shorts_err or '')[:220])}",
            "",
        ])

    if total_long_sec < 480:
        msg_parts.append("⚠️ 롱폼이 8분 미만이에요 (중간광고 기준에 못 미침)")
    if not ELEVENLABS_CHILD_VOICE_ID:
        msg_parts.append("⚠️ ELEVENLABS_CHILD_VOICE_ID가 없어 아빠 목소리를 높여 아이 역할에 썼어요")
    msg_parts.append(f"<b>사진·영상:</b> {html.escape(', '.join(PHOTO_LOG))}")
    if not PIXABAY_API_KEY:
        msg_parts.append("⚠️ PIXABAY_API_KEY가 전달되지 않았어요 (Secrets와 yml env 확인)")
    msg_parts.append("")

    if issues:
        msg_parts.append(f"<b>자동 검사 확인 필요 ({len(issues)}건):</b>")
        for it in issues[:8]:
            msg_parts.append(f"- {html.escape(str(it)[:120])}")
    else:
        msg_parts.append("<b>자동 검사:</b> 통과 (문제 없음)")

    poll = pkg["community_poll"]
    msg_parts.extend([
        "",
        "<b>[고정 댓글 / 저녁 식탁용 복붙]</b>",
        f"• 딱 한 문장: {html.escape(pkg['kid_one_liner'])}",
        f"• 오늘 저녁 질문: {html.escape(pkg['dinner_question'])}",
        "",
        "<b>[복붙용 커뮤니티 투표 (유튜브 앱 30초 발행)]</b>",
        f"Q. {html.escape(poll['question'])}",
        *[f"{i}. {html.escape(opt)}" for i, opt in enumerate(poll["options"], start=1)],
    ])

    send_telegram_message("\n".join(msg_parts))
    for idx_c, cand in enumerate(thumb_candidates):
        tag = "현재 유튜브 적용됨" if idx_c == 0 else "교체·A/B 테스트용"
        send_telegram_photo(cand["path"], caption=f"{cand['caption']} ({tag})")
    send_telegram_document(script_txt, caption=f"{TODAY_STR} {CHANNEL_NAME} 대본 (아빠 {AUDIO_SPEED}x / 아이 {CHILD_AUDIO_SPEED}x)")
    print("=== 전체 파이프라인 완료 ===")


if __name__ == "__main__":
    main()
