/* ==========================================================================
   Administrator control room. Every action is a CSRF-protected POST to the
   control API; destructive / financial actions ask for confirmation first.
   ========================================================================== */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const ctrl = $("ctrl");
  const eventId = ctrl.dataset.event, extendBy = ctrl.dataset.extend;
  let state = null, admin = null, inflight = false;
  const timer = new TB.Timer($("timer"));
  const paintSound = () => ($("soundBtn").innerHTML = `<i class="bi bi-volume-${TB.Sound.enabled ? "up" : "mute"}-fill"></i>`);
  $("soundBtn").onclick = () => { TB.Sound.toggle(); paintSound(); };
  paintSound();

  const sock = new TB.AuctionSocket(eventId, {
    onStatus: (s) => TB.connPill($("conn"), s),
    onState: (s, msg) => {
      state = s; if (msg.admin) admin = msg.admin;
      timer.set(s.lot, sock.clock, s.settings); render();
      if (msg.type === "bid") TB.Sound.play("bid");
      if (msg.type === "member_sold") TB.Sound.play("sold");
      if (msg.type === "premium_reserved") { TB.Sound.play("premium"); TB.toast("Premium hold placed – confirm or cancel it below.", "info", 5000); }
      if (msg.type === "bidding_closed" && msg.data.by_timer && !s.settings.auto_finalize) TB.toast("Time up – confirm the sale or mark unsold.", "info", 4000);
    },
  });

  /* ---------------- actions */
  const CONFIRM = {
    complete: ["Complete the auction?", "This finishes the auction and shows the final results to everyone."],
    undo: ["Undo the last allocation?", "The most recent allocation is removed and its points refunded to the team. This is recorded in the audit log."],
    unsold: ["Mark this member unsold?", "The member moves to the unsold list and can be re-auctioned in an unsold round."],
    unsold_round: ["Start an unsold round?", "All unsold members return to the pool for another round of bidding."],
    sell: ["Confirm the sale?", ""],
    start: ["Start the auction?", "Budgets are locked and the live screen switches to LIVE."],
  };
  async function act(action, extra = {}) {
    if (inflight) return;
    const payload = { ...extra };
    if (action === "next") { action = "select"; payload.open_now = $("openNow").checked ? 1 : 0; }
    if (action === "random") { action = "select"; payload.random = 1; payload.open_now = $("openNow").checked ? 1 : 0; }
    if (action === "extend") payload.seconds = extendBy;
    if (CONFIRM[extra._confirmKey || action]) {
      let [title, body] = CONFIRM[extra._confirmKey || action];
      if (action === "sell" && state && state.lot) {
        const t = TB.teamMap(state)[state.lot.leading_team_id];
        body = t ? `<b>${TB.esc(state.lot.member.name)}</b> to <b style="color:${t.color}">${TB.esc(t.name)}</b> for <b>${state.lot.current_bid}</b> points.` : "There are no bids – mark unsold instead.";
      }
      const ok = await TB.confirm(title, body, "Confirm", action === "undo" || action === "unsold" ? "btn-danger" : "btn-primary");
      if (!ok) return;
      payload.confirm = 1;
    }
    delete payload._confirmKey;
    inflight = true;
    const r = await TB.api(`/api/events/${eventId}/control/${action}/`, payload);
    inflight = false;
    if (!r.ok) {
      if (r.code === "members_remaining") {
        const ok = await TB.confirm("Members still unallocated", TB.esc(r.error) + "<br><br>Complete anyway?", "Complete anyway");
        if (ok) return act("complete", { force: 1, confirm: 1, _confirmKey: "none" });
        return;
      }
      TB.toast(r.error || "Action failed", "err", 5000);
    }
  }
  CONFIRM.none = null;
  document.addEventListener("click", (e) => { const b = e.target.closest("[data-act]"); if (b) act(b.dataset.act); });
  document.addEventListener("keydown", (e) => {
    if (e.target.matches("input, textarea, select") || e.ctrlKey || e.metaKey || e.altKey) return;
    const map = { n: "next", r: "random", o: "open", c: "close", s: "sell", u: "unsold", e: "extend" };
    if (e.key.toLowerCase() === "p" && state) act(state.event.status === "paused" ? "resume" : "pause");
    else if (map[e.key.toLowerCase()]) act(map[e.key.toLowerCase()]);
  });

  /* ---------------- render */
  function enable(act, on) { TB.$$(`[data-act="${act}"]`).forEach((b) => (b.disabled = !on)); }
  function render() {
    if (!state) return;
    const s = state, ev = s.event, lot = s.lot, teams = TB.teamMap(s);
    const pill = $("livePill");
    pill.className = "live-pill " + ({ live: "on", paused: "paused", completed: "done" }[ev.status] || "");
    pill.textContent = { live: "Live", paused: "Paused", completed: "Completed", draft: "Draft" }[ev.status];
    $("roundLabel").textContent = ev.round ? `Round ${ev.round.number} · ${ev.round.label}` : "";
    const sb = $("sidebarStatus"); if (sb) { sb.className = "tb-badge mt-1 st-" + ev.status; sb.textContent = pill.textContent; }
    $("progText").textContent = `${s.counts.allocated}/${s.counts.total}`;
    const active = lot && ["ready", "open", "paused", "closed"].includes(lot.status);
    const live = ev.status === "live";
    enable("start", ev.status === "draft"); enable("pause", live); enable("resume", ev.status === "paused");
    enable("complete", (live || ev.status === "paused") && !active);
    enable("next", live && !active); enable("random", live && !active);
    enable("open", live && lot && lot.status === "ready"); enable("cancel_selection", active && !lot.bid_count);
    enable("extend", active && lot.status !== "ready"); enable("close", lot && ["open", "paused"].includes(lot.status));
    enable("sell", active && !!lot.leading_team_id && lot.status !== "ready"); enable("unsold", active);
    enable("undo", !active && s.counts.allocated > 0); enable("unsold_round", live && !active && s.counts.unsold > 0);

    if (lot) {
      const m = lot.member;
      $("mPhoto").innerHTML = m.photo ? `<img class="ph" src="${TB.esc(m.photo)}" alt="" style="width:110px;height:110px;border-radius:50%;object-fit:cover">` : TB.avatar("", m.initials, 110);
      $("mName").textContent = m.name;
      $("mMeta").textContent = [m.code, m.category, m.skill, `base ${lot.opening_bid}`].filter(Boolean).join(" · ");
      $("lotStatus").textContent = { ready: "Presented – bidding not open", open: "Bidding open", paused: "Paused", closed: "Bidding closed – decide", sold: "Sold", unsold: "Unsold", premium_hold: "Premium hold", cancelled: "Returned to pool", reverted: "Reverted" }[lot.status];
      TB.countTo($("bidNum"), lot.status === "premium_hold" ? lot.result_price : lot.current_bid, 300);
      const lead = teams[lot.leading_team_id || lot.result_team_id];
      $("stage").style.setProperty("--lead", lead ? lead.color : "#2f7bff");
      $("leader").className = lead ? "leader" : "leader none";
      $("leader").style.setProperty("--lead", lead ? lead.color : "");
      $("leader").innerHTML = lead ? `<img class="tb-logo" src="${TB.esc(lead.logo)}" alt="">${TB.esc(lead.name)}` : "No bids";
      $("callState").textContent = lot.call_state ? (lot.call_state === "once" ? "Going once…" : "Going twice…") : "";
      const noms = (admin && admin.lot_nominated_by) || [];
      $("nomBadge").innerHTML = noms.length ? `<span class="tb-badge st-premium_hold"><i class="bi bi-gem"></i> Premium target of ${noms.map((id) => TB.esc((teams[id] || {}).short || "")).join(", ")}</span>` : "";
      $("bids").innerHTML = lot.bids.map((b) => { const t = teams[b.team_id] || {}; return `<div class="d-flex justify-content-between border-bottom py-1"><span><span class="tb-team-dot" style="--team:${t.color}"></span> ${TB.esc(t.name)} ${b.premium ? '<i class="bi bi-gem text-warning"></i>' : ""}</span><span class="text-muted">${TB.fmtClock(b.at)}</span><b class="tb-num">${b.amount}</b></div>`; }).join("") || `<div class="text-muted">No bids yet.</div>`;
    } else {
      $("mName").textContent = ev.status === "draft" ? "Auction not started" : "Select the next member";
      $("lotStatus").textContent = "No member on the block"; $("mMeta").textContent = ""; $("bidNum").textContent = "0";
      $("leader").className = "leader none"; $("leader").textContent = "—"; $("nomBadge").innerHTML = ""; $("bids").innerHTML = "";
      $("mPhoto").innerHTML = TB.avatar("", "?", 110);
    }

    // teams
    const at = {}; ((admin && admin.teams) || []).forEach((t) => (at[t.id] = t));
    $("teams").innerHTML = s.teams.map((t) => {
      const a = at[t.id] || {};
      const leading = lot && lot.leading_team_id === t.id && active;
      return `<div class="ctrl-team ${leading ? "leading" : ""}" style="--team:${t.color}"><img class="tb-logo" src="${TB.esc(t.logo)}" alt="">
        <div class="flex-grow-1"><div class="fw-bold">${TB.esc(t.name)} ${leading ? '<span class="tb-badge" style="background:' + t.color + ';color:#fff">leading</span>' : ""}</div>
        <div class="small text-muted">${TB.esc(t.captain.name)} · ${t.allocated + t.held}/${t.capacity} members · ${t.slots_left} left</div></div>
        <div class="text-end"><div class="tb-num fw-bold fs-5">${t.available}</div><div class="small text-muted">max bid ${a.max_bid ?? "–"}${t.reserved ? ` · <span class="text-warning">${t.reserved} held</span>` : ""}</div></div></div>`;
    }).join("");

    // holds
    const holds = (admin && admin.held) || [];
    $("holds").innerHTML = holds.map((h) => {
      const t = teams[h.team_id] || {};
      return `<div class="d-flex align-items-center gap-2 p-2 rounded-3 mb-2" style="background:rgba(245,197,66,.12);border:1px solid rgba(245,197,66,.5)">${TB.avatar(h.member.photo, h.member.initials, 40)}
        <div class="flex-grow-1"><b>${TB.esc(h.member.name)}</b><div class="small"><span class="tb-team-dot" style="--team:${t.color}"></span> ${TB.esc(t.name)} · ${h.amount} pts reserved</div></div>
        <button class="btn btn-sm btn-gold" data-hold="confirm" data-id="${h.id}"><i class="bi bi-check2"></i> Confirm</button>
        <button class="btn btn-sm btn-outline-danger" data-hold="cancel" data-id="${h.id}"><i class="bi bi-x"></i> Cancel</button></div>`;
    }).join("") || `<div class="text-muted small">No premium holds awaiting confirmation.</div>`;
    const noms = (admin && admin.nominations) || [];
    $("noms").innerHTML = noms.length ? "Active nominations: " + noms.map((n) => `${TB.esc((teams[n.team_id] || {}).short || "")} → ${TB.esc(n.member.name)}`).join(" · ") : "";

    drawPool();
    $("feed").innerHTML = s.activity.map((a) => `<div class="py-1 border-bottom"><span class="text-muted tb-num">${TB.fmtClock(a.at)}</span> ${TB.esc(a.message)}</div>`).join("");
  }

  $("holds").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-hold]"); if (!b) return;
    const confirmIt = b.dataset.hold === "confirm";
    const ok = await TB.confirm(confirmIt ? "Confirm premium allocation?" : "Cancel premium reservation?",
      confirmIt ? "The reserved points become spent and the member joins the team." : "The reserved points are released and the member returns to the pool.",
      confirmIt ? "Confirm premium" : "Cancel reservation", confirmIt ? "btn-warning" : "btn-danger");
    if (!ok) return;
    const r = await TB.api(`/api/events/${eventId}/control/${confirmIt ? "confirm_premium" : "cancel_premium"}/`, { reservation_id: b.dataset.id, confirm: 1 });
    if (!r.ok) TB.toast(r.error, "err");
  });

  function drawPool() {
    const pool = (admin && admin.pool) || [];
    const q = $("poolSearch").value.toLowerCase();
    $("poolCount").textContent = pool.length;
    $("pool").innerHTML = pool.filter((m) => !q || m.name.toLowerCase().includes(q) || m.code.toLowerCase().includes(q)).slice(0, 120).map((m) =>
      `<div class="pool-item" data-pick="${m.id}">${TB.avatar(m.photo, m.initials, 34)}<div class="flex-grow-1"><div class="fw-semibold">${TB.esc(m.name)}</div><div class="small text-muted">${TB.esc(m.code)} · <span class="tb-badge st-${m.status}">${m.status}</span></div></div>
       ${m.status === "available" ? `<button class="btn btn-sm btn-link" data-queue="${m.id}" title="Add to upcoming queue"><i class="bi bi-plus-circle"></i></button>` : ""}</div>`).join("") || `<div class="text-muted small">Pool is empty.</div>`;
  }
  $("poolSearch").addEventListener("input", drawPool);
  $("pool").addEventListener("click", async (e) => {
    const qb = e.target.closest("[data-queue]");
    if (qb) { e.stopPropagation(); const r = await TB.api(`/api/events/${eventId}/control/queue/`, { member_ids: [qb.dataset.queue] }); if (!r.ok) TB.toast(r.error, "err"); else TB.toast("Added to upcoming queue", "ok", 1200); return; }
    const p = e.target.closest("[data-pick]"); if (!p) return;
    const r = await TB.api(`/api/events/${eventId}/control/select/`, { member_id: p.dataset.pick, open_now: $("openNow").checked ? 1 : 0 });
    if (!r.ok) TB.toast(r.error, "err");
  });
})();
