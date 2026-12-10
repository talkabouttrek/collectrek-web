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
        rows.append({col_name: cell.get("value") for col_name, cell in zip(cols, r)})
    return rows


def detect_columns():
    info = turso_query("PRAGMA table_info(catalog_items);")
    col_names = [row["name"] for row in info]
    lower_map = {c.lower(): c for c in col_names}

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
        "isbn": pick(["isbn", "isbn13", "isbn10"]),
    }


COLS = detect_columns()


@app.get("/api/debug")
def debug_schema():
    """Visit /api/debug in your browser if filters ever act strange."""
    sample = turso_query("SELECT rowid AS _rowid, * FROM catalog_items LIMIT 3;")
    return {"detected_columns": COLS, "sample_rows": sample}


@app.get("/api/items")
def get_items(q: str = "", view: str = "all"):
    select_expr = "rowid AS _rowid, *" if COLS["id"] == "rowid" else "*"
    where_clauses = []
    params = []

    if COLS["status"]:
        st_col = f'LOWER(TRIM(COALESCE("{COLS["status"]}", "")))'
        if view == "owned":
            where_clauses.append(f"{st_col} IN ('owned', 'yes', '1', 'true', 'have')")
        elif view == "wishlist":
            where_clauses.append(f"{st_col} NOT IN ('owned', 'yes', '1', 'true', 'have')")

    if q.strip():
        like_term = f"%{q.strip()}%"
        search_fields = [c for c in [COLS["title"], COLS["author"], COLS["series"], COLS["isbn"], COLS["notes"]] if c]
        or_parts = [f'"{f}" LIKE ?' for f in search_fields]
        where_clauses.append(f"({' OR '.join(or_parts)})")
        params.extend([like_term] * len(search_fields))

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    order_col = COLS["pub_date"] or COLS["title"]
    sql = f'SELECT {select_expr} FROM catalog_items {where_sql} ORDER BY "{order_col}" ASC LIMIT 200;'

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

    params.append(item_id)
    sql = f'UPDATE catalog_items SET {", ".join(updates)} WHERE {where_col} = ?;'
    turso_query(sql, params)
    return {"ok": True}


