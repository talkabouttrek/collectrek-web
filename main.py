import os
import requests
from fastapi import FastAPI, Form, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from dotenv import load_dotenv

load_dotenv()

TURSO_URL = os.getenv("TURSO_URL", "").replace("libsql://", "https://").rstrip("/")
TURSO_TOKEN = os.getenv("TURSO_TOKEN", "")
ADMIN_PIN = os.getenv("ADMIN_PIN", "1701")

app = FastAPI(title="CollecTrek Printed Media")
os.makedirs("static", exist_ok=True)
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


def ensure_sync_columns():
    info = turso_query("PRAGMA table_info(catalog_items);")
    existing = {row["name"].lower().strip() for row in info}
    if "status" not in existing:
        turso_query("ALTER TABLE catalog_items ADD COLUMN status TEXT DEFAULT '';")
    if "isbn" not in existing:
        turso_query("ALTER TABLE catalog_items ADD COLUMN isbn TEXT DEFAULT '';")


ensure_sync_columns()

PRINTED_FILTER = (
    "(LOWER(COALESCE(media_type, '')) LIKE '%book%' "
    "OR LOWER(COALESCE(media_type, '')) LIKE '%comic%' "
    "OR LOWER(COALESCE(media_type, '')) LIKE '%print%' "
    "OR LOWER(COALESCE(media_type, '')) LIKE '%novel%' "
    "OR LOWER(COALESCE(media_type, '')) LIKE '%reference%' "
    "OR LOWER(COALESCE(media_type, '')) LIKE '%magazine%' "
    "OR TRIM(COALESCE(media_type, '')) = '')"
)


def normalize_book(row: dict) -> dict:
    raw_status = str(row.get("status") or "").strip().lower()
    if raw_status in ("owned", "yes", "1", "true", "have"):
        norm_status = "owned"
    elif raw_status in ("wishlist", "wish", "want", "wanted"):
        norm_status = "wishlist"
    else:
        norm_status = "catalog"

    era = (row.get("series_era") or "").strip()
    pset = (row.get("parent_set") or "").strip()
    series_display = pset if pset else era
    if era and pset and era.lower() not in pset.lower():
        series_display = f"{era} — {pset}"

    return {
        "id": row.get("id"),
        "title": row.get("title") or "Untitled",
        "subtitle": row.get("subtitle_or_vol") or "",
        "author": row.get("creator") or "",
        "series": series_display,
        "series_num": row.get("series_num") or "",
        "year": row.get("release_year") or row.get("pub_date") or "",
        "media_type": row.get("media_type") or "",
        "isbn": row.get("isbn") or "",
        "status": norm_status,
    }


@app.get("/api/filters")
def get_filters():
    series_rows = turso_query(
        f"SELECT DISTINCT TRIM(COALESCE(NULLIF(parent_set, ''), series_era)) AS val "
        f"FROM catalog_items WHERE {PRINTED_FILTER} "
        f"AND TRIM(COALESCE(NULLIF(parent_set, ''), series_era, '')) != '' ORDER BY val ASC;"
    )
    author_rows = turso_query(
        f"SELECT DISTINCT TRIM(creator) AS val "
        f"FROM catalog_items WHERE {PRINTED_FILTER} "
        f"AND creator IS NOT NULL AND TRIM(creator) != '' ORDER BY val ASC;"
    )
    return {
        "series": [r["val"] for r in series_rows],
        "authors": [r["val"] for r in author_rows],
    }


@app.get("/api/items")
def get_items(q: str = "", view: str = "catalog", series: str = "", author: str = ""):
    where_clauses = [PRINTED_FILTER]
    params = []

    st_expr = "LOWER(TRIM(COALESCE(status, '')))"
    if view == "owned":
        where_clauses.append(f"{st_expr} IN ('owned', 'yes', '1', 'true', 'have')")
    elif view == "wishlist":
        where_clauses.append(f"{st_expr} IN ('wishlist', 'wish', 'want', 'wanted')")

    if series:
        where_clauses.append("TRIM(COALESCE(NULLIF(parent_set, ''), series_era)) = ?")
        params.append(series)

    if author:
        where_clauses.append("TRIM(creator) = ?")
        params.append(author)

    if q.strip():
        like_term = f"%{q.strip()}%"
        clean_isbn_q = f"%{q.strip().replace('-', '')}%"
        where_clauses.append(
            "(title LIKE ? OR subtitle_or_vol LIKE ? OR creator LIKE ? "
            "OR parent_set LIKE ? OR series_era LIKE ? OR REPLACE(COALESCE(isbn, ''), '-', '') LIKE ?)"
        )
        params.extend([like_term, like_term, like_term, like_term, like_term, clean_isbn_q])

    where_sql = f"WHERE {' AND '.join(where_clauses)}"
    sql = (
        f"SELECT * FROM catalog_items {where_sql} "
        f"ORDER BY COALESCE(NULLIF(parent_set, ''), series_era, 'ZZZ') ASC, "
        f"CAST(NULLIF(series_num, '') AS INTEGER) ASC, release_year ASC, title ASC;"
    )

    rows = turso_query(sql, params)
    items = [normalize_book(r) for r in rows]
    return {"count": len(items), "items": items}


@app.post("/api/set-status")
def set_status(item_id: int = Form(...), status: str = Form(...), pin: str = Form("")):
    if ADMIN_PIN and pin != ADMIN_PIN:
        raise HTTPException(status_code=403, detail="Invalid Admin PIN")

    clean_status = status.strip().lower()
    db_val = "Owned" if clean_status == "owned" else ("Wishlist" if clean_status == "wishlist" else "")
    turso_query("UPDATE catalog_items SET status = ? WHERE id = ?;", [db_val, item_id])
    return {"ok": True, "id": item_id, "status": clean_status}


@app.post("/api/scan-barcode")
def scan_barcode(code: str = Form(...), target_status: str = Form("owned"), pin: str = Form("")):
    if ADMIN_PIN and pin != ADMIN_PIN:
        raise HTTPException(status_code=403, detail="Invalid Admin PIN")

    clean_code = code.strip().replace("-", "")
    if not clean_code:
        raise HTTPException(status_code=400, detail="Empty barcode")

    matches = turso_query(
        "SELECT * FROM catalog_items WHERE REPLACE(COALESCE(isbn, ''), '-', '') = ? LIMIT 1;",
        [clean_code],
    )

    db_val = "Owned" if target_status == "owned" else "Wishlist"

    if matches:
        book = normalize_book(matches[0])
        turso_query("UPDATE catalog_items SET status = ? WHERE id = ?;", [db_val, book["id"]])
        book["status"] = target_status
        return {"ok": True, "action": "updated", "book": book}

    turso_query(
        "INSERT INTO catalog_items (media_type, title, isbn, status) VALUES ('Book - Fiction', ?, ?, ?);",
        [f"Scanned Star Trek Book ({clean_code})", clean_code, db_val],
    )
    created = turso_query(
        "SELECT * FROM catalog_items WHERE REPLACE(COALESCE(isbn, ''), '-', '') = ? ORDER BY id DESC LIMIT 1;",
        [clean_code],
    )
    return {"ok": True, "action": "created", "book": normalize_book(created[0])}


@app.get("/")
def index():
    return FileResponse("static/index.html")