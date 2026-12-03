/* Gráficos das páginas de módulo. Os dados chegam em <script type="application/json"> (compatível com a CSP). */
(function () {
  "use strict";
  if (!window.Chart) return;
  const dark = () => document.documentElement.getAttribute("data-bs-theme") === "dark";
  const text = () => (dark() ? "#94A3B8" : "#64748B");
  const grid = () => (dark() ? "rgba(148,163,184,.12)" : "rgba(15,23,42,.06)");
  const fmt = new Intl.NumberFormat("pt-MZ", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const compact = new Intl.NumberFormat("pt-MZ", { notation: "compact", maximumFractionDigits: 1 });
  const data = (id) => { const el = document.getElementById(id); return el ? JSON.parse(el.textContent) : null; };
  const n = (a) => a.map((v) => (v === null ? null : Number(v)));
  const axes = (money = true) => ({
    x: { ticks: { color: text() }, grid: { display: false } },
    y: { ticks: { color: text(), callback: (v) => (money ? compact.format(v) : v) }, grid: { color: grid() }, beginAtZero: true },
  });
  const legend = { labels: { color: text(), usePointStyle: true, boxWidth: 8 } };
  const tip = { callbacks: { label: (c) => `${c.dataset.label}: ${fmt.format(c.parsed.y)} MT` } };
  const charts = [];
  function render() {
    charts.splice(0).forEach((c) => c.destroy());
    const f = data("forecast-data");
    if (f && document.getElementById("forecast-chart")) {
      charts.push(new Chart(document.getElementById("forecast-chart"), {
        data: { labels: f.labels, datasets: [
          { type: "bar", label: "Recebimentos", data: n(f.in), backgroundColor: "#10B981", borderRadius: 4 },
          { type: "bar", label: "Pagamentos", data: n(f.out).map((v) => -v), backgroundColor: "#F59E0B", borderRadius: 4 },
          { type: "line", label: "Saldo previsto", data: n(f.balance), borderColor: "#2563EB", tension: .3, pointRadius: 2 },
        ] },
        options: { responsive: true, maintainAspectRatio: false, plugins: { legend, tooltip: tip }, scales: axes() },
      }));
    }
    const b = data("budget-data");
    if (b && document.getElementById("budget-chart")) {
      charts.push(new Chart(document.getElementById("budget-chart"), {
        type: "bar",
        data: { labels: b.labels, datasets: [
          { label: "Orçamento", data: n(b.budget), backgroundColor: "rgba(100,116,139,.35)", borderRadius: 4 },
          { label: "Pro-rata", data: n(b.prorata), backgroundColor: "rgba(37,99,235,.35)", borderRadius: 4 },
          { label: "Realizado", data: n(b.actual), backgroundColor: "#2563EB", borderRadius: 4 },
        ] },
        options: { indexAxis: "y", responsive: true, maintainAspectRatio: false, plugins: { legend, tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${fmt.format(c.parsed.x)} MT` } } },
          scales: { x: { ticks: { color: text(), callback: (v) => compact.format(v) }, grid: { color: grid() } }, y: { ticks: { color: text() }, grid: { display: false } } } },
      }));
    }
    const h = data("health-data");
    if (h && document.getElementById("health-gauge")) {
      const score = h.score;
      charts.push(new Chart(document.getElementById("health-gauge"), {
        type: "doughnut",
        data: { datasets: [{ data: score === null ? [0, 100] : [score, 100 - score],
          backgroundColor: [score === null ? "#CBD5E1" : score >= 75 ? "#10B981" : score >= 50 ? "#F59E0B" : "#EF4444", dark() ? "#1E293B" : "#E2E8F0"], borderWidth: 0 }] },
        options: { rotation: -90, circumference: 180, cutout: "75%", responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false }, tooltip: { enabled: false } } },
      }));
      charts.push(new Chart(document.getElementById("health-history"), {
        type: "line",
        data: { labels: h.history.map((x) => x[0]), datasets: [{ label: "Pontuação", data: h.history.map((x) => x[1]), borderColor: "#2563EB", backgroundColor: "rgba(37,99,235,.1)", fill: true, tension: .3, spanGaps: false }] },
        options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { x: { ticks: { color: text() }, grid: { display: false } }, y: { min: 0, max: 100, ticks: { color: text() }, grid: { color: grid() } } } },
      }));
    }
    const p = data("payroll-data");
    if (p && document.getElementById("payroll-chart")) {
      charts.push(new Chart(document.getElementById("payroll-chart"), {
        type: "doughnut",
        data: { labels: p.labels, datasets: [{ data: n(p.values), backgroundColor: ["#2563EB", "#10B981", "#F59E0B", "#8B5CF6", "#EC4899", "#64748B"], borderWidth: 0 }] },
        options: { responsive: true, maintainAspectRatio: false, cutout: "65%", plugins: { legend: { position: "bottom", labels: { color: text(), boxWidth: 8, usePointStyle: true } },
          tooltip: { callbacks: { label: (c) => `${c.label}: ${fmt.format(c.parsed)} MT` } } } },
      }));
    }
  }
  render();
  document.addEventListener("fa:theme", render);
})();
