/* Cello Practice – front end */
"use strict";

const $ = (sel) => document.querySelector(sel);
const el = (tag, props = {}, ...children) => {
  const n = Object.assign(document.createElement(tag), props);
  for (const c of children) n.append(c);
  return n;
};

const api = {
  async get(url) {
    const r = await fetch(url);
    const data = await r.json();
    if (!r.ok) throw new Error(data.error || r.statusText);
    return data;
  },
  async post(url, body) {
    const r = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await r.json();
    if (!r.ok) throw new Error(data.error || r.statusText);
    return data;
  },
};

let state = { playlists: [], activePlaylist: null, scoreHistory: {} };

function fmtTime(sec) {
  sec = Math.max(0, Math.floor(sec || 0));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  const mm = h ? String(m).padStart(2, "0") : m;
  return (h ? h + ":" : "") + mm + ":" + String(s).padStart(2, "0");
}

function timeAgo(ts) {
  if (!ts) return "";
  const d = (Date.now() / 1000 - ts);
  if (d < 60) return "just now";
  if (d < 3600) return Math.floor(d / 60) + " min ago";
  if (d < 86400) return Math.floor(d / 3600) + " h ago";
  const days = Math.floor(d / 86400);
  if (days === 1) return "yesterday";
  if (days < 30) return days + " days ago";
  return new Date(ts * 1000).toLocaleDateString();
}

/* ------------------------------------------------------------- tabs --- */
function showTab(name) {
  document.querySelectorAll(".tab").forEach((t) =>
    t.setAttribute("aria-selected", String(t.dataset.tab === name)));
  $("#tab-scores").hidden = name !== "scores";
  $("#tab-youtube").hidden = name !== "youtube";
  localStorage.setItem("cello-tab", name);
  if (name === "youtube") yt.ensurePlayer();
  else yt.saveNow();
}
document.querySelectorAll(".tab").forEach((t) =>
  t.addEventListener("click", () => showTab(t.dataset.tab)));

