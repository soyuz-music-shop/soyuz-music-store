'use strict';
(() => {
  const year = String(new Date().getFullYear());
  document.querySelectorAll('[data-legal-year]').forEach(node => { node.textContent = year; });
  document.querySelectorAll('[data-offer-print]').forEach(button => { button.addEventListener('click', () => window.print()); });
})();

(() => {
  const box = document.createElement('section');
  box.className = 'cookie-notice';
  box.setAttribute('aria-labelledby','cookie-title');
  box.innerHTML = '<div><strong id="cookie-title">Файлы cookie</strong><p>Для входа и корзины нужны cookie и хранилище браузера. С вашего разрешения мы также запомним выбранную тему. <a href="/privacy.html#cookies" target="_blank" rel="noopener noreferrer">Подробнее</a></p></div><div class="cookie-actions"><button type="button" value="essential">Только необходимые</button><button type="button" value="all">Принять все</button></div>';
  const syncChoice = () => { box.hidden = Boolean(window.storeChoice()); };
  syncChoice();
  document.body.append(box);
  const settings = document.querySelector('[data-cookie-settings]');
  settings.addEventListener('click', () => {
    box.hidden = false;
    box.querySelector('button').focus();
  });
  box.addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button) return;
    try {
      localStorage.setItem('soyuz-cookie-v1', JSON.stringify({mode:button.value,until:Date.now()+180*86400000}));
      if (button.value === 'all') localStorage.setItem('soyuz-theme',document.documentElement.dataset.theme);
      else localStorage.removeItem('soyuz-theme');
    } catch (_) {}
    box.hidden = true;
    if (settings.getBoundingClientRect().top < innerHeight) settings.focus({preventScroll:true});
  });
  window.addEventListener('pageshow', syncChoice);
  window.addEventListener('storage',e=>{
    if(e.key==='soyuz-cookie-v1'||e.key===null) syncChoice();
  });
})();
