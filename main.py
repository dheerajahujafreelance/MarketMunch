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

# Read RSS configuration (safe)
try:
    with open("feeds.json", "r", encoding="utf-8") as f:
        FEEDS_CONFIG = json.load(f)["feeds"]
except (json.JSONDecodeError, KeyError, FileNotFoundError) as e:
    print(f"Failed to load feeds.json: {e}")
    FEEDS_CONFIG = []

# OpenRouter client (OpenAI SDK compatible)
client = OpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=OPENROUTER_API_KEY,
)

EXCLUDE_KEYWORDS = [
    "buy ", "sell ", "target of rs", "target price",
    "brokerage recos", "buy call", "sell call",
    "stock recommendation", "brokerage"
]

def is_excluded(title):
    t = title.lower()
    return any(kw in t for kw in EXCLUDE_KEYWORDS)

def fetch_news():
    """Fetch news from feeds.json, prioritizing business category and controlling total to 10 items"""
    news_list = []

    business_feeds = [f for f in FEEDS_CONFIG if f.get("category") == "business"]
    general_feeds = [f for f in FEEDS_CONFIG if f.get("category") != "business"]

    # Business news first, 2 per source, cap at 8
    for feed_info in business_feeds:
        if len(news_list) >= 8:
            break
        try:
            feed = feedparser.parse(feed_info["url"])
        except Exception as e:
            print(f"Feed failed {feed_info['name']}: {e}")
            continue
        for entry in feed.entries[:3]:  # scan a few extra in case some are filtered
            if len(news_list) >= 8:
                break
            if is_excluded(entry.title):
                continue
            news_list.append({
                "title": entry.title,
                "link": entry.link,
                "summary": entry.get("summary", ""),
                "source": feed_info["name"]
            })

    # Fill remaining with general news
    for feed_info in general_feeds:
        if len(news_list) >= 10:
            break
        try:
            feed = feedparser.parse(feed_info["url"])
        except Exception as e:
            print(f"Feed failed {feed_info['name']}: {e}")
            continue
        for entry in feed.entries[:2]:
            if len(news_list) >= 10:
                break
            if is_excluded(entry.title):
                continue
            news_list.append({
                "title": entry.title,
                "link": entry.link,
                "summary": entry.get("summary", ""),
                "source": feed_info["name"]
            })

    return news_list[:10]

def summarize_news(news_items):
    """Use DeepSeek to generate 2-line summaries"""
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
            summary_text = (raw_content or "").strip()
            if not summary_text:
                summary_text = "Summary unavailable."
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
    """Push to Telegram"""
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
    if resp.status_code == 200:
        print("Telegram sent successfully.")
    else:
        print(f"Telegram failed: {resp.text}")

def main():
    if not FEEDS_CONFIG:
        print("No feeds loaded. Exiting.")
        return
    print("Fetching news from feeds.json...")
    raw_news = fetch_news()
    print(f"Got {len(raw_news)} items.")

    print("Summarizing via DeepSeek (OpenRouter)...")
    summarized = summarize_news(raw_news)

    print("Sending to Telegram...")
    send_to_telegram(summarized)

if __name__ == "__main__":
    main()
