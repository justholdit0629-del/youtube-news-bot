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
ICONS_DIR = os.path.join(ASSETS_DIR, "icons")
os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(ASSETS_DIR, exist_ok=True)

CHANNEL_NAME = "핵심만팩트체크"

PRIMARY_TEXT_MODEL = "gemini-3.8-flash"
ELEVENLABS_MODEL = "eleven_flash_v2_5"

AUDIO_SPEED = 1.3
FPS = 24
BGM_VOLUME = 0.09

VALID_EMOTIONS = ("neutral", "happy", "angry", "sad", "surprised")
CATEGORIES = ["경제", "IT", "국제", "정치", "사회", "연예"]

# 크림 인포그래픽 컬러 팔레트 (본문 카드용)
CREAM_CENTER = (252, 249, 242)      # #FCF9F2
CREAM_EDGE = (239, 231, 216)        # #EFE7D8
INK_DARK = (18, 20, 26)             # 진한 먹색
INK_MUTED = (78, 82, 94)            # 보조 텍스트
ACCENT_ORANGE = (190, 108, 88)
ACCENT_ORANGE_DARK = (150, 82, 66)
ACCENT_GREEN = (72, 104, 108)
CARD_WHITE = (255, 255, 255)
CARD_BORDER = (214, 204, 186)

# 고대비 4종 썸네일 테마 (캐릭터 없이 초대형 2줄 + 아이콘 엠블럼)
THUMB_THEMES = {
    "crisis": {
        "center": (86, 18, 24),
        "edge": (14, 6, 8),
        "badge": (229, 25, 35),
        "line1": (255, 255, 255),
        "line2": (255, 224, 27),
        "border": (229, 25, 35),
    },
    "tech": {
        "center": (18, 48, 96),
        "edge": (8, 14, 28),
        "badge": (14, 165, 233),
        "line1": (255, 255, 255),
        "line2": (255, 232, 20),
        "border": (14, 165, 233),
    },
    "money": {
        "center": (66, 52, 28),
        "edge": (16, 14, 12),
        "badge": (234, 88, 12),
        "line1": (255, 224, 27),
        "line2": (255, 255, 255),
        "border": (234, 88, 12),
    },
    "global": {
        "center": (62, 24, 78),
        "edge": (14, 10, 22),
        "badge": (244, 63, 94),
        "line1": (255, 255, 255),
        "line2": (255, 214, 10),
        "border": (244, 63, 94),
    },
}

# 내 프로필: AI는 여기 적힌 사실만 '내 이야기'로 말할 수 있음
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


# 고정 용어 사전: (비유, 진짜 뜻). 화면 자막과 대본이 같은 설명을 씀
GLOSSARY = {
    "환율": ("돈끼리 바꾸는 가격표", "1달러를 사는 데 드는 원화"),
    "기준금리": ("모든 이자의 출발선", "한국은행 같은 중앙은행이 정하는 금리"),
    "금리": ("돈을 빌리는 값", "빌린 돈에 붙는 이자의 비율"),
    "물가": ("장바구니의 몸무게", "물건값의 전반적인 수준"),
    "인플레이션": ("같은 돈이 홀쭉해지는 것", "물가가 계속 오르는 현상"),
    "주식": ("회사를 작게 자른 조각", "사면 그 회사의 작은 주인"),
    "채권": ("이자가 적힌 차용증", "나라나 회사가 돈을 빌리며 발행"),
    "관세": ("국경 통과료", "수입품에 붙는 세금"),
    "코스피": ("큰 회사들의 평균 성적표", "국내 대표 주식시장 지수"),
    "코스닥": ("성장 기업들의 성적표", "기술·중소기업이 많은 주식시장"),
    "나스닥": ("미국 기술주의 성적표", "기술기업이 많은 미국 주식시장"),
    "국채": ("나라가 쓴 차용증", "정부가 돈을 빌리려고 발행"),
    "반도체": ("전자제품의 두뇌", "정보를 계산하고 저장하는 부품"),
    "추경": ("나라의 추가 가계부", "정해진 예산에 더 보태는 예산"),
    "국제유가": ("기름의 도매 가격표", "원유를 사고파는 값"),
}
JOKE_BLOCK = re.compile(r"사망|숨[진졌]|전쟁|공습|참사|사고|화재|범죄|살해|피해|해고|실직|희생|재난|파산|빚")


def find_terms(sub_chunks: list[str], used: set, limit: int = 2) -> dict:
    """장면에서 처음 나오는 용어 위치 {자막번호: 용어}. used는 영상 전체에서 중복 방지"""
    found, count = {}, 0
    for i, chunk in enumerate(sub_chunks):
        for term in GLOSSARY:  # 긴 말(기준금리)이 먼저 오도록 사전 순서 유지
            if term in chunk and term not in used and count < limit and i not in found:
                used.add(term)
                if term == "기준금리":
                    used.add("금리")
                found[i] = term
                if i + 1 < len(sub_chunks):
                    found.setdefault(i + 1, term)
                count += 1
    return found


