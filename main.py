import os


import re


import html


import urllib.parse


import requests


from datetime import datetime


from typing import Optional


from fastapi import FastAPI, HTTPException


from fastapi.responses import HTMLResponse


from fastapi.staticfiles import StaticFiles


from pydantic import BaseModel


from dotenv import load_dotenv





load_dotenv()





TURSO_URL = (os.getenv("TURSO_URL") or "").strip().replace("libsql://", "https://")


TURSO_TOKEN = (os.getenv("TURSO_TOKEN") or "").strip()


ADMIN_PIN = (os.getenv("ADMIN_PIN") or "1701").strip()





app = FastAPI(title="CollecTrek Web")


if os.path.isdir("static"):


    app.mount("/static", StaticFiles(directory="static"), name="static")








def _turso_arg(val):


    if val is None:


        return {"type": "null"}


    if isinstance(val, bool):


        return {"type": "integer", "value": "1" if val else "0"}


    if isinstance(val, int):


        return {"type": "integer", "value": str(val)}


    if isinstance(val, float):


        return {"type": "float", "value": val}


    return {"type": "text", "value": str(val)}








def turso_exec(sql: str, params: list = None) -> list:


    if not TURSO_URL or not TURSO_TOKEN:


        raise RuntimeError("Missing TURSO_URL or TURSO_TOKEN in environment")


    stmt = {"sql": sql}


    if params:


        stmt["args"] = [_turso_arg(p) for p in params]


    payload = {"requests": [{"type": "execute", "stmt": stmt}, {"type": "close"}]}


    resp = requests.post(


        f"{TURSO_URL}/v2/pipeline",


        headers={"Authorization": f"Bearer {TURSO_TOKEN}", "Content-Type": "application/json"},


        json=payload,


        timeout=20,


    )


    resp.raise_for_status()


    data = resp.json()


    res0 = data["results"][0]


    if res0.get("type") == "error":


        raise RuntimeError(res0.get("error", {}).get("message", "Turso SQL error"))


    exec_res = res0["response"]["result"]


    cols = [c["name"] for c in exec_res.get("cols", [])]


    rows = []


    for raw_row in exec_res.get("rows", []):


        row_dict = {}


        for idx, cell in enumerate(raw_row):


            val = cell.get("value") if cell.get("type") != "null" else None


            if cell.get("type") == "integer" and val is not None:


                try:


                    val = int(val)


                except ValueError:


                    pass


            row_dict[cols[idx]] = val


        rows.append(row_dict)


    return rows








def detect_columns():


    try:


        info = turso_exec("PRAGMA table_info(catalog_items);")


        all_cols = [r["name"] for r in info]


    except Exception:


        all_cols = [


            "id", "catalog_id", "title", "creator", "series_era", "sub_category",


            "parent_set", "series_num", "pub_date", "isbn", "publisher",


            "cover_artist", "page_count", "cover_url", "description", "status", "notes", "video_url"


        ]


    lower_map = {c.lower(): c for c in all_cols}


    return {


        "all": all_cols,


        "id": lower_map.get("id", "rowid"),


        "catalog_id": lower_map.get("catalog_id", ""),


        "title": lower_map.get("title", "title"),


        "creator": lower_map.get("creator", "creator"),


        "series": lower_map.get("series_era", "series_era"),


        "sub_category": lower_map.get("sub_category", lower_map.get("parent_set", "")),


        "parent_set": lower_map.get("parent_set", ""),


        "series_num": lower_map.get("series_num", "series_num"),


        "pub_date": lower_map.get("pub_date", "pub_date"),


        "isbn": lower_map.get("isbn", "isbn"),


        "publisher": lower_map.get("publisher", ""),


        "cover_artist": lower_map.get("cover_artist", ""),


        "page_count": lower_map.get("page_count", ""),


        "cover_url": lower_map.get("cover_url", ""),


        "description": lower_map.get("description", ""),


        "status": lower_map.get("status", "status"),


        "notes": lower_map.get("notes", "notes"),


        "video_url": lower_map.get("video_url", ""),


    }








COLS = detect_columns()








def _sub_expr() -> str:


    if COLS.get("sub_category") and COLS.get("parent_set") and COLS["sub_category"] != COLS["parent_set"]:


        return f'COALESCE(NULLIF(TRIM("{COLS["sub_category"]}"), \'\'), NULLIF(TRIM("{COLS["parent_set"]}"), \'\'), \'\')'


    if COLS.get("sub_category"):


        return f'TRIM(COALESCE("{COLS["sub_category"]}", \'\'))'


    return "''"








def query_filtered_items(


    q: str = "",


    view: str = "all",


    series: str = "",


    sub_series: str = "",


    author: str = "",


    artist: str = "",


    include_desc: bool = False,


):


    if include_desc:


        select_expr = "rowid AS _rowid, *" if COLS["id"] == "rowid" else "*"


    else:


        lite_cols = [c for c in COLS["all"] if c.lower() != "description"]


        quoted = ", ".join(f'"{c}"' for c in lite_cols)


        select_expr = f"rowid AS _rowid, {quoted}" if COLS["id"] == "rowid" else quoted





    where = []


    params = []





    st_col = f'LOWER(TRIM(COALESCE("{COLS["status"]}", \'\')))'


    if view == "owned":


        pass  # CT_CLIENT_SIDE_VIEW: handled locally in browser localStorage


    elif view == "reviewed":


        if COLS.get("video_url"):


            where.append(f'(TRIM(COALESCE("{COLS["video_url"]}", \'\')) != \'\' OR LOWER(COALESCE("{COLS["notes"]}", \'\')) LIKE \'%talk about trek: http%\')')


        else:


            where.append(f'LOWER(COALESCE("{COLS["notes"]}", \'\')) LIKE \'%talk about trek: http%\'')


    elif view == "wishlist":


        pass  # CT_CLIENT_SIDE_VIEW: handled locally in browser localStorage





    if series and series.strip() == "Talk About Trek Videos":


        if COLS.get("video_url"):


            where.append(f'(TRIM(COALESCE("{COLS["video_url"]}", \'\')) != \'\' OR LOWER(COALESCE("{COLS["notes"]}", \'\')) LIKE \'%talk about trek: http%\')')


        else:


            where.append(f'LOWER(COALESCE("{COLS["notes"]}", \'\')) LIKE \'%talk about trek: http%\'')


    elif series:


        where.append(f'TRIM(COALESCE("{COLS["series"]}", \'\')) = ?')


        params.append(series)


    if sub_series and COLS.get("sub_category"):


        where.append(f'{_sub_expr()} = ?')


        params.append(sub_series)


    if author:


        where.append(f'TRIM(COALESCE("{COLS["creator"]}", \'\')) = ?')


        params.append(author)


    if artist and COLS["cover_artist"]:


        where.append(f'TRIM(COALESCE("{COLS["cover_artist"]}", \'\')) = ?')


        params.append(artist)





    if q.strip():


        like = f"%{q.strip().lower()}%"


        search_fields = [COLS["title"], COLS["creator"], COLS["series"], COLS["isbn"], COLS["notes"]]


        for opt in ("catalog_id", "sub_category", "publisher", "cover_artist", "description"):


            if COLS.get(opt):


                search_fields.append(COLS[opt])


        or_parts = [f'LOWER(COALESCE("{col}", \'\')) LIKE ?' for col in search_fields]


        where.append(f"({' OR '.join(or_parts)})")


        params.extend([like] * len(or_parts))





    where_sql = f"WHERE {' AND '.join(where)}" if where else ""


    order_prefix = f'COALESCE("{COLS["catalog_id"]}", \'\'), ' if COLS.get("catalog_id") else ""


    sql = (


        f'SELECT {select_expr}, (SELECT u.consumed FROM user_copies u WHERE u.catalog_item_id = catalog_items.id LIMIT 1) AS consumed, (SELECT u.read_date FROM user_copies u WHERE u.catalog_item_id = catalog_items.id LIMIT 1) AS read_date, (SELECT u.rank_rating FROM user_copies u WHERE u.catalog_item_id = catalog_items.id LIMIT 1) AS rank_rating FROM catalog_items {where_sql} '


        f'ORDER BY {order_prefix}COALESCE("{COLS["series"]}", \'\'), COALESCE("{COLS["pub_date"]}", \'\'), COALESCE("{COLS["title"]}", \'\') ASC;'


    )


    return turso_exec(sql, params)











MINOR_WORDS = {


    "a", "an", "the", "and", "but", "or", "for", "nor",


    "on", "at", "to", "from", "by", "of", "in", "with", "as", "per", "via"


}


FORCE_UPPER = {


    "TOS", "TNG", "DS9", "VOY", "ENT", "DIS", "PIC", "SNW", "LD", "PRO", "SFA",


    "USS", "IKS", "I.K.S.", "NCC", "NX", "IDW", "DK", "RPG", "TV", "USA", "UK",


    "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII", "Q"


}


SPECIAL_EXACT = {


    "spock": "Spock", "trek": "Trek", "wreck": "Wreck", "starfleet": "Starfleet",


    "klingon": "Klingon", "romulan": "Romulan", "vulcan": "Vulcan", "ferengi": "Ferengi",


    "cardassian": "Cardassian", "bajoran": "Bajoran", "enterprise": "Enterprise",


    "voyager": "Voyager", "defiant": "Defiant", "discovery": "Discovery",


    "picard": "Picard", "janeway": "Janeway", "sisko": "Sisko", "kirk": "Kirk",


    "data": "Data", "worf": "Worf", "q'onos": "Qo'noS", "qo'nos": "Qo'noS"


}








def smart_title_case(title: str) -> str:


    if not title:


        return ""


    cleaned = re.sub(r"\s+", " ", title.replace("â€”", "—").replace("â€“", "–").strip())


    words = cleaned.split(" ")


    out = []


    after_break = True


    for idx, w in enumerate(words):


        is_last = idx == len(words) - 1


        m = re.match(r'^([("\'\[¿¡]*)(.*?)([)"\'\].,:;!?…]*)$', w)


        if not m or not m.group(2):


            out.append(w)


            after_break = bool(re.search(r"[:/–—-]$", w))


            continue


        lead, core, trail = m.groups()


        up, low = core.upper(), core.lower()


        if up in FORCE_UPPER:


            fixed = up


        elif low in SPECIAL_EXACT:


            fixed = SPECIAL_EXACT[low]


        elif re.match(r"^(Mc|Mac)[A-Z]", core) or re.match(r"^(De|La|Le|Van|Von|O')[A-Z]", core):


            fixed = core


        elif not (after_break or is_last) and low in MINOR_WORDS:


            fixed = low


        elif low.startswith("o'") and len(low) > 2:


            fixed = "O'" + low[2].upper() + low[3:]


        else:


            fixed = core[0].upper() + core[1:].lower()


        tok = f"{lead}{fixed}{trail}"


        out.append(tok)


        after_break = bool(re.search(r"[:/–—-]$", tok))


    return " ".join(out)








def normalize_person_name(raw: str) -> str:


    text = re.sub(r"\s+", " ", (raw or "").strip())


    text = re.sub(r"(?:,\s*|\s+\()(?:ed\.?|eds\.?|editor|editors|undifferentiated)\)?\s*$", "", text, flags=re.I)


    if not text:


        return ""


    parts = re.split(r"\s*;\s*|\s+and\s+|\s*&\s*", text)


    people = []


    for p in parts:


        p = p.strip(" ,")


        if not p:


            continue


        if "," in p:


            last_p, first_p = [x.strip() for x in p.split(",", 1)]


            if first_p and last_p and " " not in last_p:


                p = f"{first_p} {last_p}"


        words = []


        for tok in p.split(" "):


            low = tok.lower()


            if re.match(r"^([a-z]\.)+$", low):


                words.append(low.upper())


            elif low.startswith("mc") and len(low) > 2:


                words.append("Mc" + low[2].upper() + low[3:])


            elif low == "decandido":


                words.append("DeCandido")


            elif low in ("van", "von", "de", "del", "di", "da", "le", "la"):


                words.append(low.capitalize())


            else:


                words.append(tok[0].upper() + tok[1:] if tok else tok)


        formatted = " ".join(words)


        if formatted and formatted not in people:


            people.append(formatted)


    if len(people) <= 1:


        return people[0] if people else ""


    if len(people) == 2:


        return f"{people[0]} and {people[1]}"


    return ", ".join(people[:-1]) + f", and {people[-1]}"








class StatusUpdate(BaseModel):
    consumed: Optional[int] = None
    read_date: Optional[str] = None
    rank_rating: Optional[int] = None


    pin: str


    status: str


    notes: Optional[str] = None


    video_url: Optional[str] = None








class NewBookPayload(BaseModel):


    pin: str


    title: str


    creator: str = ""


    series_era: str = "Scanned / Added"


    sub_category: str = ""


    series_num: str = ""


    pub_date: str = ""


    isbn: str = ""


    publisher: str = ""


    cover_artist: str = ""


    page_count: Optional[int] = None


    cover_url: str = ""


    description: str = ""


    status: str = "Owned"


    notes: str = ""


    video_url: str = ""








@app.get("/api/filters")


def get_filters():


    series_rows = turso_exec(


        f'SELECT DISTINCT TRIM("{COLS["series"]}") AS v FROM catalog_items '


        f'WHERE TRIM(COALESCE("{COLS["series"]}", \'\')) != \'\' ORDER BY v ASC;'


    )


    author_rows = turso_exec(


        f'SELECT DISTINCT TRIM("{COLS["creator"]}") AS v FROM catalog_items '


        f'WHERE TRIM(COALESCE("{COLS["creator"]}", \'\')) != \'\' ORDER BY v ASC;'


    )


    artists = []


    if COLS["cover_artist"]:


        artist_rows = turso_exec(


            f'SELECT DISTINCT TRIM("{COLS["cover_artist"]}") AS v FROM catalog_items '


            f'WHERE TRIM(COALESCE("{COLS["cover_artist"]}", \'\')) != \'\' ORDER BY v ASC;'


        )


        artists = [r["v"] for r in artist_rows if r.get("v")]





    sub_map = {}


    if COLS.get("sub_category"):


        sub_rows = turso_exec(


            f'SELECT DISTINCT TRIM("{COLS["series"]}") AS s, {_sub_expr()} AS sub FROM catalog_items '


            f'WHERE TRIM(COALESCE("{COLS["series"]}", \'\')) != \'\' AND {_sub_expr()} != \'\' ORDER BY s ASC, sub ASC;'


        )


        for sr in sub_rows:


            if sr.get("s") and sr.get("sub"):


                sub_map.setdefault(sr["s"], []).append(sr["sub"])





    return {


        "series": [r["v"] for r in series_rows if r.get("v")],


        "subSeriesMap": sub_map,


        "authors": [r["v"] for r in author_rows if r.get("v")],


        "artists": artists,


        "colMap": COLS,


    }








@app.get("/api/suggest")


def suggest_items(q: str = ""):
    """Inline keyword suggestion search via Turso catalog_fts ranked by BM25 relevance."""
    import re as _re
    term_raw = (q or "").strip()
    if len(term_raw) < 2:
        return {"query": term_raw, "count": 0, "results": []}

    tokens = _re.findall(r"[A-Za-z0-9]+", term_raw)
    if not tokens:
        return {"query": term_raw, "count": 0, "results": []}

    fts_expr = " AND ".join(f"{tok}*" for tok in tokens)
    results = []
    try:
        rows = turso_exec(
            "SELECT c.* FROM catalog_fts f "
            "JOIN catalog_items c ON c.id = f.catalog_item_id "
            "WHERE catalog_fts MATCH ? "
            "ORDER BY f.rank LIMIT 40",
            [fts_expr],
        )
        results = rows if isinstance(rows, list) else []
    except Exception:
        like = f"%{term_raw}%"
        rows = turso_exec(
            "SELECT * FROM catalog_items "
            "WHERE title LIKE ? OR creator LIKE ? OR description LIKE ? OR notes LIKE ? "
            "ORDER BY title ASC LIMIT 40",
            [like, like, like, like],
        )
        results = rows if isinstance(rows, list) else []

    return {"query": term_raw, "count": len(results), "results": results}


def _ct_bump_daily_hit():
    global _CT_STATS_INIT_DONE
    try:
        if not _CT_STATS_INIT_DONE:
            turso_exec(
                "CREATE TABLE IF NOT EXISTS app_stats (day TEXT PRIMARY KEY, hits INTEGER NOT NULL DEFAULT 0);",
                []
            )
            _CT_STATS_INIT_DONE = True
        day = _ct_dt.now(_ct_tz.utc).strftime("%Y-%m-%d")
        turso_exec(
            "INSERT INTO app_stats (day, hits) VALUES (?, 1) ON CONFLICT(day) DO UPDATE SET hits = hits + 1;",
            [day]
        )
    except Exception:
        pass

@app.get("/api/stats")
def api_stats(key: str = ""):
    if key != _CT_STATS_KEY:
        raise HTTPException(status_code=403, detail="Forbidden")
    try:
        turso_exec(
            "CREATE TABLE IF NOT EXISTS app_stats (day TEXT PRIMARY KEY, hits INTEGER NOT NULL DEFAULT 0);",
            []
        )
        res = turso_exec("SELECT day, hits FROM app_stats ORDER BY day DESC LIMIT 30;", [])
        rows = []
        if isinstance(res, dict) and "rows" in res:
            for r in res["rows"]:
                rows.append({"day": r[0] if isinstance(r, (list, tuple)) else r.get("day"),
                             "hits": int(r[1] if isinstance(r, (list, tuple)) else r.get("hits", 0))})
        elif isinstance(res, list):
            for r in res:
                if isinstance(r, dict):
                    rows.append({"day": r.get("day"), "hits": int(r.get("hits", 0))})
                elif isinstance(r, (list, tuple)) and len(r) >= 2:
                    rows.append({"day": r[0], "hits": int(r[1])})
        total = sum(x["hits"] for x in rows)
        return {"ok": True, "total_hits_30d": total, "daily": rows}
    except Exception as e:
        return {"ok": False, "error": str(e)}

@app.get("/api/items")


def get_items(q: str = "", view: str = "all", series: str = "", sub_series: str = "", author: str = "", artist: str = ""):


    _ct_bump_daily_hit()
    rows = query_filtered_items(


        q=q, view=view, series=series, sub_series=sub_series, author=author, artist=artist, include_desc=False


    )


    # CT_SCRUB_ROWS: public 1.0 catalog starts clean (0 Owned / 0 Wishlist / 0 Read)
    for _r in rows:
        if isinstance(_r, dict):
            _r["status"] = ""
            _r["consumed"] = 0
            _r["notes"] = ""
            _r["read_date"] = None
            _r["rank_rating"] = None
    
    return {"items": rows, "colMap": COLS}








@app.get("/api/item/{item_id}")


def get_single_item(item_id: str):


    where_col = "rowid" if COLS["id"] == "rowid" else f'"{COLS["id"]}"'


    rows = turso_exec(f"SELECT rowid AS _rowid, * FROM catalog_items WHERE {where_col} = ? LIMIT 1;", [item_id])


    if not rows:


        raise HTTPException(status_code=404, detail="Item not found")


    return {"item": rows[0]}








@app.post("/api/item/{item_id}/status")


def update_item_status(item_id: str, body: StatusUpdate):
    """Read-only public Master Catalog: personal tracking stays on each device."""
    return {"ok": True, "local_only": True}

@app.post("/api/items")


def create_item(body: NewBookPayload):
    raise HTTPException(status_code=403, detail="Master catalog is read-only on web. Add new books from PC.")



    if body.pin.strip() != ADMIN_PIN:


        raise HTTPException(status_code=403, detail="Invalid PIN")


    col_values = {


        COLS["title"]: smart_title_case(body.title.strip()),


        COLS["creator"]: normalize_person_name(body.creator.strip()),


        COLS["series"]: body.series_era.strip() or "Scanned / Added",


        COLS["series_num"]: body.series_num.strip(),


        COLS["pub_date"]: body.pub_date.strip(),


        COLS["isbn"]: re.sub(r"[^0-9Xx]", "", body.isbn or ""),


        COLS["status"]: body.status.strip() or "Owned",


        COLS["notes"]: body.notes.strip(),


    }


    if COLS.get("sub_category") and body.sub_category.strip():


        col_values[COLS["sub_category"]] = body.sub_category.strip()


    if COLS.get("parent_set") and body.sub_category.strip():


        col_values[COLS["parent_set"]] = body.sub_category.strip()


    if COLS["publisher"]:


        col_values[COLS["publisher"]] = body.publisher.strip()


    if COLS["cover_artist"]:


        col_values[COLS["cover_artist"]] = body.cover_artist.strip()


    if COLS["page_count"] and body.page_count is not None:


        col_values[COLS["page_count"]] = body.page_count


    if COLS["cover_url"]:


        col_values[COLS["cover_url"]] = body.cover_url.strip()


    if COLS["description"]:


        col_values[COLS["description"]] = body.description.strip()


    if COLS.get("video_url") and body.video_url.strip():


        col_values[COLS["video_url"]] = body.video_url.strip()





    if "media_type" in [c.lower() for c in COLS["all"]]:


        col_values["media_type"] = "Book - Fiction"





    cols_sql = ", ".join(f'"{k}"' for k in col_values.keys())


    placeholders = ", ".join(["?"] * len(col_values))


    turso_exec(f"INSERT INTO catalog_items ({cols_sql}) VALUES ({placeholders});", list(col_values.values()))


    return {"ok": True}








