/* Dashboard: carrega os indicadores por Fetch e desenha os gráficos (Chart.js). */
(function () {
  "use strict";
  const root = document.getElementById("dashboard");
  if (!root) return;
  const charts = {};
  const fmt = new Intl.NumberFormat("pt-MZ", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const compact = new Intl.NumberFormat("pt-MZ", { notation: "compact", maximumFractionDigits: 1 });
  // Os valores chegam como texto decimal; Number() só é usado para desenhar, nunca para cálculos contabilísticos.
  const n = (s) => (s === null || s === undefined ? null : Number(s));

  function palette() {
    const dark = document.documentElement.getAttribute("data-bs-theme") === "dark";
    return {
      text: dark ? "#94A3B8" : "#64748B", grid: dark ? "rgba(148,163,184,.12)" : "rgba(15,23,42,.06)",
      blue: "#2563EB", green: "#10B981", red: "#EF4444", orange: "#F59E0B",
      series: ["#2563EB", "#10B981", "#F59E0B", "#8B5CF6", "#EC4899", "#64748B"],
    };
  }

  function baseOptions(p, money = true) {
    return {
      responsive: true, maintainAspectRatio: false, interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { labels: { color: p.text, usePointStyle: true, boxWidth: 8, font: { family: "Inter" } } },
        tooltip: { callbacks: { label: (c) => `${c.dataset.label || c.label}: ${money ? fmt.format(c.parsed.y ?? c.parsed) + " MT" : c.parsed}` } },
      },
      scales: {
        x: { ticks: { color: p.text }, grid: { display: false } },
        y: { ticks: { color: p.text, callback: (v) => compact.format(v) }, grid: { color: p.grid }, border: { display: false } },
      },
    };
  }

  function draw(id, config) {
    if (charts[id]) charts[id].destroy();
    const el = document.getElementById(id);
    if (el) charts[id] = new Chart(el, config);
  }

  let last = null;
  function render(d) {
    last = d;
    const p = palette();
    // KPIs
    Object.entries(d.kpis).forEach(([k, v]) => {
      const el = root.querySelector(`[data-kpi="${k}"]`);
      if (!el) return;
      el.textContent = v.formatted;
      el.classList.remove("skeleton");
      if (k === "net_result") el.classList.toggle("text-neg", n(v.value) < 0), el.classList.toggle("text-pos", n(v.value) >= 0);
    });
    const check = root.querySelector("[data-balance-check]");
    if (check) {
      const ok = n(d.kpis.balance_check.value) === 0;
      check.innerHTML = ok ? '<i data-lucide="badge-check"></i> Activo = Passivo + Capital próprio' : '<i data-lucide="alert-triangle"></i> Diferença de equilíbrio: ' + FA.esc(d.kpis.balance_check.formatted);
      check.className = "small d-inline-flex align-items-center gap-1 " + (ok ? "text-pos" : "text-neg");
      lucide.createIcons();
    }
    root.querySelectorAll("[data-entries]").forEach((el) => { el.textContent = d.entries[el.dataset.entries] || 0; el.classList.remove("skeleton"); });
    root.querySelectorAll("[data-year]").forEach((el) => { el.textContent = d.monthly.year; });

    const opts = baseOptions(p);
    draw("chart-revexp", {
      type: "bar",
      data: { labels: d.monthly.labels, datasets: [
        { label: "Receitas", data: d.monthly.revenue.map(n), backgroundColor: p.blue, borderRadius: 6, maxBarThickness: 22 },
        { label: "Despesas", data: d.monthly.expense.map(n), backgroundColor: p.orange, borderRadius: 6, maxBarThickness: 22 },
      ] }, options: opts,
    });
    draw("chart-result", {
      type: "line",
      data: { labels: d.monthly.labels, datasets: [{
        label: "Resultado", data: d.monthly.result.map(n), borderColor: p.green, backgroundColor: "rgba(16,185,129,.12)",
        fill: true, tension: .35, pointRadius: 3, segment: { borderColor: (c) => (c.p1.parsed.y < 0 ? p.red : p.green) },
      }] }, options: Object.assign(baseOptions(p), { plugins: { legend: { display: false }, tooltip: opts.plugins.tooltip } }),
    });
    const exp = d.expenses;
    const expEmpty = document.getElementById("expenses-empty");
    if (expEmpty) expEmpty.classList.toggle("d-none", exp.length > 0);
    draw("chart-expenses", {
      type: "doughnut",
      data: { labels: exp.map((e) => e.label), datasets: [{ data: exp.map((e) => n(e.value)), backgroundColor: p.series, borderWidth: 0 }] },
      options: { responsive: true, maintainAspectRatio: false, cutout: "68%",
        plugins: { legend: { position: "bottom", labels: { color: p.text, usePointStyle: true, boxWidth: 8, font: { size: 11 } } },
          tooltip: { callbacks: { label: (c) => `${c.label}: ${fmt.format(c.parsed)} MT` } } } },
    });
    // Contadores (facturas vencidas, fiscal, auditoria, irregularidades, riscos, recomendações)
    const c = d.counters || {};
    const setC = (key, value, sub) => {
      const el = root.querySelector(`[data-counter="${key}"]`);
      if (!el) return;
      el.textContent = value; el.classList.remove("skeleton");
      const s = root.querySelector(`[data-counter-sub="${key}"]`);
      if (s) s.textContent = sub || " ";
    };
    if (c.overdue_invoices) setC("overdue_invoices", c.overdue_invoices.count, c.overdue_invoices.formatted);
    if (c.tax_pending) setC("tax_pending", c.tax_pending.count, (c.tax_pending.overdue ? c.tax_pending.overdue + " vencida(s) · " : "") + c.tax_pending.formatted);
    if ("audits_running" in c) setC("audits_running", c.audits_running);
    if (c.irregularities) setC("irregularities", c.irregularities.count, c.irregularities.critical + " de risco elevado/crítico");
    if ("critical_risks" in c) setC("critical_risks", c.critical_risks);
    if ("recommendations_pending" in c) setC("recommendations_pending", c.recommendations_pending, (c.recommendations_overdue || 0) + " atrasada(s)");

    if (d.cash_flow) {
      draw("chart-cash", { type: "bar", data: { labels: d.monthly.labels, datasets: [
        { label: "Entradas", data: d.cash_flow.in.map(n), backgroundColor: p.green, borderRadius: 6, maxBarThickness: 18 },
        { label: "Saídas", data: d.cash_flow.out.map(n), backgroundColor: p.red, borderRadius: 6, maxBarThickness: 18 },
      ] }, options: baseOptions(p) });
    }
    if (d.patrimony) {
      draw("chart-patrimony", { type: "line", data: { labels: d.monthly.labels, datasets: [
        { label: "Activos", data: d.patrimony.assets.map(n), borderColor: p.blue, tension: .3, pointRadius: 2 },
        { label: "Passivos", data: d.patrimony.liabilities.map(n), borderColor: p.red, tension: .3, pointRadius: 2 },
        { label: "Capital próprio", data: d.patrimony.equity.map(n), borderColor: p.green, tension: .3, pointRadius: 2 },
      ] }, options: baseOptions(p) });
    }
    const bEmpty = document.getElementById("budget-empty");
    if (bEmpty) bEmpty.classList.toggle("d-none", !!d.budget);
    const bPct = root.querySelector("[data-budget-pct]");
    if (bPct) bPct.textContent = d.budget && d.budget.pct !== null ? `${d.budget.pct}% executado` : "";
    if (d.budget) {
      draw("chart-budget", { type: "bar", data: { labels: d.budget.labels, datasets: [
        { label: "Pro-rata", data: d.budget.prorata.map(n), backgroundColor: "rgba(100,116,139,.35)", borderRadius: 4 },
        { label: "Realizado", data: d.budget.actual.map(n), backgroundColor: p.blue, borderRadius: 4 },
      ] }, options: Object.assign(baseOptions(p), { indexAxis: "y", scales: { x: { ticks: { color: p.text, callback: (v) => compact.format(v) }, grid: { color: p.grid } }, y: { ticks: { color: p.text }, grid: { display: false } } },
        plugins: { legend: { labels: { color: p.text, usePointStyle: true, boxWidth: 8 } }, tooltip: { callbacks: { label: (cx) => `${cx.dataset.label}: ${fmt.format(cx.parsed.x)} MT` } } } }) });
    }
    if (d.audit_status) {
      draw("chart-audits", { type: "doughnut", data: { labels: d.audit_status.map((x) => x.label), datasets: [{ data: d.audit_status.map((x) => x.count), backgroundColor: ["#94A3B8", p.blue, p.orange, p.green], borderWidth: 0 }] },
        options: { responsive: true, maintainAspectRatio: false, cutout: "65%", plugins: { legend: { position: "bottom", labels: { color: p.text, usePointStyle: true, boxWidth: 8 } } } } });
    }
    if (d.findings_trend) {
      draw("chart-findings", { type: "bar", data: { labels: d.monthly.labels, datasets: [
        { label: "Identificadas", data: d.findings_trend.opened, backgroundColor: p.orange, borderRadius: 4 },
        { label: "Encerradas", data: d.findings_trend.closed, backgroundColor: p.green, borderRadius: 4 },
      ] }, options: Object.assign(baseOptions(p, false), { scales: { x: { ticks: { color: p.text }, grid: { display: false } }, y: { ticks: { color: p.text, precision: 0 }, beginAtZero: true, grid: { color: p.grid } } } }) });
    }

    if (d.risks) {
      draw("chart-risks", {
        type: "bar",
        data: { labels: d.risks.map((r) => r.label), datasets: [{ label: "Riscos abertos", data: d.risks.map((r) => r.count), backgroundColor: ["#10B981", "#EAB308", "#F97316", "#DC2626"], borderRadius: 6, maxBarThickness: 40 }] },
        options: Object.assign(baseOptions(p, false), { plugins: { legend: { display: false } }, scales: { x: { ticks: { color: p.text }, grid: { display: false } }, y: { ticks: { color: p.text, precision: 0 }, grid: { color: p.grid }, beginAtZero: true } } }),
      });
    }
  }

  function load() {
    const form = document.getElementById("period-form");
    const qs = new URLSearchParams(new FormData(form)).toString();
    root.querySelectorAll("[data-kpi]").forEach((el) => el.classList.add("skeleton"));
    FA.fetchJSON("/api/dashboard?" + qs).then(render).catch((e) => FA.toast("Não foi possível carregar os indicadores: " + e.message, "danger"));
    history.replaceState(null, "", "?" + qs);
  }

  // Presets de período
  const iso = (d) => d.toISOString().slice(0, 10);
  document.querySelectorAll("[data-preset]").forEach((btn) => btn.addEventListener("click", () => {
    const now = new Date(); const y = now.getFullYear(); const m = now.getMonth();
    let s, e = now;
    switch (btn.dataset.preset) {
      case "day": s = now; break;
      case "week": s = new Date(y, m, now.getDate() - ((now.getDay() + 6) % 7)); break;
      case "month": s = new Date(y, m, 1); break;
      case "quarter": s = new Date(y, Math.floor(m / 3) * 3, 1); break;
      case "semester": s = new Date(y, m < 6 ? 0 : 6, 1); break;
      case "year": s = new Date(y, 0, 1); break;
      case "last-year": s = new Date(y - 1, 0, 1); e = new Date(y - 1, 11, 31); break;
    }
    const off = (d) => new Date(d.getTime() - d.getTimezoneOffset() * 60000);
    document.querySelector("[name=start]").value = iso(off(s));
    document.querySelector("[name=end]").value = iso(off(e));
    document.querySelectorAll("[data-preset]").forEach((b) => b.classList.toggle("active", b === btn));
    load();
  }));
  document.getElementById("period-form").addEventListener("submit", (e) => { e.preventDefault(); load(); });
  document.querySelectorAll("#period-form input[type=date]").forEach((i) => i.addEventListener("change", load));
  document.addEventListener("fa:theme", () => last && render(last));
  load();
})();
