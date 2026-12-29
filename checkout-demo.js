// Opt-in UI rehearsal for the GitHub Pages catalogue. No API, browser storage or provider redirects.
(() => {
  'use strict';
  if (!document.documentElement.hasAttribute('data-checkout-demo')) return;
  // Only an explicit, unambiguous barcode from the source card can be displayed.
  // A local edit cannot invent or replace a missing code. Never use id or SKU.
  window.SoyuzDemoBarcodes = (base, products, originals) => {
    function read(product) {
      if (!product) return null;
      const { barcodes } = product;
      if (barcodes == null || (Array.isArray(barcodes) && !barcodes.length)) {
        return window.SoyuzShadow.code(product);
      }
      if (!Array.isArray(barcodes) || new Set(barcodes).size !== 1) return null;
      const [value] = barcodes;
      if (typeof value !== 'string' || !/^[0-9]{1,80}$/.test(value)) return null;
      if (product.ean != null && product.ean !== '' && product.ean !== value) return null;
      return window.SoyuzShadow.code({ ...product, ean: value });
    }
    const owners = new Map(), index = new WeakMap();
    for (const product of base) {
      const code = read(product);
      if (code) owners.set(code, owners.has(code) ? null : product);
    }
    for (const card of products) {
      const code = read(card);
      const original = originals.get(card);
      if (code && original && owners.get(code) === original) index.set(card, code);
    }
    return index;
  };
  window.SoyuzPagesPreview = ({ screen, sheet, content, controls, node, button, row, details, paymentLabel }) => {
    const back = () => sheet.close();
    const cartButton = () => button('В корзину', back);
    return lines => {
      if (sheet.open || !lines.length) return;
      const goods = lines.reduce((sum, line) => sum + line.quantity * line.unit_price_minor, 0);
      if (!Number.isSafeInteger(goods) || goods <= 0) return;
      const quote = { lines, goods_minor: goods, total_minor: goods, delivery_minor: 0, payer: 'shop' };
      function showItems() {
        details(quote);
        const rows = content.querySelectorAll('.pay-items .pay-row');
        lines.forEach((line, i) => {
          if (!line.ean) rows[i].firstChild.append(node('small', 'cart-warning',
            'Штрихкод не указан или неоднозначен. Требуется сверка с Ozon.'));
        });
      }
      let method;
      const step = (title, text) => {
        screen(title, text);
        sheet.querySelector('.eyebrow').textContent = 'Тест оформления · Без списаний';
      };
      function delivery() {
        step('Как получить заказ?', 'Это пример выбора доставки. Адрес, доступные пункты и сроки уточняются на форме Ozon Pay. В тесте она не открывается.');
        const group = node('div', 'demo-options');
        group.setAttribute('role', 'group');
        group.setAttribute('aria-label', 'Способ получения');
        const next = button('Продолжить', payment, true);
        next.disabled = !method;
        for (const label of ['Пункт выдачи', 'Курьер']) {
          const option = button(label, () => {
            method = label;
            for (const item of group.children) item.setAttribute('aria-pressed', String(item === option));
            next.disabled = false;
          });
          option.setAttribute('aria-pressed', String(method === label));
          group.append(option);
        }
        content.append(group);
        showItems();
        controls.append(next, cartButton());
      }
      function summary() {
        content.append(row('Получение', method));
        showItems();
      }
      function payment() {
        step('Проверка оплаты', 'Выберите пример ответа банка. Заказ и платёж не создаются, данные карты не нужны.');
        summary();
        controls.append(button('Успешная оплата', () => result('paid'), true),
          button('Отказ', () => result('failed')), button('Ожидание', () => result('pending')),
          button('Изменить доставку', delivery), cartButton());
      }
      function result(status) {
        step('Пример экрана «' + paymentLabel(status) + '»', 'Это демонстрация. Деньги не списывались и не возвращались. Товар не зарезервирован, отправления нет.');
        summary();
        if (status === 'failed') controls.append(button('Повторить попытку', payment, true));
        if (status === 'paid') controls.append(button('Показать возврат', () => result('refunded'), true));
        if (status === 'pending') controls.append(button('Показать подтверждение', () => result('paid'), true));
        controls.append(button('Другой сценарий', payment), cartButton());
      }
      delivery();
    };
  };
})();
