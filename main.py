import os
import re
import html
import requests
from datetime import datetime
from fastapi import FastAPI, Form, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from dotenv import load_dotenv

load_dotenv()

TURSO_URL = os.getenv("TURSO_URL", "").replace("libsql://", "https://").rstrip("/")
TURSO_TOKEN = os.getenv("TURSO_TOKEN", "")
ADMIN_PIN = os.getenv("ADMIN_PIN", "1701")

app = FastAPI(title="CollecTrek Mobile")
app.mount("/static", StaticFiles(directory="static"), name="static")


def turso_query(sql: str, args: list = None):
    if not TURSO_URL or not TURSO_TOKEN:
        raise RuntimeError("Missing TURSO_URL or TURSO_TOKEN in environment variables.")

    stmt = {"sql": sql}
    if args:
        stmt["args"] = [
            {"type": "null"} if v is None
            else {"type": "integer", "value": str(v)} if isinstance(v, int)
            else {"type": "text", "value": str(v)}
            for v in args
        ]

    resp = requests.post(
        f"{TURSO_URL}/v2/pipeline",
        json={"requests": [{"type": "execute", "stmt": stmt}, {"type": "close"}]},
        headers={"Authorization": f"Bearer {TURSO_TOKEN}", "Content-Type": "application/json"},
        timeout=20,
    )
    resp.raise_for_status()
    result = resp.json()["results"][0]
    if result["type"] == "error":
        raise RuntimeError(result["error"]["message"])

    res_data = result["response"]["result"]
    cols = [c["name"] for c in res_data["cols"]]
    return [{col_name: cell.get("value") for col_name, cell in zip(cols, r)} for r in res_data["rows"]]


def detect_columns():
    info = turso_query("PRAGMA table_info(catalog_items);")
    col_names = [row["name"] for row in info]
    lower_map = {c.lower().strip(): c for c in col_names}

    def pick(candidates, fallback=None):
        for cand in candidates:
            if cand in lower_map:
                return lower_map[cand]
        for cand in candidates:
            for low_name, orig_name in lower_map.items():
                if cand in low_name:
                    return orig_name
        return fallback

    return {
        "all": col_names,
        "id": pick(["id", "rowid"], "rowid"),
        "title": pick(["title", "book_title", "name"], col_names[0]),
        "author": pick(["creator", "author", "authors"]),
        "series": pick(["series_era", "sub_series", "subseries", "series"]),
        "series_num": pick(["series_num", "series_number", "number", "num", "#"]),
        "pub_date": pick(["pub_date", "publication_date", "date", "year"]),
        "status": pick(["status", "owned", "collection_status", "state", "have"]),
        "notes": pick(["notes", "note", "comment"]),
        "isbn": pick(["isbn", "isbn13", "isbn10", "upc"]),
        "publisher": pick(["publisher"]),
        "cover_artist": pick(["cover_artist"]),
        "page_count": pick(["page_count"]),
        "cover_url": pick(["cover_url"]),
        "description": pick(["description"]),
    }


COLS = detect_columns()


def is_owned_val(val) -> bool:
    return str(val or "").strip().lower() in ("owned", "yes", "1", "true", "have")


@app.get("/api/debug")
def debug_schema():
    sample = turso_query("SELECT rowid AS _rowid, * FROM catalog_items LIMIT 5;")
    return {"detected_columns": COLS, "sample_rows": sample}


@app.get("/api/filters")
def get_filters():
    """Returns distinct Series, Authors, and Cover Artists for dropdown menus."""
    series_list = []
    author_list = []
    artist_list = []
    if COLS["series"]:
        rows = turso_query(f'SELECT DISTINCT TRIM("{COLS["series"]}") AS val FROM catalog_items WHERE "{COLS["series"]}" IS NOT NULL AND TRIM("{COLS["series"]}") != \'\' ORDER BY val ASC;')
        series_list = [r["val"] for r in rows]
    if COLS["author"]:
        rows = turso_query(f'SELECT DISTINCT TRIM("{COLS["author"]}") AS val FROM catalog_items WHERE "{COLS["author"]}" IS NOT NULL AND TRIM("{COLS["author"]}") != \'\' ORDER BY val ASC;')
        author_list = [r["val"] for r in rows]
    if COLS["cover_artist"]:
        rows = turso_query(f'SELECT DISTINCT TRIM("{COLS["cover_artist"]}") AS val FROM catalog_items WHERE "{COLS["cover_artist"]}" IS NOT NULL AND TRIM("{COLS["cover_artist"]}") != \'\' ORDER BY val ASC;')
        artist_list = [r["val"] for r in rows]
    return {"series": series_list, "authors": author_list, "artists": artist_list}


def query_filtered_items(q: str = "", view: str = "all", series: str = "", author: str = "", artist: str = "", include_desc: bool = True):
    if include_desc:
        select_expr = "rowid AS _rowid, *" if COLS["id"] == "rowid" else "*"
    else:
        lite_cols = [c for c in COLS["all"] if c.lower() != "description"]
        quoted = ", ".join(f'"{c}"' for c in lite_cols)
        select_expr = f"rowid AS _rowid, {quoted}" if COLS["id"] == "rowid" else quoted
    where_clauses = []
    params = []

    if COLS["status"]:
        st_col = f'LOWER(TRIM(COALESCE("{COLS["status"]}", \'\')))'
        if view == "owned":
            where_clauses.append(f"{st_col} IN ('owned', 'yes', '1', 'true', 'have')")
        elif view == "wishlist":
            where_clauses.append(f"{st_col} NOT IN ('owned', 'yes', '1', 'true', 'have')")

    if series and COLS["series"]:
        where_clauses.append(f'TRIM("{COLS["series"]}") = ?')
        params.append(series)

    if author and COLS["author"]:
        where_clauses.append(f'TRIM("{COLS["author"]}") = ?')
        params.append(author)

    if artist and COLS["cover_artist"]:
        where_clauses.append(f'TRIM("{COLS["cover_artist"]}") = ?')
        params.append(artist)

    if q.strip():
        like_term = f"%{q.strip()}%"
        search_fields = [
            c for c in [
                COLS["title"], COLS["author"], COLS["series"],
                COLS["publisher"], COLS["cover_artist"],
                COLS["isbn"], COLS["notes"], COLS["description"]
            ] if c
        ]
        or_parts = [f'"{f}" LIKE ?' for f in search_fields]
        where_clauses.append(f"({' OR '.join(or_parts)})")
        params.extend([like_term] * len(search_fields))

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    order_col = COLS["pub_date"] or COLS["title"]
    sql = f'SELECT {select_expr} FROM catalog_items {where_sql} ORDER BY "{order_col}" ASC;'
    return turso_query(sql, params)


