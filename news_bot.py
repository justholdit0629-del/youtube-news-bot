import os
import re
import html
import calendar
import feedparser
import requests
from datetime import datetime, timedelta, timezone
from google import genai

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

client = genai.Client(api_key=GEMINI_API_KEY)

# 1. 정치·경제·국제·IT·사회·연예 6대 분야 RSS (연예는 culture.xml 보조 피드 포함)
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

def clean_html(raw_text):
    if not raw_text:
        return ""
    text = html.unescape(raw_text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text

def is_recent_entry(entry, hours=30):
    parsed_time = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed_time:
        return True  # 날짜 정보가 없으면 일단 포함
    entry_dt = datetime.fromtimestamp(calendar.timegm(parsed_time), tz=timezone.utc)
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    return entry_dt >= cutoff

def fetch_yesterday_news(max_per_category=12):
    collected = []
    for category, urls in RSS_FEEDS.items():
        category_items = []
        seen_titles = set()

        for url in urls:
            feed = feedparser.parse(url)
            for entry in feed.entries:
                if len(category_items) >= max_per_category:
                    break
                if not is_recent_entry(entry, hours=30):
                    continue

                title = clean_html(entry.get("title", ""))
                summary = clean_html(entry.get("summary", ""))[:600]

                if title and title not in seen_titles:
                    seen_titles.add(title)
                    category_items.append(f"- {title}\n  내용: {summary}")

            if len(category_items) >= max_per_category:
                break

        print(f"[{category}] 수집 완료: {len(category_items)}건")
        if category_items:
            collected.append(f"\n### [{category}]")
            collected.extend(category_items)
        else:
            print(f"⚠️ 경고: [{category}] 최근 30시간 이내 수집된 기사가 없습니다.")

    return "\n".join(collected)

def generate_script(news_text):
    today_str = datetime.now(timezone(timedelta(hours=9))).strftime("%Y년 %m월 %d일")

    prompt = f"""
너는 {today_str} 아침, 전날 있었던 주요 뉴스를 아이들도 쏙쏙 이해할 수 있게 재밌고 쉽게, 하지만 **뉴스의 팩트·수치·배경·속뜻을 날카롭게 파헤쳐** 들려주는 '12~15분 유튜브 뉴스 스토리텔러'야.

[핵심 뉴스 선정 규칙]
1. 아래 6개 분야(정치, 경제, 국제, IT/과학, 사회, 연예)에서 **가장 파급력과 화제성이 큰 핵심 뉴스 5건**을 골라라.
   - **필수 포함**: 정치 1건 이상, 경제/국제 1건 이상, **연예 뉴스 1건 이상**
2. 나머지 눈여겨볼 이슈 **4~5건**은 단신 브리핑으로 구성해라. (연예 단신 1건 정도 가볍게 섞어도 좋음)

[내용 밀도·팩트·중립성 규칙 - 절대 준수]
1. 알맹이 없는 감상문이나 비유만 늘려놓고 내용을 비우지 마라.
2. 각 핵심 뉴스마다 **구체적인 인물명, 기관명, 금액/비율(수치), 사건의 배경, 현재 진행 상황, 앞으로의 쟁점**을 기사에 나온 그대로 정확히 담아라.
3. **정치 중립 안전장치**: 정치 이슈를 다룰 때는 여야·찬반 양쪽의 속내와 논리를 똑같이 균형 있게 파헤쳐라. 특정 진영이나 인물을 일방적으로 편들거나 비난하는 표현은 절대 금지한다.
4. 연예 뉴스는 단순 가십으로 끝내지 말고, **사건의 타임라인 + 대중이 왜 열광하거나 분노하는지(속뜻) + 요즘 업계나 사회 분위기와의 연결점**까지 맛깔나게 풀어내라.
5. 전체 대본 분량은 **공백 포함 6,000자 ~ 7,000자**로 넉넉하고 풍성하게 작성해라. (12~15분 방송 기준)

[말투 및 스토리텔링 스타일 규칙 - '구운몽 해설' 톤 완벽 적용]
1. **겉뜻 vs 속뜻 분석**: 단순히 "누가 뭘 했다"가 아니라, "겉으로 보기엔 그냥 ~한 얘기 같죠? 그런데 솔직히 이상하지 않습니까? 그 속에 숨겨진 진짜 의도(속뜻)를 보면..." 식으로 뉴스의 이면을 추적하듯 풀어라.
2. **시청자 속마음 대변 & 리듬감**: 짧은 문장으로 끊어 치고, "솔직히 엥 싶죠?", "그게 그렇게 충격적인가?", "어때요? 깔끔하죠?", "그런데 말이죠.", "바로 여기가 소름 돋는 포인트입니다." 같은 구어체 추임새를 자연스럽게 섞어라.
3. **타임라인 촌철살인 요약**: 복잡한 갈등, 정치 싸움, 연예계 이슈는 짧고 경쾌한 대화체로 한 번 압축해 줘라.
4. **기발한 현대적·일상적 비유**: 어려운 정치·경제·IT·연예 이슈는 **'댓글 밑에 대댓글'**, **'유통기한 지난 간판'**, **'초기화 버튼'** 같은 초등학생도 단번에 이해하는 비유로 팩트 설명 뒤에 붙여라.
5. **분위기 전환 브릿지**: 무거운 시사(정치·경제·국제)에서 가벼운 연예 뉴스로 넘어갈 때는 반드시 **"자, 머리 좀 식히고 분위기 확 바꿔보겠습니다!"** 같은 환기용 멘트를 넣어 시청자 이탈을 막아라.
6. **절대 금지**: "[0:00]" 같은 타임스탬프, "첫째, 둘째" 교과서식 나열, 뉴스 앵커 말투("~로 밝혀졌습니다", "~할 전망입니다")는 절대 쓰지 마라.

[방송 구성 순서]
- **오프닝**: 어제 뉴스 중 가장 통념을 깨거나 충격적인 이슈 2가지(시사/경제 1 + 연예 1)를 던지며 강하게 후킹.
- **핵심 뉴스 5건 (정치·경제/국제 먼저 → 분위기 전환 멘트 → 연예 뉴스)**: [표면적 요약(겉뜻) → 타임라인 압축 & 구체적 수치/팩트 → 시청자 의문 대변 → 진짜 의도/배경 파헤치기(속뜻) → 일상 비유로 쉽게 정리 → 우리 삶/지갑/일상에 미치는 영향]
- **단신 브리핑 4~5건**: 핵심 팩트와 숨은 의미 위주로 짧고 굵게 정리.
- **댓글 유도 & 클로징**: 오늘 다룬 이슈 중 시청자들이 의견 나누기 좋은 주제 1개를 골라 **"여러분은 오늘 다룬 ○○ 이슈, 어떻게 생각하시나요? 댓글로 솔직한 의견 남겨주세요!"**라고 질문한 뒤, "이건 남의 얘기가 아닙니다. 지금 우리 현실에서도 똑같이 일어나고 있죠." 같은 여운 남기는 한 줄로 마무리.

---
[유튜브 업로드 패키지] (대본 맨 마지막에 구분선 `===` 아래로 추가)
1. **클릭률 높은 제목 후보 3개** (호기심 자극 + 핵심 키워드 포함)
2. **썸네일 문구 2줄** (짧고 강렬하게, 각 줄 10자 내외)
3. **영상 설명란 요약 (3줄)** 및 **추천 해시태그 8개**

[수집된 전날 주요 뉴스 목록]
{news_text}
"""
    response = client.models.generate_content(
        model="model="gemini-3.5-flash-lite",
        contents=prompt,
    )
    return response.text

def send_script_to_telegram(script_text):
    today_file = datetime.now(timezone(timedelta(hours=9))).strftime("%Y%m%d_news_script.txt")
    with open(today_file, "w", encoding="utf-8") as f:
        f.write(script_text)

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendDocument"
    with open(today_file, "rb") as f:
        files = {"document": f}
        data = {
            "chat_id": TELEGRAM_CHAT_ID,
            "caption": f"📰 {today_file[:8]} 아침 뉴스 대본 + 유튜브 제목/썸네일 패키지 도착!"
        }
        res = requests.post(url, data=data, files=files)
        if not res.ok:
            print("텔레그램 오류 상세:", res.status_code, res.text)
        res.raise_for_status()

if __name__ == "__main__":
    news_data = fetch_yesterday_news()
    if not news_data.strip():
        raise RuntimeError("수집된 뉴스가 없어 대본 생성을 중단합니다.")
    script = generate_script(news_data)
    send_script_to_telegram(script)
    print("완료: 대본 생성 및 텔레그램 전송 성공")
