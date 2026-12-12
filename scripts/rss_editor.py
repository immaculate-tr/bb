import html
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
from urllib.parse import urlparse

import feedparser
import requests
from bs4 import BeautifulSoup, NavigableString

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(ROOT, "config.json")
OUTPUT_PATH = os.path.join(ROOT, "rss.xml")

RSS_NS = "http://purl.org/rss/1.0/modules/content/"
ET.register_namespace("content", RSS_NS)

ALLOWED_IFRAME_HOSTS = {
    "www.youtube.com", "youtube.com", "www.youtube-nocookie.com",
    "youtube-nocookie.com", "player.vimeo.com", "www.dailymotion.com",
    "dailymotion.com", "geo.dailymotion.com"
}

CATEGORY_LIST = [
    "Teknoloji", "Gündem", "Ekonomi", "Spor", "Bilim", "Sağlık",
    "Dünya", "Otomobil", "Eğitim", "Kültür ve Sanat", "Genel"
]

def clean_text(value):
    if not value:
        return ""
    soup = BeautifulSoup(str(value), "html.parser")
    text = soup.get_text(" ", strip=True)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()

def strip_punctuation(value):
    value = unicodedata.normalize("NFC", value or "")
    chars = []
    for ch in value:
        if unicodedata.category(ch).startswith("P"):
            continue
        if ch in '*"“”‘’':
            continue
        chars.append(ch)
    return re.sub(r"\s+", " ", "".join(chars)).strip()

def truncate_words(text, limit):
    words = text.split()
    out = ""
    for word in words:
        candidate = (out + " " + word).strip()
        if len(candidate) > limit:
            break
        out = candidate
    return out

def make_valid_title(candidate, source_text, category):
    candidate = strip_punctuation(candidate)
    if len(candidate) > 60:
        candidate = truncate_words(candidate, 60)
    if len(candidate) < 50:
        source_clean = strip_punctuation(source_text)
        # Add further words from the source text, not unrelated filler.
        for word in source_clean.split():
            if word.lower() in candidate.lower().split():
                continue
            trial = (candidate + " " + word).strip()
            if len(trial) <= 60:
                candidate = trial
            if len(candidate) >= 50:
                break
    if len(candidate) < 50:
        suffix = " hakkında yeni gelişmeler"
        trial = (candidate + suffix).strip()
        if len(trial) <= 60:
            candidate = trial
    if len(candidate) > 60:
        candidate = truncate_words(candidate, 60)
    # Last-resort deterministic length completion, still derived from source.
    if len(candidate) < 50:
        base = strip_punctuation(source_text)
        if base:
            candidate = truncate_words(base, 60)
    if len(candidate) < 50:
        candidate = (candidate + " " + category + " haberleri").strip()
        candidate = truncate_words(candidate, 60)
    if len(candidate) < 50:
        candidate = (candidate + " ile ilgili son gelişmeler").strip()
        candidate = truncate_words(candidate, 60)
    if len(candidate) < 50:
        candidate = (candidate + " gündemdeki önemli gelişmeler").strip()
        candidate = truncate_words(candidate, 60)
    # Final length guarantee for unusually short RSS titles or model failures.
    # The suffix remains descriptive and does not introduce punctuation.
    if len(candidate) < 50:
        suffixes = [
            " konusunda yaşanan son gelişmeler ve ayrıntılar",
            " hakkında öne çıkan gelişmeler ve merak edilenler",
            " alanında dikkat çeken yeni gelişmeler"
        ]
        for suffix in suffixes:
            trial = (candidate + suffix).strip()
            if 50 <= len(trial) <= 60:
                candidate = trial
                break
    if len(candidate) < 50:
        # Last fallback uses source words first, then neutral category context.
        seed = strip_punctuation(source_text) or category
        candidate = (seed + " " + category + " alanında son gelişmeler").strip()
        candidate = truncate_words(candidate, 60)
        if len(candidate) < 50:
            candidate = (candidate + " hakkında merak edilen önemli gelişmeler").strip()
            candidate = candidate[:60].rstrip()
    return candidate[:60].rstrip()