def isbn13_to_10(isbn13: str) -> str:


    d = re.sub(r"[^0-9]", "", isbn13 or "")


    if len(d) != 13 or not d.startswith("978"):


        return ""


    core = d[3:12]


    total = sum((10 - i) * int(ch) for i, ch in enumerate(core))


    rem = 11 - (total % 11)


    chk = "0" if rem == 11 else ("X" if rem == 10 else str(rem))


    return core + chk








def isbn10_to_13(isbn10: str) -> str:


    d = re.sub(r"[^0-9Xx]", "", isbn10 or "").upper()


    if len(d) != 10:


        return ""


    core = "978" + d[:9]


    total = sum((1 if i % 2 == 0 else 3) * int(ch) for i, ch in enumerate(core))


    chk = (10 - (total % 10)) % 10


    return core + str(chk)








@app.get("/api/check_duplicate")


def check_duplicate(isbn: str = "", title: str = ""):


    clean = re.sub(r"[^0-9Xx]", "", isbn or "").upper()


    candidates = set()


    if clean:


        candidates.add(clean)


        if len(clean) == 13:


            i10 = isbn13_to_10(clean)


            if i10:


                candidates.add(i10)


        elif len(clean) == 10:


            i13 = isbn10_to_13(clean)


            if i13:


                candidates.add(i13)





    if candidates:


        norm_sql = f"REPLACE(REPLACE(UPPER(TRIM(COALESCE(\"{COLS['isbn']}\", ''))), '-', ''), ' ', '')"


        placeholders = ", ".join(["?"] * len(candidates))


        matches = turso_exec(


            f"SELECT rowid AS _rowid, * FROM catalog_items WHERE {norm_sql} IN ({placeholders}) LIMIT 5;",


            list(candidates),


        )


        if matches:


            return {"matches": matches, "matchedBy": "isbn"}





    clean_t = re.sub(r"\(.*?\)", "", title or "").strip().lower()


    clean_t = re.sub(r"^star trek:\s*", "", clean_t).strip()


    if len(clean_t) >= 4:


        matches = turso_exec(


            f"SELECT rowid AS _rowid, * FROM catalog_items WHERE LOWER(COALESCE(\"{COLS['title']}\", '')) LIKE ? LIMIT 5;",


            [f"%{clean_t}%"],


        )


        if matches:


            return {"matches": matches, "matchedBy": "title"}





    return {"matches": [], "matchedBy": None}








@app.get("/api/lookup/{isbn}")


def lookup_isbn_metadata(isbn: str):


    clean = re.sub(r"[^0-9Xx]", "", isbn or "")


    if not clean:


        raise HTTPException(status_code=400, detail="Invalid ISBN")


    out = {"isbn": clean}


    headers = {"User-Agent": "CollecTrek-Mobile/1.0"}





    try:


        r = requests.get(


            "https://www.googleapis.com/books/v1/volumes",


            params={"q": f"isbn:{clean}", "maxResults": 1},


            headers=headers,


            timeout=8,


        )


        if r.status_code == 200:


            items = r.json().get("items") or []


            if items:


                vi = items[0].get("volumeInfo") or {}


                imgs = vi.get("imageLinks") or {}


                cov = (imgs.get("large") or imgs.get("medium") or imgs.get("thumbnail") or "").replace("&edge=curl", "")


                if cov.startswith("http://"):


                    cov = "https://" + cov[7:]


                out.update({


                    "title": smart_title_case((vi.get("title") or "").strip()),


                    "creator": normalize_person_name(" and ".join(vi.get("authors") or [])),


                    "pub_date": str(vi.get("publishedDate") or "").strip(),


                    "publisher": (vi.get("publisher") or "").strip(),


                    "page_count": vi.get("pageCount"),


                    "cover_url": cov,


                    "description": (vi.get("description") or "").strip(),


                })


    except Exception:


        pass





    try:


        r = requests.get(f"https://openlibrary.org/isbn/{clean}.json", headers=headers, timeout=7)


        if r.status_code == 200:


            d = r.json()


            if not out.get("title"):


                out["title"] = smart_title_case((d.get("title") or "").strip())


            if not out.get("pub_date"):


                out["pub_date"] = str(d.get("publish_date") or "").strip()


            if not out.get("publisher") and d.get("publishers"):


                out["publisher"] = str(d["publishers"][0]).strip()


            if not out.get("page_count") and d.get("number_of_pages"):


                out["page_count"] = d.get("number_of_pages")


            if not out.get("creator"):


                names = []


                for a in d.get("authors") or []:


                    key = a.get("key")


                    if key:


                        ar = requests.get(f"https://openlibrary.org{key}.json", headers=headers, timeout=5)


                        if ar.status_code == 200 and ar.json().get("name"):


                            names.append(ar.json()["name"].strip())


                out["creator"] = normalize_person_name(" and ".join(names))


            if not out.get("cover_url"):


                ol_cov = f"https://covers.openlibrary.org/b/isbn/{clean}-L.jpg?default=false"


                hr = requests.head(ol_cov, headers=headers, timeout=5, allow_redirects=True)


                if hr.status_code == 200:


                    out["cover_url"] = ol_cov


    except Exception:


        pass





    return out








@app.get("/print", response_class=HTMLResponse)


def printable_checklist(


    q: str = "", view: str = "all", series: str = "", sub_series: str = "", author: str = "", artist: str = "", desc: int = 0


):


    rows = query_filtered_items(


        q=q, view=view, series=series, sub_series=sub_series, author=author, artist=artist, include_desc=bool(desc)


    )


    grouped = {}


    for r in rows:


        ser = (r.get(COLS["series"]) or "Uncategorized").strip()


        sub = (r.get(COLS["sub_category"]) or r.get(COLS["parent_set"]) or "").strip() if COLS.get("sub_category") else ""


        group_label = f"{ser} — {sub}" if sub else ser


        grouped.setdefault(group_label, []).append(r)





    blocks = []


    for grp_name in sorted(grouped.keys()):


        trs = []


        for r in grouped[grp_name]:


            st = str(r.get(COLS["status"]) or "").strip().lower()


            chk = "&#9745;" if st in ("owned", "yes", "1", "true", "have") else "&#9744;"


            cid = html.escape(str(r.get(COLS["catalog_id"]) or r.get(COLS["series_num"]) or ""))


            title = html.escape(str(r.get(COLS["title"]) or ""))


            creator = html.escape(str(r.get(COLS["creator"]) or ""))


            pub = html.escape(str(r.get(COLS["publisher"]) or "")) if COLS.get("publisher") else ""


            pdate = html.escape(str(r.get(COLS["pub_date"]) or ""))


            isbn = html.escape(str(r.get(COLS["isbn"]) or ""))


            syn_html = ""


            if desc and COLS["description"] and r.get(COLS["description"]):


                raw_d = str(r[COLS["description"]]).strip()


                short_d = html.escape(raw_d[:360] + ("..." if len(raw_d) > 360 else ""))


                syn_html = f'<div class="syn">{short_d}</div>'


            trs.append(


                f"<tr><td class='c'>{chk}</td><td class='m'>{cid}</td><td><strong>{title}</strong>{syn_html}</td>"


                f"<td>{creator}</td><td>{pub}</td><td>{pdate}</td><td class='m'>{isbn}</td></tr>"


            )


        blocks.append(


            f"<h2>{html.escape(grp_name)} ({len(grouped[grp_name])})</h2>"


            f"<table><thead><tr><th>Have</th><th>ID</th><th>Title</th><th>Author</th><th>Publisher</th><th>Date</th><th>ISBN</th></tr></thead>"


            f"<tbody>{''.join(trs)}</tbody></table>"


        )





    stamp = datetime.now().strftime("%Y-%m-%d %I:%M %p")


    return f"""<!DOCTYPE html>


<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">


<title>CollecTrek Printable List</title>


<style>


  body {{ font-family: Arial, sans-serif; color: #111; margin: 18px; font-size: 9.5pt; }}


  .bar {{ background: #f1f5f9; border: 1px solid #cbd5e1; padding: 10px; border-radius: 6px; margin-bottom: 14px; display: flex; justify-content: space-between; align-items: center; }}


  .bar button {{ background: #0f172a; color: #fff; border: none; padding: 8px 14px; border-radius: 5px; font-weight: bold; }}


  h1 {{ margin: 0 0 4px 0; font-size: 16pt; }}


  h2 {{ background: #e2e8f0; padding: 5px 8px; font-size: 11pt; margin: 16px 0 6px 0; border-left: 4px solid #0f172a; }}


  table {{ width: 100%; border-collapse: collapse; }}


  th, td {{ border-bottom: 1px solid #cbd5e1; padding: 5px 6px; text-align: left; vertical-align: top; }}


  td.c {{ width: 28px; text-align: center; font-size: 12pt; }}


  td.m {{ font-family: monospace; font-size: 8.5pt; white-space: nowrap; }}


  .syn {{ font-size: 8.5pt; color: #334155; margin-top: 3px; }}


  @media print {{ .bar {{ display: none; }} }}


</style>

<style id="ctHideEmptyBar">
  #suggestBox:empty {{ display: none !important; padding: 0 !important; border: none !important; min-height: 0 !important; }}
  #suggestBox { max-width: 100vw; box-sizing: border-box; }
</style>



<style id="ctFullHeightBgFix">
  html, body {
    min-height: 100vh !important;
    min-height: 100dvh !important;
    background-attachment: fixed !important;
    background-repeat: no-repeat !important;
    margin: 0 !important;
  }
  main, #app, .container, #results, #listWrap {
    border-bottom: none !important;
    box-shadow: none !important;
  }
  #suggestBox:empty {
    display: none !important;
    padding: 0 !important;
    border: none !important;
    min-height: 0 !important;
  }
</style>



<style id="ctBorgBarKiller">
  html {
    background: #0B0D13 !important;
    min-height: 100vh !important;
    min-height: 100dvh !important;
  }
  body {
    background: transparent !important;
    min-height: 100vh !important;
    min-height: 100dvh !important;
    margin: 0 !important;
    padding-bottom: 80px !important;
  }
  #results {
    background: transparent !important;
    border: none !important;
  }
  #suggestBox:empty {
    display: none !important;
  }
</style>

</head><body>

<style>
  @media print {{ .ct-print-nav {{ display: none !important; }} }}
  .ct-print-nav {{
    position: sticky; top: 0; z-index: 9999;
    display: flex; gap: 10px; align-items: center; justify-content: space-between;
    padding: 10px 14px; background: #0B0D13; border-bottom: 2px solid #FF9900;
    font-family: system-ui, -apple-system, sans-serif;
  }}
  .ct-print-nav button {{
    padding: 8px 14px; border-radius: 8px; border: 1px solid #FF9900;
    background: #1a1306; color: #FF9900; font-weight: 800; font-size: 0.85rem; cursor: pointer;
  }}
  .ct-print-nav .ct-print-btn {{
    border-color: #66CCFF; background: #081822; color: #66CCFF;
  }}
</style>
<div class="ct-print-nav">
  <button type="button" onclick="if (history.length > 1) history.back(); else window.location.href='/';">&#10005; CLOSE / BACK</button>
</div>



  <div class="bar"><span>{len(rows)} books listed ({stamp})</span></div>


  <h1>CollecTrek Checklist</h1>


  {''.join(blocks)}


</body></html>"""










from fastapi.responses import Response as _ProxyResponse
import urllib.request as _urllib_req



@app.post("/api/event")
async def log_app_event(request: Request):
    """Log anonymous visit or pwa_install events to Turso and sync app_stats."""
    try:
        body = await request.json()
        event = str(body.get("event", "")).strip().lower()
        if event not in ("visit", "pwa_install"):
            return {"ok": False, "error": "invalid_event"}

        turso_exec(
            "CREATE TABLE IF NOT EXISTS app_events ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "event TEXT NOT NULL, "
            "created_at TEXT DEFAULT (datetime('now')))",
            [],
        )
        turso_exec("INSERT INTO app_events (event) VALUES (?)", [event])

        day = _ct_dt.now(_ct_tz.utc).strftime("%Y-%m-%d")
        turso_exec(
            "CREATE TABLE IF NOT EXISTS app_stats ("
            "day TEXT PRIMARY KEY, hits INTEGER NOT NULL DEFAULT 0, installs INTEGER NOT NULL DEFAULT 0)",
            [],
        )
        if event == "visit":
            turso_exec(
                "INSERT INTO app_stats (day, hits, installs) VALUES (?, 1, 0) "
                "ON CONFLICT(day) DO UPDATE SET hits = hits + 1",
                [day],
            )
        else:
            turso_exec(
                "INSERT INTO app_stats (day, hits, installs) VALUES (?, 0, 1) "
                "ON CONFLICT(day) DO UPDATE SET installs = installs + 1",
                [day],
            )
        return {"ok": True, "event": event, "day": day}
    except Exception as e:
        return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})


@app.get("/api/stats")
def get_app_stats():
    """Return total logged visits and PWA installs from Turso."""
    try:
        res = turso_exec("SELECT event, COUNT(*) FROM app_events GROUP BY event", [])
        rows = res.get("rows", []) if isinstance(res, dict) else (res or [])
        counts = {"visit": 0, "pwa_install": 0}
        for row in rows:
            if isinstance(row, dict):
                ev = str(row.get("event", ""))
                ct = int(row.get("count", row.get("COUNT(*)", 0)) or 0)
            else:
                ev = str(row[0].get("value") if isinstance(row[0], dict) else row[0])
                ct = int(row[1].get("value") if isinstance(row[1], dict) else row[1])
            counts[ev] = ct

        stats_res = turso_exec(
            "SELECT COALESCE(SUM(hits), 0), COALESCE(SUM(installs), 0) FROM app_stats",
            [],
        )
        s_rows = stats_res.get("rows", []) if isinstance(stats_res, dict) else (stats_res or [])
        if s_rows:
            r0 = s_rows[0]
            if isinstance(r0, dict):
                counts["app_stats_hits"] = int(list(r0.values())[0] or 0)
                counts["app_stats_installs"] = int(list(r0.values())[1] or 0)
            else:
                v0 = r0[0].get("value") if isinstance(r0[0], dict) else r0[0]
                v1 = r0[1].get("value") if isinstance(r0[1], dict) else r0[1]
                counts["app_stats_hits"] = int(v0 or 0)
                counts["app_stats_installs"] = int(v1 or 0)
        return counts
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})

@app.get("/api/img")
def api_img_proxy(url: str):
    if not url or "static.wikia.nocookie.net" not in url:
        return _ProxyResponse(status_code=400)
    try:
        req = _urllib_req.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with _urllib_req.urlopen(req, timeout=10) as resp:
            ctype = resp.headers.get("Content-Type", "image/jpeg")
            return _ProxyResponse(
                content=resp.read(),
                media_type=ctype,
                headers={"Cache-Control": "public, max-age=86400"},
            )
    except Exception:
        return _ProxyResponse(status_code=404)

@app.get("/api/commendations")
def api_commendations(mode: str = "COLLECTED", scope: str = "SERIES", sort: str = "pct", series_filter: str = ""):
    """Return Collected or Read progress breakdowns from Turso (no video_url/TAT clutter)."""
    import re
    mode = mode.upper().strip()
    scope = scope.upper().strip()
    series_filter = (series_filter or "").strip()
    sort = sort.lower().strip()

    rows_data = turso_exec(
        """
        SELECT
            ci.id,
            COALESCE(ci.series_era, '') AS series_era,
            COALESCE(ci.sub_category, '') AS sub_category,
            COALESCE(ci.creator, '') AS creator,
            COALESCE(ci.pub_date, '') AS pub_date,
            COALESCE(ci.release_year, '') AS release_year,
            0 AS is_owned,
            MAX(CASE WHEN uc.consumed IN (1, '1', 'Read', 'Yes', 'true', 'True') THEN 1 ELSE 0 END) AS is_read
        FROM catalog_items ci
        LEFT JOIN user_copies uc ON uc.catalog_item_id = ci.id
        GROUP BY ci.id
        """
    )

    def extract_decade(raw_date, raw_year):
        for val in (raw_year, raw_date):
            mm = re.search(r"\b(19[6-9]\d|20[0-2]\d)\b", str(val or ""))
            if mm:
                yr = int(mm.group(1))
                return f"{(yr // 10) * 10}s"
        return "Unknown"

    buckets = {}
    for r in rows_data:
        if isinstance(r, dict):
            series = str(r.get("series_era") or "").strip() or "Unclassified"
            subseries = str(r.get("sub_category") or "").strip() or "Standalone"
            author = str(r.get("creator") or "").strip() or "Unknown"
            pub_date = r.get("pub_date")
            release_year = r.get("release_year")
            owned = int(r.get("is_owned") or 0)
            read = int(r.get("is_read") or 0)
        else:
            series = str(r[1] or "").strip() or "Unclassified"
            subseries = str(r[2] or "").strip() or "Standalone"
            author = str(r[3] or "").strip() or "Unknown"
            pub_date = r[4]
            release_year = r[5]
            owned = int(r[6] or 0)
            read = int(r[7] or 0)

        if scope == "SERIES":
            key = series
        elif scope == "SUBSERIES":
            key = subseries
        elif scope == "DECADE":
            key = extract_decade(pub_date, release_year)
        elif scope == "AUTHORS":
            key = author
        else:
            key = "All Catalog Titles"

        if key not in buckets:
            buckets[key] = [0, 0]
        buckets[key][1] += 1
        if mode == "READ":
            buckets[key][0] += read
        else:
            buckets[key][0] += owned

    items = []
    for label, (done, total) in buckets.items():
        if scope == "AUTHORS" and total < 3:
            continue
        pct = round((done / max(1, total)) * 100.0, 1)
        items.append({
            "label": label,
            "done": done,
            "total": total,
            "pct": pct,
            "remaining": max(0, total - done),
        })

    if sort == "alpha":
        items.sort(key=lambda x: x["label"].lower())
    elif sort == "remaining":
        items.sort(key=lambda x: (x["remaining"] == 0, x["remaining"], -x["pct"]))
    elif sort == "owned":
        items.sort(key=lambda x: (-x["done"], -x["pct"]))
    else:
        items.sort(key=lambda x: (-x["pct"], -x["done"], x["label"].lower()))

    if scope == "AUTHORS":
        items = items[:40]

    total_done = sum(x["done"] for x in items) if scope != "ALL" else (items[0]["done"] if items else 0)
    total_all = sum(x["total"] for x in items) if scope != "ALL" else (items[0]["total"] if items else 0)

    return {
        "mode": mode,
        "scope": scope,
        "sort": sort,
        "total_done": total_done,
        "total_all": total_all,
        "overall_pct": round((total_done / max(1, total_all)) * 100.0, 1),
        "items": items,
    }

@app.get("/", response_class=HTMLResponse)


