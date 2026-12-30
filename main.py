import os
import json
import time
import feedparser
import requests
from datetime import datetime

# ================= Configuration =================
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

try:
    with open("feeds.json", "r", encoding="utf-8") as f:
        FEEDS_CONFIG = json.load(f)["feeds"]
except (json.JSONDecodeError, KeyError, FileNotFoundError) as e:
    print(f"Failed to load feeds.json: {e}")
    FEEDS_CONFIG = []

EXCLUDE_KEYWORDS = [
    "buy ", "sell ", "target of rs", "target price",
    "brokerage recos", "buy call", "sell call",
    "stock recommendation", "brokerage"
]

MIN_PER_CATEGORY = 5  
MAX_PER_CATEGORY = 10  

def get_categories(feed_info):
    cats = feed_info.get("category", "technology")
    if isinstance(cats, str):
        return [cats]
    return list(cats)

def is_excluded(title):
    t = title.lower()
    return any(kw in t for kw in EXCLUDE_KEYWORDS)

def clean_summary(raw):
    """Strip HTML tags and excessive whitespace from RSS summary."""
    if not raw:
        return ""

    import re
    text = re.sub(r"<[^>]+>", "", raw)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:200]  

def fetch_news():
    """
    Strategy:
    1) First pass: take 1 item from EVERY feed (skip excluded).
       -> guarantees at least one site+category combination.
    2) Second pass: top up each category to MIN_PER_CATEGORY if possible.
    Returns list of items, each with 'categories' list.
    """
    all_items = []
    seen_links = set()

    # ---------- Pass 1: at least 1 per feed ----------
    print("Pass 1: taking at least 1 item per feed...")
    for feed_info in FEEDS_CONFIG:
        cats = get_categories(feed_info)
        try:
            feed = feedparser.parse(feed_info["url"])
        except Exception as e:
            print(f"Feed failed {feed_info['name']}: {e}")
            continue

        taken = 0
        for entry in feed.entries:
            if taken >= 1:
                break
            if entry.link in seen_links:
                continue
            if is_excluded(entry.title):
                continue
            seen_links.add(entry.link)
            all_items.append({
                "title": entry.title,
                "link": entry.link,
                "summary": clean_summary(entry.get("summary", "")),
                "source": feed_info["name"],
                "categories": cats
            })
            taken += 1

        if taken == 0:
            print(f"No usable item from {feed_info['name']} (pass 1)")

    # ---------- Pass 2: top up each category to MIN ----------
    print("Pass 2: topping up categories to minimum...")

    def count_by_cat():
        counts = {}
        for it in all_items:
            for c in it["categories"]:
                counts[c] = counts.get(c, 0) + 1
        return counts

    for feed_info in FEEDS_CONFIG:
        cats = get_categories(feed_info)

        counts = count_by_cat()
        if all(counts.get(c, 0) >= MIN_PER_CATEGORY for c in cats):
            continue

        try:
            feed = feedparser.parse(feed_info["url"])
        except Exception as e:
            print(f"Feed failed {feed_info['name']} (pass 2): {e}")
            continue

        for entry in feed.entries:

            counts = count_by_cat()
            if all(counts.get(c, 0) >= MIN_PER_CATEGORY for c in cats):
                break
            if entry.link in seen_links:
                continue
            if is_excluded(entry.title):
                continue
            seen_links.add(entry.link)
            all_items.append({
                "title": entry.title,
                "link": entry.link,
                "summary": clean_summary(entry.get("summary", "")),
                "source": feed_info["name"],
                "categories": cats
            })

    # ---------- Pass 3: cap each category at MAX ----------
    grouped = group_by_category(all_items)
    final_items = []
    used_links = set()
    for cat in grouped:
        items = grouped[cat][:MAX_PER_CATEGORY]
        for it in items:
            if it["link"] not in used_links:
                used_links.add(it["link"])
                final_items.append(it)

    return final_items

def group_by_category(items):
    grouped = {}
    for item in items:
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

def send_categorized_messages(items):
    """
    Group by category, sort alphabetically (category and title),
    send one message per category.
    """
    grouped = group_by_category(items)
    today = datetime.now().strftime("%Y-%m-%d")

    for cat in sorted(grouped.keys()):
        cat_items = grouped[cat]

        cat_items_sorted = sorted(cat_items, key=lambda x: x["title"].lower())

        message = f"📰 **{cat.upper()} News** ({today}) — {len(cat_items_sorted)} items\n\n"
        for i, item in enumerate(cat_items_sorted, 1):
            message += f"{i}. **{item['title']}**\n"
            if item["summary"]:
                message += f"   {item['summary']}\n"
            message += f"   [{item['source']}]({item['link']})\n\n"

        print(f"Sending category: {cat} ({len(cat_items_sorted)} items)")
        send_telegram_message(message)
        time.sleep(0.5)

def main():
    if not FEEDS_CONFIG:
        print("No feeds loaded. Exiting.")
        return

    print("Fetching news...")
    items = fetch_news()
    print(f"Total items: {len(items)}")

    if not items:
        print("No news fetched. Exiting.")
        return

    print("Sending categorized messages...")
    send_categorized_messages(items)

if __name__ == "__main__":
    main()