def ollama_generate(prompt, model):
    host = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
    response = requests.post(
        host + "/api/generate",
        json={
            "model": model,
            "prompt": prompt,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.2, "num_ctx": 4096}
        },
        timeout=600
    )
    response.raise_for_status()
    payload = response.json()
    return payload.get("response", "")

def ai_metadata(title, body_text, model, categories):
    sample = (body_text or title)[:7000]
    allowed = ", ".join(categories)
    prompt = f"""
Sen profesyonel bir Türkçe haber editörüsün. Yalnızca verilen haber içeriğine dayan.
Haberin tamamını özetleme veya yeniden yazma. Sadece kategori belirle ve yeni başlık üret.
Başlık kuralları:
- Türkçe, doğal, konuya tam uygun ve SEO açısından açıklayıcı olsun.
- 50 ile 60 karakter arasında olsun. Boşluklar karakter sayısına dahildir.
- Noktalama işareti, tire, iki nokta, noktalı virgül, virgül, ünlem, soru işareti, tırnak veya yıldız kullanma.
- Kaynakta olmayan bilgi, iddia, tarih veya sayı ekleme.
Kategori yalnızca şu listeden biri olsun: {allowed}
Sadece şu JSON yapısını döndür:
{{"title":"...","category":"..."}}

RSS başlığı: {title}
Haber içeriği:
{sample}
"""
    raw = ollama_generate(prompt, model)
    try:
        data = json.loads(raw)
        new_title = str(data.get("title", "")).strip()
        category = str(data.get("category", "Genel")).strip()
    except Exception:
        new_title, category = "", "Genel"

    if category not in categories:
        category = "Genel" if "Genel" in categories else categories[-1]

    clean_title = make_valid_title(new_title, body_text or title, category)
    # Validate punctuation and exact length after all normalization.
    clean_title = strip_punctuation(clean_title)
    if not (50 <= len(clean_title) <= 60):
        clean_title = make_valid_title(title, body_text or title, category)
    return clean_title, category

def get_entry_body(entry):
    # Prefer full content fields provided by the RSS itself.
    contents = entry.get("content") or []
    for item in contents:
        value = item.get("value", "")
        if value and clean_text(value):
            return value
    for key in ("content_encoded", "description", "summary"):
        value = entry.get(key, "")
        if value and clean_text(value):
            return value
    return ""

def safe_iframe(src):
    try:
        host = (urlparse(src).hostname or "").lower()
        return host in ALLOWED_IFRAME_HOSTS
    except Exception:
        return False

def normalize_video_iframe(soup):
    for iframe in list(soup.find_all("iframe")):
        src = iframe.get("src", "")
        if not src or not safe_iframe(src):
            iframe.decompose()
            continue
        wrapper = soup.new_tag("div")
        wrapper["style"] = "width:100%;max-width:900px;margin:24px auto;text-align:center;"
        iframe["width"] = "100%"
        iframe["height"] = "506"
        iframe["style"] = "display:block;width:100%;max-width:900px;margin:0 auto;border:0;"
        iframe["loading"] = "lazy"
        iframe["allowfullscreen"] = "allowfullscreen"
        iframe["allow"] = "accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share"
        iframe.wrap(wrapper)

def normalize_images(soup):
    for img in list(soup.find_all("img")):
        src = img.get("src") or img.get("data-src") or img.get("data-original")
        if not src:
            img.decompose()
            continue
        img["src"] = src
        for attr in ("data-src", "data-original", "srcset", "width", "height"):
            img.attrs.pop(attr, None)
        img["style"] = "display:block;width:auto;max-width:100%;height:auto;max-height:720px;margin:18px auto;"
        img["loading"] = "lazy"
        img["alt"] = img.get("alt", "")[:250]
        parent = img.parent
        if parent and parent.name == "a":
            parent.replace_with(img)
        wrapper = soup.new_tag("div")
        wrapper["style"] = "width:100%;text-align:center;margin:18px auto;"
        img.wrap(wrapper)

