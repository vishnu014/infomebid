/* ==========================================================================
   Live screen – renders server snapshots; celebrations are triggered only by
   server events (never on reconnect), so a refresh never replays animations.
   ========================================================================== */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const esc = TB.esc;
  const eventId = $("live").dataset.event;
  let S = null, lastOnScreen = null, reduce = TB.store.get("reduceMotion", false), overlayBusyUntil = 0;
  document.body.classList.toggle("reduce-motion", reduce);

  const paintSound = () => ($("soundBtn").innerHTML = `<i class="bi bi-volume-${TB.Sound.enabled ? "up" : "mute"}-fill"></i>`);
  $("soundBtn").onclick = () => { TB.Sound.toggle(); paintSound(); };
  $("motionBtn").onclick = () => { reduce = !reduce; TB.store.set("reduceMotion", reduce); document.body.classList.toggle("reduce-motion", reduce); };
  $("fsBtn").onclick = TB.fullscreen;
  document.addEventListener("keydown", (e) => { if (e.key === "f") TB.fullscreen(); if (e.key === "m") $("soundBtn").click(); });
  paintSound();

  new TB.AuctionSocket(eventId, {
    onStatus: (s) => TB.connPill($("conn"), s),
    onState: (s, msg) => {
      const first = !S; S = s;
      const delay = Math.max(0, overlayBusyUntil - Date.now());
      if (!first) celebrate(msg.type, msg.data || {}, s);
      // keep the stage under an overlay until the celebration finishes
      setTimeout(() => { if (S === s) render(s); }, msg.type === "member_shown" && msg.data.random && !reduce ? 1900 : Math.min(delay, 300));
    },
  });

  /* ---------------- render */
  function render(s) {
    const ev = s.event;
    $("eventName").textContent = ev.name;
    const pill = $("stagePill");
    pill.className = "stage-pill " + ev.stage;
    pill.textContent = { ready: "Starting soon", main: "Live · Main round", premium: "Live · Premium round", done: "All members placed", final: "Final teams" }[ev.stage];
    $("progTxt").textContent = `${s.counts.sold} / ${s.counts.total}`;
    $("progBar").style.width = s.counts.pct + "%";
    TB.countTo($("cSold"), s.counts.sold); TB.countTo($("cPool"), s.counts.pool); TB.countTo($("cPrem"), s.counts.premium);
    renderSpot(s); renderTeams(s); renderPremium(s); renderFinal(s);
    fitAll();
  }

  /* ---------------- fit to any screen size
     Shrinks (or grows) the text/avatars of a box until its content fits without
     scrolling. Everything inside is sized in em, so one font-size scales it all. */
  function overflows(el) { return el.scrollHeight > el.clientHeight + 1 || el.scrollWidth > el.clientWidth + 1; }
  function fitBox(el, min, max) {
    if (!el || !el.clientHeight) return;
    let lo = min, hi = max;
    for (let i = 0; i < 9; i++) {
      const mid = (lo + hi) / 2;
      el.style.fontSize = mid + "px";
      if (overflows(el)) hi = mid; else lo = mid;
    }
    el.style.fontSize = lo + "px";
  }
  /* Try several column counts; take the fewest columns whose faces are nearly as big
     as the best option (fewer columns = wider cells = full names stay readable). */
  function fitColumns(el, prop, options, min, maxFor) {
    const results = [];
    for (const cols of options) {
      el.style.setProperty(prop, cols);
      fitBox(el, min, maxFor(cols));
      results.push({ cols, size: parseFloat(el.style.fontSize) });
    }
    const best = Math.max(...results.map((r) => r.size));
    const pick = results.find((r) => r.size >= best * 0.82) || results[0];
    el.style.setProperty(prop, pick.cols);
    fitBox(el, min, pick.size + 0.01);
  }
  /* All teams share one column count and one size, so the final screen looks even.
     Faces are limited to ~55% of their cell width so there is always breathing room. */
  function fitFinal() {
    const grids = TB.$$(".f-grid");
    if (!grids.length) return;
    const most = Math.max(...grids.map((g) => g.children.length), 1);
    const AV = 1.25 * 3;  // avatar width in grid-font units (see .f-grid .m .tb-avatar)
    const options = [3, 4, 5].filter((c) => c <= Math.max(3, most));
    const results = options.map((cols) => {
      let size = 99;
      grids.forEach((g) => {
        g.style.setProperty("--cols", cols);
        const cell = (g.clientWidth * 0.9) / cols;
        fitBox(g, 6, Math.min(40, (cell * 0.55) / AV));
        size = Math.min(size, parseFloat(g.style.fontSize));
      });
      return { cols, size };
    });
    const best = Math.max(...results.map((r) => r.size));
    const pick = results.find((r) => r.size >= best * 0.88) || results[0];
    const size = pick.size * 0.97;  // a little slack so nothing touches the bottom edge
    grids.forEach((g) => { g.style.setProperty("--cols", pick.cols); g.style.fontSize = size + "px"; });
  }
  function fitAll() {
    if (window.innerWidth <= 900) {  // phones: let the page scroll naturally
      TB.$$(".roster, .f-grid").forEach((el) => { el.style.fontSize = ""; el.style.removeProperty("--cols"); el.style.removeProperty("--rcols"); });
      return;
    }
    const rmax = Math.max(14, Math.min(34, window.innerWidth / 92));
    TB.$$(".roster").forEach((r) => fitColumns(r, "--rcols", [1, 2], 6, () => rmax));
    if ($("final").classList.contains("show")) fitFinal();
  }
  let fitT;
  window.addEventListener("resize", () => { clearTimeout(fitT); fitT = setTimeout(fitAll, 120); });
  document.addEventListener("fullscreenchange", () => setTimeout(fitAll, 150));
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(fitAll);

  function renderSpot(s) {
    const card = $("spotCard"), m = s.on_screen;
    const changed = (m && m.id) !== lastOnScreen; lastOnScreen = m && m.id;
    card.classList.toggle("prem", !!m && m.status === "premium");
    if (!m) {
      card.classList.remove("reveal");
      const txt = { ready: ["Get ready!", "The auction is about to begin"], premium: ["Premium round", "Premium members are auctioned again"],
        done: ["Every member is placed", "Final teams coming up…"], final: ["Final teams", ""] }[s.event.stage] || ["Next member coming up", "Captains, get ready to call your price"];
      card.innerHTML = `<img class="idle-logo" src="/static/img/logo.svg" alt=""><div class="eyebrow mb-2">${esc(txt[1])}</div><div class="spot-name" style="font-size:2.6em">${esc(txt[0])}</div>`;
      return;
    }
    const prem = m.status === "premium";
    card.innerHTML = `
      <div class="eyebrow mb-3" style="${prem ? "color:#ffe08a" : ""}">${prem ? "⭐ Premium round – call the final price" : "Now on the block"}</div>
      <div class="spot"><div class="ring"></div><div class="photo">${m.photo ? `<img src="${esc(m.photo)}" alt="">` : `<span class="ini">${esc(m.initials)}</span>`}</div>
        <div class="num-badge">#${esc(m.number || m.code)}</div></div>
      <div class="spot-name">${esc(m.name)}</div>
      <div class="chips"><span class="chip"><i class="bi bi-hash"></i>${esc(m.code)}</span>${m.category ? `<span class="chip"><i class="bi bi-diagram-2"></i>${esc(m.category)}</span>` : ""}
        ${m.skill ? `<span class="chip"><i class="bi bi-lightning-charge"></i>${esc(m.skill)}</span>` : ""}${prem ? `<span class="chip gold"><i class="bi bi-gem"></i>Agreed ${m.premium_price} in main round</span>` : ""}</div>
      ${m.description ? `<div class="muted mt-3" style="max-width:28em">${esc(m.description)}</div>` : ""}
      <div class="ask"><i class="bi bi-megaphone-fill"></i> Captains, what's your price?</div>`;
    if (changed) TB.retrigger(card, "reveal");
  }

  function renderTeams(s) {
    const box = $("teams");
    box.style.setProperty("--n", s.teams.length);
    box.innerHTML = s.teams.map((t) => {
      const cap = t.captain_photo ? `<img src="${esc(t.captain_photo)}" class="tb-avatar" alt="">` : `<span class="tb-avatar tb-avatar--initials">${esc(t.captain_initials)}</span>`;
      const items = t.roster.map((r) => `<div class="r-item ${r.is_premium ? "prem" : ""}" title="${esc(r.name)}">${TB.avatar(r.photo, r.initials, 34)}<span class="rn">${r.is_premium ? "⭐ " : ""}${esc(r.name)}</span><span class="rp">${r.shuffled ? '<i class="bi bi-shuffle"></i>' : r.price}</span></div>`);
      for (let i = 0; i < Math.min(t.slots_left, 40); i++) items.push(`<div class="r-item slot">open slot</div>`);
      return `<div class="t-col glass" data-team="${t.id}" style="--c:${t.color}">
        <div class="t-head">
          <div class="t-name"><img class="tb-logo" src="${esc(t.logo)}" alt=""><div style="min-width:0"><b class="text-truncate">${esc(t.name)}</b>
            <small>${cap}<span class="text-truncate">${esc(t.captain || "Captain")}</span></small></div></div>
          <div class="t-pts"><div class="big num">${t.available}<small>pts left</small></div>
            <div class="side">Spent <b>${t.spent}</b><br>Squad <b>${t.size}</b>/<b>${t.capacity + 1}</b></div></div>
          <div class="t-bar"><span style="width:${t.initial ? (100 * t.spent / t.initial) : 0}%"></span></div>
        </div>
        <div class="roster">${items.join("")}</div></div>`;
    }).join("");
  }

  function renderPremium(s) {
    const on = s.on_screen && s.on_screen.id;
    $("premium").innerHTML = s.premium.map((m) => `<div class="p-item ${m.id === on ? "on" : ""}">${TB.avatar(m.photo, m.initials, 40)}<b>${esc(m.name)}</b><span class="pp">${m.premium_price}</span></div>`).join("")
      || `<span class="p-empty">Members agreed at <b class="num" style="color:#ffe08a">${s.event.premium_threshold}+</b> points appear here and are auctioned again in the Premium round.</span>`;
  }

  function renderFinal(s) {
    const f = $("final");
    if (!s.event.published) { f.classList.remove("show"); f.dataset.v = ""; return; }
    const key = JSON.stringify(s.teams.map((t) => [t.id, t.roster.length, t.spent]));
    if (f.dataset.v === key && f.classList.contains("show")) return;
    f.dataset.v = key;
    const tag = (r) => r.shuffled ? (r.is_premium ? "⭐ Premium" : '<i class="bi bi-shuffle"></i>') : `${r.is_premium ? "⭐ " : ""}${r.price} ${r.price === 1 ? "pt" : "pts"}`;
    f.innerHTML = `<div class="final-hero"><div class="trophy"><i class="bi bi-trophy-fill"></i></div>
        <div class="txt"><div class="eyebrow">${esc(s.event.name)}</div><h1>The Final Teams</h1></div></div>
      <div class="final-teams" style="--n:${s.teams.length}">${s.teams.map((t) => `
        <div class="f-team glass" style="--c:${t.color}">
          <div class="hd"><img class="tb-logo" src="${esc(t.logo)}" alt="">
            <div class="tt"><b>${esc(t.name)}</b><div class="cap ${t.captain ? "" : "empty"}">${TB.avatar(t.captain_photo, t.captain_initials, 30)}<span>${esc(t.captain || "–")}</span><em>Captain</em></div></div></div>
          <div class="strip"><span><b>${t.size}</b>players</span><span><b>${t.spent}</b>spent</span><span><b>${t.available}</b>left</span></div>
          <div class="f-grid">
            ${t.roster.slice().sort((a, b) => (b.is_premium - a.is_premium) || ((b.price || 0) - (a.price || 0)) || a.name.localeCompare(b.name)).map((r) => `<div class="m ${r.is_premium ? "prem" : ""}">${TB.avatar(r.photo, r.initials, 60)}<div class="n">${esc(r.name)}</div><div class="p">${tag(r)}</div></div>`).join("")}
          </div></div>`).join("")}</div>`;
    if (!f.classList.contains("show")) { f.classList.add("show"); }
  }

  /* ---------------- celebrations */
  function celebrate(type, d, s) {
    const teams = TB.teamMap(s);
    if (type === "assigned") {
      const t = teams[d.team_id] || { color: "#22c55e", name: "", logo: "" }, m = d.member;
      const box = $("congrats");
      box.style.setProperty("--c", t.color);
      box.innerHTML = `<div class="burst">${m.photo ? `<img class="ph" src="${esc(m.photo)}" alt="">` : TB.avatar("", m.initials, 300)}<img class="logo-badge tb-logo" src="${esc(t.logo)}" alt=""></div>
        <h1>Congratulations!</h1><div class="who">${d.premium ? "⭐ " : ""}${esc(m.name)}</div>
        <div class="to">joins <b>${esc(t.name)}</b></div><div class="pts">${d.price} points</div>`;
      show("ovCongrats", 4200);
      TB.Sound.play("sold");
      TB.confetti({ colors: [t.color, "#ffffff", "#f5c542"], duration: 2200 });
      setTimeout(() => TB.retrigger(document.querySelector(`.t-col[data-team="${d.team_id}"]`), "flash"), 4300);
    } else if (type === "premium") {
      const m = d.member;
      $("goldCard").innerHTML = `<i class="bi bi-gem crown"></i>${m.photo ? `<img class="ph" src="${esc(m.photo)}" alt="">` : TB.avatar("", m.initials, 200)}
        <h2>${esc(m.name)}</h2><div class="gold-badge">Premium member</div>
        <div class="note">Agreed at <b class="num">${d.price}</b> points – will be auctioned again in the <b>Premium round</b></div>`;
      show("ovPremium", 4200);
      TB.Sound.play("premium");
      TB.confetti({ colors: ["#f5c542", "#ffe9a8", "#c8961a", "#ffffff"], duration: 1600 });
    } else if (type === "member_shown") {
      if (d.random && d.reveal && d.reveal.length && !reduce) shuffle(d.reveal, s.on_screen);
      else TB.Sound.play("tick");
    } else if (type === "shuffled") {
      playShuffle(d.placed || [], teams);
    } else if (type === "published") {
      TB.Sound.play("fanfare");
      setTimeout(() => TB.confetti({ duration: 4500 }), 300);
    }
  }
  function show(id, ms) {
    overlayBusyUntil = Date.now() + ms;
    TB.$$(".ov.show").forEach((o) => o.classList.remove("show"));
    TB.overlay(id, ms);
  }
  function playShuffle(placed, teams) {
    if (!placed.length) return;
    const step = reduce ? 0 : Math.max(90, Math.min(320, 9000 / placed.length));
    const total = step * placed.length + 2200;
    show("ovShuffle", total);
    TB.Sound.play("reveal");
    let i = 0;
    const card = $("shCard");
    const tick = () => {
      if (i >= placed.length) {
        $("shCount").textContent = `${placed.length} members placed`;
        TB.Sound.play("fanfare");
        TB.confetti({ colors: Object.values(teams).map((t) => t.color).concat(["#fff", "#f5c542"]), duration: 1800 });
        return;
      }
      const p = placed[i++], t = teams[p.team_id] || {};
      card.style.setProperty("--c", t.color || "#6d4aff");
      card.innerHTML = `${p.member.photo ? `<img class="tb-avatar" src="${esc(p.member.photo)}" alt="">` : TB.avatar("", p.member.initials, 170)}
        <div class="nm">${p.premium ? "⭐ " : ""}${esc(p.member.name)}</div><div class="to">→ ${esc(t.name || "")}</div>`;
      TB.retrigger(card, "pop");
      $("shCount").textContent = `${i} / ${placed.length}`;
      if (i % 3 === 0) TB.Sound.play("tick");
      step ? setTimeout(tick, step) : tick();
    };
    tick();
  }

  function shuffle(pool, final) {
    if (!final) return;
    const slot = $("revealSlot"), name = $("revealName"), box = $("revealBox");
    box.classList.remove("landed"); show("ovReveal", 2900); TB.Sound.play("reveal");
    const seq = pool.concat(pool).slice(0, 14); let i = 0;
    const tick = () => {
      if (i < seq.length) { const m = seq[i++]; slot.innerHTML = m.photo ? `<img src="${esc(m.photo)}" alt="">` : TB.avatar("", m.initials, 240); name.textContent = m.name; setTimeout(tick, 55 + i * 12); }
      else { slot.innerHTML = final.photo ? `<img src="${esc(final.photo)}" alt="">` : TB.avatar("", final.initials, 240); name.textContent = final.name; box.classList.add("landed"); TB.Sound.play("premium"); }
    };
    tick();
  }
})();