def index():


    return """<!DOCTYPE html>


<html lang="en">


<head>


  <meta charset="UTF-8">


  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">


  <title>CollecTrek</title>


  <link rel="manifest" href="/static/manifest.json">


  <meta name="theme-color" content="#0B0D13">


  <script src="https://unpkg.com/html5-qrcode@2.3.8/html5-qrcode.min.js" defer></script>


  <style>


    * { box-sizing: border-box; }


    body { margin: 0; background: #0B0D13; color: #ECE6DC; font-family: "Segoe UI", -apple-system, BlinkMacSystemFont, Roboto, sans-serif; }


    header { background: #11151F; border-bottom: 2px solid #C88A4B; padding: 12px 16px; display: flex; justify-content: space-between; align-items: center; gap: 10px; position: sticky; top: 0; z-index: 20; }


    header h1 { margin: 0; font-size: 1.15rem; color: #E2B475; letter-spacing: 0.8px; font-weight: 800; }


    .hdr-btns { display: flex; gap: 6px; }


    button { background: #A685AB; color: #0B0D13; border: none; border-radius: 12px; padding: 7px 12px; font-weight: 800; font-size: 0.84rem; cursor: pointer; letter-spacing: 0.3px; }


    button:hover { background: #C3A6C7; }


    button.primary { background: #D99B52; color: #0B0D13; }


    button.primary:hover { background: #E8B372; }


    button.green { background: #7FA3CF; color: #0B0D13; }


    button.green:hover { background: #9FBCE0; }


    button.blue { background: #8FA8D6; color: #0B0D13; }


    button.blue:hover { background: #ADC2E8; }


    button.active { background: #D99B52; color: #0B0D13; box-shadow: 0 0 0 2px #F3EFE6 inset; }


    .controls { padding: 10px 12px; display: flex; flex-direction: column; gap: 8px; background: #11151F; border-bottom: 1px solid #242C3D; }


    .row { display: flex; gap: 6px; flex-wrap: wrap; }


    input, select, textarea { background: #141925; color: #F5F2EB; border: 2px solid #7E9AC7; border-radius: 10px; padding: 8px 10px; font-size: 0.92rem; width: 100%; }


    input:focus, select:focus, textarea:focus { outline: none; border-color: #D99B52; background: #192030; }


    select:disabled { opacity: 0.45; border-color: #364156; }


    .filters select { flex: 1; min-width: 110px; }


    #statsBar { font-size: 0.82rem; color: #E2B475; font-weight: 700; padding: 2px 2px; }


    #results { padding: 10px 12px 70px 12px; display: flex; flex-direction: column; gap: 8px; }


    .card { background: #141925; border: 1px solid #2A3447; border-left: 4px solid #C88A4B; border-radius: 10px; padding: 10px; display: flex; gap: 10px; align-items: center; cursor: pointer; }


    .card:active { border-color: #D99B52; background: #192030; }


    .thumb { width: 46px; height: 70px; border-radius: 6px; object-fit: cover; background: #0B0D13; border: 1px solid #3A465E; flex-shrink: 0; }


    .card-body { flex: 1; min-width: 0; }


    .card-title { font-weight: 700; font-size: 0.98rem; color: #F3EFE6; margin-bottom: 3px; }


    .card-meta { font-size: 0.82rem; color: #B8B2A6; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }


    .badge { font-size: 0.72rem; font-weight: 800; padding: 3px 8px; border-radius: 999px; flex-shrink: 0; letter-spacing: 0.3px; }


    .badge.owned { background: rgba(127, 163, 207, 0.18); color: #9FBCE0; border: 1px solid #7FA3CF; }


    .badge.wish { background: rgba(217, 155, 82, 0.18); color: #E2B475; border: 1px solid #D99B52; }


    .modal { display: none; position: fixed; inset: 0; background: rgba(5, 7, 11, 0.84); z-index: 10050; overflow-y: auto; padding: 16px 12px; }


    .modal.open { display: block; }


    .sheet { background: #11151F; border: 2px solid #9E7FA3; border-radius: 14px; max-width: 520px; margin: 0 auto; padding: 16px; }


    .sheet-top { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; border-bottom: 1px solid #242C3D; padding-bottom: 8px; }


    .sheet-top h2 { margin: 0; font-size: 1.08rem; color: #E2B475; font-weight: 800; }


    .detail-head { display: flex; gap: 12px; margin-bottom: 12px; }


    .detail-cover { width: 92px; height: 140px; border-radius: 7px; object-fit: cover; background: #0B0D13; border: 1px solid #C88A4B; flex-shrink: 0; }


    .syn-box { background: #0E121B; border: 1px solid #242C3D; border-radius: 8px; padding: 10px; font-size: 0.88rem; line-height: 1.48; color: #E6DFD3; margin: 10px 0; max-height: 180px; overflow-y: auto; }


    #reader { width: 100%; border-radius: 8px; overflow: hidden; margin-bottom: 10px; }


    .field { margin-bottom: 8px; }


    .field label { display: block; font-size: 0.78rem; color: #B8B2A6; margin-bottom: 3px; font-weight: 700; }


  </style>


  <link rel="stylesheet" href="/static/lcars_web.css?v=6" />




<style id="ctBorgBarKillerLive">
  html, body {
    background-color: #0B0D13;
    background-image: none !important;
    min-height: 100vh !important;
    min-height: 100dvh !important;
    margin: 0 !important;
    overflow-x: hidden !important;
  }
  body {
    padding-bottom: 80px !important;
  }
  #results, #loadMoreBtn, #suggestBox:empty {
    background: transparent !important;
    border: none !important;
    box-shadow: none !important;
  }
  #suggestBox:empty {
    display: none !important;
    padding: 0 !important;
    min-height: 0 !important;
  }

  /* Compact Print & Scan buttons on narrow phone screens only (tablet/desktop unchanged) */
  @media (max-width: 600px) {
    header button,
    header a,
    #scanBtn,
    #printBtn,
    button[onclick*="print" i],
    button[onclick*="scan" i],
    a[href*="print" i] {
      font-size: 0.70rem !important;
      padding: 5px 8px !important;
      letter-spacing: 0.02em !important;
      white-space: nowrap !important;
    }
    header {
      gap: 6px !important;
      padding: 8px 10px !important;
      flex-wrap: wrap !important;
    }
  }

  /* borg-green-glow: subtle Borg cube emerald accent along bottom seam */
  body { border-bottom: 2px solid rgba(51, 204, 153, 0.45); box-shadow: inset 0 -12px 24px rgba(51, 204, 153, 0.08); }
</style>

</head>


<body>


  <header>


    <h1>COLLECTREK</h1>


    <div class="hdr-btns">


<button id="ctBulkBtn" type="button" onclick="ctToggleBulkMode()" style="padding:7px 14px;font-size:0.78rem;font-weight:800;border-radius:8px;border:1px solid #66CCFF;background:#081822;color:#66CCFF;white-space:nowrap;letter-spacing:0.04em;height:34px;display:inline-flex;align-items:center;">SELECT</button>


      


    </div>


  </header>





  <div class="controls">


    <div class="row">


      <button id="btn-all" class="active" onclick="setView('all')">All</button>


      <button id="btn-owned" onclick="setView('owned')">Owned</button>


      <button id="btn-wishlist" onclick="setView('wishlist')">Wishlist</button>
        <button id="btn-read" onclick="setView('read')">Read</button>

      <button id="logsRowBtn" type="button" onclick="openCommendations()" style="margin-left:auto;padding:6px 11px;font-size:0.78rem;font-weight:900;border-radius:8px;border:1.5px solid #FF9900;background:#261a06;color:#FFAE33;box-shadow:0 0 8px rgba(255,153,0,0.28);letter-spacing:0.04em;white-space:nowrap;">LOGS</button>


      


    </div>


    <input id="searchInput" type="search" placeholder="Search ID, title, author, series, sub-series, ISBN..." oninput="debouncedLoad()">



    <div class="row filters">


      <select id="seriesFilter" onchange="onSeriesChange()"><option value="">All Series</option><option value="Talk About Trek Videos">Talk About Trek Videos</option></select>


      <select id="subSeriesFilter" onchange="loadItems()" disabled><option value="">No Sub-Series</option></select>


      <select id="authorFilter" onchange="loadItems()"><option value="">All Authors</option></select>


      <select id="artistFilter" onchange="loadItems()"><option value="">All Cover Artists</option></select>


    </div>


    <div id="statsBar">Connecting to Turso...</div>


  </div>





  <div id="results">Loading catalog...</div>


  <div style="text-align:center;padding-bottom:24px;">


    <button id="loadMoreBtn" style="display:none;" onclick="renderMore()">Load More</button>


  </div>





  <!-- Detail Modal -->


  <div id="detailModal" class="modal">


    <div class="sheet">


      <div class="sheet-top">


        <div style="font-size:0.7rem;font-weight:900;letter-spacing:1.8px;color:#FF9900;margin-bottom:2px;">ARCHIVE ENTRY</div>
        <h2 id="dTitle">Book Details</h2>


        <button onclick="closeModal('detailModal')">Close</button>


      </div>


      <div class="detail-head">


        <img referrerpolicy="no-referrer" id="dCover" class="detail-cover" src="" alt="" style="display:none;">


        <div>


          <div id="dAuthor" style="font-weight:700;margin-bottom:4px;"></div>


          <div id="dSeries" style="font-size:0.84rem;color:#8FB8DE;margin-bottom:4px;"></div>


          <div id="dMeta" style="font-size:0.8rem;color:#B8B2A6;line-height:1.4;"></div>


        </div>


      </div>


      <div id="dSynopsisWrap" style="display:none;">


        <div style="font-size:0.78rem;color:#E2B475;font-weight:700;">SYNOPSIS</div>


        <div id="dSynopsis" class="syn-box" style="max-height:240px;overflow-y:auto;overflow-x:hidden;line-height:1.5;padding:10px 12px 16px 12px;background:#0d111a;border:1px solid #2b3242;border-radius:8px;box-sizing:border-box;margin-bottom:10px;position:relative;"></div>


      </div>


      <div id="dTatMediaCard" style="display:none; background:#121620; border:1px solid #C88A4B; border-radius:10px; padding:10px; margin:8px 0;">


        <a id="dTatThumbLink" href="#" target="_blank" rel="noopener" style="display:block; text-decoration:none;">


          <img referrerpolicy="no-referrer" id="dTatThumbImg" src="" alt="Talk About Trek Video Thumbnail" style="width:100%; aspect-ratio:16/9; object-fit:cover; border-radius:7px; border:1px solid #3A2E1E; display:block;" />


        </a>


        <a id="dTatWatchBtn" href="#" target="_blank" rel="noopener" style="display:block; text-align:center; margin-top:8px; background:#D99B52; color:#0B0D13; font-weight:800; padding:9px 12px; border-radius:8px; text-decoration:none; font-size:0.9rem;">


          &#9654; WATCH TALK ABOUT TREK


        </a>


      </div>


      <div class="field">


        <div id="dVideoUrlWrap" style="display:none;"><label>Talk About Trek Video URL</label>


        <input id="dVideoUrl" placeholder="https://www.youtube.com/watch?v=..." oninput="refreshDetailVideoCard()" /></div>


      </div>


      <div class="field">


        <label>My Notes</label>


        
      <div style="background:#121620; border:1px solid #364156; border-radius:10px; padding:10px; margin:8px 0;">
        <div style="display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:8px; margin-bottom:8px;">
          <label style="display:flex; align-items:center; gap:6px; font-weight:800; color:#FFCC99; font-size:0.86rem; cursor:pointer;">
            <input type="checkbox" id="dReadChk" style="width:18px; height:18px; accent-color:#FF9900;" /> READ
          </label>
          <input type="text" id="dReadDate" placeholder="Read Date (YYYY-MM-DD)" style="width:155px; padding:5px 8px; border-radius:6px; border:1px solid #446699; background:#0B0D13; color:#F5F2EB; font-size:0.8rem;" />
        </div>
        <div style="display:flex; align-items:center; gap:8px;">
          <span style="font-size:0.8rem; font-weight:800; color:#99AACC;">RANK:</span>
          <div id="dRankPips" style="display:flex; align-items:center; gap:5px; cursor:pointer;">
            <span class="m-pip" data-r="1" onclick="setMobileRank(1)" style="width:9px;height:9px;border-radius:50%;display:inline-block;border:1px solid #FFCC66;background:#1A1F2E;"></span>
            <span class="m-pip" data-r="2" onclick="setMobileRank(2)" style="width:9px;height:9px;border-radius:50%;display:inline-block;border:1px solid #FFCC66;background:#1A1F2E;"></span>
            <span class="m-pip" data-r="3" onclick="setMobileRank(3)" style="width:9px;height:9px;border-radius:50%;display:inline-block;border:1px solid #FFCC66;background:#1A1F2E;"></span>
            <span class="m-pip" data-r="4" onclick="setMobileRank(4)" style="width:9px;height:9px;border-radius:50%;display:inline-block;border:1px solid #FFCC66;background:#1A1F2E;"></span>
          </div>
          <span id="dRankLabel" style="font-size:0.76rem; color:#E2B475; font-weight:700; margin-left:4px;">Unranked</span>
        </div>
      </div>

        <textarea id="dNotes" rows="2" placeholder="Edition, condition, signed copy..."></textarea>


      </div>


      <div class="row" style="margin-top:10px;">


        <button class="green" style="flex:1;" onclick="saveDetailStatus('Owned')">Mark Owned</button>


        <button class="primary" style="flex:1;" onclick="saveDetailStatus('Wishlist')">Mark Wishlist</button>
        <button type="button" style="padding:0 12px;border-radius:8px;border:1px solid #4b5563;background:#141821;color:#9ca3af;font-weight:700;cursor:pointer;" onclick="saveDetailStatus('')">Clear</button>


      </div>


    </div>


  </div>





  <!-- Scanner & Add Modal -->


  <div id="scanModal" class="modal">


    <div class="sheet">


      <div class="sheet-top">


        <h2>Scan Barcode / Add Book</h2>


        <button onclick="closeScanner()">Close</button>


      </div>


      <div id="reader"></div>


      <div class="row" style="margin-bottom:10px;">


        <input id="manualIsbn" placeholder="Enter or scan ISBN / UPC..." style="flex:1;">


        <button class="blue" onclick="lookupIsbn()">Lookup</button>


      </div>


      <div id="dupAlert" style="display:none;padding:10px;border-radius:8px;margin-bottom:10px;font-size:0.86rem;line-height:1.4;"></div>


      <div id="scanMsg" style="font-size:0.82rem;color:#8FB8DE;margin-bottom:8px;"></div>


      <div class="field"><label>Title</label><input id="addTitle"></div>


      <div class="field"><label>Author</label><input id="addCreator"></div>


      <div class="row">


        <div class="field" style="width:115px;"><label>Series</label><select id="addSeries" onchange="onAddSeriesChange()"></select></div>


        <div class="field" style="flex:1;"><label>Sub-Series</label><select id="addSubSeries"></select></div>


        <div class="field" style="width:68px;"><label>#</label><input id="addNum"></div>


      </div>


      <div class="row">


        <div class="field" style="flex:1;"><label>Publisher</label><input id="addPublisher"></div>


        <div class="field" style="width:110px;"><label>Pub Date</label><input id="addPubDate"></div>


      </div>


      <div class="field"><label>Cover URL</label><input id="addCoverUrl"></div>


      <div class="field"><label>Synopsis</label><textarea id="addDesc" rows="2"></textarea></div>


      <div class="row" style="margin-top:10px;">


        <button class="green" style="flex:1;" onclick="submitNewBook('Owned')">+ Add to Owned</button>


        <button class="primary" style="flex:1;" onclick="submitNewBook('Wishlist')">+ Add to Wishlist</button>


      </div>


    </div>


  </div>





  <script>


    let currentView = 'all';


    let allItems = [];


    let renderedCount = 0;


    let colMap = {};


    let subSeriesMap = {};


    let activeBook = null;


    let adminPin = localStorage.getItem('collectrek_pin') || '';


    let searchTimer = null;


    let qrScanner = null;





    function updatePinButton() {


      const btn = document.getElementById('pinBtn');


      if (!btn) return; btn.textContent = adminPin ? 'Unlocked' : 'Unlock Edit';


      if (adminPin) btn.classList.add('green'); else btn.classList.remove('green');


    }





    function promptPin() {


      const p = '';


      if (p !== null) {


        adminPin = p.trim();


        localStorage.setItem('collectrek_pin', adminPin);


        updatePinButton();


      }


    }





    function setView(view) {


      currentView = view;


      ['all', 'owned', 'wishlist'].forEach(v => document.getElementById('btn-' + v).classList.remove('active'));


      document.getElementById('btn-' + view).classList.add('active');


      loadItems();


    }





    function openPrintableList() {


      const q = document.getElementById('searchInput').value;


      const series = document.getElementById('seriesFilter').value;


      const subSeries = document.getElementById('subSeriesFilter').value;


      const author = document.getElementById('authorFilter').value;


      const artist = document.getElementById('artistFilter').value;


      const includeDesc = confirm('Include book synopses on the printable checklist? OK = Yes, Cancel = Compact List') ? 1 : 0;


      const url = `/print?view=${encodeURIComponent(currentView)}&q=${encodeURIComponent(q)}&series=${encodeURIComponent(series)}&sub_series=${encodeURIComponent(subSeries)}&author=${encodeURIComponent(author)}&artist=${encodeURIComponent(artist)}&desc=${includeDesc}`;


      window.location.href = url;


    }





    function extractVideoUrl(item) {


      if (!item) return '';


      const direct = (colMap.video_url && item[colMap.video_url]) ? String(item[colMap.video_url]).trim() : '';


      if (direct.startsWith('http')) return direct;


      const notes = (colMap.notes && item[colMap.notes]) ? String(item[colMap.notes]) : '';


      const m = notes.match(/https?:\\/\\/(?:www\\.)?(?:youtube\\.com\\/watch\\?v=|youtu\\.be\\/)[A-Za-z0-9_-]+/);


      return m ? m[0] : '';


    }





    function extractYouTubeId(url) {


      if (!url) return '';


      const m = url.match(/(?:v=|youtu\\.be\\/|\\/shorts\\/)([A-Za-z0-9_-]{11})/);


      return m ? m[1] : '';


    }





    function refreshDetailVideoCard() {


      const card = document.getElementById('dTatMediaCard');


      const url = (document.getElementById('dVideoUrl').value || '').trim();


      const vid = extractYouTubeId(url);


      if (url && url.startsWith('http')) {


        document.getElementById('dTatThumbLink').href = url;


        document.getElementById('dTatWatchBtn').href = url;


        const img = document.getElementById('dTatThumbImg');


        if (vid) {


          img.src = `https://i.ytimg.com/vi/${vid}/mqdefault.jpg`;


          img.style.display = 'block';


        } else {


          img.style.display = 'none';


        }


        card.style.display = 'block';


      } else {


        card.style.display = 'none';


      }


    }





    
    function isItemWishlist(statusVal) {
      const s = (statusVal || '').toString().trim().toLowerCase();
      return ['wishlist', 'wishlisted', 'want'].includes(s);
    }

    function isItemOwned(statusVal) {


      const s = (statusVal || '').toString().trim().toLowerCase();


      return ['owned', 'yes', '1', 'true', 'have'].includes(s);


    }





    function debouncedLoad() {


      clearTimeout(searchTimer);


      searchTimer = setTimeout(loadItems, 260);


    }





    function onSeriesChange() {


      const ser = document.getElementById('seriesFilter').value;


      const subSel = document.getElementById('subSeriesFilter');


      subSel.innerHTML = '';


      const subs = (ser && subSeriesMap[ser]) ? subSeriesMap[ser] : [];


      if (subs.length > 0) {


        const allOpt = document.createElement('option');


        allOpt.value = '';


        allOpt.textContent = 'All Sub-Series';


        subSel.appendChild(allOpt);


        subs.forEach(s => { const o = document.createElement('option'); o.value = s; o.textContent = s; subSel.appendChild(o); });


        subSel.disabled = false;


      } else {


        const noneOpt = document.createElement('option');


        noneOpt.value = '';


        noneOpt.textContent = 'No Sub-Series';


        subSel.appendChild(noneOpt);


        subSel.disabled = true;


      }


      loadItems();


    }





    async function loadFilters() {


      try {


        const res = await fetch('/api/filters');


        if (!res.ok) return;


        const data = await res.json();


        colMap = data.colMap || colMap;


        subSeriesMap = data.subSeriesMap || {};


        const sSel = document.getElementById('seriesFilter');


        (data.series || []).forEach(s => { const o = document.createElement('option'); o.value = s; o.textContent = s; sSel.appendChild(o); });


        const aSel = document.getElementById('authorFilter');


        (data.authors || []).forEach(a => { const o = document.createElement('option'); o.value = a; o.textContent = a; aSel.appendChild(o); });


        const artSel = document.getElementById('artistFilter');


        (data.artists || []).forEach(ar => { const o = document.createElement('option'); o.value = ar; o.textContent = ar; artSel.appendChild(o); });


      } catch (e) {


        console.warn('Filter warning:', e);


      }


    }





    async function loadItems() {


      const container = document.getElementById('results');


      container.innerHTML = 'Loading catalog...';


      try {


        const q = document.getElementById('searchInput').value;


        const series = document.getElementById('seriesFilter').value;


        const subSeries = document.getElementById('subSeriesFilter').value;


        const author = document.getElementById('authorFilter').value;


        const artist = document.getElementById('artistFilter').value;


        const res = await fetch(`/api/items?view=${encodeURIComponent(currentView)}&q=${encodeURIComponent(q)}&series=${encodeURIComponent(series)}&sub_series=${encodeURIComponent(subSeries)}&author=${encodeURIComponent(author)}&artist=${encodeURIComponent(artist)}`);


        if (!res.ok) {


          const txt = await res.text();


          throw new Error(`HTTP ${res.status}: ${txt.slice(0, 180)}`);


        }


        const data = await res.json();


        allItems = data.items || [];


        colMap = data.colMap || colMap;


        renderedCount = 0;


        container.innerHTML = '';





        const _ctAllMerged = allItems.map(it => (typeof _ctApplyLocal === 'function' ? _ctApplyLocal(it) : it));
        const _ctIsWish = (v) => (typeof isItemWishlist === 'function' ? isItemWishlist(v) : ['wishlist','wishlisted','want'].includes((v || '').toString().trim().toLowerCase()));
        const _ctStatusOf = (it) => (it && (it.status !== undefined ? it.status : it[colMap.status])) || '';
        const ownedCnt = _ctAllMerged.filter(it => isItemOwned(_ctStatusOf(it))).length;
        const wishCnt = _ctAllMerged.filter(it => _ctIsWish(_ctStatusOf(it))).length;
        const _ctActiveView = (typeof currentView !== 'undefined' ? currentView : 'all');
        if (_ctActiveView === 'owned') {
          allItems = _ctAllMerged.filter(it => isItemOwned(_ctStatusOf(it)));
        } else if (_ctActiveView === 'wishlist') {
          allItems = _ctAllMerged.filter(it => _ctIsWish(_ctStatusOf(it)));
        } else if ((typeof currentView !== 'undefined' && currentView === 'read') || (typeof view !== 'undefined' && view === 'read') || (typeof activeTab !== 'undefined' && activeTab === 'read') || (typeof currentTab !== 'undefined' && currentTab === 'read')) {
          const _rl = (typeof _ctLoadLocal === 'function') ? _ctLoadLocal() : {};
          allItems = _ctAllMerged.filter(it => {
            const _idK = (it && it.id !== undefined && it.id !== null) ? String(it.id).trim() : '';
            const _catK = (it && it.catalog_id !== undefined && it.catalog_id !== null) ? String(it.catalog_id).trim() : '';
            const _ctK = (typeof _ctKey === 'function') ? _ctKey(it) : '';
            const cid = String((colMap.catalog_id && it[colMap.catalog_id]) || it[colMap.id] || _catK || _idK || '').trim().toUpperCase();
            const loc = _rl[_idK] || _rl[_catK] || _rl[_ctK] || _rl[cid] || {};
            const v = (loc.consumed !== undefined) ? loc.consumed : ((loc.read !== undefined) ? loc.read : ((loc.is_read !== undefined) ? loc.is_read : it.consumed));
            return ['1', 'true', 'read', 'yes'].includes(String(v ?? '').trim().toLowerCase());
          });
        } else {
          allItems = _ctAllMerged;
        }
        const _sbLocal = (typeof _ctLoadLocal === 'function') ? _ctLoadLocal() : {};
        const _sbSrc = (typeof _ctAllMerged !== 'undefined' && Array.isArray(_ctAllMerged) && _ctAllMerged.length) ? _ctAllMerged : allItems;
        const readCnt = _sbSrc.filter(it => {
          const _idK = (it && it.id !== undefined && it.id !== null) ? String(it.id).trim() : '';
          const _catK = (it && it.catalog_id !== undefined && it.catalog_id !== null) ? String(it.catalog_id).trim() : '';
          const _ctK = (typeof _ctKey === 'function') ? _ctKey(it) : '';
          const cid = String((colMap.catalog_id && it[colMap.catalog_id]) || it[colMap.id] || _catK || _idK || '').trim().toUpperCase();
          const loc = _sbLocal[_idK] || _sbLocal[_catK] || _sbLocal[_ctK] || _sbLocal[cid] || {};
          const v = (loc.consumed !== undefined) ? loc.consumed : ((loc.read !== undefined) ? loc.read : it.consumed);
          return ['1', 'true', 'read', 'yes'].includes(String(v ?? '').trim().toLowerCase());
        }).length;
        document.getElementById('statsBar').textContent = `Showing ${allItems.length} books | Owned: ${ownedCnt} | Wishlist: ${wishCnt} | Read: ${readCnt}`;


        renderMore();


      } catch (err) {


        container.innerHTML = `<div style="background:#1e293b;border:1px solid #ef4444;color:#fca5a5;padding:12px;border-radius:10px;"><strong>Catalog Load Error:</strong> ${err.message}</div>`;


      }


    }





    function renderMore() {


      const container = document.getElementById('results');


      const slice = allItems.slice(renderedCount, renderedCount + 80);


      slice.forEach((item, offset) => {


        const idx = renderedCount + offset;


        const owned = isItemOwned((item && (item[colMap.status] || item.status)) || '');


        const tatUrl = extractVideoUrl(item);


        const tatBadge = tatUrl ? ' <span style="background:rgba(217,155,82,0.2);color:#E8B372;border:1px solid #C88A4B;border-radius:6px;padding:1px 6px;font-size:0.72rem;font-weight:800;">? TALKED ABOUT</span>' : '';


        const catId = (colMap.catalog_id && item[colMap.catalog_id]) ? `[${item[colMap.catalog_id]}] ` : '';


        const title = item[colMap.title] || 'Untitled';


        const author = item[colMap.creator] || '';


        const series = item[colMap.series] || '';


        const subVal = (colMap.sub_category && item[colMap.sub_category]) || (colMap.parent_set && item[colMap.parent_set]) || '';


        const subCat = subVal ? ` (${subVal})` : '';


        const num = item[colMap.series_num] ? ` #${item[colMap.series_num]}` : '';


        const pub = (colMap.publisher && item[colMap.publisher]) ? ` • ${item[colMap.publisher]}` : '';


        const pages = (colMap.page_count && item[colMap.page_count]) ? ` • ${item[colMap.page_count]}p` : '';


        const cov = colMap.cover_url ? (item[colMap.cover_url] || '') : '';





        const card = document.createElement('div');


        card.className = 'card';
        if (colMap.catalog_id && item[colMap.catalog_id]) {
          card.setAttribute('data-cid', String(item[colMap.catalog_id]).trim().toUpperCase());
        }


        card.onclick = () => openDetail(idx);





        if (cov) {


          const img = document.createElement('img');


          img.className = 'thumb';


          img.loading = 'eager';


          img.src = safeCoverUrl(cov);


          img.onerror = () => { img.style.display = 'none'; };


          card.appendChild(img);


        }





        const body = document.createElement('div');


        body.className = 'card-body';


        body.innerHTML = `<div class="card-title"><span style="color:#E2B475;font-size:0.8rem;">${escapeHtml(catId)}</span>${escapeHtml(title)}</div>` +


          `<div class="card-meta">${escapeHtml(series + subCat + num)}${author ? ' • ' + escapeHtml(author) : ''}${escapeHtml(pub + pages)}</div>`;


        card.appendChild(body);





        const badge = document.createElement('span');


        badge.className = 'badge ' + (owned ? 'owned' : 'wish');


        badge.textContent = owned ? 'Owned' : 'Wishlist';


        card.appendChild(badge);





        container.appendChild(card);


      });


      renderedCount += slice.length;


      document.getElementById('loadMoreBtn').style.display = renderedCount < allItems.length ? 'inline-block' : 'none';


    }





    function escapeHtml(str) {


      return String(str || '').replace(/[&<>"']/g, m => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[m]));


    }





    
    let _mobileRank = 0;
    const _RANK_NAMES = ['Unranked', 'Ensign', 'Lieutenant', 'Commander', 'Captain'];
    function setMobileRank(r) {
      _mobileRank = (_mobileRank === r) ? 0 : r;
      document.querySelectorAll('#dRankPips .m-pip').forEach(el => {
        const idx = Number(el.getAttribute('data-r'));
        el.style.background = (idx <= _mobileRank) ? '#FFCC66' : '#1A1F2E';
      });
      const lbl = document.getElementById('dRankLabel');
      if (lbl) lbl.textContent = _RANK_NAMES[_mobileRank] || 'Unranked';
      try {
        if (typeof activeBook !== 'undefined' && activeBook && typeof _ctLoadLocal === 'function' && typeof _ctSaveLocal === 'function') {
          const cid = String((colMap.catalog_id && activeBook[colMap.catalog_id]) || activeBook[colMap.id] || activeBook.catalog_id || activeBook.id || '').trim().toUpperCase();
          if (cid) {
            const store = _ctLoadLocal();
            store[cid] = Object.assign({}, store[cid] || {}, { rank: _mobileRank });
            _ctSaveLocal(store);
          }
        }
      } catch (_) {}
    }

    
  function safeCoverUrl(u) {
    u = String(u || '').trim();
    if (!u) return '';
    if (u.includes('static.wikia.nocookie.net')) return '/api/img?url=' + encodeURIComponent(u);
    return u;
  }

    function openDetail(idx) {


      activeBook = allItems[idx];


      if (!activeBook) return;


      document.getElementById('dTitle').textContent = activeBook[colMap.title] || 'Book Details';


      document.getElementById('dAuthor').textContent = activeBook[colMap.creator] || 'Unknown Author';


      const cid = (colMap.catalog_id && activeBook[colMap.catalog_id]) ? `${activeBook[colMap.catalog_id]} • ` : '';


      const ser = activeBook[colMap.series] || '';


      const subVal = (colMap.sub_category && activeBook[colMap.sub_category]) || (colMap.parent_set && activeBook[colMap.parent_set]) || '';


      const subCat = subVal ? ` (${subVal})` : '';


      const num = activeBook[colMap.series_num] ? ` #${activeBook[colMap.series_num]}` : '';


      document.getElementById('dSeries').textContent = cid + ser + subCat + num;





      const metaParts = [];


      if (colMap.cover_artist && activeBook[colMap.cover_artist]) metaParts.push(`Cover Art: ${activeBook[colMap.cover_artist]}`);



      if (colMap.publisher && activeBook[colMap.publisher]) metaParts.push(`Publisher: ${activeBook[colMap.publisher]}`);


      if (activeBook[colMap.pub_date]) metaParts.push(`Published: ${activeBook[colMap.pub_date]}`);


      if (colMap.page_count && activeBook[colMap.page_count]) metaParts.push(`Pages: ${activeBook[colMap.page_count]}`);


      if (activeBook[colMap.isbn]) metaParts.push(`ISBN: ${activeBook[colMap.isbn]}`);
      if (activeBook.avg_value && Number(activeBook.avg_value) > 0) metaParts.push(`Est. Value: $${Number(activeBook.avg_value).toFixed(2)}`);


      document.getElementById('dMeta').innerHTML = metaParts.map(escapeHtml).join('<br>');





      const cov = colMap.cover_url ? (activeBook[colMap.cover_url] || '') : '';


      const img = document.getElementById('dCover');


      if (cov) { img.src = safeCoverUrl(cov); img.style.display = 'block'; } else { img.style.display = 'none'; }





      const _openCid = String((colMap.catalog_id && activeBook[colMap.catalog_id]) || activeBook[colMap.id] || activeBook.catalog_id || activeBook.id || '').trim().toUpperCase();
      const _openAltId = String((colMap.id && activeBook[colMap.id]) || activeBook.id || '').trim().toUpperCase();
      const _openStore = (typeof _ctLoadLocal === 'function') ? _ctLoadLocal() : {};
      const _openLoc = (_openCid && _openStore[_openCid]) ? _openStore[_openCid] : ((_openAltId && _openStore[_openAltId]) ? _openStore[_openAltId] : {});
      document.getElementById('dNotes').value = (_openLoc.notes !== undefined ? _openLoc.notes : (activeBook[colMap.notes] || ''));
      const rc = document.getElementById('dReadChk');
      const _isReadVal = (_openLoc.consumed !== undefined) ? _openLoc.consumed : ((_openLoc.read !== undefined) ? _openLoc.read : ((_openLoc.is_read !== undefined) ? _openLoc.is_read : activeBook.consumed));
      if (rc) rc.checked = ['1', 'true', 'read', 'yes'].includes(String(_isReadVal ?? '').trim().toLowerCase());
      const rd = document.getElementById('dReadDate');
      if (rd) rd.value = (_openLoc.read_date !== undefined ? _openLoc.read_date : (activeBook.read_date || ''));
      _mobileRank = 0;
      const _savedRank = Number((_openLoc.rank_rating !== undefined ? _openLoc.rank_rating : (_openLoc.rank !== undefined ? _openLoc.rank : activeBook.rank_rating)) || 0);
      setMobileRank(_savedRank);
      if (typeof refreshDetailVideoCard === 'function') refreshDetailVideoCard();


      document.getElementById('dVideoUrl').value = extractVideoUrl(activeBook);


      refreshDetailVideoCard();


      const synWrap = document.getElementById('dSynopsisWrap');


      synWrap.style.display = 'none';


      document.getElementById('detailModal').classList.add('open');





      const itemId = activeBook[colMap.id] || activeBook._rowid;


      if (itemId && colMap.description) {


        fetch(`/api/item/${encodeURIComponent(itemId)}`)


          .then(r => r.ok ? r.json() : null)


          .then(d => {


            if (!d || !d.item || !activeBook) return;


            const fetchedVid = extractVideoUrl(d.item);


            if (fetchedVid && !document.getElementById('dVideoUrl').value) { document.getElementById('dVideoUrl').value = fetchedVid; refreshDetailVideoCard(); }


            const fullSyn = (d.item[colMap.description] || '').trim();


            if (fullSyn) {


              document.getElementById('dSynopsis').textContent = fullSyn;


              synWrap.style.display = 'block';


            }


          })


          .catch(() => {});


      }


    }





    function closeModal(id) {
      if (id === 'detailModal' && window._ctSkipAutoSave) { window._ctSkipAutoSave = false; document.getElementById(id).classList.remove('open'); return; }
      if (id === 'detailModal' && typeof activeBook !== 'undefined' && activeBook) {
        try {
          const cid = String((colMap.catalog_id && activeBook[colMap.catalog_id]) || activeBook[colMap.id] || activeBook.catalog_id || activeBook.id || '').trim().toUpperCase();
          if (cid && typeof _ctLoadLocal === 'function' && typeof _ctSaveLocal === 'function') {
            const notes = (document.getElementById('dNotes') && document.getElementById('dNotes').value) || '';
            const readEl = document.getElementById('dReadChk') || document.getElementById('dRead') || document.getElementById('dConsumed');
            const consumed = readEl ? (readEl.checked ? 1 : 0) : (activeBook.consumed ? 1 : 0);
            const read_date = (document.getElementById('dReadDate') && document.getElementById('dReadDate').value) || '';
            const rank_rating = (typeof _mobileRank !== 'undefined') ? Number(_mobileRank || 0) : 0;
            const store = _ctLoadLocal();
            store[cid] = Object.assign({}, store[cid] || {}, {
              notes: notes,
              consumed: consumed,
              read: consumed,
              is_read: consumed,
              read_date: read_date,
              rank_rating: rank_rating,
              rank: rank_rating,
              updated_at: new Date().toISOString()
            });
            _ctSaveLocal(store);
            activeBook.consumed = consumed;
            activeBook.notes = notes;
            activeBook.read_date = read_date;
            activeBook.rank_rating = rank_rating;
            if (typeof loadItems === 'function') loadItems();
          }
        } catch (_) {}
      }


      document.getElementById(id).classList.remove('open');


    }





    async function saveDetailStatus(newStatus) {
      if (!activeBook) return;
      if (newStatus === '') {
        try {
          const cid = String((colMap.catalog_id && activeBook[colMap.catalog_id]) || activeBook[colMap.id] || activeBook.catalog_id || activeBook.id || '').trim().toUpperCase();
          const altId = String((colMap.id && activeBook[colMap.id]) || activeBook.id || '').trim().toUpperCase();
          if (typeof _ctLoadLocal === 'function' && typeof _ctSaveLocal === 'function') {
            const store = _ctLoadLocal();
            if (cid) delete store[cid];
            if (altId) delete store[altId];
            _ctSaveLocal(store);
          }
          activeBook[colMap.status] = '';
          activeBook.consumed = 0;
          activeBook.notes = '';
          activeBook.read_date = '';
          activeBook.rank_rating = 0;
          _mobileRank = 0;
          const nEl = document.getElementById('dNotes'); if (nEl) nEl.value = '';
          const rEl = document.getElementById('dReadChk'); if (rEl) rEl.checked = false;
          const dEl = document.getElementById('dReadDate'); if (dEl) dEl.value = '';
          if (typeof setMobileRank === 'function') setMobileRank(0);
          window._ctSkipAutoSave = true;
        } catch (_) {}
        if (typeof closeModal === 'function') closeModal('detailModal');
        if (typeof loadItems === 'function') loadItems();
        return;
      }
      const notes = (document.getElementById('dNotes') && document.getElementById('dNotes').value) || '';
      const readEl = document.getElementById('dReadChk') || document.getElementById('dRead') || document.getElementById('dConsumed');
      const consumed = readEl ? (readEl.checked ? 1 : 0) : (activeBook.consumed ? 1 : 0);
      const readDateEl = document.getElementById('dReadDate');
      const read_date = readDateEl ? readDateEl.value : (activeBook.read_date || '');
      const rank_rating = (typeof _mobileRank !== 'undefined') ? Number(_mobileRank || 0) : Number(activeBook.rank_rating || 0);

      if (typeof _ctSetLocalEntry === 'function') {
        _ctSetLocalEntry(activeBook, {
          status: newStatus,
          consumed: consumed,
          read_date: read_date,
          rank_rating: rank_rating,
          notes: notes
        });
      }
      activeBook[colMap.status] = newStatus;
      activeBook.consumed = consumed;
      activeBook.notes = notes;
      activeBook.read_date = read_date;
      activeBook.rank_rating = rank_rating;
      if (typeof closeModal === 'function') closeModal('detailModal');
      if (typeof loadItems === 'function') loadItems();
    }

    function populateAddSeriesDropdown(selectedSeries = 'REF', selectedSub = '') {


      const sSel = document.getElementById('addSeries');


      const existingOpts = Array.from(document.getElementById('seriesFilter').options)


        .map(o => o.value).filter(Boolean);


      const _defSeries = (typeof DEFAULT_SERIES_LIST !== 'undefined' && Array.isArray(DEFAULT_SERIES_LIST)) ? DEFAULT_SERIES_LIST : [];
      const merged = Array.from(new Set([..._defSeries, ...existingOpts]));


      sSel.innerHTML = '';


      merged.forEach(code => {


        const opt = document.createElement('option');


        opt.value = code;


        opt.textContent = code;


        sSel.appendChild(opt);


      });


      if (selectedSeries && merged.includes(selectedSeries)) {


        sSel.value = selectedSeries;


      }


      onAddSeriesChange(selectedSub);


    }





    function onAddSeriesChange(preselectSub = '') {


      const ser = document.getElementById('addSeries').value;


      const subSel = document.getElementById('addSubSeries');


      subSel.innerHTML = '';


      const noneOpt = document.createElement('option');


      noneOpt.value = '';


      noneOpt.textContent = '(None / General)';


      subSel.appendChild(noneOpt);





      const subs = (ser && subSeriesMap[ser]) ? subSeriesMap[ser] : [];


      subs.forEach(sub => {


        const opt = document.createElement('option');


        opt.value = sub;


        opt.textContent = sub;


        subSel.appendChild(opt);


      });


      if (preselectSub) {


        subSel.value = preselectSub;


      }


    }





    function cleanBookTitleJS(raw) {


      if (!raw) return '';


      const minor = new Set(['a','an','the','and','but','or','for','nor','on','at','to','from','by','of','in','with','as']);


      const forceUp = new Set(['TOS','TNG','DS9','VOY','ENT','DIS','PIC','SNW','LD','PRO','SFA','USS','IKS','NCC','NX','IDW','DK','RPG','TV','II','III','IV','V','VI','VII','VIII','IX','X']);


      const words = raw.replace(/\\s+/g, ' ').trim().split(' ');


      let afterBreak = true;


      return words.map((w, idx) => {


        const isLast = idx === words.length - 1;


        const m = w.match(/^([("\'\\[]*)(.*?)([)"\'\\].,:;!?…]*)$/);


        if (!m || !m[2]) return w;


        const [, lead, core, trail] = m;


        const up = core.toUpperCase();


        const low = core.toLowerCase();


        let fixed = core;


        if (forceUp.has(up)) fixed = up;


        else if (low === 'trek') fixed = 'Trek';


        else if (low === 'wreck') fixed = 'Wreck';


        else if (low === 'spock') fixed = 'Spock';


        else if (low === 'starfleet') fixed = 'Starfleet';


        else if (!afterBreak && !isLast && minor.has(low)) fixed = low;


        else fixed = core[0].toUpperCase() + core.slice(1).toLowerCase();


        const out = lead + fixed + trail;


        afterBreak = /[:/–—-]$/.test(out);


        return out;


      }).join(' ');


    }





    function openAddModal() {


      document.getElementById('scanMsg').textContent = '';


      const alertBox = document.getElementById('dupAlert');


      alertBox.style.display = 'none';


      alertBox.innerHTML = '';


      populateAddSeriesDropdown('REF', '');


      document.getElementById('scanModal').classList.add('open');


    }





    function openExistingMatch(itemObj) {


      closeScanner();


      const targetId = itemObj[colMap.id] || itemObj._rowid;


      let idx = allItems.findIndex(it => (it[colMap.id] || it._rowid) == targetId);


      if (idx < 0) {


        allItems.unshift(itemObj);


        idx = 0;


      }


      openDetail(idx);


    }





    function showDuplicateAlert(matches, matchedBy) {


      const m = matches[0];


      const owned = isItemOwned((m && (m[colMap.status] || m.status)) || '');


      const alertBox = document.getElementById('dupAlert');


      alertBox.style.display = 'block';


      alertBox.style.background = owned ? 'rgba(127,163,207,0.18)' : 'rgba(217,155,82,0.18)';


      alertBox.style.border = owned ? '2px solid #7FA3CF' : '2px solid #D99B52';


      alertBox.style.color = '#f8fafc';


      const label = owned ? 'ALREADY OWNED IN YOUR COLLECTION' : 'ALREADY IN YOUR CATALOG (WISHLIST)';


      const badgeColor = owned ? '#9FBCE0' : '#E2B475';


      const title = escapeHtml(m[colMap.title] || 'Untitled');


      const author = escapeHtml(m[colMap.creator] || '');


      const series = escapeHtml(m[colMap.series] || '');


      const reason = matchedBy === 'isbn' ? 'Matched by ISBN' : 'Possible title match in catalog';


      alertBox.innerHTML =


        `<div style="font-weight:800;color:${badgeColor};margin-bottom:4px;">${label}</div>` +


        `<div><strong>${title}${tatBadge}</strong>${author ? ' — ' + author : ''}</div>` +


        `<div style="font-size:0.78rem;color:#cbd5e1;margin:3px 0 8px 0;">${series} • ${reason}</div>` +


        `<button type="button" class="${owned ? 'green' : 'primary'}" style="width:100%;" id="openMatchBtn">View / Edit Existing Record (Avoid Duplicate)</button>`;


      document.getElementById('openMatchBtn').onclick = () => openExistingMatch(m);


    }





    function openScanner() {


      openAddModal();


      if (typeof Html5Qrcode === 'undefined') {


        document.getElementById('scanMsg').textContent = 'Camera library still loading — enter ISBN manually or retry in a second.';


        return;


      }


      try {


        const eanFormats = typeof Html5QrcodeSupportedFormats !== 'undefined'


          ? [Html5QrcodeSupportedFormats.EAN_13, Html5QrcodeSupportedFormats.EAN_8]


          : undefined;


        qrScanner = new Html5Qrcode('reader', eanFormats ? { formatsToSupport: eanFormats } : undefined);


        qrScanner.start(


          { facingMode: 'environment' },


          { fps: 12, qrbox: { width: 260, height: 120 } },


          (decodedText) => {


            const digits = decodedText.replace(/[^0-9]/g, '');


            if (digits.length === 12 || (digits.length === 13 && !digits.startsWith('978') && !digits.startsWith('979'))) {


              document.getElementById('scanMsg').textContent = `Ignored retail UPC (${digits}) — scan the 978 ISBN barcode (usually inside the front cover).`;


              return;


            }


            document.getElementById('manualIsbn').value = digits;


            closeScannerCameraOnly();


            lookupIsbn();


          },


          () => {}


        ).catch(err => {


          document.getElementById('scanMsg').textContent = 'Camera unavailable: ' + err;


        });


      } catch (e) {


        document.getElementById('scanMsg').textContent = 'Scanner init notice: ' + e.message;


      }


    }





    function closeScannerCameraOnly() {


      if (qrScanner) {


        qrScanner.stop().then(() => qrScanner.clear()).catch(() => {});


        qrScanner = null;


      }


    }





    function closeScanner() {


      closeScannerCameraOnly();


      closeModal('scanModal');


    }





    async function lookupIsbn() {


      const raw = document.getElementById('manualIsbn').value.replace(/[^0-9Xx]/g, '').toUpperCase();


      if (!raw) return;


      const alertBox = document.getElementById('dupAlert');


      alertBox.style.display = 'none';


      // Instant local catalog match -> close scanner & jump straight to Archive Entry
      const _localPool = (typeof _ctAllMerged !== 'undefined' && Array.isArray(_ctAllMerged) && _ctAllMerged.length)
        ? _ctAllMerged
        : (typeof allItems !== 'undefined' && Array.isArray(allItems) ? allItems : []);
      const _isbnMatch = _localPool.find(it => {
        const itIsbn = String(it.isbn || it.upc || '').replace(/[^0-9Xx]/g, '').toUpperCase();
        return itIsbn && itIsbn === raw;
      });
      if (_isbnMatch) {
        if (typeof closeScannerCameraOnly === 'function') closeScannerCameraOnly();
        if (typeof closeScanModal === 'function') closeScanModal();
        else document.getElementById('scanModal').classList.remove('open');
        if (typeof openDetail === 'function') openDetail(_isbnMatch.id || _isbnMatch.catalog_id);
        return;
      }

      document.getElementById('scanMsg').textContent = 'Checking your full Turso catalog (ISBN-10 & ISBN-13)...';





      try {


        const dupRes = await fetch(`/api/check_duplicate?isbn=${encodeURIComponent(raw)}`);


        if (dupRes.ok) {


          const dupData = await dupRes.json();


          if (dupData.matches && dupData.matches.length > 0 && dupData.matchedBy === 'isbn') {


            document.getElementById('scanMsg').textContent = '';


            showDuplicateAlert(dupData.matches, 'isbn');


            return;


          }


        }


      } catch (e) {


        console.warn('Duplicate check warning:', e);


      }





      document.getElementById('scanMsg').textContent = 'Not matched by ISBN — checking Google Books & Open Library...';


      try {


        const res = await fetch(`/api/lookup/${encodeURIComponent(raw)}`);


        const d = await res.json();


        if (d.title) document.getElementById('addTitle').value = cleanBookTitleJS(d.title);


        if (d.creator) document.getElementById('addCreator').value = d.creator;


        if (d.publisher) document.getElementById('addPublisher').value = d.publisher;


        if (d.pub_date) document.getElementById('addPubDate').value = d.pub_date;


        if (d.cover_url) document.getElementById('addCoverUrl').value = d.cover_url;


        if (d.description) document.getElementById('addDesc').value = d.description;


        document.getElementById('scanMsg').textContent = d.title ? 'Metadata loaded!' : 'Not found online — enter details below.';





        if (d.title) {


          const titleCheck = await fetch(`/api/check_duplicate?title=${encodeURIComponent(d.title)}`);


          if (titleCheck.ok) {


            const tData = await titleCheck.json();


            if (tData.matches && tData.matches.length > 0) {


              showDuplicateAlert(tData.matches, 'title');


            }


          }


        }


      } catch (e) {


        document.getElementById('scanMsg').textContent = 'Lookup error: ' + e.message;


      }


    }





    async function submitNewBook(status) {


      /* PIN gate removed for 1.0 local mode */


      const title = document.getElementById('addTitle').value.trim();


      if (!title) { alert('Title is required.'); return; }

      const _normIsbn = (document.getElementById('manualIsbn').value || '').replace(/[^0-9Xx]/g, '').toUpperCase();
      const _normTitle = title.toLowerCase().replace(/[^a-z0-9]/g, '');
      const _pool = (typeof _ctAllMerged !== 'undefined' && Array.isArray(_ctAllMerged) && _ctAllMerged.length)
        ? _ctAllMerged
        : (typeof allItems !== 'undefined' && Array.isArray(allItems) ? allItems : []);
      const _existing = _pool.find(it => {
        const itIsbn = String(it.isbn || it.upc || '').replace(/[^0-9Xx]/g, '').toUpperCase();
        const itTitle = String(it.title || '').toLowerCase().replace(/[^a-z0-9]/g, '');
        return (_normIsbn && itIsbn && itIsbn === _normIsbn) || (_normTitle && itTitle && itTitle === _normTitle);
      });
      if (_existing) {
        const _cid = String(_existing.catalog_id || _existing.id || '').toUpperCase();
        if (_cid) {
          const _store = (typeof _ctLoadLocal === 'function') ? _ctLoadLocal() : JSON.parse(localStorage.getItem(typeof _CT_LOCAL_KEY !== 'undefined' ? _CT_LOCAL_KEY : 'ct_local_v1') || '{}');
          _store[_cid] = Object.assign({}, _store[_cid] || {}, { status: status, updated_at: new Date().toISOString() });
          if (typeof _ctSaveLocal === 'function') { _ctSaveLocal(_store); } else { localStorage.setItem(_CT_LOCAL_KEY, JSON.stringify(_store)); }
        }
        closeScanModal();
        if (typeof loadItems === 'function') loadItems();
        if (typeof openDetail === 'function') openDetail(_existing.id || _existing.catalog_id);
        return;
      }

      alert('Not found in the master catalog. New books can only be added from PC.'); return;
      const res = await fetch('/api/items', {


        method: 'POST',


        headers: { 'Content-Type': 'application/json' },


        body: JSON.stringify({


          pin: adminPin,


          title,


          creator: document.getElementById('addCreator').value.trim(),


          series_era: document.getElementById('addSeries').value.trim() || 'Scanned / Added',


          sub_category: document.getElementById('addSubSeries').value.trim(),


          series_num: document.getElementById('addNum').value.trim(),


          publisher: document.getElementById('addPublisher').value.trim(),


          pub_date: document.getElementById('addPubDate').value.trim(),


          isbn: document.getElementById('manualIsbn').value.trim(),


          cover_url: document.getElementById('addCoverUrl').value.trim(),


          description: document.getElementById('addDesc').value.trim(),


          status


        })


      });


      if (!res.ok) {


        alert('Could not add book — verify Admin PIN.');


        return;


      }


      closeScanner();


      loadItems();


    }





    updatePinButton();


    loadFilters();


    loadItems();


  </script>


  <script src="/static/lcars_web.js?v=6"></script>


<script>


async function quickSuggest(kw) {


  const inp = document.getElementById('searchInput');


  const box = document.getElementById('suggestBox');


  if (inp) {


    inp.value = kw;


    if (typeof debouncedLoad === 'function') debouncedLoad();


  }


  if (!box) return;


  box.style.display = 'block';


  box.textContent = 'Searching suggestions for "' + kw + '"...';


  try {


    const res = await fetch('/api/suggest?q=' + encodeURIComponent(kw));


    const data = await res.json();


    if (!data.results || !data.results.length) {


      box.innerHTML = 'No keyword matches for "' + kw + '".';


      return;


    }


    box.innerHTML = '<div style="margin-bottom:4px;color:#9ab;">' + data.count + ' suggestion' + (data.count === 1 ? '' : 's') + ' (incl. descriptions &amp; notes)</div>' +


      data.results.slice(0, 8).map(r =>


        '<div style="padding:3px 0;border-top:1px solid #222b3a;display:flex;justify-content:space-between;gap:8px;">' +


          '<span><strong>' + (r.title || 'Untitled') + '</strong> <small style="color:#89a;">' + (r.creator || '') + '</small></span>' +


          '<span style="color:#9ab;white-space:nowrap;">' + (r.status || '') + '</span>' +


        '</div>'


      ).join('');


  } catch (e) {


    box.textContent = 'Suggestion search failed.';


  }


}


</script>





<script>


async function toggleRead(id, kind, checkboxEl) {
  const isRead = checkboxEl.checked;
  checkboxEl.disabled = true;
  try {
    if (typeof _ctLoadLocal === 'function' && typeof _ctSaveLocal === 'function') {
      const store = _ctLoadLocal();
      const key = String(id || '').trim().toUpperCase();
      if (key) {
        store[key] = Object.assign({}, store[key] || {}, { read: isRead ? 1 : 0, is_read: isRead ? 1 : 0, consumed: isRead ? 1 : 0 });
        _ctSaveLocal(store);
      }
    }
  } catch (_) {}
  try {
    const res = await fetch('/api/toggle_read', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id: id, kind: kind || 'Book', read: isRead })
    });
    const data = await res.json();
    if (!data.ok) {
      checkboxEl.checked = !isRead;
      alert('Could not save Read status: ' + (data.error || 'Unknown error'));
    }
  } catch (err) {
    checkboxEl.checked = !isRead;
    alert('Network error saving Read status.');
  } finally {
    checkboxEl.disabled = false;
  }
}





function renderReadCheckbox(id, kind, isRead) {


  const safeKind = (kind || 'Book').replace(/'/g, "\\'");


  const checked = isRead ? 'checked' : '';


  return `<label style="display:inline-flex;align-items:center;gap:4px;cursor:pointer;font-size:13px;" onclick="event.stopPropagation();">


    <input type="checkbox" ${checked} onchange="toggleRead(${id}, '${safeKind}', this)" style="width:18px;height:18px;cursor:pointer;" />


    <span>Read</span>


  </label>`;


}


</script>








<script>


function formatSuggestBadge(r) {


  if (r && r.kind === 'Short Story') {


    const src = r.source_book ? ` ? ${r.source_book}` : '';


    return `<span style="display:inline-block;margin-left:6px;padding:1px 6px;border-radius:999px;font-size:11px;background:#2b3a55;color:#ffd27d;">Story${src}</span>`;


  }


  return '';


}


</script>






<script>
(function upgradeSuggestBox() {
  const box = document.getElementById('suggestBox');
  if (!box || box.dataset.upgraded === '1') return;
  box.dataset.upgraded = '1';

  // Ensure a real text input sits at the top of the suggest box
  let inp = document.getElementById('suggestInput');
  if (!inp) {
    const wrap = document.createElement('div');
    wrap.style.cssText = 'display:flex;gap:6px;margin:8px 0;';
    wrap.innerHTML = `
      <input id="suggestInput" type="search" placeholder="Search books, short stories, authors, themes..."
        style="flex:1;padding:10px 12px;border-radius:10px;border:1px solid #334155;background:#0f172a;color:#f8fafc;font-size:15px;" />
      <button type="button" id="suggestGoBtn"
        style="padding:10px 14px;border-radius:10px;border:none;background:#f59e0b;color:#0f172a;font-weight:700;cursor:pointer;">Go</button>
    `;
    box.parentNode.insertBefore(wrap, box);
    inp = wrap.querySelector('#suggestInput');
    wrap.querySelector('#suggestGoBtn').addEventListener('click', () => runMobileSuggest(inp.value));
    inp.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); runMobileSuggest(inp.value); }
    });
  }

  window.runMobileSuggest = async function(q) {
    const term = (q || '').trim();
    if (inp) inp.value = term;
    if (term.length < 2) {
      box.innerHTML = '<div style="color:#94a3b8;font-size:13px;padding:6px 2px;">Type at least 2 letters or tap a topic chip.</div>';
      return;
    }
    box.innerHTML = '<div style="color:#94a3b8;font-size:13px;padding:6px 2px;">Searching catalog & short stories...</div>';
    try {
      const res = await fetch('/api/suggest?q=' + encodeURIComponent(term));
      const data = await res.json();
      const results = data.results || [];
      if (!results.length) {
        box.innerHTML = `<div style="color:#94a3b8;font-size:13px;padding:6px 2px;">No matches for "${term}".</div>`;
        return;
      }
      box.innerHTML = results.map(r => {
        const isStory = r.kind === 'Short Story';
        const badge = isStory
          ? `<span style="display:inline-block;margin-left:6px;padding:1px 6px;border-radius:999px;font-size:11px;background:#2b3a55;color:#ffd27d;">Story${r.source_book ? ' ? ' + r.source_book : ''}</span>`
          : '';
        const isRead = r.status === 'Read' || r.read_status === 'Read' || ['1', 'true', 'read', 'yes'].includes(String(r.consumed ?? '').trim().toLowerCase());
        const chk = (typeof renderReadCheckbox === 'function')
          ? renderReadCheckbox(r.id, isStory ? 'Short Story' : 'Book', isRead)
          : '';
        return `<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:8px 10px;border-bottom:1px solid #1e293b;">
          <div style="min-width:0;">
            <div style="font-weight:600;color:#f8fafc;font-size:14px;">${r.title || ''}${badge}</div>
            <div style="color:#94a3b8;font-size:12px;">${r.creator || ''}${r.series ? ' ? ' + r.series : ''}</div>
          </div>
          <div style="flex-shrink:0;">${chk}</div>
        </div>`;
      }).join('');
    } catch (err) {
      box.innerHTML = '<div style="color:#f87171;font-size:13px;padding:6px 2px;">Error loading suggestions.</div>';
    }
  };

  // Override quickSuggest() so tapping chips like TOS / Spock / Borg immediately runs the upgraded box
  window.quickSuggest = function(term) {
    window.runMobileSuggest(term);
  };
})();
</script>


<!-- === LCARS COMMENDATIONS OVERLAY === -->
<style>
  #commFab {
    white-space: nowrap;
    flex: 0 0 auto;
    -webkit-tap-highlight-color: transparent;
  }
  #commOverlay {
    display: none; position: fixed; inset: 0; z-index: 1200;
    height: 100dvh;
    background: rgba(0,0,0,0.95); color: #f5f2eb;
    padding: 10px 10px calc(24px + env(safe-area-inset-bottom, 0px)) 10px;
    overflow-y: auto; -webkit-overflow-scrolling: touch;
    font-family: system-ui, -apple-system, sans-serif;
  }
  #commCard {
    max-width: 680px; margin: 0 auto; background: #0b0e14;
    border: 2px solid #ff9966; border-radius: 16px; padding: 12px;
  }
  .comm-section-lbl {
    font-size: 10px; font-weight: 800; letter-spacing: 1px;
    color: #99aacc; margin: 4px 0 4px 2px; text-transform: uppercase;
  }
  /* Primary Mode Row: noticeably larger & bolder */
  .comm-mode-row {
    display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px; margin-bottom: 10px;
  }
  .comm-mode-pill {
    min-height: 46px; background: #1f2a40; color: #ffcc99;
    border: 2px solid #446699; border-radius: 12px;
    padding: 10px 8px; font-weight: 900; font-size: 13px; letter-spacing: 1px;
    cursor: pointer; -webkit-tap-highlight-color: transparent;
  }
  .comm-mode-pill.active {
    background: #ff9900; color: #000; border-color: #ffcc66;
    box-shadow: 0 0 12px rgba(255,153,0,0.45);
  }
  /* Sub-category & Sort Rows: slightly smaller & tighter */
  .comm-row-btns {
    display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 5px; margin-bottom: 8px;
  }
  .comm-pill {
    min-height: 33px; background: #99ccff; color: #000; border: none;
    border-radius: 9px; padding: 6px 6px; font-weight: 800; font-size: 10.5px;
    letter-spacing: 0.4px; cursor: pointer; -webkit-tap-highlight-color: transparent;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .comm-pill.sort { background: #cc99cc; }
  .comm-pill.active { background: #ff9900; color: #000; }
  /* Dedicated ENGAGE replay button */
  #commEngageBtn {
    width: 100%; min-height: 40px; margin: 4px 0 8px 0;
    background: linear-gradient(90deg, #ff9900, #ffcc66);
    color: #000; border: none; border-radius: 12px;
    font-weight: 900; font-size: 13px; letter-spacing: 1.4px;
    cursor: pointer; -webkit-tap-highlight-color: transparent;
    box-shadow: 0 2px 10px rgba(255,153,0,0.35);
  }
  #commEngageBtn:active { transform: scale(0.98); }
  .comm-bar-wrap { margin-bottom: 10px; }
  .comm-bar-wrap.clickable {
    cursor: pointer; padding: 6px 8px; margin: 0 -8px 8px -8px;
    border-radius: 10px; transition: background 0.15s ease;
  }
  .comm-bar-wrap.clickable:active, .comm-bar-wrap.clickable:hover {
    background: rgba(255, 153, 0, 0.14);
  }
  .comm-bar-head {
    display: flex; justify-content: space-between; align-items: baseline;
    gap: 8px; font-size: 12px; font-weight: 700; margin-bottom: 4px;
  }
  .comm-bar-head span:first-child {
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; flex: 1;
  }
  .comm-bar-head span:last-child {
    flex-shrink: 0; color: #ffcc99; font-variant-numeric: tabular-nums;
  }
  .comm-bar-bg { background: #1e2433; border-radius: 8px; height: 14px; overflow: hidden; }
  .comm-bar-fill {
    height: 100%; width: 0%; background: linear-gradient(90deg, #ff9900, #ffcc66);
    border-radius: 8px; transition: width 0.65s ease-out;
  }
  .comm-bar-fill.done { background: linear-gradient(90deg, #33cc99, #66ffcc); }
  @media (min-width: 520px) {
    .comm-row-btns { grid-template-columns: repeat(4, minmax(0, 1fr)); }
  }
</style>


<div id="commOverlay">

      <div id="ctBackupBar" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:10px 0 6px;padding:8px 10px;border:1px solid #334;border-radius:10px;background:#0b101b;">
        <button type="button" onclick="ctExportBackup()" style="flex:1;min-width:130px;padding:8px 10px;border-radius:8px;border:1px solid #FF9900;background:#1a1306;color:#FF9900;font-weight:800;font-size:0.78rem;cursor:pointer;">
          EXPORT BACKUP
        </button>
        <button type="button" onclick="document.getElementById('ctImportFile').click()" style="flex:1;min-width:130px;padding:8px 10px;border-radius:8px;border:1px solid #66ccff;background:#081822;color:#66ccff;font-weight:800;font-size:0.78rem;cursor:pointer;">
          IMPORT BACKUP
        </button>
        <input id="ctImportFile" type="file" accept="application/json,.json" style="display:none;" onchange="ctImportBackup(event)" />
        <div id="ctBackupMsg" style="width:100%;font-size:0.72rem;color:#9ab;min-height:14px;"></div>
      </div>

  <div id="commCard">
    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px;">
      <div style="color:#ff9900; font-weight:900; font-size:16px; letter-spacing:1px;">LCARS LOGS</div>
      <button onclick="closeCommendations()" style="background:#cc6666; color:#000; border:none; border-radius:10px; padding:6px 12px; font-weight:900; cursor:pointer;">CLOSE</button>
    </div>

    <div class="comm-section-lbl">Tracking Mode</div>
    <div class="comm-mode-row">
      <button class="comm-mode-pill active" id="cModeCollected" onclick="setCommMode('COLLECTED')">COLLECTED</button>
      <button class="comm-mode-pill" id="cModeRead" onclick="setCommMode('READ')">READ</button>
    </div>

    <div class="comm-section-lbl">Breakdown</div>
    <div class="comm-row-btns">
      <button class="comm-pill active" data-scope="SERIES" onclick="setCommScope('SERIES')">SERIES</button>
      <button class="comm-pill" data-scope="SUBSERIES" onclick="setCommScope('SUBSERIES')">SUB-SERIES</button>
      <button class="comm-pill" data-scope="DECADE" onclick="setCommScope('DECADE')">DECADE</button>
      <button class="comm-pill" data-scope="AUTHORS" onclick="setCommScope('AUTHORS')">AUTHORS</button>
    </div>

    <div id="commAuthorSeriesWrap" style="display:none; margin:2px 0 8px 0;">
      <select id="commAuthorSeriesFilter" onchange="setCommAuthorSeries(this.value)" style="width:100%; padding:7px 10px; border-radius:9px; border:1px solid #446699; background:#121620; color:#FFCC99; font-weight:700; font-size:11.5px;">
        <option value="">All Series (Filter Authors)</option>
      </select>
    </div>
    <div class="comm-section-lbl">Sort Sequence</div>
    <div class="comm-row-btns">
      <button class="comm-pill sort active" data-sort="pct" onclick="setCommSort('pct')">HIGHEST %</button>
      <button class="comm-pill sort" data-sort="remaining" onclick="setCommSort('remaining')">1-3 LEFT</button>
      <button class="comm-pill sort" data-sort="owned" onclick="setCommSort('owned')">MOST</button>
      <button class="comm-pill sort" data-sort="alpha" onclick="setCommSort('alpha')">A-Z</button>
    </div>

    <button id="commEngageBtn" onclick="engageCommendationBars()">ENGAGE</button>

    <div id="commSummary" style="font-size:12px; color:#ffcc99; font-weight:700; margin:4px 0 10px 0;">Loading...</div>
    <div id="commBars"></div>
  </div>
</div>

<script>
  let _commState = { mode: 'COLLECTED', scope: 'SERIES', sort: 'pct', series_filter: '' };
  function mountCommButtonInHeader() {
    if (document.getElementById('commFab')) return;
    const btn = document.createElement('button');
    btn.id = 'commFab';
    btn.type = 'button';
    btn.id = 'settingsBtn';
    btn.textContent = 'SETTINGS';
    btn.onclick = openSettings;
    btn.style.borderColor = '#CC99CC';
    btn.style.color = '#CC99CC';
    btn.style.background = '#19101d';

    // Find the existing ADD button in the main header
    const candidates = Array.from(document.querySelectorAll('header button, nav button, button, a'));
    const addBtn = candidates.find(el => {
      const t = (el.textContent || '').trim().toUpperCase();
      return t === 'ADD' || t === '+ ADD' || t === 'ADD BOOK' || t === '+';
    });
    if (addBtn && addBtn.parentNode) {
      const row = addBtn.parentNode;
      row.style.display = 'flex';
      row.style.flexWrap = 'nowrap';
      row.style.alignItems = 'center';
      row.style.gap = '4px';
      row.style.overflowX = 'auto';
      row.style.webkitOverflowScrolling = 'touch';

      // Match the exact class & visual style of ADD, with clean mobile-friendly sizing
      btn.className = addBtn.className || '';
      const cs = window.getComputedStyle(addBtn);
      btn.style.backgroundColor = cs.backgroundColor;
      btn.style.color = cs.color;
      btn.style.fontFamily = cs.fontFamily;
      btn.style.fontWeight = cs.fontWeight;
      btn.style.borderRadius = cs.borderRadius;
      btn.style.border = cs.border;
      btn.style.height = cs.height;
      btn.style.lineHeight = cs.lineHeight;
      btn.style.letterSpacing = cs.letterSpacing;
      btn.style.fontSize = cs.fontSize;
      btn.style.padding = cs.padding;
      btn.style.whiteSpace = 'nowrap';
      btn.style.flex = '0 0 auto';
      btn.textContent = 'LOGS';

      // Ensure sibling buttons in the row also stay crisp and don't shrink awkwardly
      Array.from(row.children).forEach(ch => {
        if (ch.tagName === 'BUTTON' || ch.tagName === 'A') {
          ch.style.flex = '0 0 auto';
          ch.style.whiteSpace = 'nowrap';
        }
      });

      row.insertBefore(btn, addBtn.nextSibling);
    } else {
      const hdr = document.querySelector('header') || document.body;
      hdr.appendChild(btn);
    }
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', mountCommButtonInHeader);
  } else {
    mountCommButtonInHeader();
  }


  function openCommendations() {
    document.getElementById('commOverlay').style.display = 'block';
    const sum = document.getElementById('commSummary');
    const body = document.getElementById('commBars');
    if (sum) sum.textContent = 'Select parameters above and press ENGAGE.';
    if (body) body.innerHTML = '';
  }
  function closeCommendations() {
    document.getElementById('commOverlay').style.display = 'none';
  }
  function setCommMode(m) {
    _commState.mode = m;
    document.getElementById('cModeCollected').classList.toggle('active', m === 'COLLECTED');
    document.getElementById('cModeRead').classList.toggle('active', m === 'READ');
    const _s = document.getElementById('commSummary');
    const _b = document.getElementById('commBars');
    if (_s) _s.textContent = 'Parameters updated ? press ENGAGE.';
    if (_b) _b.innerHTML = '';
  }
  function syncCommAuthorSeriesOptions() {
    const dst = document.getElementById('commAuthorSeriesFilter');
    const src = document.getElementById('seriesFilter');
    if (!dst || !src || dst.options.length > 1) return;
    Array.from(src.options).forEach(opt => {
      const v = String(opt.value || '').trim();
      if (!v || v === 'Talk About Trek Videos') return;
      const o = document.createElement('option');
      o.value = v;
      o.textContent = v;
      dst.appendChild(o);
    });
  }
  function setCommAuthorSeries(val) {
    _commState.series_filter = String(val || '').trim();
    loadCommendations();
  }
  function setCommScope(s) {
    _commState.scope = s;
    const _asw = document.getElementById('commAuthorSeriesWrap');
    if (_asw) { _asw.style.display = (s === 'AUTHORS') ? 'block' : 'none'; if (s === 'AUTHORS') syncCommAuthorSeriesOptions(); }
    document.querySelectorAll('#commCard [data-scope]').forEach(el => {
      el.classList.toggle('active', el.getAttribute('data-scope') === s);
    });
    const _s = document.getElementById('commSummary');
    const _b = document.getElementById('commBars');
    if (_s) _s.textContent = 'Parameters updated ? press ENGAGE.';
    if (_b) _b.innerHTML = '';
  }
  function setCommSort(so) {
    _commState.sort = so;
    document.querySelectorAll('#commCard [data-sort]').forEach(el => {
      el.classList.toggle('active', el.getAttribute('data-sort') === so);
    });
    const _s = document.getElementById('commSummary');
    const _b = document.getElementById('commBars');
    if (_s) _s.textContent = 'Parameters updated ? press ENGAGE.';
    if (_b) _b.innerHTML = '';
  }
  const _engageSfx = new Audio('/static/sounds/computer_ds9_ops_button_1.mp3');
  _engageSfx.volume = 0.08;
  function playTngChirp() {
    try {
      _engageSfx.currentTime = 0;
      _engageSfx.play().catch(() => {});
    } catch (e) {}
  }
  function playBarPowerUp() {
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const now = ctx.currentTime;
      const osc = ctx.createOscillator();
      const filter = ctx.createBiquadFilter();
      const gain = ctx.createGain();
      osc.type = 'triangle';
      osc.frequency.setValueAtTime(140, now);
      osc.frequency.exponentialRampToValueAtTime(420, now + 0.52);
      filter.type = 'lowpass';
      filter.frequency.setValueAtTime(580, now);
      gain.gain.setValueAtTime(0.001, now);
      gain.gain.linearRampToValueAtTime(0.12, now + 0.12);
      gain.gain.exponentialRampToValueAtTime(0.0008, now + 0.58);
      osc.connect(filter); filter.connect(gain); gain.connect(ctx.destination);
      osc.start(now); osc.stop(now + 0.60);
    } catch (e) {}
  }
  function engageCommendationBars() {
    try {
      const vol = (typeof window._ctSfxVol === 'number') ? window._ctSfxVol : 0.35;
      if (vol > 0 && typeof _engageSfx !== 'undefined') {
        _engageSfx.currentTime = 0;
        _engageSfx.volume = Math.max(0, Math.min(1, vol));
        _engageSfx.play().catch(() => {});
      }
    } catch (_) {}
    loadCommendations();
  }
  function jumpFromCommendation(rawLabel, scope) {
    const label = String(rawLabel || '').trim();
    if (!label || label === 'Unclassified' || label === 'Unknown' || label === 'Standalone' || label === 'All Catalog Titles') {
      return;
    }
    closeCommendations();
    if (scope === 'AUTHORS' && _commState.series_filter) {
      const sf = document.getElementById('seriesFilter');
      if (sf) sf.value = _commState.series_filter;
    }

    // Try dedicated series/author filter dropdowns first if present
    const targetId = scope === 'SERIES' ? 'seriesFilter'
                   : scope === 'AUTHORS' ? 'authorFilter'
                   : null;
    if (targetId) {
      const sel = document.getElementById(targetId);
      if (sel) {
        const match = Array.from(sel.options).find(o => o.value.toLowerCase() === label.toLowerCase() || o.text.toLowerCase() === label.toLowerCase());
        if (match) {
          sel.value = match.value;
          sel.dispatchEvent(new Event('change', { bubbles: true }));
          if (typeof loadItems === 'function') loadItems();
          return;
        }
      }
    }

    // Fallback: populate the main search input and trigger search
    const searchEl = document.querySelector('#searchInput, #q, input[type="search"], input[placeholder*="Search" i]');
    if (searchEl) {
      const qVal = scope === 'DECADE' ? label.replace(/s$/i, '').slice(0, 3) : label;
      searchEl.value = qVal;
      searchEl.dispatchEvent(new Event('input', { bubbles: true }));
      searchEl.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', bubbles: true }));
      if (typeof loadItems === 'function') loadItems();
      else if (typeof applyFilters === 'function') applyFilters();
      else if (typeof doSearch === 'function') doSearch();
    }
  }

  async function _ctUnusedServerCommendations() {
    const box = document.getElementById('commBars');
    const sum = document.getElementById('commSummary');
    sum.textContent = 'Querying Turso...';
    box.innerHTML = '';
    try {
      const q = new URLSearchParams(_commState).toString();
      const res = await fetch('/api/commendations?' + q);
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const data = await res.json();
      sum.textContent = `${data.mode} TOTAL: ${data.total_done} / ${data.total_all} (${data.overall_pct}%)`;
      const html = (data.items || []).map(it => {
        const cls = it.pct >= 100 ? 'comm-bar-fill done' : 'comm-bar-fill';
        return `
          <div class="comm-bar-wrap clickable" onclick="jumpFromCommendation(this.getAttribute('data-label'), this.getAttribute('data-scope'))" data-label="${String(it.label).replace(/"/g, '&quot;')}" data-scope="${_commState.scope}">
            <div class="comm-bar-head">
              <span>${it.label}</span>
              <span>${it.done}/${it.total} (${it.pct}%)</span>
            </div>
            <div class="comm-bar-bg">
              <div class="${cls}" data-target="${it.pct}%"></div>
            </div>
          </div>`;
      }).join('');
      box.innerHTML = html || '<div style="color:#999;">No records found.</div>';
      sum.textContent = `${data.mode} TOTAL: ${data.total_done} / ${data.total_all} (${data.overall_pct}%) ? PRESS ENGAGE`;
    } catch (e) {
      sum.textContent = 'Error loading commendations.';
    }
  }
</script>


<!-- === UPGRADED SUGGEST A BOOK v2 DECK === -->
<style>
  #suggestDeckV2 {
    margin: 10px 0 8px 0; padding: 10px 12px;
    background: #0d121d; border: 1.5px solid #ff9966; border-radius: 14px;
  }
  .sug-v2-head {
    display: flex; justify-content: space-between; align-items: center;
    gap: 8px; flex-wrap: wrap; margin-bottom: 8px;
  }
  .sug-v2-title {
    color: #ff9900; font-weight: 900; font-size: 12px; letter-spacing: 0.8px;
  }
  .sug-v2-actions { display: flex; gap: 6px; align-items: center; }
  .sug-v2-btn {
    background: #cc99cc; color: #000; border: none; border-radius: 10px;
    padding: 5px 10px; font-weight: 900; font-size: 11px; cursor: pointer;
  }
  .sug-v2-btn.active { background: #33cc99; color: #000; }
  .sug-v2-btn.surprise { background: #ff9900; color: #000; }
  .sug-v2-label {
    color: #ffcc99; font-size: 10px; font-weight: 800; letter-spacing: 0.7px;
    margin: 6px 0 4px 0;
  }
  .sug-v2-chips { display: flex; flex-wrap: wrap; gap: 5px; }
  .sug-v2-chip {
    background: #1b2436; color: #99ccff; border: 1px solid #446699;
    border-radius: 999px; padding: 4px 10px; font-size: 11px; font-weight: 700;
    cursor: pointer;
  }
  .sug-v2-chip.theme { color: #ffcc99; border-color: #996633; }
  .sug-v2-chip:active, .sug-v2-chip.active {
    background: #ff9900; color: #000; border-color: #ff9900;
  }
</style>

<script>
(function initSuggestDeckV2() {
  const SERIES_CHIPS = [
    "TOS", "TNG", "DS9", "VOY", "ENT", "SNW", "PIC", "LD",
    "Vanguard", "New Frontier", "SCE"
  ];
  const THEME_CHIPS = [
    "Spock", "Data", "Borg", "Q", "Klingon", "Time Travel",
    "Mirror Universe", "Dominion", "Section 31", "Ferengi", "Vulcan"
  ];
  let unreadOnly = false;

  function buildDeck() {
    const box = document.getElementById('suggestBox');
    if (!box || document.getElementById('suggestDeckV2')) return;

    // Hide the old basic suggestChips row if present
    const oldChips = document.getElementById('suggestChips');
    if (oldChips) oldChips.style.display = 'none';

    const deck = document.createElement('div');
    deck.id = 'suggestDeckV2';

    const head = document.createElement('div');
    head.className = 'sug-v2-head';
    head.innerHTML = `<span class="sug-v2-title">SUGGEST A BOOK ? QUICK FILTERS</span>`;

    const actions = document.createElement('div');
    actions.className = 'sug-v2-actions';

    const unreadBtn = document.createElement('button');
    unreadBtn.className = 'sug-v2-btn';
    unreadBtn.id = 'sugV2UnreadBtn';
    unreadBtn.textContent = 'UNREAD ONLY: OFF';
    unreadBtn.onclick = () => {
      unreadOnly = !unreadOnly;
      unreadBtn.classList.toggle('active', unreadOnly);
      unreadBtn.textContent = unreadOnly ? 'UNREAD ONLY: ON' : 'UNREAD ONLY: OFF';
      filterRenderedCards();
    };

    const surpriseBtn = document.createElement('button');
    surpriseBtn.className = 'sug-v2-btn surprise';
    surpriseBtn.textContent = 'SURPRISE ME';
    surpriseBtn.onclick = () => {
      const pool = SERIES_CHIPS.concat(THEME_CHIPS);
      const pick = pool[Math.floor(Math.random() * pool.length)];
      triggerChip(pick);
    };

    actions.appendChild(unreadBtn);
    actions.appendChild(surpriseBtn);
    head.appendChild(actions);
    deck.appendChild(head);

    function addGroup(title, list, extraClass) {
      const lbl = document.createElement('div');
      lbl.className = 'sug-v2-label';
      lbl.textContent = title;
      deck.appendChild(lbl);

      const row = document.createElement('div');
      row.className = 'sug-v2-chips';
      list.forEach(term => {
        const b = document.createElement('button');
        b.className = 'sug-v2-chip' + (extraClass ? ' ' + extraClass : '');
        b.setAttribute('data-term', term);
        b.textContent = term;
        b.onclick = () => triggerChip(term);
        row.appendChild(b);
      });
      deck.appendChild(row);
    }

    addGroup('SERIES & IMPRINTS', SERIES_CHIPS, '');
    addGroup('CHARACTERS & THEMES', THEME_CHIPS, 'theme');

    box.parentNode.insertBefore(deck, box);
  }

  function triggerChip(term) {
    document.querySelectorAll('#suggestDeckV2 .sug-v2-chip').forEach(el => {
      el.classList.toggle('active', el.getAttribute('data-term') === term);
    });
    if (typeof window.quickSuggest === 'function') {
      window.quickSuggest(term);
      setTimeout(filterRenderedCards, 450);
    }
  }

  function filterRenderedCards() {
    const box = document.getElementById('suggestBox');
    if (!box) return;
    box.querySelectorAll('[data-read], .suggest-item, .book-card, li').forEach(el => {
      if (!unreadOnly) {
        el.style.display = '';
        return;
      }
      const txt = (el.textContent || '').toLowerCase();
      const readAttr = el.getAttribute('data-read');
      const isRead = readAttr === '1' || readAttr === 'true' || /\bmark unread\b|\bread\b/.test(txt);
      // Only hide cards that explicitly indicate Read (never hide Unread)
      if (isRead && !/\bunread\b/.test(txt)) {
        el.style.display = 'none';
      } else {
        el.style.display = '';
      }
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', buildDeck);
  } else {
    buildDeck();
  }
})();


  const _CT_LOCAL_KEY = 'collectrek_local_v1';
  function _ctLoadLocal() {
    try { return JSON.parse(localStorage.getItem(typeof _CT_LOCAL_KEY !== 'undefined' ? _CT_LOCAL_KEY : 'ct_local_v1') || '{}') || {}; }
    catch (_) { return {}; }
  }
  function _ctSaveLocal(map) {
    try { localStorage.setItem(_CT_LOCAL_KEY, JSON.stringify(map || {})); }
    catch (_) {}
  }
  function _ctKey(item) {
    if (!item) return '';
    return String(item.catalog_id || item.id || '').trim();
  }
  function _ctApplyLocal(item) {
    if (!item) return item;
    const _store = _ctLoadLocal();
    const _idKey = item.id !== undefined && item.id !== null ? String(item.id).trim() : '';
    const _catKey = item.catalog_id !== undefined && item.catalog_id !== null ? String(item.catalog_id).trim() : '';
    const _ck = _ctKey(item);
    const local = _store[_idKey] || _store[_catKey] || _store[_ck] || _store[_idKey.toUpperCase()] || _store[_catKey.toUpperCase()] || _store[_ck.toUpperCase()];
    if (!local) return item;
    const _merged = Object.assign({}, item, {
      status: local.status !== undefined ? local.status : '',
      consumed: local.consumed !== undefined ? local.consumed : 0,
      read_date: local.read_date !== undefined ? local.read_date : item.read_date,
      rank_rating: local.rank_rating !== undefined ? local.rank_rating : item.rank_rating,
      notes: local.notes !== undefined ? local.notes : item.notes,
    });
    if (typeof colMap !== 'undefined' && colMap && colMap.status) {
      _merged[colMap.status] = _merged.status;
    }
    return _merged;
  }
  function _ctSetLocalEntry(item, data) {
    const k = _ctKey(item);
    if (!k) return;
    const map = _ctLoadLocal();
    map[k] = {
      status: data.status || '',
      consumed: data.consumed ? 1 : 0,
      read_date: data.read_date || '',
      rank_rating: Number(data.rank_rating || 0),
      notes: data.notes || '',
      updated_at: new Date().toISOString(),
    };
    _ctSaveLocal(map);
  }
  function ctExportBackup() {
    const data = localStorage.getItem(typeof _CT_LOCAL_KEY !== 'undefined' ? _CT_LOCAL_KEY : 'ct_local_v1') || '{}';
    const blob = new Blob([data], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    const stamp = new Date().toISOString().slice(0, 10);
    a.href = url;
    a.download = `collectrek_backup_${stamp}.json`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    const msg = document.getElementById('ctBackupMsg');
    if (msg) msg.textContent = `Exported collectrek_backup_${stamp}.json`;
  }
  function ctImportBackup(evt) {
    const file = evt && evt.target && evt.target.files && evt.target.files[0];
    if (!file) return;
    const msg = document.getElementById('ctBackupMsg');
    if (msg) msg.textContent = 'Reading backup file...';
    const reader = new FileReader();
    reader.onload = function() {
      try {
        const parsed = JSON.parse(String(reader.result || '{}'));
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('Invalid');

        const existing = (typeof _ctLoadLocal === 'function')
          ? _ctLoadLocal()
          : JSON.parse(localStorage.getItem(typeof _CT_LOCAL_KEY !== 'undefined' ? _CT_LOCAL_KEY : 'ct_local_v1') || '{}');

        const merged = Object.assign({}, existing);
        let added = 0;
        let updated = 0;
        let skipped = 0;

        for (const [key, incoming] of Object.entries(parsed)) {
          if (!incoming || typeof incoming !== 'object' || Array.isArray(incoming)) continue;
          const prev = existing[key];
          if (!prev) {
            merged[key] = incoming;
            added += 1;
            continue;
          }

          const prevTs = Date.parse(prev.updated_at || '') || 0;
          const nextTs = Date.parse(incoming.updated_at || '') || 0;

          if (nextTs >= prevTs) {
            merged[key] = Object.assign({}, prev, incoming, {
              consumed: incoming.consumed !== undefined ? (incoming.consumed ? 1 : 0) : (prev.consumed ? 1 : 0),
              rank_rating: incoming.rank_rating !== undefined ? Number(incoming.rank_rating || 0) : Number(prev.rank_rating || 0),
              notes: incoming.notes !== undefined && incoming.notes !== '' ? incoming.notes : (prev.notes || ''),
            });
            updated += 1;
          } else {
            skipped += 1;
          }
        }

        const serialized = JSON.stringify(merged);
        localStorage.setItem(_CT_LOCAL_KEY, serialized);

        if (msg) {
          msg.textContent = `Merged ${Object.keys(parsed).length} entries (${added} new, ${updated} updated, ${skipped} kept newer). Refreshing...`;
        }

        setTimeout(function() {
          try { if (typeof applyFilters === 'function') applyFilters(); } catch (_) {}
          try { if (typeof loadCommendations === 'function') loadCommendations(); } catch (_) {}
          try { if (typeof renderCatalog === 'function') renderCatalog(); } catch (_) {}
          if (msg) {
            msg.textContent = `Merged ${Object.keys(parsed).length} entries (${added} new, ${updated} updated, ${skipped} kept newer).`;
          }
        }, 50);
      } catch (_) {
        if (msg) msg.textContent = 'Import failed: invalid JSON backup file.';
      } finally {
        if (evt && evt.target) evt.target.value = '';
      }
    };
    reader.readAsText(file);
  }



  const _CT_VOL_KEY = 'collectrek_sfx_vol';
  window._ctSfxVol = (function() {
    try {
      const v = localStorage.getItem(_CT_VOL_KEY);
      return v !== null ? Math.max(0, Math.min(1, parseFloat(v))) : 0.10;
    } catch (_) { return 0.10; }
  })();
  function _ctSyncVolUI() {
    const pct = Math.round((window._ctSfxVol || 0) * 100);
    const s = document.getElementById('ctVolSlider');
    const l = document.getElementById('ctVolLabel');
    if (s) s.value = String(pct);
    if (l) l.textContent = pct + '%';
  }
  function ctSetVolume(pct) {
    const vol = Math.max(0, Math.min(1, Number(pct) / 100));
    window._ctSfxVol = vol;
    try { localStorage.setItem(_CT_VOL_KEY, String(vol)); } catch (_) {}
    _ctSyncVolUI();
  }
  function openSettings() {
    _ctSyncVolUI();
    const el = document.getElementById('settingsOverlay');
    if (el) el.style.display = 'flex';
  }
  function closeSettings() {
    const el = document.getElementById('settingsOverlay');
    if (el) el.style.display = 'none';
  }
  /* _ctInjectSettingsBtn moved to Owned/Wishlist row */



  const _CT_THEME_KEY = 'collectrek_theme_v1';
  const _CT_THEMES = {
    lcars: { primary: '#FF9900', secondary: '#CC99CC', accent: '#66CCFF', bg: '#0B0D13', card: '#121622' },
    tos:   { primary: '#D4AF37', secondary: '#3B82F6', accent: '#DC2626', bg: '#0A0B0F', card: '#14151B' },
    ds9:   { primary: '#E67E22', secondary: '#A78BFA', accent: '#38BDF8', bg: '#0D0A0B', card: '#181214' },
    voy:   { primary: '#4FA8FF', secondary: '#FF9966', accent: '#99CCFF', bg: '#080D14', card: '#0F1824' },
    ent:   { primary: '#60A5FA', secondary: '#94A3B8', accent: '#F59E0B', bg: '#0A0E14', card: '#121822' }
  };
  function _ctApplyTheme(key) { return;
    const t = _CT_THEMES[key] || _CT_THEMES.lcars;
    let st = document.getElementById('ctThemeStyle');
    if (!st) {
      st = document.createElement('style');
      st.id = 'ctThemeStyle';
      document.head.appendChild(st);
    }
    st.textContent =
      `body { background-color: ${t.bg} !important; }` +
      `#settingsOverlay > div { border-color: ${t.secondary} !important; background: ${t.bg} !important; }` +
      `#settingsBtn { border-color: ${t.secondary} !important; color: ${t.secondary} !important; }` +
      `#ctSettingsKofi { border-color: ${t.primary} !important; color: ${t.primary} !important; }` +
      `#ctVolSlider { accent-color: ${t.primary} !important; }` +
      `#ctVolLabel { color: ${t.primary} !important; }` +
      `.lcars-bar, .section-bar { border-color: ${t.primary} !important; }` +
      `.item-card, .card { background-color: ${t.card}; }`;
    document.querySelectorAll('#ctThemeGrid button').forEach(btn => {
      const active = btn.getAttribute('data-theme') === key;
      btn.style.boxShadow = active ? `0 0 0 2px ${t.accent}` : 'none';
      btn.style.opacity = active ? '1' : '0.72';
    });
  }
  function ctSetTheme(key) {
    if (!_CT_THEMES[key]) key = 'lcars';
    try { localStorage.setItem(_CT_THEME_KEY, key); } catch (_) {}
    _ctApplyTheme(key);
  }
  (function() {
    let saved = 'lcars';
    try { saved = localStorage.getItem(_CT_THEME_KEY) || 'lcars'; } catch (_) {}
    _ctApplyTheme(saved);
  })();



  // CT_BULK_SELECT: multi-select books and save Owned / Wishlist / Clear to localStorage
  window._ctBulkMode = false;
  window._ctSelectedIds = new Set();

  function _ctExtractCardCid(card) {
    if (!card) return '';
    const txt = card.textContent || '';
    const lb = txt.indexOf('[');
    const rb = txt.indexOf(']', lb + 1);
    if (lb !== -1 && rb !== -1 && (rb - lb) <= 18) {
      return txt.slice(lb + 1, rb).trim().toUpperCase();
    }
    return (card.getAttribute('data-cid') || card.getAttribute('data-catalog-id') || '').trim().toUpperCase();
  }

  function ctUpdateBulkUI() {
    if (!(window._ctSelectedIds instanceof Set)) window._ctSelectedIds = new Set();
    const cnt = document.getElementById('ctBulkCount');
    if (cnt) {
      const _chks = document.querySelectorAll('.ct-bulk-chk').length;
      const _cards = document.querySelectorAll('#results .card').length;
      cnt.textContent = (_chks === 0 && window._ctBulkMode)
        ? ('DEBUG: 0 chk / ' + _cards + ' cards')
        : (window._ctSelectedIds.size + ' selected');
    }
    const bar = document.getElementById('ctBulkBar');
    if (bar) { bar.style.display = window._ctBulkMode ? 'flex' : 'none'; bar.style.zIndex = '9000'; }
    const btn = document.getElementById('ctBulkBtn');
    if (btn) {
      btn.style.background = window._ctBulkMode ? '#66CCFF' : '#081822';
      btn.style.color = window._ctBulkMode ? '#0B0D13' : '#66CCFF';
    }
    document.querySelectorAll('.ct-bulk-chk').forEach(chk => {
      chk.style.display = window._ctBulkMode ? 'inline-block' : 'none';
      const cid = String(chk.getAttribute('data-cid') || '').trim().toUpperCase();
      chk.checked = window._ctSelectedIds.has(cid);
    });
  }

  window.ctToggleBulkMode = ctToggleBulkMode;
  function ctToggleBulkMode(force) {
    if (!(window._ctSelectedIds instanceof Set)) window._ctSelectedIds = new Set();
    try {
      window._ctBulkMode = (typeof force === 'boolean') ? force : !window._ctBulkMode;
      if (!window._ctBulkMode) {
        window._ctSelectedIds.clear();
      }
      ctInjectBulkCheckboxes(true);
      ctUpdateBulkUI();
    } catch (e) {
      alert('SELECT error: ' + (e && e.message ? e.message : e));
    }
  }

  function ctInjectBulkCheckboxes(resetExisting) {
    if (!(window._ctSelectedIds instanceof Set)) window._ctSelectedIds = new Set();
    if (resetExisting) {
      document.querySelectorAll('.ct-bulk-chk').forEach(el => el.remove());
    }
    const container = document.getElementById('results');
    if (!container) return;
    const cards = container.querySelectorAll('.card, .item-card');
    cards.forEach((card) => {
      if (card.querySelector('.ct-bulk-chk')) return;
      const cid = String(card.getAttribute('data-cid') || '').trim().toUpperCase() || _ctExtractCardCid(card);
      if (!cid) return;

      const chk = document.createElement('input');
      chk.type = 'checkbox';
      chk.className = 'ct-bulk-chk';
      chk.setAttribute('data-cid', cid);
      chk.checked = window._ctSelectedIds.has(cid);
      chk.style.cssText = (window._ctBulkMode ? 'display:inline-block;' : 'display:none;')
        + 'width:22px;height:22px;min-width:22px;accent-color:#66CCFF;margin-right:10px;flex-shrink:0;cursor:pointer;position:relative;z-index:10;opacity:1;visibility:visible;';
      chk.addEventListener('click', (e) => {
        e.stopPropagation();
        if (chk.checked) window._ctSelectedIds.add(cid);
        else window._ctSelectedIds.delete(cid);
        ctUpdateBulkUI();
      });
      card.insertBefore(chk, card.firstChild);
    });
  }

  function ctSelectAllVisible() {
    if (!(window._ctSelectedIds instanceof Set)) window._ctSelectedIds = new Set();
    document.querySelectorAll('.ct-bulk-chk').forEach(chk => {
      const cid = String(chk.getAttribute('data-cid') || '').trim().toUpperCase();
      if (cid) {
        chk.checked = true;
        window._ctSelectedIds.add(cid);
      }
    });
    ctUpdateBulkUI();
  }

  function ctBulkMarkRead(isRead) {
  if (!(window._ctSelectedIds instanceof Set)) window._ctSelectedIds = new Set();
  if (window._ctSelectedIds.size === 0) return;
  const key = (typeof _CT_LOCAL_KEY !== 'undefined' ? _CT_LOCAL_KEY : 'collectrek_local_v1');
  let store = {};
  try { store = JSON.parse(localStorage.getItem(key) || '{}'); } catch (_) { store = {}; }
  window._ctSelectedIds.forEach(rawCid => {
    const cid = String(rawCid || '').trim().toUpperCase();
    if (!cid) return;
    const prev = store[cid] || {};
    store[cid] = Object.assign({}, prev, {
      consumed: isRead ? 1 : 0,
      read: isRead ? 1 : 0,
      is_read: isRead ? 1 : 0,
      updated_at: new Date().toISOString()
    });
  });
  try { localStorage.setItem(key, JSON.stringify(store)); } catch (_) {}
  window._ctSelectedIds.clear();
  window._ctBulkMode = false;
  if (typeof ctUpdateBulkUI === 'function') ctUpdateBulkUI();
  if (typeof loadItems === 'function') loadItems();
  else location.reload();
}

function ctBulkApply(newStatus) {
    if (!(window._ctSelectedIds instanceof Set)) window._ctSelectedIds = new Set();
    if (window._ctSelectedIds.size === 0) return;
    const key = (typeof _CT_LOCAL_KEY !== 'undefined' ? _CT_LOCAL_KEY : 'collectrek_local_v1');
    let store = {};
    try { store = JSON.parse(localStorage.getItem(key) || '{}'); } catch (_) { store = {}; }
    window._ctSelectedIds.forEach(rawCid => {
      const cid = String(rawCid || '').trim().toUpperCase();
      if (!cid) return;
      const prev = store[cid] || {};
      if (newStatus === '') {
        delete store[cid];
      } else {
        store[cid] = Object.assign({}, prev, { status: newStatus, updated_at: new Date().toISOString() });
      }
      if (typeof allItems !== 'undefined' && Array.isArray(allItems)) {
        const match = allItems.find(it =>
          String(it.catalog_id || (typeof colMap !== 'undefined' ? it[colMap.catalog_id] : '') || '').trim().toUpperCase() === cid
        );
        if (match && typeof colMap !== 'undefined') match[colMap.status] = newStatus;
      }
    });
    try { localStorage.setItem(key, JSON.stringify(store)); } catch (_) {}
    window._ctSelectedIds.clear();
    window._ctBulkMode = false;
    ctUpdateBulkUI();
    if (typeof loadItems === 'function') loadItems();
    else location.reload();
  }


  // CT_JUMP_TOP: show floating ? TOP pill after scrolling down
  (function() {
    function _ctUpdateJumpTop() {
      const btn = document.getElementById('ctJumpTopBtn');
      if (!btn) return;
      const y = window.scrollY || document.documentElement.scrollTop || 0;
      btn.style.display = y > 350 ? 'inline-flex' : 'none';
      const bulkBar = document.getElementById('ctBulkBar');
      const bulkOpen = bulkBar && bulkBar.style.display !== 'none' && bulkBar.style.display !== '';
      btn.style.bottom = bulkOpen ? '68px' : '18px';
    }
    window.addEventListener('scroll', _ctUpdateJumpTop, { passive: true });
    setInterval(_ctUpdateJumpTop, 400);
  })();



  function ctReportBugOrFeature() {
    try {
      const theme = localStorage.getItem('collectrek_theme_v1') || 'lcars';
      const stats = (document.getElementById('statsBar') || {}).textContent || '';
      const subject = encodeURIComponent('CollecTrek 1.0 Feedback (Bug / Feature)');
      const body = encodeURIComponent(
        'Type (Bug or Feature Request):\\n\\n' +
        'What happened / What would you like added?:\\n\\n\\n' +
        '--- Auto Info ---\\n' +
        'Theme: ' + theme + '\\n' +
        'Stats: ' + stats + '\\n' +
        'URL: ' + window.location.href
      );
      window.location.href = 'mailto:joshrossco@gmail.com?subject=CollecTrek%20Bug%20Report%20%2F%20Feature%20Suggestion' + subject + '&body=' + body;
    } catch (_) {}
  }

  function openCtReadme() {
    const s = document.getElementById('settingsOverlay');
    if (s) s.style.display = 'none';
    const el = document.getElementById('ctReadmeOverlay');
    if (el) el.style.display = 'flex';
  }
  function closeCtReadme() {
    const el = document.getElementById('ctReadmeOverlay');
    if (el) el.style.display = 'none';
  }



  // CT_LOCAL_COMMENDATIONS: compute LOGS / Commendations strictly from localStorage + colMap
  async function loadCommendations() {
    try {
      const sum = document.getElementById('commSummary');
      const body = document.getElementById('commBars');
      const _rawLocal = (typeof _ctLoadLocal === 'function') ? _ctLoadLocal() : {};
      const localMap = {};
      Object.keys(_rawLocal || {}).forEach(k => { localMap[String(k).trim().toUpperCase()] = _rawLocal[k]; });

      const cm = (typeof colMap !== 'undefined' && colMap) ? colMap : {};
      const source = (typeof _ctAllMerged !== 'undefined' && Array.isArray(_ctAllMerged) && _ctAllMerged.length > 0)
        ? _ctAllMerged
        : ((typeof allItems !== 'undefined' && Array.isArray(allItems)) ? allItems : []);

      const getVal = (it, key) => {
        if (!it) return '';
        const mapped = cm[key];
        if (mapped !== undefined && mapped !== null && mapped !== '' && it[mapped] !== undefined && it[mapped] !== null) {
          return it[mapped];
        }
        return (it[key] !== undefined && it[key] !== null) ? it[key] : '';
      };

      const mode = (typeof _commState !== 'undefined' && _commState.mode) ? _commState.mode : 'COLLECTED';
      const scope = (typeof _commState !== 'undefined' && _commState.scope) ? _commState.scope : 'SERIES';
      const sort = (typeof _commState !== 'undefined' && _commState.sort) ? _commState.sort : 'pct';

      const buckets = {};
      let totalDone = 0;
      const totalAll = source.length;

      source.forEach(it => {
        const cid = String(getVal(it, 'catalog_id') || getVal(it, 'id') || '').trim().toUpperCase();
        const loc = localMap[cid] || {};
        const st = String(loc.status || getVal(it, 'status') || '').toLowerCase();
        const isOwned = ['owned', 'have', 'collected', 'yes', '1', 'true'].includes(st);
        const _rv = (loc.consumed !== undefined) ? loc.consumed : ((loc.read !== undefined) ? loc.read : ((loc.is_read !== undefined) ? loc.is_read : getVal(it, 'consumed'))); const isRead = ['1', 'true', 'read', 'yes'].includes(String(_rv ?? '').trim().toLowerCase());
        const done = (mode === 'READ') ? isRead : isOwned;
        if (done) totalDone++;

        let label = 'OTHER';
        if (scope === 'SUBSERIES') {
          label = String(getVal(it, 'sub_category') || getVal(it, 'parent_set') || getVal(it, 'sub_series') || '').trim() || 'Standalone';
        } else if (scope === 'DECADE') {
          const yr = String(getVal(it, 'pub_date') || getVal(it, 'year') || '').match(/\\d{4}/);
          label = yr ? (yr[0].slice(0, 3) + '0s') : 'Unknown';
        } else if (scope === 'AUTHORS') {
          label = String(getVal(it, 'creator') || getVal(it, 'author') || getVal(it, 'authors') || '').trim() || 'Unknown';
        } else {
          label = String(getVal(it, 'series') || getVal(it, 'series_name') || (cid.includes('-') ? cid.split('-')[0] : '') || 'OTHER').trim() || 'OTHER';
        }
        if (!buckets[label]) buckets[label] = { done: 0, total: 0 };
        buckets[label].total++;
        if (done) buckets[label].done++;
      });

      const pct = totalAll > 0 ? Math.round((totalDone / totalAll) * 100) : 0;
      const _tk = (function(){ try { return localStorage.getItem('collectrek_theme_v1') || 'lcars'; } catch (_) { return 'lcars'; } })();
      const _palMap = { lcars:{primary:'#FF9900',secondary:'#66CCFF'}, tos:{primary:'#E5B80B',secondary:'#4FA3FF'}, ds9:{primary:'#D4A373',secondary:'#7FA3CF'}, voy:{primary:'#66CCFF',secondary:'#9FBCE0'}, ent:{primary:'#3B82F6',secondary:'#F59E0B'} };
      const _pal = _palMap[_tk] || _palMap.lcars;

      if (sum) sum.textContent = `${mode}: ${totalDone} / ${totalAll} (${pct}%) - saved locally`;
      if (body) {
        let rows = Object.entries(buckets);
        if (sort === 'alpha') rows.sort((a, b) => a[0].localeCompare(b[0]));
        else if (sort === 'owned') rows.sort((a, b) => b[1].done - a[1].done || a[0].localeCompare(b[0]));
        else if (sort === 'remaining') rows = rows.filter(r => (r[1].total - r[1].done) >= 1 && (r[1].total - r[1].done) <= 3).sort((a, b) => (a[1].total - a[1].done) - (b[1].total - b[1].done));
        else rows.sort((a, b) => (b[1].done / b[1].total) - (a[1].done / a[1].total) || b[1].done - a[1].done);

        body.innerHTML = rows.map(([lbl, d]) => {
          const sp = d.total > 0 ? Math.round((d.done / d.total) * 100) : 0;
          return `<div style="display:grid;grid-template-columns:minmax(64px,110px) 1fr 82px;align-items:center;gap:10px;padding:9px 10px;border-bottom:1px solid #222938;font-size:0.82rem;">
            <strong style="color:${_pal.primary};white-space:nowrap;overflow:hidden;text-overflow:ellipsis;" title="${lbl}">${lbl}</strong>
            <div style="width:100%;min-width:60px;height:10px;background:#1a2030;border-radius:99px;overflow:hidden;border:1px solid rgba(255,255,255,0.08);">
              <div class="ct-log-fill" data-target="${sp}" style="width:0%;height:100%;background:${sp === 100 ? '#33cc99' : _pal.secondary};border-radius:99px;transition:width 0.65s ease-out;"></div>
            </div>
            <span style="color:#e5e7eb;font-variant-numeric:tabular-nums;text-align:right;white-space:nowrap;">${d.done}/${d.total} (${sp}%)</span>
          </div>`;
        }).join('') || '<div style="padding:14px;color:#9ca3af;">No matching entries yet.</div>';
        requestAnimationFrame(() => {
          setTimeout(() => {
            body.querySelectorAll('.ct-log-fill').forEach(el => {
              el.style.width = (el.getAttribute('data-target') || '0') + '%';
            });
          }, 40);
        });
      }
    } catch (err) {
      const s = document.getElementById('commSummary');
      if (s) s.textContent = 'LOGS ERROR: ' + (err && err.message ? err.message : err);
    }
  }



  // CT_THEME_FORCE: override inline hex accents so all 5 era themes visibly recolor the UI
  const _CT_PALETTES = {
    lcars: { primary: '#FF9900', secondary: '#66CCFF', tertiary: '#CC99CC', bg: '#0B0D13', panel: '#141926' },
    tos:   { primary: '#F5C518', secondary: '#4FA3FF', tertiary: '#EF4444', bg: '#161108', panel: '#221B0E' },
    ds9:   { primary: '#D97706', secondary: '#C084FC', tertiary: '#94A3B8', bg: '#140C12', panel: '#21141E' },
    voy:   { primary: '#38BDF8', secondary: '#818CF8', tertiary: '#2DD4BF', bg: '#071422', panel: '#0D2136' },
    ent:   { primary: '#60A5FA', secondary: '#F59E0B', tertiary: '#94A3B8', bg: '#0C141F', panel: '#152233' }
  };
  function _ctApplyTheme(key) { return;
    const pal = _CT_PALETTES[key] || _CT_PALETTES.lcars;
    let st = document.getElementById('ctThemeStyle');
    if (!st) {
      st = document.createElement('style');
      st.id = 'ctThemeStyle';
      document.head.appendChild(st);
    }
    st.textContent = `
      html, body {
        min-height: 100vh !important;
        min-height: 100dvh !important;
        background: ${pal.bg} !important;
        background-color: ${pal.bg} !important;
        background-image: none !important;
      }
      #logsRowBtn, #ctJumpTopBtn { border-color: ${pal.primary} !important; color: ${pal.primary} !important; }
      #ctReadmeBtn { border-color: ${pal.secondary} !important; color: ${pal.secondary} !important; }
      #ctBulkBtn { border-color: ${pal.secondary} !important; }
      #settingsBtn { border-color: ${pal.tertiary} !important; color: ${pal.tertiary} !important; }
      #statsBar { color: ${pal.primary} !important; }
      #ctBulkBar { border-top-color: ${pal.secondary} !important; }
      #ctReadmeOverlay > div, #settingsOverlay > div { border-color: ${pal.secondary} !important; background: ${pal.bg} !important; }
      header { background-color: ${pal.panel} !important; border-bottom: 2px solid ${pal.primary} !important; }
      .item-card, .card, #commCard { background-color: ${pal.panel} !important; border-color: ${pal.secondary}55 !important; }
      #commEngageBtn { background: ${pal.primary} !important; color: #000 !important; }
      #ctVolSlider { accent-color: ${pal.primary} !important; }
      #ctVolLabel { color: ${pal.primary} !important; }
    `;
    document.querySelectorAll('#ctThemeGrid button').forEach(btn => {
      const active = btn.getAttribute('data-theme') === key;
      btn.style.borderColor = active ? pal.primary : '#334155';
      btn.style.boxShadow = active ? `0 0 8px ${pal.primary}66` : 'none';
    });
  }



  // CT_BULK_OBSERVER: keep SELECT checkboxes attached when switching Wishlist/Owned or searching
  (function() {
    const attach = () => {
      const res = document.getElementById('results');
      if (!res || res._ctBulkObs) return;
      res._ctBulkObs = true;
      new MutationObserver(() => {
        if (window._ctBulkMode) {
          ctInjectBulkCheckboxes(false);
          ctUpdateBulkUI();
        }
      }).observe(res, { childList: true });
    };
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', attach);
    else attach();
  })();



  // CT_CASCADING_FILTERS: narrow Sub-Series, Author, and Cover Artist options to match upstream picks
  (function() {
    function getField(it, keys) {
      const cm = (typeof colMap !== 'undefined' && colMap) ? colMap : {};
      for (const k of keys) {
        const mapped = cm[k];
        if (mapped && it[mapped] !== undefined && it[mapped] !== null && String(it[mapped]).trim() !== '') {
          return String(it[mapped]).trim();
        }
        if (it[k] !== undefined && it[k] !== null && String(it[k]).trim() !== '') {
          return String(it[k]).trim();
        }
      }
      return '';
    }

    function fillSelect(sel, values, defaultLabel, keepValue) {
      if (!sel) return '';
      const sorted = Array.from(values).sort((a, b) => a.localeCompare(b));
      const validKeep = keepValue && sorted.includes(keepValue) ? keepValue : '';
      sel.innerHTML = `<option value="">${defaultLabel}</option>` +
        sorted.map(v => `<option value="${v.replace(/"/g, '&quot;')}">${v}</option>`).join('');
      sel.value = validKeep;
      return validKeep;
    }

    window.ctSyncCascadingFilters = function() {
      try {
        const source = (typeof _ctAllMerged !== 'undefined' && Array.isArray(_ctAllMerged) && _ctAllMerged.length > 0)
          ? _ctAllMerged
          : ((typeof allItems !== 'undefined' && Array.isArray(allItems)) ? allItems : []);
        if (!source.length) return;

        const sf = document.getElementById('seriesFilter');
        const subf = document.getElementById('subSeriesFilter');
        const af = document.getElementById('authorFilter');
        const artf = document.getElementById('artistFilter');
        if (!sf || !subf || !af || !artf) return;

        const selSeries = sf.value || '';
        // Leave special video view untouched
        if (selSeries === 'Talk About Trek Videos') return;

        // 1. Filter by Series
        let pool = selSeries
          ? source.filter(it => getField(it, ['series', 'series_era']) === selSeries)
          : source;

        // 2. Narrow Sub-Series options based on Series
        const subSet = new Set();
        pool.forEach(it => {
          const v = getField(it, ['sub_category', 'parent_set', 'sub_series']);
          if (v) subSet.add(v);
        });
        const activeSub = fillSelect(subf, subSet, subSet.size ? 'All Sub-Series' : 'No Sub-Series', subf.value);
        subf.disabled = subSet.size === 0;

        // Filter pool by Sub-Series
        if (activeSub) {
          pool = pool.filter(it => getField(it, ['sub_category', 'parent_set', 'sub_series']) === activeSub);
        }

        // 3. Narrow Author options based on Series + Sub-Series
        const authSet = new Set();
        pool.forEach(it => {
          const v = getField(it, ['creator', 'author']);
          if (v) authSet.add(v);
        });
        const activeAuth = fillSelect(af, authSet, 'All Authors', af.value);

        // Filter pool by Author
        if (activeAuth) {
          pool = pool.filter(it => getField(it, ['creator', 'author']) === activeAuth);
        }

        // 4. Narrow Cover Artist options based on Series + Sub-Series + Author
        const artSet = new Set();
        pool.forEach(it => {
          const v = getField(it, ['cover_artist']);
          if (v) artSet.add(v);
        });
        fillSelect(artf, artSet, 'All Cover Artists', artf.value);
      } catch (_) {}
    };

    function wireCascading() {
      const ids = ['seriesFilter', 'subSeriesFilter', 'authorFilter', 'artistFilter'];
      ids.forEach(id => {
        const el = document.getElementById(id);
        if (el && !el._ctCascadeWired) {
          el._ctCascadeWired = true;
          el.addEventListener('change', () => setTimeout(window.ctSyncCascadingFilters, 30));
        }
      });
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', wireCascading);
    else wireCascading();
  })();

  // CT_AUTO_WELCOME: open the CollecTrek 1.0 Welcome/README banner on a fresh device's first visit
  (function() {
    const KEY = 'collectrek_seen_welcome_v1';
    const showOnce = () => {
      try {
        if (localStorage.getItem(KEY)) return;
        const el = document.getElementById('ctReadmeOverlay');
        if (el) {
          el.style.display = 'flex';
          localStorage.setItem(KEY, '1');
        } else {
          setTimeout(showOnce, 250);
        }
      } catch (_) {}
    };
    if (document.readyState === 'complete') setTimeout(showOnce, 200);
    else window.addEventListener('load', () => setTimeout(showOnce, 200));
  })();

</script>



<div id="settingsOverlay" style="display:none;position:fixed;inset:0;z-index:9998;background:rgba(5,7,12,0.88);align-items:center;justify-content:center;padding:16px;">
  <div style="width:100%;max-width:420px;background:#0B0D13;border:2px solid #CC99CC;border-radius:14px;padding:18px;box-shadow:0 12px 36px rgba(0,0,0,0.7);font-family:system-ui,-apple-system,sans-serif;color:#eee;">
    <div style="display:flex;align-items:center;justify-content:space-between;border-bottom:1px solid #2b3242;padding-bottom:10px;margin-bottom:14px;">
      <div style="font-weight:900;font-size:1rem;letter-spacing:0.08em;color:#CC99CC;">SETTINGS</div>
      <button type="button" onclick="closeSettings()" style="padding:5px 10px;border-radius:7px;border:1px solid #FF9900;background:#1a1306;color:#FF9900;font-weight:800;cursor:pointer;">&#10005;</button>
    </div>

    <div style="margin-bottom:16px;padding:12px;border-radius:10px;background:#121622;border:1px solid #273042;">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
        <label for="ctVolSlider" style="font-weight:800;font-size:0.82rem;letter-spacing:0.04em;color:#66CCFF;">SOUND VOLUME</label>
        <span id="ctVolLabel" style="font-weight:800;font-size:0.82rem;color:#FF9900;">10%</span>
      </div>
      <input id="ctVolSlider" type="range" min="0" max="100" step="1" value="10" oninput="ctSetVolume(this.value)" style="width:100%;accent-color:#FF9900;cursor:pointer;" />
      <div style="font-size:0.72rem;color:#9ab;margin-top:6px;">Set to 0% to mute LCARS sound effects on this device.</div>
    </div>

    
    <div style="margin-bottom:16px;padding:12px;border-radius:10px;background:#121622;border:1px solid #273042;">
      <div style="font-weight:800;font-size:0.82rem;letter-spacing:0.04em;color:#66CCFF;margin-bottom:8px;">COLOR THEME</div>
      <div id="ctThemeGrid" style="display:none !important;" style="display:grid;grid-template-columns:repeat(3,1fr);gap:6px;">
        <button type="button" data-theme="lcars" onclick="ctSetTheme('lcars')" style="padding:7px 4px;border-radius:7px;border:1px solid #FF9900;background:#1a1306;color:#FF9900;font-weight:800;font-size:0.75rem;cursor:pointer;">TNG</button>
        <button type="button" data-theme="tos" onclick="ctSetTheme('tos')" style="padding:7px 4px;border-radius:7px;border:1px solid #D4AF37;background:#1b1705;color:#D4AF37;font-weight:800;font-size:0.75rem;cursor:pointer;">TOS</button>
        <button type="button" data-theme="ds9" onclick="ctSetTheme('ds9')" style="padding:7px 4px;border-radius:7px;border:1px solid #E67E22;background:#1d1007;color:#E67E22;font-weight:800;font-size:0.75rem;cursor:pointer;">DS9</button>
        <button type="button" data-theme="voy" onclick="ctSetTheme('voy')" style="padding:7px 4px;border-radius:7px;border:1px solid #4FA8FF;background:#071726;color:#4FA8FF;font-weight:800;font-size:0.75rem;cursor:pointer;">VOY</button>
        <button type="button" data-theme="ent" onclick="ctSetTheme('ent')" style="padding:7px 4px;border-radius:7px;border:1px solid #94A3B8;background:#11161f;color:#94A3B8;font-weight:800;font-size:0.75rem;cursor:pointer;">ENT</button>
      </div>
    </div>

    
    <button id="ctReadmeBtn" type="button" onclick="openCtReadme()"
      style="display:flex;align-items:center;justify-content:center;gap:8px;width:100%;box-sizing:border-box;padding:10px 14px;margin-bottom:10px;border-radius:10px;border:1px solid #66CCFF;background:#081822;color:#66CCFF;font-weight:900;font-size:0.82rem;letter-spacing:0.05em;cursor:pointer;">
      &#128214; READ ME / FIELD GUIDE
    </button>

    <button id="ctBugReportBtn" type="button" onclick="ctReportBugOrFeature()" style="display:flex;align-items:center;justify-content:center;gap:8px;width:100%;box-sizing:border-box;padding:10px 14px;margin-bottom:10px;border-radius:10px;border:1px solid #f59e0b;background:#1a1306;color:#f59e0b;font-weight:900;font-size:0.82rem;letter-spacing:0.05em;cursor:pointer;">
      &#128030; REPORT BUG / SUGGEST FEATURE
    </button>

    <a id="ctSettingsKofi" href="https://ko-fi.com/talkabouttrek" target="_blank" rel="noopener noreferrer"
       style="display:flex;align-items:center;justify-content:center;gap:8px;width:100%;box-sizing:border-box;padding:11px 14px;border-radius:10px;border:1px solid #FF9900;background:#1a1306;color:#FF9900;font-weight:900;font-size:0.82rem;text-decoration:none;letter-spacing:0.04em;">
      &#9749; SUPPORT COLLECTREK &amp; TALK ABOUT TREK
    </a>
  </div>
</div>



<div id="ctBulkBar" style="display:none;position:fixed;left:0;right:0;bottom:0;z-index:9995;background:#0B0D13;border-top:2px solid #66CCFF;padding:10px 12px;gap:8px;align-items:center;justify-content:space-between;flex-wrap:wrap;box-shadow:0 -8px 24px rgba(0,0,0,0.75);font-family:system-ui,-apple-system,sans-serif;">
  <div id="ctBulkCount" style="color:#66CCFF;font-weight:900;font-size:0.82rem;white-space:nowrap;">0 selected</div>
  <div style="display:flex;gap:6px;flex-wrap:wrap;">
    <button type="button" onclick="ctSelectAllVisible()" style="padding:7px 10px;border-radius:8px;border:1px solid #66CCFF;background:#081822;color:#66CCFF;font-weight:800;font-size:0.76rem;cursor:pointer;">ALL</button>
    <button type="button" onclick="ctBulkApply('Owned')" style="padding:7px 11px;border-radius:8px;border:1px solid #7FA3CF;background:#102233;color:#9FBCE0;font-weight:800;font-size:0.76rem;cursor:pointer;">OWNED</button>
    <button type="button" onclick="ctBulkMarkRead(true)" style="padding:7px 11px;border-radius:8px;border:1px solid #33cc99;background:#0a2219;color:#33cc99;font-weight:800;font-size:0.76rem;cursor:pointer;">READ</button>
    <button type="button" onclick="ctBulkApply('Wishlist')" style="padding:7px 11px;border-radius:8px;border:1px solid #D99B52;background:#241908;color:#E2B475;font-weight:800;font-size:0.76rem;cursor:pointer;">WISHLIST</button>
    <button type="button" onclick="ctBulkApply('')" style="padding:7px 11px;border-radius:8px;border:1px solid #4b5563;background:#141821;color:#9ca3af;font-weight:800;font-size:0.76rem;cursor:pointer;">CLEAR</button>
    <button type="button" onclick="ctToggleBulkMode(false)" style="padding:7px 10px;border-radius:8px;border:1px solid #FF9900;background:#1a1306;color:#FF9900;font-weight:800;font-size:0.76rem;cursor:pointer;">DONE</button>
  </div>
</div>



<button id="ctJumpTopBtn" type="button" aria-label="Jump to top" onclick="window.scrollTo({top:0,behavior:'smooth'})"
  style="display:none;position:fixed;right:14px;bottom:18px;z-index:9990;padding:8px 12px;border-radius:999px;border:1.5px solid #FF9900;background:rgba(11,13,19,0.92);color:#FF9900;font-weight:900;font-size:0.74rem;letter-spacing:0.06em;box-shadow:0 4px 16px rgba(0,0,0,0.65);cursor:pointer;backdrop-filter:blur(4px);transition:opacity 0.2s ease,bottom 0.2s ease;">
  &#9650; TOP
</button>



<div id="ctReadmeOverlay" style="display:none;position:fixed;inset:0;z-index:9999;background:rgba(5,7,12,0.92);align-items:center;justify-content:center;padding:14px;">
  <div style="width:100%;max-width:520px;max-height:86vh;display:flex;flex-direction:column;background:#0B0D13;border:2px solid #66CCFF;border-radius:14px;box-shadow:0 14px 42px rgba(0,0,0,0.85);font-family:system-ui,-apple-system,sans-serif;color:#e5e7eb;overflow:hidden;">
    <div style="display:flex;align-items:center;justify-content:space-between;padding:12px 16px;border-bottom:1px solid #2b3242;background:#0f1420;">
      <div style="font-weight:900;font-size:0.95rem;letter-spacing:0.08em;color:#66CCFF;">COLLECTREK &mdash; FIELD GUIDE</div>
      <button type="button" onclick="closeCtReadme()" style="padding:5px 10px;border-radius:7px;border:1px solid #FF9900;background:#1a1306;color:#FF9900;font-weight:800;cursor:pointer;">&#10005;</button>
    </div>

    <div style="padding:14px 16px;overflow-y:auto;font-size:0.82rem;line-height:1.48;display:flex;flex-direction:column;gap:12px;">
      <div style="padding:10px 12px;border-radius:10px;background:#121622;border-left:3px solid #FF9900;">
        <div style="font-weight:900;color:#FF9900;margin-bottom:4px;">HOW COLLECTREK WORKS</div>
        Everyone starts with the same <strong>1,004-book Master Catalog</strong> &mdash; completely clean (<strong>0 Owned / 0 Wishlist</strong>). There are no logins, no passwords, and no Section 31 surveillance: everything you mark saves <strong>locally on your own device</strong> using browser storage.
        <div style="color:#9ca3af;font-style:italic;margin-top:4px;">(Remember: Ferengi Rule of Acquisition #125 &mdash; you can&rsquo;t make a deal if you&rsquo;re dead, and you can&rsquo;t track your shelf if you forget to back it up.)</div>
      </div>

      <div style="padding:10px 12px;border-radius:10px;background:#121622;border:1px solid #273042;">
        <div style="font-weight:900;color:#66CCFF;margin-bottom:6px;">CONTROLS &amp; FEATURES</div>
        <ul style="margin:0;padding-left:18px;display:flex;flex-direction:column;gap:5px;">
          <li><strong>3-State Tracking:</strong> Every book starts <em>Unmarked</em>. Tap any book to mark it <strong>Owned</strong>, add it to your <strong>Wishlist</strong>, or hit <strong>Clear</strong> to unmark it. You can also check off <strong>Read</strong> and add personal notes.</li>
          <li><strong>SELECT (Bulk Mode):</strong> Tap <strong>SELECT</strong> in the filter row to put checkboxes on every visible book. Use <strong>ALL</strong> to grab an entire filtered series at once, then mark them <strong>OWNED</strong>, <strong>WISHLIST</strong>, or <strong>CLEAR</strong> in one tap.</li>
          <li><strong>LOGS (Commendations):</strong> Your LCARS progress report across series and eras. Check your read/collected counts &mdash; and use <strong>EXPORT / IMPORT BACKUP</strong> inside Logs to save a JSON file of your collection before switching phones or clearing browser history.</li>
          <li><strong>SETTINGS:</strong> Switch between era color themes (<strong>TNG, TOS, DS9, VOY, ENT</strong>), adjust or mute LCARS sound effects, or open this Field Guide anytime.</li>
          <li><strong>Barcode Scanner:</strong> Use the camera scan option to look up ISBNs/UPCs and jump straight to a book &mdash; faster than a Borg cube locking onto a freighter.</li>
        </ul>
      </div>

      <div style="padding:10px 12px;border-radius:10px;background:#121622;border:1px solid #273042;">
        <div style="font-weight:900;color:#CC99CC;margin-bottom:6px;">SERIES ABBREVIATIONS DECODER</div>
        <div style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:4px 10px;font-size:0.78rem;">
          <div><strong style="color:#FF9900;">TOS</strong> &mdash; The Original Series</div>
          <div><strong style="color:#FF9900;">TAS</strong> &mdash; The Animated Series</div>
          <div><strong style="color:#FF9900;">TNG</strong> &mdash; The Next Generation</div>
          <div><strong style="color:#FF9900;">DS9</strong> &mdash; Deep Space Nine</div>
          <div><strong style="color:#FF9900;">VOY</strong> &mdash; Voyager</div>
          <div><strong style="color:#FF9900;">ENT</strong> &mdash; Enterprise</div>
          <div><strong style="color:#FF9900;">TTN</strong> &mdash; Star Trek: Titan</div>
          <div><strong style="color:#FF9900;">VAN</strong> &mdash; Vanguard</div>
          <div><strong style="color:#FF9900;">SCE</strong> &mdash; Corps of Engineers</div>
          <div><strong style="color:#FF9900;">NF</strong> &mdash; New Frontier</div>
          <div><strong style="color:#FF9900;">DIS/DSC</strong> &mdash; Discovery</div>
          <div><strong style="color:#FF9900;">PIC</strong> &mdash; Picard</div>
          <div><strong style="color:#FF9900;">LD/LOW</strong> &mdash; Lower Decks</div>
          <div><strong style="color:#FF9900;">PRO</strong> &mdash; Prodigy</div>
          <div><strong style="color:#FF9900;">SNW</strong> &mdash; Strange New Worlds</div>
          <div><strong style="color:#FF9900;">REF</strong> &mdash; Reference &amp; Non-Fiction</div>
        </div>
      </div>

      <div style="padding:10px 12px;border-radius:10px;background:#1a1306;border:1px solid #FF9900;font-size:0.78rem;">
        <div style="font-weight:900;color:#FF9900;margin-bottom:3px;">BACKUPS &amp; TIPS</div>
        Because your collection lives in your browser&rsquo;s <code>localStorage</code>, clearing site data or switching devices starts fresh &mdash; unless you export a backup first. Make it a habit after big book hauls (and remember: resistance to backing up your data is futile).
        <div style="margin-top:6px;color:#d1d5db;">Built for <strong>Talk About Trek</strong> viewers &amp; Star Trek book collectors. Live long and prosper! &#128406;</div>
      </div>
    </div>
  </div>
</div>


<script>
(function() {
  try {
    if (!sessionStorage.getItem('ct_visit_logged')) {
      sessionStorage.setItem('ct_visit_logged', '1');
      fetch('/api/event', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({event: 'visit'})
      }).catch(function(){});
    }
    if (window.matchMedia('(display-mode: standalone)').matches && !localStorage.getItem('ct_standalone_logged')) {
      localStorage.setItem('ct_standalone_logged', '1');
      fetch('/api/event', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({event: 'pwa_install'})
      }).catch(function(){});
    }
    window.addEventListener('appinstalled', function() {
      fetch('/api/event', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({event: 'pwa_install'})
      }).catch(function(){});
    });
  } catch (e) {}
})();
</script>
</body>


</html>"""