@app.get("/api/isbn/{isbn}")
def lookup_isbn(isbn: str):
    clean_isbn = isbn.replace("-", "").strip()
    local_match = None
    if COLS["isbn"]:
        rows = turso_query(
            f'SELECT rowid AS _rowid, * FROM catalog_items WHERE REPLACE("{COLS["isbn"]}", "-", "") = ? LIMIT 1;',
            [clean_isbn],
        )
        if rows:
            local_match = rows[0]

    ol_data = None
    try:
        ol_resp = requests.get(f"https://openlibrary.org/isbn/{clean_isbn}.json", timeout=8)
        if ol_resp.status_code == 200:
            ol_data = ol_resp.json()
    except Exception:
        pass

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
  <script src="https://unpkg.com/html5-qrcode@2.3.8/html5-qrcode.min.js"></script>
  <style>
    :root { --bg: #0b0f19; --card: #151c2e; --accent: #f59e0b; --blue: #38bdf8; --green: #22c55e; --text: #f1f5f9; --muted: #94a3b8; }
    * { box-sizing: border-box; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
    body { margin: 0; background: var(--bg); color: var(--text); padding-bottom: 80px; }
    header { background: #111827; padding: 14px 16px; border-bottom: 2px solid var(--accent); display: flex; justify-content: space-between; align-items: center; position: sticky; top: 0; z-index: 10; }
    header h1 { margin: 0; font-size: 1.25rem; letter-spacing: 1px; color: var(--accent); }
    .pin-btn { background: #1e293b; color: var(--blue); border: 1px solid #334155; padding: 6px 10px; border-radius: 8px; font-size: 0.8rem; cursor: pointer; }
    .pin-btn.unlocked { border-color: var(--green); color: var(--green); }
    .container { padding: 14px; max-width: 600px; margin: auto; }
    .nav-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-bottom: 14px; }
    .nav-btn { background: var(--card); border: 1px solid #26314d; color: var(--text); padding: 14px 10px; border-radius: 12px; font-weight: 600; font-size: 0.95rem; text-align: center; cursor: pointer; }
    .nav-btn.active { border-color: var(--accent); background: #1e263d; color: var(--accent); }
    .search-row { display: flex; gap: 8px; margin-bottom: 14px; }
    .search-box { flex: 1; padding: 12px 14px; border-radius: 10px; border: 1px solid #334155; background: #1e293b; color: var(--text); font-size: 1rem; }
    .scan-btn { background: var(--accent); color: #0b0f19; border: none; border-radius: 10px; padding: 0 14px; font-weight: 700; font-size: 0.9rem; cursor: pointer; white-space: nowrap; }
    .book-card { background: var(--card); border-radius: 12px; padding: 14px; margin-bottom: 10px; border-left: 4px solid var(--blue); cursor: pointer; }
    .book-card.owned { border-left-color: var(--green); }
    .book-title { font-weight: 700; font-size: 1.05rem; margin-bottom: 4px; }
    .book-meta { font-size: 0.85rem; color: var(--muted); margin-bottom: 8px; }
    .badge-row { display: flex; justify-content: space-between; align-items: center; }
    .badge { padding: 4px 10px; border-radius: 999px; font-size: 0.78rem; font-weight: 700; text-transform: uppercase; background: #1e293b; color: var(--blue); }
    .badge.owned { background: rgba(34, 197, 94, 0.15); color: var(--green); }
    .modal-backdrop { display: none; position: fixed; inset: 0; background: rgba(0,0,0,0.75); z-index: 50; align-items: flex-end; justify-content: center; }
    .modal-backdrop.open { display: flex; }
    .modal-sheet { background: #111827; width: 100%; max-width: 600px; border-top: 2px solid var(--accent); border-radius: 18px 18px 0 0; padding: 20px; max-height: 88vh; overflow-y: auto; }
    .modal-header { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; margin-bottom: 12px; }
    .close-btn { background: #1e293b; color: var(--text); border: none; border-radius: 8px; padding: 6px 12px; font-size: 1rem; cursor: pointer; }
    .detail-grid { display: grid; grid-template-columns: 110px 1fr; gap: 8px; font-size: 0.9rem; margin-bottom: 14px; background: var(--card); padding: 12px; border-radius: 10px; }
    .detail-label { color: var(--muted); font-weight: 600; }
    textarea { width: 100%; background: #1e293b; color: var(--text); border: 1px solid #334155; border-radius: 10px; padding: 10px; font-size: 0.95rem; min-height: 75px; margin-bottom: 12px; }
    .action-row { display: flex; gap: 10px; }
    .primary-btn { flex: 1; background: var(--accent); color: #0b0f19; border: none; padding: 12px; border-radius: 10px; font-weight: 700; font-size: 0.95rem; cursor: pointer; }
    .secondary-btn { flex: 1; background: var(--green); color: #0b0f19; border: none; padding: 12px; border-radius: 10px; font-weight: 700; font-size: 0.95rem; cursor: pointer; }
    #reader { width: 100%; border-radius: 12px; overflow: hidden; margin-bottom: 12px; }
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

    <div class="search-row">
      <input type="search" id="searchInput" class="search-box" placeholder="Search title, author, series, ISBN..." oninput="loadItems()" />
      <button class="scan-btn" onclick="openScanner()">Scan ISBN</button>
    </div>

    <div id="countLabel" style="font-size:0.8rem; color:#94a3b8; margin-bottom:8px;"></div>
    <div id="results">Loading catalog...</div>
  </div>

  <!-- Book Detail Modal -->
  <div class="modal-backdrop" id="detailModal" onclick="if(event.target===this) closeDetail()">
    <div class="modal-sheet">
      <div class="modal-header">
        <div>
          <div id="dTitle" style="font-size:1.2rem; font-weight:700; color:var(--accent);"></div>
          <div id="dSub" style="font-size:0.9rem; color:var(--muted); margin-top:2px;"></div>
        </div>
        <button class="close-btn" onclick="closeDetail()">✕</button>
      </div>
      <div class="detail-grid" id="dGrid"></div>
      <label style="display:block; font-size:0.85rem; color:var(--muted); margin-bottom:4px;">Notes</label>
      <textarea id="dNotes" placeholder="Condition, printing notes, signed copy, etc."></textarea>
      <div class="action-row">
        <button class="secondary-btn" id="dToggleStatusBtn" onclick="saveBookChanges(true)">Toggle Status</button>
        <button class="primary-btn" onclick="saveBookChanges(false)">Save Notes</button>
      </div>
    </div>
  </div>

  <!-- Barcode Scanner Modal -->
  <div class="modal-backdrop" id="scanModal" onclick="if(event.target===this) closeScanner()">
    <div class="modal-sheet">
      <div class="modal-header">
        <div style="font-size:1.1rem; font-weight:700; color:var(--accent);">Scan Book Barcode (ISBN)</div>
        <button class="close-btn" onclick="closeScanner()">✕</button>
      </div>
      <div id="reader"></div>
      <div id="scanResult" style="font-size:0.95rem; color:var(--text);">Point your camera at the ISBN barcode on the back cover.</div>
    </div>
  </div>

  <script>
    let currentView = 'owned';
    let adminPin = localStorage.getItem('collectrek_pin') || '';
    let loadedItems = [];
    let colMap = {};
    let activeBook = null;
    let html5QrCode = null;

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
      ['owned', 'all', 'wishlist'].forEach(v => document.getElementById('btn-' + v).classList.remove('active'));
      document.getElementById('btn-' + view).classList.add('active');
      loadItems();
    }

    function isItemOwned(statusVal) {
      const s = (statusVal || '').toString().trim().toLowerCase();
      return ['owned', 'yes', '1', 'true', 'have'].includes(s);
    }

    async function loadItems() {
      const q = document.getElementById('searchInput').value;
      const res = await fetch(`/api/items?view=${currentView}&q=${encodeURIComponent(q)}`);
      const data = await res.json();
      colMap = data.cols;
      loadedItems = data.items;

      document.getElementById('countLabel').innerText = `Showing ${loadedItems.length} books (${currentView.toUpperCase()})`;
      const container = document.getElementById('results');
      if (!loadedItems.length) {
        container.innerHTML = '<p style="color:#94a3b8;text-align:center;">No matching books found.</p>';
        return;
      }

      container.innerHTML = loadedItems.map((item, idx) => {
        const title = item[colMap.title] || 'Untitled';
        const author = colMap.author && item[colMap.author] ? item[colMap.author] : '';
        const series = colMap.series && item[colMap.series] ? item[colMap.series] : '';
        const num = colMap.series_num && item[colMap.series_num] ? '#' + item[colMap.series_num] : '';
        const rawStatus = colMap.status && item[colMap.status] ? item[colMap.status] : 'Wishlist';
        const owned = isItemOwned(rawStatus);
        return `
          <div class="book-card ${owned ? 'owned' : ''}" onclick="openDetail(${idx})">
            <div class="book-title">${title}</div>
            <div class="book-meta">${[series, num, author].filter(Boolean).join(' • ')}</div>
            <div class="badge-row">
              <span class="badge ${owned ? 'owned' : ''}">${owned ? 'Owned' : 'Wishlist'}</span>
              <span style="font-size:0.8rem; color:#94a3b8;">Tap for details ›</span>
            </div>
          </div>`;
      }).join('');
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

      const fields = [
        ['Status', owned ? 'Owned' : 'Wishlist'],
        ['Sub-Series', colMap.series ? activeBook[colMap.series] : ''],
        ['Series #', colMap.series_num ? activeBook[colMap.series_num] : ''],
        ['Pub. Date', colMap.pub_date ? activeBook[colMap.pub_date] : ''],
        ['ISBN', colMap.isbn ? activeBook[colMap.isbn] : ''],
      ];
      document.getElementById('dGrid').innerHTML = fields
        .filter(([_, val]) => val !== null && val !== undefined && String(val).trim() !== '')
        .map(([label, val]) => `<div class="detail-label">${label}</div><div>${val}</div>`)
        .join('');

      document.getElementById('detailModal').classList.add('open');
    }

    function closeDetail() {
      document.getElementById('detailModal').classList.remove('open');
      activeBook = null;
    }

    async function saveBookChanges(flipStatus) {
      if (!adminPin) {
        setPin();
        if (!adminPin) return;
      }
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
        alert('Could not save changes.');
      }
    }

    function openScanner() {
      document.getElementById('scanModal').classList.add('open');
      document.getElementById('scanResult').innerText = 'Starting camera...';
      html5QrCode = new Html5Qrcode("reader");
      html5QrCode.start(
        { facingMode: "environment" },
        { fps: 10, qrbox: { width: 250, height: 140 } },
        async (decodedText) => {
          await closeScanner();
          document.getElementById('searchInput').value = decodedText;
          const res = await fetch(`/api/isbn/${encodeURIComponent(decodedText)}`);
          const data = await res.json();
          if (data.in_catalog) {
            setView('all');
          } else if (data.open_library && data.open_library.title) {
            alert(`Not in your database yet!\\nOpen Library found: "${data.open_library.title}" (ISBN ${data.isbn})`);
            loadItems();
          } else {
            alert(`Scanned ISBN ${data.isbn} — not found in your catalog.`);
            loadItems();
          }
        },
        () => {}
      ).catch(err => {
        document.getElementById('scanResult').innerText = 'Camera access blocked or unavailable: ' + err;
      });
    }

    async function closeScanner() {
      document.getElementById('scanModal').classList.remove('open');
      if (html5QrCode) {
        try { await html5QrCode.stop(); } catch (e) {}
        html5QrCode = null;
      }
    }

    if ('serviceWorker' in navigator) { navigator.serviceWorker.register('/static/sw.js'); }
    loadItems();
  </script>
</body>
</html>"""