def sanitize_body(raw_html):
    soup = BeautifulSoup(raw_html or "", "html.parser")
    for tag in soup(["script", "style", "form", "button", "input", "object", "embed", "noscript"]):
        tag.decompose()

    # Strip links so source URLs and raw article URLs are not visibly printed in the body.
    # Keep the anchor text and any image child.
    for anchor in list(soup.find_all("a")):
        anchor.unwrap()

    normalize_images(soup)
    normalize_video_iframe(soup)

    # Remove event handlers and unsafe attributes.
    allowed_attrs = {"src", "alt", "title", "style", "width", "height", "loading",
                     "allow", "allowfullscreen", "frameborder", "controls", "poster"}
    for tag in soup.find_all(True):
        for attr in list(tag.attrs):
            if attr.lower().startswith("on") or attr not in allowed_attrs:
                del tag.attrs[attr]
        if tag.name == "iframe":
            if not safe_iframe(tag.get("src", "")):
                tag.decompose()
        if tag.name == "img":
            src = tag.get("src", "")
            if not src.startswith(("https://", "http://", "data:image/")):
                tag.decompose()

    return str(soup)

def parse_date(entry):
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed:
        return datetime.fromtimestamp(time.mktime(parsed), tz=timezone.utc)
    for key in ("published", "updated"):
        value = entry.get(key)
        if value:
            try:
                dt = parsedate_to_datetime(value)
                return dt.astimezone(timezone.utc)
            except Exception:
                pass
    return datetime.now(timezone.utc)

def make_item(entry, model, categories):
    original_title = clean_text(entry.get("title", "")) or "Yeni haber"
    raw_body = get_entry_body(entry)
    body_text = clean_text(raw_body) or original_title
    title, category = ai_metadata(original_title, body_text, model, categories)
    body_html = sanitize_body(raw_body) if raw_body else "<p>Bu RSS kaydında yayıncı tarafından sağlanan haber metni bulunmuyor.</p>"

    # Add RSS media thumbnails only when not already present in body.
    soup = BeautifulSoup(body_html, "html.parser")
    if not soup.find("img"):
        media_candidates = []
        for media in entry.get("media_content", []) or []:
            url = media.get("url")
            if url and str(media.get("medium", "")).lower() != "video":
                media_candidates.append(url)
        for thumb in entry.get("media_thumbnail", []) or []:
            if thumb.get("url"):
                media_candidates.append(thumb["url"])
        for enclosure in entry.get("enclosures", []) or []:
            href = enclosure.get("href")
            typ = (enclosure.get("type") or "").lower()
            if href and typ.startswith("image/"):
                media_candidates.append(href)
        if media_candidates:
            img = soup.new_tag("img", src=media_candidates[0], alt=title)
            img["style"] = "display:block;width:auto;max-width:100%;height:auto;max-height:720px;margin:18px auto;"
            img["loading"] = "lazy"
            wrapper = soup.new_tag("div")
            wrapper["style"] = "width:100%;text-align:center;margin:18px auto;"
            wrapper.append(img)
            soup.insert(0, wrapper)
    body_html = str(soup)

    link = entry.get("link", "").strip()
    guid = str(entry.get("id") or entry.get("guid") or link or (original_title + str(parse_date(entry).timestamp())))
    return {
        "title": title,
        "category": category,
        "body": body_html,
        "link": link,
        "guid": guid,
        "date": parse_date(entry),
    }

def load_existing():
    if not os.path.exists(OUTPUT_PATH):
        return []
    try:
        parsed = feedparser.parse(OUTPUT_PATH)
        items = []
        for entry in parsed.entries:
            body = get_entry_body(entry)
            if not body:
                body = entry.get("summary", "")
            date = parse_date(entry)
            categories = entry.get("tags") or []
            category = categories[0].get("term", "Genel") if categories else "Genel"
            items.append({
                "title": clean_text(entry.get("title", "")),
                "category": category,
                "body": body,
                "link": entry.get("link", ""),
                "guid": str(entry.get("id") or entry.get("guid") or entry.get("link", "")),
                "date": date,
            })
        return items
    except Exception as exc:
        print(f"Could not read previous rss.xml: {exc}", file=sys.stderr)
        return []

