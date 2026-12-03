/* Editor de lançamentos compostos: linhas dinâmicas e verificação de equilíbrio em tempo real.
   Os cálculos são feitos em cêntimos inteiros (nunca em vírgula flutuante). A validação
   definitiva é sempre feita no servidor. */
(function () {
  "use strict";
  const table = document.getElementById("lines-body");
  if (!table) return;
  const tpl = document.getElementById("line-template");
  const fmt = new Intl.NumberFormat("pt-MZ", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

  function toCents(text) {
    let t = String(text || "").replace(/\s| /g, "");
    if (!t) return 0;
    if (t.includes(",") && t.includes(".")) t = t.lastIndexOf(",") > t.lastIndexOf(".") ? t.replace(/\./g, "").replace(",", ".") : t.replace(/,/g, "");
    else t = t.replace(",", ".");
    if (!/^\d+(\.\d{0,2})?$/.test(t)) return NaN;
    const [i, d = ""] = t.split(".");
    return parseInt(i, 10) * 100 + parseInt((d + "00").slice(0, 2), 10);
  }
  const show = (c) => fmt.format(c / 100);

  function recalc() {
    let d = 0, c = 0, invalid = false;
    table.querySelectorAll("tr").forEach((tr) => {
      const dv = toCents(tr.querySelector("[name=line_debit]").value);
      const cv = toCents(tr.querySelector("[name=line_credit]").value);
      [tr.querySelector("[name=line_debit]"), tr.querySelector("[name=line_credit]")].forEach((inp) => {
        inp.classList.toggle("is-invalid", Number.isNaN(toCents(inp.value)));
      });
      if (Number.isNaN(dv) || Number.isNaN(cv)) { invalid = true; return; }
      d += dv; c += cv;
    });
    document.getElementById("total-debit").textContent = show(d);
    document.getElementById("total-credit").textContent = show(c);
    const pill = document.getElementById("balance-pill");
    const ok = !invalid && d === c && d > 0;
    pill.className = "balance-pill " + (ok ? "balance-ok" : "balance-bad");
    pill.textContent = invalid ? "Valores inválidos" : ok ? "Equilibrado"
      : d === 0 && c === 0 ? "Introduza os valores" : "Diferença: " + show(Math.abs(d - c));
    document.querySelectorAll("[data-needs-balance]").forEach((b) => { b.disabled = !ok; });
  }

  function addLine(values) {
    const row = tpl.content.firstElementChild.cloneNode(true);
    if (values) {
      row.querySelector("[name=line_account]").value = values.account || "";
      row.querySelector("[name=line_description]").value = values.description || "";
      row.querySelector("[name=line_debit]").value = values.debit || "";
      row.querySelector("[name=line_credit]").value = values.credit || "";
      row.querySelector("[name=line_cost_center]").value = values.cost_center || "";
    }
    table.appendChild(row);
    if (window.lucide) lucide.createIcons();
    return row;
  }

  table.addEventListener("input", (e) => {
    // escrever a débito limpa o crédito da mesma linha (e vice-versa)
    const tr = e.target.closest("tr");
    if (e.target.name === "line_debit" && e.target.value) tr.querySelector("[name=line_credit]").value = "";
    if (e.target.name === "line_credit" && e.target.value) tr.querySelector("[name=line_debit]").value = "";
    recalc();
  });
  table.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-remove]");
    if (!btn) return;
    if (table.children.length <= 2) { FA.toast("Um lançamento precisa de pelo menos duas linhas.", "warning"); return; }
    btn.closest("tr").remove();
    recalc();
  });
  document.getElementById("add-line").addEventListener("click", () => { addLine().querySelector("select").focus(); });
  document.getElementById("auto-balance").addEventListener("click", () => {
    // preenche a última linha vazia com a diferença
    let d = 0, c = 0;
    table.querySelectorAll("tr").forEach((tr) => { d += toCents(tr.querySelector("[name=line_debit]").value) || 0; c += toCents(tr.querySelector("[name=line_credit]").value) || 0; });
    if (d === c) return;
    let target = [...table.querySelectorAll("tr")].find((tr) => !tr.querySelector("[name=line_debit]").value && !tr.querySelector("[name=line_credit]").value) || addLine();
    const diff = Math.abs(d - c);
    const v = (Math.floor(diff / 100)) + "," + String(diff % 100).padStart(2, "0");
    target.querySelector(d > c ? "[name=line_credit]" : "[name=line_debit]").value = v;
    recalc();
  });

  const initial = JSON.parse(document.getElementById("initial-lines").textContent || "[]");
  (initial.length ? initial : [{}, {}]).forEach((l) => addLine(l));
  recalc();
})();
