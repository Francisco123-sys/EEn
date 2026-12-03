/* FINANCE PRO — comportamento global */
(function () {
  "use strict";
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content;
  window.FA = window.FA || {};

  FA.fetchJSON = async function (url, options = {}) {
    const opts = Object.assign({ headers: {} }, options);
    opts.headers["Accept"] = "application/json";
    if (opts.method && opts.method !== "GET") opts.headers["X-CSRFToken"] = csrf;
    const res = await fetch(url, opts);
    if (res.status === 401 || res.redirected) { window.location.reload(); throw new Error("Sessão expirada"); }
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).message || "Erro " + res.status);
    return res.json();
  };

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  FA.esc = esc;

  FA.toast = function (message, level = "info") {
    const icons = { success: "check-circle-2", danger: "alert-octagon", warning: "alert-triangle", info: "info" };
    const tones = { success: "tone-green", danger: "tone-red", warning: "tone-orange", info: "tone-blue" };
    const el = document.createElement("div");
    el.className = "toast align-items-center";
    el.setAttribute("role", level === "danger" ? "alert" : "status");
    el.innerHTML = `<div class="d-flex align-items-start gap-2 p-3">
        <span class="kpi-icon ${tones[level] || "tone-blue"}"><i data-lucide="${icons[level] || "info"}"></i></span>
        <div class="flex-grow-1 small pt-1">${esc(message)}</div>
        <button type="button" class="btn-close btn-sm" data-bs-dismiss="toast" aria-label="Fechar"></button></div>`;
    document.getElementById("toasts").appendChild(el);
    if (window.lucide) lucide.createIcons();
    const t = new bootstrap.Toast(el, { delay: level === "danger" ? 9000 : 5000 });
    el.addEventListener("hidden.bs.toast", () => el.remove());
    t.show();
  };

  document.addEventListener("DOMContentLoaded", () => {
    if (window.lucide) lucide.createIcons();

    // Mensagens do servidor -> toasts
    document.querySelectorAll("#flash-data [data-level]").forEach((n) => FA.toast(n.textContent, n.dataset.level));

    // Tema
    document.getElementById("theme-toggle")?.addEventListener("click", () => {
      const next = document.documentElement.getAttribute("data-bs-theme") === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-bs-theme", next);
      try { localStorage.setItem("fa-theme", next); } catch (e) {}
      document.dispatchEvent(new CustomEvent("fa:theme", { detail: next }));
    });

    // Sidebar
    if (document.documentElement.classList.contains("pre-collapsed")) document.body.classList.add("sidebar-collapsed");
    document.getElementById("sidebar-toggle")?.addEventListener("click", () => {
      if (window.innerWidth < 992) { document.body.classList.toggle("sidebar-open"); return; }
      document.body.classList.toggle("sidebar-collapsed");
      try { localStorage.setItem("fa-sidebar", document.body.classList.contains("sidebar-collapsed") ? "collapsed" : "open"); } catch (e) {}
    });
    document.querySelector(".fa-backdrop")?.addEventListener("click", () => document.body.classList.remove("sidebar-open"));

    // Filtros com pesquisa em tempo real (submissão automática com debounce)
    document.querySelectorAll("form[data-autosubmit]").forEach((form) => {
      let timer;
      form.querySelectorAll("input[type=search], input[type=text]").forEach((i) =>
        i.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => form.requestSubmit(), 450); }));
      form.querySelectorAll("select, input[type=date], input[type=checkbox]").forEach((i) =>
        i.addEventListener("change", () => form.requestSubmit()));
      // manter o cursor no campo de pesquisa após recarregar
      const s = form.querySelector("input[type=search]");
      if (s && s.value && document.activeElement === document.body) { s.focus(); s.setSelectionRange(s.value.length, s.value.length); }
    });

    // Confirmação antes de acções sensíveis
    document.querySelectorAll("form[data-confirm]").forEach((form) => {
      form.addEventListener("submit", (ev) => {
        if (form.dataset.confirmed) return;
        ev.preventDefault();
        const modal = document.getElementById("confirm-modal");
        modal.querySelector(".modal-body p").textContent = form.dataset.confirm;
        const ok = modal.querySelector("[data-ok]");
        const m = bootstrap.Modal.getOrCreateInstance(modal);
        ok.onclick = () => { form.dataset.confirmed = "1"; m.hide(); form.requestSubmit(); };
        m.show();
      });
    });

    // Confirmação num botão específico (formulários com várias acções)
    document.querySelectorAll("button[data-confirm-submit]").forEach((btn) => {
      btn.addEventListener("click", (ev) => {
        if (btn.dataset.confirmed) return;
        ev.preventDefault();
        const modal = document.getElementById("confirm-modal");
        modal.querySelector(".modal-body p").textContent = btn.dataset.confirmSubmit;
        const m = bootstrap.Modal.getOrCreateInstance(modal);
        modal.querySelector("[data-ok]").onclick = () => { btn.dataset.confirmed = "1"; m.hide(); btn.click(); };
        m.show();
      });
    });

    // Botões de submissão: estado de carregamento
    document.querySelectorAll("form").forEach((form) => form.addEventListener("submit", (ev) => {
      if (ev.defaultPrevented) return;
      const btn = ev.submitter;
      if (btn && btn.matches(".btn") && !form.hasAttribute("data-autosubmit") && !btn.hasAttribute("formtarget")) {
        setTimeout(() => { btn.disabled = true; btn.insertAdjacentHTML("afterbegin", '<span class="spinner-border spinner-border-sm"></span>'); }, 0);
      }
    }));

    // Centro de notificações: marcar como lida ao abrir o registo associado
    document.querySelectorAll("a[data-notification]").forEach((a) => a.addEventListener("click", async (ev) => {
      ev.preventDefault();
      await FA.fetchJSON(`/api/notificacoes/${a.dataset.notification}/lida`, { method: "POST" }).catch(() => {});
      window.location = a.getAttribute("href");
    }));

    document.querySelectorAll("[data-print]").forEach((b) => b.addEventListener("click", () => window.print()));

    setupSearch();
    setupNotifications();
  });

  // ---------- pesquisa global ----------
  function setupSearch() {
    const input = document.getElementById("global-search");
    const box = document.getElementById("search-results");
    if (!input || !box) return;
    let timer, active = -1;
    const render = (items) => {
      active = -1;
      if (!items.length) { box.innerHTML = `<div class="p-3 small text-muted">Sem resultados.</div>`; box.classList.add("show"); return; }
      box.innerHTML = items.map((r) => `<a href="${esc(r.url)}"><span class="badge text-bg-light border">${esc(r.type)}</span><span class="text-truncate">${esc(r.title)}</span></a>`).join("");
      box.classList.add("show");
    };
    input.addEventListener("input", () => {
      clearTimeout(timer);
      const q = input.value.trim();
      if (q.length < 2) { box.classList.remove("show"); return; }
      box.innerHTML = `<div class="p-3"><div class="skeleton" style="height:14px"></div><div class="skeleton mt-2" style="height:14px;width:70%"></div></div>`;
      box.classList.add("show");
      timer = setTimeout(() => FA.fetchJSON("/api/pesquisa?q=" + encodeURIComponent(q)).then((d) => render(d.results)).catch(() => render([])), 250);
    });
    input.addEventListener("keydown", (e) => {
      const links = [...box.querySelectorAll("a")];
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        active = (active + (e.key === "ArrowDown" ? 1 : -1) + links.length) % links.length;
        links.forEach((l, i) => l.classList.toggle("active", i === active));
      } else if (e.key === "Enter" && links[Math.max(active, 0)]) {
        e.preventDefault(); window.location = links[Math.max(active, 0)].href;
      } else if (e.key === "Escape") { box.classList.remove("show"); input.blur(); }
    });
    document.addEventListener("click", (e) => { if (!box.contains(e.target) && e.target !== input) box.classList.remove("show"); });
    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); input.focus(); }
    });
  }

  // ---------- notificações ----------
  function setupNotifications() {
    const btn = document.getElementById("notif-toggle");
    const list = document.getElementById("notif-list");
    if (!btn || !list) return;
    btn.addEventListener("show.bs.dropdown", () => {
      FA.fetchJSON("/api/notificacoes").then((d) => {
        if (!d.items.length) { list.innerHTML = `<div class="empty py-4"><i data-lucide="bell-off"></i><div class="small">Sem notificações.</div></div>`; lucide.createIcons(); return; }
        list.innerHTML = d.items.map((n) => `<a href="${esc(n.link || "#")}" data-id="${n.id}" class="dropdown-item py-2 ${n.read ? "" : "fw-semibold"}" style="white-space:normal">
            <div class="d-flex justify-content-between gap-2"><span>${esc(n.title)}</span>${n.read ? "" : '<span class="badge rounded-pill text-bg-primary">novo</span>'}</div>
            <div class="small text-muted fw-normal">${esc(n.message || "")}</div><div class="small text-muted fw-normal">${esc(n.date)}</div></a>`).join("");
        list.querySelectorAll("a[data-id]").forEach((a) => a.addEventListener("click", async (ev) => {
          ev.preventDefault();
          await FA.fetchJSON(`/api/notificacoes/${a.dataset.id}/lida`, { method: "POST" }).catch(() => {});
          if (a.getAttribute("href") !== "#") window.location = a.getAttribute("href"); else a.classList.remove("fw-semibold");
        }));
      }).catch(() => { list.innerHTML = `<div class="p-3 small text-danger">Não foi possível carregar as notificações.</div>`; });
    });
  }
})();
