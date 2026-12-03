/* Editor de facturas: linhas dinâmicas e pré-visualização dos totais (em cêntimos inteiros).
   Os valores definitivos são sempre recalculados no servidor. */
(function () {
  "use strict";
  const body = document.getElementById("items-body");
  if (!body) return;
  const tpl = document.getElementById("item-template");
  const rates = JSON.parse(document.getElementById("tax-rates").textContent || "{}");
  const fmt = new Intl.NumberFormat("pt-MZ", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const num = (t) => {
    let s = String(t || "").replace(/\s| /g, "");
    if (s.includes(",") && s.includes(".")) s = s.lastIndexOf(",") > s.lastIndexOf(".") ? s.replace(/\./g, "").replace(",", ".") : s.replace(/,/g, "");
    else s = s.replace(",", ".");
    const n = Number(s);
    return Number.isFinite(n) ? n : NaN;
  };
  const cents = (x) => Math.round(x * 100);

  function recalc() {
    let net = 0, tax = 0;
    body.querySelectorAll("tr").forEach((tr) => {
      const q = num(tr.querySelector("[name=item_quantity]").value), p = num(tr.querySelector("[name=item_price]").value);
      const d = num(tr.querySelector("[name=item_discount]").value) || 0;
      const r = Number(rates[tr.querySelector("[name=item_tax]").value] || 0);
      if (Number.isNaN(q) || Number.isNaN(p)) { tr.querySelector(".item-total").textContent = "—"; return; }
      const gross = cents(q * p), disc = Math.round(gross * d / 100), lineNet = gross - disc,
        lineTax = Math.round(lineNet * r / 100);
      net += lineNet; tax += lineTax;
      tr.querySelector(".item-total").textContent = fmt.format((lineNet + lineTax) / 100);
    });
    document.getElementById("t-net").textContent = fmt.format(net / 100);
    document.getElementById("t-tax").textContent = fmt.format(tax / 100);
    document.getElementById("t-total").textContent = fmt.format((net + tax) / 100);
  }

  function add(v) {
    const row = tpl.content.firstElementChild.cloneNode(true);
    if (v) {
      row.querySelector("[name=item_product]").value = v.product || "";
      row.querySelector("[name=item_description]").value = v.description || "";
      row.querySelector("[name=item_quantity]").value = v.quantity || "1";
      row.querySelector("[name=item_price]").value = v.price || "";
      row.querySelector("[name=item_discount]").value = v.discount || "0";
      if (v.tax !== undefined) row.querySelector("[name=item_tax]").value = v.tax || "";
      if (v.account) row.querySelector("[name=item_account]").value = v.account;
    } else {
      const first = row.querySelector("[name=item_tax] option[value]:not([value=''])");
      if (first) row.querySelector("[name=item_tax]").value = first.value;  // IVA por omissão
    }
    body.appendChild(row);
    if (window.lucide) lucide.createIcons();
    return row;
  }

  body.addEventListener("change", (e) => {
    if (e.target.name !== "item_product" || !e.target.value) return;
    const opt = e.target.selectedOptions[0], tr = e.target.closest("tr");
    tr.querySelector("[name=item_description]").value = opt.dataset.name;
    if (Number(opt.dataset.price) > 0) tr.querySelector("[name=item_price]").value = opt.dataset.price.replace(".", ",");
    tr.querySelector("[name=item_tax]").value = opt.dataset.tax;
  });
  body.addEventListener("input", recalc);
  body.addEventListener("change", recalc);
  body.addEventListener("click", (e) => {
    const b = e.target.closest("[data-remove]");
    if (!b) return;
    if (body.children.length <= 1) { FA.toast("O documento precisa de pelo menos uma linha.", "warning"); return; }
    b.closest("tr").remove(); recalc();
  });
  document.getElementById("add-item").addEventListener("click", () => add().querySelector("input").focus());

  // Tipo de documento: referência só para NC/ND; vencimento a partir do prazo do cliente
  const type = document.getElementById("doc_type"), wrap = document.getElementById("related-wrap");
  const syncType = () => { wrap.style.display = ["NC", "ND"].includes(type.value) ? "" : "none"; };
  type.addEventListener("change", syncType); syncType();
  const client = document.getElementById("client_id"), date = document.getElementById("date"), due = document.getElementById("due_date");
  const syncDue = () => {
    const opt = client.selectedOptions[0];
    if (!opt || !opt.dataset.terms || !date.value) return;
    const d = new Date(date.value + "T00:00:00"); d.setDate(d.getDate() + Number(opt.dataset.terms));
    due.value = d.toISOString().slice(0, 10);
  };
  client.addEventListener("change", syncDue); date.addEventListener("change", syncDue);
  if (!due.value) syncDue();

  const initial = JSON.parse(document.getElementById("initial-items").textContent || "[]");
  (initial.length ? initial : [null]).forEach(add);
  recalc();
})();
