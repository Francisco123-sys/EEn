// Aplicado no <head> para evitar o "flash" do tema errado.
(function () {
  var saved = null;
  try { saved = localStorage.getItem("fa-theme"); } catch (e) { /* armazenamento indisponível */ }
  var theme = saved || (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  document.documentElement.setAttribute("data-bs-theme", theme);
  try { if (localStorage.getItem("fa-sidebar") === "collapsed") document.documentElement.classList.add("pre-collapsed"); } catch (e) {}
})();
