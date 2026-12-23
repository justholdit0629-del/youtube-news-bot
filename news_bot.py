import os
import feedparser
import requests
from datetime import datetime, timedelta, timezone
from google import genai

# 1. 환경변수 로드 (GitHub Secrets에 등록)
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

client = genai.Client(api_key=GEMINI_API_KEY)

# 2. 수집할 RSS 피드 목록 (경제/IT/종합 주요 뉴스)
RSS_FEEDS = {
    "경제": "https://www.yna.co.kr/rss/economy.xml",
    "IT/과학": "https://www.yna.co.kr/rss/industry.xml",
    "사회/종합": "https://www.yna.co.kr/rss/news.xml",
}

def fetch_yesterday_news(max_per_category=10):
    collected = []
    for category, url in RSS_FEEDS.items():
        feed = feedparser.parse(url)
        collected.append(f"\n### [{category}]")
        for entry in feed.entries[:max_per_category]:
            title = entry.get("title", "").strip()
            summary = entry.get("summary", "").strip()[:200]
            collected.append(f"- {title}: {summary}")
    return "\n".join(collected)

def generate_script(news_text):
    today_str = datetime.now(timezone(timedelta(hours=9))).strftime("%Y년 %m월 %d일")
    
    prompt = f"""
너는 {today_str} 아침, 전날 있었던 주요 뉴스를 아이들도 쏙쏙 이해할 수 있게 재밌고 쉽게 들려주는 '10분 유튜브 뉴스 스토리텔러'야.

[말투 및 스타일 규칙 - 절대 준수]
1. 옆에 앉은 친구에게 썰을 풀듯 친근하고 리듬감 있는 존댓말 구어체로 써라.
2. 한 문장은 짧게 끊어 치고, "[0:00]", "[0:05]" 같은 타임스탬프는 생략하고 대사만 자연스럽게 작성해라.
3. "어느 정도냐고요?", "그런데 말입니다.", "솔직히 알 바 아니지 않습니까?", "잠깐! 벌써 머리가 지끈거리시죠?" 같은 추임새와 시청자 속마음 대변을 적극 활용해라.
4. 어려운 경제·IT·시사 용어는 반드시 초등학생도 무릎을 탁 칠 만한 '일상 비유'로 바꿔서 설명해라.
5. "첫째, 둘째" 같은 교과서식 나열이나 뉴스 앵커 말투("~로 밝혀졌습니다", "~할 전망입니다")는 금지.

[10분 방송 구성 (전체 약 3,500~4,000자 분량)]
- 오프닝 (약 30초): 어제 뉴스 중 가장 충격적이거나 흥미로운 한 줄로 강하게 후킹.
- 핵심 뉴스 3건 (약 7분): 수집된 뉴스 중 가장 파급력이 큰 경제/IT/사회 뉴스 3개를 골라 [한 줄 요약 → 시청자 의문 대변 → 일상 비유로 쉽게 설명 → 우리 삶/지갑에 미치는 영향] 순서로 전개.
- 단신 브리핑 3건 (약 1분 30초): 알아두면 똑똑해 보이는 나머지 이슈 3개를 가볍게 짚어주기.
- 클로징 (약 30초): 오늘을 시작하는 따뜻한 한 줄 인사와 여운 남기는 마무리.

[어제 주요 뉴스 목록]
{news_text}
"""
    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
    )
    return response.text

def send_script_to_telegram(script_text):
    today_file = datetime.now(timezone(timedelta(hours=9))).strftime("%Y%m%d_news_script.txt")
    with open(today_file, "w", encoding="utf-8") as f:
        f.write(script_text)

    # 텔레그램은 일반 메시지가 4096자 제한이 있으므로 파일(.txt)로 전송하는 것이 안전함
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendDocument"
    with open(today_file, "rb") as f:
        files = {"document": f}
        data = {
            "chat_id": TELEGRAM_CHAT_ID,
            "caption": f"📰 {today_file[:8]} 아침 10분 뉴스 대본이 도착했습니다! (원효 스타일)"
        }
        res = requests.post(url, data=data, files=files)
        res.raise_for_status()

if __name__ == "__main__":
    news_data = fetch_yesterday_news()
    script = generate_script(news_data)
    send_script_to_telegram(script)
    print("완료: 대본 생성 및 텔레그램 전송 성공")