/* =========================================================== SCORES === */
const scores = {
  all: [],
  selected: null,

  async load() {
    const { scores: list } = await api.get("/api/scores");
    this.all = list;
    this.render();
  },

  render() {
    $("#scores-dir").textContent = state.scoresDir || "not set";
    const q = $("#score-search").value.trim().toLowerCase();
    const sort = $("#score-sort").value;
    let items = this.all.filter((s) => !q || s.path.toLowerCase().includes(q));

    const list = $("#score-list");
    const recent = $("#recent-scores");
    list.replaceChildren();
    recent.replaceChildren();

    if (!state.scoresDirValid) {
      list.append(el("p", { className: "muted", textContent:
        "Choose the folder where your MuseScore files are (click Change above)." }));
      return;
    }
    if (!this.all.length) {
      list.append(el("p", { className: "muted", textContent:
        "No score files (.mscz, .mscx, .musicxml, .mxl, .pdf) found in this folder." }));
      return;
    }

    // Recently practised shortcut list (only when not searching)
    const recentItems = this.all.filter((s) => s.history?.lastOpened)
      .sort((a, b) => b.history.lastOpened - a.history.lastOpened).slice(0, 5);
    if (!q && sort === "name" && recentItems.length) {
      recent.append(el("p", { className: "section-title", textContent: "Continue practising" }));
      recentItems.forEach((s) => recent.append(this.item(s, true)));
    }

    if (sort === "recent") {
      items.sort((a, b) => (b.history?.lastOpened || 0) - (a.history?.lastOpened || 0)
        || a.name.localeCompare(b.name));
    } else if (sort === "modified") {
      items.sort((a, b) => b.modified - a.modified);
    }

    if (sort === "name") {
      // group by folder
      let folder = null;
      for (const s of items) {
        if (s.folder !== folder) {
          folder = s.folder;
          list.append(el("p", { className: "section-title", textContent: folder || "All scores" }));
        }
        list.append(this.item(s));
      }
    } else {
      items.forEach((s) => list.append(this.item(s)));
    }
    if (!items.length) list.append(el("p", { className: "muted", textContent: "No matches." }));
  },

  item(s, showFolder = false) {
    const label = showFolder && s.folder ? `${s.name} · ${s.folder}` : s.name;
    const b = el("button", { className: "score-item", title: s.path },
      el("span", { className: "badge", textContent: s.ext.slice(1) }),
      el("span", { className: "name", textContent: label }),
      el("span", { className: "when", textContent: timeAgo(s.history?.lastOpened) }));
    if (this.selected?.path === s.path) b.classList.add("selected");
    b.addEventListener("click", () => this.select(s));
    return b;
  },

  select(s) {
    this.selected = s;
    $("#score-empty").hidden = true;
    $("#score-detail").hidden = false;
    $("#score-title").textContent = s.name;
    const h = s.history;
    $("#score-meta").textContent = [
      s.folder || null,
      s.ext.slice(1).toUpperCase(),
      h ? `practised ${h.count}× · last ${timeAgo(h.lastOpened)}` : "not practised yet",
    ].filter(Boolean).join(" · ");
    $("#score-open").textContent = s.ext === ".pdf" ? "Open PDF" : "Open in MuseScore";
    this.status("");
    $("#score-frame").hidden = true;
    $("#score-frame").removeAttribute("src");
    if (s.ext === ".pdf") this.preview();
    this.render();
  },

  status(msg, kind = "") {
    const n = $("#score-status");
    n.textContent = msg;
    n.className = "status " + kind;
  },

  async open() {
    const s = this.selected;
    if (!s) return;
    this.status("Opening…");
    try {
      const r = await api.post("/api/open", { path: s.path });
      this.status(`Opened in ${r.openedWith}. Happy practising!`, "ok");
      await this.refreshHistory();
    } catch (e) {
      this.status(e.message, "err");
    }
  },

  async preview() {
    const s = this.selected;
    if (!s) return;
    const frame = $("#score-frame");
    if (s.ext !== ".pdf" && !state.musescoreFound) {
      this.status("In-app preview needs MuseScore installed (it converts the score to PDF). " +
        "Use 'Open in MuseScore' instead.", "err");
      return;
    }
    this.status(s.ext === ".pdf" ? "" : "Rendering preview with MuseScore… (first time can take a few seconds)");
    const url = "/api/preview?path=" + encodeURIComponent(s.path);
    try {
      // Check that conversion works before showing the frame, to surface errors.
      const r = await fetch(url, { method: "GET" });
      if (!r.ok) throw new Error((await r.json()).error);
      const blobUrl = URL.createObjectURL(await r.blob());
      if (this.selected !== s) return;
      frame.src = blobUrl;
      frame.hidden = false;
      this.status("");
      api.post("/api/opened", { path: s.path }).then(() => this.refreshHistory());
    } catch (e) {
      this.status(e.message, "err");
    }
  },

  async refreshHistory() {
    const st = await api.get("/api/state");
    Object.assign(state, st);
    for (const s of this.all) s.history = state.scoreHistory[s.path];
    if (this.selected) {
      const h = state.scoreHistory[this.selected.path];
      if (h) $("#score-meta").textContent = [this.selected.folder || null,
        this.selected.ext.slice(1).toUpperCase(),
        `practised ${h.count}× · last ${timeAgo(h.lastOpened)}`].filter(Boolean).join(" · ");
    }
    this.render();
  },
};

$("#score-search").addEventListener("input", () => scores.render());
$("#score-sort").addEventListener("change", () => {
  localStorage.setItem("cello-sort", $("#score-sort").value);
  scores.render();
});
$("#score-open").addEventListener("click", () => scores.open());
$("#score-preview").addEventListener("click", () => scores.preview());
$("#change-dir").addEventListener("click", () => {
  $("#dir-form").hidden = false;
  $("#dir-input").value = state.scoresDir || "";
  $("#dir-input").focus();
});
$("#dir-cancel").addEventListener("click", () => { $("#dir-form").hidden = true; });
$("#dir-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    const r = await api.post("/api/scores-dir", { dir: $("#dir-input").value });
    state.scoresDir = r.scoresDir;
    state.scoresDirValid = true;
    $("#dir-form").hidden = true;
    await scores.load();
  } catch (e) {
    alert(e.message);
  }
});

