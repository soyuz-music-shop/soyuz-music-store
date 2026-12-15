'use strict';
(() => {
  const year = String(new Date().getFullYear());
  document.querySelectorAll('[data-legal-year]').forEach(node => { node.textContent = year; });
  document.querySelectorAll('[data-offer-print]').forEach(button => { button.addEventListener('click', () => window.print()); });
})();
