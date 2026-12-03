/* Linhas de compra de mercadorias. Os totais definitivos são calculados no servidor. */
(function () {
  "use strict";
  const body = document.getElementById("lines-body");
  if (!body) return;
  const tpl = document.getElementById("line-template");
  const fmt = new Intl.NumberFormat("pt-MZ", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const num = (t) => {
    let s = String(t || "").replace(/\s/g, "");
    if (s.includes(",") && s.includes(".")) s = s.lastIndexOf(",") > s.lastIndexOf(".") ? s.replace(/\./g, "").replace(",", ".") : s.replace(/,/g, "");
    else s = s.replace(",", ".");
    const n = Number(s || 0);
    return Number.isFinite(n) ? n : 0;
  };
  const tax = document.getElementById("tax_amount");

  function recalc() {
    let net = 0;
    body.querySelectorAll("tr").forEach((tr) => {
      const total = Math.round(num(tr.querySelector("[name=item_quantity]").value) * num(tr.querySelector("[name=item_cost]").value) * 100);
      net += total;
      tr.querySelector(".line-total").textContent = fmt.format(total / 100);
    });
    document.getElementById("p-net").textContent = fmt.format(net / 100);
    document.getElementById("p-total").textContent = fmt.format((net + Math.round(num(tax.value) * 100)) / 100);
  }

  function add(v) {
    const row = tpl.content.firstElementChild.cloneNode(true);
    if (v) {
      row.querySelector("[name=item_product]").value = v.product || "";
      row.querySelector("[name=item_quantity]").value = v.quantity || "1";
      row.querySelector("[name=item_cost]").value = v.cost || "";
    }
    body.appendChild(row);
    if (window.lucide) lucide.createIcons();
  }

  body.addEventListener("input", recalc);
  body.addEventListener("change", (e) => {
    if (e.target.name === "item_product") {
      const cost = e.target.selectedOptions[0].dataset.cost;
      const input = e.target.closest("tr").querySelector("[name=item_cost]");
      if (cost && Number(cost) > 0) input.value = cost.replace(".", ",");
    }
    recalc();
  });
  body.addEventListener("click", (e) => {
    const b = e.target.closest("[data-remove]");
    if (!b || body.children.length <= 1) return;
    b.closest("tr").remove();
    recalc();
  });
  tax.addEventListener("input", recalc);
  document.getElementById("add-line").addEventListener("click", () => add());

  const initial = JSON.parse(document.getElementById("initial-lines").textContent || "[]");
  (initial.length ? initial : [null]).forEach(add);
  recalc();
})();