def _draw_term_banner(img: Image.Image, term: str, mode: str):
    w, _ = img.size
    y = 775 if mode == "long" else 1270
    font = load_korean_font(46 if mode == "long" else 48)
    draw = ImageDraw.Draw(img)
    text = f"{term} = {GLOSSARY[term][0]}"
    bb = draw.textbbox((0, 0), text, font=font)
    if not CURRENT_PHOTO:  # 밝은 카드 화면에서는 어두운 띠가 있어야 읽힘
        half = (bb[2] - bb[0]) // 2 + 30
        draw.rounded_rectangle((w // 2 - half, y - 16, w // 2 + half, y + bb[3] - bb[1] + 18), radius=24, fill=(38, 44, 50, 255))
    _shadow_text(img, [text], font, w // 2, y, fill=(255, 226, 170, 255))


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


# 후킹 제목 재료: 사람들이 궁금해하는 인물·기업 (자유롭게 바꾸세요)
HOOK_TARGETS = ["Michael Burry", "Warren Buffett", "Jensen Huang", "Elon Musk", "Nvidia", "Samsung Electronics", "SK Hynix"]


def fetch_hook_news(per_target: int = 3) -> list[dict]:
    """주목 인물·기업의 최근 행동과 이유가 담긴 헤드라인 수집"""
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
            news_data[cat].extend(fetch_hook_news())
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
}


def pick_local_illustration(item_text: str, category: str) -> str | None:
    """저장된 40장 중 키워드에 맞는 그림 선택 (없으면 분야 대표 그림)"""
    text = str(item_text or "")
    lowered = text.lower()
    hits = [(len(kw), -order, fname) for order, (fname, keywords) in enumerate(ICON_KEYWORDS)
            for kw in keywords if kw.lower() in lowered]
    for _, _, fname in sorted(hits, reverse=True):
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
# 6. 대본 + 인포그래픽 카드 덱 동시 생성 (터진 영상 3패턴 + 초반 10초 연동)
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

    # 날짜·시간대별로 3가지 터지는 제목 패턴 & 메인 포커스 자동 로테이션 (중복 원천 차단)
    now_kst = datetime.now(KST)
    rot_idx = (now_kst.timetuple().tm_yday + now_kst.hour // 12) % 6
    VIRAL_ROTATION = [
        (
            "따옴표 현장/대사형",
            "기사 속 핵심 발언·시장 반응을 큰따옴표로 뽑고 뒤에 구체적 대상+진짜 이유 연결 (틀: \"[실제 발언]\" [대상]이 지금 [행동]하는 이유. 발언이 없으면 따옴표 생략)",
            "영문 글로벌 경제·월가·빅테크 이슈 1순위",
            "crisis",
        ),
        (
            "몰락·반전·충격 서사형",
            "구체적 기업·산업·국가의 판도 변화나 위기를 짚기 (틀: [산업] 경쟁, [기업] 판도가 달라진 이유)",
            "IT·반도체·AI·기업 경쟁 이슈 1순위",
            "tech",
        ),
        (
            "대조·비교형",
            "두 구체적 대상이나 현장 간의 극명한 온도차·충돌 부각 (틀: [A]는 [상황], [B]만 [다른 상황]인 이유)",
            "국제·무역·환율·지정학 이슈 1순위",
            "global",
        ),
        (
            "따옴표 현장/대사형",
            "생활 현장·소비자·직장인의 체감 반응을 큰따옴표로 뽑아 궁금증 유발 (틀: [품목·현장]에서 [실제로 벌어진 일]. 발언은 기사에 있을 때만)",
            "생활 물가·부동산·세금·가계 이슈 1순위",
            "money",
        ),
        (
            "몰락·반전·충격 서사형",
            "조용히 진행 중인 대형 정책·제도 변화나 시장 경고 포착 (틀: [정책·제도] 변화, [시장]을 흔드는 변수)",
            "국내 정책·금융·부동산·사회 이슈 1순위",
            "crisis",
        ),
        (
            "대조·비교형",
            "다들 주목하는 곳과 실제 돈이 움직이는 곳을 대조 (틀: 다들 [A]를 볼 때 [B]에서 벌어진 일)",
            "글로벌 자금 흐름·원자재·산업 판도 이슈 1순위",
            "tech",
        ),
    ]
    picked_pattern, picked_guide, picked_focus, default_thumb_theme = VIRAL_ROTATION[rot_idx]

    glossary = "\n".join(f"- {k}: {a} ({b})" for k, (a, b) in GLOSSARY.items())
    prompt = f"""당신은 오늘({TODAY_STR}) 뉴스를 초등학생 고학년도 웃으면서 이해하게 풀어주는 유튜브 인포그래픽 뉴스쇼 '{CHANNEL_NAME}' 작가입니다.
아래 뉴스를 바탕으로 **약 11분 롱폼 대본(핵심 주제 이슈 3~4개 + 분야별 한눈 정리 1개)**과 각 장면의 인포그래픽 카드 구성, 쇼츠 대본을 JSON으로 작성하세요.

[오늘 수집된 뉴스]
{news_summary}

[시세 데이터]
{market}

[제목·썸네일 설계 규칙 — 최우선]
- **오늘 지정된 제목 패턴:** {picked_pattern}
  - 작성 가이드: {picked_guide}
- **오늘 1순위 메인 소재:** {picked_focus} (단순 코스피·주가 등락보다 오늘 기사 중 가장 임팩트 있는 구체적 사건을 메인 주제로 잡고, 본편 전체를 그 주제로 채우세요.)
- **절대 금지 클리셰:** "코스피는 올랐는데", "주가는 올랐는데", "내 통장만 얼어붙은", "내 계좌 왜 이래", "금리는 그대로인데 내 대출 이자가 오른 이유" 같은 뻔한 문장은 절대 쓰지 마세요.
- **필수 철칙:**
  1. 반드시 오늘 수집된 기사 헤드라인에 실제로 존재하는 **구체적 고유명사(기업명·국가명·기관명·산업명·현장)**를 제목에 포함하세요. 기사에 없는 과장(손절, 폭망 등)은 금지합니다.
  - `[주목 인물·기업]` 헤드라인은 좋은 제목 소재입니다. "이유"는 헤드라인에 직접 적혀 있을 때만 쓰고, 주식과 옵션(콜·풋)은 구분하며, 따라 사라거나 팔라고 하지 마세요.
  - **따옴표 규칙:** 제목·썸네일·대본의 큰따옴표는 헤드라인에 실제로 적힌 발언(영문은 뜻 그대로 번역)에만 쓰세요. 발언이 없으면 따옴표 없이 쓰세요. 발언이나 반응을 지어내지 마세요.
  - 아래 작성 가이드의 [대괄호]는 형식일 뿐입니다. 오늘 헤드라인에 실제로 있는 내용으로만 채우세요.
  2. 결론을 제목에 다 쓰지 말고, 이유·반전·정체 중 하나를 비워두어 클릭을 유도하세요. (롱폼 `title` 28자 이내, 쇼츠 `title` 25자 이내)
  3. **제목과 썸네일 문구는 서로 다른 보완 문구로 분리하세요.** 제목을 그대로 복사해 썸네일에 넣지 말고, 썸네일(`thumbnail_line1`, `thumbnail_line2`)은 시선을 꽂는 **가장 강렬한 한 방(기사에 있는 발언 또는 결과 2줄)**으로 뽑으세요.
  4. **롱폼과 쇼츠는 반드시 서로 완전히 다른 기사(이슈)**로 제작하세요.
  5. **첫 문장 = 제목의 약속:** 롱폼 1번 장면과 쇼츠의 첫 문장은 각 제목과 같은 대상·사건으로 시작하고, 20초 안에 답의 첫 조각을 주세요.
  6. `thumbnail_theme`은 오늘 메인 사건의 분위기에 맞춰 반드시 `"crisis"`, `"tech"`, `"money"`, `"global"` 중 1개를 고르세요. (기본 추천: `"{default_thumb_theme}"`)

[시청 유지 구조 — 위의 '바로 답하기' 지시보다 우선]
- 첫 문장: 제목에서 한 약속을 그대로 이어받아 시작 (인사·채널 소개 금지).
- 처음 20초(약 180자) 안에: ① 이해에 필요한 배경 한 줄 ② 시청자에게 걸린 것 ③ 아직 안 밝힌 궁금증 하나. 답은 첫 조각만 주고 핵심 이유는 그 장면 뒷부분에서 "아까 말한"으로 회수하세요.
- 장면마다 '반대로', '그런데'로 흐름이 꺾이는 대비를 한 번 넣으세요.
- 빠른 짧은 문장 구간과 차분한 설명 구간을 번갈아 쓰세요.
- 이슈 장면의 마지막 문장은 다음 이슈가 궁금해지는 질문 하나로 끝내세요.
- 같은 말 반복과 늘어지는 설명은 빼세요.

[편성 원칙 — 시청자는 경제를 처음 보는 사람]
- 본편(role="issue") 3~4개: **모두 제목·썸네일 주제와 실제로 관련 있는 이슈**만 고르세요. 순서는 ① 무슨 일 → ② 왜(근거에 있는 이유만) → ③ 우리 집에는.
  - 관련 이슈가 3개뿐이면 3개만. 억지로 잇거나, 근거에 없는 인과관계를 만들지 마세요. 관련만 있고 원인이 아니면 "같은 흐름의 소식"이라고만 하세요.
  - 1번 첫 문장은 제목의 대상·사건으로 시작하세요. 마지막 이슈는 "오늘 세 줄 정리"로 끝내세요.
  - 2번과 마지막 이슈 안에 O/X 퀴즈를 하나씩 넣고, 몇 문장 뒤에 정답을 근거와 함께 알려주세요.
- 마지막(role="brief") 1개: 본편에서 안 다룬 분야별 소식을 분야당 한두 문장. 카드는 "steps" 2개(각 3항목), 항목은 "분야: 핵심" 형식.
- 분량(공백 포함): issue 장면 각 **850~1,100자**, brief **600~900자**, 쇼츠 narration 280~350자.
- 카드: issue 장면은 4개("steps" 1개 이상).
- 지수·환율의 정확한 숫자와 소수점은 쓰지 말고 [시세 데이터]의 방향만 말하세요. 큰 금액은 "약 230조 원"처럼 읽기 쉽게.
- 영문 헤드라인은 쉬운 한국어로 풀어서 말하세요.
- 종목 추천·목표가·매수/매도 시점 단정·수익 보장 표현은 금지합니다.

[쇼츠 원칙 — 롱폼과 다른 경제/산업 이슈]
- category는 "경제"입니다.
- 롱폼 메인 기사와 **겹치지 않는** 오늘의 또 다른 강력한 경제·글로벌·산업 기사를 선택하세요.
- `title`(25자 이내)과 `hook_text`(16자 이내)에 구체적 대상(기업·국가·현장)을 넣고, `narration` 첫 1~2문장(5~10초) 안에 핵심 답을 바로 말하세요. 지수 숫자·소수점 금지, '댓글 링크' 언급 금지.

[배경 사진 검색어 — 장면마다, 쇼츠에도]
- "photo_subject": 뉴스 속 실제 장소·건물·제품의 영문 이름 (예: 형식만 참고 "[company] headquarters"). 마땅한 게 없으면 빈 문자열. 사람 이름은 절대 쓰지 마세요.
- "photo_query": 배경 영상·사진용 영문 검색어 1~3단어 (풍경·사물 위주: aerial city, stock chart, semiconductor, cargo ship, dollar bills 처럼. 사람 얼굴·브랜드 로고 피하기)

[작성 원칙]
1. 말투(매우 중요): 친한 선배가 말하듯 **공손한 반말**로 쓰세요. ('~했대', '~인 거지', '같이 보자')
  - '자, 여러분'으로 시작하지 말고, 각 장면 첫 문장은 바로 질문이나 핵심 사실로 시작하세요.
  - 장면마다 여는 방식(질문, 비유, 반전)을 다르게 하세요.
  - 무대 지시문, 괄호 지문, 마크다운 기호(*, #) 없이 낭독 대사만 작성하세요.
[내 프로필]
{MY_PROFILE}
[이야기(my_line) 규칙 — 공감이 가장 중요]
  - 장면마다, 그리고 쇼츠에도 "my_line"을 3~4문장(120~180자, 쇼츠는 90자 이내)의 짧은 장면 이야기로 쓰세요. 공손한 반말.
  - 반드시 "예를 들어"로 시작해 가상의 상황임을 밝히세요. 실제로 겪은 일처럼 말하지 마세요.
  - 순서: ① 흔히 있을 법한 순간(언제·어디서·누가 무엇을 하다가) ② 이 뉴스가 그 순간에 닿는 지점 ③ 그때 드는 솔직한 마음 ④ 오늘 해볼 만한 작은 행동이나 질문 하나.
  - 눈에 그려지게 쓰세요(마트 계산대, 퇴근길 버스, 아이 학원비 문자, 밤에 켠 가계부 앱 등). 장면마다 다른 장소와 인물을 쓰세요.
  - 아래 [내 프로필]은 상황 설정에 참고만 하세요. 숫자·금액·시각은 넣지 말고, 공포를 부추기거나 투자·상품을 권하지 마세요. 정치는 어느 편도 들지 마세요.
  - narration에는 my_line 내용을 넣지 마세요.
2. 눈높이: 경제에 관심 없던 주부·부모·직장인이 설거지하며 들어도 이해되게.
  - 어려운 말은 처음 나올 때 한 번만 "비유 → 진짜 뜻 → 우리 집 예시" 순서로 푸세요. 장면당 새 용어 2개까지.
  - 아래 [용어 사전]에 있는 말은 그 비유를 그대로 쓰세요. 사전에 없는 말은 되도록 쉬운 말로 바꾸세요.
  - 생활 영향은 "오를 수 있어"처럼 가능성으로 말하고 단정하지 마세요.
  - 특정 성별·직업을 '모르는 사람'처럼 부르거나 가르치려 들지 마세요.
[용어 사전]
{glossary}
3. 웃음(punchline): 감정이 아니라 논리의 반전(거창한 말 → 소박한 현실 한 줄)으로만.
  - 그 장면 근거에 맞는 짧은 문장(45자 이내), 마침표로 끝. 영상 전체에서 최대 2개, 나머지 장면은 빈 문자열.
  - 감탄사(아이고, 허허, 대박), 느낌표, 물음표, 말줄임표 금지. 새 사실·숫자 추가 금지. 뒤에 설명 붙이지 않기.
  - 전쟁·사고·사망·범죄·해고·빚 같은 소재의 장면에는 넣지 마세요. 사람·집단을 놀리지 마세요.
  - narration에는 punchline 내용을 넣지 마세요.
4. 인포그래픽 카드(cards) 문구 규칙:
  - 화면에 크게 들어가므로 **짧고 강렬한 명사형·구어체 요약(18자 안팎)**으로 쓰세요.
  - 사용할 수 있는 카드 type 5가지:
    - "twist": {{"type": "twist", "top_text": "질문 또는 통념 (18자 이내)", "bottom_text": "오렌지색 핵심 반전/결론 (18자 이내)"}}
    - "steps": {{"type": "steps", "title": "카드 묶음 제목 (16자 이내)", "items": ["1번 핵심 (18자 이내)", "2번 핵심 (18자 이내)", "3번 핵심 (18자 이내)"]}}
    - "compare": {{"type": "compare", "title": "비교 제목 (18자 이내)", "left_label": "왼쪽 라벨 (8자 이내)", "left_text": "왼쪽 내용 (20자 이내)", "right_label": "오른쪽 라벨 (8자 이내)", "right_text": "오른쪽 내용 (20자 이내)", "symbol": "VS 또는 ≠"}}
    - "stat": {{"type": "stat", "eyebrow": "위쪽 보조 설명 (18자 이내)", "big_text": "초대형 핵심 키워드 (8자 이내)", "caption": "아래쪽 한 줄 해설 (24자 이내)"}}
    - "check": {{"type": "check", "title": "핵심 체크 제목 (18자 이내)", "items": ["체크 1 (22자 이내)", "체크 2 (22자 이내)", "체크 3 (22자 이내)"]}}
5. 썸네일 문구(제목과 겹치지 않는 강렬한 2줄 카피):
  - thumbnail_theme: "crisis" | "tech" | "money" | "global" 중 택1
  - thumbnail_top: 좌상단 짧은 뱃지 문구 (8자 이내, 예: 월가 긴급 경고)
  - thumbnail_line1: 초대형 1번째 줄 (공백 포함 6~10자, 기사에 있는 발언 또는 사실)
  - thumbnail_line2: 초대형 2번째 줄 (공백 포함 6~10자, 결정타/반전)
6. emotion 값은 반드시 다음 5개 중 하나만 사용하세요: neutral, happy, angry, sad, surprised

[반드시 아래 JSON 스키마로만 응답]
{{
  "title": "구체적 고유명사가 들어간 28자 이내 후킹 롱폼 제목",
  "description": "유튜브 설명글 (요약 + 해시태그 포함)",
  "tags": ["뉴스", "오늘의뉴스", "핵심만팩트체크", "경제뉴스", "미국증시"],
  "thumbnail_theme": "{default_thumb_theme}",
  "thumbnail_top": "긴급 이슈",
  "thumbnail_line1": "강렬한 첫째 줄 6~10자",
  "thumbnail_line2": "결정타 둘째 줄 6~10자",
  "long_scenes": [
    {{
      "role": "issue",
      "category": "경제",
      "punchline": "",
      "subtitle": "오프닝 화면에 뜰 굵은 장면 제목 (22자 이내)",
      "emotion": "neutral",
      "narration": "첫 문장은 제목의 약속으로 시작하고 20초 안에 답의 첫 조각을 주는 쉬운 해설 (공손한 반말)",
      "my_line": "예를 들어, ... 로 시작하는 3~4문장 장면 이야기",
      "photo_subject": "",
      "photo_query": "Korea apartment buildings",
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
    "category": "경제",
    "title": "롱폼과 다른 이슈로 뽑은 25자 이내 후킹 쇼츠 제목",
    "description": "쇼츠 설명글 (풀버전 안내 포함)",
    "hook_text": "쇼츠 썸네일/오프닝용 강렬한 2줄 문구 (16자 이내)",
    "emotion": "surprised",
    "narration": "첫 문장이 쇼츠 제목과 이어지고 바로 답을 주는 해설 (공손한 반말)",
    "my_line": "예를 들어, ... 로 시작하는 3~4문장 장면 이야기",
    "photo_subject": "",
    "photo_query": "semiconductor factory",
    "cards": [
      {{"type": "twist", "top_text": "...", "bottom_text": "..."}},
      {{"type": "compare", "title": "...", "left_label": "...", "left_text": "...", "right_label": "...", "right_text": "...", "symbol": "VS"}},
      {{"type": "check", "title": "...", "items": ["...", "...", "..."]}}
    ]
  }}
}}

long_scenes는 role이 "issue"인 장면 3~4개 뒤에 role이 "brief"인 장면 1개입니다. category는 그 이슈의 분야, brief의 category는 "한눈에"입니다. brief의 my_line과 punchline은 빈 문자열입니다."""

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
    for idx, sc in enumerate(long_scenes[:5]):
        cat = str(sc.get("category") or (CATEGORIES[idx] if idx < len(CATEGORIES) else "이슈")).strip()
        emotion = str(sc.get("emotion") or "neutral").strip().lower()
        if emotion not in VALID_EMOTIONS:
            emotion = "neutral"
        narration = re.sub(r"[*_#`]+", "", str(sc.get("narration") or "")).strip()
        if not narration:
            continue
        subtitle = str(sc.get("subtitle") or f"{cat} 주요 소식 핵심 정리").strip()
        cards = _normalize_cards(sc.get("cards"), cat, subtitle, narration)
        my_line = re.sub(r"[*_#`]+", "", str(sc.get("my_line") or "")).strip()[:240]

        role = "brief" if str(sc.get("role") or "").strip() == "brief" else "issue"
        punch = re.sub(r"[*_#`!?…]+|\.{2,}", "", str(sc.get("punchline") or "")).strip().rstrip(".")[:60]
        jokes = sum(1 for x in normalized_scenes if x["punchline"])
        if role == "brief" or jokes >= 2 or JOKE_BLOCK.search(narration):
            punch = ""
        normalized_scenes.append(
            {
                "role": role,
                "punchline": punch + "." if punch else "",
                "my_line": "" if role == "brief" else my_line,
                "photo_subject": str(sc.get("photo_subject") or "").strip()[:60],
                "photo_query": str(sc.get("photo_query") or "").strip()[:60],
                "category": cat,
                "subtitle": subtitle,
                "emotion": emotion,
                "narration": narration,
                "cards": cards,
            }
        )

    if not normalized_scenes:
        raise RuntimeError("유효한 long_scenes 낭독 대사가 없습니다.")

    normalized_scenes.sort(key=lambda x: x["role"] == "brief")

    shorts = pkg.get("shorts") or {}
    sh_emotion = str(shorts.get("emotion") or "surprised").strip().lower()
    if sh_emotion not in VALID_EMOTIONS:
        sh_emotion = "surprised"
    sh_narration = re.sub(r"[*_#`]+", "", str(shorts.get("narration") or "")).strip()
    if not sh_narration:
        sh_narration = normalized_scenes[0]["narration"][:320]
    sh_hook = str(shorts.get("hook_text") or "오늘 뉴스에서 놓친 한 가지").strip()
    sh_cat = "경제"
    sh_cards = _normalize_cards(shorts.get("cards"), sh_cat, sh_hook, sh_narration)[:3]

    thumb_theme = str(pkg.get("thumbnail_theme") or default_thumb_theme).strip().lower()
    if thumb_theme not in THUMB_THEMES:
        thumb_theme = default_thumb_theme

    t_line1 = str(pkg.get("thumbnail_line1") or "").strip()
    t_line2 = str(pkg.get("thumbnail_line2") or "").strip()
    if not t_line1 or not t_line2:
        fallback_sub = normalized_scenes[0]["subtitle"].split()
        mid = max(1, len(fallback_sub) // 2)
        t_line1 = t_line1 or " ".join(fallback_sub[:mid]) or "오늘 터진 대형 변수"
        t_line2 = t_line2 or " ".join(fallback_sub[mid:]) or "진짜 이유 총정리"

    return {
        "title": str(pkg.get("title") or f"{TODAY_STR} 오늘의 핵심 뉴스").strip(),
        "description": str(pkg.get("description") or f"{TODAY_STR} 핵심 주제와 분야별 뉴스 정리").strip(),
        "tags": pkg.get("tags") or ["오늘의뉴스", "경제뉴스", "미국증시", CHANNEL_NAME],
        "thumbnail_theme": thumb_theme,
        "thumbnail_top": str(pkg.get("thumbnail_top") or "오늘 핵심 이슈").strip()[:14],
        "thumbnail_line1": t_line1[:14],
        "thumbnail_line2": t_line2[:14],
        "long_scenes": normalized_scenes,
        "shorts": {
            "category": sh_cat,
            "title": str(shorts.get("title") or f"{TODAY_STR} 핵심 뉴스 한눈에").strip(),
            "description": str(shorts.get("description") or "전체 내용은 풀버전에서 확인하세요.").strip(),
            "hook_text": sh_hook,
            "photo_subject": str(shorts.get("photo_subject") or "").strip()[:60],
            "photo_query": str(shorts.get("photo_query") or "").strip()[:60],
            "emotion": sh_emotion,
            "narration": sh_narration,
            "my_line": re.sub(r"[*_#`]+", "", str(shorts.get("my_line") or "")).strip()[:240],
            "cards": sh_cards,
        },
    }


# ============================================================
# 6-2. 자동 검사 (숫자 대조 · 영문 단위 환산 · 10분 분량 · AI 교차 검사)
# ============================================================
LENGTH_RANGE = {"issue": (800, 1200), "brief": (500, 950)}
NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _script_texts(pkg: dict) -> list[tuple[str, str]]:
    def flat(v):
        if isinstance(v, str):
            return [v]
        if isinstance(v, dict):
            return [t for k, x in v.items() if k not in ("type", "symbol", "emotion", "category", "photo_subject", "photo_query", "role") for t in flat(x)]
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
        lo, hi = LENGTH_RANGE[sc["role"]]
        if not lo <= len(sc["narration"]) <= hi:
            issues.append(f"[{sc['category']}] 분량 {len(sc['narration'])}자 (기준 {lo}~{hi}자)")
    roles = [sc["role"] for sc in pkg["long_scenes"]]
    if roles.count("issue") < 3:
        issues.append(f"본편 이슈가 {roles.count('issue')}개뿐 (관련 기사가 적은 날인지 확인)")
    if "brief" not in roles:
        issues.append("분야별 한눈 정리 장면이 없음")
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
헤드라인에 없는 큰따옴표 발언, 기사에 없는 '큰손 매도·급변·손절' 과장, my_line이 '예를 들어'로 시작하지 않거나 가상 이야기를 실제 겪은 일처럼 말한 것. 비유, 감상, 일반 용어 설명, 질문, O/X 퀴즈, 새 사실이 없는 가벼운 반전 한 줄, '예를 들어'로 시작하는 가상 생활 장면은 문제가 아닙니다.
서로 다른 기사를 근거 없이 원인과 결과로 이은 것은 문제입니다.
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
    """분량이 모자란 장면만 근거 안에서 다시 늘려 씀 (장면당 1회)"""
    for sc in pkg["long_scenes"]:
        lo, hi = LENGTH_RANGE[sc["role"]]
        if len(sc["narration"]) >= lo:
            continue
        prompt = f"""아래 뉴스 해설 대본을 {lo}~{hi}자(공백 포함)로 늘려 다시 쓰세요. 공손한 반말을 유지하고, 첫 문장과 마지막 문장의 역할은 그대로 두세요.
[근거]에 없는 사건·숫자·발언·원인은 추가하지 말고, 쉬운 용어 풀이·생활 비유·"지켜볼 점"으로 늘리세요. 같은 말 반복 금지.
JSON으로만 답하세요: {{"narration": "..."}}

[근거]
{sources}

[대본]
{sc['narration']}"""
        try:
            config = types.GenerateContentConfig(response_mime_type="application/json", temperature=0.5)
            res = generate_content_with_fallback(model=PRIMARY_TEXT_MODEL, contents=prompt, config=config)
            new = re.sub(r"[*_#`]+", "", str(extract_json(res.text).get("narration") or "")).strip()
            if len(new) > len(sc["narration"]):
                sc["narration"] = new
        except Exception as e:
            print(f"[경고] {sc['category']} 분량 보강 실패: {str(e)[:100]}")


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
        expand_short_scenes(pkg, sources)
        issues = check_rules(pkg, market) + check_numbers(pkg, sources) + check_with_ai(pkg, sources)
        print(f"[자동 검사 {attempt + 1}차] 문제 {len(issues)}건")
        if best is None or len(issues) < len(best[1]):
            best = (pkg, issues)
        if not issues:
            break
        feedback = "\n".join(issues[:30])
    return best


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
            "stability": 0.55,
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


def append_silence(wav_path: str, seconds: float):
    with wave.open(wav_path, "rb") as r:
        params, data = r.getparams(), r.readframes(r.getnframes())
    pad = b"\x00" * (int(params.framerate * seconds) * params.nchannels * params.sampwidth)
    with wave.open(wav_path, "wb") as w:
        w.setparams(params)
        w.writeframes(data + pad)


def synthesize_scene_audio(sc: dict, prefix: str) -> str:
    """해설 -> (쉼) -> 반전 한 줄 -> (쉼) -> 이야기. 반전은 따로 읽혀 앞말의 억양이 안 섞임"""
    parts = [t for t in (sc["narration"], sc.get("punchline", ""), sc["my_line"]) if t]
    wavs = []
    for n, text in enumerate(parts):
        mp3, wav = f"{prefix}_part{n}.mp3", f"{prefix}_part{n}.wav"
        synthesize_tts(text, mp3)
        speed_up_audio(mp3, wav, speed=AUDIO_SPEED)
        if n < len(parts) - 1:
            append_silence(wav, 0.4)
        wavs.append(wav)
    out = f"{prefix}_voice.wav"
    with wave.open(out, "wb") as w:
        for n, path in enumerate(wavs):
            with wave.open(path, "rb") as r:
                if n == 0:
                    w.setparams(r.getparams())
                w.writeframes(r.readframes(r.getnframes()))
    return out


# ============================================================
# 8. 크림 인포그래픽 카드 렌더링 엔진 (초굵은 폰트 + 로컬 40장 그림)
# ============================================================
# ============================================================
# 8-0. 실사 배경: 내 사진 -> 위키미디어 커먼즈 -> Pixabay -> (없으면) 일러스트
# ============================================================
PIXABAY_API_KEY = os.environ.get("PIXABAY_API_KEY", "").strip()
PHOTOS_DIR = os.path.join(ASSETS_DIR, "photos")
PHOTO_UA = {"User-Agent": "FactCheckNewsBot/1.0 (personal YouTube news bot)"}
CURRENT_PHOTO = None          # {"path", "label", "credit"}
USED_PHOTOS = set()
PHOTO_LOG = []                # 텔레그램 보고용
# 검색어로 못 찾았을 때 쓰는 분야별 기본 검색어 (키 없이 커먼즈에서 검색)
DEFAULT_PHOTO_QUERY = {
    "경제": "Seoul skyline", "IT": "semiconductor wafer", "국제": "container port",
    "정치": "National Assembly Korea", "사회": "Seoul street", "연예": "concert stage",
}


def _save_photo(url: str, out_path: str) -> bool:
    resp = requests.get(url, headers=PHOTO_UA, timeout=30)
    resp.raise_for_status()
    Image.open(io.BytesIO(resp.content)).convert("RGB").save(out_path, "JPEG", quality=92)
    return True


def _local_photo(words: str):
    """assets/photos/ 파일 이름이 검색어에 들어 있으면 우선 사용 (예: 삼성.jpg, apartment.jpg)"""
    if not os.path.isdir(PHOTOS_DIR):
        return None
    low = words.lower()
    for f in sorted(os.listdir(PHOTOS_DIR)):
        stem, ext = os.path.splitext(f)
        path = os.path.join(PHOTOS_DIR, f)
        key = re.sub(r"[_ -]?\d+$", "", stem).lower()
        if ext.lower() in (".jpg", ".jpeg", ".png") and len(key) >= 2 and key in low and path not in USED_PHOTOS:
            Image.open(path).verify()
            USED_PHOTOS.add(path)
            return {"path": path, "label": "자료 사진", "credit": ""}
    return None


def _commons_photo(subject: str, out_path: str):
    """위키미디어 커먼즈: CC0·퍼블릭도메인·CC BY 만 사용 (비상업·변경금지·SA 제외)"""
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
    """Pixabay 규정에 따라 검색 결과를 24시간 저장해 재사용"""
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


PEOPLE_TAGS = {"3d", "animation", "cartoon", "character", "avatar", "woman", "man", "girl", "boy", "face", "portrait", "model", "child", "people"}
MAX_CLIPS = 5          # 장면당 배경 영상 수
CLIP_SECONDS = 8.0     # 이 간격으로 화면 전환


def find_videos(query: str, out_prefix: str, category: str = "경제"):
    """Pixabay 자료 영상(최대 3개). 실패하면 None -> 사진 -> 일러스트 순으로 대체"""
    if not (PIXABAY_API_KEY and query):
        return None
    paths, credits = [], []
    try:
        hits = _pixabay_search(query, "any", video=True)
        # 안 쓴 영상 우선, 모자라면 앞 장면에서 쓴 영상 재사용
        hits = sorted(hits, key=lambda h: h.get("id") in USED_PHOTOS)
        for hit in hits:
            if len(paths) >= MAX_CLIPS:
                break
            tags = {t.strip().lower() for t in str(hit.get("tags", "")).split(",")}
            if tags & PEOPLE_TAGS or (paths and hit.get("id") in USED_PHOTOS):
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
                # 썸네일·검증용 정지 화면 (깨진 영상은 여기서 걸러짐)
                still = f"{out_prefix}_still{len(paths)}.jpg"
                subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", path, "-frames:v", "1", still], check=True)
                Image.open(still).verify()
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
    """원본 소리 제거, 약 5초마다 클립을 바꿔 이어 붙인 배경 영상"""
    w, h = size
    parts, t, i = [], 0.0, 0
    while t < duration + 0.5:
        length = min(CLIP_SECONDS, max(duration + 0.5 - t, 1.0))
        part = f"{out_mp4}.part{i}.mp4"
        subprocess.run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-stream_loop", "-1", "-i", videos[i % len(videos)], "-t", f"{length:.3f}", "-an",
            "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps={FPS},setsar=1,format=yuv420p",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", part,
        ], check=True, capture_output=True)
        parts.append(part)
        t += length
        i += 1
    concat_mp4_files(parts, out_mp4, f"{out_mp4}.txt")
    for part in parts:
        os.remove(part)
    return out_mp4


def find_photo(subject: str, query: str, out_path: str, portrait: bool = False, category: str = "경제"):
    """실패하면 None -> 기존 카드+일러스트 화면 그대로 사용"""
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
    print(f"[사진] 없음, 일러스트 화면 사용: {subject or query}")
    PHOTO_LOG.append(f"{category}: 없음")
    return None


def photo_background(path: str, width: int, height: int, dim: int = 80) -> Image.Image:
    if CURRENT_PHOTO and CURRENT_PHOTO.get("videos") and path == CURRENT_PHOTO["path"]:
        return Image.new("RGBA", (width, height), (8, 10, 16, 115 if dim >= 60 else 50))
    img = ImageOps.fit(Image.open(path).convert("RGB"), (width, height), RESAMPLE).convert("RGBA")
    return Image.alpha_composite(img, Image.new("RGBA", img.size, (8, 10, 16, dim)))


def _glass_panel(img: Image.Image, box, alpha: int = 228):
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(box, radius=36, fill=(252, 249, 242, alpha))
    img.alpha_composite(layer)


def _draw_photo_label(img: Image.Image, mode: str):
    """자료 사진 표시 (출처 포함)"""
    if not CURRENT_PHOTO:
        return
    draw = ImageDraw.Draw(img)
    font = load_korean_font(24)
    text = CURRENT_PHOTO["label"][:60]
    tw = draw.textbbox((0, 0), text, font=font)[2]
    w = img.size[0]
    x, y = (w - tw - 76, 122) if mode == "long" else ((w - tw) // 2, 120)
    draw.rounded_rectangle([(x - 16, y - 8), (x + tw + 16, y + 34)], radius=18, fill=(10, 12, 18, 200))
    draw.text((x, y), text, font=font, fill=(255, 255, 255, 255))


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
    if CURRENT_PHOTO:
        return photo_background(CURRENT_PHOTO["path"], width, height)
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
            try:
                art = Image.open(path).convert("RGBA")
                art.thumbnail((pic[2] - pic[0], pic[3] - pic[1]), RESAMPLE)
                img.alpha_composite(art, ((pic[0] + pic[2] - art.width) // 2, (pic[1] + pic[3] - art.height) // 2))
                draw = ImageDraw.Draw(img)
            except Exception as e:
                print(f"[경고] 그림 합성 건너뜀: {e}")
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
    _draw_centered_text(draw, (box[0], box[1] + 30, box[2], box[1] + 110), "이런 하루", load_korean_font(46), ACCENT_ORANGE + (255,))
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
        if CURRENT_PHOTO:
            draw.rounded_rectangle([(wx - 18, 44), (w - 42, 104)], radius=30, fill=(252, 249, 242, 225))
        draw.text((wx, 56), CHANNEL_NAME, font=wm_f, fill=(INK_MUTED[0], INK_MUTED[1], INK_MUTED[2], 240))
    else:
        pill_f = load_korean_font(38)
        badge_txt = f"{CHANNEL_NAME} · {category}"
        bb = draw.textbbox((0, 0), badge_txt, font=pill_f)
        pw = min(w - 88, (bb[2] - bb[0]) + 60)
        x0 = (w - pw) // 2
        draw.rounded_rectangle([(x0, 170), (x0 + pw, 242)], radius=36, fill=(ACCENT_GREEN[0], ACCENT_GREEN[1], ACCENT_GREEN[2], 255))
        _draw_centered_text(draw, (x0, 170, x0 + pw, 242), badge_txt, pill_f, (255, 255, 255, 255), stroke_width=0)


def _shadow_text(img: Image.Image, lines: list[str], font, cx: int, top: int, fill=(255, 255, 255, 255), gap: int = 14):
    """외곽선·상자 없이 부드러운 그림자만 둔 큰 글씨"""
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


def _draw_pill_subtitle(img: Image.Image, text: str, mode: str):
    _draw_photo_label(img, mode)
    clean = " ".join(str(text or "").split())
    if not clean:
        return
    w, h = img.size
    font = load_korean_font(58 if mode == "long" else 66)
    draw = ImageDraw.Draw(img)
    lines = wrap_text(draw, clean, font, 1400 if mode == "long" else w - 200)[:3]
    heights = [draw.textbbox((0, 0), ln, font=font) for ln in lines]
    total = sum(b[3] - b[1] for b in heights) + 14 * (len(lines) - 1)
    bottom = h - 52 if mode == "long" else 1500
    # 밝은 화면에서는 진한 글씨, 어두운 화면에서는 흰 글씨+그림자
    under = img.crop((w // 4, bottom - total, w * 3 // 4, bottom)).convert("L").resize((1, 1)).getpixel((0, 0))
    alpha = img.getpixel((w // 2, bottom - total))[3]
    if under > 165 and alpha > 200:
        y = bottom - total
        for ln, bb in zip(lines, heights):
            draw.text(((w - (bb[2] - bb[0])) // 2 - bb[0], y - bb[1]), ln, font=font, fill=INK_DARK + (255,))
            y += bb[3] - bb[1] + 14
    else:
        _shadow_text(img, lines, font, w // 2, bottom - total)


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

    if ctype == "opening" and CURRENT_PHOTO:
        cut = _render_photo_cut("long", scene_idx, category, {"title": spec["title"]}, None)
        return cut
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
        if CURRENT_PHOTO:
            _glass_panel(canvas, (796, 250, 1860, 850))
        canvas.alpha_composite(img)
    else:
        right = THEMES.get(category, {}).get("side") == "right"
        content = img.crop((100, 110, 1820, 880)).resize((1540, 689), RESAMPLE)
        if CURRENT_PHOTO:
            px = 40 if right else 340
            _glass_panel(canvas, (px, 170, px + 1540, 862))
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

    if ctype == "opening" and CURRENT_PHOTO:
        return _render_photo_cut("shorts", 1, category, {"title": spec["title"]}, None)
    if ctype == "opening":
        if CURRENT_PHOTO:
            _glass_panel(img, (40, 260, w - 40, 575))
            draw = ImageDraw.Draw(img)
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


def _render_photo_cut(mode: str, scene_idx: int, category: str, spec: dict, char) -> Image.Image:
    """영상(사진) 위에 상자 없이 큰 핵심 문구"""
    w, h = (1920, 1080) if mode == "long" else (1080, 1920)
    img = photo_background(CURRENT_PHOTO["path"], w, h, dim=25)
    headline = spec.get("title") or spec.get("top_text") or spec.get("eyebrow") or category
    font = load_korean_font(104 if mode == "long" else 96)
    lines = wrap_text(ImageDraw.Draw(img), headline, font, w - (360 if mode == "long" else 140))[:2]
    _shadow_text(img, lines, font, w // 2, 390 if mode == "long" else 720, gap=30)
    _draw_top_chrome(img, scene_idx, category, mode=mode)
    return img


def _render_plain_cut(mode: str, scene_idx: int, category: str, label: str = "") -> Image.Image:
    """영상(사진)만 보여주는 컷. 이야기 구간에는 작은 안내 문구"""
    w, h = (1920, 1080) if mode == "long" else (1080, 1920)
    img = photo_background(CURRENT_PHOTO["path"], w, h, dim=60 if label else 25)
    if label:
        _shadow_text(img, [label], load_korean_font(40), w // 2, 190 if mode == "long" else 330, fill=(232, 226, 214, 255))
    _draw_top_chrome(img, scene_idx, category, mode=mode)
    return img


def _render_word_cut(mode: str, scene_idx: int, category: str, spec: dict) -> Image.Image:
    """영상과 대비되는 깨끗한 밝은 화면 + 큰 글씨 (반전 카드)"""
    w, h = (1920, 1080) if mode == "long" else (1080, 1920)
    img = Image.new("RGBA", (w, h), (247, 245, 240, 255))
    draw = ImageDraw.Draw(img)
    y0 = 200 if mode == "long" else 420
    _draw_wrapped_centered(draw, (90, y0, w - 90, y0 + 220), spec["top_text"], load_korean_font(70), INK_MUTED + (255,), line_gap=20, max_lines=2)
    _draw_wrapped_centered(draw, (90, y0 + 260, w - 90, y0 + 620), spec["bottom_text"], load_korean_font(128 if mode == "long" else 100), ACCENT_ORANGE + (255,), line_gap=34, max_lines=2)
    _draw_top_chrome(img, scene_idx, category, mode=mode)
    return img


def _render_clean_card(mode: str, scene_idx: int, category: str, spec: dict) -> Image.Image:
    """영상 위에 상자·아이콘 없이 글만. 항목이 늘어나도 기존 글자 위치는 그대로"""
    w, h = (1920, 1080) if mode == "long" else (1080, 1920)
    img = photo_background(CURRENT_PHOTO["path"], w, h, dim=60)
    kind = spec["type"]
    title = spec.get("title") or spec.get("top_text") or spec.get("eyebrow") or category
    if kind == "twist":
        rows = [spec.get("bottom_text", "")]
    elif kind == "compare":
        rows = [f"{spec['left_label']}  {spec['left_text']}", f"{spec['right_label']}  {spec['right_text']}"]
    elif kind == "stat":
        rows = [spec.get("big_text", ""), spec.get("caption", "")]
    else:
        rows = list(spec.get("items") or [])
    visible = spec.get("reveal", len(rows)) if kind == "steps" else len(rows)
    if kind == "steps":
        rows = [f"{i}. {t}" for i, t in enumerate(rows, start=1)]

    max_w = w - (300 if mode == "long" else 140)
    draw = ImageDraw.Draw(img)

    def fit(text: str, size: int):
        font = load_korean_font(size)
        while size > 40 and draw.textbbox((0, 0), text, font=font)[2] > max_w:
            size -= 4
            font = load_korean_font(size)
        return font, wrap_text(draw, text, font, max_w)[:2]

    y = 210 if mode == "long" else 430
    font, lines = fit(title, 56 if mode == "long" else 58)
    _shadow_text(img, lines, font, w // 2, y, fill=(236, 212, 192, 255))
    y += 150 if mode == "long" else 190
    big = kind in ("twist", "stat")
    for i, text in enumerate(rows):
        size = (96 if mode == "long" else 88) if big and i == 0 else (64 if mode == "long" else 62)
        font, lines = fit(text, size)
        if i < visible and lines:
            _shadow_text(img, lines, font, w // 2, y)
        y += max(len(lines), 1) * (font.size + 16) + (44 if mode == "long" else 60)
    _draw_top_chrome(img, scene_idx, category, mode=mode)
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
    terms: dict | None = None,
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
        global CURRENT_PHOTO
        if CURRENT_PHOTO:
            if slide == "my":
                return _render_plain_cut(mode, scene_idx, category, "예를 들어, 이런 하루")
            if slide == 0:
                return _render_photo_cut(mode, scene_idx, category, {"title": deck[0]["title"]}, None)
            return _render_clean_card(mode, scene_idx, category, deck[slide])
        if slide == "my":
            return _draw_my_card(mode, scene_idx, category, my_line, char_map[is_open][0])
        spec = deck[slide]
        char = char_map[is_open] if slide == 0 else mini_map[is_open]
        if mode == "long":
            return _render_card_long(spec, scene_idx, category, char)
        if slide == 0:
            return _render_card_shorts(spec, category, char)
        photo, CURRENT_PHOTO = CURRENT_PHOTO, None
        try:
            card = _render_card_shorts(spec, category, None)
        finally:
            CURRENT_PHOTO = photo
        frame = themed_canvas(1080, 1920, category)
        panel = card.crop((0, 250, 1080, 1160)).resize((918, 774), RESAMPLE)
        if CURRENT_PHOTO:
            mask = Image.new("L", panel.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, 917, 773), radius=36, fill=240)
            panel.putalpha(mask)
        frame.alpha_composite(panel, (81, 260))
        _draw_top_chrome(frame, 1, category, mode="shorts")
        frame.alpha_composite(*char)
        return frame

    news_n = my_start if (my_line and my_start) else n_sub
    opening_cut = max(2, int(round(news_n * 0.18))) if news_n >= 4 else 1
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
    for sub_idx, sub_text in enumerate(sub_chunks):
        slide = slide_of_sub[sub_idx]
        for is_open in (False, True):
            if (slide, is_open) not in cache:
                cache[(slide, is_open)] = build(slide, is_open)
            frame = cache[(slide, is_open)].copy()
            _draw_pill_subtitle(frame, sub_text, mode=mode)
            if terms and sub_idx in terms:
                _draw_term_banner(frame, terms[sub_idx], mode)
            if CURRENT_PHOTO and CURRENT_PHOTO.get("videos"):
                out_path = f"{out_prefix}_f_{sub_idx}_{1 if is_open else 0}.png"
                frame.save(out_path, format="PNG", compress_level=1)
            else:
                out_path = f"{out_prefix}_f_{sub_idx}_{1 if is_open else 0}.jpg"
                frame.convert("RGB").save(out_path, format="JPEG", quality=92)
            frame_paths[(sub_idx, is_open)] = out_path

    return frame_paths, slide_of_sub


# ============================================================
# 9. 고대비 4종 테마 썸네일 엔진 (캐릭터 없음 · 아이콘 엠블럼 · 초대형 2줄)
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
            px[x, y] = _lerp_color(t["center"], t["edge"], dist ** 1.15)
    bg = grad.resize((width, height), resample=Image.BICUBIC).convert("RGBA")

    # 은은한 대각선 그리드/광선 텍스처로 깊이감 추가
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    for i in range(-height, width + height, 110):
        od.line([(i, 0), (i + height // 2, height)], fill=(255, 255, 255, 10), width=2)
    return Image.alpha_composite(bg, overlay)


def _paste_icon_emblem(img: Image.Image, icon_path: str | None, cx: int, cy: int, radius: int, ring_rgb: tuple[int, int, int]):
    """로컬 아이콘을 깔끔한 원형 화이트 엠블럼 안에 배치 (배경 경계 아티팩트 제로)"""
    if not icon_path or not os.path.exists(icon_path):
        return
    try:
        # 은은한 그림자
        pad = 30
        sh_size = (radius * 2 + pad * 2, radius * 2 + pad * 2)
        sh = Image.new("RGBA", sh_size, (0, 0, 0, 0))
        sd = ImageDraw.Draw(sh)
        sd.ellipse((pad, pad, pad + radius * 2, pad + radius * 2), fill=(0, 0, 0, 150))
        sh = sh.filter(ImageFilter.GaussianBlur(14))
        img.alpha_composite(sh, (cx - radius - pad, cy - radius - pad + 10))

        draw = ImageDraw.Draw(img)
        draw.ellipse(
            (cx - radius - 8, cy - radius - 8, cx + radius + 8, cy + radius + 8),
            fill=(ring_rgb[0], ring_rgb[1], ring_rgb[2], 255),
        )
        draw.ellipse(
            (cx - radius, cy - radius, cx + radius, cy + radius),
            fill=(255, 255, 255, 255),
        )

        art = Image.open(icon_path).convert("RGBA")
        inner_max = int(radius * 1.48)
        art.thumbnail((inner_max, inner_max), RESAMPLE)
        img.alpha_composite(art, (cx - art.width // 2, cy - art.height // 2))
    except Exception as e:
        print(f"[경고] 썸네일 아이콘 엠블럼 합성 건너뜀: {e}")


def _fit_single_line(draw: ImageDraw.ImageDraw, text: str, max_w: int, max_size: int = 158, min_size: int = 72):
    clean = " ".join(str(text or "").split())
    for fsize in range(max_size, min_size - 1, -4):
        sw = max(10, fsize // 9)
        font = load_korean_font(fsize)
        bb = draw.textbbox((0, 0), clean, font=font, stroke_width=sw)
        tw = bb[2] - bb[0]
        th = bb[3] - bb[1]
        if tw <= max_w:
            return font, sw, tw, th, bb
    font = load_korean_font(min_size)
    sw = max(8, min_size // 9)
    bb = draw.textbbox((0, 0), clean, font=font, stroke_width=sw)
    return font, sw, bb[2] - bb[0], bb[3] - bb[1], bb


def make_thumbnail(
    top_text: str,
    line1_text: str,
    line2_text: str,
    out_path: str,
    theme_key: str = "crisis",
    match_hint: str = "",
    photo: str | None = None,
) -> str:
    w, h = 1280, 720
    t = THUMB_THEMES.get(theme_key, THUMB_THEMES["crisis"])
    img = photo_background(photo, w, h, dim=95) if photo else _create_themed_thumb_bg(w, h, theme_key)

    # 우측 상단에 주제 맞춤형 로컬 아이콘 엠블럼 배치
    icon_path = pick_local_illustration(f"{match_hint} {line1_text} {line2_text}", "경제")

    # 하단 가독성용 다크 스크림
    scrim = Image.new("RGBA", (1, h), (0, 0, 0, 0))
    spx = scrim.load()
    grad_start = int(h * 0.34)
    for y in range(h):
        if y < grad_start:
            a = 0
        else:
            ratio = (y - grad_start) / max(h - grad_start - 1, 1)
            a = int(235 * (ratio ** 1.25))
        spx[0, y] = (4, 6, 10, a)
    scrim = scrim.resize((w, h), resample=Image.BILINEAR)
    img = Image.alpha_composite(img, scrim)

    draw = ImageDraw.Draw(img)

    # 좌측 상단 고대비 뱃지
    if top_text and top_text.strip():
        tf = load_korean_font(48)
        t_clean = top_text.strip()
        tbb = draw.textbbox((0, 0), t_clean, font=tf)
        pw = min(780, (tbb[2] - tbb[0]) + 64)
        ph = (tbb[3] - tbb[1]) + 34
        bx0, by0 = 60, 56
        draw.rounded_rectangle(
            [(bx0, by0), (bx0 + pw, by0 + ph)],
            radius=20,
            fill=(t["badge"][0], t["badge"][1], t["badge"][2], 255),
        )
        _draw_centered_text(draw, (bx0, by0, bx0 + pw, by0 + ph), t_clean, tf, (255, 255, 255, 255))

    # 하단 초대형 2줄 텍스트 (캐릭터 공간까지 활용해 1.4배 확대)
    max_text_w = w - 120
    f1, sw1, w1, h1, bb1 = _fit_single_line(draw, line1_text, max_w=max_text_w, max_size=148, min_size=72)
    f2, sw2, w2, h2, bb2 = _fit_single_line(draw, line2_text, max_w=max_text_w, max_size=160, min_size=72)

    gap = 26
    y2 = h - 54 - h2
    y1 = y2 - gap - h1

    # 큰 글자 위 남는 공간에 맞춰 아이콘 크기를 정함 (겹침 방지)
    radius = max(70, min(132, (y1 - 70) // 2))
    _paste_icon_emblem(img, None if photo else icon_path, cx=1055, cy=radius + 34, radius=radius, ring_rgb=t["badge"])
    draw = ImageDraw.Draw(img)

    x1_draw = (w - w1) // 2 - bb1[0]
    y1_draw = y1 - bb1[1]
    draw.text((x1_draw + 8, y1_draw + 9), line1_text, font=f1, fill=(0, 0, 0, 225), stroke_width=sw1, stroke_fill=(0, 0, 0, 225))
    draw.text((x1_draw, y1_draw), line1_text, font=f1, fill=t["line1"] + (255,), stroke_width=sw1, stroke_fill=(0, 0, 0, 255))

    x2_draw = (w - w2) // 2 - bb2[0]
    y2_draw = y2 - bb2[1]
    draw.text((x2_draw + 8, y2_draw + 9), line2_text, font=f2, fill=(0, 0, 0, 225), stroke_width=sw2, stroke_fill=(0, 0, 0, 225))
    draw.text((x2_draw, y2_draw), line2_text, font=f2, fill=t["line2"] + (255,), stroke_width=sw2, stroke_fill=(0, 0, 0, 255))

    border_rgb = t["border"]
    draw.rectangle([(0, 0), (w - 1, h - 1)], outline=(border_rgb[0], border_rgb[1], border_rgb[2], 255), width=16)
    img.convert("RGB").save(out_path, format="JPEG", quality=95)
    return out_path


def make_shorts_thumbnail(hook: str, category: str, theme_key: str, match_hint: str, out_path: str, photo: str | None = None) -> str:
    w, h = 1080, 1920
    t = THUMB_THEMES.get(theme_key, THUMB_THEMES["money"])
    img = photo_background(photo, w, h, dim=70) if photo else _create_themed_thumb_bg(w, h, theme_key)

    icon_path = pick_local_illustration(f"{match_hint} {hook}", category)
    _paste_icon_emblem(img, None if photo else icon_path, cx=w // 2, cy=520, radius=210, ring_rgb=t["badge"])

    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([(60, 820), (w - 60, 1340)], radius=44, fill=(10, 12, 18, 235), outline=t["badge"] + (255,), width=8)
    _draw_wrapped_centered(
        draw,
        (100, 850, w - 100, 1310),
        hook,
        load_korean_font(112),
        t["line2"] + (255,),
        line_gap=32,
        max_lines=3,
        stroke_width=8,
        stroke_fill=(0, 0, 0, 255),
    )

    border_rgb = t["border"]
    draw.rectangle([(0, 0), (w - 1, h - 1)], outline=(border_rgb[0], border_rgb[1], border_rgb[2], 255), width=22)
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
    segments[-1] = (last_sub, last_open, last_dur + 0.25)
    return segments, total_ms / 1000.0


def render_scene_mp4(
    frame_paths: dict[tuple[int, bool], str],
    segments: list[tuple[int, bool, float]],
    audio_dur: float,
    audio_wav: str,
    out_mp4: str,
    concat_txt: str,
    cuts: list[float] | None = None,
    bg_videos: list[str] | None = None,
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
    if bg_videos:
        first = Image.open(merged[0][0])
        bg = build_background(bg_videos, safe_dur, first.size, f"{out_mp4}.bg.mp4")
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", bg,
            "-f", "concat", "-safe", "0", "-i", concat_txt,
            "-i", audio_wav,
            "-filter_complex", f"[1:v]fps={FPS},format=rgba[ov];[0:v][ov]overlay=0:0,format=yuv420p[v]",
            "-map", "[v]", "-map", "2:a",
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
        f"=== {TODAY_STR} {CHANNEL_NAME} 11분 인포그래픽 대본 (배속 {AUDIO_SPEED}x) ===",
        f"롱폼 제목: {pkg['title']}",
        f"썸네일 ({pkg['thumbnail_theme']}): [{pkg['thumbnail_top']}] {pkg['thumbnail_line1']} / {pkg['thumbnail_line2']}",
        "",
    ]
    for i, sc in enumerate(pkg["long_scenes"], start=1):
        card_types = ", ".join(c["type"] for c in sc["cards"])
        lines.extend(
            [
                f"[장면 {i} - {sc['category']} / {sc['emotion']}] {sc['subtitle']}",
                f"인포그래픽 카드 구성: opening -> {card_types}",
                sc["narration"],
                f"반전 한 줄: {sc['punchline']}",
                f"이야기: {sc['my_line']}",
                "",
            ]
        )
    sh = pkg["shorts"]
    lines.extend(["=== 쇼츠 대본 ===", f"쇼츠 분야: {sh['category']}", f"쇼츠 제목: {sh['title']}", sh["narration"], f"이야기: {sh['my_line']}", ""])
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return out_path


# ============================================================
# 12. 메인 파이프라인
# ============================================================
def main():
    print(f"=== [{TODAY_STR}] {CHANNEL_NAME} 11분 인포그래픽 봇 실행 ({AUDIO_SPEED}배속) ===")
    resolve_korean_font_path()
    bgm_path = find_bgm_path()
    print(f"[BGM] {bgm_path if bgm_path else '없음 (음성만 출력)'}")

    news_data = collect_all_news()
    pkg, issues = generate_checked_package(news_data)
    script_txt = save_script_txt(pkg, os.path.join(OUTPUT_DIR, f"script_{DATE_TAG}.txt"))
    with open(script_txt, "a", encoding="utf-8") as f:
        f.write("\n=== 자동 검사 결과 ===\n" + ("\n".join(issues) if issues else "통과") + "\n")
    total_scenes = len(pkg["long_scenes"])

    global CURRENT_PHOTO
    long_mp4_parts = []
    used_terms = set()
    credits, thumb_photo = [], None
    for idx, sc in enumerate(pkg["long_scenes"], start=1):
        print(f"[롱폼 장면 {idx}/{total_scenes}] {sc['category']} ({sc['emotion']}) - 카드 {len(sc['cards'])}장")
        prefix = os.path.join(OUTPUT_DIR, f"long_{DATE_TAG}_{idx}")

        enriched_cards = enrich_steps_with_illustrations(sc["cards"], sc["category"], prefix)

        fast_wav = synthesize_scene_audio(sc, prefix)

        news_subs = split_subtitles(sc["narration"], max_chars=28) + (split_subtitles(sc["punchline"], max_chars=28) if sc["punchline"] else [])
        sub_chunks = news_subs + (split_subtitles(sc["my_line"], max_chars=28) if sc["my_line"] else [])
        segments, audio_dur = compute_mouth_and_sub_segments(fast_wav, sub_chunks, chunk_ms=80)

        CURRENT_PHOTO = (find_videos(sc["photo_query"], prefix, sc["category"])
                         or find_photo(sc["photo_subject"], sc["photo_query"], f"{prefix}_photo.jpg", category=sc["category"]))
        if CURRENT_PHOTO:
            credits.append(CURRENT_PHOTO["credit"])
            if idx == 1:
                thumb_photo = CURRENT_PHOTO["path"]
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
            terms=find_terms(sub_chunks, used_terms),
        )

        scene_mp4 = f"{prefix}.mp4"
        render_scene_mp4(frame_paths, segments, audio_dur, fast_wav, scene_mp4, f"{prefix}_concat.txt", cuts=None,
                         bg_videos=(CURRENT_PHOTO or {}).get("videos"))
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
    CURRENT_PHOTO = (find_videos(sh["photo_query"], sh_prefix, "쇼츠")
                     or find_photo(sh["photo_subject"], sh["photo_query"], f"{sh_prefix}_photo.jpg", portrait=True))
    sh_videos = (CURRENT_PHOTO or {}).get("videos")
    sh_photo, sh_credit = (CURRENT_PHOTO["path"], CURRENT_PHOTO["credit"]) if CURRENT_PHOTO else (None, "")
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
        terms=find_terms(sh_subs, set(), limit=1),
    )

    sh_raw_mp4 = os.path.join(OUTPUT_DIR, f"shorts_raw_{DATE_TAG}.mp4")
    render_scene_mp4(sh_frames, sh_segments, sh_dur, sh_fast_wav, sh_raw_mp4, f"{sh_prefix}_concat.txt", cuts=None, bg_videos=sh_videos)
    sh_final_mp4 = mix_bgm_into_video(sh_raw_mp4, os.path.join(OUTPUT_DIR, f"shorts_final_{DATE_TAG}.mp4"), bgm_path)

    long_final_mp4 = normalize_loudness(long_final_mp4, os.path.join(OUTPUT_DIR, f"long_loud_{DATE_TAG}.mp4"))
    sh_final_mp4 = normalize_loudness(sh_final_mp4, os.path.join(OUTPUT_DIR, f"shorts_loud_{DATE_TAG}.mp4"))

    # 롱폼·쇼츠 썸네일 테마를 서로 다르게 배정해 피드 차별화
    theme_keys = list(THUMB_THEMES.keys())
    sh_theme = theme_keys[(theme_keys.index(pkg["thumbnail_theme"]) + 1) % len(theme_keys)]

    thumb_path = make_thumbnail(
        pkg["thumbnail_top"],
        pkg["thumbnail_line1"],
        pkg["thumbnail_line2"],
        os.path.join(OUTPUT_DIR, f"thumbnail_{DATE_TAG}.jpg"),
        theme_key=pkg["thumbnail_theme"],
        match_hint=pkg["title"],
        photo=thumb_photo,
    )
    CURRENT_PHOTO = None
    sh_thumb = make_shorts_thumbnail(
        sh["hook_text"],
        sh["category"],
        sh_theme,
        sh["title"],
        os.path.join(OUTPUT_DIR, f"shorts_thumb_{DATE_TAG}.jpg"),
        photo=sh_photo,
    )

    youtube = build_youtube_client()
    notice = "\n\n※ 정보 제공 목적이며 투자 권유가 아닙니다. 투자 판단과 책임은 본인에게 있습니다."
    pkg["description"] += notice
    sh["description"] += notice
    # 사진·영상 출처 표기 (CC BY·Pixabay)
    long_credits = list(dict.fromkeys(c for c in credits if c))
    if long_credits:
        pkg["description"] += "\n\n[사진·영상 출처]\n" + "\n".join(long_credits)
    if sh_credit:
        sh["description"] += "\n\n[사진·영상 출처]\n" + sh_credit
    long_title = sanitize_youtube_title(pkg["title"])
    shorts_title = sanitize_youtube_title(sh["title"], suffix="#Shorts")

    long_id, long_thumb_status, long_err = None, "미시도", None
    shorts_id, shorts_err = None, None
    sh_thumb_status = "미시도"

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
        sh_thumb_status = set_thumbnail_with_retry(youtube, shorts_id, sh_thumb)
    except Exception as e:
        shorts_err = str(e)
        print(f"[경고] 쇼츠 유튜브 업로드 실패: {e}")

    msg_parts = [f"<b>[{html.escape(TODAY_STR)}] {CHANNEL_NAME} 실행 결과 ({AUDIO_SPEED}배속)</b>", ""]
    if long_id:
        msg_parts.extend(
            [
                f"<b>롱폼:</b> {html.escape(long_title)}",
                f"썸네일 ({html.escape(pkg['thumbnail_theme'])}): {html.escape(long_thumb_status)}",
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

    msg_parts.append(f"<b>사진:</b> {html.escape(', '.join(PHOTO_LOG))}")
    if not PIXABAY_API_KEY:
        msg_parts.append("⚠️ PIXABAY_API_KEY가 전달되지 않았어요 (Secrets와 yml env 확인)")
    msg_parts.append("")

    if issues:
        msg_parts.append(f"<b>자동 검사 확인 필요 ({len(issues)}건):</b>")
        for it in issues[:8]:
            msg_parts.append(f"- {html.escape(str(it)[:120])}")
    else:
        msg_parts.append("<b>자동 검사:</b> 통과 (문제 없음)")

    send_telegram_message("\n".join(msg_parts))
    send_telegram_document(script_txt, caption=f"{TODAY_STR} {CHANNEL_NAME} 대본 ({AUDIO_SPEED}배속)")
    print("=== 전체 파이프라인 완료 ===")


if __name__ == "__main__":
    main()
