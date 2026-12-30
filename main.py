import os
import re
import json
import time
import feedparser
import requests
from datetime import datetime

# ================= Configuration =================
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

SENT_LINKS_FILE = "sent_links.json"
MAX_HISTORY = 200          # keep last N sent links
MIN_PER_CATEGORY = 5       # target minimum per category
MAX_PER_CATEGORY = 10      # hard cap per category message
MAX_MESSAGE_CHARS = 3900   # Telegram limit is 4096; leave margin
SUMMARY_MAX_CHARS = 150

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

TAG_RULES = {
    "policy":   ["rbi", "sebi", "gst", "budget", "rate cut", "rate hike", "monetary policy"],
    "earnings": ["q1", "q2", "q3", "q4", "profit", "revenue", "earnings", "results"],
    "M&A":      ["acquire", "merger", "takeover", "stake"],
    "tech":     ["ai", "chatgpt", "semiconductor", "chip", "startup"],
}

# ================= Helpers =================
def get_categories(feed_info):
    cats = feed_info.get("category", "general")
    return [cats] if isinstance(cats, str) else list(cats)

def is_excluded(title):
    t = title.lower()
    return any(kw in t for kw in EXCLUDE_KEYWORDS)

def clean_summary(raw):
    if not raw:
        return ""
    text = re.sub(r"<[^>]+>", "", raw)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:SUMMARY_MAX_CHARS]

def get_tags(title):
    t = title.lower()
    return [tag for tag, kws in TAG_RULES.items() if any(k in t for k in kws)]

def load_sent_links():
    try:
        with open(SENT_LINKS_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    except (FileNotFoundError, json.JSONDecodeError):
        return set()

def save_sent_links(links):
    trimmed = list(links)[-MAX_HISTORY:]
    with open(SENT_LINKS_FILE, "w", encoding="utf-8") as f:
        json.dump(trimmed, f)

def group_by_category(items):
    grouped = {}
    for item in items:
        for cat in item["categories"]:
            grouped.setdefault(cat, []).append(item)
    return grouped

# ================= Fetch =================
def parse_feed(feed_info):
    """Parse one feed, return list of entries or [] on failure."""
    try:
        feed = feedparser.parse(feed_info["url"])
    except Exception as e:
        print(f"Feed exception {feed_info['name']}: {e}")
        return []
    print(f"[{feed_info['name']}] status={feed.get('status')} "
          f"bozo={feed.get('bozo')} entries={len(feed.entries)} "
          f"version={feed.get('version')}")
    return feed.entries if feed.entries else []

def fetch_news():
    """
    Pass 1: at least 1 item per feed (guarantees every site+category combo present)
    Pass 2: top up each category up to MIN_PER_CATEGORY
    Pass 3: cap each category at MAX_PER_CATEGORY
    Persistent dedup via sent_links.json.
    """
    all_items = []
    seen_links = load_sent_links()

    def add_entry(entry, feed_info, cats):
        if entry.link in seen_links:
            return False
        if is_excluded(entry.title):
            return False
        seen_links.add(entry.link)
        all_items.append({
            "title": entry.title,
            "link": entry.link,
            "summary": clean_summary(entry.get("summary", "")),
            "source": feed_info["name"],
            "categories": cats,
        })
        return True

    # ---------- Pass 1 ----------
    print("Pass 1: taking at least 1 item per feed...")
    for feed_info in FEEDS_CONFIG:
        cats = get_categories(feed_info)
        entries = parse_feed(feed_info)
        taken = 0
        for entry in entries:
            if taken >= 1:
                break
            if add_entry(entry, feed_info, cats):
                taken += 1
        if taken == 0:
            print(f"No usable new item from {feed_info['name']} (pass 1)")

    # ---------- Pass 2 ----------
    print("Pass 2: topping up categories to minimum...")
    def counts():
        c = {}
        for it in all_items:
            for cat in it["categories"]:
                c[cat] = c.get(cat, 0) + 1
        return c

    for feed_info in FEEDS_CONFIG:
        cats = get_categories(feed_info)
        if all(counts().get(c, 0) >= MIN_PER_CATEGORY for c in cats):
            continue
        entries = parse_feed(feed_info)
        for entry in entries:
            if all(counts().get(c, 0) >= MIN_PER_CATEGORY for c in cats):
                break
            add_entry(entry, feed_info, cats)

    # ---------- Pass 3: cap per category ----------
    grouped = group_by_category(all_items)
    final_items, used = [], set()
    for cat, items in grouped.items():
        for it in items[:MAX_PER_CATEGORY]:
            if it["link"] not in used:
                used.add(it["link"])
                final_items.append(it)

    save_sent_links(seen_links)
    return final_items

# ================= Telegram =================
def send_telegram_message(text):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
        "parse_mode": "Markdown",
        "disable_web_page_preview": True,
    }
    for attempt in range(2):
        try:
            resp = requests.post(url, json=payload, timeout=15)
        except Exception as e:
            print(f"Telegram request error: {e}")
            return False
        if resp.status_code == 200:
            print("Telegram message sent.")
            return True
        if resp.status_code == 429:
            retry = resp.json().get("parameters", {}).get("retry_after", 5)
            print(f"Rate limited, sleeping {retry}s...")
            time.sleep(retry)
            continue
        print(f"Telegram failed: {resp.text}")
        return False
    return False

def build_category_message(cat, items, today):
    header = f"📰 *{cat.upper()} News* ({today}) — {len(items)} items\n\n"
    body = ""
    for i, item in enumerate(items, 1):
        tags = get_tags(item["title"])
        tag_str = f" `[{', '.join(tags)}]`" if tags else ""
        block = f"{i}. *{item['title']}*{tag_str}\n"
        if item["summary"]:
            block += f"   {item['summary']}\n"
        block += f"   [{item['source']}]({item['link']})\n\n"
        if len(header) + len(body) + len(block) > MAX_MESSAGE_CHARS:
            body += f"... ({len(items) - i + 1} more items truncated)\n"
            break
        body += block
    return header + body

def send_categorized_messages(items):
    grouped = group_by_category(items)
    today = datetime.now().strftime("%Y-%m-%d")
    for cat in sorted(grouped.keys()):
        cat_items = sorted(grouped[cat], key=lambda x: x["title"].lower())
        msg = build_category_message(cat, cat_items, today)
        print(f"Sending category: {cat} ({len(cat_items)} items)")
        send_telegram_message(msg)
        time.sleep(1)  # safe gap between category messages

# ================= Main =================
def main():
    if not FEEDS_CONFIG:
        print("No feeds loaded. Exiting.")
        return
    print("Fetching news...")
    items = fetch_news()
    print(f"Total items: {len(items)}")
    if not items:
        print("No new news fetched. Exiting.")
        return
    send_categorized_messages(items)

if __name__ == "__main__":
    main()
