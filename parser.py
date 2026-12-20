import os
import re
import json
import time
from urllib.parse import urljoin
from bs4 import BeautifulSoup

# Пытаемся использовать curl_cffi для обхода Cloudflare/TLS 4PDA
try:
    from curl_cffi import requests as curl_requests
    USE_CURL_CFFI = True
except Exception:
    import requests as curl_requests
    USE_CURL_CFFI = False

TOPIC_URL = "https://4pda.to/forum/index.php?showtopic=1107394"
BLACKLIST_AUTHORS = ["anotherside551"]
BLOCK_UNSAFE = True
MAX_POSTS = 45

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

def fetch_html(url):
    print(f"GET {url}")
    if USE_CURL_CFFI:
        session = curl_requests.Session(impersonate="chrome")
        resp = session.get(url, headers=HEADERS, cookies=COOKIES, timeout=35)
    else:
        resp = curl_requests.get(url, headers=HEADERS, cookies=COOKIES, timeout=35)

    print(f" -> HTTP {resp.status_code}")
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code} для {url}")

    # 4PDA отдаёт windows-1251
    try:
        resp.encoding = "windows-1251"
        text = resp.text
    except Exception:
        text = resp.content.decode("windows-1251", errors="replace")
    return BeautifulSoup(text, "html.parser")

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

def normalize_url(href):
    if not href:
        return ""
    href = href.strip()
    if href.startswith("//"):
        return "https:" + href
    if href.startswith("/"):
        return "https://4pda.to" + href
    if not href.startswith("http"):
        return urljoin("https://4pda.to/forum/", href)
    return href

def extract_spoilers(container):
    result = {}
    for sp in container.select(".sp-wrap, .spoil, .post-block.spoil"):
        head = sp.select_one(".sp-head, .block-title")
        body = sp.select_one(".sp-body, .block-body")
        if not head or not body:
            continue
        raw_title = head.get_text(" ", strip=True)
        clean_title = re.sub(r"Спойлер\s*\([+-]\)", "", raw_title).strip(" ()+-").lower()
        if clean_title:
            result[clean_title] = body
    return result

def clean_text(text):
    if not text:
        return ""
    lines = [line.strip() for line in text.splitlines()]
    lines = [l for l in lines if l]
    return "\n".join(lines).strip()

