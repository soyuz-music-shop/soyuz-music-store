// A test checkout can be opened only with a separately verified, unexpired bank order.
// Never commit payment URLs. A public copy of the page cannot initiate a transaction.
(() => {
  'use strict';
  const base = 'https://soyuz-music-shop.github.io/soyuz-music-store/test-1.html';
  const approved = {"test":true,"amountMinor":100,"currency":"643","quantity":1,"name":"Тест","delivery":false,"host":"checkout.ozon.ru","sha256":"db87b44fde26b1489bf98ae8e9de577e451b3c188118bf3645f0343bb59a18ff","until":1798551374000};
  const returned = new URLSearchParams(location.search).has('return');
  const fragment = location.hash.slice(1);
  if (location.search || location.hash) history.replaceState(null, '', location.pathname);
  if (location.href !== base) return;
  const notice = document.querySelector('[role="status"]');
  const bank = document.getElementById('bank');
  const pending = document.getElementById('pending');
  // A browser redirect cannot certify a payment or justify another attempt.
  if (returned) {
    document.querySelector('h1').textContent = 'Проверка платежа';
    notice.textContent = 'Статус платежа пока не подтверждён сайтом. Проверьте заказ в Ozon Банке перед повторной попыткой.';
    pending.hidden = true;
    return;
  }
  if (!approved || !fragment || fragment.length > 4096) return;
  function lock() {
    bank.removeAttribute('href');
    bank.hidden = true;
    pending.hidden = false;
    pending.textContent = 'Ссылка недоступна';
    notice.textContent = 'Срок ссылки истёк или ссылка уже открывалась. Проверьте статус заказа в Ozon Банке.';
  }
  async function enable() {
    if (approved.test !== true || approved.amountMinor !== 100 || approved.currency !== '643'
        || approved.quantity !== 1 || approved.name !== 'Тест' || approved.delivery !== false
        || !Number.isSafeInteger(approved.until) || approved.until <= Date.now()) return;
    const url = decodeURIComponent(fragment);
    if (/[\s\\]/.test(url)) return;
    const target = new URL(url);
    if (target.protocol !== 'https:' || target.username || target.password || target.port
        || !target.hostname.endsWith('.ozon.ru') || target.hostname !== approved.host) return;
    const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(url));
    const hash = Array.from(new Uint8Array(bytes), x => x.toString(16).padStart(2, '0')).join('');
    if (hash !== approved.sha256 || approved.until <= Date.now()) return;
    pending.hidden = true;
    bank.href = url;
    bank.hidden = false;
    notice.textContent = 'Откроется тестовая форма Ozon Pay без списания. Статус оплаты проверяется в Ozon Банке.';
    bank.addEventListener('click', event => {
      if (Date.now() >= approved.until) {
        event.preventDefault();
        lock();
      }
    });
    window.addEventListener('pagehide', lock, {once:true});
    setTimeout(lock, Math.min(approved.until - Date.now(), 2147483647));
  }
  enable().catch(lock);
})();