@app.get("/api/items")
def get_items(q: str = "", view: str = "all", series: str = "", author: str = "", artist: str = ""):
    rows = query_filtered_items(q=q, view=view, series=series, author=author, artist=artist, include_desc=False)
    return {"cols": COLS, "items": rows}


@app.get("/api/item/{item_id}")
def get_single_item(item_id: str):
    where_col = "rowid" if COLS["id"] == "rowid" else f'"{COLS["id"]}"'
    rows = turso_query(f"SELECT rowid AS _rowid, * FROM catalog_items WHERE {where_col} = ? LIMIT 1;", [item_id])
    if not rows:
        raise HTTPException(status_code=404, detail="Item not found")
    return {"item": rows[0]}


@app.get("/print", response_class=HTMLResponse)
def print_checklist(
    q: str = "",
    view: str = "all",
    series: str = "",
    author: str = "",
    artist: str = "",
    desc: int = 0,
):
    rows = query_filtered_items(q=q, view=view, series=series, author=author, artist=artist, include_desc=False)
    include_desc = bool(desc)
    timestamp = datetime.now().strftime("%B %d, %Y at %I:%M %p")

    grouped = {}
    for r in rows:
        ser = (r.get(COLS["series"]) if COLS["series"] else "") or "Uncategorized / General"
        grouped.setdefault(str(ser).strip(), []).append(r)

    sections_html = []
    for ser_name in sorted(grouped.keys()):
        items = grouped[ser_name]
        rows_html = []
        for r in items:
            owned = is_owned_val(r.get(COLS["status"]) if COLS["status"] else "")
            box = "&#9745;" if owned else "&#9744;"
            num = html.escape(str((r.get(COLS["series_num"]) if COLS["series_num"] else "") or ""))
            title = html.escape(str((r.get(COLS["title"]) if COLS["title"] else "") or "Untitled"))
            auth = html.escape(str((r.get(COLS["author"]) if COLS["author"] else "") or ""))
            pub = html.escape(str((r.get(COLS["publisher"]) if COLS["publisher"] else "") or ""))
            pdate = html.escape(str((r.get(COLS["pub_date"]) if COLS["pub_date"] else "") or ""))
            isbn = html.escape(str((r.get(COLS["isbn"]) if COLS["isbn"] else "") or ""))
            notes = html.escape(str((r.get(COLS["notes"]) if COLS["notes"] else "") or ""))
            syn = html.escape(str((r.get(COLS["description"]) if COLS["description"] else "") or ""))

            extras = []
            if include_desc and syn:
                short_syn = syn[:360] + ("..." if len(syn) > 360 else "")
                extras.append(f'<div class="desc">{short_syn}</div>')
            if notes:
                extras.append(f'<div class="note">Note: {notes}</div>')

            rows_html.append(
                f"<tr>"
                f"<td class='chk'>{box}</td>"
                f"<td class='num'>{num}</td>"
                f"<td><strong>{title}</strong>{''.join(extras)}</td>"
                f"<td>{auth}</td>"
                f"<td>{pub}</td>"
                f"<td>{pdate}</td>"
                f"<td class='isbn'>{isbn}</td>"
                f"</tr>"
            )
        sections_html.append(
            f"<h2>{html.escape(ser_name)} <span class='subcnt'>({len(items)} items)</span></h2>"
            f"<table>"
            f"<thead><tr><th>Have</th><th>#</th><th>Title</th><th>Author</th><th>Publisher</th><th>Date</th><th>ISBN</th></tr></thead>"
            f"<tbody>{''.join(rows_html)}</tbody>"
            f"</table>"
        )

    filter_parts = [f"View: <strong>{html.escape(view.upper())}</strong>"]
    if series:
        filter_parts.append(f"Series: <strong>{html.escape(series)}</strong>")
    if author:
        filter_parts.append(f"Author: <strong>{html.escape(author)}</strong>")
    if artist:
        filter_parts.append(f"Artist: <strong>{html.escape(artist)}</strong>")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>CollecTrek Checklist - {html.escape(view.upper())}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Arial, sans-serif; color: #111; margin: 18px; font-size: 10pt; }}
  .print-bar {{ background: #f1f5f9; border: 1px solid #cbd5e1; padding: 10px 14px; border-radius: 8px; margin-bottom: 14px; display: flex; flex-wrap: wrap; gap: 10px; justify-content: space-between; align-items: center; }}
  .print-bar button, .print-bar a {{ background: #0f172a; color: #fff; border: none; padding: 8px 14px; border-radius: 6px; font-weight: 700; text-decoration: none; font-size: 0.9rem; cursor: pointer; }}
  .print-bar a.secondary {{ background: #475569; }}
  .header {{ border-bottom: 3px solid #111; padding-bottom: 8px; margin-bottom: 14px; display: flex; flex-wrap: wrap; justify-content: space-between; gap: 8px; }}
  .header h1 {{ margin: 0; font-size: 16pt; }}
  .meta {{ font-size: 9pt; color: #444; }}
  h2 {{ font-size: 11.5pt; background: #e2e8f0; padding: 5px 10px; margin: 16px 0 6px 0; border-left: 4px solid #0f172a; page-break-after: avoid; }}
  .subcnt {{ font-weight: normal; font-size: 9pt; color: #334155; }}
  table {{ width: 100%; border-collapse: collapse; margin-bottom: 10px; }}
  th, td {{ border-bottom: 1px solid #cbd5e1; padding: 5px 6px; text-align: left; vertical-align: top; }}
  th {{ font-size: 8.5pt; text-transform: uppercase; color: #334155; border-bottom: 2px solid #94a3b8; }}
  td.chk {{ width: 32px; text-align: center; font-size: 12pt; }}
  td.num {{ width: 36px; color: #475569; }}
  td.isbn {{ font-family: monospace; font-size: 8.5pt; white-space: nowrap; }}
  .desc {{ font-size: 8.5pt; color: #334155; margin-top: 3px; line-height: 1.35; }}
  .note {{ font-size: 8.5pt; color: #0f172a; font-style: italic; margin-top: 2px; }}
  @media print {{
    .print-bar {{ display: none; }}
    body {{ margin: 8mm; }}
    tr {{ page-break-inside: avoid; }}
  }}
</style>
</head>
<body>
  <div class="print-bar">
    <span><strong>{len(rows)} books</strong> ready to print or save as PDF.</span>
    <div style="display:flex; gap:8px;">
      <a class="secondary" href="/">Back to App</a>
      <button onclick="window.print()">Print / Save PDF</button>
    </div>
  </div>
  <div class="header">
    <div>
      <h1>CollecTrek - Star Trek Printed Media Checklist</h1>
      <div class="meta">{" &bull; ".join(filter_parts)}</div>
    </div>
    <div class="meta">Generated {timestamp}<br>Total Listed: <strong>{len(rows)}</strong></div>
  </div>
  {''.join(sections_html) if sections_html else '<p>No books match this filter.</p>'}
</body>
</html>"""


@app.post("/api/update-item")
def update_item(
    item_id: str = Form(...),
    new_status: str = Form(...),
    notes: str = Form(""),
    pin: str = Form(...),
):
    if pin != ADMIN_PIN:
        raise HTTPException(status_code=401, detail="Invalid Admin PIN")

    where_col = "rowid" if COLS["id"] == "rowid" else f'"{COLS["id"]}"'
    updates = []
    params = []

    if COLS["status"]:
        updates.append(f'"{COLS["status"]}" = ?')
        params.append(new_status)
    if COLS["notes"]:
        updates.append(f'"{COLS["notes"]}" = ?')
        params.append(notes)

    if not updates:
        raise HTTPException(status_code=400, detail="No editable columns found")

    try:
        params.append(item_id)
        sql = f'UPDATE catalog_items SET {", ".join(updates)} WHERE {where_col} = ?;'
        turso_query(sql, params)

        existing_copy = turso_query(
            "SELECT id FROM user_copies WHERE catalog_item_id = ? LIMIT 1;",
            [item_id],
        )
        if existing_copy:
            turso_query(
                "UPDATE user_copies SET status = ?, condition_notes = ? WHERE catalog_item_id = ?;",
                [new_status, notes, item_id],
            )
        else:
            item_rows = turso_query(
                f"SELECT * FROM catalog_items WHERE {where_col} = ? LIMIT 1;",
                [item_id],
            )
            isbn_val = ""
            if item_rows and COLS["isbn"]:
                isbn_val = (item_rows[0].get(COLS["isbn"]) or "").replace("-", "").strip()
            turso_query(
                "INSERT INTO user_copies (catalog_item_id, status, format_edition, isbn_upc, consumed, condition_notes) "
                "VALUES (?, ?, 'Paperback', ?, 0, ?);",
                [item_id, new_status, isbn_val, notes],
            )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    return {"ok": True}


@app.post("/api/add-item")
def add_item(
    title: str = Form(...),
    author: str = Form(""),
    sub_series: str = Form("Scanned / Added"),
    pub_date: str = Form(""),
    isbn: str = Form(""),
    publisher: str = Form(""),
    page_count: str = Form(""),
    cover_url: str = Form(""),
    description: str = Form(""),
    status: str = Form("Owned"),
    pin: str = Form(...),
):
    if pin != ADMIN_PIN:
        raise HTTPException(status_code=401, detail="Invalid Admin PIN")

    clean_isbn = isbn.replace("-", "").strip()
    clean_pages = int(re.sub(r"[^0-9]", "", page_count)) if re.sub(r"[^0-9]", "", page_count or "") else None

    insert_cols = []
    insert_vals = []

    if "media_type" in COLS["all"]:
        insert_cols.append('"media_type"')
        insert_vals.append("Book - Fiction")

    mapping = [
        (COLS["title"], title),
        (COLS["author"], author),
        (COLS["series"], sub_series),
        (COLS["pub_date"], pub_date),
        (COLS["isbn"], clean_isbn),
        (COLS["publisher"], publisher),
        (COLS["page_count"], clean_pages),
        (COLS["cover_url"], cover_url),
        (COLS["description"], description),
        (COLS["status"], status),
    ]
    for col_name, val in mapping:
        if col_name and val is not None and val != "":
            insert_cols.append(f'"{col_name}"')
            insert_vals.append(val)

    placeholders = ", ".join(["?"] * len(insert_vals))
    sql = f'INSERT INTO catalog_items ({", ".join(insert_cols)}) VALUES ({placeholders});'
    try:
        turso_query(sql, insert_vals)
        created = turso_query("SELECT rowid AS _rowid, * FROM catalog_items ORDER BY rowid DESC LIMIT 1;")
        if created:
            new_id = created[0].get(COLS["id"]) or created[0].get("_rowid")
            if new_id is not None:
                turso_query(
                    "INSERT INTO user_copies (catalog_item_id, status, format_edition, isbn_upc, consumed, condition_notes) "
                    "VALUES (?, ?, 'Paperback', ?, 0, '');",
                    [new_id, status, clean_isbn],
                )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    return {"ok": True}


@app.get("/api/isbn/{isbn}")
def lookup_isbn(isbn: str):
    clean_isbn = re.sub(r"[^0-9Xx]", "", isbn or "")
    local_match = None
    if COLS["isbn"]:
        rows = turso_query(
            f'SELECT rowid AS _rowid, * FROM catalog_items WHERE REPLACE(COALESCE("{COLS["isbn"]}", \'\'), \'-\', \'\') = ? LIMIT 1;',
            [clean_isbn],
        )
        if rows:
            local_match = rows[0]

    meta = {}
    # 1. Google Books lookup
    try:
        gb_resp = requests.get(
            "https://www.googleapis.com/books/v1/volumes",
            params={"q": f"isbn:{clean_isbn}", "maxResults": 1},
            timeout=6,
        )
        if gb_resp.status_code == 200:
            items = gb_resp.json().get("items") or []
            if items:
                info = items[0].get("volumeInfo") or {}
                imgs = info.get("imageLinks") or {}
                cov = (imgs.get("large") or imgs.get("medium") or imgs.get("thumbnail") or "").replace("&edge=curl", "")
                if cov.startswith("http://"):
                    cov = "https://" + cov[7:]
                meta.update({
                    "title": (info.get("title") or "").strip(),
                    "author": ", ".join(info.get("authors") or []),
                    "pub_date": str(info.get("publishedDate") or "").strip(),
                    "publisher": (info.get("publisher") or "").strip(),
                    "page_count": str(info.get("pageCount") or "").strip(),
                    "cover_url": cov,
                    "description": (info.get("description") or "").strip(),
                    "isbn": clean_isbn,
                })
    except Exception:
        pass

    # 2. Open Library supplement/fallback
    try:
        ol_resp = requests.get(f"https://openlibrary.org/isbn/{clean_isbn}.json", timeout=5)
        if ol_resp.status_code == 200:
            raw = ol_resp.json()
            if not meta.get("title"):
                meta["title"] = (raw.get("title") or "").strip()
            if not meta.get("pub_date"):
                meta["pub_date"] = str(raw.get("publish_date") or "").strip()
            if not meta.get("publisher") and raw.get("publishers"):
                meta["publisher"] = str(raw["publishers"][0]).strip()
            if not meta.get("page_count") and raw.get("number_of_pages"):
                meta["page_count"] = str(raw["number_of_pages"])
            if not meta.get("author"):
                author_names = []
                for a in raw.get("authors", []):
                    key = a.get("key")
                    if key:
                        a_resp = requests.get(f"https://openlibrary.org{key}.json", timeout=3)
                        if a_resp.status_code == 200:
                            nm = (a_resp.json().get("name") or "").strip()
                            if nm:
                                author_names.append(nm)
                meta["author"] = ", ".join(author_names)
            if not meta.get("description"):
                works = raw.get("works") or []
                if works and works[0].get("key"):
                    wr = requests.get(f"https://openlibrary.org{works[0]['key']}.json", timeout=4)
                    if wr.status_code == 200:
                        wd = wr.json().get("description")
                        if isinstance(wd, dict):
                            wd = wd.get("value", "")
                        if isinstance(wd, str) and wd.strip():
                            meta["description"] = wd.strip()
            if not meta.get("cover_url"):
                ol_cov = f"https://covers.openlibrary.org/b/isbn/{clean_isbn}-L.jpg?default=false"
                cr = requests.head(ol_cov, timeout=4, allow_redirects=True)
                if cr.status_code == 200:
                    meta["cover_url"] = ol_cov
            meta["isbn"] = clean_isbn
    except Exception:
        pass

    return {"isbn": clean_isbn, "in_catalog": local_match, "open_library": meta if meta else None}


@app.get("/", response_class=HTMLResponse)
def index():
    return """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no" />
  <meta name="theme-color" content="#0b0f19" />
  <title>CollecTrek</title>
  <link rel="manifest" href="/static/manifest.json" />
  <script src="https://unpkg.com/html5-qrcode@2.3.8/html5-qrcode.min.js" defer></script>
  <style>
    :root { --bg: #0b0f19; --card: #151c2e; --accent: #f59e0b; --blue: #38bdf8; --green: #22c55e; --text: #f1f5f9; --muted: #94a3b8; }
    * { box-sizing: border-box; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
    body { margin: 0; background: var(--bg); color: var(--text); padding-bottom: 80px; }
    header { background: #111827; padding: 14px 16px; border-bottom: 2px solid var(--accent); display: flex; justify-content: space-between; align-items: center; position: sticky; top: 0; z-index: 10; }
    header h1 { margin: 0; font-size: 1.25rem; letter-spacing: 1px; color: var(--accent); }
    .pin-btn { background: #1e293b; color: var(--blue); border: 1px solid #334155; padding: 6px 10px; border-radius: 8px; font-size: 0.8rem; cursor: pointer; }
    .pin-btn.unlocked { border-color: var(--green); color: var(--green); }
    .container { padding: 14px; max-width: 640px; margin: auto; }
    .nav-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-bottom: 12px; }
    .nav-btn { background: var(--card); border: 1px solid #26314d; color: var(--text); padding: 12px 10px; border-radius: 12px; font-weight: 600; font-size: 0.92rem; text-align: center; cursor: pointer; }
    .nav-btn.active { border-color: var(--accent); background: #1e263d; color: var(--accent); }
    .nav-btn.print-nav { border-color: #38bdf8; color: #38bdf8; }
    .filter-row { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 6px; margin-bottom: 10px; }
    select { width: 100%; padding: 9px 6px; border-radius: 10px; border: 1px solid #334155; background: #1e293b; color: var(--text); font-size: 0.82rem; }
    .search-row { display: flex; gap: 8px; margin-bottom: 12px; }
    .search-box { flex: 1; padding: 12px 14px; border-radius: 10px; border: 1px solid #334155; background: #1e293b; color: var(--text); font-size: 1rem; }
    .scan-btn { background: var(--accent); color: #0b0f19; border: none; border-radius: 10px; padding: 0 14px; font-weight: 700; font-size: 0.9rem; cursor: pointer; white-space: nowrap; }
    .book-card { background: var(--card); border-radius: 12px; padding: 12px; margin-bottom: 10px; border-left: 4px solid var(--blue); cursor: pointer; display: flex; gap: 12px; align-items: flex-start; }
    .book-card.owned { border-left-color: var(--green); }
    .card-thumb { width: 52px; height: 78px; object-fit: cover; border-radius: 6px; background: #0f172a; flex-shrink: 0; border: 1px solid #26314d; }
    .card-body { flex: 1; min-width: 0; }
    .book-title { font-weight: 700; font-size: 1.02rem; margin-bottom: 3px; }
    .book-meta { font-size: 0.83rem; color: var(--muted); margin-bottom: 6px; }
    .badge-row { display: flex; justify-content: space-between; align-items: center; }
    .badge { padding: 3px 9px; border-radius: 999px; font-size: 0.75rem; font-weight: 700; text-transform: uppercase; background: #1e293b; color: var(--blue); }
    .badge.owned { background: rgba(34, 197, 94, 0.15); color: var(--green); }
    .modal-backdrop { display: none; position: fixed; inset: 0; background: rgba(0,0,0,0.8); z-index: 50; align-items: flex-end; justify-content: center; }
    .modal-backdrop.open { display: flex; }
    .modal-sheet { background: #111827; width: 100%; max-width: 640px; border-top: 2px solid var(--accent); border-radius: 18px 18px 0 0; padding: 18px; max-height: 90vh; overflow-y: auto; }
    .modal-header { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; margin-bottom: 12px; }
    .close-btn { background: #1e293b; color: var(--text); border: none; border-radius: 8px; padding: 6px 12px; font-size: 1rem; cursor: pointer; }
    .detail-hero { display: flex; gap: 14px; margin-bottom: 12px; align-items: flex-start; }
    .detail-cover { width: 105px; max-height: 160px; object-fit: cover; border-radius: 8px; border: 1px solid #334155; background: #151c2e; flex-shrink: 0; }
    .detail-grid { flex: 1; display: grid; grid-template-columns: 95px 1fr; gap: 6px; font-size: 0.86rem; background: var(--card); padding: 10px; border-radius: 10px; }
    .detail-label { color: var(--muted); font-weight: 600; }
    .synopsis-box { background: var(--card); border-left: 3px solid var(--blue); padding: 10px 12px; border-radius: 8px; font-size: 0.88rem; line-height: 1.45; color: #e2e8f0; margin-bottom: 12px; max-height: 170px; overflow-y: auto; white-space: pre-wrap; }
    input.field-in, textarea { width: 100%; background: #1e293b; color: var(--text); border: 1px solid #334155; border-radius: 10px; padding: 10px; font-size: 0.95rem; margin-bottom: 10px; }
    textarea { min-height: 70px; }
    .action-row { display: flex; gap: 10px; }
    .primary-btn { flex: 1; background: var(--accent); color: #0b0f19; border: none; padding: 12px; border-radius: 10px; font-weight: 700; font-size: 0.95rem; cursor: pointer; }
    .secondary-btn { flex: 1; background: var(--green); color: #0b0f19; border: none; padding: 12px; border-radius: 10px; font-weight: 700; font-size: 0.95rem; cursor: pointer; }
    #reader { width: 100%; border-radius: 12px; overflow: hidden; margin-bottom: 12px; }
    .load-more-btn { width: 100%; background: #1e293b; color: var(--accent); border: 1px solid var(--accent); padding: 12px; border-radius: 10px; font-weight: 700; margin-top: 8px; cursor: pointer; }
  </style>
</head>
<body>
  <header>
    <h1>COLLECTREK</h1>
    <button class="pin-btn" id="pinBtn" onclick="setPin()">Unlock Edit</button>
  </header>

  <div class="container">
    <div class="nav-grid">
      <button class="nav-btn active" id="btn-all" onclick="setView('all')">Master Catalog</button>
      <button class="nav-btn" id="btn-owned" onclick="setView('owned')">My Collection</button>
      <button class="nav-btn" id="btn-wishlist" onclick="setView('wishlist')">Wishlist</button>
      <button class="nav-btn print-nav" onclick="openPrintableList()">Print / Save PDF</button>
    </div>

    <div class="filter-row">
      <select id="seriesFilter" onchange="loadItems()"><option value="">All Series</option></select>
      <select id="authorFilter" onchange="loadItems()"><option value="">All Authors</option></select>
      <select id="artistFilter" onchange="loadItems()"><option value="">All Cover Artists</option></select>
    </div>

    <div class="search-row">
      <input type="search" id="searchInput" class="search-box" placeholder="Search title, author, artist, publisher, synopsis..." oninput="loadItems()" />
      <button class="scan-btn" onclick="openScanner()">Scan ISBN</button>
    </div>

    <div id="countLabel" style="font-size:0.82rem; color:#94a3b8; margin-bottom:8px;"></div>
    <div id="results">Loading catalog...</div>
    <button id="loadMoreBtn" class="load-more-btn" style="display:none;" onclick="renderMore()">Load More Books</button>
  </div>

  <!-- Book Detail Modal -->
  <div class="modal-backdrop" id="detailModal" onclick="if(event.target===this) closeDetail()">
    <div class="modal-sheet">
      <div class="modal-header">
        <div>
          <div id="dTitle" style="font-size:1.18rem; font-weight:700; color:var(--accent);"></div>
          <div id="dSub" style="font-size:0.9rem; color:var(--muted); margin-top:2px;"></div>
        </div>
        <button class="close-btn" onclick="closeDetail()">✕</button>
      </div>
      <div class="detail-hero">
        <img id="dCoverImg" class="detail-cover" src="" alt="Cover" style="display:none;" />
        <div class="detail-grid" id="dGrid"></div>
      </div>
      <div id="dSynopsisWrap" style="display:none;">
        <div style="font-size:0.82rem; color:var(--blue); font-weight:700; margin-bottom:4px;">SYNOPSIS</div>
        <div class="synopsis-box" id="dSynopsis"></div>
      </div>
      <label style="display:block; font-size:0.82rem; color:var(--muted); font-weight:700; margin-bottom:4px;">MY COLLECTION NOTES</label>
      <textarea id="dNotes" placeholder="Condition, printing notes, signed copy, etc."></textarea>
      <div class="action-row">
        <button class="secondary-btn" id="dToggleStatusBtn" onclick="saveBookChanges(true)">Toggle Status</button>
        <button class="primary-btn" onclick="saveBookChanges(false)">Save Notes</button>
      </div>
    </div>
  </div>

  <!-- Barcode Scanner & Add-to-Collection Modal -->
  <div class="modal-backdrop" id="scanModal" onclick="if(event.target===this) closeScanner()">
    <div class="modal-sheet">
      <div class="modal-header">
        <div style="font-size:1.1rem; font-weight:700; color:var(--accent);">Scan Book Barcode (ISBN/UPC)</div>
        <button class="close-btn" onclick="closeScanner()">✕</button>
      </div>
      <div id="reader"></div>
      <div id="scanResult" style="font-size:0.95rem; color:var(--text);">Point your camera at the barcode on the back cover.</div>
      <div id="addFormBox" style="display:none; margin-top:12px; border-top:1px solid #334155; padding-top:12px;">
        <div style="font-weight:700; color:var(--green); margin-bottom:8px;">Add New Book to Collection</div>
        <input id="newTitle" class="field-in" placeholder="Book Title" />
        <input id="newAuthor" class="field-in" placeholder="Author" />
        <input id="newSeries" class="field-in" placeholder="Sub-Series (e.g., TOS, TNG, Reference)" />
        <input id="newPublisher" class="field-in" placeholder="Publisher (e.g., Pocket Books)" />
        <input id="newPubDate" class="field-in" placeholder="Pub. Date (e.g., 1994)" />
        <input id="newIsbn" class="field-in" placeholder="ISBN / UPC" />
        <input type="hidden" id="newPages" />
        <input type="hidden" id="newCoverUrl" />
        <textarea id="newDescription" placeholder="Synopsis / Description"></textarea>
        <div class="action-row">
          <button class="secondary-btn" onclick="submitNewBook('Owned')">+ Add to My Collection</button>
          <button class="primary-btn" onclick="submitNewBook('Wishlist')">+ Add to Wishlist</button>
        </div>
      </div>
    </div>
  </div>

  <script>
    let currentView = 'all';
    let adminPin = localStorage.getItem('collectrek_pin') || '';
    let loadedItems = [];
    let renderedCount = 0;
    const PAGE_SIZE = 100;
    let colMap = {};
    let activeBook = null;
    let html5QrCode = null;
    let isLookingUp = false;

    function updatePinButton() {
      const btn = document.getElementById('pinBtn');
      if (adminPin) { btn.innerText = 'Edit Unlocked'; btn.classList.add('unlocked'); }
      else { btn.innerText = 'Unlock Edit'; btn.classList.remove('unlocked'); }
    }
    updatePinButton();

    function setPin() {
      const p = prompt('Enter Admin PIN (default 1701 unless changed in Render):', adminPin);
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
      const author = document.getElementById('authorFilter').value;
      const artist = document.getElementById('artistFilter').value;
      const includeDesc = confirm('Include book synopses/descriptions on the printable checklist?\n\nOK = Yes (Annotated List)\nCancel = No (Compact Bookstore Hunt List)') ? 1 : 0;
      const url = `/print?view=${encodeURIComponent(currentView)}&q=${encodeURIComponent(q)}&series=${encodeURIComponent(series)}&author=${encodeURIComponent(author)}&artist=${encodeURIComponent(artist)}&desc=${includeDesc}`;
      window.location.href = url;
    }

    function isItemOwned(statusVal) {
      const s = (statusVal || '').toString().trim().toLowerCase();
      return ['owned', 'yes', '1', 'true', 'have'].includes(s);
    }

    async function loadFilters() {
      const res = await fetch('/api/filters');
      const data = await res.json();
      const sSel = document.getElementById('seriesFilter');
      data.series.forEach(s => { const o = document.createElement('option'); o.value = s; o.textContent = s; sSel.appendChild(o); });
      const aSel = document.getElementById('authorFilter');
      data.authors.forEach(a => { const o = document.createElement('option'); o.value = a; o.textContent = a; aSel.appendChild(o); });
      const artSel = document.getElementById('artistFilter');
      (data.artists || []).forEach(ar => { const o = document.createElement('option'); o.value = ar; o.textContent = ar; artSel.appendChild(o); });
    }

    async function loadItems() {
      const container = document.getElementById('results');
      try {
      const q = document.getElementById('searchInput').value;
      const series = document.getElementById('seriesFilter').value;
      const author = document.getElementById('authorFilter').value;
      const artist = document.getElementById('artistFilter').value;
      const res = await fetch(`/api/items?view=${currentView}&q=${encodeURIComponent(q)}&series=${encodeURIComponent(series)}&author=${encodeURIComponent(author)}&artist=${encodeURIComponent(artist)}`);
      const data = await res.json();
      colMap = data.cols;
      loadedItems = data.items;
      renderedCount = 0;

      document.getElementById('countLabel').innerText = `Showing ${loadedItems.length} books (${currentView.toUpperCase()})`;
      const container = document.getElementById('results');
      container.innerHTML = '';

      if (!loadedItems.length) {
        container.innerHTML = '<p style="color:#94a3b8;text-align:center;">No matching books found.</p>';
        document.getElementById('loadMoreBtn').style.display = 'none';
        return;
      }
      renderMore();
      } catch (err) {
        container.innerHTML = `<div style="background:#1e293b;border:1px solid #ef4444;color:#fca5a5;padding:12px;border-radius:10px;"><strong>Catalog Load Error:</strong> ${err.message}</div>`;
      }
    }

    function renderMore() {
      const container = document.getElementById('results');
      const slice = loadedItems.slice(renderedCount, renderedCount + PAGE_SIZE);
      const html = slice.map((item, offset) => {
        const idx = renderedCount + offset;
        const title = item[colMap.title] || 'Untitled';
        const author = colMap.author && item[colMap.author] ? item[colMap.author] : '';
        const series = colMap.series && item[colMap.series] ? item[colMap.series] : '';
        const num = colMap.series_num && item[colMap.series_num] ? '#' + item[colMap.series_num] : '';
        const cover = colMap.cover_url && item[colMap.cover_url] ? item[colMap.cover_url] : '';
        const rawStatus = colMap.status && item[colMap.status] ? item[colMap.status] : 'Wishlist';
        const owned = isItemOwned(rawStatus);
        const thumbHtml = cover ? `<img class="card-thumb" src="${cover}" loading="lazy" alt="" onerror="this.style.display='none'" />` : '';
        return `
          <div class="book-card ${owned ? 'owned' : ''}" onclick="openDetail(${idx})">
            ${thumbHtml}
            <div class="card-body">
              <div class="book-title">${title}</div>
              <div class="book-meta">${[series, num, author].filter(Boolean).join(' • ')}</div>
              <div class="badge-row">
                <span class="badge ${owned ? 'owned' : ''}">${owned ? 'Owned' : 'Wishlist'}</span>
                <span style="font-size:0.78rem; color:#94a3b8;">Details ›</span>
              </div>
            </div>
          </div>`;
      }).join('');
      container.insertAdjacentHTML('beforeend', html);
      renderedCount += slice.length;
      document.getElementById('loadMoreBtn').style.display = renderedCount < loadedItems.length ? 'block' : 'none';
    }

    function openDetail(idx) {
      activeBook = loadedItems[idx];
      const title = activeBook[colMap.title] || 'Untitled';
      const author = colMap.author ? (activeBook[colMap.author] || 'Unknown Author') : '';
      const rawStatus = colMap.status ? (activeBook[colMap.status] || 'Wishlist') : 'Wishlist';
      const owned = isItemOwned(rawStatus);

      document.getElementById('dTitle').innerText = title;
      document.getElementById('dSub').innerText = author;
      document.getElementById('dNotes').value = colMap.notes ? (activeBook[colMap.notes] || '') : '';
      document.getElementById('dToggleStatusBtn').innerText = owned ? 'Move to Wishlist' : 'Mark as Owned';

      const covUrl = colMap.cover_url ? (activeBook[colMap.cover_url] || '').trim() : '';
      const covImg = document.getElementById('dCoverImg');
      if (covUrl) {
        covImg.src = covUrl;
        covImg.style.display = 'block';
      } else {
        covImg.style.display = 'none';
      }

      const fields = [
        ['Status', owned ? 'Owned' : 'Wishlist'],
        ['Sub-Series', colMap.series ? activeBook[colMap.series] : ''],
        ['Series #', colMap.series_num ? activeBook[colMap.series_num] : ''],
        ['Publisher', colMap.publisher ? activeBook[colMap.publisher] : ''],
        ['Cover Art', colMap.cover_artist ? activeBook[colMap.cover_artist] : ''],
        ['Pages', colMap.page_count ? activeBook[colMap.page_count] : ''],
        ['Pub. Date', colMap.pub_date ? activeBook[colMap.pub_date] : ''],
        ['ISBN', colMap.isbn ? activeBook[colMap.isbn] : ''],
      ];
      document.getElementById('dGrid').innerHTML = fields
        .filter(([_, val]) => val !== null && val !== undefined && String(val).trim() !== '')
        .map(([label, val]) => `<div class="detail-label">${label}</div><div>${val}</div>`)
        .join('');

      const synWrap = document.getElementById('dSynopsisWrap');
      synWrap.style.display = 'none';
      document.getElementById('detailModal').classList.add('open');

      const itemId = activeBook[colMap.id] || activeBook._rowid;
      if (itemId && colMap.description) {
        fetch(`/api/item/${encodeURIComponent(itemId)}`)
          .then(r => r.ok ? r.json() : null)
          .then(d => {
            if (!d || !d.item || !activeBook) return;
            const fullSyn = (d.item[colMap.description] || '').trim();
            if (fullSyn) {
              document.getElementById('dSynopsis').innerText = fullSyn;
              synWrap.style.display = 'block';
            }
          })
          .catch(() => {});
      }
    }

    function closeDetail() {
      document.getElementById('detailModal').classList.remove('open');
      activeBook = null;
    }

    async function saveBookChanges(flipStatus) {
      if (!adminPin) { setPin(); if (!adminPin) return; }
      const id = activeBook[colMap.id] || activeBook._rowid;
      const currentStatus = colMap.status ? (activeBook[colMap.status] || 'Wishlist') : 'Wishlist';
      const owned = isItemOwned(currentStatus);
      const nextStatus = flipStatus ? (owned ? 'Wishlist' : 'Owned') : (owned ? 'Owned' : 'Wishlist');
      const notes = document.getElementById('dNotes').value;

      const form = new URLSearchParams({ item_id: id, new_status: nextStatus, notes: notes, pin: adminPin });
      const res = await fetch('/api/update-item', { method: 'POST', body: form });
      if (res.status === 401) {
        alert('Wrong Admin PIN. Tap Unlock Edit to enter the PIN set in Render.');
        localStorage.removeItem('collectrek_pin');
        adminPin = '';
        updatePinButton();
      } else if (res.ok) {
        closeDetail();
        loadItems();
      } else {
        const err = await res.json().catch(() => ({}));
        alert('Could not save changes: ' + (err.detail || res.status));
      }
    }

    function openScanner() {
      isLookingUp = false;
      document.getElementById('scanModal').classList.add('open');
      document.getElementById('addFormBox').style.display = 'none';
      document.getElementById('scanResult').innerText = 'Starting camera...';
      html5QrCode = new Html5Qrcode("reader");
      html5QrCode.start(
        { facingMode: "environment" },
        { fps: 10, qrbox: { width: 250, height: 140 } },
        async (decodedText) => {
          if (isLookingUp) return;
          isLookingUp = true;
          try { await html5QrCode.stop(); } catch (e) {}
          document.getElementById('scanResult').innerText = `Scanned ${decodedText} — looking up...`;

          try {
            const res = await fetch(`/api/isbn/${encodeURIComponent(decodedText)}`);
            if (!res.ok) throw new Error(`Server returned ${res.status}`);
            const data = await res.json();

            if (data.in_catalog) {
              closeScanner();
              loadedItems = [data.in_catalog];
              openDetail(0);
            } else {
              const info = data.open_library || {};
              document.getElementById('scanResult').innerText = info.title
                ? `Found metadata online! Review details below and tap Add:`
                : `ISBN ${data.isbn} not in your catalog yet. Enter details below to add it:`;
              document.getElementById('newTitle').value = info.title || '';
              document.getElementById('newAuthor').value = info.author || '';
              document.getElementById('newPublisher').value = info.publisher || '';
              document.getElementById('newPubDate').value = info.pub_date || '';
              document.getElementById('newIsbn').value = data.isbn;
              document.getElementById('newPages').value = info.page_count || '';
              document.getElementById('newCoverUrl').value = info.cover_url || '';
              document.getElementById('newDescription').value = info.description || '';
              document.getElementById('addFormBox').style.display = 'block';
            }
          } catch (err) {
            const cleanCode = decodedText.replace(/-/g, '').trim();
            document.getElementById('scanResult').innerText = `Lookup failed (${err.message}). Enter details below to add ISBN ${cleanCode}:`;
            document.getElementById('newTitle').value = '';
            document.getElementById('newAuthor').value = '';
            document.getElementById('newPublisher').value = '';
            document.getElementById('newPubDate').value = '';
            document.getElementById('newIsbn').value = cleanCode;
            document.getElementById('newPages').value = '';
            document.getElementById('newCoverUrl').value = '';
            document.getElementById('newDescription').value = '';
            document.getElementById('addFormBox').style.display = 'block';
          }
        },
        () => {}
      ).catch(err => {
        document.getElementById('scanResult').innerText = 'Camera unavailable: ' + err;
      });
    }

    async function submitNewBook(statusChoice) {
      if (!adminPin) { setPin(); if (!adminPin) return; }
      const title = document.getElementById('newTitle').value.trim();
      if (!title) { alert('Please enter a book title.'); return; }

      const form = new URLSearchParams({
        title: title,
        author: document.getElementById('newAuthor').value.trim(),
        sub_series: document.getElementById('newSeries').value.trim() || 'Scanned / Added',
        publisher: document.getElementById('newPublisher').value.trim(),
        pub_date: document.getElementById('newPubDate').value.trim(),
        isbn: document.getElementById('newIsbn').value.trim(),
        page_count: document.getElementById('newPages').value.trim(),
        cover_url: document.getElementById('newCoverUrl').value.trim(),
        description: document.getElementById('newDescription').value.trim(),
        status: statusChoice,
        pin: adminPin,
      });
      const res = await fetch('/api/add-item', { method: 'POST', body: form });
      if (res.status === 401) {
        alert('Wrong Admin PIN.');
      } else if (res.ok) {
        closeScanner();
        loadItems();
      } else {
        const err = await res.json().catch(() => ({}));
        alert('Failed to add book: ' + (err.detail || res.status));
      }
    }

    async function closeScanner() {
      document.getElementById('scanModal').classList.remove('open');
      if (html5QrCode) {
        try { await html5QrCode.stop(); } catch (e) {}
        html5QrCode = null;
      }
    }

    if ('serviceWorker' in navigator) { navigator.serviceWorker.register('/static/sw.js'); }
    loadFilters();
    loadItems();
  </script>
</body>
</html>"""
