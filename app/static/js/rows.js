/* Linhas repetidas simples (orçamento). */
(function () {
  const body = document.getElementById("bi-body"), tpl = document.getElementById("bi-template"), add = document.getElementById("add-bi");
  if (!body || !tpl || !add) return;
  add.addEventListener("click", () => { body.appendChild(tpl.content.firstElementChild.cloneNode(true)); if (window.lucide) lucide.createIcons(); });
  body.addEventListener("click", (e) => { const b = e.target.closest("[data-remove-row]"); if (b) b.closest("tr").remove(); });
  if (!body.children.length) add.click();
})();
