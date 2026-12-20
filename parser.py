import os
import re
import json
import time
import hashlib
from urllib.parse import urljoin
from bs4 import BeautifulSoup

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
MAX_POSTS = 50
MAX_SCREENSHOTS_PER_POST = 3
MAX_IMAGE_BYTES = 1_500_000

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
        return "https:" + href
    if href.startswith("/"):
        return BASE_URL + href
    if not href.startswith("http"):
        return urljoin(BASE_URL + "/forum/", href)
    return href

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

def clean_spoiler_title(raw):
    s = re.sub(r"Спойлер\s*(?:\([+-]\))?", "", raw or "", flags=re.I)
    s = s.strip(" ()[]:—-")
    s = re.sub(r"\s+", " ", s)
    return s.lower()

def find_spoiler_head(spoil):
    return spoil.select_one(".sp-head, .block-title")

def find_spoiler_body(spoil):
    body = spoil.select_one(".sp-body, .block-body")
    if body:
        return body
    head = find_spoiler_head(spoil)
    if head:
        return head.find_next_sibling()
    return None

def extract_spoilers(container):
    result = {}
    for sp in container.select(".sp-wrap, .spoil, .post-block.spoil"):
        head = find_spoiler_head(sp)
        body = find_spoiler_body(sp)
        if not head or not body:
            continue
        title = clean_spoiler_title(head.get_text(" ", strip=True))
        if title:
            result.setdefault(title, []).append(body)
    return result

def get_spoiler_bodies(spoilers, keywords):
    bodies = []
    for title, blist in spoilers.items():
        if any(k in title for k in keywords):
            bodies.extend(blist)
    return bodies

def element_to_text(el):
    if el is None:
        return ""
    clone = BeautifulSoup(str(el), "html.parser")
    for bad in clone.select("script, style"):
        bad.decompose()
    for br in clone.find_all("br"):
        br.replace_with("\n")
    for tag in clone.find_all(["p", "div", "li", "tr", "h1", "h2", "h3", "h4"]):
        tag.insert_before("\n")
        tag.insert_after("\n")
    for li in clone.find_all("li"):
        li.insert_before("- ")
    for a in clone.find_all("a", href=True):
        href = normalize_url(a["href"])
        text = clean_line(a.get_text(" ", strip=True))
        if not text:
            text = href
        if href and href != text and not href.startswith("javascript"):
            a.replace_with(f"{text} ({href})")
        else:
            a.replace_with(text)
    for img in clone.find_all("img"):
        src = img.get("src", "")
        if "style_emoticons" in src:
            img.decompose()
        else:
            img.replace_with("")
    txt = clone.get_text("", strip=False)
    lines = [re.sub(r"[ \t]+", " ", l).strip() for l in txt.splitlines()]
    out = []
    for l in lines:
        if l:
            out.append(l)
    return "\n".join(out).strip()

def join_bodies_text(bodies):
    parts = []
    for b in bodies:
        t = element_to_text(b)
        if t:
            parts.append(t)
    return "\n\n".join(parts).strip()

def is_4pda_post_url(href):
    if "4pda.to" not in href and "4pda.ru" not in href:
        return False
    return bool(
        re.search(r"[?&]p=\d+", href)
        or re.search(r"[?&]pid=\d+", href)
        or re.search(r"entry\d+", href)
        or "view=findpost" in href
    )

def extract_pid(url):
    m = (
        re.search(r"[?&]p=(\d+)", url)
        or re.search(r"[?&]pid=(\d+)", url)
        or re.search(r"entry(\d+)", url)
        or re.search(r"#entry(\d+)", url)
    )
    return m.group(1) if m else ""

def find_post_container(soup, pid):
    if pid:
        candidates = [
            soup.find(id=f"entry{pid}"),
            soup.find(id=f"post{pid}"),
            soup.find(id=f"pb-{pid}"),
            soup.find(attrs={"data-post": pid}),
            soup.find(id=re.compile(rf"entry{pid}$")),
        ]
        for c in candidates:
            if c:
                return c
    return soup.select_one(".post_body, .postcolor, .post-body, div[id^='entry']")

def extract_author(post):
    for sel in [".normalname a", ".normalname", ".post-author a", ".post-author", ".userinfo a.normalname"]:
        el = post.select_one(sel)
        if el:
            name = clean_line(el.get_text(" ", strip=True))
            if name and len(name) <= 40 and name.lower() not in ("куратор темы", "модератор", "модераторы"):
                return name
    return None

def extract_updated(outside_lines, full_text):
    text = "\n".join(outside_lines) + "\n" + full_text
    m = re.search(r"(?:Updated|Обновлено)[:\s]*([0-9]{1,2}[./-][0-9]{1,2}[./-][0-9]{2,4})", text, re.I)
    if m:
        return m.group(1)
    m = re.search(r"от\s+([0-9]{1,2}\.[0-9]{1,2}\.[0-9]{2,4})", text, re.I)
    if m:
        return m.group(1)
    return ""

