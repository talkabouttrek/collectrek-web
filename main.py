import os
import requests
from fastapi import FastAPI, Request, Form, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from dotenv import load_dotenv

load_dotenv()

TURSO_URL = os.getenv("TURSO_URL", "").replace("libsql://", "https://").rstrip("/")
TURSO_TOKEN = os.getenv("TURSO_TOKEN", "")
ADMIN_PIN = os.getenv("ADMIN_PIN", "1701")

app = FastAPI(title="CollecTrek Mobile")
app.mount("/static", StaticFiles(directory="static"), name="static")


def turso_query(sql: str, args: list = None):
    """Executes a single SQL query against Turso's HTTP v2 pipeline."""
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
        timeout=15,
    )
    resp.raise_for_status()
    result = resp.json()["results"][0]
    if result["type"] == "error":
        raise RuntimeError(result["error"]["message"])

    res_data = result["response"]["result"]
    cols = [c["name"] for c in res_data["cols"]]
    rows = []
    for r in res_data["rows"]:
        row_dict = {}
        for col_name, cell in zip(cols, r):
            row_dict[col_name] = cell.get("value")
        rows.append(row_dict)
    return rows


def detect_columns():
    """Maps actual column names in catalog_items so queries match your schema."""
    info = turso_query("PRAGMA table_info(catalog_items);")
    col_names = [row["name"] for row in info]
    lower_map = {c.lower(): c for c in col_names}

    def pick(candidates, fallback=None):
        for cand in candidates:
            if cand in lower_map:
                return lower_map[cand]
        return fallback

    return {
        "all": col_names,
        "id": pick(["id", "rowid"], "rowid"),
        "title": pick(["title", "book_title", "name"], col_names[0]),
        "author": pick(["author", "authors"]),
        "series": pick(["sub_series", "subseries", "series"]),
        "series_num": pick(["series_num", "series_number", "number", "num"]),
        "pub_date": pick(["pub_date", "publication_date", "date", "year"]),
        "status": pick(["status", "owned_status"]),
        "notes": pick(["notes", "note"]),
        "isbn": pick(["isbn", "isbn13", "isbn10"]),
    }


COLS = detect_columns()


@app.get("/api/items")
def get_items(q: str = "", view: str = "all"):
    """Returns filtered catalog items for mobile cards."""
    id_col = COLS["id"]
    select_expr = f"rowid AS _rowid, *" if id_col == "rowid" else "*"

    where_clauses = []
    params = []

    if view == "owned" and COLS["status"]:
        where_clauses.append(f'LOWER("{COLS["status"]}") = ?')
        params.append("owned")
    elif view == "wishlist" and COLS["status"]:
        where_clauses.append(f'LOWER("{COLS["status"]}") LIKE ?')
        params.append("%wish%")

    if q.strip():
        like_term = f"%{q.strip()}%"
        search_fields = [c for c in [COLS["title"], COLS["author"], COLS["series"], COLS["isbn"], COLS["notes"]] if c]
        or_parts = [f'"{f}" LIKE ?' for f in search_fields]
        where_clauses.append(f"({' OR '.join(or_parts)})")
        params.extend([like_term] * len(search_fields))

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    order_col = COLS["pub_date"] or COLS["title"]
    sql = f'SELECT {select_expr} FROM catalog_items {where_sql} ORDER BY "{order_col}" ASC LIMIT 150;'

    rows = turso_query(sql, params)
    return {"cols": COLS, "items": rows}


@app.post("/api/toggle-status")
def toggle_status(item_id: str = Form(...), new_status: str = Form(...), pin: str = Form(...)):
    """Updates Owned/Wishlist status when unlocked with your Admin PIN."""
    if pin != ADMIN_PIN:
        raise HTTPException(status_code=401, detail="Invalid Admin PIN")
    if not COLS["status"]:
        raise HTTPException(status_code=400, detail="No status column found")

    id_col = "_rowid" if COLS["id"] == "rowid" else f'"{COLS["id"]}"'
    where_col = "rowid" if COLS["id"] == "rowid" else f'"{COLS["id"]}"'
    sql = f'UPDATE catalog_items SET "{COLS["status"]}" = ? WHERE {where_col} = ?;'
    turso_query(sql, [new_status, item_id])
    return {"ok": True, "status": new_status}


