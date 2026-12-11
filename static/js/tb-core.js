/* ==========================================================================
   TeamBid core client: WebSocket with reconnect + heartbeat + clock sync,
   HTTP fallback, CSRF-safe API calls, sounds, effects, shared renderers.
   The server is authoritative for everything – this file only renders.
   ========================================================================== */
(function (global) {
  "use strict";
  const TB = {};

  /* ------------------------------------------------------------ utils */
  TB.esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  TB.$ = (sel, root = document) => root.querySelector(sel);
  TB.$$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  TB.store = {
    get(k, d) { try { const v = localStorage.getItem("tb:" + k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem("tb:" + k, JSON.stringify(v)); } catch (e) { /* storage unavailable */ } },
  };
  TB.reduceMotion = () => TB.store.get("reduceMotion", window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  TB.avatar = (photo, initials, size, cls = "") => photo
    ? `<img src="${TB.esc(photo)}" alt="" class="tb-avatar ${cls}" style="width:${size}px;height:${size}px" loading="lazy">`
    : `<span class="tb-avatar tb-avatar--initials ${cls}" style="width:${size}px;height:${size}px;font-size:${Math.max(10, Math.round(size * .38))}px">${TB.esc(initials || "?")}</span>`;
  TB.fmtClock = (ms) => new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  TB.uid = () => (crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(36) + Math.random().toString(36).slice(2));

  /* ------------------------------------------------------------ http */
  TB.csrf = () => (document.cookie.match(/(?:^|; )csrftoken=([^;]+)/) || [])[1] || (TB.$("[name=csrfmiddlewaretoken]") || {}).value || "";
  TB.api = async (url, data = {}, method = "POST") => {
    try {
      const res = await fetch(url, {
        method, credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRFToken": decodeURIComponent(TB.csrf()), Accept: "application/json" },
        body: method === "GET" ? undefined : JSON.stringify(data),
      });
      let json = {};
      try { json = await res.json(); } catch (e) { json = { ok: false, error: `Server error (${res.status})` }; }
      if (!res.ok && json.ok === undefined) json.ok = false;
      return json;
    } catch (e) {
      return { ok: false, error: "Network error – check your connection." };
    }
  };

  /* ------------------------------------------------------------ toasts */
  TB.toast = (msg, kind = "info", ms = 3200) => {
    let box = TB.$(".tb-toasts");
    if (!box) { box = document.createElement("div"); box.className = "tb-toasts"; document.body.appendChild(box); }
    const el = document.createElement("div");
    el.className = `tb-toast ${kind}`;
    el.setAttribute("role", "status");
    const icon = { ok: "check-circle-fill", err: "exclamation-octagon-fill", info: "info-circle-fill" }[kind] || "info-circle-fill";
    el.innerHTML = `<i class="bi bi-${icon}"></i><div>${TB.esc(msg)}</div>`;
    box.appendChild(el);
    setTimeout(() => { el.style.transition = "opacity .3s"; el.style.opacity = "0"; setTimeout(() => el.remove(), 320); }, ms);
  };

  /* ------------------------------------------------------------ sound (WebAudio, no asset files) */
  const Sound = { ctx: null, enabled: TB.store.get("sound", true) };
  Sound.ensure = () => {
    if (!Sound.ctx) { const C = window.AudioContext || window.webkitAudioContext; if (C) Sound.ctx = new C(); }
    if (Sound.ctx && Sound.ctx.state === "suspended") Sound.ctx.resume();
    return Sound.ctx;
  };
  Sound.tone = (freq, dur, type = "sine", gain = .12, delay = 0) => {
    const ctx = Sound.ensure(); if (!ctx) return;
    const t = ctx.currentTime + delay, o = ctx.createOscillator(), g = ctx.createGain();
    o.type = type; o.frequency.setValueAtTime(freq, t);
    g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(gain, t + .01); g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    o.connect(g).connect(ctx.destination); o.start(t); o.stop(t + dur + .05);
  };
  Sound.noise = (dur = .15, gain = .25) => {
    const ctx = Sound.ensure(); if (!ctx) return;
    const buf = ctx.createBuffer(1, ctx.sampleRate * dur, ctx.sampleRate), d = buf.getChannelData(0);
    for (let i = 0; i < d.length; i++) d[i] = (Math.random() * 2 - 1) * Math.pow(1 - i / d.length, 3);
    const s = ctx.createBufferSource(), g = ctx.createGain(); g.gain.value = gain; s.buffer = buf; s.connect(g).connect(ctx.destination); s.start();
  };
  Sound.play = (name) => {
    if (!Sound.enabled) return;
    try {
      switch (name) {
        case "bid": Sound.tone(880, .09, "triangle", .1); Sound.tone(1320, .12, "triangle", .08, .06); break;
        case "outbid": Sound.tone(330, .18, "sawtooth", .06); Sound.tone(247, .22, "sawtooth", .05, .12); break;
        case "tick": Sound.tone(1000, .05, "square", .04); break;
        case "once": Sound.tone(660, .15, "triangle", .1); break;
        case "twice": Sound.tone(660, .12, "triangle", .1); Sound.tone(660, .12, "triangle", .1, .18); break;
        case "sold": Sound.noise(.12, .35); Sound.tone(110, .35, "sine", .35); [523, 659, 784, 1047].forEach((f, i) => Sound.tone(f, .25, "triangle", .08, .15 + i * .08)); break;
        case "unsold": Sound.tone(392, .2, "sine", .08); Sound.tone(311, .35, "sine", .08, .18); break;
        case "premium": [784, 988, 1175, 1568, 1976].forEach((f, i) => Sound.tone(f, .5, "sine", .07, i * .09)); break;
        case "reveal": for (let i = 0; i < 10; i++) Sound.tone(500 + i * 60, .05, "square", .03, i * .08); break;
        case "fanfare": [523, 659, 784, 1047, 784, 1047, 1319].forEach((f, i) => Sound.tone(f, .3, "triangle", .09, i * .14)); break;
      }
    } catch (e) { /* audio blocked */ }
  };
  Sound.toggle = () => { Sound.enabled = !Sound.enabled; TB.store.set("sound", Sound.enabled); if (Sound.enabled) Sound.ensure(); return Sound.enabled; };
  document.addEventListener("pointerdown", () => Sound.enabled && Sound.ensure(), { once: true });
  TB.Sound = Sound;

  /* ------------------------------------------------------------ effects */
  TB.confetti = (opts = {}) => {
    if (TB.reduceMotion() || typeof window.confetti !== "function") return;
    const colors = opts.colors || ["#2f7bff", "#e11d48", "#10b981", "#f5c542", "#ffffff"];
    const end = Date.now() + (opts.duration || 1600);
    (function frame() {
      window.confetti({ particleCount: 6, angle: 60, spread: 70, origin: { x: 0, y: .7 }, colors });
      window.confetti({ particleCount: 6, angle: 120, spread: 70, origin: { x: 1, y: .7 }, colors });
      if (Date.now() < end) requestAnimationFrame(frame);
    })();
    if (opts.burst !== false) window.confetti({ particleCount: 140, spread: 100, origin: { y: .55 }, colors, scalar: 1.1 });
  };
  TB.countTo = (el, to, ms = 500) => {
    if (!el) return;
    const from = parseInt(el.dataset.v || el.textContent, 10) || 0;
    el.dataset.v = to;
    if (TB.reduceMotion() || from === to) { el.textContent = to; return; }
    const t0 = performance.now();
    const step = (t) => { const p = Math.min(1, (t - t0) / ms), e = 1 - Math.pow(1 - p, 3); el.textContent = Math.round(from + (to - from) * e); if (p < 1) requestAnimationFrame(step); };
    requestAnimationFrame(step);
  };
  TB.retrigger = (el, cls) => { if (!el) return; el.classList.remove(cls); void el.offsetWidth; el.classList.add(cls); };
  TB.overlay = (id, ms) => {
    const el = document.getElementById(id); if (!el) return;
    el.classList.add("show");
    clearTimeout(el._t);
    if (ms) el._t = setTimeout(() => el.classList.remove("show"), ms);
  };
  TB.hideOverlay = (id) => { const el = document.getElementById(id); if (el) el.classList.remove("show"); };

  /* ------------------------------------------------------------ countdown ring */
  TB.Timer = class {
    constructor(root, onCall) {
      this.root = root; this.onCall = onCall; this.lot = null; this.last = null;
      this.prog = root.querySelector(".prog"); this.label = root.querySelector(".val b"); this.sub = root.querySelector(".val span");
      const r = this.prog ? this.prog.r.baseVal.value : 54; this.circ = 2 * Math.PI * r;
      if (this.prog) { this.prog.style.strokeDasharray = this.circ; }
      const loop = () => { this.render(); requestAnimationFrame(loop); };
      requestAnimationFrame(loop);
    }
    set(lot, clock, settings) { this.lot = lot; this.clock = clock; this.settings = settings || {}; }
    remaining() {
      const lot = this.lot; if (!lot) return 0;
      if (lot.status === "open" && lot.closes_at) return Math.max(0, lot.closes_at - this.clock.now());
      if (lot.status === "paused") return lot.remaining_ms || 0;
      return 0;
    }
    render() {
      const lot = this.lot;
      const rem = this.remaining();
      const dur = (lot && lot.duration_ms) || 15000;
      const frac = lot && (lot.status === "open" || lot.status === "paused") ? Math.min(1, rem / dur) : (lot && lot.status === "ready" ? 1 : 0);
      if (this.prog) this.prog.style.strokeDashoffset = this.circ * (1 - frac);
      const secs = Math.ceil(rem / 1000);
      let text = "–", sub = "seconds";
      if (lot) {
        if (lot.status === "open") text = secs;
        else if (lot.status === "paused") { text = secs; sub = "paused"; }
        else if (lot.status === "ready") { text = (this.settings.countdown || 15); sub = "ready"; }
        else { text = "0"; sub = "closed"; }
      }
      if (this.label && this.label.textContent !== String(text)) {
        this.label.textContent = text;
        if (lot && lot.status === "open" && secs <= 3 && secs > 0) Sound.play("tick");
      }
      if (this.sub && this.sub.textContent !== sub) this.sub.textContent = sub;
      const s = this.settings;
      this.root.classList.toggle("warn", !!lot && lot.status === "open" && secs <= (s.going_once_at || 6) && secs > (s.going_twice_at || 3));
      this.root.classList.toggle("danger", !!lot && lot.status === "open" && secs <= (s.going_twice_at || 3));
    }
  };

  /* ------------------------------------------------------------ server clock */
  TB.Clock = class {
    constructor() { this.offset = 0; this.samples = []; }
    now() { return Date.now() + this.offset; }
    observe(serverTime, sentAt) {
      if (!serverTime) return;
      const recv = Date.now();
      const rtt = sentAt ? recv - sentAt : 0;
      const est = serverTime + rtt / 2 - recv;
      this.samples.push({ est, rtt });
      this.samples = this.samples.slice(-8);
      const best = this.samples.slice().sort((a, b) => a.rtt - b.rtt)[0];
      this.offset = best.est;
    }
  };

  /* ------------------------------------------------------------ socket */
  TB.AuctionSocket = class {
    constructor(eventId, handlers = {}) {
      this.eventId = eventId; this.h = handlers; this.clock = new TB.Clock();
      this.version = -1; this.attempt = 0; this.pending = {}; this.status = "connecting";
      this.stateUrl = handlers.stateUrl || `/api/live/${eventId}/state/`;
      this.connect();
      document.addEventListener("visibilitychange", () => { if (!document.hidden) this.resync(); });
      window.addEventListener("online", () => this.reconnectNow());
    }
    setStatus(s) { this.status = s; this.h.onStatus && this.h.onStatus(s); }
    connect() {
      clearTimeout(this.retryT);
      const proto = location.protocol === "https:" ? "wss" : "ws";
      let ws;
      try { ws = new WebSocket(`${proto}://${location.host}/ws/auction/${this.eventId}/`); } catch (e) { return this.scheduleRetry(); }
      this.ws = ws;
      this.setStatus(this.attempt ? "reconnecting" : "connecting");
      ws.onopen = () => { this.attempt = 0; this.setStatus("online"); this.stopPolling(); this.startHeartbeat(); this.ping(); };
      ws.onmessage = (ev) => { let m; try { m = JSON.parse(ev.data); } catch (e) { return; } this.handle(m); };
      ws.onclose = (ev) => {
        this.stopHeartbeat();
        if (ev.code === 4403) { this.setStatus("offline"); this.h.onDenied && this.h.onDenied(); return; }
        this.scheduleRetry();
      };
      ws.onerror = () => { try { ws.close(); } catch (e) { /* ignore */ } };
    }
    scheduleRetry() {
      this.setStatus("reconnecting");
      this.startPolling();
      const delay = Math.min(15000, 800 * Math.pow(2, this.attempt++)) + Math.random() * 600;
      this.retryT = setTimeout(() => this.connect(), delay);
    }
    reconnectNow() { if (!this.ws || this.ws.readyState > 1) { this.attempt = 0; this.connect(); } }
    startHeartbeat() {
      this.stopHeartbeat();
      this.lastPong = Date.now();
      this.hb = setInterval(() => {
        if (Date.now() - this.lastPong > 25000) { try { this.ws.close(); } catch (e) { /* ignore */ } return; }
        this.ping();
      }, 8000);
    }
    stopHeartbeat() { clearInterval(this.hb); }
    ping() { this.send({ type: "ping", t: Date.now() }); }
    startPolling() { if (this.pollT) return; this.pollT = setInterval(() => this.fetchState(), 3000); this.fetchState(); }
    stopPolling() { clearInterval(this.pollT); this.pollT = null; }
    resync() { if (this.ws && this.ws.readyState === 1) this.send({ type: "sync" }); else this.fetchState(); }
    async fetchState() {
      const sentAt = Date.now();
      const r = await TB.api(this.stateUrl, {}, "GET");
      if (r && r.ok) { this.clock.observe(r.state.server_time, sentAt); this.deliver({ type: "sync", state: r.state, captain: r.captain, admin: r.admin, role: r.role, data: {} }); }
    }
    send(obj) { if (this.ws && this.ws.readyState === 1) { this.ws.send(JSON.stringify(obj)); return true; } return false; }
    request(obj, timeout = 6000) {
      return new Promise((resolve) => {
        const ref = TB.uid(); obj.ref = ref;
        if (!this.send(obj)) return resolve(null);
        const t = setTimeout(() => { delete this.pending[ref]; resolve(null); }, timeout);
        this.pending[ref] = (m) => { clearTimeout(t); resolve(m); };
      });
    }
    handle(m) {
      if (m.type === "pong") { this.lastPong = Date.now(); this.clock.observe(m.server_time, m.t); return; }
      if (m.ref && this.pending[m.ref]) { this.pending[m.ref](m); delete this.pending[m.ref]; return; }
      if (m.state) {
        if (!this.clock.samples.length) this.clock.observe(m.state.server_time, 0);
        this.deliver(m);
      }
    }
    deliver(m) {
      const v = m.state.version;
      const isEvent = m.type && !["sync", "hello"].includes(m.type);
      if (v < this.version) return;            // stale snapshot
      if (v === this.version && !isEvent && !m.captain && !m.admin) return;
      this.version = v;
      this.h.onState && this.h.onState(m.state, m);
    }
  };

  /* ------------------------------------------------------------ misc UI helpers */
  TB.connPill = (el, status) => {
    if (!el) return;
    el.className = "tb-conn " + (status === "online" ? "online" : status === "offline" ? "offline" : "reconnecting");
    el.textContent = status === "online" ? "Live" : status === "offline" ? "Offline" : "Reconnecting…";
  };
  TB.fullscreen = () => {
    if (!document.fullscreenElement) document.documentElement.requestFullscreen && document.documentElement.requestFullscreen();
    else document.exitFullscreen && document.exitFullscreen();
  };
  TB.teamMap = (state) => Object.fromEntries((state.teams || []).map((t) => [t.id, t]));

  global.TB = TB;
})(window);