def inspect_post(url):
    try:
        soup = fetch_html(url)
    except Exception as e:
        print(f"[post error] {url}: {e}")
        return None

    # Ищем нужный пост по ID из URL/якоря
    pid = ""
    m = re.search(r"(?:entry|pid=|p=)(\d+)", url)
    if m:
        pid = m.group(1)

    post = None
    if pid:
        post = (
            soup.find(id=f"entry{pid}")
            or soup.find(attrs={"data-post": pid})
            or soup.find(id=f"pb-{pid}")
        )
    if not post:
        post = soup.select_one("div[id^='entry']") or soup.select_one(".post_body") or soup.select_one(".postcolor")

    if not post:
        return None

    if not pid and post.get("id"):
        pid = re.sub(r"\D", "", post.get("id"))

    # Автор — строго реальный ник (normalname), без "Куратор темы"
    author = None
    author_el = post.select_one(".normalname a, .normalname, .post-author a")
    if author_el:
        a_text = author_el.get_text(strip=True)
        if a_text and len(a_text) <= 40 and a_text.lower() not in ("куратор темы", "модератор"):
            author = a_text

    full_text = clean_text(post.get_text("\n", strip=True))
    if contains_blacklisted(author) or contains_blacklisted(full_text):
        if BLOCK_UNSAFE:
            print(f"[BLOCKED] {url}")
            return None

    spoilers = extract_spoilers(post)

    # Заголовок: первая осмысленная строка в посте (например "PixelOS 17.0 | GMS | UNOFFICIAL | Android 17 QPR0")
    title = ""
    for line in full_text.splitlines():
        low = line.lower()
        if not line or low.startswith(("спойлер", "обновлено", "updated", "сообщение")):
            continue
        if len(line) >= 5:
            title = line[:120]
            break
    if not title:
        title = f"Прошивка #{pid}" if pid else "Запись tanzanite"

    updated = ""
    m_upd = re.search(r"(?:Updated|Обновлено)[:\s]*([0-9./-]{6,12})", full_text, re.I)
    if m_upd:
        updated = m_upd.group(1)

    android = ""
    m_and = re.search(r"Android\s*([0-9]+(?:\s*QPR\d+)?)", full_text, re.I)
    if m_and:
        android = f"Android {m_and.group(1)}"

    changes = ""
    for key in ("изменения", "changelog", "что нового"):
        if key in spoilers:
            changes = clean_text(spoilers[key].get_text("\n", strip=True))
            break

    extra = ""
    for key in ("дополнение", "примечание", "важно"):
        if key in spoilers:
            extra = clean_text(spoilers[key].get_text("\n", strip=True))
            break

    install_guide = ""
    for key in ("инструкция по установке", "инструкция", "установка"):
        if key in spoilers:
            install_guide = clean_text(spoilers[key].get_text("\n", strip=True))
            break

    download_url = url
    for key in ("скачать прошивку", "скачать", "download"):
        if key in spoilers:
            a = spoilers[key].find("a", href=True)
            if a:
                download_url = normalize_url(a["href"])
                break

    screenshots = []
    for key in ("скриншоты", "screenshots"):
        if key in spoilers:
            for img in spoilers[key].find_all("img", src=True):
                src = normalize_url(img["src"])
                if src and src not in screenshots:
                    screenshots.append(src)
            # также ссылки на полноразмерные изображения
            for a in spoilers[key].find_all("a", href=True):
                href = normalize_url(a["href"])
                if any(ext in href.lower() for ext in (".jpg", ".jpeg", ".png", ".webp")):
                    if href not in screenshots:
                        screenshots.append(href)
            break

    logo = ""
    for key in ("логотип", "logo"):
        if key in spoilers:
            img = spoilers[key].find("img", src=True)
            if img:
                logo = normalize_url(img["src"])
            break

    # Категория
    low_all = (title + " " + full_text).lower()
    category = "Неофициальные"
    if ("инструкция" in low_all or "гайд" in low_all) and any(w in low_all for w in ("root", "magisk", "apatch", "kernelsu", "прошивк")):
        if "root" in low_all or "magisk" in low_all or "apatch" in low_all or "kernelsu" in low_all:
            category = "Инструкции"
    if any(w in low_all for w in ("orangefox", "twrp", "recovery", "рекавери")):
        category = "Рекавери / Ядра"
    elif "официальн" in low_all or "official" in low_all:
        category = "Официальные"
    elif "портирован" in low_all or "port" in low_all:
        category = "Портированные"
    elif "локализован" in low_all:
        category = "Локализованные"

    slug = slugify(title, pid)
    doc_file = f"docs/{slug}.md"

    doc_lines = [f"# {title}", ""]
    if author:
        doc_lines.append(f"**Автор:** {author}")
    if updated:
        doc_lines.append(f"**Обновлено:** {updated}")
    doc_lines.append("")
    if extra:
        doc_lines += ["## Дополнение", "", extra, ""]
    if changes:
        doc_lines += ["## Изменения", "", changes, ""]
    if install_guide:
        doc_lines += ["## Инструкция по установке", "", install_guide, ""]
    if download_url:
        doc_lines += ["## Ссылка на скачивание", "", download_url, ""]

    with open(doc_file, "w", encoding="utf-8") as f:
        f.write("\n".join(doc_lines))

    desc = ""
    if extra:
        desc = extra
    elif changes:
        desc = changes.splitlines()[0]

    return {
        "id": f"post-{pid}" if pid else slug,
        "slug": slug,
        "title": title,
        "category": category,
        "subtag": android or category,
        "android": android,
        "author": author,  # None, если ника нет
        "updated": updated,
        "url": url,
        "download_url": download_url,
        "is4pda": "4pda.to" in url or "4pda.ru" in url,
        "needReg": "4pda.to" in url or "4pda.ru" in url,
        "unsafe": False,
        "description": desc,
        "changes": changes,
        "install_guide": install_guide,
        "screenshots": screenshots,
        "logo": logo,
        "doc_file": doc_file,
        "doc_html_url": f"docs/{slug}.html"
    }

