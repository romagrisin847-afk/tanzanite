import os
import re
import json
import time
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

TOPIC_URL = "https://4pda.to/forum/index.php?showtopic=1107394"
BLACKLIST_AUTHORS = ["anotherside551"]
BLOCK_UNSAFE = True

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": TOPIC_URL,
}

COOKIES = {}
if os.getenv("FORUM_MEMBER_ID") and os.getenv("FORUM_PASS_HASH"):
    COOKIES = {
        "member_id": os.getenv("FORUM_MEMBER_ID"),
        "pass_hash": os.getenv("FORUM_PASS_HASH"),
    }

def fetch_soup(url):
    resp = requests.get(url, headers=HEADERS, cookies=COOKIES, timeout=30)
    print(f"GET {url} -> HTTP {resp.status_code}")
    resp.raise_for_status()
    resp.encoding = "windows-1251"
    return BeautifulSoup(resp.text, "html.parser")

def contains_blacklisted(text):
    if not text:
        return False
    low = text.lower()
    return any(bad.lower() in low for bad in BLACKLIST_AUTHORS)

def get_spoiler_titles(link, first_post):
    titles = []
    for parent in link.parents:
        if parent == first_post:
            break
        classes = parent.get("class") or []
        is_spoiler = ("sp-wrap" in classes) or ("spoil" in classes)
        if is_spoiler:
            head = parent.select_one(".sp-head, .block-title")
            if head:
                titles.append(head.get_text(" ", strip=True))
    titles.reverse()
    return titles

def inspect_post(post_url):
    match = re.search(r"(?:p|pid)=(\d+)", post_url)
    if not match:
        return None, False
    pid = match.group(1)
    try:
        soup = fetch_soup(post_url)
        post_block = (
            soup.find(attrs={"data-post": pid})
            or soup.find(id=f"pb-{pid}")
            or soup.find(id=f"entry{pid}")
            or soup.find(attrs={"name": f"entry{pid}"})
        )
        if post_block:
            author_el = post_block.select_one(".normalname a, .post-author a, span.normalname")
            author = author_el.get_text(strip=True) if author_el else None
            post_text = post_block.get_text(" ", strip=True)
            is_unsafe = contains_blacklisted(author) or contains_blacklisted(post_text)
            return author, is_unsafe
    except Exception as e:
        print(f"inspect_post error: {e}")
    return None, False

def parse_header():
    soup = fetch_soup(TOPIC_URL)
    first_post = (
        soup.select_one(".post_body")
        or soup.select_one(".postcolor")
        or soup.select_one(".post-body")
        or soup.select_one("div[id^='entry']")
    )
    if not first_post:
        raise RuntimeError("Не удалось найти тело шапки темы. Возможно, 4PDA не пустил GitHub.")

    items = []
    seen_urls = set()

    links = first_post.find_all("a", href=True)
    print(f"Найдено ссылок в шапке: {len(links)}")

    for a in links:
        href = a["href"].strip()
        text = a.get_text(" ", strip=True)
        if not text or len(text) < 2 or href.startswith("#") or "javascript:" in href:
            continue
        if any(bad in href for bad in ["showuser=", "act=login", "act=reg", "rules"]):
            continue

        href = urljoin("https://4pda.to", href)
        if href in seen_urls:
            continue

        spoiler_titles = get_spoiler_titles(a, first_post)
        all_titles = " ".join(spoiler_titles).lower()

        if any(skip in all_titles for skip in ["важная информация", "драйверы", "скриншоты", "опрос"]):
            continue

        category = None
        if "инструкции" in all_titles or "гайд" in all_titles:
            category = "Инструкции"
        elif "рекавери" in all_titles or "ядра" in all_titles:
            category = "Рекавери / Ядра"
        elif "официальные" in all_titles or any(x in all_titles for x in ["global", "russia", "europe", "eea", "taiwan", "turkey", "indonesia"]):
            category = "Официальные"
        elif "локализованные" in all_titles:
            category = "Локализованные"
        elif "неофициальные" in all_titles:
            category = "Неофициальные"
        elif "портированные" in all_titles:
            category = "Портированные"
        elif "прошивки" in all_titles:
            category = "Неофициальные"
        else:
            continue

        seen_urls.add(href)
        parent_line = a.parent.get_text(" ", strip=True) if a.parent else text
        is_unsafe = contains_blacklisted(text) or contains_blacklisted(parent_line)

        is_4pda = "4pda.to" in href or "4pda.ru" in href
        need_reg = is_4pda and (
            "dl/post/" in href or "act=attach" in href or "act=findpost" in href or "view=findpost" in href
        )

        subtag = spoiler_titles[-1] if spoiler_titles else ""
        subtag = re.sub(r"^Спойлер\s*\(\+\)\s*", "", subtag).strip(" ()+-")

        author = None
        if is_4pda and category == "Инструкции":
            post_author, post_unsafe = inspect_post(href)
            author = post_author
            if post_unsafe:
                is_unsafe = True
            time.sleep(0.2)

        if is_unsafe and BLOCK_UNSAFE:
            print(f"[BLOCKED] {text}")
            continue

        items.append({
            "title": text,
            "category": category,
            "subtag": subtag,
            "url": href,
            "is4pda": is_4pda,
            "needReg": need_reg,
            "author": author,
            "unsafe": is_unsafe,
        })

    print(f"Собрано записей: {len(items)}")
    if len(items) == 0:
        raise RuntimeError("Собрано 0 ссылок. Проверь логи: возможно, 4PDA вернул страницу без спойлеров.")

    with open("firmwares.json", "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    print("firmwares.json успешно сохранён")

if __name__ == "__main__":
    parse_header()
