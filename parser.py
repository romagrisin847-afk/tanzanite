import os
import re
import json
import time
import requests
from bs4 import BeautifulSoup

# Используем lofi-версию темы для обхода Cloudflare
TOPIC_URL = "https://4pda.to/forum/lofiversion/index.php?t1107394.html"
BLACKLIST_AUTHORS = ["anotherside551"]
BLOCK_UNSAFE = True

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": "https://4pda.to/forum/index.php?showtopic=1107394",
}

def fetch_soup(url):
    resp = requests.get(url, headers=HEADERS, timeout=30)
    print(f"GET {url} -> HTTP {resp.status_code}")
    resp.raise_for_status()
    resp.encoding = "windows-1251"
    return BeautifulSoup(resp.text, "html.parser")

def contains_blacklisted(text):
    if not text:
        return False
    low = text.lower()
    return any(bad.lower() in low for bad in BLACKLIST_AUTHORS)

def parse_header():
    soup = fetch_soup(TOPIC_URL)

    # В lofi-версии шапка темы обычно находится в первом посте или в блоке с id="entry..."
    first_post = soup.select_one("div[id^='entry']") or soup.select_one(".post_body") or soup.select_one(".postcolor")
    if not first_post:
        raise RuntimeError("Не удалось найти тело шапки темы в lofi-версии.")

    items = []
    seen_urls = set()

    # Ищем все ссылки в шапке
    for a in first_post.find_all("a", href=True):
        href = a["href"].strip()
        text = a.get_text(" ", strip=True)

        if not text or len(text) < 2 or href.startswith("#") or "javascript:" in href:
            continue

        # Пропускаем служебные ссылки
        if any(bad in href for bad in ["showuser=", "act=login", "act=reg", "rules"]):
            continue

        # Преобразуем относительные ссылки в абсолютные
        if href.startswith("/"):
            href = "https://4pda.to" + href
        elif not href.startswith("http"):
            href = "https://4pda.to/forum/" + href

        if href in seen_urls:
            continue

        # Пытаемся определить категорию по тексту ссылки или окружающему контексту
        # В lofi-версии структура спойлеров проще, поэтому ориентируемся на ключевые слова
        category = "Разное"
        parent_text = a.parent.get_text(" ", strip=True).lower() if a.parent else ""

        if any(word in parent_text for word in ["прошивки", "rom", "firmware"]):
            category = "Неофициальные" # Или можно уточнить позже
        if "инструкции" in parent_text or "гайд" in parent_text:
            category = "Инструкции"
        elif "рекавери" in parent_text or "ядра" in parent_text:
            category = "Рекавери / Ядра"
        elif "официальные" in parent_text or any(x in parent_text for x in ["global", "russia", "europe", "eea", "taiwan", "turkey", "indonesia"]):
            category = "Официальные"
        elif "локализованные" in parent_text:
            category = "Локализованные"
        elif "портированные" in parent_text:
            category = "Портированные"

        # Пропускаем явно нерелевантные ссылки
        if category == "Разное" and not any(word in text.lower() for word in ["прошивка", "rom", "recovery", "root", "magisk", "kernel", "android"]):
            continue

        seen_urls.add(href)
        is_unsafe = contains_blacklisted(text) or contains_blacklisted(parent_text)

        is_4pda = "4pda.to" in href or "4pda.ru" in href
        need_reg = is_4pda and ("dl/post/" in href or "act=attach" in href or "act=findpost" in href)

        if is_unsafe and BLOCK_UNSAFE:
            print(f"[BLOCKED] {text}")
            continue

        items.append({
            "title": text,
            "category": category,
            "subtag": "",
            "url": href,
            "is4pda": is_4pda,
            "needReg": need_reg,
            "author": None,
            "unsafe": is_unsafe,
        })

    print(f"Собрано записей: {len(items)}")
    if len(items) == 0:
        # Сохраним HTML для отладки, чтобы понять структуру lofi-версии
        with open("debug_lofi.html", "w", encoding="utf-8") as f:
            f.write(str(soup))
        raise RuntimeError("Собрано 0 ссылок. Проверь debug_lofi.html")

    with open("firmwares.json", "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    print("firmwares.json успешно сохранён")

if __name__ == "__main__":
    parse_header()
