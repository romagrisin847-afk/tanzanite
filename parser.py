import os
import re
import json
import time
import hashlib
from urllib.parse import urljoin, urlparse
import requests
from bs4 import BeautifulSoup

TOPIC_URL = "https://4pda.to/forum/index.php?showtopic=1107394"
BLACKLIST_AUTHORS = ["anotherside551"]
BLOCK_UNSAFE = True
MAX_POSTS_TO_INSPECT = 40  # ограничение, чтобы Actions не шёл вечно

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

os.makedirs("docs", exist_ok=True)
os.makedirs("images/screenshots", exist_ok=True)

def fetch_soup(url):
    resp = requests.get(url, headers=HEADERS, cookies=COOKIES, timeout=30)
    print(f"GET {url} -> {resp.status_code}")
    resp.raise_for_status()
    resp.encoding = "windows-1251"
    return BeautifulSoup(resp.text, "html.parser")

def contains_blacklisted(text):
    if not text:
        return False
    low = text.lower()
    return any(bad.lower() in low for bad in BLACKLIST_AUTHORS)

def slugify(text, post_id=""):
    text = (text or "").lower()
    trans = {
        "а":"a","б":"b","в":"v","г":"g","д":"d","е":"e","ё":"e","ж":"zh","з":"z",
        "и":"i","й":"y","к":"k","л":"l","м":"m","н":"n","о":"o","п":"p","р":"r",
        "с":"s","т":"t","у":"u","ф":"f","х":"h","ц":"c","ч":"ch","ш":"sh","щ":"sch",
        "ъ":"","ы":"y","ь":"","э":"e","ю":"yu","я":"ya"
    }
    out = "".join(trans.get(ch, ch) for ch in text)
    out = re.sub(r"[^a-z0-9]+", "-", out).strip("-")
    if post_id:
        out = f"{out}-post{post_id}" if out else f"post-{post_id}"
    return out[:80] or "item"

def extract_spoilers(post_block):
    result = {}
    spoilers = post_block.select(".sp-wrap, .spoil, .post-block.spoil")
    for sp in spoilers:
        head = sp.select_one(".sp-head, .block-title")
        body = sp.select_one(".sp-body, .block-body")
        if not head or not body:
            continue
        title = re.sub(r"Спойлер\s*\([+-]\)", "", head.get_text(" ", strip=True)).strip(" ()")
        result[title.lower()] = body
    return result

def download_screenshot(url, prefix):
    try:
        r = requests.get(url, headers=HEADERS, cookies=COOKIES, timeout=25)
        if r.status_code != 200 or len(r.content) < 1500:
            return None
        ext = ".jpg"
        ct = r.headers.get("Content-Type", "")
        if "png" in ct: ext = ".png"
        elif "webp" in ct: ext = ".webp"
        name = f"{prefix}_{hashlib.md5(url.encode()).hexdigest()[:8]}{ext}"
        path = os.path.join("images", "screenshots", name)
        with open(path, "wb") as f:
            f.write(r.content)
        return f"images/screenshots/{name}"
    except Exception as e:
        print(f"img fail {url}: {e}")
        return None

