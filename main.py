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
    cats = feed_info.get("category", "general")
    if isinstance(cats, str):
        return [cats]
    return list(cats)

def is_excluded(title):
    t = title.lower()
    return any(kw in t for kw in EXCLUDE_KEYWORDS)

def fetch_news():
    """
    Each feed takes at least 1 item (skip if excluded).
    Returns a list of dicts with 'categories' field.
    """
    all_items = []
    seen_links = set()

    for feed_info in FEEDS_CONFIG:
        cats = get_categories(feed_info)
        try:
            feed = feedparser.parse(feed_info["url"])
        except Exception as e:
            print(f"Feed failed {feed_info['name']}: {e}")
            continue

        taken = 0
        for entry in feed.entries:
            if taken >= 1:  # 每个源只取 1 条
                break
            if entry.link in seen_links:
                continue
            if is_excluded(entry.title):
                continue
            seen_links.add(entry.link)
            all_items.append({
                "title": entry.title,
                "link": entry.link,
                "summary": entry.get("summary", ""),
                "source": feed_info["name"],
                "categories": cats
            })
            taken += 1

        if taken == 0:
            print(f"No usable item from {feed_info['name']}")

    return all_items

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
            "source": item.get("source", ""),
            "categories": item.get("categories", ["general"])
        })
    return summaries

def group_by_category(summaries):
    """
    Group by category. An item can belong to multiple categories.
    Returns dict: {category: [items]}
    """
    grouped = {}
    for item in summaries:
        for cat in item["categories"]:
            grouped.setdefault(cat, []).append(item)
    return grouped

def send_telegram_message(text):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
        "parse_mode": "Markdown",
        "disable_web_page_preview": True
    }
    try:
        resp = requests.post(url, json=payload, timeout=15)
        if resp.status_code == 200:
            print("Telegram message sent.")
            return True
        else:
            print(f"Telegram failed: {resp.text}")
            return False
    except Exception as e:
        print(f"Telegram request error: {e}")
        return False

def send_categorized_messages(summaries):
    """
    Split by category, sort alphabetically by category name,
    sort items alphabetically by title within each category,
    send one message per category.
    """
    grouped = group_by_category(summaries)
    today = datetime.now().strftime("%Y-%m-%d")

    for cat in sorted(grouped.keys()):
        items = grouped[cat]
        items_sorted = sorted(items, key=lambda x: x["title"].lower())

        message = f"📰 **{cat.upper()} News** ({today})\n\n"
        for i, item in enumerate(items_sorted, 1):
            message += f"{i}. **{item['title']}**\n"
            message += f"   {item['summary']}\n"
            message += f"   [{item['source']}]({item['link']})\n\n"

        print(f"Sending category: {cat} ({len(items_sorted)} items)")
        send_telegram_message(message)

        import time
        time.sleep(0.5)

def main():
    if not FEEDS_CONFIG:
        print("No feeds loaded. Exiting.")
        return

    print("Fetching news (at least 1 per feed)...")
    raw_news = fetch_news()
    print(f"Got {len(raw_news)} items from {len(FEEDS_CONFIG)} feeds.")

    if not raw_news:
        print("No news fetched. Exiting.")
        return

    print("Summarizing via DeepSeek (OpenRouter)...")
    summarized = summarize_news(raw_news)

    print("Sending categorized messages alphabetically...")
    send_categorized_messages(summarized)

if __name__ == "__main__":
    main()
