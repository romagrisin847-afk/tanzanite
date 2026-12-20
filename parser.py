import os
import re
import json
import time
import hashlib
from urllib.parse import urljoin, urlparse, parse_qs, unquote
from bs4 import BeautifulSoup, NavigableString, Tag

try:
    from curl_cffi import requests as curl_requests
    USE_CURL_CFFI = True
except Exception:
    import requests as curl_requests
    USE_CURL_CFFI = False

TOPIC_URL = "https://4pda.to/forum/index.php?showtopic=1107394"
BASE_URL = "https://4pda.to"
BLACKLIST_AUTHORS = ["anotherside551"]
BLOCK_UNSAFE = True
MAX_POSTS = 170
MAX_SCREENSHOTS = 3
MAX_IMAGE_BYTES = 1_500_000

AGGREGATOR_HOSTS = (
    "miuirom.org",
    "mirom.ezbox.idv.tw",
    "mifirm.net",
    "xiaomiflashtool.com",
    "mi.com",
    "xiaomi.com",
)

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
os.makedirs("images/logos", exist_ok=True)

_session = None


def get_session():
    global _session
    if _session is None and USE_CURL_CFFI:
        _session = curl_requests.Session(impersonate="chrome")
    return _session


def fetch_bytes(url, referer=None):
    headers = dict(HEADERS)
    if referer:
        headers["Referer"] = referer
    s = get_session()
    if s:
        return s.get(url, headers=headers, cookies=COOKIES, timeout=35)
    return curl_requests.get(url, headers=headers, cookies=COOKIES, timeout=35)


def decode_response(resp):
    ct = (resp.headers.get("content-type") or "").lower()
    if "charset=" in ct:
        charset = ct.split("charset=")[1].split(";")[0].strip().strip('"')
        try:
            resp.encoding = charset
            return resp.text
        except Exception:
            pass
    content = resp.content
    head = content[:3000].decode("ascii", errors="ignore").lower()
    if "windows-1251" in head:
        return content.decode("windows-1251", errors="replace")
    if "utf-8" in head:
        return content.decode("utf-8", errors="replace")
    try:
        return content.decode("windows-1251")
    except Exception:
        return content.decode("utf-8", errors="replace")


def fetch_soup(url):
    print(f"GET {url}")
    resp = fetch_bytes(url)
    print(f" -> HTTP {resp.status_code}")
    resp.raise_for_status()
    return BeautifulSoup(decode_response(resp), "html.parser")


def contains_blacklisted(text):
    if not text:
        return False
    low = text.lower()
    return any(bad.lower() in low for bad in BLACKLIST_AUTHORS)


def clean_line(s):
    if not s:
        return ""
    return re.sub(r"\s+", " ", s.replace("\xa0", " ")).strip()


def normalize_url(href):
    if not href:
        return ""
    href = href.strip()
    if href.startswith("//"):
        href = "https:" + href
    elif href.startswith("/"):
        href = BASE_URL + href
    elif not href.startswith("http"):
        href = urljoin(BASE_URL + "/forum/", href)
    return href


def unwrap_url(href):
    full = normalize_url(href)
    parsed = urlparse(full)
    if parsed.netloc.endswith("4pda.to") and "/stat/go" in parsed.path:
        qs = parse_qs(parsed.query)
        if "url" in qs and qs["url"]:
            return unquote(qs["url"][0])
    return full


def is_aggregator(url):
    host = (urlparse(url).netloc or "").lower()
    return any(host == h or host.endswith("." + h) for h in AGGREGATOR_HOSTS)


def is_post_url(url):
    if "4pda.to" not in url and "4pda.ru" not in url:
        return False
    return bool(
        re.search(r"[?&](?:p|pid)=\d+", url)
        or re.search(r"entry\d+", url)
        or "view=findpost" in url
    )


def extract_pid(url):
    m = (
        re.search(r"[?&](?:p|pid)=(\d+)", url)
        or re.search(r"entry(\d+)", url)
        or re.search(r"#entry(\d+)", url)
    )
    return m.group(1) if m else ""