/* ========================================================== YOUTUBE === */
function parsePlaylistId(text) {
  text = text.trim();
  try {
    const u = new URL(text);
    const id = u.searchParams.get("list");
    if (id) return id;
  } catch { /* not a URL */ }
  if (/^[A-Za-z0-9_-]{10,}$/.test(text)) return text; // bare playlist id
  return null;
}

const SPEEDS = [0.5, 0.75, 0.9, 1, 1.25];

const yt = {
  player: null,
  ready: false,
  apiLoading: false,
  current: null,     // playlist object being played
  pendingSeek: null, // {videoId, time} to apply when the resumed video starts
  loop: { a: null, b: null },
  dirty: false,
  lastSaved: 0,

  get playlists() { return state.playlists; },

  renderList() {
    const ul = $("#playlist-list");
    ul.replaceChildren();
    if (!this.playlists.length) {
      ul.append(el("li", { className: "muted small", textContent: "No playlists yet." }));
    }
    for (const p of this.playlists) {
      const del = el("button", { className: "icon-btn", title: "Remove playlist", textContent: "✕" });
      del.addEventListener("click", (ev) => { ev.stopPropagation(); this.remove(p); });
      const li = el("li", { className: "pl-item" + (this.current?.id === p.id ? " selected" : "") },
        el("div", { className: "info" },
          el("div", { className: "title", textContent: p.name }),
          el("div", { className: "pos", textContent: this.positionText(p) })),
        del);
      li.addEventListener("click", () => this.select(p));
      ul.append(li);
    }
    $("#yt-empty").hidden = !!this.current;
    $("#yt-detail").hidden = !this.current;
  },

  positionText(p) {
    if (p.index == null) return "Not started";
    let t = `Video ${p.index + 1}`;
    if (p.total) t += ` of ${p.total}`;
    t += ` · ${fmtTime(p.time)}`;
    if (p.videoTitle) t += ` · ${p.videoTitle}`;
    return t;
  },

  async persist() {
    this.lastSaved = Date.now();
    this.dirty = false;
    await api.post("/api/state", { playlists: state.playlists, activePlaylist: state.activePlaylist });
    this.showSaved();
  },

  showSaved() {
    const p = this.current;
    if (!p?.updatedAt) { $("#yt-saved").textContent = ""; return; }
    $("#yt-saved").textContent = "Position saved " +
      new Date(p.updatedAt).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  },

  async add(url, name) {
    const listId = parsePlaylistId(url);
    if (!listId) throw new Error("That doesn't look like a playlist link (it needs '?list=…').");
    if (this.playlists.some((p) => p.listId === listId)) throw new Error("That playlist is already added.");
    const p = { id: crypto.randomUUID?.() || String(Date.now()), name: name || "Playlist " + (this.playlists.length + 1),
      listId, index: null, time: 0, videoId: null, videoTitle: null, total: null, updatedAt: null };
    state.playlists.push(p);
    await this.persist();
    this.select(p);
  },

  async remove(p) {
    if (!confirm(`Remove "${p.name}"? Your saved position for it will be lost.`)) return;
    state.playlists = state.playlists.filter((x) => x.id !== p.id);
    if (this.current?.id === p.id) {
      this.current = null;
      state.activePlaylist = null;
      if (this.ready) this.player.stopVideo();
    }
    await this.persist();
    this.renderList();
  },

  select(p) {
    if (this.current && this.current.id !== p.id) this.capture(true);
    this.current = p;
    state.activePlaylist = p.id;
    this.loop = { a: null, b: null };
    this.updateLoopInfo();
    $("#yt-title").textContent = p.name;
    this.updateResumeText();
    this.renderList();
    this.showSaved();
    this.ensurePlayer();
    if (this.ready) this.cueCurrent();
    api.post("/api/state", { activePlaylist: p.id });
  },

  updateResumeText() {
    const p = this.current;
    $("#yt-resume").textContent = p.index == null
      ? "Starting from the beginning."
      : `Picking up where you stopped: video ${p.index + 1}${p.total ? " of " + p.total : ""} at ${fmtTime(p.time)}` +
        (p.videoTitle ? ` — “${p.videoTitle}”` : "");
  },

  cueCurrent() {
    const p = this.current;
    if (!p) return;
    const index = p.index ?? 0;
    const time = Math.max(0, (p.time || 0) - 2); // back up a little for context
    this.pendingSeek = p.index == null ? null : { videoId: p.videoId, index, time };
    this.player.cuePlaylist({ list: p.listId, listType: "playlist", index, startSeconds: time });
  },

  ensurePlayer() {
    if (this.player || this.apiLoading || !this.current) return;
    this.apiLoading = true;
    window.onYouTubeIframeAPIReady = () => {
      this.player = new YT.Player("player", {
        width: "100%", height: "100%",
        playerVars: { rel: 0, modestbranding: 1, playsinline: 1, origin: location.origin },
        events: {
          onReady: () => { this.ready = true; this.applySpeedButtons(); this.cueCurrent(); },
          onStateChange: (e) => this.onState(e.data),
          onPlaybackRateChange: () => this.applySpeedButtons(),
          onError: (e) => {
            $("#yt-resume").textContent = "YouTube couldn't play this item (error " + e.data +
              "). It may be private or removed — try Next.";
          },
        },
      });
    };
    document.head.append(el("script", { src: "https://www.youtube.com/iframe_api" }));
  },

  onState(s) {
    const YTS = window.YT.PlayerState;
    $("#yt-play").textContent = s === YTS.PLAYING ? "⏸ Pause" : "▶ Play";
    if ((s === YTS.CUED || s === YTS.PLAYING) && this.fixIndexByVideoId()) return; // re-cued
    if (s === YTS.PLAYING && this.pendingSeek) {
      const ps = this.pendingSeek;
      const vid = this.player.getVideoData()?.video_id;
      if ((!ps.videoId || vid === ps.videoId) && Math.abs(this.player.getCurrentTime() - ps.time) > 3) {
        this.player.seekTo(ps.time, true);
      }
      this.pendingSeek = null;
    }
    if (s === YTS.PLAYING || s === YTS.PAUSED || s === YTS.ENDED) this.capture(true);
  },

  // If the playlist was edited (videos added/removed) the saved index may now
  // point at a different video. Find the saved video and jump to it instead.
  // Returns true if it had to re-cue the playlist.
  fixIndexByVideoId() {
    const ps = this.pendingSeek;
    if (!ps?.videoId || ps.fixed) return false;
    const ids = this.player.getPlaylist();
    if (!ids?.length) return false;
    ps.fixed = true;
    const found = ids.indexOf(ps.videoId);
    if (found < 0) { ps.videoId = null; ps.time = 0; return false; } // video was removed
    if (found === ps.index) return false;
    ps.index = found;
    this.player.cuePlaylist({ list: this.current.listId, listType: "playlist", index: found, startSeconds: ps.time });
    return true;
  },

  // Read the player position into the current playlist and save it.
  capture(force = false) {
    const p = this.current;
    if (!p || !this.ready || this.pendingSeek) return;
    const idx = this.player.getPlaylistIndex();
    const data = this.player.getVideoData() || {};
    if (idx == null || idx < 0 || !data.video_id) return;
    const ids = this.player.getPlaylist();
    const t = this.player.getCurrentTime() || 0;
    const ended = this.player.getPlayerState() === window.YT.PlayerState.ENDED;
    const changed = p.index !== idx || p.videoId !== data.video_id || Math.abs((p.time || 0) - t) >= 1;
    if (!changed && !force) return;
    p.index = idx;
    p.videoId = data.video_id;
    p.videoTitle = data.title || p.videoTitle;
    p.total = ids?.length || p.total;
    // If a video finished, next time start at the following one.
    if (ended && ids && idx + 1 < ids.length) {
      p.index = idx + 1; p.videoId = ids[idx + 1]; p.videoTitle = null; p.time = 0;
    } else {
      p.time = ended ? 0 : t;
    }
    p.updatedAt = Date.now();
    this.renderList();
    if (changed || force) this.persist();
  },

  saveNow() {
    if (!this.ready || !this.current) return;
    this.capture(true);
  },

  // Used when the page is closing: fetch may be cancelled, a beacon is not.
  beacon() {
    if (!this.ready || !this.current) return;
    try { this.capture(false); } catch { /* ignore */ }
    navigator.sendBeacon("/api/state", new Blob(
      [JSON.stringify({ playlists: state.playlists, activePlaylist: state.activePlaylist })],
      { type: "application/json" }));
  },

  tick() {
    if (!this.ready || !this.current) return;
    const playing = this.player.getPlayerState() === window.YT.PlayerState.PLAYING;
    if (playing) {
      const t = this.player.getCurrentTime();
      if (this.loop.a != null && this.loop.b != null && t >= this.loop.b) this.player.seekTo(this.loop.a, true);
      if (Date.now() - this.lastSaved > 5000) this.capture();
    }
  },

  applySpeedButtons() {
    const wrap = $("#speeds");
    const rate = this.ready ? this.player.getPlaybackRate() : 1;
    wrap.replaceChildren(...SPEEDS.map((r) => {
      const b = el("button", { className: "btn" + (r === rate ? " active" : ""), textContent: r + "×" });
      b.addEventListener("click", () => this.ready && this.player.setPlaybackRate(r));
      return b;
    }));
  },

  updateLoopInfo() {
    const { a, b } = this.loop;
    $("#loop-info").textContent = a == null && b == null ? "off"
      : `${a != null ? fmtTime(a) : "?"} → ${b != null ? fmtTime(b) : "?"}` + (a != null && b != null ? " (looping)" : "");
    $("#loop-a").classList.toggle("active", a != null);
    $("#loop-b").classList.toggle("active", b != null);
  },
};

