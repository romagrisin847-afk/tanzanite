import os
import re
import json
import time
import requests
from bs4 import BeautifulSoup

TOPIC_URL = "https://4pda.to/forum/index.php?showtopic=1107394"
BLACKLIST_AUTHORS = ["anotherside551"]

# True = полностью не спавнить прошивки от @anotherside551
# False = спавнить их, но с красным варном
BLOCK_UNSAFE = True

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7"
}

COOKIES = {}
if os.getenv("FORUM_MEMBER_ID") and os.getenv("FORUM_PASS_HASH"):
    COOKIES = {
        "member_id": os.getenv("FORUM_MEMBER_ID"),
        "pass_hash": os.getenv("FORUM_PASS_HASH")
    }

def fetch_soup(url):
    resp = requests.get(url, headers=HEADERS, cookies=COOKIES, timeout=25)
    resp.raise_for_status()
    resp.encoding = "windows-1251"
    return BeautifulSoup(resp.text, "html.parser")

def contains_blacklisted(text):
    if not text:
        return False
    low = text.lower()
    return any(bad.lower() in low for bad in BLACKLIST_AUTHORS)

def inspect_post(post_url):
    match = re.search(r"(?:p|pid)=(\d+)", post_url)
    if not match:
        return None, False
    pid = match.group(1)
    try:
        soup = fetch_soup(post_url)
        post_block = soup.find(attrs={"data-post": pid}) or soup.find(id=f"pb-{pid}")
        if post_block:
            author_el = post_block.select_one(".normalname a, .post-author a, span.normalname")
            author = author_el.get_text(strip=True) if author_el else None
            post_text = post_block.get_text(" ", strip=True)
            is_unsafe = contains_blacklisted(author) or contains_blacklisted(post_text)
            return author, is_unsafe
    except Exception:
        pass
    return None, False
def parse_header():
    soup = fetch_soup(TOPIC_URL)
    first_post = soup.select_one(".postcolor, .post-body")
    if not first_post:
        raise RuntimeError("Не удалось найти тело шапки темы.")

    items = []
    seen_urls = set()

    spoilers = first_post.select(".post-block.spoil")
    for spoil in spoilers:
        title_el = spoil.select_one(".block-title")
        body_el = spoil.select_one(".block-body")
        if not title_el or not body_el:
            continue

        spoil_title = title_el.get_text(" ", strip=True)
        category = "Разное"
        if any(r in spoil_title for r in ["Global", "Russia", "Europe", "EEA", "Taiwan", "Turkey", "Indonesia", "Официальные"]):
            category = "Официальные"
        elif "Локализованные" in spoil_title:
            category = "Локализованные"
        elif "Неофициальные" in spoil_title:
            category = "Неофициальные"
        elif "Портированные" in spoil_title:
            category = "Портированные"
        elif "Инструкции" in spoil_title:
            category = "Инструкции"
        elif "Рекавери" in spoil_title or "Ядра" in spoil_title:
            category = "Рекавери / Ядра"
        elif "Скриншоты" in spoil_title or spoil_title.strip() == "Прошивки":
            continue

        for a in body_el.find_all("a", href=True):
            if a.find_parent(class_="spoil") != spoil:
                continue

            href = a["href"].strip()
            text = a.get_text(" ", strip=True)
            if not text or len(text) < 2 or href.startswith("#") or "javascript:" in href:
                continue
            if href in seen_urls:
                continue
            seen_urls.add(href)

            parent_line = a.parent.get_text(" ", strip=True) if a.parent else text
            is_unsafe = contains_blacklisted(text) or contains_blacklisted(parent_line)

            is_4pda = "4pda.to" in href or "4pda.ru" in href
            need_reg = is_4pda and ("dl/post/" in href or "act=findpost" in href or "view=findpost" in href)
            subtag = spoil_title.replace("Спойлер", "").strip(" ()+-")
            author = None

            if is_4pda and category in ["Инструкции", "Неофициальные", "Локализованные", "Портированные", "Рекавери / Ядра"]:
                post_author, post_unsafe = inspect_post(href)
                if category == "Инструкции":
                    author = post_author
                if post_unsafe:
                    is_unsafe = True
                time.sleep(0.35)

            if is_unsafe and BLOCK_UNSAFE:
                print(f"[BLOCKED] Пропущена запись: {text}")
                continue

            items.append({
                "title": text,
                "category": category,
                "subtag": subtag,
                "url": href,
                "is4pda": is_4pda,
                "needReg": need_reg,
                "author": author,
                "unsafe": is_unsafe
            })

    if len(items) < 5:
        raise RuntimeError("Собрано слишком мало ссылок — отменяем перезапись базы.")

    with open("firmwares.json", "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    print(f"Успешно сохранено записей: {len(items)}")

if __name__ == "__main__":
    parse_header()
