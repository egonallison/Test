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
      body: JSON.stringify(withInstrument(body)),
    });
    const data = await r.json();
    if (r.status === 409) showStale(data.error);
    if (!r.ok) throw new Error(data.error || r.statusText);
    return data;
  },
};

// Every save names the instrument it belongs to, so saves sent while switching
// instruments can't end up on the newly chosen one.
function withInstrument(body) {
  return body && typeof body === "object" && state.activeInstrument
    ? { ...body, instrument: state.activeInstrument } : body;
}
// The server refused a save because this page is out of date (for example
// the app was switched to another instrument in a different tab).
function showStale(message) {
  if (document.getElementById("stale-banner")) return;
  const btn = el("button", { className: "btn", textContent: "Reload" });
  btn.addEventListener("click", () => location.reload());
  document.body.prepend(el("div", { id: "stale-banner", className: "stale-banner", role: "alert" },
    el("span", { textContent: message || "This page is out of date. Reload it." }), btn));
}
function beacon(url, body) {
  navigator.sendBeacon(url, new Blob([JSON.stringify(withInstrument(body))], { type: "application/json" }));
}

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
  const TABS = ["scores", "videos", "youtube", "practice"];
  if (!TABS.includes(name)) name = "scores";
  document.querySelectorAll(".tab").forEach((t) =>
    t.setAttribute("aria-selected", String(t.dataset.tab === name)));
  for (const tab of TABS) $("#tab-" + tab).hidden = name !== tab;
  localStorage.setItem("cello-tab", name);
  // Only one thing plays at a time: pause (and save) whatever is in the other tabs.
  if (name !== "scores") play.pause();
  if (name !== "videos") vids.pause();
  if (name !== "youtube") {
    yt.saveNow();
    if (yt.ready) { try { yt.player.pauseVideo(); } catch { /* not loaded */ } }
  }
  if (name === "youtube") yt.ensurePlayer();
  if (name === "videos") vids.onShow();
  if (name === "practice") practiceView.render();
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
    $("#score-play").hidden = s.ext === ".pdf";
    $("#score-preview").hidden = s.ext === ".pdf";
    this.status("");
    play.close();
    $("#score-frame").hidden = true;
    $("#score-frame").removeAttribute("src");
    if (s.ext === ".pdf") this.preview();
    else if (state.musescoreFound) play.open(s);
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
      play.close();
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
$("#score-play").addEventListener("click", () => {
  if (!state.musescoreFound) {
    scores.status("Play along needs MuseScore installed. Use 'Open in MuseScore' instead.", "err");
    return;
  }
  $("#score-frame").hidden = true;
  play.open(scores.selected);
});
$("#change-dir").addEventListener("click", async () => {
  const dir = await chooseFolder({ title: `Choose the folder with your ${activeInstrument().name} scores`,
    current: state.scoresDir, button: $("#change-dir"), hint: $("#pick-hint") });
  if (!dir) return;
  try {
    const r = await api.post("/api/scores-dir", { dir });
    state.scoresDir = r.scoresDir;
    state.scoresDirValid = true;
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
  index: 0,          // which video of the current playlist is loaded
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
    if (/^(RD|WL$|LL$|LM$)/.test(listId)) {
      throw new Error("YouTube doesn't allow Mixes, Watch Later or Liked videos to play outside YouTube. " +
        "Save the videos to a normal playlist (Public or Unlisted) and add that instead.");
    }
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
      if (this.player) { try { this.player.destroy(); } catch { /* ignore */ } }
      this.player = null;
      this.ready = false;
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
    this.renderVideos();
    this.showSaved();
    api.post("/api/state", { activePlaylist: p.id });
    this.loadVideos(p);
  },

  updateResumeText() {
    const p = this.current;
    $("#yt-resume").textContent = p.index == null
      ? "Starting from the beginning."
      : `Picking up where you stopped: video ${p.index + 1}${p.total ? " of " + p.total : ""} at ${fmtTime(p.time)}` +
        (p.videoTitle ? ` — “${p.videoTitle}”` : "");
  },

  // The app keeps its own copy of the playlist's videos and plays them one by
  // one. (YouTube refuses to embed some playlists even when every video in
  // them can be embedded, so we don't rely on YouTube's playlist player.)
  async loadVideos(p) {
    const token = (this.loadToken = (this.loadToken || 0) + 1);
    if (!p.videos?.length) $("#yt-resume").textContent = "Reading the playlist from YouTube…";
    try {
      const r = await api.get("/api/youtube/playlist?list=" + encodeURIComponent(p.listId));
      if (token !== this.loadToken) return;
      if (!r.videos.length) throw new Error("This playlist has no videos (or YouTube didn't show them).");
      p.videos = r.videos;
      p.total = r.videos.length;
      p.truncated = r.truncated;
      // Videos may have been added/removed since last time: find the saved one again.
      if (p.videoId) {
        const i = r.videos.findIndex((v) => v.id === p.videoId);
        if (i >= 0) p.index = i;
        else { p.index = Math.min(p.index ?? 0, r.videos.length - 1); p.time = 0; }
      }
      this.persist();
    } catch (e) {
      if (token !== this.loadToken) return;
      if (!p.videos?.length) {
        const msg = el("span", { textContent: `Couldn't read this playlist from YouTube: ${e.message} ` });
        const link = el("a", { href: "https://www.youtube.com/playlist?list=" + encodeURIComponent(p.listId),
          target: "_blank", rel: "noopener", textContent: "Open it on YouTube" });
        $("#yt-resume").replaceChildren(msg, link);
        return;
      }
      // Offline or YouTube hiccup: carry on with the copy saved last time.
    }
    if (this.current !== p) return;
    this.updateResumeText();
    this.renderList();
    this.renderVideos();
    this.start();
  },

  renderVideos() {
    const p = this.current, ol = $("#yt-videos");
    ol.replaceChildren();
    if (!p?.videos?.length) return;
    p.videos.forEach((v, i) => {
      const li = el("li", { className: "vid" + (i === p.index ? " current" : "") },
        el("span", { className: "n", textContent: i + 1 }),
        el("span", { className: "t", textContent: v.title || v.id }),
        el("span", { className: "d", textContent: v.duration || "" }));
      li.addEventListener("click", () => this.jumpTo(i, true));
      ol.append(li);
    });
    if (p.truncated) {
      ol.append(el("li", { className: "muted small", textContent: "Only the first 100 videos of this playlist are shown." }));
    }
    ol.querySelector(".current")?.scrollIntoView({ block: "nearest" });
  },

  // Show the saved video at the saved time (without starting playback).
  start() {
    const p = this.current;
    if (!p?.videos?.length) return;
    const index = Math.min(Math.max(0, p.index ?? 0), p.videos.length - 1);
    const time = Math.max(0, Math.floor((p.time || 0) - 2)); // back up a little for context
    this.skips = 0;
    this.show(index, time, false);
  },

  // Load video `index` of the current playlist at `start` seconds.
  show(index, start, autoplay) {
    const p = this.current;
    const v = p.videos[index];
    this.index = index;
    this.hasPlayed = false;   // don't save positions until this video really plays
    this.loop = { a: null, b: null };
    this.updateLoopInfo();
    if (!this.apiReady) { this.pendingShow = [index, start, autoplay]; this.ensurePlayer(); return; }
    if (this.player && this.ready) {
      const req = { videoId: v.id, startSeconds: start };
      autoplay ? this.player.loadVideoById(req) : this.player.cueVideoById(req);
      return;
    }
    if (this.player) { try { this.player.destroy(); } catch { /* ignore */ } }
    $(".player-wrap").replaceChildren(el("div", { id: "player" }));
    this.ready = false;
    this.player = new YT.Player("player", {
      width: "100%", height: "100%", videoId: v.id,
      playerVars: { start, autoplay: autoplay ? 1 : 0, rel: 0, playsinline: 1, origin: location.origin },
      events: {
        onReady: () => { this.ready = true; this.applySpeedButtons(); },
        onStateChange: (e) => this.onState(e.data),
        onPlaybackRateChange: () => this.applySpeedButtons(),
        onError: (e) => this.onError(e.data),
      },
    });
  },

  jumpTo(index, autoplay) {
    const p = this.current;
    if (!p?.videos || index < 0 || index >= p.videos.length) return;
    p.index = index;
    p.videoId = p.videos[index].id;
    p.videoTitle = p.videos[index].title;
    p.time = 0;
    p.updatedAt = Date.now();
    this.show(index, 0, autoplay);
    this.renderList();
    this.renderVideos();
    this.updateResumeText();
    this.persist();
  },

  onError(code) {
    const p = this.current;
    if (!p?.videos) return;
    const n = this.index + 1;
    this.skips = (this.skips || 0) + 1;
    const why = code === 100 ? "it was removed or made private"
      : code === 101 || code === 150 ? "its owner doesn't allow it to be played outside YouTube"
      : code === 2 ? "YouTube rejected the request" : "the player couldn't play it";
    const link = el("a", { href: `https://www.youtube.com/watch?v=${p.videos[this.index].id}`,
      target: "_blank", rel: "noopener", textContent: "watch it on YouTube" });
    if (this.skips <= 3 && this.index + 1 < p.videos.length) {
      $("#yt-resume").replaceChildren(el("span", { textContent:
        `Video ${n} can't be played here because ${why} (YouTube error ${code}). Skipping to the next one… You can ` }), link, ".");
      setTimeout(() => { if (this.current === p) this.jumpTo(this.index + 1, true); }, 3000);
    } else {
      $("#yt-resume").replaceChildren(el("span", { textContent:
        `Video ${n} can't be played here because ${why} (YouTube error ${code}). You can ` }), link, ".");
    }
  },

  ensurePlayer() {
    if (this.apiLoading || this.apiReady) return;
    this.apiLoading = true;
    window.onYouTubeIframeAPIReady = () => {
      this.apiReady = true;
      if (this.pendingShow) { const a = this.pendingShow; this.pendingShow = null; this.show(...a); }
    };
    document.head.append(el("script", { src: "https://www.youtube.com/iframe_api" }));
  },

  onState(s) {
    const YTS = window.YT.PlayerState;
    $("#yt-play").textContent = s === YTS.PLAYING ? "⏸ Pause" : "▶ Play";
    if (s === YTS.PLAYING) { this.skips = 0; this.hasPlayed = true; this.updateResumeText(); }
    if (s === YTS.ENDED) {
      // Carry on with the next video, and remember that's where to start next time.
      const p = this.current;
      if (p?.videos && this.index + 1 < p.videos.length) this.jumpTo(this.index + 1, true);
      return;
    }
    if (s === YTS.PLAYING || s === YTS.PAUSED) this.capture(true);
  },

  // Read the player position into the current playlist and save it.
  capture(force = false) {
    const p = this.current;
    if (!p?.videos || !this.ready || !this.player || !this.hasPlayed) return;
    const v = p.videos[this.index];
    const data = this.player.getVideoData?.() || {};
    if (!v || data.video_id !== v.id) return;   // player is between videos
    const t = this.player.getCurrentTime() || 0;
    const changed = p.index !== this.index || Math.abs((p.time || 0) - t) >= 1;
    if (!changed && !force) return;
    p.index = this.index;
    p.videoId = v.id;
    p.videoTitle = v.title || data.title || p.videoTitle;
    p.total = p.videos.length;
    p.time = t;
    p.updatedAt = Date.now();
    this.renderList();
    this.persist();
  },

  saveNow() {
    if (!this.ready || !this.current) return;
    this.capture(true);
  },

  // Used when the page is closing: fetch may be cancelled, a beacon is not.
  beacon() {
    if (!this.ready || !this.current) return;
    try { this.capture(false); } catch { /* ignore */ }
    beacon("/api/state", { playlists: state.playlists, activePlaylist: state.activePlaylist });
  },

  tick() {
    if (!this.ready || !this.current || !this.player?.getPlayerState) return;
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
$("#yt-prev").addEventListener("click", () => yt.current?.videos && yt.jumpTo(yt.index - 1, true));
$("#yt-next").addEventListener("click", () => yt.current?.videos && yt.jumpTo(yt.index + 1, true));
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


/* ======================================================= PLAY ALONG === */
// Shows the score as MuseScore renders it, plays MuseScore's own audio
// export, and moves a highlight over the measure being played.
const play = {
  score: null,       // the score object from the list
  info: null,        // pages, measures, events (ms, measure id), tempo, parts
  audio: $("#pa-audio"),
  audioCache: {},    // "path|mute" -> object URL
  mute: "",          // comma-separated part indexes to mute
  curElid: null,
  loop: { mode: "off", a: null, b: null, start: 0, end: 0 },
  countingIn: false,
  token: 0,          // guards against out-of-order async loads

  status(msg, kind = "") {
    const n = $("#pa-status");
    n.textContent = msg;
    n.className = "status " + kind;
  },

  close() {
    this.token++;
    this.pause();
    this.score = null;
    this.info = null;
    $("#play").hidden = true;
  },

  async open(score) {
    const token = ++this.token;
    this.pause();
    this.score = score;
    this.info = null;
    this.curElid = null;
    this.loop = { mode: "off", a: null, b: null, start: 0, end: 0 };
    this.updateLoopUi();
    $("#play").hidden = false;
    $("#pa-pages").replaceChildren();
    $("#pa-play").disabled = true;
    $("#pa-seek").value = 0;
    this.status("Loading the score with MuseScore… (the first time can take a few seconds)");
    try {
      const info = await api.get("/api/play/info?path=" + encodeURIComponent(score.path));
      if (token !== this.token) return;
      this.info = info;
      this.renderPages();
      this.fillMuteOptions();
      this.setPosition(0);
      api.post("/api/opened", { path: score.path }).then(() => scores.refreshHistory());
      await this.loadAudio(0);
    } catch (e) {
      if (token === this.token) this.status(e.message, "err");
    }
  },

  renderPages() {
    const wrap = $("#pa-pages");
    wrap.replaceChildren();
    const { pages, measures } = this.info;
    this.pageEls = pages.map((pg, i) => {
      const page = el("div", { className: "page" });
      page.append(el("img", {
        src: `/api/play/page?path=${encodeURIComponent(this.score.path)}&n=${i}`,
        alt: `Page ${i + 1}`, width: pg.w, height: pg.h, draggable: false,
      }));
      wrap.append(page);
      return page;
    });
    this.hitEls = {};
    for (const [elid, m] of Object.entries(measures)) {
      const pg = pages[m.page];
      if (!pg) continue;
      const hit = el("div", { className: "m-hit", title: `Measure ${Number(elid) + 1}` });
      Object.assign(hit.style, this.box(m, pg));
      hit.addEventListener("click", () => this.onMeasureClick(elid));
      this.pageEls[m.page].append(hit);
      this.hitEls[elid] = hit;
    }
    this.cursor = el("div", { className: "m-cur" });
    this.cursor.hidden = true;
  },

  box(m, pg) {
    return {
      left: (m.x / pg.w * 100) + "%", top: (m.y / pg.h * 100) + "%",
      width: (m.w / pg.w * 100) + "%", height: (m.h / pg.h * 100) + "%",
    };
  },

  fillMuteOptions() {
    const sel = $("#pa-mute");
    const parts = this.info.parts;
    const opts = [el("option", { value: "", textContent: "All parts" })];
    if (parts.length > 1) {
      parts.forEach((name, i) => opts.push(el("option", { value: String(i), textContent: `Without ${name} (you play it)` })));
      parts.forEach((name, i) => {
        const others = parts.map((_, j) => j).filter((j) => j !== i).join(",");
        opts.push(el("option", { value: others, textContent: `Only ${name}` }));
      });
    }
    // With two parts "without A" and "only B" are the same thing: keep one.
    const seen = new Set();
    sel.replaceChildren(...opts.filter((o) => !seen.has(o.value) && seen.add(o.value)));
    sel.disabled = parts.length < 2;
    const saved = localStorage.getItem("cello-mute:" + this.score.path) || "";
    sel.value = [...sel.options].some((o) => o.value === saved) ? saved : "";
    this.mute = sel.value;
  },

  async loadAudio(resumeAt) {
    const token = this.token;
    const key = this.score.path + "|" + this.mute;
    const wasPlaying = !this.audio.paused;
    this.pause();
    $("#pa-play").disabled = true;
    let url = this.audioCache[key];
    if (!url) {
      this.status(this.mute ? "Rendering audio without the muted part… (first time only, can take a minute)"
        : "Rendering audio with MuseScore… (first time only, can take a minute)");
      const r = await fetch(`/api/play/audio?path=${encodeURIComponent(this.score.path)}&mute=${this.mute}`);
      if (!r.ok) throw new Error((await r.json()).error);
      url = URL.createObjectURL(await r.blob());
      this.audioCache[key] = url;
    }
    if (token !== this.token) return;
    this.audio.src = url;
    this.applySpeed();
    await new Promise((res) => this.audio.addEventListener("loadedmetadata", res, { once: true }));
    this.audio.currentTime = resumeAt || 0;
    $("#pa-play").disabled = false;
    this.status("");
    if (wasPlaying) this.toggle();
  },

  applySpeed() {
    const v = Number($("#pa-speed").value);
    $("#pa-speed-val").textContent = v + "%";
    this.audio.playbackRate = v / 100;
    this.audio.preservesPitch = true;        // slower, but same pitch
    this.audio.mozPreservesPitch = true;
    this.audio.webkitPreservesPitch = true;
  },

  async toggle() {
    if (!this.info || $("#pa-play").disabled || this.countingIn) return;
    if (!this.audio.paused) { this.pause(); return; }
    if (this.loop.mode === "on" && (this.audio.currentTime < this.loop.start || this.audio.currentTime >= this.loop.end)) {
      this.audio.currentTime = this.loop.start;
    }
    if (this.audio.ended || this.audio.currentTime >= this.audio.duration - 0.05) this.audio.currentTime = 0;
    if ($("#pa-countin").checked) await this.countIn();
    try { await this.audio.play(); } catch (e) { this.status(e.message, "err"); }
  },

  pause() {
    this.audio.pause();
  },

  // One bar of clicks before playback starts, at the current speed.
  async countIn() {
    this.countingIn = true;
    const [beats, unit] = (this.info.timesig || "4/4").split("/").map(Number);
    const rate = Number($("#pa-speed").value) / 100;
    const sec = 60 / (this.info.tempo || 100) * (4 / (unit || 4)) / rate;
    const ctx = this.ctx || (this.ctx = new AudioContext());
    await ctx.resume();
    const t0 = ctx.currentTime + 0.1;
    const n = beats || 4;
    for (let i = 0; i < n; i++) {
      const osc = ctx.createOscillator(), g = ctx.createGain();
      osc.frequency.value = i === 0 ? 1500 : 1000;
      g.gain.setValueAtTime(0.0001, t0 + i * sec);
      g.gain.exponentialRampToValueAtTime(0.6, t0 + i * sec + 0.005);
      g.gain.exponentialRampToValueAtTime(0.0001, t0 + i * sec + 0.08);
      osc.connect(g).connect(ctx.destination);
      osc.start(t0 + i * sec);
      osc.stop(t0 + i * sec + 0.1);
    }
    const big = el("div", { className: "countin" });
    document.body.append(big);
    for (let i = 0; i < n; i++) {
      big.textContent = i + 1;
      await new Promise((r) => setTimeout(r, sec * 1000));
    }
    big.remove();
    this.countingIn = false;
  },

  // index of the event being played at time t (ms)
  eventAt(ms) {
    const ev = this.info.events;
    let lo = 0, hi = ev.length - 1, ans = 0;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (ev[mid][0] <= ms) { ans = mid; lo = mid + 1; } else hi = mid - 1;
    }
    return ans;
  },

  setPosition(sec) {
    if (!this.info?.events.length) return;
    const idx = this.eventAt(sec * 1000);
    const elid = this.info.events[idx][1];
    const dur = this.audio.duration || this.info.duration || 1;
    if (!this.seeking) $("#pa-seek").value = Math.round(sec / dur * 1000);
    $("#pa-pos").textContent = `m. ${Number(elid) + 1} · ${fmtTime(sec)} / ${fmtTime(dur)}`;
    if (elid === this.curElid) return;
    this.curElid = elid;
    const m = this.info.measures[elid];
    if (!m) return;
    const page = this.pageEls[m.page];
    if (this.cursor.parentNode !== page) page.append(this.cursor);
    Object.assign(this.cursor.style, this.box(m, this.info.pages[m.page]));
    this.cursor.hidden = false;
    this.scrollToCursor();
  },

  scrollToCursor() {
    const view = $(".score-view");
    const r = this.cursor.getBoundingClientRect(), v = view.getBoundingClientRect();
    const barH = $(".play-bar").getBoundingClientRect().height;
    if (r.top < v.top + barH + 10 || r.bottom > v.bottom - 10) {
      view.scrollBy({ top: r.top - v.top - barH - 40, behavior: "smooth" });
    }
  },

  // First time measure `elid` is played (at or after `fromIdx`)
  firstEvent(elid, fromIdx = 0) {
    const ev = this.info.events;
    for (let i = fromIdx; i < ev.length; i++) if (ev[i][1] === elid) return i;
    return -1;
  },

  onMeasureClick(elid) {
    if (!this.info) return;
    if (this.loop.mode === "pickA") {
      this.loop.a = elid; this.loop.mode = "pickB";
      this.updateLoopUi();
      return;
    }
    if (this.loop.mode === "pickB") {
      this.setLoop(this.loop.a, elid);
      return;
    }
    // Jump to the next time this measure is played (handles repeats), else the first.
    const cur = this.eventAt(this.audio.currentTime * 1000);
    let i = this.firstEvent(elid, cur + 1);
    if (i < 0 || this.info.events[cur][1] === elid) i = this.firstEvent(elid);
    if (i < 0) return;
    this.audio.currentTime = this.info.events[i][0] / 1000;
    this.setPosition(this.audio.currentTime);
  },

  setLoop(a, b) {
    let ia = this.firstEvent(a), ib = this.firstEvent(b, Math.max(ia, 0));
    if (ib < 0) { ib = this.firstEvent(b); [ia, ib] = [ib, this.firstEvent(a, ib)]; }
    if (ia < 0 || ib < 0) { this.loop.mode = "off"; this.updateLoopUi(); return; }
    const ev = this.info.events;
    this.loop = {
      mode: "on", a: ev[ia][1], b: ev[ib][1],
      start: ev[ia][0] / 1000,
      end: ib + 1 < ev.length ? ev[ib + 1][0] / 1000 : (this.audio.duration || this.info.duration),
      elids: new Set(ev.slice(ia, ib + 1).map((e) => e[1])),
    };
    this.audio.currentTime = this.loop.start;
    this.setPosition(this.loop.start);
    this.updateLoopUi();
  },

  updateLoopUi() {
    const L = this.loop, btn = $("#pa-loop"), info = $("#pa-loop-info");
    for (const [elid, hit] of Object.entries(this.hitEls || {})) {
      hit.classList.toggle("loop", L.mode === "on" && L.elids.has(elid));
      hit.classList.toggle("loop-pick", L.mode === "pickB" && elid === L.a);
    }
    btn.classList.toggle("active", L.mode !== "off");
    if (L.mode === "off") { btn.textContent = "Loop measures"; info.textContent = ""; }
    else if (L.mode === "pickA") { btn.textContent = "Cancel"; info.textContent = "Click the first measure of the loop"; }
    else if (L.mode === "pickB") { btn.textContent = "Cancel"; info.textContent = `From m. ${Number(L.a) + 1} — now click the last measure`; }
    else { btn.textContent = "Stop looping"; info.textContent = `Looping m. ${Number(L.a) + 1}–${Number(L.b) + 1}`; }
  },

  tick() {
    if (this.info && !$("#play").hidden) {
      const t = this.audio.currentTime;
      if (this.loop.mode === "on" && !this.audio.paused && t >= this.loop.end) {
        this.audio.currentTime = this.loop.start;
      }
      this.setPosition(this.audio.currentTime);
    }
    requestAnimationFrame(() => this.tick());
  },
};

play.audio.addEventListener("play", () => { $("#pa-play").textContent = "⏸ Pause"; });
play.audio.addEventListener("pause", () => { $("#pa-play").textContent = "▶ Play"; });
play.audio.addEventListener("ended", () => {
  if (play.loop.mode === "on") { play.audio.currentTime = play.loop.start; play.audio.play(); }
});
$("#pa-play").addEventListener("click", () => play.toggle());
$("#pa-restart").addEventListener("click", () => {
  play.audio.currentTime = play.loop.mode === "on" ? play.loop.start : 0;
  play.setPosition(play.audio.currentTime);
});
$("#pa-speed").addEventListener("input", () => {
  play.applySpeed();
  localStorage.setItem("cello-speed", $("#pa-speed").value);
});
$("#pa-countin").addEventListener("change", () => localStorage.setItem("cello-countin", $("#pa-countin").checked ? "1" : ""));
$("#pa-seek").addEventListener("input", () => {
  play.seeking = true;
  const dur = play.audio.duration || play.info?.duration || 0;
  play.audio.currentTime = Number($("#pa-seek").value) / 1000 * dur;
});
$("#pa-seek").addEventListener("change", () => { play.seeking = false; });
$("#pa-mute").addEventListener("change", async () => {
  play.mute = $("#pa-mute").value;
  localStorage.setItem("cello-mute:" + play.score.path, play.mute);
  try { await play.loadAudio(play.audio.currentTime || 0); } catch (e) { play.status(e.message, "err"); }
});
$("#pa-loop").addEventListener("click", () => {
  play.loop = play.loop.mode === "off" ? { mode: "pickA", a: null, b: null } : { mode: "off" };
  play.updateLoopUi();
});
document.addEventListener("keydown", (e) => {
  if (e.code !== "Space" || $("#play").hidden || $("#tab-scores").hidden) return;
  if (e.target.closest("input[type=text], input[type=search], select, textarea, button")) return;
  e.preventDefault();
  play.toggle();
});
$("#pa-speed").value = localStorage.getItem("cello-speed") || 100;
$("#pa-countin").checked = !!localStorage.getItem("cello-countin");
requestAnimationFrame(() => play.tick());


/* ====================================================== LOCAL VIDEOS === */
const vids = {
  all: [],
  current: null,
  video: $("#v-player"),
  loop: { a: null, b: null },
  restored: false,    // true once the saved position has been applied
  started: false,     // counted as a practice session already?
  lastSaved: 0,
  loaded: false,
  playlists: [],     // your own playlists of local videos
  playlist: null,    // the playlist being played, if any

  async load() {
    const r = await api.get("/api/videos");
    this.all = r.videos;
    this.extra = r.playlistVideos || [];   // playlist videos from other folders
    this.dir = r.videosDir;
    this.dirValid = r.videosDirValid;
    this.lastVideo = r.lastVideo;
    this.playlists = state.localPlaylists || [];
    this.loaded = true;
    this.render();
  },

  async onShow() {
    if (!this.loaded) await this.load();
    // Continue where you left off: the open playlist, else the last video (paused, at the saved time).
    const pl = this.playlists.find((x) => x.id === state.activeLocalPlaylist);
    if (!this.current && !this.playlist && pl) { this.openPlaylist(pl, false); return; }
    if (!this.current && this.lastVideo) {
      const v = this.byPath(this.lastVideo);
      if (v?.exists) this.select(v, false);
    }
  },

  // Videos in the order shown (folder by folder, A–Z): used for Prev/Next.
  ordered() {
    return [...this.all].sort((a, b) => a.folder.localeCompare(b.folder) || a.name.localeCompare(b.name, undefined, { numeric: true }));
  },

  render() {
    $("#videos-dir").textContent = this.dir || "not set";
    this.renderPlaylists();
    if (this.playlist) this.renderPlaylistView();
    const q = $("#v-search").value.trim().toLowerCase();
    const sort = $("#v-sort").value;
    const list = $("#v-list"), recent = $("#v-recent");
    list.replaceChildren();
    recent.replaceChildren();
    if (!this.dirValid) {
      list.append(el("p", { className: "muted", textContent: "Choose the folder with your practice videos (click Change above)." }));
      return;
    }
    if (!this.all.length) {
      list.append(el("p", { className: "muted", textContent: "No video or audio files found in this folder." }));
      return;
    }
    let items = this.ordered().filter((v) => !q || v.path.toLowerCase().includes(q));
    const recentItems = this.all.filter((v) => v.progress?.lastPlayed)
      .sort((a, b) => b.progress.lastPlayed - a.progress.lastPlayed).slice(0, 5);
    if (!q && sort === "name" && recentItems.length) {
      recent.append(el("p", { className: "section-title", textContent: "Continue practising" }));
      recentItems.forEach((v) => recent.append(this.item(v, true)));
    }
    if (sort === "recent") items.sort((a, b) => (b.progress?.lastPlayed || 0) - (a.progress?.lastPlayed || 0));
    if (sort === "modified") items.sort((a, b) => b.modified - a.modified);
    let folder = null;
    for (const v of items) {
      if (sort === "name" && v.folder !== folder) {
        folder = v.folder;
        list.append(el("p", { className: "section-title", textContent: folder || "All videos" }));
      }
      list.append(this.item(v));
    }
    if (!items.length) list.append(el("p", { className: "muted", textContent: "No matches." }));
  },

  item(v, showFolder = false) {
    const pr = v.progress;
    const label = showFolder && v.folder ? `${v.name} · ${v.folder}` : v.name;
    const b = el("button", { className: "score-item", title: v.path },
      el("span", { className: "badge", textContent: v.ext.slice(1) }),
      el("span", { className: "name", textContent: label }));
    if (pr?.finished) b.append(el("span", { className: "done", textContent: "✓" }));
    else if (pr?.time && pr?.duration) {
      const bar = el("span", { className: "bar", title: `Stopped at ${fmtTime(pr.time)} of ${fmtTime(pr.duration)}` }, el("i"));
      bar.firstChild.style.width = Math.min(100, pr.time / pr.duration * 100) + "%";
      b.append(bar);
    }
    b.append(el("span", { className: "when", textContent: timeAgo(pr?.lastPlayed) }));
    if (this.current?.path === v.path) b.classList.add("selected");
    b.addEventListener("click", () => this.select(v, false));
    const add = el("button", { className: "add-btn", title: "Add to a playlist", textContent: "+" });
    add.addEventListener("click", (e) => { e.stopPropagation(); this.showAddMenu(add, v.path); });
    return el("div", { className: "vrow" }, b, add);
  },

  select(v, autoplay, fromPlaylist = false) {
    if (!fromPlaylist && this.playlist) this.closePlaylist(false);
    if (this.current && this.current.path !== v.path) this.save(true);
    this.current = v;
    this.restored = false;
    this.started = false;
    this.touched = false;   // played, or moved by you: only then is the position saved
    this.loop = { a: null, b: null };
    this.updateLoopInfo();
    $("#v-empty").hidden = true;
    $("#v-detail").hidden = false;
    $("#v-title").textContent = v.name;
    $("#v-unplayable").hidden = true;
    $(".video-wrap").hidden = false;
    $("#v-detail .controls").hidden = false;
    $(".video-wrap").classList.toggle("audio", v.audio);
    const pr = v.progress;
    const resumeAt = pr && !pr.finished && pr.time > 3 ? Math.max(0, pr.time - 2) : 0;
    $("#v-resume").textContent = resumeAt
      ? `Picking up where you stopped: ${fmtTime(pr.time)}${pr.duration ? " of " + fmtTime(pr.duration) : ""}`
      : pr?.finished ? "You finished this one last time — starting from the beginning." : "Starting from the beginning.";
    this.render();
    this.fillAddTo();
    this.renderPlaylistView();
    if (!v.playable) return this.showUnplayable("Your browser can't play ." + v.ext.slice(1) + " files.");
    this.pendingAutoplay = autoplay;
    this.resumeAt = resumeAt;
    this.video.src = "/api/video-file?path=" + encodeURIComponent(v.path);
    this.applySpeed();
  },

  showUnplayable(msg) {
    $("#v-unplayable-msg").textContent = msg + " You can open it in your usual video player instead " +
      "(the app can't remember the position there).";
    $("#v-unplayable").hidden = false;
    $(".video-wrap").hidden = true;
    $("#v-detail .controls").hidden = true;
    this.video.removeAttribute("src");
    this.video.load();
  },

  onLoaded() {
    if (this.resumeAt) { this.skipSeek = true; this.video.currentTime = this.resumeAt; }
    this.restored = true;
    if (this.pendingAutoplay) this.video.play().catch(() => {});
  },

  // Save the position of the current video (throttled unless forced).
  save(force = false, beacon = false) {
    const v = this.current;
    if (!v || !this.restored || !v.playable || !this.touched) return;
    const t = this.video.currentTime || 0;
    const d = this.video.duration || 0;
    const finished = this.video.ended || (d > 0 && t >= d - 1);
    if (!force && Date.now() - this.lastSaved < 5000) return;
    const body = { path: v.path, time: finished ? 0 : t, duration: d, finished, started: this.countPending };
    this.countPending = false;
    this.lastSaved = Date.now();
    v.progress = { ...(v.progress || {}), time: body.time, duration: d, finished, lastPlayed: Date.now() / 1000 };
    this.lastVideo = v.path;
    if (beacon) {
      beacon("/api/video-progress", body);
    } else {
      api.post("/api/video-progress", body).catch(() => {});
    }
    $("#v-saved").textContent = "Position saved " +
      new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  },

  pause() {
    if (!this.video.paused) this.video.pause();
    this.save(true, document.visibilityState === "hidden");
  },

  step(delta) {
    if (this.playlist) return this.playItem(this.playlist.index + delta, true, delta);
    const list = this.ordered().filter((v) => v.playable);
    const i = list.findIndex((v) => v.path === this.current?.path);
    const next = list[i + delta];
    if (next) this.select(next, true);
  },

  /* ---- local playlists ---- */
  byPath(path) { return this.all.find((v) => v.path === path) || this.extra?.find((v) => v.path === path); },

  persistPlaylists() {
    state.localPlaylists = this.playlists;
    state.activeLocalPlaylist = this.playlist?.id || null;
    return api.post("/api/state", { localPlaylists: this.playlists, activeLocalPlaylist: state.activeLocalPlaylist })
      .catch((e) => alert("Couldn't save the playlist: " + e.message));
  },

  createPlaylist(firstPath) {
    const name = (prompt("Name for the new playlist:", "My practice list") || "").trim();
    if (!name) return null;
    const pl = { id: crypto.randomUUID?.() || String(Date.now()), name, items: firstPath ? [firstPath] : [],
      index: 0, updatedAt: Date.now() };
    this.playlists.push(pl);
    this.persistPlaylists();
    this.render();
    return pl;
  },

  addToPlaylist(pl, path) {
    if (pl.items.includes(path)) return;
    pl.items.push(path);
    pl.updatedAt = Date.now();
    this.persistPlaylists();
    this.render();
    this.renderPlaylistView();
    this.fillAddTo();
    this.flash(`Added to “${pl.name}”`);
  },

  flash(msg) {
    const n = $("#v-saved");
    n.textContent = msg;
    clearTimeout(this.flashT);
    this.flashT = setTimeout(() => { if (n.textContent === msg) n.textContent = ""; }, 2500);
  },

  showAddMenu(anchor, path) {
    document.querySelector(".add-menu")?.remove();
    const menu = el("div", { className: "add-menu" }, el("p", { textContent: "Add to playlist" }));
    for (const pl of this.playlists) {
      const has = pl.items.includes(path);
      const b = el("button", { textContent: (has ? "✓ " : "") + pl.name, disabled: has });
      b.addEventListener("click", () => { menu.remove(); this.addToPlaylist(pl, path); });
      menu.append(b);
    }
    const nb = el("button", { textContent: "+ New playlist…" });
    nb.addEventListener("click", () => { menu.remove(); const pl = this.createPlaylist(path); if (pl) this.flash(`Created “${pl.name}”`); });
    menu.append(nb);
    document.body.append(menu);
    const r = anchor.getBoundingClientRect();
    menu.style.left = Math.min(r.left, innerWidth - menu.offsetWidth - 8) + scrollX + "px";
    menu.style.top = r.bottom + 4 + scrollY + "px";
    setTimeout(() => document.addEventListener("click", function close(e) {
      if (!menu.contains(e.target)) { menu.remove(); document.removeEventListener("click", close); }
    }), 0);
  },

  fillAddTo() {
    const sel = $("#v-add-to"), v = this.current;
    if (!v) return;
    const opts = [el("option", { value: "", textContent: "+ Add to playlist…" })];
    for (const pl of this.playlists) {
      const has = pl.items.includes(v.path);
      opts.push(el("option", { value: pl.id, textContent: (has ? "✓ " : "") + pl.name, disabled: has }));
    }
    opts.push(el("option", { value: "__new", textContent: "New playlist…" }));
    sel.replaceChildren(...opts);
    sel.value = "";
  },

  renderPlaylists() {
    const ul = $("#v-playlists");
    ul.replaceChildren();
    if (!this.playlists.length) {
      ul.append(el("li", { className: "muted small", textContent: "None yet. Use + next to a video to start one." }));
      return;
    }
    for (const pl of this.playlists) {
      const n = pl.items.length;
      const cur = this.byPath(pl.items[pl.index]);
      const pos = !n ? "Empty" : pl.done ? `Finished · ${n} videos`
        : `${pl.index + 1} of ${n}` + (cur ? ` · ${cur.name}` : "");
      const li = el("li", { className: "pl-item" + (this.playlist?.id === pl.id ? " selected" : "") },
        el("div", { className: "info" },
          el("div", { className: "title", textContent: pl.name }),
          el("div", { className: "pos", textContent: pos })));
      li.addEventListener("click", () => this.openPlaylist(pl, false));
      ul.append(li);
    }
  },

  openPlaylist(pl, autoplay) {
    if (this.current) this.save(true);
    this.playlist = pl;
    this.persistPlaylists();
    $("#v-pl-head").hidden = false;
    $("#v-pl-queue-wrap").hidden = false;
    $("#v-autonext-wrap").hidden = true;   // a playlist always continues to the next video
    if (pl.done) { pl.done = false; pl.index = 0; }
    const first = this.firstAvailable(pl.index, 1);
    if (first < 0) {
      this.current = null;
      this.video.pause();
      $("#v-detail").hidden = true;
      $("#v-empty").hidden = false;
      $("#v-empty").replaceChildren(
        el("p", { className: "big", textContent: pl.items.length ? "None of these videos can be found" : "This playlist is empty" }),
        el("p", { className: "muted", textContent: "Add videos with the + next to each video in the list on the left." }));
      this.renderPlaylistView();
      this.render();
      return;
    }
    this.playItem(first, autoplay);
  },

  closePlaylist(showEmpty = true) {
    this.playlist = null;
    this.persistPlaylists();
    $("#v-pl-head").hidden = true;
    $("#v-pl-queue-wrap").hidden = true;
    $("#v-autonext-wrap").hidden = false;
    this.restoreEmptyText();
    if (showEmpty && !this.current) { $("#v-empty").hidden = false; $("#v-detail").hidden = true; }
    this.render();
  },

  restoreEmptyText() {
    $("#v-empty").replaceChildren(
      el("p", { className: "big", textContent: "Pick a video or backing track" }),
      el("p", { className: "muted", textContent: "Where you stop in each video is saved, so next time it carries on from there." }));
  },

  // index of the first playable item at or after `from` (or before, with dir -1)
  firstAvailable(from, dir = 1) {
    const items = this.playlist.items;
    for (let i = Math.max(0, Math.min(from, items.length - 1)); i >= 0 && i < items.length; i += dir) {
      const v = this.byPath(items[i]);
      if (v && v.playable) return i;
    }
    return -1;
  },

  playItem(i, autoplay, dir = 1) {
    const pl = this.playlist;
    if (!pl || i < 0 || i >= pl.items.length) return;
    const j = this.firstAvailable(i, dir >= 0 ? 1 : -1);
    if (j < 0) return;
    pl.index = j;
    pl.updatedAt = Date.now();
    this.persistPlaylists();
    this.select(this.byPath(pl.items[j]), autoplay, true);
  },

  playlistNext() {
    const pl = this.playlist;
    const next = this.firstAvailable(pl.index + 1, 1);
    if (next > pl.index) return this.playItem(next, true);
    // End of the playlist: next time start again from the top.
    pl.done = true;
    pl.index = 0;
    this.persistPlaylists();
    this.render();
    $("#v-resume").replaceChildren(el("span", { className: "playlist-done",
      textContent: "Playlist finished! Next time it starts again from the first video." }));
  },

  renderPlaylistView() {
    const pl = this.playlist;
    if (!pl) return;
    $("#v-pl-name").textContent = pl.name;
    const total = pl.items.reduce((sum, p) => sum + (this.byPath(p)?.progress?.duration || 0), 0);
    $("#v-pl-info").textContent = `${pl.items.length} video${pl.items.length === 1 ? "" : "s"}` +
      (total ? ` · about ${Math.round(total / 60)} min` : "");
    const ol = $("#v-pl-queue");
    ol.replaceChildren();
    pl.items.forEach((path, i) => {
      const v = this.byPath(path);
      const missing = !v || v.exists === false;
      const pr = v?.progress;
      const status = missing ? "missing" : pr?.finished ? "✓" : pr?.time > 3 ? fmtTime(pr.time) : "";
      const ops = el("span", { className: "ops" });
      const mk = (txt, title, fn, disabled, cls = "") => {
        const b = el("button", { textContent: txt, title, disabled, className: cls });
        b.addEventListener("click", (e) => { e.stopPropagation(); fn(); });
        ops.append(b);
      };
      mk("↑", "Move up", () => this.moveItem(i, -1), i === 0);
      mk("↓", "Move down", () => this.moveItem(i, 1), i === pl.items.length - 1);
      mk("✕", "Remove from playlist", () => this.removeItem(i), false, "del");
      const name = v ? v.name : path.split(/[\\/]/).pop().replace(/\.[^.]+$/, "");
      const li = el("li", { className: "vid" + (i === pl.index && this.current?.path === path ? " current" : "") + (missing ? " missing" : "") },
        el("span", { className: "n", textContent: i + 1 }),
        el("span", { className: "t", textContent: name,
          title: missing ? `Not found: ${path}` : path }),
        el("span", { className: "st" + (status === "✓" ? " ok" : ""), textContent: status }),
        ops);
      if (!missing) li.addEventListener("click", () => this.playItem(i, true));
      ol.append(li);
    });
  },

  moveItem(i, d) {
    const pl = this.playlist, items = pl.items, j = i + d;
    if (j < 0 || j >= items.length) return;
    [items[i], items[j]] = [items[j], items[i]];
    if (pl.index === i) pl.index = j; else if (pl.index === j) pl.index = i;
    this.persistPlaylists();
    this.renderPlaylistView();
    this.render();
  },

  removeItem(i) {
    const pl = this.playlist;
    pl.items.splice(i, 1);
    if (pl.index > i) pl.index--;
    pl.index = Math.min(pl.index, Math.max(0, pl.items.length - 1));
    this.persistPlaylists();
    this.renderPlaylistView();
    this.render();
    this.fillAddTo();
  },

  renamePlaylist() {
    const pl = this.playlist;
    const name = (prompt("Rename playlist:", pl.name) || "").trim();
    if (!name) return;
    pl.name = name;
    this.persistPlaylists();
    this.renderPlaylistView();
    this.render();
  },

  deletePlaylist() {
    const pl = this.playlist;
    if (!confirm(`Delete the playlist “${pl.name}”? The videos themselves are not deleted.`)) return;
    this.playlists = this.playlists.filter((x) => x !== pl);
    this.closePlaylist();
    this.fillAddTo();
  },

  applySpeed(rate) {
    if (rate) localStorage.setItem("cello-video-speed", rate);
    const r = Number(localStorage.getItem("cello-video-speed") || 1);
    this.video.playbackRate = r;
    this.video.preservesPitch = true;
    this.video.mozPreservesPitch = true;
    this.video.webkitPreservesPitch = true;
    $("#v-speeds").replaceChildren(...SPEEDS.map((s) => {
      const b = el("button", { className: "btn" + (s === r ? " active" : ""), textContent: s + "×" });
      b.addEventListener("click", () => this.applySpeed(s));
      return b;
    }));
  },

  updateLoopInfo() {
    const { a, b } = this.loop;
    $("#v-loop-info").textContent = a == null && b == null ? "off"
      : `${a != null ? fmtTime(a) : "?"} → ${b != null ? fmtTime(b) : "?"}` + (a != null && b != null ? " (looping)" : "");
    $("#v-loop-a").classList.toggle("active", a != null);
    $("#v-loop-b").classList.toggle("active", b != null);
  },
};

vids.video.addEventListener("loadedmetadata", () => vids.onLoaded());
vids.video.addEventListener("play", () => {
  $("#v-play").textContent = "⏸ Pause";
  vids.touched = true;
  if (!vids.started) { vids.started = true; vids.countPending = true; }
});
vids.video.addEventListener("pause", () => { $("#v-play").textContent = "▶ Play"; vids.save(true); vids.render(); });
vids.video.addEventListener("seeked", () => {
  if (vids.skipSeek) { vids.skipSeek = false; return; }   // our own jump to the saved spot
  if (vids.restored) { vids.touched = true; vids.save(true); }
});
vids.video.addEventListener("timeupdate", () => {
  const { a, b } = vids.loop;
  if (a != null && b != null && vids.video.currentTime >= b) vids.video.currentTime = a;
  vids.save();
});
vids.video.addEventListener("ended", () => {
  vids.save(true);
  if (vids.playlist) vids.playlistNext();
  else if ($("#v-autonext").checked) vids.step(1);
  vids.render();
});
vids.video.addEventListener("error", () => {
  if (!vids.current || !vids.current.playable || !vids.video.getAttribute("src")) return;
  vids.showUnplayable("Your browser couldn't play this file (it may use a video format the browser doesn't support).");
});
$("#v-play").addEventListener("click", () => { vids.video.paused ? vids.video.play() : vids.video.pause(); });
$("#v-back").addEventListener("click", () => { vids.video.currentTime = Math.max(0, vids.video.currentTime - 5); });
$("#v-fwd").addEventListener("click", () => { vids.video.currentTime += 5; });
$("#v-prev").addEventListener("click", () => vids.step(-1));
$("#v-next").addEventListener("click", () => vids.step(1));
$("#v-loop-a").addEventListener("click", () => {
  vids.loop.a = vids.video.currentTime;
  if (vids.loop.b != null && vids.loop.b <= vids.loop.a) vids.loop.b = null;
  vids.updateLoopInfo();
});
$("#v-loop-b").addEventListener("click", () => {
  const t = vids.video.currentTime;
  if (vids.loop.a == null || t <= vids.loop.a) return;
  vids.loop.b = t;
  vids.video.currentTime = vids.loop.a;
  vids.updateLoopInfo();
});
$("#v-loop-clear").addEventListener("click", () => { vids.loop = { a: null, b: null }; vids.updateLoopInfo(); });
$("#v-open-ext").addEventListener("click", async () => {
  try { await api.post("/api/open-video", { path: vids.current.path }); }
  catch (e) { $("#v-unplayable-msg").textContent = e.message; }
});
$("#v-pl-new").addEventListener("click", () => {
  const pl = vids.createPlaylist();
  if (pl) vids.openPlaylist(pl, false);
});
$("#v-pl-rename").addEventListener("click", () => vids.renamePlaylist());
$("#v-pl-delete").addEventListener("click", () => vids.deletePlaylist());
$("#v-pl-close").addEventListener("click", () => vids.closePlaylist());
$("#v-add-to").addEventListener("change", () => {
  const val = $("#v-add-to").value, v = vids.current;
  $("#v-add-to").value = "";
  if (!val || !v) return;
  if (val === "__new") { const pl = vids.createPlaylist(v.path); if (pl) { vids.fillAddTo(); vids.flash(`Created “${pl.name}”`); } return; }
  const pl = vids.playlists.find((x) => x.id === val);
  if (pl) vids.addToPlaylist(pl, v.path);
});
$("#v-autonext").checked = localStorage.getItem("cello-autonext") === "1";
$("#v-autonext").addEventListener("change", () => localStorage.setItem("cello-autonext", $("#v-autonext").checked ? "1" : ""));
$("#v-search").addEventListener("input", () => vids.render());
$("#v-sort").addEventListener("change", () => vids.render());
$("#v-change-dir").addEventListener("click", async () => {
  const dir = await chooseFolder({ title: `Choose the folder with your ${activeInstrument().name} videos`,
    current: vids.dir, button: $("#v-change-dir"), hint: $("#v-pick-hint") });
  if (!dir) return;
  try {
    await api.post("/api/videos-dir", { dir });
    vids.current = null;
    $("#v-detail").hidden = true;
    $("#v-empty").hidden = false;
    await vids.load();
  } catch (e) {
    alert(e.message);
  }
});
document.addEventListener("keydown", (e) => {
  if (e.code !== "Space" || $("#tab-videos").hidden || !vids.current) return;
  if (e.target.closest("input, select, textarea, button, video")) return;
  e.preventDefault();
  vids.video.paused ? vids.video.play() : vids.video.pause();
});
document.addEventListener("visibilitychange", () => { if (document.hidden) vids.save(true, true); });
window.addEventListener("pagehide", () => vids.save(true, true));
vids.applySpeed();


/* ======================================================= INSTRUMENTS === */
function activeInstrument() {
  return state.instruments.find((i) => i.id === state.activeInstrument) || state.instruments[0];
}

// Save everything that's in progress, then reload the page for the other
// instrument: every tab then starts cleanly from that instrument's own state.
async function leaveInstrument(action) {
  try { yt.saveNow(); } catch { /* ignore */ }
  vids.pause();
  play.pause();
  await practice.flush();
  await action();
  location.reload();
}

const instruments = {
  fill() {
    const sel = $("#instrument");
    sel.replaceChildren(
      ...state.instruments.map((i) => el("option", { value: i.id, textContent: i.name })),
      el("option", { value: "__add", textContent: "+ Add instrument…" }));
    sel.value = state.activeInstrument;
    document.title = `${activeInstrument().name} · Music Practice`;
  },
  async add() {
    const name = (prompt("Which instrument do you want to add? (e.g. Piano, Violin, Guitar)") || "").trim();
    if (!name) { this.fill(); return; }
    try {
      await leaveInstrument(() => api.post("/api/instruments", { action: "add", name }));
    } catch (e) { alert(e.message); this.fill(); }
  },
  async switchTo(id) {
    if (id === state.activeInstrument) return;
    await leaveInstrument(() => api.post("/api/instruments", { action: "switch", id }));
  },
  async rename(inst) {
    const name = (prompt("New name for " + inst.name + ":", inst.name) || "").trim();
    if (!name || name === inst.name) return;
    try {
      await api.post("/api/instruments", { action: "rename", id: inst.id, name });
      inst.name = name;
      this.fill();
      practiceView.render();
    } catch (e) { alert(e.message); }
  },
  async remove(inst) {
    if (!confirm(`Delete ${inst.name}? Its folders settings, playlists, saved positions and practice log ` +
      "are removed from the app. (Your files are not touched.)")) return;
    try {
      if (inst.id === state.activeInstrument) {
        await leaveInstrument(() => api.post("/api/instruments", { action: "delete", id: inst.id }));
      } else {
        await api.post("/api/instruments", { action: "delete", id: inst.id });
        state.instruments = state.instruments.filter((i) => i.id !== inst.id);
        this.fill();
        practiceView.render();
      }
    } catch (e) { alert(e.message); }
  },
};
$("#instrument").addEventListener("change", () => {
  const v = $("#instrument").value;
  if (v === "__add") instruments.add();
  else instruments.switchTo(v);
});

/* ========================================================== PRACTICE === */
function dayKey(d = new Date()) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
function fmtDuration(sec) {
  const m = Math.floor((sec || 0) / 60);
  if (m < 60) return m + " min";
  return Math.floor(m / 60) + " h" + (m % 60 ? " " + (m % 60) + " min" : "");
}

// Counts practice time for the current instrument: every second in which
// something is playing (score, local video, YouTube) or the timer is running.
const practice = {
  pending: 0,          // seconds not yet sent to the server
  day: dayKey(),
  today: 0,
  timerStart: null,    // when the timer was started (ms), if running
  lastFlush: Date.now(),

  init() {
    this.today = state.practiceLog?.[this.day] || 0;
    const t = Number(localStorage.getItem("practice-timer:" + state.activeInstrument));
    if (t) this.timerStart = t;   // keeps running through a reload
    this.show(false);
    setInterval(() => this.tick(), 1000);
  },

  mediaPlaying() {
    if (!play.audio.paused) return true;
    if (!vids.video.paused && !vids.video.ended) return true;
    try { return yt.ready && yt.player.getPlayerState() === YT.PlayerState.PLAYING; } catch { return false; }
  },

  tick() {
    const d = dayKey();
    if (d !== this.day) { this.flush(); this.day = d; this.today = 0; }
    const media = this.mediaPlaying();
    const counting = !!this.timerStart || media;
    if (counting) { this.pending++; this.today++; }
    this.show(counting);
    if (this.pending && Date.now() - this.lastFlush > 30000) this.flush();
  },

  show(counting) {
    $("#today-total").replaceChildren(
      ...(counting ? [el("span", { className: "tracking", title: "Counting practice time" }), " "] : []),
      fmtDuration(this.today));
    const btn = $("#timer-btn");
    if (this.timerStart) {
      btn.textContent = "⏸ " + fmtTime((Date.now() - this.timerStart) / 1000);
      btn.classList.add("running");
      btn.title = "Stop the practice timer";
    } else {
      btn.textContent = "▶ Start timer";
      btn.classList.remove("running");
      btn.title = "Time practice you do without the app (scales, études…)";
    }
  },

  toggleTimer() {
    const key = "practice-timer:" + state.activeInstrument;
    if (this.timerStart) { this.timerStart = null; localStorage.removeItem(key); this.flush(); }
    else { this.timerStart = Date.now(); localStorage.setItem(key, String(this.timerStart)); }
    this.show(this.mediaPlaying() || !!this.timerStart);
  },

  async flush(beacon = false) {
    const seconds = this.pending;
    if (!seconds) return;
    this.pending = 0;
    this.lastFlush = Date.now();
    const body = { seconds, date: this.day };
    if (beacon) {
      beacon("/api/practice", body);
      return;
    }
    try { await api.post("/api/practice", body); }
    catch { this.pending += seconds; }   // try again with the next flush
  },
};
$("#timer-btn").addEventListener("click", () => practice.toggleTimer());
document.addEventListener("visibilitychange", () => { if (document.hidden) practice.flush(true); });
window.addEventListener("pagehide", () => practice.flush(true));

const practiceView = {
  showTable: false,

  async render() {
    await practice.flush();
    let data;
    try { data = await api.get("/api/practice"); } catch (e) { return; }
    const me = data.instruments.find((i) => i.id === data.activeInstrument) || data.instruments[0];
    const log = me.practiceLog;
    $("#pr-title").textContent = `Practice log · ${me.name}`;
    const days = (n) => [...Array(n)].map((_, i) => { const d = new Date(); d.setDate(d.getDate() - i); return dayKey(d); });
    const sum = (lg, n) => days(n).reduce((t, k) => t + (lg[k] || 0), 0);
    $("#pr-today").textContent = fmtDuration(log[dayKey()] || 0);
    $("#pr-week").textContent = fmtDuration(sum(log, 7));
    $("#pr-month").textContent = fmtDuration(sum(log, 30));
    const st = this.streak(log);
    $("#pr-streak").textContent = st.days + (st.days === 1 ? " day" : " days");
    $("#pr-streak-sub").textContent = st.days && !st.includesToday ? "Practise today to keep it going" : st.days ? "Including today" : "";
    this.chart(log);
    this.instrumentsTable(data);
    if (!$("#pr-add-date").value) $("#pr-add-date").value = dayKey();
  },

  // consecutive days with at least a minute of practice, ending today
  // (or yesterday, if today has none yet)
  streak(log) {
    const d = new Date();
    const practised = (k) => (log[k] || 0) >= 60;
    const includesToday = practised(dayKey(d));
    if (!includesToday) d.setDate(d.getDate() - 1);
    let n = 0;
    while (practised(dayKey(d))) { n++; d.setDate(d.getDate() - 1); }
    return { days: n, includesToday };
  },

  chart(log) {
    const N = 28;
    const items = [...Array(N)].map((_, i) => {
      const d = new Date(); d.setDate(d.getDate() - (N - 1 - i));
      return { date: d, key: dayKey(d), min: (log[dayKey(d)] || 0) / 60 };
    });
    const max = Math.max(...items.map((x) => x.min), 1);
    const step = [5, 10, 15, 30, 60, 120].find((s) => max / s <= 4) || 240;
    const top = Math.ceil(max / step) * step;
    const wrap = $("#pr-chart");
    wrap.setAttribute("aria-label", `Minutes practised per day over the last ${N} days`);
    const yaxis = el("div", { className: "yaxis" });
    const plot = el("div", { className: "plot" });
    for (let v = 0; v <= top; v += step) {
      const pct = 100 - (v / top) * 100;
      yaxis.append(Object.assign(el("span", { textContent: String(v) }), { style: `top:${pct}%` }));
      if (v > 0) plot.append(Object.assign(el("div", { className: "grid" }), { style: `top:${pct}%` }));
    }
    const bars = el("div", { className: "bars" });
    const today = dayKey();
    items.forEach((it, i) => {
      const slot = el("div", { className: "slot" + (it.key === today ? " today" : "") });
      const bar = el("div", { className: "bar" });
      bar.style.height = (it.min / top * 100) + "%";
      slot.append(bar);
      const label = it.date.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });
      if (it.key === today || i % 7 === 0) {
        slot.append(el("span", { className: "xlab",
          textContent: it.key === today ? "Today" : it.date.toLocaleDateString([], { day: "numeric", month: "short" }) }));
      }
      slot.addEventListener("mousemove", (e) => this.tip(e, `${label} · ${Math.round(it.min)} min`));
      slot.addEventListener("mouseleave", () => this.tip(null));
      bars.append(slot);
    });
    plot.append(bars);
    wrap.replaceChildren(yaxis, plot);
    wrap.parentElement.classList.add("chart-wrap");
    // the same numbers as a table (accessible alternative)
    const rows = items.slice().reverse().map((it) => el("tr", {},
      el("td", { textContent: it.date.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" }) }),
      el("td", { className: "num", textContent: Math.round(it.min) + " min" })));
    $("#pr-table").replaceChildren(el("tr", {}, el("th", { textContent: "Day" }), el("th", { className: "num", textContent: "Practised" })), ...rows);
    $("#pr-chart").hidden = this.showTable;
    $("#pr-table").hidden = !this.showTable;
    $("#pr-table-toggle").textContent = this.showTable ? "Show as chart" : "Show as table";
  },

  dayName(key) {
    if (!key) return "Not yet";
    const y = new Date(); y.setDate(y.getDate() - 1);
    if (key === dayKey()) return "Today";
    if (key === dayKey(y)) return "Yesterday";
    return new Date(key + "T12:00").toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });
  },

  tip(e, text) {
    let t = document.querySelector(".tip");
    if (!e) { t?.remove(); return; }
    if (!t) { t = el("div", { className: "tip" }); document.body.append(t); }
    t.textContent = text;
    t.style.left = Math.min(e.clientX + 12, innerWidth - t.offsetWidth - 8) + "px";
    t.style.top = e.clientY - 34 + "px";
  },

  instrumentsTable(data) {
    const days7 = [...Array(7)].map((_, i) => { const d = new Date(); d.setDate(d.getDate() - i); return dayKey(d); });
    const head = el("tr", {}, ...["Instrument", "Today", "Last 7 days", "All time", "Last practised", ""].map((h, i) =>
      el("th", { className: i >= 1 && i <= 3 ? "num" : "", textContent: h })));
    const rows = data.instruments.map((inst) => {
      const lg = inst.practiceLog;
      const last = Object.keys(lg).filter((k) => lg[k] > 0).sort().pop();
      const total = Object.values(lg).reduce((a, b) => a + b, 0);
      const ops = el("td", { className: "row-ops" });
      const mk = (txt, fn, cls = "") => { const b = el("button", { textContent: txt, className: cls }); b.addEventListener("click", fn); ops.append(b); };
      const full = state.instruments.find((i) => i.id === inst.id) || inst;
      if (inst.id !== data.activeInstrument) mk("Switch to", () => instruments.switchTo(inst.id));
      mk("Rename", () => instruments.rename(full));
      if (data.instruments.length > 1) mk("Delete", () => instruments.remove(full), "del");
      return el("tr", { className: inst.id === data.activeInstrument ? "active" : "" },
        el("td", { textContent: inst.name }),
        el("td", { className: "num", textContent: fmtDuration(lg[dayKey()] || 0) }),
        el("td", { className: "num", textContent: fmtDuration(days7.reduce((t, k) => t + (lg[k] || 0), 0)) }),
        el("td", { className: "num", textContent: fmtDuration(total) }),
        el("td", { textContent: this.dayName(last) }),
        ops);
    });
    $("#pr-instruments").replaceChildren(head, ...rows);
  },
};
$("#pr-table-toggle").addEventListener("click", () => { practiceView.showTable = !practiceView.showTable; practiceView.render(); });
$("#inst-add").addEventListener("click", () => instruments.add());
$("#pr-add").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const minutes = Number($("#pr-add-min").value), date = $("#pr-add-date").value;
  if (!minutes || !date) return;
  try {
    await api.post("/api/practice", { seconds: minutes * 60, date });
    if (date === practice.day) practice.today = Math.max(0, practice.today + minutes * 60);
    $("#pr-add-msg").textContent = `${minutes > 0 ? "Added" : "Removed"} ${Math.abs(minutes)} min for ${activeInstrument().name}.`;
    $("#pr-add-msg").className = "status ok";
    practice.show(false);
    practiceView.render();
  } catch (e) {
    $("#pr-add-msg").textContent = e.message;
    $("#pr-add-msg").className = "status err";
  }
});