@app.get("/api/isbn/{isbn}")
def lookup_isbn(isbn: str):
    """Checks local Turso DB first, then falls back to Open Library API."""
    clean_isbn = isbn.replace("-", "").strip()
    local_match = None
    if COLS["isbn"]:
        rows = turso_query(f'SELECT * FROM catalog_items WHERE REPLACE("{COLS["isbn"]}", "-", "") = ? LIMIT 1;', [clean_isbn])
        if rows:
            local_match = rows[0]

    ol_resp = requests.get(f"https://openlibrary.org/isbn/{clean_isbn}.json", timeout=8)
    ol_data = ol_resp.json() if ol_resp.status_code == 200 else None
    return {"isbn": clean_isbn, "in_catalog": local_match, "open_library": ol_data}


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
  <style>
    :root { --bg: #0b0f19; --card: #151c2e; --accent: #f59e0b; --blue: #38bdf8; --green: #22c55e; --text: #f1f5f9; --muted: #94a3b8; }
    * { box-sizing: border-box; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
    body { margin: 0; background: var(--bg); color: var(--text); padding-bottom: 80px; }
    header { background: #111827; padding: 14px 16px; border-bottom: 2px solid var(--accent); display: flex; justify-content: space-between; align-items: center; position: sticky; top: 0; z-index: 10; }
    header h1 { margin: 0; font-size: 1.25rem; letter-spacing: 1px; color: var(--accent); }
    .pin-btn { background: #1e293b; color: var(--blue); border: 1px solid #334155; padding: 6px 10px; border-radius: 8px; font-size: 0.8rem; }
    .container { padding: 14px; max-width: 600px; margin: auto; }
    .nav-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-bottom: 14px; }
    .nav-btn { background: var(--card); border: 1px solid #26314d; color: var(--text); padding: 14px 10px; border-radius: 12px; font-weight: 600; font-size: 0.95rem; text-align: center; cursor: pointer; }
    .nav-btn.active { border-color: var(--accent); background: #1e263d; color: var(--accent); }
    .search-box { width: 100%; padding: 12px 14px; border-radius: 10px; border: 1px solid #334155; background: #1e293b; color: var(--text); font-size: 1rem; margin-bottom: 14px; }
    .book-card { background: var(--card); border-radius: 12px; padding: 14px; margin-bottom: 10px; border-left: 4px solid var(--blue); }
    .book-card.owned { border-left-color: var(--green); }
    .book-title { font-weight: 700; font-size: 1.05rem; margin-bottom: 4px; }
    .book-meta { font-size: 0.85rem; color: var(--muted); margin-bottom: 8px; }
    .badge-row { display: flex; justify-content: space-between; align-items: center; }
    .badge { padding: 4px 10px; border-radius: 999px; font-size: 0.78rem; font-weight: 700; text-transform: uppercase; background: #1e293b; color: var(--blue); }
    .badge.owned { background: rgba(34, 197, 94, 0.15); color: var(--green); }
    .toggle-btn { background: var(--accent); color: #0b0f19; border: none; padding: 6px 12px; border-radius: 8px; font-weight: 700; font-size: 0.8rem; cursor: pointer; }
  </style>
</head>
<body>
  <header>
    <h1>COLLECTREK</h1>
    <button class="pin-btn" id="pinBtn" onclick="setPin()">Unlock Edit</button>
  </header>
  <div class="container">
    <div class="nav-grid">
      <button class="nav-btn active" id="btn-owned" onclick="setView('owned')">My Collection</button>
      <button class="nav-btn" id="btn-all" onclick="setView('all')">Master Catalog</button>
      <button class="nav-btn" id="btn-wishlist" onclick="setView('wishlist')">Wishlist</button>
      <button class="nav-btn" onclick="alert('Talk About Trek video links coming in Phase 2!')">Trek Videos</button>
    </div>
    <input type="search" id="searchInput" class="search-box" placeholder="Search title, author, series, or ISBN..." oninput="loadItems()" />
    <div id="results">Loading catalog...</div>
  </div>
  <script>
    let currentView = 'owned';
    let adminPin = localStorage.getItem('collectrek_pin') || '';
    if (adminPin) document.getElementById('pinBtn').innerText = 'Edit Unlocked';

    function setPin() {
      const p = prompt('Enter Admin PIN to edit status:');
      if (p !== null) {
        adminPin = p.trim();
        localStorage.setItem('collectrek_pin', adminPin);
        document.getElementById('pinBtn').innerText = adminPin ? 'Edit Unlocked' : 'Unlock Edit';
        loadItems();
      }
    }

    function setView(view) {
      currentView = view;
      ['owned', 'all', 'wishlist'].forEach(v => document.getElementById('btn-' + v).classList.remove('active'));
      document.getElementById('btn-' + view).classList.add('active');
      loadItems();
    }

    async function toggleStatus(id, currentStatus) {
      if (!adminPin) { alert('Tap "Unlock Edit" at the top first.'); return; }
      const nextStatus = (currentStatus || '').toLowerCase() === 'owned' ? 'Wishlist' : 'Owned';
      const form = new URLSearchParams({ item_id: id, new_status: nextStatus, pin: adminPin });
      const res = await fetch('/api/toggle-status', { method: 'POST', body: form });
      if (res.status === 401) { alert('Wrong PIN'); localStorage.removeItem('collectrek_pin'); adminPin = ''; }
      else { loadItems(); }
    }

    async function loadItems() {
      const q = document.getElementById('searchInput').value;
      const res = await fetch(`/api/items?view=${currentView}&q=${encodeURIComponent(q)}`);
      const data = await res.json();
      const c = data.cols;
      const container = document.getElementById('results');
      if (!data.items.length) { container.innerHTML = '<p style="color:#94a3b8;text-align:center;">No matching books found.</p>'; return; }

      container.innerHTML = data.items.map(item => {
        const id = item[c.id] || item._rowid;
        const title = item[c.title] || 'Untitled';
        const author = c.author && item[c.author] ? item[c.author] : '';
        const series = c.series && item[c.series] ? item[c.series] : '';
        const num = c.series_num && item[c.series_num] ? '#' + item[c.series_num] : '';
        const status = c.status && item[c.status] ? item[c.status] : 'Wishlist';
        const isOwned = status.toLowerCase() === 'owned';
        return `
          <div class="book-card ${isOwned ? 'owned' : ''}">
            <div class="book-title">${title}</div>
            <div class="book-meta">${[series, num, author].filter(Boolean).join(' • ')}</div>
            <div class="badge-row">
              <span class="badge ${isOwned ? 'owned' : ''}">${status}</span>
              ${adminPin ? `<button class="toggle-btn" onclick="toggleStatus('${id}', '${status}')">Mark ${isOwned ? 'Wishlist' : 'Owned'}</button>` : ''}
            </div>
          </div>`;
      }).join('');
    }
    if ('serviceWorker' in navigator) { navigator.serviceWorker.register('/static/sw.js'); }
    loadItems();
  </script>
</body>
</html>"""