$("#add-playlist").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const err = $("#pl-error");
  err.hidden = true;
  try {
    await yt.add($("#pl-url").value, $("#pl-name").value.trim());
    $("#pl-url").value = "";
    $("#pl-name").value = "";
  } catch (e) {
    err.textContent = e.message;
    err.hidden = false;
  }
});
$("#yt-play").addEventListener("click", () => {
  if (!yt.ready) return;
  const playing = yt.player.getPlayerState() === YT.PlayerState.PLAYING;
  playing ? yt.player.pauseVideo() : yt.player.playVideo();
});
$("#yt-prev").addEventListener("click", () => {
  if (!yt.ready) return;
  yt.pendingSeek = null;
  yt.player.previousVideo();
});
$("#yt-next").addEventListener("click", () => {
  if (!yt.ready) return;
  yt.pendingSeek = null;
  yt.player.nextVideo();
});
$("#yt-back").addEventListener("click", () => yt.ready && yt.player.seekTo(Math.max(0, yt.player.getCurrentTime() - 5), true));
$("#yt-fwd").addEventListener("click", () => yt.ready && yt.player.seekTo(yt.player.getCurrentTime() + 5, true));
$("#loop-a").addEventListener("click", () => {
  if (!yt.ready) return;
  yt.loop.a = yt.player.getCurrentTime();
  if (yt.loop.b != null && yt.loop.b <= yt.loop.a) yt.loop.b = null;
  yt.updateLoopInfo();
});
$("#loop-b").addEventListener("click", () => {
  if (!yt.ready) return;
  const t = yt.player.getCurrentTime();
  if (yt.loop.a == null || t <= yt.loop.a) return;
  yt.loop.b = t;
  yt.updateLoopInfo();
  yt.player.seekTo(yt.loop.a, true);
});
$("#loop-clear").addEventListener("click", () => { yt.loop = { a: null, b: null }; yt.updateLoopInfo(); });

setInterval(() => yt.tick(), 250);
document.addEventListener("visibilitychange", () => { if (document.hidden) yt.beacon(); });
window.addEventListener("pagehide", () => yt.beacon());

/* ------------------------------------------------------------ start --- */
(async function init() {
  state = await api.get("/api/state");
  $("#musescore-note").textContent = state.musescoreFound ? "" :
    "MuseScore wasn't found on this computer, so files will open in your default app and in-app previews are only available for PDFs.";
  if (state.musescoreLabel) $("#musescore-note").textContent = "Using " + state.musescoreLabel;
  $("#score-sort").value = localStorage.getItem("cello-sort") || "name";
  yt.current = state.playlists.find((p) => p.id === state.activePlaylist) || null;
  if (yt.current) { $("#yt-title").textContent = yt.current.name; yt.updateResumeText(); }
  yt.renderList();
  yt.updateLoopInfo();
  yt.applySpeedButtons();
  showTab(localStorage.getItem("cello-tab") || "scores");
  await scores.load();
})();