def extract_android(text):
    if not text:
        return ""
    m = re.search(r"Android\s*([0-9]{1,2}(?:\s*QPR\d+)?)", text, re.I)
    if m:
        return f"Android {m.group(1)}"
    return ""

def pick_title(outside_lines, link_text, pid):
    bad_starts = (
        "спойлер", "логотип", "изменения", "дополнение", "скриншоты",
        "инструкция", "скачать", "способ установки", "обновлено", "updated",
        "сообщение отредактировал", "причина редактирования"
    )
    for line in outside_lines:
        low = line.lower()
        if any(low.startswith(b) for b in bad_starts):
            continue
        if re.match(r"^\d{1,2}[./-]\d{1,2}[./-]\d{2,4}", low):
            continue
        if re.match(r"^\d{1,2}:\d{2}$", low):
            continue
        if len(line) < 4:
            continue
        if re.fullmatch(r"android\s*\d+(\s*qpr\d+)?", low):
            continue
        line = re.sub(r"\s*(?:Updated|Обновлено)[:\s].*$", "", line, flags=re.I).strip()
        if line:
            return line[:160]

    if link_text:
        lt = clean_line(link_text)
        low = lt.lower()
        generic = {"тут", "здесь", "скачать", "ссылка", "перейти", "открыть", "подробнее", "тема", "прошивка", "прошивки"}
        if lt and len(lt) >= 5 and low not in generic and not any(low.startswith(b) for b in bad_starts):
            return lt[:160]

    return f"Запись #{pid}" if pid else "Запись tanzanite"

def extract_download_links(bodies):
    links = []
    seen = set()
    for body in bodies:
        for a in body.find_all("a", href=True):
            href = normalize_url(a["href"])
            text = clean_line(a.get_text(" ", strip=True)) or "Скачать"
            if not href or href.startswith("#") or "javascript:" in href:
                continue
            if any(x in href for x in ("showuser=", "act=login", "act=reg", "rules", "faq")):
                continue
            if href in seen:
                continue
            seen.add(href)
            links.append({"text": text[:60], "url": href})
    return links

def download_image(url, folder, prefix):
    os.makedirs(folder, exist_ok=True)
    try:
        resp = fetch_bytes(url, referer="https://4pda.to/forum/")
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

def extract_images(bodies, pid, max_count=3):
    urls = []
    seen = set()
    for body in bodies:
        for img in body.find_all("img"):
            src = img.get("src") or img.get("data-src") or img.get("data-original") or ""
            if not src or src.startswith("data:"):
                parent_a = img.find_parent("a", href=True)
                if parent_a:
                    src = parent_a["href"]
            if not src:
                continue
            full = normalize_url(src)
            low = full.lower()
            if any(x in low for x in ("style_emoticons", "smile", "avatar", "icon")):
                continue
            if full in seen:
                continue
            seen.add(full)
            urls.append(full)
            if len(urls) >= max_count:
                break
        if len(urls) >= max_count:
            break
    local = []
    for i, u in enumerate(urls):
        p = download_image(u, "images/screenshots", f"post{pid or 'x'}_{i+1}")
        local.append(p if p else u)
    return local

def extract_logo(bodies, pid):
    for body in bodies:
        img = body.find("img", src=True)
        if img:
            src = img.get("src")
            if src:
                full = normalize_url(src)
                p = download_image(full, "images/logos", f"logo{pid or 'x'}")
                return p if p else full
    return ""

def refine_category(fallback_cat, title, text):
    low = (title + " " + text).lower()
    if any(w in low for w in ("orangefox", "twrp", "recovery", "рекавери")):
        if not any(w in low for w in ("pixelos", "hyperos", "lineage", "прошивка", "rom")):
            return "Рекавери / Ядра"
    if ("ядро" in low or "kernel" in low) and "прошивка" not in low:
        return "Рекавери / Ядра"
    if fallback_cat == "Инструкции":
        return "Инструкции"
    if fallback_cat == "Рекавери / Ядра":
        return "Рекавери / Ядра"
    if fallback_cat in ("Официальные", "Локализованные", "Портированные"):
        return fallback_cat
    if ("root" in low or "magisk" in low or "apatch" in low or "kernelsu" in low) and "прошивк" not in title.lower():
        return "Инструкции"
    if any(w in low for w in ("официальн", "official")) and "unofficial" not in low and "неофициальн" not in low:
        return "Официальные"
    if "портирован" in low or "port" in low:
        return "Портированные"
    if "локализован" in low:
        return "Локализованные"
    return fallback_cat or "Неофициальные"