def slugify(text, post_id=""):
    text = (text or "").lower()
    trans = {
        "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
        "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
        "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
        "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch",
        "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    }
    out = "".join(trans.get(ch, ch) for ch in text)
    out = re.sub(r"[^a-z0-9]+", "-", out).strip("-")
    if post_id:
        out = f"{out}-p{post_id}" if out else f"p{post_id}"
    return out[:80] or "item"


def get_spoiler_title(sp):
    for child in sp.find_all(recursive=False):
        cls = child.get("class") or []
        if "block-title" in cls or "sp-head" in cls:
            raw = child.get_text(" ", strip=True)
            raw = re.sub(r"Спойлер\s*\([+-]\)", "", raw, flags=re.I)
            raw = raw.strip(" ()[]:—-")
            raw = re.sub(r"\s+", " ", raw)
            return raw
    return ""


def get_spoiler_body(sp):
    for child in sp.find_all(recursive=False):
        cls = child.get("class") or []
        if "block-body" in cls or "sp-body" in cls:
            return child
    return None


def extract_spoilers(root):
    result = []
    seen_nodes = set()
    for sp in root.select(".post-block.spoil, .spoil, .sp-wrap"):
        if id(sp) in seen_nodes:
            continue
        seen_nodes.add(id(sp))
        title = get_spoiler_title(sp)
        body = get_spoiler_body(sp)
        if title and body:
            result.append((title, title.lower(), body))
    return result


def extract_clean_text(node, skip_signature=True):
    if isinstance(node, NavigableString):
        return str(node)
    if not isinstance(node, Tag):
        return ""
    name = node.name
    if name in ("script", "style", "noscript"):
        return ""
    classes = node.get("class") or []
    if skip_signature and (name == "blockquote" or "quote" in classes or "signature" in classes):
        return ""
    if "post-block" in classes and "spoil" in classes:
        title = get_spoiler_title(node)
        body = get_spoiler_body(node)
        inner = extract_clean_text(body) if body else ""
        if title and inner.strip():
            return f"\n\n**{title}**\n\n{inner}\n\n"
        return inner
    if name == "img":
        return ""
    if name == "br":
        return "\n"
    if name == "a" and node.get("href"):
        txt = node.get_text(" ", strip=True)
        href = unwrap_url(node["href"])
        if href and not href.startswith("javascript") and "showuser=" not in href and "act=login" not in href:
            if not txt:
                txt = href
            if href != txt:
                return f"{txt} ({href})"
        return txt
    inner = "".join(extract_clean_text(c) for c in node.children)
    if name == "li":
        return f"- {inner.strip()}\n"
    if name in ("p", "div", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "pre"):
        return inner + "\n"
    return inner


def clean_multiline(text):
    if not text:
        return ""
    lines = []
    prev_empty = False
    for l in text.replace("\xa0", " ").splitlines():
        l = re.sub(r"[ \t]+", " ", l).strip()
        if l:
            lines.append(l)
            prev_empty = False
        elif not prev_empty and lines:
            lines.append("")
            prev_empty = True
    return "\n".join(lines).strip()


def extract_image_urls(body):
    urls = []
    seen = set()
    for a in body.find_all("a", href=True):
        href = unwrap_url(a["href"])
        low = href.lower()
        if any(ext in low for ext in (".jpg", ".jpeg", ".png", ".webp")):
            if "style_emoticons" not in low and "smile" not in low and href not in seen:
                seen.add(href)
                urls.append(href)
    for img in body.find_all("img"):
        src = img.get("src") or img.get("data-src") or img.get("data-original") or ""
        if not src or src.startswith("data:"):
            continue
        full = normalize_url(src)
        low = full.lower()
        if any(x in low for x in ("style_emoticons", "smile", "avatar", "icon", "menu_item")):
            continue
        parent_a = img.find_parent("a", href=True)
        if parent_a:
            phref = unwrap_url(parent_a["href"]).lower()
            if any(ext in phref for ext in (".jpg", ".jpeg", ".png", ".webp")):
                continue
        if full not in seen:
            seen.add(full)
            urls.append(full)
    return urls


def download_image(url, folder, prefix):
    os.makedirs(folder, exist_ok=True)
    try:
        resp = fetch_bytes(url, referer=BASE_URL + "/forum/")
        if resp.status_code != 200 or not resp.content:
            return None
        if len(resp.content) > MAX_IMAGE_BYTES:
            return None
        ct = (resp.headers.get("content-type") or "").lower()
        ext = ".jpg"
        clean_url = url.lower().split("?")[0]
        if "png" in ct or clean_url.endswith(".png"):
            ext = ".png"
        elif "webp" in ct or clean_url.endswith(".webp"):
            ext = ".webp"
        elif "gif" in ct or clean_url.endswith(".gif"):
            ext = ".gif"
        h = hashlib.md5(url.encode()).hexdigest()[:8]
        fname = f"{prefix}_{h}{ext}"
        path = os.path.join(folder, fname)
        with open(path, "wb") as f:
            f.write(resp.content)
        return path.replace("\\", "/")
    except Exception as e:
        print(f"[img fail] {url}: {e}")
        return None


def clean_header_title(raw_text, parent_text=""):
    s = clean_line(raw_text)
    s = re.sub(r"\s*\bPublic\b\s*$", "", s, flags=re.I)
    s = re.sub(r"\s*\+\s*от\s+\d{1,2}\.\d{1,2}\.\d{2,4}.*$", "", s, flags=re.I)
    s = re.sub(r"\s+от\s+\d{1,2}\.\d{1,2}\.\d{2,4}.*$", "", s, flags=re.I)
    s = re.sub(r"\s*[|+—-]\s*$", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def extract_author_hint(parent_text):
    if not parent_text:
        return None
    m = re.search(r"(?:by|[bб][уy])\s*@?([A-Za-z0-9_]{3,32})", parent_text, re.I)
    if m:
        return m.group(1)
    m = re.search(r"@([A-Za-z0-9_]{3,32})", parent_text)
    if m:
        return m.group(1)
    return None


def get_ancestor_spoiler_titles(el, root):
    titles = []
    cur = el.parent
    while cur and cur != root:
        classes = cur.get("class") or []
        if "spoil" in classes or "sp-wrap" in classes or ("post-block" in classes and "spoil" in classes):
            t = get_spoiler_title(cur)
            if t:
                titles.append(t.lower())
        cur = cur.parent
    titles.reverse()
    return titles


def detect_region(titles):
    joined = " / ".join(titles).lower()
    if "global" in joined:
        return "Global"
    if "russia" in joined:
        return "Russia"
    if "europe" in joined or "eea" in joined:
        return "Europe / EEA"
    if "taiwan" in joined:
        return "Taiwan"
    if "turkey" in joined:
        return "Turkey"
    if "indonesia" in joined:
        return "Indonesia"
    return ""


def parse_header_candidates():
    soup = fetch_soup(TOPIC_URL)
    first_post = soup.select_one("table[data-post] .postcolor, .postcolor, .post_body, .post-body")
    if not first_post:
        raise RuntimeError("Не найдена шапка темы на 4PDA")

    candidates = []
    seen_pids = set()
    seen_urls = set()
    seen_slugs = set()

    for a in first_post.find_all("a", href=True):
        raw_text = clean_line(a.get_text(" ", strip=True))
        if not raw_text or len(raw_text) < 3:
            continue

        low_text = raw_text.lower().strip(" |+-")
        if low_text.startswith(("от ", "by ", "by@", "@", "+ ", "hotfix", "фикс")):
            continue
        if low_text in ("тут", "здесь", "скачать", "ссылка", "перейти", "открыть", "подробнее", "тема", "обсуждение", "разблокировка загрузчика", "прошивки", "прошивка"):
            continue

        titles = get_ancestor_spoiler_titles(a, first_post)
        joined = " / ".join(titles).lower()

        if any(bad in joined for bad in ("важная информация", "драйверы", "утилиты", "скриншоты", "опрос", "разное")):
            if not any(x in joined for x in ("прошивки", "инструкции", "рекавери", "ядра")):
                continue

        category = None
        if "инструкции" in joined:
            category = "Инструкции"
        elif "рекавери" in joined or "ядра" in joined:
            category = "Рекавери / Ядра"
        elif any(x in joined for x in ("официальные", "global", "russia", "europe", "eea", "taiwan", "turkey", "indonesia")):
            category = "Официальные"
        elif "локализованные" in joined:
            category = "Локализованные"
        elif "портированные" in joined:
            category = "Портированные"
        elif "неофициальные" in joined or "прошивки" in joined:
            category = "Неофициальные"

        if not category:
            continue

        href_raw = a["href"]
        target = unwrap_url(href_raw)

        if is_aggregator(target):
            continue

        parent_text = a.parent.get_text(" ", strip=True) if a.parent else raw_text
        author_hint = extract_author_hint(parent_text)

        title = clean_header_title(raw_text)
        if not title or len(title) < 3:
            continue

        if is_post_url(target):
            pid = extract_pid(target)
            if pid and pid in seen_pids:
                continue
            if target in seen_urls:
                continue
            seen_urls.add(target)
            if pid:
                seen_pids.add(pid)

            candidates.append({
                "type": "post",
                "title": title,
                "url": target,
                "category": category,
                "region": detect_region(titles) if category == "Официальные" else "",
                "author_hint": author_hint,
                "pid": pid,
            })
        else:
            # внешние ссылки — только если это не агрегатор и похоже на прошивку
            low_t = title.lower()
            keywords = ("rom", "прошив", "pixel", "lineage", "hyper", "miui", "evolution",
                        "arrow", "rising", "derp", "halcyon", "crdroid", "recovery",
                        "orangefox", "twrp", "kernel", "ядро", "magisk", "root", "android")
            if not any(k in low_t for k in keywords):
                continue
            slug = slugify(title)
            if slug in seen_slugs:
                continue
            seen_slugs.add(slug)
            candidates.append({
                "type": "external",
                "title": title,
                "url": target,
                "category": category,
                "region": detect_region(titles) if category == "Официальные" else "",
                "author_hint": author_hint,
                "pid": "",
            })

        if len(candidates) >= MAX_POSTS:
            break

    return candidates


def pick_title(outside_lines, header_title, pid):
    generic = {
        "tanzanite",
        "redmi note 14 4g",
        "redmi note 14 4g - прошивки",
        "прошивки",
        "обсуждение",
        "разблокировка загрузчика",
    }
    bad_starts = (
        "спойлер", "логотип", "изменения", "дополнение", "скриншоты",
        "инструкция", "скачать", "способ установки", "обновлено", "updated",
        "сообщение отредактировал", "причина редактирования", "цитата",
    )

    for line in outside_lines:
        low = line.lower().strip(" |+-")
        if not low or low in generic:
            continue
        if any(low.startswith(b) for b in bad_starts):
            continue
        if re.match(r"^\d{1,2}[./-]\d{1,2}[./-]\d{2,4}", low):
            continue
        if re.fullmatch(r"android\s*\d+.*", low):
            continue
        line = re.sub(r"\s*(?:Updated|Обновлено)[:\s].*$", "", line, flags=re.I).strip(" |+-")
        if len(line) >= 3:
            return line[:160]

    ht = clean_header_title(header_title)
    if ht and ht.lower() not in generic and not re.match(r"^\d{1,2}[./-]\d{1,2}[./-]\d{2,4}", ht):
        return ht[:160]

    return f"Запись #{pid}" if pid else "Запись tanzanite"


def detect_android(text):
    m = re.search(r"Android\s*([0-9]{1,2}(?:\.[0-9]+)?(?:\s*QPR\d+)?)", text or "", re.I)
    if m:
        return f"Android {m.group(1)}"
    return ""


def detect_updated(text):
    m = re.search(r"(?:Updated|Обновлено)[:\s]*([0-9]{1,2}[./-][0-9]{1,2}[./-][0-9]{2,4})", text or "", re.I)
    if m:
        return m.group(1)
    return ""


def detect_short_subtag(title, category):
    low = (title or "").lower()
    if "orangefox" in low:
        return "OrangeFox"
    if "twrp" in low:
        return "TWRP"
    if "kernel" in low or "ядро" in low:
        return "Kernel"
    if category == "Инструкции":
        return "Гайд"
    if category == "Рекавери / Ядра":
        return "Recovery"
    return ""


def parse_post(cand):
    url = cand["url"]
    header_title = cand["title"]
    fallback_cat = cand["category"]
    region = cand.get("region", "")
    author_hint = cand.get("author_hint")

    try:
        soup = fetch_soup(url)
    except Exception as e:
        print(f"[post error] {url}: {e}")
        return None

    pid = extract_pid(url)
    content = soup.find(id=f"post-{pid}") if pid else None
    table = None

    if content:
        table = content.find_parent("table", attrs={"data-post": pid}) or content.find_parent("table")
    else:
        table = soup.find("table", attrs={"data-post": pid}) if pid else None
        if table:
            content = table.select_one(".postcolor, .post_body, .post-body")

    if not content:
        print(f"[post not found] {url}")
        return None

    author = None
    if table:
        el = table.select_one(".normalname a, .normalname")
        if el:
            name = clean_line(el.get_text(" ", strip=True))
            if name and len(name) <= 40 and name.lower() not in ("куратор темы", "модератор"):
                author = name
    if not author and author_hint:
        author = author_hint

    full_content_text = content.get_text("\n", strip=True)
    if contains_blacklisted(author) or contains_blacklisted(full_content_text):
        if BLOCK_UNSAFE:
            print(f"[BLOCKED] {url}")
            return None

    outside_clone = BeautifulSoup(str(content), "html.parser")
    for sp in outside_clone.select(".post-block.spoil, .spoil, .sp-wrap, blockquote, .quote, .signature, .postedit, .post_edit"):
        sp.decompose()
    outside_lines = [clean_line(l) for l in outside_clone.get_text("\n", strip=True).splitlines() if clean_line(l)]

    title = pick_title(outside_lines, header_title, pid)
    updated = detect_updated("\n".join(outside_lines) + "\n" + full_content_text)
    android = detect_android(title + "\n" + "\n".join(outside_lines))

    spoilers = extract_spoilers(content)

    guide_parts = []
    changes_parts = []
    extra_parts = []
    dl_links = []
    screenshots_remote = []
    logo_remote = ""

    for raw_title, low_title, body in spoilers:
        if any(k in low_title for k in ("способ установки", "инструкция по установке", "инструкция", "установка", "как установить", "как прошить")):
            t = clean_multiline(extract_clean_text(body))
            if t:
                guide_parts.append(t)

        if any(k in low_title for k in ("изменени", "changelog", "что нового")):
            t = clean_multiline(extract_clean_text(body))
            if t:
                changes_parts.append(t)

        if any(k in low_title for k in ("дополнени", "примечани", "важно")):
            t = clean_multiline(extract_clean_text(body))
            if t:
                extra_parts.append(t)

        if any(k in low_title for k in ("скачать", "download", "загрузк", "ссылки")):
            for a in body.find_all("a", href=True):
                txt = clean_line(a.get_text(" ", strip=True)) or "Скачать"
                u = unwrap_url(a["href"])
                if not u or u.startswith("#") or "javascript:" in u:
                    continue
                if any(x in u for x in ("showuser=", "act=login", "act=reg", "rules", "faq")):
                    continue
                if not any(d["url"] == u for d in dl_links):
                    dl_links.append({"text": txt[:80], "url": u})

        if any(k in low_title for k in ("скриншот", "screenshot")):
            screenshots_remote.extend(extract_image_urls(body))

        if any(k in low_title for k in ("логотип", "logo")):
            imgs = extract_image_urls(body)
            if imgs and not logo_remote:
                logo_remote = imgs[0]

    install_guide = "\n\n".join(dict.fromkeys(guide_parts)).strip()
    changes = "\n\n".join(dict.fromkeys(changes_parts)).strip()
    extra = "\n\n".join(dict.fromkeys(extra_parts)).strip()

    # Если в спойлере скачивания пусто — ищем ссылки в основном посте
    if not dl_links:
        for a in content.find_all("a", href=True):
            if a.find_parent(class_="quote") or a.find_parent(class_="signature"):
                continue
            u = unwrap_url(a["href"])
            low_u = u.lower()
            if not u or u.startswith("#") or "javascript:" in u:
                continue
            if any(x in u for x in ("showuser=", "act=login", "act=reg", "rules", "faq", "4pda.to/forum/index.php")):
                continue
            if any(k in low_u for k in ("drive.google", "yadi.sk", "disk.yandex", "sourceforge", "github.com", "t.me", "mega.nz", "dl/post", ".zip", ".img", ".tar", ".gz")):
                txt = clean_line(a.get_text(" ", strip=True)) or "Скачать"
                if not any(d["url"] == u for d in dl_links):
                    dl_links.append({"text": txt[:80], "url": u})

    if not dl_links:
        dl_links = [{"text": "Пост на 4PDA", "url": url}]

    screenshots_remote = list(dict.fromkeys(screenshots_remote))[:MAX_SCREENSHOTS]
    screenshots = []
    for i, u in enumerate(screenshots_remote):
        local = download_image(u, "images/screenshots", f"p{pid or 'x'}_{i+1}")
        screenshots.append(local or u)

    logo = ""
    if logo_remote:
        local_logo = download_image(logo_remote, "images/logos", f"logo{pid or 'x'}")
        logo = local_logo or logo_remote

    category = fallback_cat or "Неофициальные"

    if category == "Официальные":
        subtag = region or android
    else:
        subtag = android or detect_short_subtag(title, category)

    description = ""
    if extra:
        description = extra.splitlines()[0]
    elif changes:
        description = changes.splitlines()[0]
    else:
        for line in outside_lines:
            if line != title and len(line) > 4:
                description = line
                break
    description = re.sub(r"\s+", " ", description).strip()[:180]

    slug = slugify(title, pid)
    doc_file = f"docs/{slug}.md"

    doc_lines = [f"# {title}", ""]
    if author:
        doc_lines.append(f"**Автор:** {author}")
    if updated:
        doc_lines.append(f"**Обновлено:** {updated}")
    if android:
        doc_lines.append(f"**Android:** {android}")
    doc_lines.append("")
    if extra:
        doc_lines += ["## Дополнение", "", extra, ""]
    if install_guide:
        doc_lines += ["## Способ установки", "", install_guide, ""]
    if changes:
        doc_lines += ["## Изменения", "", changes, ""]
    if dl_links:
        doc_lines += ["## Скачать", ""]
        for dl in dl_links:
            doc_lines.append(f"- [{dl['text']}]({dl['url']})")
        doc_lines.append("")

    with open(doc_file, "w", encoding="utf-8") as f:
        f.write("\n".join(doc_lines))

    return {
        "id": f"post-{pid}" if pid else slug,
        "slug": slug,
        "title": title,
        "category": category,
        "subtag": subtag,
        "android": android,
        "author": author,
        "updated": updated,
        "url": url,
        "download_url": dl_links[0]["url"] if dl_links else url,
        "download_links": dl_links,
        "is4pda": "4pda.to" in url or "4pda.ru" in url,
        "needReg": "4pda.to" in url or "4pda.ru" in url,
        "unsafe": False,
        "description": description,
        "changes": changes,
        "extra": extra,
        "install_guide": install_guide,
        "screenshots": screenshots,
        "logo": logo,
        "doc_file": doc_file,
    }


def build_external_item(cand):
    title = cand["title"]
    android = detect_android(title)
    category = cand["category"]
    region = cand.get("region", "")
    subtag = region or android or detect_short_subtag(title, category)
    slug = slugify(title)
    doc_file = f"docs/{slug}.md"

    with open(doc_file, "w", encoding="utf-8") as f:
        f.write(f"# {title}\n\n**Ссылка:** {cand['url']}\n")

    return {
        "id": slug,
        "slug": slug,
        "title": title,
        "category": category,
        "subtag": subtag,
        "android": android,
        "author": cand.get("author_hint"),
        "updated": "",
        "url": cand["url"],
        "download_url": cand["url"],
        "download_links": [{"text": "Открыть источник", "url": cand["url"]}],
        "is4pda": False,
        "needReg": False,
        "unsafe": False,
        "description": title,
        "changes": "",
        "extra": "",
        "install_guide": "",
        "screenshots": [],
        "logo": "",
        "doc_file": doc_file,
    }


def main():
    print("Старт парсинга 4PDA (шапка темы 1107394)...")
    candidates = parse_header_candidates()
    print(f"Кандидатов из шапки: {len(candidates)}")

    items = []
    seen_slugs = set()
    post_cache = {}

    for cand in candidates:
        if cand["type"] == "post":
            url = cand["url"]
            if url in post_cache:
                item = post_cache[url]
            else:
                item = parse_post(cand)
                post_cache[url] = item
                time.sleep(0.2)
            if not item:
                continue
        else:
            item = build_external_item(cand)

        slug = item["slug"]
        if slug in seen_slugs:
            continue
        seen_slugs.add(slug)
        items.append(item)

    if not items:
        raise RuntimeError("Не удалось собрать ни одной записи")

    with open("firmwares.json", "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)

    print(f"Сохранено записей: {len(items)}")
    print(f"Скриншотов скачано: {sum(len(i.get('screenshots', [])) for i in items)}")


if __name__ == "__main__":
    main()
