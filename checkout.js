// Public Store API only. Ozon credentials, delivery and payment verification stay on the server.
(() => {
  'use strict';
  const available = location.origin === 'https://shop.soyuz-music.ru'
    || (['http:', 'https:'].includes(location.protocol) && ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname));
  const uuid = value => typeof value === 'string' && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(value);
  const paymentText = {
    pending: 'Ожидаем подтверждение', paid: 'Оплачено', failed: 'Оплата не прошла',
    expired: 'Срок оплаты истёк', partial_refund: 'Частичный возврат', refunded: 'Деньги возвращены',
    review: 'Проверяем платёж'
  };
  const stateText = {
    created: 'Создан', awaiting_payment: 'Ждёт оплаты', processing: 'В обработке',
    cancelled: 'Отменён', complete: 'Выполнен', review: 'На проверке'
  };
  const stockText = {
    ozon: 'Учёт в Ozon', pending_inventory: 'Проверяем наличие', inventory_confirmed: 'Подтверждено',
    inventory_rejected: 'Нет в наличии', cancelled: 'Резерв снят', handed_off: 'Передано в доставку',
    return_requested: 'Ожидаем возврат'
  };
  const deliveryText = {
    pending: 'Ожидает оформления', draft: 'Готовим отправление', packing: 'Упаковываем',
    shipped: 'Передано в доставку', transit: 'В пути', delivered: 'Доставлено',
    cancelled: 'Отменено', returned: 'Возвращено', review: 'На проверке', mixed: 'Несколько отправлений'
  };
  const errorText = {
    disabled: 'Онлайн-оплата временно недоступна.',
    unauthenticated: 'Чтобы продолжить, войдите в личный кабинет магазина.',
    forbidden: 'Сеанс изменился. Войдите в личный кабинет заново.',
    price_changed: 'Цена изменилась. Обновите корзину и проверьте сумму.',
    insufficient_stock: 'Товар закончился или доступно меньше экземпляров. Измените корзину.',
    stale_stock: 'Не удалось подтвердить наличие. Попробуйте позже.',
    delivery_unavailable: 'Доставка для этого заказа недоступна.',
    conflict: 'Данные заказа изменились. Проверьте свои заказы перед повторным оформлением.',
    not_found: 'Не удалось найти заказ в этом аккаунте.',
    too_many_requests: 'Слишком много запросов. Повторите проверку позже.',
    unavailable: 'Не удалось получить подтверждение от магазина. Проверьте свои заказы перед повторной оплатой.'
  };
  const format = new Intl.NumberFormat('ru-RU', { style: 'currency', currency: 'RUB' });
  const amount = n => Number.isSafeInteger(n) && n >= 0;
  const money = n => amount(n) ? format.format(n / 100) : 'Уточняется';
  const paymentLabel = value => Object.hasOwn(paymentText, value) ? paymentText[value] : 'Уточняем статус оплаты';
  const node = (tag, cls, text) => {
    const element = document.createElement(tag);
    if (cls) element.className = cls;
    if (text != null) element.textContent = text;
    return element;
  };
  const button = (text, fn, primary = false) => {
    const b = node('button', primary ? 'primary-button' : 'pay-secondary', text);
    b.type = 'button';
    b.addEventListener('click', () => { if (b.isConnected && !b.disabled) fn(); });
    return b;
  };
  // The backend owns the exact provider host allowlist. Never follow URLs from location or web storage.
  function externalLink(value, title, pay = false) {
    if (typeof value !== 'string' || !/^https:\/\//.test(value) || /[\s\\]/.test(value)) return null;
    let url;
    try { url = new URL(value); } catch { return null; }
    if (url.protocol !== 'https:' || url.username || url.password || url.port) return null;
    if (!pay && !/(^|\.)ozon\.ru$/.test(url.hostname)) return null;
    const link = node('a', pay ? 'primary-button' : 'pay-secondary', title);
    link.href = url.href;
    link.rel = 'noopener noreferrer';
    link.referrerPolicy = 'no-referrer';
    if (!pay) link.target = '_blank';
    return link;
  }

  const sheet = node('dialog', 'pay-sheet');
  sheet.id = 'pay-dialog';
  const header = node('div', 'dialog-head');
  const heading = node('div');
  const title = node('h2');
  title.id = 'pay-title';
  title.tabIndex = -1;
  sheet.setAttribute('aria-labelledby', title.id);
  heading.append(node('p', 'eyebrow', 'Союз Мьюзик'), title);
  const close = node('button', 'close-button', '×');
  close.type = 'button';
  close.setAttribute('aria-label', 'Закрыть оформление');
  close.addEventListener('click', () => sheet.close());
  header.append(heading, close);
  const content = node('div', 'pay-content');
  const controls = node('div', 'pay-actions');
  const notice = node('p', 'pay-note');
  notice.setAttribute('role', 'status');
  sheet.append(header, notice, content, controls);
  document.body.append(sheet);

  let generation = 0;
  let polling;
  let request;
  let lastPending;
  function reset() {
    generation++;
    request?.abort();
    clearTimeout(polling);
  }
  function remember(id) {
    const url = new URL(location.href);
    if (id) url.searchParams.set('pay_order', id);
    else url.searchParams.delete('pay_order');
    if (url.href !== location.href) history.replaceState(history.state, '', url);
  }
  sheet.addEventListener('close', () => {
    if (sheet.open) return;
    reset();
    remember(null);
    lastPending = null;
    content.replaceChildren();
    controls.replaceChildren();
  });
  function screen(label, message = '') {
    lastPending = null;
    title.textContent = label;
    content.replaceChildren();
    controls.replaceChildren();
    notice.textContent = message;
    if (!sheet.open) sheet.showModal();
    sheet.scrollTop = 0;
    title.focus({ preventScroll: true });
  }
  function signOut() {
    reset();
    sheet.close();
  }
  window.addEventListener('soyuz-account-change', signOut);
  window.addEventListener('storage', e => {
    if (e.key === 'soyuz-account-change-v1' || e.key === null) signOut();
  });
  window.addEventListener('pagehide', reset);

  function token() {
    return document.cookie.split(';').map(x => x.trim())
      .find(x => x.startsWith('__Host-soyuz-csrf='))?.slice('__Host-soyuz-csrf='.length);
  }
  async function api(path, body, signal) {
    if (!available) throw Error('disabled');
    const config = {
      signal, mode: 'same-origin', credentials: 'same-origin', redirect: 'error',
      referrerPolicy: 'no-referrer', cache: 'no-store', headers: { Accept: 'application/json' }
    };
    const csrf = token();
    if (body !== undefined) {
      if (!csrf) throw Error('unauthenticated');
      if (!/^[A-Za-z0-9_-]{43}$/.test(csrf)) throw Error('forbidden');
      config.method = 'POST';
      config.headers['X-CSRF-Token'] = csrf;
      config.headers['Content-Type'] = 'application/json';
      config.body = JSON.stringify(body);
    }
    const response = await fetch('/api/v1/pay/' + path, config);
    const data = await response.json();
    if (csrf !== token()) throw Error('forbidden');
    if (!response.ok || data?.ok !== true) throw Error(data?.error || 'unavailable');
    return data;
  }

  async function load(path, body, message, render, recover, quiet = false) {
    reset();
    const current = generation;
    if (!quiet) screen(message);
    const controller = new AbortController();
    request = controller;
    const timeout = setTimeout(() => controller.abort(), 15000);
    try {
      const data = await api(path, body, controller.signal);
      if (current === generation && sheet.open) render(data);
    } catch (error) {
      if (current !== generation || !sheet.open) return;
      const code = Object.hasOwn(errorText, error.message) ? error.message : 'unavailable';
      screen('Проверьте заказ', errorText[code]);
      if (code === 'unauthenticated' || code === 'forbidden') {
        const link = node('a', 'primary-button', 'Войти в кабинет');
        link.href = '/account.html';
        controls.append(link);
      } else if (available && code !== 'disabled') {
        if (recover && code === 'unavailable') controls.append(button('Проверить ещё раз', recover));
        if (path !== 'orders' || body) controls.append(button('Мои заказы', orders));
      }
      controls.append(button('Закрыть', () => sheet.close()));
    } finally {
      clearTimeout(timeout);
    }
  }

  function row(label, value, cls = '') {
    const item = node('div', 'pay-row ' + cls);
    item.append(node('span', '', label), node('strong', '', value));
    return item;
  }
  function details(data) {
    const lines = node('div', 'pay-items');
    for (const item of data.lines || []) {
      const line = row(item.title || item.offer_id || item.ean, money(item.unit_price_minor * item.quantity));
      line.firstChild.append(node('small', '', item.quantity + ' × ' + money(item.unit_price_minor)
        + (item.ean ? ' · ' + item.ean : '')));
      lines.append(line);
    }
    const summary = node('div', 'pay-summary');
    const fee = data.delivery_minor === null ? 'На форме Ozon Pay'
      : data.delivery_minor === 0 && data.payer === 'shop' ? 'За счёт магазина' : money(data.delivery_minor);
    summary.append(row('Товары', money(data.goods_minor)), row('Доставка', fee),
      row('Итого', data.total_minor === null ? 'На форме Ozon Pay' : money(data.total_minor), 'pay-total'));
    if (amount(data.refunded_minor) && data.refunded_minor > 0) summary.append(row('Возвращено', money(data.refunded_minor)));
    content.append(lines, summary);
  }
  function validQuote(data, lines) {
    if (!uuid(data.quote_id) || !Array.isArray(data.lines) || !data.lines.length || data.lines.length !== lines.length) return false;
    let goods = 0;
    const remaining = [...lines];
    for (const item of data.lines) {
      const i = remaining.findIndex(expected => expected.quantity === item.quantity
        && expected.unit_price_minor === item.unit_price_minor
        && typeof expected.ean === 'string' && /^[0-9]{1,80}$/.test(expected.ean) && expected.ean === item.ean);
      if (i < 0 || !amount(item.quantity) || !item.quantity || !amount(item.unit_price_minor) || !item.unit_price_minor) return false;
      remaining.splice(i, 1);
      goods += item.quantity * item.unit_price_minor;
    }
    return amount(goods) && goods === data.goods_minor
      && ((data.delivery_minor === null && data.total_minor === null)
        || (amount(data.delivery_minor) && amount(data.total_minor) && goods + data.delivery_minor === data.total_minor));
  }
  function deliveryGuide() {
    return node('p', 'pay-note', 'В Ozon Pay выберите «Самовывоз» для получения в пункте выдачи Ozon или «Курьером» для доставки по адресу. Перед оплатой проверьте адрес, дату и сумму.');
  }
  function open(lines, current = () => true) {
    if (sheet.open) return;
    load('quote', { lines }, 'Проверяем корзину…', quote => {
      if (!current() || !validQuote(quote, lines)) throw Error('conflict');
      screen('Проверьте заказ');
      details(quote);
      content.append(deliveryGuide());
      const submit = () => {
        if (!current()) {
          screen('Проверьте заказ', errorText.conflict);
          controls.append(button('Мои заказы', orders), button('Вернуться в корзину', () => sheet.close()));
          return;
        }
        load('orders', { quote_id: quote.quote_id }, 'Оформляем заказ…', data => order(data, Date.now() + 30000), submit);
      };
      controls.append(button('Перейти к оплате', submit, true), button('Вернуться в корзину', () => sheet.close()));
    });
  }
  function orders() {
    load('orders', undefined, 'Загружаем заказы…', data => {
      if (!Array.isArray(data.orders)) throw Error('unavailable');
      remember(null);
      screen('Мои заказы', data.orders.length ? '' : 'Заказов пока нет.');
      for (const item of data.orders) {
        if (!uuid(item.order_id)) continue;
        const b = button('', () => show(item.order_id));
        b.className = 'pay-order';
        b.append(row('№ ' + item.order_id.slice(0, 8), money(item.total_minor)),
          node('span', '', paymentLabel(item.payment) + ' →'));
        content.append(b);
      }
    }, orders);
  }
  function show(id, count = 0, redirectUntil = 0) {
    if (!uuid(id)) return;
    load('orders/' + id, undefined, 'Уточняем статус…', data => {
      if (data.order_id !== id) throw Error('conflict');
      order(data, redirectUntil, count);
    }, () => show(id), count > 0);
  }
  function order(data, redirectUntil = 0, count = 0) {
    const id = data.order_id;
    if (!uuid(id)) throw Error('unavailable');
    remember(id);
    const pending = data.payment === 'pending';
    const payable = data.state !== 'cancelled' && data.state !== 'review' && data.inventory !== 'inventory_rejected';
    const payment = pending && payable && externalLink(data.payment_url, 'Продолжить оплату', true);
    const preparing = pending && !payment && data.state === 'created';
    const label = payment ? 'Заказ ждёт оплаты' : preparing ? 'Готовим оплату' : paymentLabel(data.payment);
    const message = 'Заказ № ' + id;
    // The worker can create a session after the original POST returns. A return URL,
    // reload, or manual refresh never authorizes an automatic redirect.
    const redirect = redirectUntil > Date.now() && document.visibilityState === 'visible';
    if (pending && count < 24) {
      polling = setTimeout(() => show(id, count + 1, redirect && !payment ? redirectUntil : 0), redirect ? 1500 : 5000);
    }
    // Preserve focus and scrolling on unchanged background status checks.
    const snapshot = pending ? JSON.stringify(data) : null;
    if (count && snapshot && snapshot === lastPending) return;
    screen(label, message);
    lastPending = snapshot;
    const status = node('div', 'pay-summary');
    if (Object.hasOwn(stateText, data.state)) status.append(row('Заказ', stateText[data.state]));
    if (Object.hasOwn(stockText, data.inventory)) status.append(row('Наличие', stockText[data.inventory]));
    if (Object.hasOwn(deliveryText, data.delivery)) status.append(row('Доставка', deliveryText[data.delivery]));
    if (status.childElementCount) content.append(status);
    details(data);
    if (payment) {
      if (!redirect) content.append(deliveryGuide());
      controls.append(payment);
      if (redirect) payment.click();
    } else if (preparing) {
      content.append(node('p', 'pay-note', 'Ждём платёжную ссылку от Ozon Pay. Вы сможете вернуться к заказу в личном кабинете.'));
    } else if (pending || data.payment === 'review') {
      content.append(node('p', 'pay-note', 'Если деньги уже списаны, дождитесь подтверждения. Повторять платёж не нужно.'));
    }
    if (data.can_retry === true && ['failed', 'expired'].includes(data.payment)) {
      controls.append(button('Повторить оплату', () => {
        load('orders/' + id + '/retry', {}, 'Проверяем возможность оплаты…', next => {
          if (next.order_id !== id) throw Error('conflict');
          order(next, Date.now() + 30000);
        }, () => show(id));
      }, true));
    }
    for (const [i, shipment] of (data.shipments || []).entries()) {
      if (Object.hasOwn(deliveryText, shipment.status)) {
        content.append(row('Отправление ' + (i + 1), deliveryText[shipment.status]));
      }
      if (shipment.tracking_number) content.append(row('Трек-номер', shipment.tracking_number));
      const link = externalLink(shipment.tracking_url, 'Отследить отправление ' + (i + 1));
      if (link) content.append(link);
    }
    controls.append(button('Обновить статус', () => show(id)), button('Мои заказы', orders));
  }
  // Only the static Pages demo has this script. It receives presentation helpers only.
  const preview = !available && document.documentElement.hasAttribute('data-checkout-demo')
    ? window.SoyuzPagesPreview?.({ screen, sheet, content, controls, node, button, row, details, paymentLabel })
    : undefined;
  window.SoyuzCheckout = Object.freeze({ available, open, orders, show: id => show(id), preview });
  window.addEventListener('pageshow', event => {
    const id = new URL(location.href).searchParams.get('pay_order');
    if (available && uuid(id)) show(id);
    else if (event.persisted && sheet.open) signOut();
  });
})();