def determine_subtag(android, category, fallback_subtag, title, text):
    if android:
        return android
    if fallback_subtag:
        fs = fallback_subtag.strip()
        if fs and fs.lower() != category.lower() and len(fs) <= 25:
            return fs
    low = (title + " " + text).lower()
    if "orangefox" in low:
        return "OrangeFox"
    if "twrp" in low:
        return "TWRP"
    if "kernel" in low or "ядро" in low:
        return "Kernel"
    if category == "Инструкции":
        return "Гайд"
    return ""

def parse_post(url, link_text="", fallback_cat="Неофициальные", fallback_subtag=""):
    try:
        soup = fetch_soup(url)
    except Exception as e:
        print(f"[post error] {url}: {e}")
        return None

    pid = extract_pid(url)
    post = find_post_container(soup, pid)
    if not post:
        print(f"[post not found] {url}")
        return None

    author = extract_author(post)
    body = post.select_one(".post_body, .postcolor, .post-body, .postcontent, .post_content")
    if not body:
        body = post
    if body == post:
        for bad in post.select(".userinfo, .post_left, .post_author, .post_date, .signature, .post_edit"):
            bad.decompose()

    full_body_text = body.get_text("\n", strip=True)
    is_unsafe = contains_blacklisted(author) or contains_blacklisted(full_body_text)
    if is_unsafe and BLOCK_UNSAFE:
        print(f"[BLOCKED] {url}")
        return None

    spoilers = extract_spoilers(body)

    outside_clone = BeautifulSoup(str(body), "html.parser")
    for sp in outside_clone.select(".sp-wrap, .spoil, .post-block.spoil, .signature, blockquote, .quote"):
        sp.decompose()
    outside_lines = [clean_line(l) for l in outside_clone.get_text("\n", strip=True).splitlines() if clean_line(l)]

    title = pick_title(outside_lines, link_text, pid)
    updated = extract_updated(outside_lines, full_body_text)
    android = extract_android(title + " " + full_body_text)

    changes = join_bodies_text(get_spoiler_bodies(spoilers, ["изменени", "changelog", "что нового", "что изменено"]))
    extra = join_bodies_text(get_spoiler_bodies(spoilers, ["дополнени", "примечани", "важно"]))
    install_guide = join_bodies_text(get_spoiler_bodies(spoilers, [
        "способ установки", "инструкция по установке", "инструкция",
        "установка", "как установить", "как прошить", "прошивка через"
    ]))

    dl_bodies = get_spoiler_bodies(spoilers, ["скачать", "загрузк", "download", "ссылки"])
    download_links = extract_download_links(dl_bodies)

    shot_bodies = get_spoiler_bodies(spoilers, ["скриншот", "screenshot"])
    screenshots = extract_images(shot_bodies, pid, MAX_SCREENSHOTS_PER_POST)

    logo_bodies = get_spoiler_bodies(spoilers, ["логотип", "logo"])
    logo = extract_logo(logo_bodies, pid)

    category = refine_category(fallback_cat, title, full_body_text)
    subtag = determine_subtag(android, category, fallback_subtag, title, full_body_text)

    download_url = download_links[0]["url"] if download_links else url
    description = extra or (changes.splitlines()[0] if changes else "") or title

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
        doc_lines += ["## Способ установки", "", install_guide, ""]
    if download_links:
        doc_lines += ["## Скачать", ""]
        for dl in download_links:
            doc_lines.append(f"- [{dl['text']}]({dl['url']})")
        doc_lines.append("")
    elif url:
        doc_lines += ["## Источник", "", url, ""]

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
        "download_url": download_url,
        "download_links": download_links,
        "is4pda": "4pda.to" in url or "4pda.ru" in url,
        "needReg": "4pda.to" in url or "4pda.ru" in url,
        "unsafe": is_unsafe,
        "description": description,
        "changes": changes,
        "extra": extra,
        "install_guide": install_guide,
        "screenshots": screenshots,
        "logo": logo,
        "doc_file": doc_file,
        "doc_html_url": f"docs/{slug}.html"
    }

def get_ancestor_spoiler_titles(el, root):
    titles = []
    cur = el.parent
    while cur and cur != root:
        classes = cur.get("class") or []
        if any(x in classes for x in ("sp-wrap", "spoil")) or "post-block spoil" in " ".join(classes):
            head = None
            for child in cur.find_all(recursive=False):
                ccls = child.get("class") or []
                if any(x in ccls for x in ("sp-head", "block-title")):
                    head = child
                    break
            if head:
                t = clean_spoiler_title(head.get_text(" ", strip=True))
                if t:
                    titles.append(t)
        cur = cur.parent
    titles.reverse()
    return titles

