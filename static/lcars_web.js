(function () {
  const SOUND_BASE = "/static/sounds/";
  const PREFS_KEY = "collectrek_lcars_audio_prefs_v1";

  const PRESETS = {
    "TNG / Voyager LCARS": {
      chirp: "communicator_tng_chirp_clean.mp3",
      key: "computer_keyok2.mp3",
      engage: "computer_engage.mp3",
      complete: "computer_voice_transferofdatacomplete.mp3",
      saved: "computer_input_ok_1_clean.mp3",
      back: "computer_communications_end_transmission.mp3",
    },
    "TOS Bridge Computer": {
      chirp: "communicator_tos_chirp_6.mp3",
      key: "toscomputer_tos_keypress1.mp3",
      engage: "toscomputer_tos_com_beep_2.mp3",
      complete: "toscomputer_voice_tos_verified.mp3",
      saved: "toscomputer_tos_com_beep_2.mp3",
      back: "communicator_tos_chirp_6.mp3",
    },
    "DS9 Ops Console": {
      chirp: "computer_ds9intercom.mp3",
      key: "computer_ds9_ops_button_1.mp3",
      engage: "computer_ds9_odo_console_1.mp3",
      complete: "computer_voice_commandcodesverified_ep.mp3",
      saved: "computer_input_ok_1_clean.mp3",
      back: "computer_ds9intercom.mp3",
    },
    "Borg / Klingon Tactical": {
      chirp: "aliensounds_borg_computer_beep.mp3",
      key: "aliensounds_klingon_computer_beep_1.mp3",
      engage: "aliensounds_klingon_computer_beep_1.mp3",
      complete: "aliensounds_klingon_computer_beep_3.mp3",
      saved: "aliensounds_borg_computer_beep.mp3",
      back: "aliensounds_klingon_computer_beep_1.mp3",
    },
  };

  function loadPrefs() {
    try {
      const raw = localStorage.getItem(PREFS_KEY);
      if (raw) return JSON.parse(raw);
    } catch (_) {}
    return { activePreset: "TNG / Voyager LCARS", muted: false };
  }

  function savePrefs(p) {
    try { localStorage.setItem(PREFS_KEY, JSON.stringify(p)); } catch (_) {}
  }

  const prefs = loadPrefs();

  function playEvent(evKey) {
    if (prefs.muted) return;
    const map = PRESETS[prefs.activePreset] || PRESETS["TNG / Voyager LCARS"];
    const file = map[evKey];
    if (!file) return;
    try {
      const a = new Audio(SOUND_BASE + file);
      a.volume = 0.85;
      a.play().catch(() => {});
    } catch (_) {}
  }

  function isOwned(row) {
    const s = String(row.status || "").toLowerCase();
    return s.includes("own") || s.includes("have") || s.includes("read") || s === "1" || s === "true";
  }

  function getVideoUrl(row) {
    return String(row.video_url || row.talk_about_trek_url || row.review_url || "").trim();
  }

  function getYear(row) {
    const fields = ["pub_year", "release_year", "year", "release_date", "pub_date", "published_date", "date"];
    for (const f of fields) {
      const val = String(row[f] || "");
      const m = val.match(/\b(196\d|197\d|198\d|199\d|200\d|201\d|202\d)\b/);
      if (m) return parseInt(m[1], 10);
    }
    return null;
  }

  function getPublisher(row) {
    const fields = ["publisher", "imprint", "pub_house", "company"];
    for (const f of fields) {
      const v = String(row[f] || "").trim();
      if (!v) continue;
      const low = v.toLowerCase();
      if (low.includes("pocket")) return "Pocket Books";
      if (low.includes("bantam")) return "Bantam Books";
      if (low.includes("titan")) return "Titan Books";
      if (low.includes("gallery")) return "Gallery Books";
      if (low.includes("simon") && low.includes("schuster")) return "Simon & Schuster";
      if (low.includes("idw")) return "IDW Publishing";
      if (low.includes("ballantine")) return "Ballantine Books";
      if (low.includes("marvel")) return "Marvel Comics";
      if (low.includes("dc ") || low === "dc") return "DC Comics";
      return v;
    }
    return "Unspecified Publisher";
  }

  let cachedRows = [];
  async function fetchCatalogRows() {
    if (cachedRows.length > 0) return cachedRows;
    const candidates = ["/api/books", "/api/items", "/api/catalog", "/books"];
    for (const url of candidates) {
      try {
        const res = await fetch(url);
        if (!res.ok) continue;
        const data = await res.json();
        const arr = Array.isArray(data) ? data : (data.rows || data.items || data.books || []);
        if (Array.isArray(arr) && arr.length > 0) {
          cachedRows = arr;
          return arr;
        }
      } catch (_) {}
    }
    return [];
  }

  function buildMetrics(rows, scope, sortMode) {
    const items = [];
    if (scope === "Overall Collection Progress") {
      const tot = Math.max(1, rows.length);
      const own = rows.filter(isOwned).length;
      const ownD = Math.max(1, own);
      const rev = rows.filter(r => !!getVideoUrl(r)).length;
      const unfilmed = Math.max(0, own - rev);
      const enr = rows.filter(r => String(r.cover_url || "").trim() && String(r.description || "").trim()).length;
      const hasIsbn = rows.filter(r => String(r.isbn || r.isbn13 || r.isbn10 || "").trim()).length;
      const hasTax = rows.filter(r => String(r.series_era || "").trim() && String(r.sub_category || "").trim()).length;
      const pocketRows = rows.filter(r => getPublisher(r).toLowerCase().includes("pocket"));
      const pocketOwn = pocketRows.filter(isOwned).length;
      const era24 = rows.filter(r => ["TNG","DS9","VOY","THE NEXT GENERATION","DEEP SPACE NINE","VOYAGER"].includes(String(r.series_era || "").trim().toUpperCase()));
      const own24 = era24.filter(isOwned).length;
      const eraTos = rows.filter(r => ["TOS","TMP","TAS","THE ORIGINAL SERIES"].includes(String(r.series_era || "").trim().toUpperCase()));
      const ownTos = eraTos.filter(isOwned).length;
      const modRows = rows.filter(r => (getYear(r) || 0) >= 2010);
      const modOwn = modRows.filter(isOwned).length;

      return [
        { tag: "FLEET-ALL", label: "Total Cataloged Volumes Owned", own, tot, rows: rows.filter(isOwned) },
        { tag: "TALK-OWN", label: "Read & Talked About (Videos vs Owned)", own: rev, tot: ownD, rows: rows.filter(r => !!getVideoUrl(r)) },
        { tag: "TALK-ALL", label: "Archive Broadcast Coverage (vs Total)", own: rev, tot, rows: rows.filter(r => !!getVideoUrl(r)) },
        { tag: "WARP-TUE", label: "Owned Shelf Ready for Warp Tuesday", own: unfilmed, tot: ownD, rows: rows.filter(r => isOwned(r) && !getVideoUrl(r)) },
        { tag: "24C-ERA", label: "24th-Century Era (TNG / DS9 / VOY)", own: own24, tot: Math.max(1, era24.length), rows: era24 },
        { tag: "TOS-ERA", label: "Original Era (TOS / TAS / TMP)", own: ownTos, tot: Math.max(1, eraTos.length), rows: eraTos },
        { tag: "MOD-ERA", label: "Modern Era (2010 - Present)", own: modOwn, tot: Math.max(1, modRows.length), rows: modRows },
        { tag: "POCKET-BK", label: "Pocket Books Imprint Run", own: pocketOwn, tot: Math.max(1, pocketRows.length), rows: pocketRows },
        { tag: "META-CVR", label: "Cover & Synopsis Enriched", own: enr, tot, rows: rows.filter(r => !String(r.cover_url || "").trim() || !String(r.description || "").trim()) },
        { tag: "META-ISBN", label: "ISBN Identifiers Verified", own: hasIsbn, tot, rows: rows.filter(r => !String(r.isbn || r.isbn13 || r.isbn10 || "").trim()) },
        { tag: "META-TAX", label: "Series & Sub-Series Classified", own: hasTax, tot, rows: rows.filter(r => !String(r.series_era || "").trim() || !String(r.sub_category || "").trim()) },
      ];
    }

    const groups = new Map();
    for (const r of rows) {
      let key = "", tag = "";
      if (scope === "Progress by Series") {
        key = String(r.series_era || "Uncategorized").trim(); tag = key;
      } else if (scope === "Progress by Sub-Series" || scope === "Almost Complete (1-3 Left to 100%)") {
        const sub = String(r.sub_category || "").trim();
        if (!sub) continue;
        const ser = String(r.series_era || "GEN").trim();
        key = `${ser} - ${sub}`; tag = ser;
      } else if (scope === "Progress by Publisher") {
        key = getPublisher(r); tag = key.slice(0, 10).toUpperCase();
      } else if (scope === "Progress by Decade") {
        const yr = getYear(r);
        if (!yr) { key = "Undated / Unknown"; tag = "UNDATED"; }
        else { const d = Math.floor(yr / 10) * 10; key = `${d}s (${d}-${d+9})`; tag = `${d}S`; }
      } else if (scope === "Talk About Trek Backlog (Owned, Unfilmed)") {
        if (!isOwned(r)) continue;
        key = String(r.series_era || "UNC").trim(); tag = key;
      } else {
        key = String(r.creator || "").trim(); if (!key) continue; tag = "AUTHOR";
      }

      if (!groups.has(key)) groups.set(key, { tag, label: key, own: 0, tot: 0, rows: [] });
      const g = groups.get(key);
      g.tot += 1;
      if (scope === "Talk About Trek Backlog (Owned, Unfilmed)") {
        if (!getVideoUrl(r)) g.own += 1;
      } else {
        if (isOwned(r)) g.own += 1;
      }
      g.rows.push(r);
    }

    for (const g of groups.values()) {
      if (scope === "100% Completed Milestones" && !(g.own >= g.tot && g.tot > 0)) continue;
      if (scope === "Almost Complete (1-3 Left to 100%)") {
        const missing = g.tot - g.own;
        if (!(missing >= 1 && missing <= 3 && g.tot >= 2)) continue;
      }
      items.push(g);
    }

    if (sortMode === "Highest % Complete") {
      items.sort((a, b) => (b.own / Math.max(1, b.tot)) - (a.own / Math.max(1, a.tot)) || b.own - a.own);
    } else if (sortMode === "Closest to 100% (1-3 Left)") {
      items.sort((a, b) => (a.tot - a.own) - (b.tot - b.own));
    } else if (sortMode === "Most Owned Volumes") {
      items.sort((a, b) => b.own - a.own);
    } else {
      items.sort((a, b) => a.label.localeCompare(b.label));
    }
    return scope.includes("Author") ? items.slice(0, 40) : items;
  }

  function injectUI() {
    if (document.getElementById("lcars-quick-dock")) return;

    const dock = document.createElement("div");
    dock.id = "lcars-quick-dock";
    dock.innerHTML = `
      <button class="lcars-dock-btn" id="lcars-open-telemetry">LCARS TELEMETRY</button>
      <button class="lcars-dock-btn audio" id="lcars-open-audio">AUDIO SETTINGS</button>
    `;
    document.body.appendChild(dock);

    const tel = document.createElement("div");
    tel.id = "lcars-telemetry-overlay";
    tel.className = "lcars-overlay";
    tel.innerHTML = `
      <div class="lcars-topbar">
        <button class="lcars-back-btn" id="lcars-tel-back">◄ CATALOG</button>
        <div class="lcars-banner-title">LCARS 47634.4 // FLEET TELEMETRY</div>
        <button class="lcars-mute-btn" id="lcars-tel-mute">${prefs.muted ? "AUDIO: OFF" : "AUDIO: ON"}</button>
      </div>
      <div class="lcars-controls">
        <select class="lcars-select" id="lcars-scope">
          <option>Overall Collection Progress</option>
          <option>Progress by Series</option>
          <option>Progress by Sub-Series</option>
          <option>Progress by Publisher</option>
          <option>Progress by Decade</option>
          <option>Almost Complete (1-3 Left to 100%)</option>
          <option>Progress by Author (Top 40)</option>
          <option>Talk About Trek Backlog (Owned, Unfilmed)</option>
          <option>100% Completed Milestones</option>
        </select>
        <select class="lcars-select" id="lcars-sort">
          <option>Highest % Complete</option>
          <option>Closest to 100% (1-3 Left)</option>
          <option>Most Owned Volumes</option>
          <option>Alphabetical (A-Z)</option>
        </select>
        <button class="lcars-engage-btn" id="lcars-engage">ENGAGE</button>
      </div>
      <div class="lcars-summary" id="lcars-summary">READY FOR TELEMETRY SCAN</div>
      <div class="lcars-scroll" id="lcars-list"></div>
    `;
    document.body.appendChild(tel);

    const aud = document.createElement("div");
    aud.id = "lcars-audio-overlay";
    aud.className = "lcars-overlay";
    aud.innerHTML = `
      <div class="lcars-topbar">
        <button class="lcars-back-btn" id="lcars-aud-back">◄ CATALOG</button>
        <div class="lcars-banner-title">LCARS AUDIO SUBSYSTEM</div>
        <button class="lcars-mute-btn" id="lcars-aud-mute">${prefs.muted ? "AUDIO: OFF" : "AUDIO: ON"}</button>
      </div>
      <div class="lcars-scroll">
        <div class="lcars-card">
          <div style="color:#52D1DC;font-weight:900;font-size:12px;">ERA SOUND PROFILE</div>
          <select class="lcars-select" id="lcars-preset-select">
            ${Object.keys(PRESETS).map(k => `<option value="${k}" ${k === prefs.activePreset ? "selected" : ""}>${k}</option>`).join("")}
          </select>
          <button class="lcars-engage-btn" id="lcars-test-engage">▶ TEST ENGAGE SOUND</button>
          <button class="lcars-engage-btn" style="background:#CC99CC;" id="lcars-test-complete">★ TEST 100% MILESTONE</button>
        </div>
        <div class="lcars-card" style="border-left-color:#FF9900;">
          <div style="color:#FF9900;font-weight:900;font-size:12px;">ACTIVE EVENT CLIPS</div>
          <div id="lcars-active-clips" style="font-family:monospace;font-size:12px;color:#E2B475;white-space:pre-line;"></div>
        </div>
      </div>
    `;
    document.body.appendChild(aud);

    const drill = document.createElement("div");
    drill.id = "lcars-drill-overlay";
    drill.className = "lcars-overlay";
    drill.innerHTML = `
      <div class="lcars-topbar">
        <button class="lcars-back-btn" id="lcars-drill-back">◄ TELEMETRY</button>
        <div class="lcars-banner-title" id="lcars-drill-title">FILTERED SECTOR</div>
        <button class="lcars-mute-btn" style="background:#CC6666;" id="lcars-drill-close">✕ CLOSE</button>
      </div>
      <div class="lcars-scroll" id="lcars-drill-list"></div>
    `;
    document.body.appendChild(drill);

    function syncMuteBtns() {
      const txt = prefs.muted ? "AUDIO: OFF" : "AUDIO: ON";
      document.getElementById("lcars-tel-mute").textContent = txt;
      document.getElementById("lcars-aud-mute").textContent = txt;
    }

    function renderActiveClips() {
      const map = PRESETS[prefs.activePreset] || PRESETS["TNG / Voyager LCARS"];
      document.getElementById("lcars-active-clips").textContent = Object.entries(map)
        .map(([k, v]) => `${k.toUpperCase().padEnd(10)} -> ${v}`).join("\n");
    }

    async function renderTelemetry() {
      playEvent("engage");
      const list = document.getElementById("lcars-list");
      const summary = document.getElementById("lcars-summary");
      list.innerHTML = `<div style="color:#8FA3BF;padding:12px;">Scanning Turso archive telemetry...</div>`;
      const rows = await fetchCatalogRows();
      const scope = document.getElementById("lcars-scope").value;
      const sortMode = document.getElementById("lcars-sort").value;
      const metrics = buildMetrics(rows, scope, sortMode);

      let totOwn = 0, totAll = 0, doneCount = 0;
      list.innerHTML = "";
      metrics.forEach(m => {
        const pct = Math.min(100, (m.own / Math.max(1, m.tot)) * 100);
        const complete = m.own >= m.tot && m.tot > 0;
        totOwn += m.own; totAll += m.tot;
        if (complete) doneCount += 1;

        const el = document.createElement("div");
        el.className = "lcars-row" + (complete ? " complete" : "");
        el.innerHTML = `
          <span class="lcars-pill">${m.tag}</span>
          <span class="lcars-row-label">${m.label}</span>
          <span class="lcars-row-pct">${pct.toFixed(1)}% (${m.own}/${m.tot})${complete ? " ★" : ""}</span>
          <div class="lcars-meter-wrap"><div class="lcars-meter-fill" style="width:0%"></div></div>
        `;
        el.addEventListener("click", () => {
          playEvent("key");
          openDrillDown(m);
        });
        list.appendChild(el);
        requestAnimationFrame(() => {
          el.querySelector(".lcars-meter-fill").style.width = `${pct.toFixed(1)}%`;
        });
      });

      const agg = ((totOwn / Math.max(1, totAll)) * 100).toFixed(1);
      summary.textContent = `SECTORS: ${metrics.length}  |  RATIO: ${totOwn}/${totAll} (${agg}%)  |  100% LOCKED: ${doneCount}  •  Tap any bar to view books`;
      if (doneCount > 0) setTimeout(() => playEvent("complete"), 550);
    }

    function openDrillDown(metric) {
      document.getElementById("lcars-drill-title").textContent = metric.label;
      const dl = document.getElementById("lcars-drill-list");
      dl.innerHTML = "";
      const sorted = [...(metric.rows || [])].sort((a, b) => Number(isOwned(a)) - Number(isOwned(b)));
      sorted.slice(0, 150).forEach(r => {
        const own = isOwned(r);
        const vid = getVideoUrl(r);
        const item = document.createElement("div");
        item.className = "lcars-book-item";
        item.innerHTML = `
          <div style="min-width:0;flex:1;">
            <div style="font-weight:800;font-size:13px;color:#F5F2EB;">${r.title || "(Untitled)"}</div>
            <div style="font-size:11px;color:#8FA3BF;">${r.creator || ""} • ${r.series_era || ""} ${r.sub_category ? "• " + r.sub_category : ""}</div>
          </div>
          <div style="display:flex;gap:6px;align-items:center;">
            ${vid ? `<a class="lcars-badge video" href="${vid}" target="_blank" style="text-decoration:none;">VIDEO</a>` : ""}
            <span class="lcars-badge ${own ? "owned" : "missing"}">${own ? "OWNED" : "MISSING"}</span>
          </div>
        `;
        dl.appendChild(item);
      });
      drill.classList.add("open");
    }

    document.getElementById("lcars-open-telemetry").onclick = () => {
      playEvent("chirp");
      tel.classList.add("open");
      renderTelemetry();
    };
    document.getElementById("lcars-open-audio").onclick = () => {
      playEvent("chirp");
      renderActiveClips();
      aud.classList.add("open");
    };
    document.getElementById("lcars-tel-back").onclick = () => { playEvent("back"); tel.classList.remove("open"); };
    document.getElementById("lcars-aud-back").onclick = () => { playEvent("back"); aud.classList.remove("open"); };
    document.getElementById("lcars-drill-back").onclick = () => { playEvent("back"); drill.classList.remove("open"); };
    document.getElementById("lcars-drill-close").onclick = () => { playEvent("back"); drill.classList.remove("open"); tel.classList.remove("open"); };

    document.getElementById("lcars-engage").onclick = renderTelemetry;
    document.getElementById("lcars-scope").onchange = () => { playEvent("key"); renderTelemetry(); };
    document.getElementById("lcars-sort").onchange = () => { playEvent("key"); renderTelemetry(); };

    document.getElementById("lcars-tel-mute").onclick = () => { prefs.muted = !prefs.muted; savePrefs(prefs); syncMuteBtns(); };
    document.getElementById("lcars-aud-mute").onclick = () => { prefs.muted = !prefs.muted; savePrefs(prefs); syncMuteBtns(); };
    document.getElementById("lcars-preset-select").onchange = (e) => {
      prefs.activePreset = e.target.value;
      savePrefs(prefs);
      renderActiveClips();
      playEvent("engage");
    };
    document.getElementById("lcars-test-engage").onclick = () => playEvent("engage");
    document.getElementById("lcars-test-complete").onclick = () => playEvent("complete");
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", injectUI);
  } else {
    injectUI();
  }
})();

