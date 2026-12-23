import os
import feedparser
import requests
from datetime import datetime, timedelta, timezone
from google import genai

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

client = genai.Client(api_key=GEMINI_API_KEY)

# 정치·국제·경제·IT/과학·사회 5대 분야 RSS
RSS_FEEDS = {
    "정치": "https://www.yna.co.kr/rss/politics.xml",
    "경제": "https://www.yna.co.kr/rss/economy.xml",
    "국제": "https://www.yna.co.kr/rss/international.xml",
    "IT/과학": "https://www.yna.co.kr/rss/industry.xml",
    "사회": "https://www.yna.co.kr/rss/society.xml",
}

def fetch_yesterday_news(max_per_category=12):
    collected = []
    for category, url in RSS_FEEDS.items():
        feed = feedparser.parse(url)
        collected.append(f"\n### [{category}]")
        for entry in feed.entries[:max_per_category]:
            title = entry.get("title", "").strip()
            summary = entry.get("summary", "").strip()[:600]
            if title:
                collected.append(f"- {title}\n  내용: {summary}")
    return "\n".join(collected)

def generate_script(news_text):
    today_str = datetime.now(timezone(timedelta(hours=9))).strftime("%Y년 %m월 %d일")
    
    prompt = f"""
너는 {today_str} 아침, 전날 있었던 주요 뉴스를 아이들도 쏙쏙 이해할 수 있게 재밌고 쉽게, 하지만 **뉴스의 팩트·수치·배경·속뜻을 날카롭게 파헤쳐** 들려주는 '10분 유튜브 뉴스 스토리텔러'야.

[핵심 뉴스 선정 규칙]
1. 아래 5개 분야(정치, 경제, 국제, IT/과학, 사회)에서 **가장 파급력이 큰 핵심 뉴스 4건**을 골라라. (반드시 **정치 뉴스 1건 이상, 경제/국제 뉴스 1건 이상**을 포함할 것)
2. 나머지 눈여겨볼 이슈 **4건**은 단신 브리핑으로 구성해라.

[내용 밀도 및 팩트 규칙 - 절대 준수]
1. 알맹이 없는 감상문이나 비유만 늘려놓고 내용을 비우지 마라.
2. 각 핵심 뉴스마다 **구체적인 인물명, 기관명, 금액/비율(수치), 사건의 배경, 현재 진행 상황, 앞으로의 쟁점**을 기사에 나온 그대로 정확히 담아라.
3. 전체 분량은 **공백 포함 4,500자 ~ 5,500자**로 넉넉하고 풍성하게 작성해라.

[말투 및 스토리텔링 스타일 규칙 - '구운몽 해설' 톤 완벽 적용]
1. **겉뜻 vs 속뜻 분석**: 단순히 "누가 뭘 했다"가 아니라, "겉으로 보기엔 그냥 ~한 얘기 같죠? 그런데 솔직히 이상하지 않습니까? 그 속에 숨겨진 진짜 의도(속뜻)를 보면..." 식으로 뉴스의 이면을 추적하듯 풀어라.
2. **시청자 속마음 대변 & 리듬감**: 짧은 문장으로 끊어 치고, "솔직히 엥 싶죠?", "그게 그렇게 충격적인가?", "어때요? 깔끔하죠?", "그런데 말이죠.", "바로 여기가 소름 돋는 포인트입니다." 같은 구어체 추임새를 자연스럽게 섞어라.
3. **타임라인 촌철살인 요약**: 복잡한 갈등이나 정치 싸움은 짧고 경쾌한 대화체로 한 번 압축해 줘라.
   (예: "A가 '이거 이상한데요?' 하니까 B가 '뭐? 너 유배.' 한 거죠. 어때요? 깔끔하죠?")
4. **기발한 현대적·일상적 비유**: 어려운 정치·경제·IT 개념은 **'댓글 밑에 대댓글 밑에 대대댓글'**, **'유통기한 지난 간판'**, **'초기화 버튼'** 같은 초등학생도 단번에 이해하는 비유로 팩트 설명 뒤에 붙여라.
5. **절대 금지**: "[0:00]" 같은 타임스탬프, "첫째, 둘째" 교과서식 나열, 뉴스 앵커 말투("~로 밝혀졌습니다", "~할 전망입니다")는 절대 쓰지 마라.

[구성 순서]
- **오프닝**: 어제 뉴스 중 가장 통념을 깨거나 충격적인 이슈 2가지를 던지며 강하게 후킹.
- **핵심 뉴스 4건 (정치 포함)**: [표면적 요약(겉뜻) → 타임라인 압축 & 구체적 수치/팩트 → 시청자 의문 대변("솔직히 엥 싶죠?") → 진짜 의도/배경 파헤치기(속뜻) → 일상 비유로 쉽게 정리 → 오늘날 우리 삶/지갑에 미치는 영향]
- **단신 브리핑 4건**: 핵심 팩트와 숨은 의미 위주로 짧고 굵게 정리.
- **클로징**: "이건 남의 얘기가 아닙니다. 지금 우리 현실에서도 똑같이 일어나고 있죠." 같은 묵직하고 여운 남기는 한 줄로 마무리.

[수집된 전날 주요 뉴스 목록]
{news_text}
"""
    response = client.models.generate_content(
        model="gemini-2.5-flash",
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
            "caption": f"📰 {today_file[:8]} 아침 10분 뉴스 대본 (구운몽 스타일·겉뜻/속뜻 강화판)"
        }
        res = requests.post(url, data=data, files=files)
        if not res.ok:
            print("텔레그램 오류 상세:", res.status_code, res.text)
        res.raise_for_status()

if __name__ == "__main__":
    news_data = fetch_yesterday_news()
    script = generate_script(news_data)
    send_script_to_telegram(script)
    print("완료: 대본 생성 및 텔레그램 전송 성공")