def parse_header_links():
    soup = fetch_soup(TOPIC_URL)
    first_post = soup.select_one(".post_body, .postcolor, .post-body, div[id^='entry']")
    if not first_post:
        raise RuntimeError("Не найдена шапка темы")

    results = []
    seen_urls = set()
    seen_pids = set()

    for a in first_post.find_all("a", href=True):
        href = normalize_url(a["href"])
        text = clean_line(a.get_text(" ", strip=True))
        if not href or href.startswith("#") or "javascript:" in href:
            continue
        if any(x in href for x in ("showuser=", "act=login", "act=reg", "rules", "faq", "search", "markread")):
            continue

        titles = get_ancestor_spoiler_titles(a, first_post)
        joined = " | ".join(titles)

        skip_titles = ("важная информация", "драйверы", "утилиты", "скриншоты опросов", "разное", "опрос")
        if any(sk in joined for sk in skip_titles) and not any(x in joined for x in ("прошивки", "инструкции", "рекавери", "ядра")):
            continue

        category = None
        if "инструкции" in joined:
            category = "Инструкции"
        elif "рекавери" in joined or "ядра" in joined:
            category = "Рекавери / Ядра"
        elif any(x in joined for x in ("прошивки", "официальные", "локализованные", "неофициальные", "портированные",
                                        "global", "russia", "europe", "eea", "taiwan", "turkey", "indonesia")):
            if any(x in joined for x in ("официальные", "global", "russia", "europe", "eea", "taiwan", "turkey", "indonesia")):
                category = "Официальные"
            elif "локализованные" in joined:
                category = "Локализованные"
            elif "портированные" in joined:
                category = "Портированные"
            else:
                category = "Неофициальные"

        if not category:
            continue

        fallback_subtag = ""
        for t in reversed(titles):
            if t in ("прошивки", "инструкции", "рекавери / ядра", "рекавери", "ядра", category.lower()):
                continue
            if len(t) <= 30:
                fallback_subtag = t
                break

        if is_4pda_post_url(href):
            pid = extract_pid(href)
            if pid and pid in seen_pids:
                continue
            if href in seen_urls:
                continue
            seen_urls.add(href)
            if pid:
                seen_pids.add(pid)
            results.append({
                "text": text,
                "url": href,
                "category": category,
                "subtag": fallback_subtag,
                "type": "post",
                "pid": pid
            })
        else:
            if any(bad in href for bad in ("miuirom.org", "mifirm.net", "mi.com", "miui.com", "xiaomi.com", "router")):
                continue
            if href in seen_urls:
                continue
            low_text = text.lower()
            generic = {"тут", "здесь", "скачать", "ссылка", "перейти", "открыть", "подробнее", "тема", "обсуждение", "разблокировка загрузчика"}
            if not text or low_text in generic or len(text) < 4:
                continue
            keywords = ("rom", "прошив", "pixel", "lineage", "hyper", "miui", "evolution", "arrow",
                        "rising", "derp", "halcyon", "crdroid", "recovery", "orangefox", "twrp",
                        "kernel", "ядро", "magisk", "root", "android", "gms", "vanilla", "official", "unofficial")
            if not any(k in low_text for k in keywords):
                continue
            seen_urls.add(href)
            results.append({
                "text": text,
                "url": href,
                "category": category,
                "subtag": fallback_subtag,
                "type": "external",
                "pid": ""
            })

        if len(results) >= MAX_POSTS:
            break

    return results

def build_external_item(cand):
    title = clean_line(cand["text"])
    android = extract_android(title)
    slug = slugify(title)
    category = cand["category"]
    subtag = android or determine_subtag("", category, cand.get("subtag", ""), title, "")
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
        "author": None,
        "updated": "",
        "url": cand["url"],
        "download_url": cand["url"],
        "download_links": [{"text": "Скачать / Открыть", "url": cand["url"]}],
        "is4pda": "4pda.to" in cand["url"] or "4pda.ru" in cand["url"],
        "needReg": "4pda.to" in cand["url"] or "4pda.ru" in cand["url"],
        "unsafe": False,
        "description": title,
        "changes": "",
        "extra": "",
        "install_guide": "",
        "screenshots": [],
        "logo": "",
        "doc_file": doc_file,
        "doc_html_url": f"docs/{slug}.html"
    }

def main():
    print("Старт парсинга 4PDA...")
    candidates = parse_header_links()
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
                item = parse_post(url, cand["text"], cand["category"], cand.get("subtag", ""))
                post_cache[url] = item
                time.sleep(0.25)
            if not item:
                continue
            if item["slug"] in seen_slugs:
                continue
            seen_slugs.add(item["slug"])
            items.append(item)
        else:
            item = build_external_item(cand)
            if item["slug"] in seen_slugs:
                continue
            seen_slugs.add(item["slug"])
            items.append(item)

    if not items:
        raise RuntimeError("Не удалось собрать ни одной записи")

    with open("firmwares.json", "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    print(f"Сохранено записей: {len(items)}")

if __name__ == "__main__":
    main()