@app.get("/api/author_search")


async def api_author_search(q: str = ""):


    """Return both catalog_items (books) and short_stories matching an author query."""


    term = (q or "").strip()


    if not term:


        return {"query": term, "results": []}


    pattern = f"%{term}%"


    sql = """


    SELECT


        ci.id AS id,


        ci.title AS title,


        ci.creator AS author,


        ci.series_era AS series,


        CASE


            WHEN MAX(CASE WHEN uc.consumed IN (1, '1', 'Read', 'Yes', 'true', 'True') THEN 1 ELSE 0 END) = 1 THEN 'Read'


            ELSE 'Unread'


        END AS read_status,


        'Book' AS kind,


        NULL AS source_book


    FROM catalog_items ci


    LEFT JOIN user_copies uc ON uc.catalog_item_id = ci.id


    WHERE ci.creator LIKE ?


    GROUP BY ci.id





    UNION ALL





    SELECT


        id,


        title,


        author,


        series,


        read_status,


        'Short Story' AS kind,


        source_book


    FROM short_stories


    WHERE author LIKE ?





    ORDER BY kind ASC, title ASC


    LIMIT 100;


    """


    rows = turso_exec(sql, [pattern, pattern])


    return {"query": term, "results": rows}








@app.post("/api/toggle_read")


