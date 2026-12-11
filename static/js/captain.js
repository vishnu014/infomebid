/* ==========================================================================
   Captain mobile dashboard. Every number shown here comes from the server;
   bids are validated server-side. The UI only prevents obviously invalid or
   duplicate submissions for a smoother experience.
   ========================================================================== */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const root = $("cap");
  const eventId = root.dataset.event, myTeam = parseInt(root.dataset.team, 10);
  let state = null, me = null, busy = false, wasLeading = false, lastLotId = null;
  const timer = new TB.Timer($("timer"));

  const paintSound = () => ($("soundBtn").innerHTML = `<i class="bi bi-volume-${TB.Sound.enabled ? "up" : "mute"}-fill"></i>`);
  $("soundBtn").onclick = () => { TB.Sound.toggle(); paintSound(); };
  paintSound();

  const sock = new TB.AuctionSocket(eventId, {
    onStatus: (s) => TB.connPill($("conn"), s),
    onState: (s, msg) => {
      state = s; if (msg.captain) me = msg.captain;
      timer.set(s.lot, sock.clock, s.settings);
      render(); react(msg.type, msg.data || {});
    },
  });

  /* ---------------- bidding */
  async function bid(amount) {
    if (busy || !me) return;
    amount = parseInt(amount, 10);
    if (!amount || amount < 1) return TB.toast("Enter a valid amount.", "err");
    busy = true; setBusy(true);
    const nonce = TB.uid();
    let res = await sock.request({ type: "bid", amount, nonce });
    if (!res) res = await TB.api(`/api/events/${eventId}/bid/`, { amount, nonce });  // HTTP fallback, same nonce → no duplicate
    busy = false; setBusy(false);
    if (res && res.ok) {
      if (navigator.vibrate) navigator.vibrate(30);
      TB.toast(res.premium_hold ? "Premium hold placed! 👑" : `Bid of ${res.amount} placed`, "ok", 1600);
      $("customAmt").value = "";
    } else {
      TB.toast((res && res.error) || "Bid failed – please retry.", "err");
      if (navigator.vibrate) navigator.vibrate([60, 40, 60]);
      sock.resync();
    }
  }
  function setBusy(b) { TB.$$(".qbtn, #customBtn").forEach((x) => x.classList.toggle("busy", b)); if (b) TB.$$(".qbtn, #customBtn").forEach((x) => (x.disabled = true)); else render(); }
  $("customBtn").onclick = () => bid($("customAmt").value);
  $("customAmt").addEventListener("keydown", (e) => { if (e.key === "Enter") bid($("customAmt").value); });
  $("quick").addEventListener("click", (e) => { const b = e.target.closest(".qbtn"); if (b && !b.disabled) bid(b.dataset.amount); });
  $("premiumBidBtn").onclick = () => state && bid(state.settings.premium_threshold);

  /* ---------------- render */
  function render() {
    if (!state || !me) return;
    const teams = TB.teamMap(state), lot = state.lot, myT = teams[myTeam];
    TB.countTo($("avail"), me.available); TB.countTo($("reserved"), me.reserved);
    $("slots").textContent = me.usage.slots_left;
    $("maxBid").textContent = me.max_bid;

    // lot card
    if (lot) {
      const m = lot.member;
      $("lotPhoto").innerHTML = m.photo ? `<img class="ph" src="${TB.esc(m.photo)}" alt="">` : TB.avatar("", m.initials, 74);
      $("lotName").textContent = m.name;
      $("lotMeta").textContent = [m.code, m.category, m.skill].filter(Boolean).join(" · ");
      $("lotStatus").textContent = { ready: "On the block", open: "Bidding open", paused: "Paused", closed: "Bidding closed", sold: "Sold", unsold: "Unsold", premium_hold: "Premium hold", cancelled: "Returned", reverted: "Reverted" }[lot.status] || lot.status;
      TB.countTo($("bidNum"), lot.status === "premium_hold" ? lot.result_price : lot.current_bid, 300);
      const lead = teams[lot.leading_team_id];
      $("leadName").innerHTML = lead ? `<span class="tb-team-dot" style="--team:${lead.color}"></span> ${TB.esc(lead.short || lead.name)}` : "—";
      root.style.setProperty("--lead", lead ? lead.color : "#6d4aff");
    } else {
      $("lotPhoto").innerHTML = TB.avatar("", "?", 74); $("lotName").textContent = "No member on the block";
      $("lotMeta").textContent = ""; $("lotStatus").textContent = state.event.status === "completed" ? "Auction complete" : "Waiting"; $("bidNum").textContent = "0"; $("leadName").textContent = "—";
    }

    // state banner
    const S = $("capState");
    const set = (cls, icon, text) => { S.className = "cap-state " + cls; S.innerHTML = `<i class="bi bi-${icon}"></i><span>${text}</span>`; };
    const r = me.reason;
    if (state.event.status === "completed") set("gold", "trophy-fill", "Auction completed – see the final teams!");
    else if (lot && lot.status === "premium_hold" && lot.result_team_id === myTeam) set("gold", "gem", "Premium member reserved for you");
    else if (me.leading) set("leading", "trophy-fill", `You are leading at ${lot.current_bid}!`);
    else if (r === "full") set("warn", "people-fill", "Team capacity reached");
    else if (lot && lot.status === "open" && lot.leading_team_id && !me.leading && r !== "insufficient") set("outbid", "exclamation-triangle-fill", `Outbid! ${TB.esc((teams[lot.leading_team_id] || {}).name || "")} leads at ${lot.current_bid}`);
    else if (r === "insufficient") set("warn", "wallet2", `Insufficient points – max ${me.max_bid}`);
    else if (me.can_bid) set("open", "hammer", `Bidding open – minimum ${me.min_next}`);
    else if (r === "paused") set("warn", "pause-circle-fill", "Auction paused");
    else if (r === "not_open") set("neutral", "hourglass-split", "Get ready – bidding opens soon");
    else set("neutral", "lock-fill", "Bidding closed");

    // quick bids
    $("quick").innerHTML = me.quick.map((q) => `<button class="qbtn" data-amount="${q.amount}" ${q.enabled && !busy ? "" : "disabled"}><span class="step">+${q.step} point${q.step > 1 ? "s" : ""}</span><span class="to">${q.amount}</span></button>`).join("");
    $("customBtn").disabled = !me.can_bid || busy;
    $("customAmt").min = me.min_next || 1; $("customAmt").max = me.max_bid; $("customAmt").placeholder = me.can_bid ? `${me.min_next} – ${me.max_bid}` : "Custom bid";
    const pt = me.premium_trigger_available && me.can_bid !== undefined;
    $("premiumTrigger").classList.toggle("d-none", !pt);
    $("premiumBidAmt").textContent = `Bid ${state.settings.premium_threshold} → premium hold`;
    $("premiumBidBtn").disabled = busy || !(me.reason === "" || me.reason === "insufficient") || !me.premium_affordable;

    renderPremium(teams);
    renderHistory(lot, teams);
    // roster
    const roster = (myT && myT.roster) || [];
    $("squadCount").textContent = `${roster.length + 1}/${myT ? myT.total_capacity : "–"}`;
    $("roster").innerHTML = roster.slice().reverse().map((m) => `<div class="r ${m.premium ? "prem" : ""}">${TB.avatar(m.photo, m.initials, 46)}<div class="text-truncate">${TB.esc(m.name)}</div><b>${m.price}</b>${m.premium ? ' <i class="bi bi-gem" style="color:#f5c542"></i>' : ""}</div>`).join("") || `<div class="muted">No members yet – start bidding!</div>`;
    // rivals
    $("rivalList").innerHTML = state.teams.map((t) => `<div class="rival" style="--team:${t.color}"><img class="tb-logo" src="${TB.esc(t.logo)}" alt=""><span class="nm">${TB.esc(t.name)}${t.id === myTeam ? " (you)" : ""}</span><span class="muted small">${t.slots_left} slots</span><span class="pts" style="color:${t.color}">${t.available}</span></div>`).join("");
    $("poolInfo").textContent = `${state.counts.available} available · ${state.counts.unsold} unsold · ${state.counts.allocated}/${state.counts.total} allocated`;
  }

  function renderPremium(teams) {
    const B = $("premiumBody"), cfg = state.settings;
    if (!cfg.premium_enabled) { B.innerHTML = "Premium members are disabled for this auction."; return; }
    const res = me.reservation, nom = me.nomination;
    if (res) {
      B.innerHTML = `<div class="d-flex align-items-center gap-3">${TB.avatar(res.member.photo, res.member.initials, 56)}<div><div class="fw-bold text-white">${TB.esc(res.member.name)}</div>
        <div class="premium-badge mt-1">${res.status === "held" ? "Held · awaiting confirmation" : "Confirmed"}</div><div class="mt-1">${res.amount} points ${res.status === "held" ? "reserved" : "paid"}</div></div></div>`;
      return;
    }
    let html = `<p class="mb-2">Nominate one member. When <b>your</b> bid on them reaches <b>${cfg.premium_threshold}</b> points they go on premium hold and exactly <b>${cfg.premium_price}</b> points are reserved.</p>`;
    if (nom && nom.status === "active") {
      html += `<div class="d-flex align-items-center gap-3 mb-2">${TB.avatar(nom.member.photo, nom.member.initials, 48)}<div class="flex-grow-1"><div class="fw-bold text-white">${TB.esc(nom.member.name)}</div><div class="small">Your premium target</div></div></div>
        <div class="d-flex gap-2"><button class="btn btn-sm btn-outline-light rounded-pill" id="changeNom">Change</button><button class="btn btn-sm btn-outline-danger rounded-pill" id="withdrawNom">Withdraw</button></div>`;
    } else {
      if (nom && ["lost", "cancelled", "withdrawn"].includes(nom.status)) html += `<div class="small mb-2" style="color:#fca5a5">Previous target ${TB.esc(nom.member.name)}: ${nom.status}.</div>`;
      html += me.can_nominate ? `<button class="btn btn-gold rounded-pill" id="changeNom"><i class="bi bi-gem"></i> Choose premium target</button>` : `<div>No premium slot available.</div>`;
      if (me.can_nominate && !me.premium_affordable) html += `<div class="small mt-2" style="color:#fbbf24">Not enough points left to afford a premium member.</div>`;
    }
    B.innerHTML = html;
    const c = $("changeNom"); if (c) c.onclick = openPicker;
    const w = $("withdrawNom"); if (w) w.onclick = async () => { const r = await TB.api(`/api/events/${eventId}/nominate/`, { withdraw: 1 }); TB.toast(r.ok ? "Nomination withdrawn" : r.error, r.ok ? "info" : "err"); };
  }

  function renderHistory(lot, teams) {
    const bids = (lot && lot.bids) || [];
    $("history").innerHTML = bids.slice(0, 8).map((b) => { const t = teams[b.team_id] || {}; return `<div class="d-flex justify-content-between py-1" style="border-bottom:1px dashed rgba(255,255,255,.07)"><span><span class="tb-team-dot" style="--team:${t.color}"></span> ${TB.esc(t.name)}${b.team_id === myTeam ? " (you)" : ""}</span><b class="num">${b.amount}</b></div>`; }).join("") || `<div class="muted">No bids on this member yet.</div>`;
  }

  /* ---------------- premium picker */
  let pool = [];
  async function openPicker() {
    const r = await TB.api(`/api/events/${eventId}/pool/`, {}, "GET");
    pool = (r && r.members) || [];
    drawPool("");
    bootstrap.Modal.getOrCreateInstance($("pickModal")).show();
  }
  function drawPool(q) {
    q = q.toLowerCase();
    $("pickList").innerHTML = pool.filter((m) => !q || m.name.toLowerCase().includes(q) || m.code.toLowerCase().includes(q)).map((m) =>
      `<button class="d-flex align-items-center gap-3 w-100 text-start border-0 rounded-4 p-2 mb-1" style="background:rgba(255,255,255,.05);color:#fff" data-id="${m.id}">${TB.avatar(m.photo, m.initials, 44)}<div><div class="fw-bold">${TB.esc(m.name)}</div><div class="small" style="color:#8f9bd0">${TB.esc(m.code)} ${m.category ? "· " + TB.esc(m.category) : ""} ${m.status === "live" ? "· ON THE BLOCK" : ""}</div></div></button>`).join("") || `<div class="muted">No eligible members.</div>`;
  }
  $("pickSearch").addEventListener("input", (e) => drawPool(e.target.value));
  $("pickList").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-id]"); if (!b) return;
    const r = await TB.api(`/api/events/${eventId}/nominate/`, { member_id: b.dataset.id });
    if (r.ok) { TB.toast("Premium target set 👑", "ok"); bootstrap.Modal.getOrCreateInstance($("pickModal")).hide(); sock.resync(); }
    else TB.toast(r.error || "Could not nominate", "err");
  });

  /* ---------------- reactions */
  function react(type, data) {
    if (!me || !state) return;
    const lot = state.lot;
    if (lot && lot.id !== lastLotId) { lastLotId = lot.id; wasLeading = false; }
    if (type === "bid") {
      if (wasLeading && !me.leading) { TB.Sound.play("outbid"); if (navigator.vibrate) navigator.vibrate([80, 50, 80]); }
      else if (data.team_id === myTeam) TB.Sound.play("bid");
    }
    if (type === "member_sold" && data.team_id === myTeam) { TB.Sound.play("sold"); TB.confetti({ colors: [getComputedStyle(root).getPropertyValue("--team").trim(), "#fff"], duration: 900 }); TB.toast("You won the member! 🎉", "ok"); }
    if ((type === "premium_reserved" || type === "premium_confirmed") && data.team_id === myTeam) { TB.Sound.play("premium"); TB.confetti({ colors: ["#f5c542", "#fff"], duration: 900 }); }
    if (type === "going_once" || type === "going_twice") TB.Sound.play(type === "going_once" ? "once" : "twice");
    wasLeading = !!me.leading;
  }

  /* bottom tabs highlight */
  const links = TB.$$(".cap-tabs a");
  window.addEventListener("scroll", () => {
    let cur = links[0];
    links.forEach((a) => { const s = document.querySelector(a.getAttribute("href")); if (s && s.getBoundingClientRect().top < 120) cur = a; });
    links.forEach((a) => a.classList.toggle("active", a === cur));
  }, { passive: true });
})();
