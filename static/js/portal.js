/* ==========================================================================
   TeamBid admin portal. The server is authoritative: every action is a
   CSRF-protected POST, and the page re-renders from the returned state.
   ========================================================================== */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const root = $("portal");
  const eventId = root.dataset.event;
  const esc = TB.esc;

  /* ---------------- shared helpers */
  async function postForm(url, formData) {
    try {
      const r = await fetch(url, { method: "POST", body: formData, credentials: "same-origin", headers: { "X-CSRFToken": decodeURIComponent(TB.csrf()) } });
      try { return await r.json(); } catch (e) { return { ok: false, error: `Server error (${r.status})` }; }
    } catch (e) { return { ok: false, error: "Network error – is the server running?" }; }
  }
  const api = (path, data) => TB.api(`/api/portal/${eventId}/${path}`, data || {});
  function confirmBox(title, html, okLabel = "Confirm", okClass = "btn-tb") {
    return new Promise((resolve) => {
      const el = $("confirmModal");
      $("confirmTitle").textContent = title; $("confirmBody").innerHTML = html;
      const ok = $("confirmOk"); ok.className = "btn px-4 " + okClass; ok.innerHTML = `${okLabel} <span class="kbd">Enter</span>`;
      const m = bootstrap.Modal.getOrCreateInstance(el); let done = false;
      const fin = (v) => { if (!done) { done = true; resolve(v); } };
      ok.onclick = () => { fin(true); m.hide(); };
      el.addEventListener("hidden.bs.modal", () => fin(false), { once: true });
      el.addEventListener("shown.bs.modal", () => ok.focus(), { once: true });
      m.show();
    });
  }
  TB.confirm = confirmBox;

  /* ---------------- create auction (also shown when no auction exists) */
  document.querySelectorAll(".create-form").forEach((f) => f.addEventListener("submit", async (e) => {
    e.preventDefault();
    const r = await TB.api("/api/portal/events/create/", Object.fromEntries(new FormData(f)));
    if (r.ok) location.href = `/portal/${r.id}/`; else TB.toast(r.error, "err", 5000);
  }));
  if (!eventId) return;

  /* ---------------- tabs */
  const showTab = (name) => {
    TB.$$(".p-tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
    TB.$$(".p-pane").forEach((p) => p.classList.toggle("active", p.id === "tab-" + name));
    TB.store.set("tab", name);
    if (name === "teams") renderTeamEditors(true);
  };
  TB.$$(".p-tabs button").forEach((b) => (b.onclick = () => showTab(b.dataset.tab)));
  $("eventSelect").onchange = (e) => (location.href = `/portal/${e.target.value}/`);

  /* ---------------- state */
  let S = null, refreshT = null, price = "", teamSel = null, screenId = null, busy = false;
  async function refresh() {
    const r = await TB.api(`/api/portal/${eventId}/state/`, {}, "GET");
    if (r && r.ok) { S = r.state; renderAll(); }
    else if (r && r.error) TB.toast(r.error, "err");
  }
  const scheduleRefresh = () => { clearTimeout(refreshT); refreshT = setTimeout(refresh, 80); };
  new TB.AuctionSocket(eventId, { onStatus: (s) => TB.connPill($("conn"), s), onState: scheduleRefresh });
  refresh();
  showTab(TB.store.get("tab", "auction"));

  function renderAll() {
    if (S.on_screen && S.on_screen.id !== screenId) { screenId = S.on_screen.id; price = ""; teamSel = null; }
    if (!S.on_screen) screenId = null;
    $("thLabel").textContent = S.event.premium_threshold;
    renderLists(); renderStage(); renderTeamMinis(); renderLog(); renderMembers(); renderTeamEditors(false); renderPublish();
  }
  const teamsById = () => Object.fromEntries(S.teams.map((t) => [t.id, t]));

  /* ---------------- waiting + premium lists */
  function row(m, gold) {
    const on = S.on_screen && S.on_screen.id === m.id;
    return `<div class="m-row ${on ? "on" : ""}">${TB.avatar(m.photo, m.initials, 38)}
      <div class="nm text-truncate">${esc(m.name)}<small>${esc(m.code)}${gold ? ` · agreed <span class="price-tag">${m.premium_price}</span>` : (m.category ? " · " + esc(m.category) : "")}</small></div>
      <button class="play ${gold ? "gold" : ""}" data-play="${m.id}" title="Show on the live screen" aria-label="Show ${esc(m.name)}"><i class="bi bi-play-fill"></i></button></div>`;
  }
  function renderLists() {
    const q = $("poolSearch").value.trim().toLowerCase();
    const pool = S.members.filter((m) => m.status === "pool");
    $("poolCount").textContent = pool.length;
    $("poolList").innerHTML = pool.filter((m) => !q || m.name.toLowerCase().includes(q) || m.code.toLowerCase().includes(q)).map((m) => row(m)).join("")
      || `<div class="muted small p-2">${pool.length ? "No match." : "Everyone has been shown. Continue with the Premium list →"}</div>`;
    $("premCount").textContent = S.premium.length;
    $("premList").innerHTML = S.premium.map((m) => row(m, true)).join("") || `<div class="muted small p-2">No premium members yet.</div>`;
  }
  $("poolSearch").addEventListener("input", renderLists);
  document.addEventListener("click", async (e) => {
    const p = e.target.closest("[data-play]"); if (!p) return;
    const r = await api("show/", { member_id: p.dataset.play }); if (!r.ok) TB.toast(r.error, "err");
    else refresh();
  });
  const showRandom = async (premium) => { const r = await api("show/", { random: 1, premium: premium ? 1 : 0 }); if (!r.ok) TB.toast(r.error, "err"); else refresh(); };
  $("btnRandom").onclick = () => showRandom(false);
  $("btnPremRandom").onclick = () => showRandom(true);
  $("btnNext").onclick = async () => { const r = await api("show/", {}); if (!r.ok) TB.toast(r.error, "err"); else refresh(); };

  /* ---------------- stage: price + team */
  function renderStage() {
    const box = $("stageContent"), card = $("stageCard"), m = S.on_screen;
    if (!m) {
      card.style.setProperty("--accent", "#6d4aff");
      box.innerHTML = `<div class="empty-stage"><i class="bi bi-display"></i><h3 class="text-white fw-bold">Nothing on the live screen</h3>
        <p>Press <b>▶</b> next to a member, or pick one at random.</p>
        <div class="d-flex justify-content-center gap-2"><button class="btn btn-tb" data-act="random"><i class="bi bi-shuffle"></i> Random member</button>
        ${S.premium.length ? `<button class="btn btn-gold" data-act="prem"><i class="bi bi-gem"></i> Random premium</button>` : ""}
        <button class="btn btn-ghost" data-act="undo" ${S.can_undo ? "" : "disabled"}><i class="bi bi-arrow-counterclockwise"></i> Undo last <span class="kbd">U</span></button></div></div>`;
      return;
    }
    const isPremRound = m.status === "premium";
    card.style.setProperty("--accent", isPremRound ? "#f5c542" : "#6d4aff");
    const th = S.event.premium_threshold;
    const quick = isPremRound ? [m.premium_price, 15, 18, 20, 25, 30, 40, 50] : [1, 2, 3, 4, 5, 6, 8, 10, 12, th];
    const uniq = [...new Set(quick.filter(Boolean))].sort((a, b) => a - b);
    const photo = m.photo ? `<img class="big-photo" src="${esc(m.photo)}" alt="">` : `<span class="tb-avatar tb-avatar--initials big-photo">${esc(m.initials)}</span>`;
    box.innerHTML = `
      <div class="onscreen">${photo}
        <div style="min-width:0">
          <span class="live-dot">On live screen</span>
          <h2 class="text-truncate">${esc(m.name)}</h2>
          <div>${chip("hash", m.code)}${m.category ? chip("diagram-2", m.category) : ""}${m.skill ? chip("lightning-charge", m.skill) : ""}
            ${isPremRound ? `<span class="chip gold"><i class="bi bi-gem"></i>Premium · agreed ${m.premium_price} in main round</span>` : ""}</div>
        </div>
      </div>
      <div class="eyebrow mt-4">${isPremRound ? "Final price agreed by the captains" : "Price agreed by the captains"}</div>
      <div class="price-box">
        <button class="step" data-step="-1" aria-label="Minus one">−</button>
        <input class="price-input" id="priceInput" inputmode="numeric" placeholder="0" value="${esc(price)}" aria-label="Agreed price">
        <button class="step" data-step="1" aria-label="Plus one">+</button>
        <div class="quick ms-2">${uniq.map((v) => `<button data-price="${v}" class="${!isPremRound && v >= th ? "gold" : ""}">${v}</button>`).join("")}</div>
      </div>
      <div class="premium-hint" id="premHint"><i class="bi bi-gem"></i> ${th}+ points → this member moves to the <b>Premium</b> section (no points deducted now).</div>
      <div class="eyebrow mt-3">Team</div>
      <div class="team-picks" id="teamPicks"></div>
      <button class="btn btn-tb assign-btn" id="assignBtn" disabled></button>
      <div class="stage-actions">
        <button class="btn btn-ghost btn-sm" data-act="clear"><i class="bi bi-eye-slash"></i> Remove from screen</button>
        <button class="btn btn-ghost btn-sm" data-act="undo" ${S.can_undo ? "" : "disabled"}><i class="bi bi-arrow-counterclockwise"></i> Undo last <span class="kbd">U</span></button>
        <span class="ms-auto small muted align-self-center">Keys: type price · <span class="kbd">1</span><span class="kbd">2</span><span class="kbd">3</span> team · <span class="kbd">Enter</span> save</span>
      </div>`;
    const inp = $("priceInput");
    inp.addEventListener("input", () => { price = inp.value.replace(/[^0-9]/g, ""); inp.value = price; updateAssign(); });
    inp.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); doAssign(); } });
    updateAssign();
  }
  const chip = (icon, text) => `<span class="chip"><i class="bi bi-${icon}"></i>${esc(text)}</span>`;

  function updateAssign() {
    const m = S && S.on_screen; if (!m) return;
    const p = parseInt(price, 10) || 0, th = S.event.premium_threshold;
    const goesPremium = m.status === "pool" && p >= th;
    const inp = $("priceInput"); if (inp) inp.classList.toggle("premium", goesPremium);
    $("premHint").classList.toggle("show", goesPremium);
    $("teamPicks").innerHTML = S.teams.map((t, i) => {
      const full = t.slots_left <= 0, tooMuch = !goesPremium && p > t.max_price;
      return `<button class="team-pick ${teamSel === t.id && !goesPremium ? "sel" : ""}" style="--c:${t.color}" data-team="${t.id}" ${full || goesPremium ? "disabled" : ""}>
        <div class="tn"><img class="tb-logo" src="${esc(t.logo)}" alt="">${esc(t.name)}<span class="kbd ms-auto me-4">${i + 1}</span></div>
        <div class="pts">${t.available}<small class="d-inline"> pts left</small></div>
        <small>${full ? "Team is full" : `${t.slots_left} slot${t.slots_left === 1 ? "" : "s"} left · max <b class="${tooMuch ? "text-danger" : ""}">${t.max_price}</b>`}</small></button>`;
    }).join("");
    const btn = $("assignBtn"), team = teamsById()[teamSel];
    if (goesPremium) { btn.className = "btn btn-gold assign-btn"; btn.disabled = false; btn.innerHTML = `<i class="bi bi-gem"></i> Move to Premium at ${p} points <span class="kbd">Enter</span>`; }
    else if (!p) { btn.className = "btn btn-tb assign-btn"; btn.disabled = true; btn.innerHTML = "Enter the agreed price"; }
    else if (!team) { btn.className = "btn btn-tb assign-btn"; btn.disabled = true; btn.innerHTML = "Choose the team"; }
    else { btn.className = "btn btn-tb assign-btn"; btn.disabled = false; btn.style.background = `linear-gradient(135deg, ${team.color}, #6d4aff)`; btn.innerHTML = `<i class="bi bi-check2-circle"></i> Assign to ${esc(team.name)} for ${p} points <span class="kbd">Enter</span>`; }
    if (goesPremium || !team) btn.style.background = "";
  }
  $("stageContent").addEventListener("click", (e) => {
    const step = e.target.closest("[data-step]"), q = e.target.closest("[data-price]"), t = e.target.closest("[data-team]");
    if (step) { price = String(Math.max(0, (parseInt(price, 10) || 0) + parseInt(step.dataset.step, 10))); $("priceInput").value = price; updateAssign(); }
    if (q) { price = q.dataset.price; $("priceInput").value = price; updateAssign(); }
    if (t && !t.disabled) { teamSel = parseInt(t.dataset.team, 10); updateAssign(); }
    if (e.target.closest("#assignBtn")) doAssign();
  });
  document.addEventListener("click", async (e) => {
    const a = e.target.closest("[data-act]"); if (!a || a.disabled) return;
    if (a.dataset.act === "random") showRandom(false);
    if (a.dataset.act === "prem") showRandom(true);
    if (a.dataset.act === "clear") { await api("clear/"); refresh(); }
    if (a.dataset.act === "undo") doUndo();
  });

  async function doAssign() {
    const m = S.on_screen; if (!m || busy) return;
    const p = parseInt(price, 10) || 0, th = S.event.premium_threshold, team = teamsById()[teamSel];
    const goesPremium = m.status === "pool" && p >= th;
    if (!p) return TB.toast("Enter the agreed price first.", "err");
    if (!goesPremium && !team) return TB.toast("Choose the team first.", "err");
    const ok = goesPremium
      ? await confirmBox("Move to Premium?", `<b>${esc(m.name)}</b> was agreed at <b>${p}</b> points (${th}+). They go to the <b style="color:#ffe08a">Premium</b> section and will be auctioned again. No points are deducted now.`, "Move to Premium", "btn-gold")
      : await confirmBox("Assign member?", `<div class="d-flex align-items-center gap-3">${TB.avatar(m.photo, m.initials, 56)}<div><b>${esc(m.name)}</b> joins <b style="color:${team.color}">${esc(team.name)}</b><br>for <b>${p}</b> points → ${team.available - p} left</div></div>`, "Assign", "btn-tb");
    if (!ok) return;
    busy = true;
    const r = await api("assign/", { member_id: m.id, team_id: team ? team.id : "", price: p });
    busy = false;
    if (!r.ok) return TB.toast(r.error, "err", 6000);
    TB.toast(r.result === "premium" ? `⭐ ${r.member} moved to Premium` : `🎉 ${r.member} assigned`, "ok");
    refresh();
  }
  async function doUndo() {
    if (!S.can_undo) return;
    const ok = await confirmBox("Undo the last action?", "The last assignment, premium move or team shuffle is reversed and any points are refunded.", "Undo", "btn-danger");
    if (!ok) return;
    const r = await api("undo/"); TB.toast(r.ok ? r.message : r.error, r.ok ? "info" : "err", 5000); refresh();
  }

  /* keyboard shortcuts (Auction tab) */
  document.addEventListener("keydown", (e) => {
    if (!S || document.querySelector(".modal.show") || !$("tab-auction").classList.contains("active")) return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const inInput = e.target.matches("input, textarea, select");
    if (inInput && e.target.id !== "priceInput") return;
    const k = e.key.toLowerCase();
    if (!inInput && k === "r") return showRandom(false);
    if (!inInput && k === "n") return $("btnNext").click();
    if (!inInput && k === "u") return doUndo();
    if (S.on_screen && !inInput && /^[0-9]$/.test(e.key) && e.key !== "0" && parseInt(e.key, 10) <= S.teams.length && e.shiftKey === false && price) {
      const t = S.teams[parseInt(e.key, 10) - 1]; if (t && t.slots_left > 0) { teamSel = t.id; updateAssign(); } return;
    }
    if (S.on_screen && !inInput && /^[0-9]$/.test(e.key)) { const i = $("priceInput"); i.focus(); }
    if (S.on_screen && !inInput && e.key === "Enter") doAssign();
  });

  /* ---------------- right column */
  function renderTeamMinis() {
    $("teamMinis").innerHTML = S.teams.map((t) => `<div class="team-mini" style="--c:${t.color}">
      <div class="hd"><img class="tb-logo" src="${esc(t.logo)}" alt=""><b>${esc(t.name)}</b><span class="ms-auto num fw-bold">${t.available}</span><small class="muted">pts</small></div>
      <div class="bar"><span style="width:${t.initial ? (100 * t.spent / t.initial) : 0}%"></span></div>
      <div class="d-flex justify-content-between small muted mb-1"><span>${t.size}/${t.capacity + 1} incl. captain</span><span>spent ${t.spent}</span></div>
      <div class="faces">${t.roster.map((r) => `<span title="${esc(r.name)} · ${r.shuffled ? "shuffled" : r.price}">${TB.avatar(r.photo, r.initials, 24)}</span>`).join("")}</div></div>`).join("");
  }
  function renderLog() {
    $("logList").innerHTML = S.log.filter((l) => l.message).slice(0, 40).map((l) => `<div class="${l.undone ? "undone" : ""}"><time>${new Date(l.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</time>${esc(l.message)}</div>`).join("") || `<div class="muted">No activity yet.</div>`;
  }
  function renderPublish() {
    const left = S.counts.pool + S.counts.premium, btn = $("btnPublish");
    if (S.event.published) { btn.className = "btn btn-ghost w-100 py-2"; btn.innerHTML = `<i class="bi bi-eye-slash"></i> Hide final teams`; $("publishText").innerHTML = `<b class="text-success">Final teams are on the live screen.</b>`; }
    else { btn.className = "btn btn-gold w-100 py-2"; btn.innerHTML = `<i class="bi bi-stars"></i> Publish final teams`; $("publishText").textContent = left ? `${left} member(s) still to place (${S.counts.premium} premium).` : "Everyone is placed – reveal the final teams!"; }
  }
  $("btnPublish").onclick = async () => {
    const on = !S.event.published, left = S.counts.pool + S.counts.premium;
    if (on) {
      const ok = await confirmBox("Publish the final teams?", left ? `<span class="text-warning">${left} member(s) are not assigned yet.</span> Publish anyway?` : "The live screen will show the grand final-teams reveal.", "Publish", "btn-gold");
      if (!ok) return;
    }
    const r = await api("publish/", { on: on ? 1 : 0 }); if (!r.ok) TB.toast(r.error, "err"); refresh();
  };

  /* ---------------- random teams */
  $("shuffleModal").addEventListener("show.bs.modal", () => {
    $("shRemaining").textContent = S ? S.counts.pool + S.counts.premium : 0;
    $("shTotal").textContent = S ? S.counts.total : 0;
  });
  $("shuffleForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, scope = f.scope.value;
    if (scope === "all" && S.counts.sold && !(await confirmBox("Make brand-new teams?", `All ${S.counts.sold} assigned member(s) leave their teams (points refunded) and everyone is shuffled again.`, "Shuffle everyone", "btn-danger"))) return;
    const r = await api("shuffle/", { scope, spread_premium: f.spread_premium.checked ? 1 : 0 });
    if (!r.ok) return TB.toast(r.error, "err", 6000);
    bootstrap.Modal.getOrCreateInstance($("shuffleModal")).hide();
    TB.toast(`🔀 ${r.placed} member(s) shuffled into teams` + (r.left ? ` – ${r.left} left (teams full)` : ""), "ok", 5000);
    refresh();
  });

  /* ---------------- members tab */
  const selected = new Set();
  function renderMembers() {
    const q = $("memSearch").value.trim().toLowerCase(), f = $("memFilter").value, teams = teamsById();
    const list = S.members.filter((m) => (!q || m.name.toLowerCase().includes(q) || m.code.toLowerCase().includes(q))
      && (!f || (f === "nophoto" ? !m.photo : m.status === f)));
    $("memCount").textContent = `${list.length} of ${S.members.length}`;
    $("memGrid").innerHTML = list.map((m) => {
      const t = teams[m.team_id];
      const st = { pool: "Waiting", premium: "Premium · " + m.premium_price, sold: (t ? t.short : "") + " · " + (m.shuffled ? "shuffled" : m.price) }[m.status];
      return `<div class="m-card ${m.is_premium ? "prem" : ""}" style="${t ? `--c:${t.color}` : ""}">
        ${m.status === "pool" ? `<input type="checkbox" class="form-check-input sel" data-sel="${m.id}" ${selected.has(m.id) ? "checked" : ""} aria-label="Select">` : ""}
        ${TB.avatar(m.photo, m.initials, 84)}<div class="n">${esc(m.name)}</div><div class="c">${esc(m.code)}${m.category ? " · " + esc(m.category) : ""}</div>
        <span class="badge-st st-${m.status}">${m.is_premium && m.status === "sold" ? "⭐ " : ""}${esc(st)}</span>
        <div class="acts"><button class="btn btn-ghost" data-edit="${m.id}"><i class="bi bi-pencil"></i></button>
        ${m.status !== "pool" ? `<button class="btn btn-ghost" data-unassign="${m.id}" title="${m.status === "sold" ? "Remove from team (refund)" : "Move back to waiting"}"><i class="bi bi-arrow-counterclockwise"></i></button>` : ""}</div></div>`;
    }).join("") || `<div class="muted p-4">No members. Import your Excel or add members one by one.</div>`;
    $("btnBulkDelete").classList.toggle("d-none", selected.size === 0);
    $("btnBulkDelete").innerHTML = `<i class="bi bi-trash"></i> Delete ${selected.size} selected`;
  }
  $("memSearch").addEventListener("input", renderMembers);
  $("memFilter").addEventListener("change", renderMembers);
  $("memGrid").addEventListener("change", (e) => { const c = e.target.closest("[data-sel]"); if (!c) return; const id = +c.dataset.sel; c.checked ? selected.add(id) : selected.delete(id); renderMembers(); });
  $("memGrid").addEventListener("click", async (e) => {
    const ed = e.target.closest("[data-edit]"), un = e.target.closest("[data-unassign]");
    if (ed) openMember(S.members.find((m) => m.id === +ed.dataset.edit));
    if (un) {
      const m = S.members.find((x) => x.id === +un.dataset.unassign);
      const ok = await confirmBox(m.status === "sold" ? "Remove from team?" : "Move back to waiting?", m.status === "sold" ? `${esc(m.name)} leaves the team and ${m.price} points are refunded.` : `${esc(m.name)} leaves the Premium section.`, "Yes", "btn-danger");
      if (!ok) return;
      const r = await api("unassign/", { member_id: m.id }); TB.toast(r.ok ? r.message : r.error, r.ok ? "info" : "err"); refresh();
    }
  });
  $("btnBulkDelete").onclick = async () => {
    if (!(await confirmBox("Delete members?", `Delete ${selected.size} waiting member(s)? This cannot be undone.`, "Delete", "btn-danger"))) return;
    const r = await api("members/delete/", { ids: [...selected] }); selected.clear();
    TB.toast(r.ok ? `Deleted ${r.deleted} member(s)` : r.error, r.ok ? "ok" : "err"); refresh();
  };

  const mForm = $("memberForm");
  function openMember(m) {
    mForm.reset();
    $("memberTitle").textContent = m ? `Edit ${m.name}` : "Add member";
    mForm.id.value = m ? m.id : "";
    ["member_code", "full_name", "member_number", "category", "skill", "description"].forEach((k) => {
      const key = { member_code: "code", full_name: "name", member_number: "number" }[k] || k;
      mForm[k].value = m ? (m[key] ?? "") : "";
    });
    $("memberPhotoPreview").innerHTML = TB.avatar(m && m.photo, m ? m.initials : "+", 130);
    $("removePhotoWrap").classList.toggle("d-none", !(m && m.photo));
    bootstrap.Modal.getOrCreateInstance($("memberModal")).show();
  }
  $("btnAddMember").onclick = () => openMember(null);
  mForm.photo_upload.addEventListener("change", () => { const f = mForm.photo_upload.files[0]; if (f) $("memberPhotoPreview").innerHTML = `<img src="${URL.createObjectURL(f)}" class="tb-avatar" style="width:130px;height:130px">`; });
  mForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const r = await postForm(`/api/portal/${eventId}/members/save/`, new FormData(mForm));
    if (!r.ok) return TB.toast(r.error, "err", 6000);
    bootstrap.Modal.getOrCreateInstance($("memberModal")).hide(); TB.toast("Member saved", "ok"); refresh();
  });

  /* drop zones: show chosen file names, accept drag & drop */
  TB.$$(".drop").forEach((z) => {
    const input = z.querySelector("input[type=file]"), label = z.querySelector(".drop-label"), orig = label.textContent;
    const show = () => { label.textContent = input.files.length ? Array.from(input.files).map((f) => f.name).slice(0, 3).join(", ") + (input.files.length > 3 ? ` +${input.files.length - 3}` : "") : orig; };
    ["dragenter", "dragover"].forEach((ev) => z.addEventListener(ev, (e) => { e.preventDefault(); z.classList.add("drag"); }));
    ["dragleave", "drop"].forEach((ev) => z.addEventListener(ev, (e) => { e.preventDefault(); z.classList.remove("drag"); }));
    z.addEventListener("drop", (e) => { if (e.dataTransfer.files.length) { input.files = e.dataTransfer.files; show(); } });
    input.addEventListener("change", show);
  });

  /* Excel import */
  let batchId = null;
  $("importForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target; if (!f.excel.files.length) return TB.toast("Choose the Excel file.", "err");
    $("importPreview").innerHTML = `<div class="muted"><span class="spinner-border spinner-border-sm"></span> Checking…</div>`;
    const r = await postForm(`/api/portal/${eventId}/import/preview/`, new FormData(f));
    if (!r.ok) { $("importPreview").innerHTML = ""; return TB.toast(r.error, "err", 6000); }
    const b = r.batch; batchId = b.id;
    $("importPreview").innerHTML = `
      <div class="d-flex flex-wrap gap-3 align-items-center mb-2">
        <span class="badge-st st-sold">${b.valid} ready</span>${b.invalid ? `<span class="badge-st" style="background:rgba(244,63,94,.18);color:#fda4af">${b.invalid} with errors (skipped)</span>` : ""}
        <span class="badge-st st-premium">${b.photos_matched} photos matched</span>
        <div class="ms-auto d-flex gap-2"><button class="btn btn-ghost" id="impDiscard">Discard</button><button class="btn btn-tb" id="impCommit" ${b.valid ? "" : "disabled"}><i class="bi bi-cloud-check"></i> Import ${b.valid} member(s)</button></div></div>
      ${b.notes.map((n) => `<div class="small text-warning"><i class="bi bi-exclamation-triangle"></i> ${esc(n)}</div>`).join("")}
      <div class="prev-table mt-2"><table class="table table-sm align-middle"><thead><tr><th>Row</th><th>ID</th><th>Name</th><th>Category</th><th>Photo</th><th>Check</th></tr></thead><tbody>
      ${b.rows.map((x) => `<tr class="${x.errors.length ? "bad" : x.warnings.length ? "warn" : ""}"><td>${x.row}</td><td class="num">${esc(x.code)}</td><td>${esc(x.name)}</td><td>${esc(x.category)}</td>
        <td>${x.photo ? `<i class="bi bi-image text-success"></i> ${esc(x.photo)}` : `<span class="muted">—</span>`}</td>
        <td class="small">${x.errors.map((m) => `<div class="text-danger">✖ ${esc(m)}</div>`).join("")}${x.warnings.map((m) => `<div class="text-warning">${esc(m)}</div>`).join("")}${!x.errors.length && !x.warnings.length ? '<span class="text-success">✔ OK</span>' : ""}</td></tr>`).join("")}
      </tbody></table></div>`;
    $("impDiscard").onclick = async () => { await api("import/commit/", { batch_id: batchId, discard: 1 }); $("importPreview").innerHTML = ""; f.reset(); TB.$$("#importForm .drop-label").forEach((l, i) => (l.textContent = i ? "Photos ZIP (optional)" : "Members Excel (.xlsx)")); };
    $("impCommit").onclick = async () => {
      const c = await api("import/commit/", { batch_id: batchId });
      if (!c.ok) return TB.toast(c.error, "err");
      TB.toast(`Imported ${c.created} member(s)`, "ok"); $("importPreview").innerHTML = ""; f.reset();
      bootstrap.Modal.getOrCreateInstance($("importModal")).hide(); refresh();
    };
  });

  /* bulk photos */
  $("photosForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target); if (!e.target.overwrite.checked) fd.set("overwrite", "0");
    $("photosResult").innerHTML = `<div class="muted mt-2"><span class="spinner-border spinner-border-sm"></span> Uploading…</div>`;
    const r = await postForm(`/api/portal/${eventId}/photos/`, fd);
    if (!r.ok) { $("photosResult").innerHTML = ""; return TB.toast(r.error, "err", 6000); }
    $("photosResult").innerHTML = `<div class="mt-3"><b class="text-success">${r.matched} photo(s) matched.</b>
      ${r.unmatched.length ? `<div class="small text-warning mt-1">No member for: ${r.unmatched.map(esc).join(", ")}</div>` : ""}
      ${r.problems.length ? `<div class="small text-danger mt-1">${r.problems.map(esc).join("<br>")}</div>` : ""}</div>`;
    refresh();
  });

  /* ---------------- teams tab */
  let teamsDrawn = false;
  function renderTeamEditors(force) {
    if (!S || (teamsDrawn && !force)) {
      if (S) updateCapInfo();
      return;
    }
    teamsDrawn = true;
    updateCapInfo();
    $("smallerTeam").innerHTML = S.teams.map((t, i) => `<option value="${t.id}" ${i === S.teams.length - 1 ? "selected" : ""}>${esc(t.name)}</option>`).join("");
    $("teamEditors").innerHTML = S.teams.map((t) => `
      <div class="col-xl-4 col-md-6"><form class="glass team-edit" data-team-form="${t.id}" style="--c:${t.color}" enctype="multipart/form-data">
        <div class="banner"><img class="tb-logo" src="${esc(t.logo)}" alt=""></div>
        <div class="box pt-5">
          <div class="row g-2">
            <div class="col-8"><label class="form-label">Team name</label><input name="name" class="form-control" value="${esc(t.name)}" required></div>
            <div class="col-4"><label class="form-label">Short</label><input name="short_name" class="form-control" maxlength="12" value="${esc(t.short)}"></div>
            <div class="col-8"><label class="form-label">Captain name</label><input name="captain_name" class="form-control" value="${esc(t.captain)}"></div>
            <div class="col-4"><label class="form-label">Colour</label><input name="color" type="color" class="form-control form-control-color w-100" value="${t.color}"></div>
            <div class="col-6"><label class="form-label">Members (excl. captain)</label><input name="capacity" type="number" min="0" class="form-control" value="${t.capacity}"></div>
            <div class="col-6 d-flex align-items-end gap-2">${TB.avatar(t.captain_photo, t.captain_initials, 42)}<label class="btn btn-ghost btn-sm flex-fill"><i class="bi bi-person-bounding-box"></i> Captain photo<input type="file" name="captain_photo_upload" accept="image/*" hidden></label></div>
            <div class="col-12"><label class="btn btn-ghost btn-sm w-100"><i class="bi bi-image"></i> Upload team logo<input type="file" name="logo_upload" accept="image/*" hidden></label></div>
          </div>
          <button class="btn btn-tb w-100 mt-3"><i class="bi bi-check2-circle"></i> Save ${esc(t.name)}</button>
        </div></form></div>`).join("");
    TB.$$("[data-team-form]").forEach((f) => {
      f.querySelectorAll("input[type=file]").forEach((i) => i.addEventListener("change", () => { if (i.files[0]) i.parentElement.firstChild.nextSibling.textContent = " " + i.files[0].name; }));
      f.color.addEventListener("input", () => f.style.setProperty("--c", f.color.value));
      f.addEventListener("submit", async (e) => {
        e.preventDefault();
        const r = await postForm(`/api/portal/${eventId}/teams/${f.dataset.teamForm}/save/`, new FormData(f));
        if (!r.ok) return TB.toast(r.error, "err", 6000);
        TB.toast("Team saved", "ok"); await refresh(); renderTeamEditors(true);
      });
    });
  }
  function updateCapInfo() {
    const cap = S.teams.reduce((a, t) => a + t.capacity, 0);
    $("capInfo").innerHTML = `${S.counts.total} members · capacity ${S.teams.map((t) => `<b style="color:${t.color}">${t.capacity}</b>`).join(" + ")} = <b class="${cap < S.counts.total ? "text-danger" : ""}">${cap}</b> (+1 captain each)`;
  }
  $("btnBalance").onclick = async () => {
    const r = await api("teams/balance/", { smaller_team: $("smallerTeam").value });
    if (!r.ok) return TB.toast(r.error, "err");
    TB.toast("Capacities: " + r.capacities.join(" / "), "ok"); await refresh(); renderTeamEditors(true);
  };

  /* ---------------- settings */
  $("settingsForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const d = Object.fromEntries(new FormData(e.target)); d.reserve_for_slots = e.target.reserve_for_slots.checked;
    const r = await api("settings/", d); TB.toast(r.ok ? "Rules saved" : r.error, r.ok ? "ok" : "err", 5000); refresh();
  });
  $("resetForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!(await confirmBox("Reset the whole auction?", "Every assignment and premium hold is cleared and all points are returned.", "Reset", "btn-danger"))) return;
    const r = await api("reset/", Object.fromEntries(new FormData(e.target)));
    TB.toast(r.ok ? "Auction reset" : r.error, r.ok ? "info" : "err", 5000); if (r.ok) e.target.reset(); refresh();
  });
  $("deleteForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!(await confirmBox("Delete this auction?", "Teams, members, photos and history are deleted permanently.", "Delete forever", "btn-danger"))) return;
    const r = await api("delete/", Object.fromEntries(new FormData(e.target)));
    if (r.ok) location.href = "/portal/"; else TB.toast(r.error, "err");
  });
})();