def parse_header_links():
    soup = fetch_html(TOPIC_URL)
    first_post = soup.select_one(".post_body, .postcolor, .post-body, div[id^='entry']")
    if not first_post:
        raise RuntimeError("Не найдена шапка темы")

    spoilers = extract_spoilers(first_post)
    links = []
    seen = set()

    def add_links_from_container(container, fallback_cat):
        if not container:
            return
        for a in container.find_all("a", href=True):
            href = normalize_url(a["href"])
            text = a.get_text(" ", strip=True)
            if not text or len(text) < 2:
                continue
            if href.startswith("#") or "javascript:" in href:
                continue
            if any(x in href for x in ("showuser=", "act=login", "act=reg", "rules")):
                continue
            if href in seen:
                continue
            seen.add(href)
            links.append((text, href, fallback_cat))
            if len(links) >= MAX_POSTS:
                return

    # Сначала ищем целевые спойлеры
    for title, body in spoilers.items():
        if any(skip in title for skip in ("важная информация", "драйверы", "скриншоты", "опрос")):
            continue

        cat = "Неофициальные"
        if "инструкции" in title or "гайд" in title:
            cat = "Инструкции"
        elif "рекавери" in title or "ядра" in title:
            cat = "Рекавери / Ядра"
        elif "официальные" in title or any(x in title for x in ("global", "russia", "europe", "eea", "taiwan", "turkey", "indonesia")):
            cat = "Официальные"
        elif "локализованные" in title:
            cat = "Локализованные"
        elif "неофициальные" in title:
            cat = "Неофициальные"
        elif "портированные" in title:
            cat = "Портированные"
        elif "разное" in title:
            cat = "Разное"

        add_links_from_container(body, cat)

    # Если в спойлерах ничего не нашли — берём все ссылки из шапки
    if not links:
        add_links_from_container(first_post, "Неофициальные")

    return links

def main():
    print("Старт парсинга 4PDA...")
    links = parse_header_links()
    print(f"Найдено ссылок в шапке: {len(links)}")

    items = []
    seen_slugs = set()

    for text, href, fallback_cat in links:
        is_post_link = ("4pda.to" in href or "4pda.ru" in href) and any(x in href for x in ("entry", "findpost", "pid=", "p=", "st="))
        if is_post_link:
            item = inspect_post(href)
            if item:
                # Если категория получилась "Неофициальные", но из шапки явно другая — уточняем
                if fallback_cat and fallback_cat != "Разное" and item["category"] == "Неофициальные":
                    if fallback_cat in ("Инструкции", "Рекавери / Ядра", "Официальные", "Локализованные", "Портированные"):
                        item["category"] = fallback_cat
                if item["slug"] in seen_slugs:
                    continue
                seen_slugs.add(item["slug"])
                items.append(item)
                time.sleep(0.25)
        else:
            slug = slugify(text)
            if slug in seen_slugs:
                continue
            seen_slugs.add(slug)

            # Пытаемся вытащить ник автора из текста/ссылки, если он есть как @nick
            m_auth = re.search(r"@([A-Za-z0-9_]{3,32})", text)
            author = m_auth.group(1) if m_auth else None

            android = ""
            m_and = re.search(r"Android\s*([0-9]+(?:\s*QPR\d+)?)", text, re.I)
            if m_and:
                android = f"Android {m_and.group(1)}"

            doc_file = f"docs/{slug}.md"
            with open(doc_file, "w", encoding="utf-8") as f:
                f.write(f"# {text}\n\n**Ссылка:** {href}\n")

            items.append({
                "id": slug,
                "slug": slug,
                "title": text,
                "category": fallback_cat or "Неофициальные",
                "subtag": android or (fallback_cat or ""),
                "android": android,
                "author": author,  # только реальный ник, иначе None
                "updated": "",
                "url": href,
                "download_url": href,
                "is4pda": "4pda.to" in href or "4pda.ru" in href,
                "needReg": "4pda.to" in href or "4pda.ru" in href,
                "unsafe": False,
                "description": text,
                "changes": "",
                "install_guide": "",
                "screenshots": [],
                "logo": "",
                "doc_file": doc_file,
                "doc_html_url": f"docs/{slug}.html"
            })

    with open("firmwares.json", "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    print(f"Сохранено записей: {len(items)}")

if __name__ == "__main__":
    main()
