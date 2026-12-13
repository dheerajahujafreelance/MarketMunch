import os
import json
import feedparser
import requests
from openai import OpenAI
from datetime import datetime

# ================= Configuration =================
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

try:
    with open("feeds.json", "r", encoding="utf-8") as f:
        FEEDS_CONFIG = json.load(f)["feeds"]
except (json.JSONDecodeError, KeyError, FileNotFoundError) as e:
    print(f"Failed to load feeds.json: {e}")
    FEEDS_CONFIG = []

client = OpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=OPENROUTER_API_KEY,
)

EXCLUDE_KEYWORDS = [
    "buy ", "sell ", "target of rs", "target price",
    "brokerage recos", "buy call", "sell call",
    "stock recommendation", "brokerage"
]

def get_categories(feed_info):
    """Normalize 'category' to a list so string or list both work."""
    cats = feed_info.get("category", "general")
    if isinstance(cats, str):
        return [cats]
    return list(cats)

def is_excluded(title):
    t = title.lower()
    return any(kw in t for kw in EXCLUDE_KEYWORDS)

def fetch_news():
    news_list = []
    EXCLUDE_SEEN = set()  # avoid duplicate links

    # Priority order: business first, then tech, then general
    priority = ["business", "tech", "general"]

    # Build buckets: for each priority, the feeds that include it
    for cat in priority:
        if len(news_list) >= 20:
            break
        for feed_info in FEEDS_CONFIG:
            if len(news_list) >= 20:
                break
            if cat not in get_categories(feed_info):
                continue
            try:
                feed = feedparser.parse(feed_info["url"])
            except Exception as e:
                print(f"Feed failed {feed_info['name']}: {e}")
                continue
            for entry in feed.entries[:3]:
                if len(news_list) >= 20:
                    break
                if entry.link in EXCLUDE_SEEN:
                    continue
                if is_excluded(entry.title):
                    continue
                EXCLUDE_SEEN.add(entry.link)
                news_list.append({
                    "title": entry.title,
                    "link": entry.link,
                    "summary": entry.get("summary", ""),
                    "source": feed_info["name"]
                })

    return news_list[:20]

def summarize_news(news_items):
    summaries = []
    for item in news_items:
        prompt = f"""Title: {item['title']}
Original Summary: {item['summary'][:300]}

Write a concise 2-sentence summary in English. Output ONLY the summary, no extra text."""
        try:
            response = client.chat.completions.create(
                model="~deepseek/deepseek-flash-latest",
                messages=[{"role": "user", "content": prompt}],
                max_tokens=100,
                temperature=0.3,
            )
            raw_content = response.choices[0].message.content
            summary_text = (raw_content or "").strip() or "Summary unavailable."
        except Exception as e:
            print(f"Summary failed for '{item['title']}': {e}")
            summary_text = "Summary unavailable."

        summaries.append({
            "title": item["title"],
            "summary": summary_text,
            "link": item["link"],
            "source": item.get("source", "")
        })
    return summaries

def send_to_telegram(summaries):
    today = datetime.now().strftime("%Y-%m-%d")
    message = f"📰 **Daily Indian News Digest** ({today})\n\n"
    for i, item in enumerate(summaries, 1):
        message += f"{i}. **{item['title']}**\n"
        message += f"   {item['summary']}\n"
        message += f"   [{item['source']}]({item['link']})\n\n"

    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": "Markdown",
        "disable_web_page_preview": True
    }
    resp = requests.post(url, json=payload)
    print("Telegram OK." if resp.status_code == 200 else f"Telegram failed: {resp.text}")

def main():
    if not FEEDS_CONFIG:
        print("No feeds loaded. Exiting.")
        return
    raw_news = fetch_news()
    print(f"Got {len(raw_news)} items.")
    summarized = summarize_news(raw_news)
    send_to_telegram(summarized)

if __name__ == "__main__":
    main()
