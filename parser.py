def parse_header():
    soup = fetch_soup(TOPIC_URL)
    first_post = (
        soup.select_one(".post_body") or
        soup.select_one(".postcolor") or
        soup.select_one(".post-body") or
        soup.select_one(".post")
    )
    if not first_post:
        raise RuntimeError("Не удалось найти тело шапки темы.")

    items = []
    seen_urls = set()

    spoilers = first_post.select(".post-block.spoil, .spoil, .sp-wrap")
    for spoil in spoilers:
        title_el = spoil.select_one(".block-title, .sp-head")
        body_el = spoil.select_one(".block-body, .sp-body")
        if not title_el or not body_el:
            continue

        spoil_title = title_el.get_text(" ", strip=True)
        category = "Разное"

        if any(r in spoil_title for r in [
            "Global", "Russia", "Europe", "EEA", "Taiwan",
            "Turkey", "Indonesia", "Официальные"
        ]):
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
        elif "Скриншоты" in spoil_title or "Драйверы" in spoil_title or "Важная информация" in spoil_title:
            continue

        for a in body_el.find_all("a", href=True):
            # не берём ссылки из вложенных спойлеров, если они обрабатываются отдельно
            parent_spoil = a.find_parent(class_="spoil") or a.find_parent(class_="post-block spoil")
            if parent_spoil and parent_spoil != spoil:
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
            need_reg = is_4pda and (
                "dl/post/" in href or
                "act=findpost" in href or
                "view=findpost" in href
            )
            subtag = spoil_title.replace("Спойлер", "").strip(" ()+-")
            author = None

            if is_4pda and category in [
                "Инструкции", "Неофициальные",
                "Локализованные", "Портированные", "Рекавери / Ядра"
            ]:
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
        # сохраним HTML для отладки, чтобы понять, какие классы у 4PDA
        with open("debug.html", "w", encoding="utf-8") as f:
            f.write(str(soup))
        raise RuntimeError(f"Собрано слишком мало ссылок ({len(items)}) — смотри debug.html")

    with open("firmwares.json", "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    print(f"Успешно сохранено записей: {len(items)}")
