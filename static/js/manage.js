/* Administration portal helpers: theme, confirmation dialogs, member selection, drag & drop. */
(function () {
  "use strict";
  const root = document.documentElement;
  const btn = document.getElementById("themeToggle");
  const paint = () => { if (btn) btn.innerHTML = root.getAttribute("data-bs-theme") === "dark" ? '<i class="bi bi-sun"></i>' : '<i class="bi bi-moon-stars"></i>'; };
  if (btn) btn.addEventListener("click", () => {
    const next = root.getAttribute("data-bs-theme") === "dark" ? "light" : "dark";
    root.setAttribute("data-bs-theme", next); TB.store.set("theme", next); paint();
  });
  paint();

  /* Promise-based confirmation modal used for destructive / financial actions. */
  TB.confirm = (title, html, okLabel = "Confirm", okClass = "btn-danger") => new Promise((resolve) => {
    const el = document.getElementById("confirmModal");
    if (!el) return resolve(window.confirm(title));
    el.querySelector("#confirmTitle").textContent = title;
    el.querySelector("#confirmBody").innerHTML = html;
    const ok = el.querySelector("#confirmOk");
    ok.textContent = okLabel; ok.className = "btn " + okClass;
    const modal = bootstrap.Modal.getOrCreateInstance(el);
    let done = false;
    const finish = (v) => { if (!done) { done = true; resolve(v); } };
    ok.onclick = () => { finish(true); modal.hide(); };
    el.addEventListener("hidden.bs.modal", () => finish(false), { once: true });
    modal.show();
  });

  /* <form data-confirm="message"> → modal before submit */
  document.addEventListener("submit", async (e) => {
    const form = e.target;
    if (!form.dataset.confirm || form.dataset.confirmed) return;
    e.preventDefault();
    const ok = await TB.confirm(form.dataset.confirmTitle || "Please confirm", TB.esc(form.dataset.confirm), form.dataset.confirmOk || "Confirm",
      form.dataset.confirmClass || "btn-danger");
    if (ok) { form.dataset.confirmed = "1"; const c = form.querySelector("[name=confirm]"); if (c) c.value = "1"; form.submit(); }
  });

  /* Member bulk selection */
  const all = document.getElementById("selectAll");
  const update = () => {
    const n = TB.$$(".member-check:checked").length;
    const bar = document.getElementById("bulkBar");
    if (bar) { bar.classList.toggle("d-none", n === 0); const c = bar.querySelector(".count"); if (c) c.textContent = n; }
  };
  if (all) all.addEventListener("change", () => { TB.$$(".member-check").forEach((c) => (c.checked = all.checked)); update(); });
  document.addEventListener("change", (e) => { if (e.target.classList && e.target.classList.contains("member-check")) update(); });

  /* Drag & drop zones */
  TB.$$(".tb-drop").forEach((zone) => {
    const input = zone.querySelector("input[type=file]");
    const label = zone.querySelector(".drop-label");
    const show = () => { if (label && input.files.length) label.textContent = Array.from(input.files).map((f) => f.name).slice(0, 4).join(", ") + (input.files.length > 4 ? ` +${input.files.length - 4} more` : ""); };
    ["dragenter", "dragover"].forEach((ev) => zone.addEventListener(ev, (e) => { e.preventDefault(); zone.classList.add("drag"); }));
    ["dragleave", "drop"].forEach((ev) => zone.addEventListener(ev, (e) => { e.preventDefault(); zone.classList.remove("drag"); }));
    zone.addEventListener("drop", (e) => { if (input && e.dataTransfer.files.length) { input.files = e.dataTransfer.files; show(); } });
    if (input) input.addEventListener("change", show);
  });

  /* Image preview for single uploads */
  TB.$$("input[type=file][data-preview]").forEach((inp) => inp.addEventListener("change", () => {
    const img = document.querySelector(inp.dataset.preview);
    if (img && inp.files[0]) { img.src = URL.createObjectURL(inp.files[0]); img.classList.remove("d-none"); }
  }));
})();