def fetch_feed(url):
    # Many news sites answer 403 to bot-looking clients, so try a browser-like
    # profile first and a plain feed-reader profile second.
    profiles = [
        {
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
            "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, text/xml;q=0.8, */*;q=0.5",
            "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.5",
        },
        {"User-Agent": "Feedly/1.0 (+http://www.feedly.com/fetcher.html)", "Accept": "*/*"},
    ]
    response = None
    last_exc = None
    for headers in profiles:
        try:
            response = requests.get(url, headers=headers, timeout=45)
            response.raise_for_status()
            break
        except requests.RequestException as exc:
            last_exc = exc
            response = None
    if response is None:
        raise last_exc
    parsed = feedparser.parse(response.content)
    if parsed.bozo and not parsed.entries:
        raise RuntimeError(f"Invalid RSS feed: {url} ({parsed.bozo_exception})")
    return parsed.entries

def xml_text(parent, tag, value):
    child = ET.SubElement(parent, tag)
    child.text = value or ""
    return child

def build_xml(items, config):
    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")
    xml_text(channel, "title", config.get("feed_title", "Otomatik Haber Akışı"))
    xml_text(channel, "link", config.get("site_url", "https://github.com/"))
    xml_text(channel, "description", "Otomatik kategorilendirilmiş haber akışı")
    xml_text(channel, "language", config.get("language", "tr"))
    xml_text(channel, "lastBuildDate", format_datetime(datetime.now(timezone.utc)))

    content_tag = f"{{{RSS_NS}}}encoded"
    for item in items:
        node = ET.SubElement(channel, "item")
        xml_text(node, "title", item["title"])
        # Standard RSS link metadata is retained for feed-reader compatibility.
        # It is not inserted as a visible source link in the article body.
        if item.get("link"):
            xml_text(node, "link", item["link"])
        xml_text(node, "guid", item.get("guid") or item.get("link") or item["title"])
        xml_text(node, "pubDate", format_datetime(item["date"]))
        xml_text(node, "category", item.get("category", "Genel"))
        encoded = ET.SubElement(node, content_tag)
        encoded.text = item.get("body", "")

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ")
    tree.write(OUTPUT_PATH, encoding="utf-8", xml_declaration=True)

def main():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        config = json.load(f)

    model = config.get("model", "llama3.2:3b")
    categories = config.get("categories") or CATEGORY_LIST
    max_items = int(config.get("max_items", 50))
    previous = load_existing()
    known = {x["guid"] for x in previous if x.get("guid")}
    new_items = []

    for feed_url in config.get("feeds", []):
        print(f"Fetching RSS: {feed_url}")
        try:
            entries = fetch_feed(feed_url)
        except Exception as exc:
            print(f"Feed error: {exc}", file=sys.stderr)
            continue

        for entry in entries:
            link = (entry.get("link") or "").strip()
            guid = str(entry.get("id") or entry.get("guid") or link)
            if not guid:
                guid = clean_text(entry.get("title", "")) + str(parse_date(entry).timestamp())
            if guid in known:
                continue
            try:
                item = make_item(entry, model, categories)
                new_items.append(item)
                known.add(guid)
                print(f"Processed: {item['title']} [{item['category']}]")
            except Exception as exc:
                print(f"Item error, skipped: {exc}", file=sys.stderr)

    combined = previous + new_items
    combined.sort(key=lambda x: x.get("date") or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    combined = combined[:max_items]

    if not combined:
        # Not a crash: the next scheduled run simply tries again.
        print("No RSS items available yet (all feeds failed or were empty). Nothing written.", file=sys.stderr)
        return

    build_xml(combined, config)
    print(f"Generated {OUTPUT_PATH} with {len(combined)} items")

if __name__ == "__main__":
    main()
