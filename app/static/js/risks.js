document.querySelectorAll('[data-bs-toggle="popover"]').forEach((el) => new bootstrap.Popover(el));
// Pré-visualização do nível no formulário
(function () {
  const out = document.getElementById("score-preview");
  if (!out) return;
  const band = (s) => (s >= 20 ? ["critical", "Crítico"] : s >= 12 ? ["high", "Elevado"] : s >= 6 ? ["moderate", "Moderado"] : ["low", "Baixo"]);
  function upd() {
    [["probability", "impact", "inh"], ["residual_probability", "residual_impact", "res"]].forEach(([p, i, id]) => {
      const s = (+document.getElementById(p).value || 0) * (+document.getElementById(i).value || 0);
      const el = document.getElementById(id);
      const [cls, label] = band(s);
      el.className = "band band-" + cls;
      el.textContent = s ? `${s} · ${label}` : "—";
    });
  }
  document.querySelectorAll("#probability,#impact,#residual_probability,#residual_impact").forEach((e) => e.addEventListener("input", upd));
  upd();
})();