def inspect_post(url):
    try:
        soup = fetch_soup(url)
    except Exception as e:
        print(f"post fetch error: {e}")
        return None

    post = soup.select_one("div[id^='entry']") or soup.select_one(".post_body") or soup.select_one(".postcolor")
    if not post:
        return None

    # ID поста
    pid = ""
    m = re.search(r"(?:p|pid)=(\d+)", url)
    if m: pid = m.group(1)
    elif post.get("id"):
        pid = re.sub(r"\D", "", post.get("id"))

    author_el = post.select_one(".normalname a, .post-author a, span.normalname")
    author = author_el.get_text(strip=True) if author_el else None

    full_text = post.get_text("\n", strip=True)
    if contains_blacklisted(author) or contains_blacklisted(full_text):
        if BLOCK_UNSAFE:
            print(f"[BLOCKED] {url}")
            return None

    # Заголовок / первая значимая строка
    title = ""
    for line in full_text.splitlines():
        line = line.strip()
        if not line or line.lower().startswith(("спойлер", "обновлено", "updated")):
            continue
        if len(line) > 4:
            title = line
            break
    if not title:
        title = "Прошивка tanzanite"

    updated = ""
    m_upd = re.search(r"(?:Updated|Обновлено)[:\s]*([0-9./-]{6,12})", full_text, re.I)
    if m_upd:
        updated = m_upd.group(1)

    android = ""
    m_and = re.search(r"Android\s*([0-9]+(?:\s*QPR\d)?)", full_text, re.I)
    if m_and:
        android = f"Android {m_and.group(1)}"

    spoilers = extract_spoilers(post)

    changes = ""
    for key in ["изменения", "changelog", "что нового"]:
        if key in spoilers:
            changes = spoilers[key].get_text("\n", strip=True)
            break

    install_guide = ""
    for key in ["инструкция по установке", "инструкция", "установка"]:
        if key in spoilers:
            install_guide = spoilers[key].get_text("\n", strip=True)
            break

    download_url = url
    for key in ["скачать прошивку", "скачать", "download"]:
        if key in spoilers:
            a = spoilers[key].find("a", href=True)
            if a:
                download_url = urljoin(url, a["href"])
                break

    screenshots = []
    for key in ["скриншоты", "screenshots"]:
        if key in spoilers:
            for img in spoilers[key].find_all("img", src=True):
                src = urljoin("https://4pda.to", img["src"])
                local = download_screenshot(src, f"post{pid or 'x'}")
                if local:
                    screenshots.append(local)
            break

    # Логотип
    logo = ""
    for key in ["логотип", "logo"]:
        if key in spoilers:
            img = spoilers[key].find("img", src=True)
            if img:
                local = download_screenshot(urljoin("https://4pda.to", img["src"]), f"logo{pid or 'x'}")
                if local:
                    logo = local
            break

    # Категория
    low = full_text.lower()
    category = "Неофициальные"
    if "инструкция" in low and ("root" in low or "magisk" in low) and "прошивка" not in title.lower():
        category = "Инструкции"
    elif "recovery" in low or "рекавери" in low or "orangefox" in low or "twrp" in low:
        category = "Рекавери / Ядра"
    elif "официальн" in low or "official" in low:
        category = "Официальные"
    elif "портирован" in low:
        category = "Портированные"
    elif "локализован" in low:
        category = "Локализованные"

    slug = slugify(title, pid)
    doc_file = f"docs/{slug}.md"
    with open(doc_file, "w", encoding="utf-8") as f:
        f.write(f"# {title}\n\n")
        if updated:
            f.write(f"**Обновлено:** {updated}\n\n")
        if changes:
            f.write("## Изменения\n\n" + changes + "\n\n")
        if install_guide:
            f.write("## Инструкция по установке\n\n" + install_guide + "\n")

    return {
        "id": f"post-{pid}" if pid else slug,
        "slug": slug,
        "title": title,
        "category": category,
        "subtag": android or category,
        "android": android,
        "author": author,
        "updated": updated,
        "url": url,
        "download_url": download_url,
        "is4pda": "4pda.to" in url or "4pda.ru" in url,
        "needReg": True,
        "unsafe": False,
        "description": title,
        "changes": changes,
        "install_guide": install_guide,
        "screenshots": screenshots,
        "logo": logo,
        "doc_file": doc_file,
        "doc_html_url": f"docs/{slug}.html"
    }

def parse_header_links():
    soup = fetch_soup(TOPIC_URL)
    first_post = soup.select_one(".post_body, .postcolor, .post-body, div[id^='entry']")
    if not first_post:
        raise RuntimeError("Не найдена шапка темы")

    links = []
    seen = set()
    for a in first_post.find_all("a", href=True):
        href = urljoin("https://4pda.to", a["href"].strip())
        text = a.get_text(" ", strip=True)
        if not text or len(text) < 3:
            continue
        if href.startswith("#") or "javascript:" in href:
            continue
        if any(x in href for x in ["showuser=", "act=login", "act=reg", "rules"]):
            continue
        if href in seen:
            continue
        seen.add(href)
        links.append((text, href))
        if len(links) >= MAX_POSTS_TO_INSPECT:
            break
    return links

def main():
    print("Старт парсинга шапки 4PDA...")
    links = parse_header_links()
    print(f"Найдено ссылок в шапке: {len(links)}")

    items = []
    seen_slugs = set()

    for text, href in links:
        if "4pda.to" in href and ("entry" in href or "findpost" in href or "p=" in href):
            item = inspect_post(href)
            if item:
                if item["slug"] in seen_slugs:
                    continue
                seen_slugs.add(item["slug"])
                items.append(item)
                time.sleep(0.3)
        else:
            slug = slugify(text)
            if slug in seen_slugs:
                continue
            seen_slugs.add(slug)
            items.append({
                "id": slug,
                "slug": slug,
                "title": text,
                "category": "Неофициальные",
                "subtag": "",
                "android": "",
                "author": None,
                "updated": "",
                "url": href,
                "download_url": href,
                "is4pda": "4pda.to" in href,
                "needReg": "4pda.to" in href,
                "unsafe": False,
                "description": text,
                "changes": "",
                "install_guide": "",
                "screenshots": [],
                "logo": "",
                "doc_file": f"docs/{slug}.md"
            })

    if not items:
        if os.path.exists("firmwares.json"):
            print("Новых записей нет, оставляем прежний firmwares.json")
            return
        raise RuntimeError("Не удалось собрать ни одной записи")

    with open("firmwares.json", "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    print(f"Готово! Записей: {len(items)}")

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"[ERROR] {e}")
        if not os.path.exists("firmwares.json"):
            raise