/* ====================================================== FOLDER PICKER === */
// Asks the server to show the computer's own "choose a folder" window (the
// browser itself can't tell a web page where a folder is on disk). If there is
// no such window, falls back to a folder browser inside the page.
async function chooseFolder({ title, current, button, hint }) {
  const label = button.textContent;
  button.disabled = true;
  button.textContent = "Choosing…";
  hint.hidden = false;
  hint.textContent = "A folder window has opened. If you can't see it, it may be behind this browser window.";
  try {
    const r = await api.post("/api/pick-folder", { title, start: current || "" });
    if (r.path) return r.path;
    if (r.cancelled) return null;
    return await folderDialog.open(title, current);   // unavailable: use the in-app browser
  } catch (e) {
    return await folderDialog.open(title, current);
  } finally {
    button.disabled = false;
    button.textContent = label;
    hint.hidden = true;
  }
}

const folderDialog = {
  dlg: $("#folder-dialog"),
  path: "",
  data: null,

  open(title, start) {
    $("#fd-title").textContent = title;
    this.go(start || "");
    this.dlg.showModal();
    return new Promise((resolve) => {
      this.resolve = resolve;
      this.dlg.addEventListener("close", () => {
        const v = this.dlg.returnValue === "choose" ? this.path : null;
        this.dlg.returnValue = "";
        resolve(v);
      }, { once: true });
    });
  },

  async go(path) {
    $("#fd-error").hidden = true;
    try {
      const d = await api.get("/api/browse?path=" + encodeURIComponent(path));
      this.data = d;
      this.path = d.path;
      $("#fd-input").value = d.path;
      $("#fd-up").disabled = !d.parent;
      $("#fd-roots").replaceChildren(...d.roots.map((r) => {
        const b = el("button", { type: "button", className: "btn small", textContent: r });
        b.addEventListener("click", () => this.go(r));
        return b;
      }));
      const list = $("#fd-list");
      list.replaceChildren(...(d.dirs.length ? d.dirs.map((name) => {
        const li = el("li", { textContent: name, tabIndex: 0 });
        const sep = d.path.endsWith("/") || d.path.endsWith("\\") ? "" : (d.path.includes("\\") && !d.path.includes("/") ? "\\" : "/");
        const into = () => this.go(d.path + sep + name);
        li.addEventListener("click", into);
        li.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); into(); } });
        return li;
      }) : [el("li", { className: "empty", textContent: "No folders inside this one." })]));
      list.scrollTop = 0;
    } catch (e) {
      $("#fd-error").textContent = e.message;
      $("#fd-error").hidden = false;
    }
  },
};
$("#fd-up").addEventListener("click", () => folderDialog.data?.parent && folderDialog.go(folderDialog.data.parent));
$("#fd-home").addEventListener("click", () => folderDialog.go(folderDialog.data?.home || ""));
$("#fd-go").addEventListener("click", () => folderDialog.go($("#fd-input").value.trim()));
$("#fd-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter") { e.preventDefault(); folderDialog.go($("#fd-input").value.trim()); }
});
$("#fd-choose").addEventListener("click", () => folderDialog.dlg.close("choose"));

/* ------------------------------------------------------------ start --- */
(async function init() {
  state = await api.get("/api/state");
  instruments.fill();
  practice.init();
  $("#musescore-note").textContent = state.musescoreFound ? "" :
    "MuseScore wasn't found on this computer, so files will open in your default app and in-app previews are only available for PDFs.";
  if (state.musescoreLabel) $("#musescore-note").textContent = "Using " + state.musescoreLabel;
  $("#score-sort").value = localStorage.getItem("cello-sort") || "name";
  const active = state.playlists.find((p) => p.id === state.activePlaylist) || null;
  if (yt.current) { $("#yt-title").textContent = yt.current.name; yt.updateResumeText(); }
  yt.renderList();
  if (active) yt.select(active);
  yt.updateLoopInfo();
  yt.applySpeedButtons();
  showTab(localStorage.getItem("cello-tab") || "scores");
  await scores.load();
})();
