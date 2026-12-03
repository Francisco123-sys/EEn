/* Pequenas ajudas de formulário (pré-visualização do total líquido + IVA). */
(function () {
  const out = document.getElementById("exp-total");
  if (!out) return;
  const fmt = new Intl.NumberFormat("pt-MZ", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const num = (s) => {
    s = String(s || "").replace(/\s| /g, "");
    if (s.includes(",") && s.includes(".")) s = s.lastIndexOf(",") > s.lastIndexOf(".") ? s.replace(/\./g, "").replace(",", ".") : s.replace(/,/g, "");
    else s = s.replace(",", ".");
    const n = Number(s || 0);
    return Number.isFinite(n) ? Math.round(n * 100) : NaN;
  };
  const net = document.getElementById("net"), tax = document.getElementById("tax_amount");
  const upd = () => {
    const a = num(net.value), b = num(tax.value);
    out.textContent = Number.isNaN(a) || Number.isNaN(b) ? "Valor inválido" : fmt.format((a + b) / 100);
  };
  [net, tax].forEach((i) => i && i.addEventListener("input", upd));
  upd();
})();
