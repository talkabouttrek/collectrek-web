import os
import requests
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
        "author": pick(["author", "authors"]),
        "series": pick(["sub_series", "subseries", "series"]),
        "series_num": pick(["series_num", "series_number", "number", "num", "#"]),
        "pub_date": pick(["pub_date", "publication_date", "date", "year"]),
        "status": pick(["status", "owned", "collection_status", "state", "have"]),
        "notes": pick(["notes", "note", "comment"]),
        "isbn": pick(["isbn", "isbn13", "isbn10", "upc"]),
    }


COLS = detect_columns()


@app.get("/api/debug")
def debug_schema():
    sample = turso_query("SELECT rowid AS _rowid, * FROM catalog_items LIMIT 5;")
    return {"detected_columns": COLS, "sample_rows": sample}


@app.get("/api/filters")
def get_filters():
    """Returns distinct Series and Authors for dropdown menus."""
    series_list = []
    author_list = []
    if COLS["series"]:
        rows = turso_query(f'SELECT DISTINCT TRIM("{COLS["series"]}") AS val FROM catalog_items WHERE "{COLS["series"]}" IS NOT NULL AND TRIM("{COLS["series"]}") != \'\' ORDER BY val ASC;')
        series_list = [r["val"] for r in rows]
    if COLS["author"]:
        rows = turso_query(f'SELECT DISTINCT TRIM("{COLS["author"]}") AS val FROM catalog_items WHERE "{COLS["author"]}" IS NOT NULL AND TRIM("{COLS["author"]}") != \'\' ORDER BY val ASC;')
        author_list = [r["val"] for r in rows]
    return {"series": series_list, "authors": author_list}


@app.get("/api/items")
def get_items(q: str = "", view: str = "all", series: str = "", author: str = ""):
    select_expr = "rowid AS _rowid, *" if COLS["id"] == "rowid" else "*"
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

    if q.strip():
        like_term = f"%{q.strip()}%"
        search_fields = [c for c in [COLS["title"], COLS["author"], COLS["series"], COLS["isbn"], COLS["notes"]] if c]
        or_parts = [f'"{f}" LIKE ?' for f in search_fields]
        where_clauses.append(f"({' OR '.join(or_parts)})")
        params.extend([like_term] * len(search_fields))

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    order_col = COLS["pub_date"] or COLS["title"]
    sql = f'SELECT {select_expr} FROM catalog_items {where_sql} ORDER BY "{order_col}" ASC;'

    rows = turso_query(sql, params)
    return {"cols": COLS, "items": rows}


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

        # Keep user_copies synchronized with catalog_items for desktop sync
        existing_copy = turso_query(
            "SELECT id FROM user_copies WHERE catalog_item_id = ? LIMIT 1;",
            [item_id],
        )
        if existing_copy:
            turso_query(
                "UPDATE user_copies SET status = ?, condition_notes = ? WHERE catalog_item_id = ?;",