async def api_toggle_read(payload: dict):


    """Toggle Read/Unread status for either a Book (user_copies.consumed) or a Short Story (short_stories.read_status)."""


    item_id = payload.get("id")


    kind = (payload.get("kind") or "Book").strip()


    is_read = bool(payload.get("read", False))





    if item_id is None:


        return {"ok": False, "error": "Missing id"}





    if kind == "Short Story":


        new_status = "Read" if is_read else "Unread"


        turso_exec(


            "UPDATE short_stories SET read_status = ? WHERE id = ?;",


            [new_status, int(item_id)],


        )


        return {"ok": True, "id": item_id, "kind": kind, "read": is_read, "status": new_status}





    # Default: Book (catalog_items -> user_copies.consumed)


    val = 1 if is_read else 0


    existing = turso_exec(


        "SELECT id FROM user_copies WHERE catalog_item_id = ? LIMIT 1;",


        [int(item_id)],


    )


    if existing:


        turso_exec(


            "UPDATE user_copies SET consumed = ? WHERE catalog_item_id = ?;",


            [val, int(item_id)],


        )


    else:


        turso_exec(


            "INSERT INTO user_copies (catalog_item_id, status, consumed) VALUES (?, 'Wishlisted', ?);",


            [int(item_id), val],


        )


    return {"ok": True, "id": item_id, "kind": "Book", "read": is_read, "status": "Read" if is_read else "Unread"}






# event_fallback_422_guard
from fastapi import Request
from fastapi.responses import JSONResponse

@app.exception_handler(422)
async def _collectrek_422_handler(request: Request, exc):
    if request.url.path == "/api/event":
        return JSONResponse(status_code=202, content={"ok": True, "ignored_validation": True})
    from fastapi.exception_handlers import request_validation_exception_handler
    return await request_validation_exception_handler(request, exc)