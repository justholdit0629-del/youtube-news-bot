import io
import os
import time
from google import genai
from google.genai import types
from PIL import Image, ImageChops

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
client = genai.Client(api_key=GEMINI_API_KEY)

OUT_DIR = os.path.join("assets", "icons")
os.makedirs(OUT_DIR, exist_ok=True)

IMAGE_MODELS = (
    "gemini-3.1-flash-image-preview",
    "gemini-3.1-flash-image",
    "gemini-2.5-flash-image",
)

# 40장 마스터 목록: (파일명, 영문 시각 묘사)
ICON_SPECS = [
    # 돈·대출·생활 (10)
    ("loan.png", "a heavy bank loan document with a piggy bank and house keys"),
    ("rate_up.png", "a red upward arrow pushing a percentage symbol higher, rising interest rate"),
    ("rate_down.png", "a teal green downward arrow lowering a percentage symbol, falling interest rate"),
    ("savings.png", "a cute piggy bank with stacked gold coins and a small sprout"),
    ("grocery.png", "a shopping basket overflowing with groceries and a rising price tag"),
    ("salary.png", "a neat envelope with bills and a calendar icon representing monthly paycheck"),
    ("tax.png", "a calculator, receipt, and official tax stamp document"),
    ("real_estate.png", "modern apartment buildings and a cozy house with a key"),
    ("utility_bill.png", "a lightning bolt, flame, and utility meter representing electricity and gas bills"),
    ("wallet_alert.png", "an open empty leather wallet with a small red warning exclamation mark"),
    # 증시·투자 (10)
    ("stock_up.png", "a bright rising green candlestick stock chart with an upward arrow"),
    ("stock_down.png", "a falling red candlestick stock chart with a downward arrow"),
    ("volatility.png", "a sharp zigzag rollercoaster stock chart line showing extreme volatility"),
    ("fx_dollar.png", "currency exchange arrows between a green dollar bill and a Korean won coin"),
    ("semi_stock.png", "a glowing silicon microchip on top of a rising financial bar chart"),
    ("dividend.png", "a small tree growing gold coins dropping into a hand, dividend income"),
    ("pension.png", "a comfortable rocking chair, hourglass, and stacked retirement coins"),
    ("fed.png", "a classic neoclassical central bank building with pillars and a gavel"),
    ("earnings.png", "a corporate clipboard report with a magnifying glass and rising bar graph"),
    ("bubble_warn.png", "a fragile shiny soap bubble floating above a stock chart with a warning sign"),
    # IT·국제 (8)
    ("ai.png", "a glowing futuristic brain made of clean circuit lines and nodes"),
    ("chip.png", "a detailed flat vector semiconductor processor microchip with gold pins"),
    ("smartphone.png", "a sleek modern smartphone with floating app bubbles"),
    ("ev_car.png", "a clean modern electric car plugged into a green charging station"),
    ("security.png", "a digital shield with a padlock protecting a laptop computer"),
    ("us_china.png", "two opposing puzzle pieces or globes with lightning sparks between them"),
    ("trade_tariff.png", "a cargo container ship with shipping boxes and a customs barrier gate"),
    ("oil.png", "a black oil barrel with a golden oil drop and fuel pump nozzle"),
    # 정치·사회 (8)
    ("assembly.png", "a domed national assembly parliament building in clean flat vector style"),
    ("gov_announce.png", "a wooden podium with microphones and an official announcement megaphone"),
    ("law_court.png", "a wooden judge gavel and balanced golden scales of justice"),
    ("party_clash.png", "two podiums facing each other with opposing speech bubbles"),
    ("accident.png", "an orange traffic cone, police tape, and a warning triangle"),
    ("weather.png", "storm clouds, rain drops, and a thermometer representing weather disaster"),
    ("medical.png", "a medical stethoscope, heart, and first aid cross icon"),
    ("education.png", "a graduation cap, stacked textbooks, and a pencil for children education"),
    # 연예·마무리 (4)
    ("broadcast.png", "a movie clapperboard, TV screen, and popcorn bucket"),
    ("music.png", "a stage microphone, musical notes, and spotlight beams"),
    ("celebration.png", "wedding rings, confetti, and festive celebration balloons"),
    ("fire_goal.png", "a peaceful beach chair under a palm tree next to a golden freedom compass"),
]


def _autocrop(im: Image.Image) -> Image.Image:
    rgb = im.convert("RGB")
    bg = Image.new("RGB", rgb.size, (255, 255, 255))
    diff = ImageChops.add(ImageChops.difference(rgb, bg), ImageChops.difference(rgb, bg), 2.0, -14)
    bbox = diff.getbbox()
    if bbox:
        pad = 8
        rgb = rgb.crop((max(0, bbox[0] - pad), max(0, bbox[1] - pad), min(rgb.width, bbox[2] + pad), min(rgb.height, bbox[3] + pad)))
    return rgb.convert("RGBA")


def main():
    for idx, (fname, desc) in enumerate(ICON_SPECS, start=1):
        out_path = os.path.join(OUT_DIR, fname)
        if os.path.exists(out_path) and os.path.getsize(out_path) > 5000:
            print(f"[{idx}/40] 이미 존재, 건너뜀: {fname}")
            continue

        prompt = (
            f"Flat vector editorial infographic spot illustration of {desc}. "
            "Consistent warm modern editorial style, crisp dark ink outlines (#12141A), "
            "harmonized teal (#0F766E), warm orange (#EA580C), and soft cream accents. "
            "Centered isolated object on a pure solid white background (#FFFFFF). "
            "STRICTLY NO TEXT, NO LETTERS, NO NUMBERS, NO LOGOS, NO REAL PEOPLE, NO BORDER."
        )

        saved = False
        for model_name in IMAGE_MODELS:
            try:
                res = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(response_modalities=["IMAGE"]),
                )
                for cand in (getattr(res, "candidates", None) or []):
                    for part in (getattr(getattr(cand, "content", None), "parts", None) or []):
                        inline = getattr(part, "inline_data", None)
                        if inline and getattr(inline, "data", None):
                            im = _autocrop(Image.open(io.BytesIO(inline.data)))
                            im.save(out_path, format="PNG")
                            print(f"[{idx}/40] 생성 완료 ({model_name}): {fname}")
                            saved = True
                            break
                    if saved:
                        break
                if saved:
                    break
            except Exception as e:
                print(f"[경고] {fname} 실패 ({model_name}): {e}")
                if "404" in str(e) or "NOT_FOUND" in str(e):
                    continue
                time.sleep(3)
        time.sleep(1.5)


if __name__ == "__main__":
    main()
