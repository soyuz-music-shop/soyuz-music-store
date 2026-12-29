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
    const point = 'Пункт выдачи Ozon';
    const courier = 'Курьер Ozon';
    const warehouse = 'Забрать у нас';
    const warehouseLabel = 'Склад «Союз Мьюзик»';
    const warehouseTerms = 'Согласуйте время выдачи заранее. Заказ можно забрать, когда банк подтвердит полную оплату.';
    const guidance = new Map([
      [point, 'В Ozon Pay выберите «Самовывоз», затем укажите удобный пункт выдачи Ozon на карте.'],
      [courier, 'В Ozon Pay выберите «Курьером», укажите адрес и выберите дату доставки.'],
      [warehouse, warehouseTerms]
    ]);
    return lines => {
      if (sheet.open || !lines.length) return;
      const goods = lines.reduce((sum, line) => sum + line.quantity * line.unit_price_minor, 0);
      if (!Number.isSafeInteger(goods) || goods <= 0) return;
      let method;
      function showItems() {
        // Only redraw the totals and items when switching methods. Keep focus on the selected button.
        content.querySelector('.pay-items')?.remove();
        content.querySelector('.pay-summary')?.remove();
        details({ lines, goods_minor: goods, total_minor: goods, delivery_minor: 0,
          payer: method === warehouse ? null : 'shop' });
        const rows = content.querySelectorAll('.pay-items .pay-row');
        lines.forEach((line, i) => {
          if (!line.ean) rows[i].firstChild.append(node('small', 'cart-warning',
            'Штрихкод не указан или неоднозначен. Требуется сверка с Ozon.'));
        });
      }
      const step = (title, text) => {
        screen(title, text);
        sheet.querySelector('.eyebrow').textContent = 'Тест оформления · Без списаний';
      };
      function delivery() {
        step('Как получить заказ?', '');
        const group = node('div', 'demo-options');
        group.setAttribute('role', 'group');
        group.setAttribute('aria-label', 'Способ получения');
        const note = node('p', 'pay-note demo-method-note');
        note.setAttribute('role', 'status');
        const next = button('Продолжить', payment, true);
        const options = [point, courier, warehouse];
        function select(label) {
          method = label;
          options.forEach((value, i) => group.children[i].setAttribute('aria-pressed', String(value === method)));
          next.disabled = !method;
          note.textContent = guidance.get(method) || 'В Ozon Pay «Самовывоз» означает получение в пункте выдачи Ozon.';
          showItems();
        }
        for (const label of options) {
          const option = button(label, () => select(label));
          if (label === warehouse) {
            option.classList.add('demo-warehouse');
            option.setAttribute('aria-label', label);
            option.setAttribute('aria-description', warehouseLabel + '. Бесплатно. 100% предоплата.');
            option.append(node('span', 'demo-cost', '0 ₽'), node('span', 'demo-prepayment', warehouseLabel + ' · 100% предоплата'));
          }
          group.append(option);
        }
        content.append(group, note);
        select(method);
        controls.append(next, cartButton());
      }
      function summary() {
        content.append(row('Получение', method === warehouse ? warehouseLabel : method));
        if (method === warehouse) content.append(node('p', 'pay-note demo-method-note', '100% предоплата. ' + warehouseTerms));
        showItems();
      }
      function payment() {
        step('Проверка оплаты', 'Выберите пример ответа банка. Заказ и платёж не создаются, данные карты не нужны.');
        summary();
        controls.append(button('Успешная оплата', () => result('paid'), true),
          button('Отказ', () => result('failed')), button('Ожидание', () => result('pending')),
          button('Изменить способ получения', delivery), cartButton());
      }
      function result(status) {
        const title = 'Пример экрана «' + paymentLabel(status) + '»';
        step(title, method === warehouse
          ? 'Тест без списания. Реального платежа и резерва товара нет.'
          : 'Это демонстрация. Деньги не списывались и не возвращались. Товар не зарезервирован, отправления нет.');
        if (method === warehouse) {
          content.append(row('Пример для сотрудника', status === 'paid' ? 'Можно выдавать' : 'Не выдавать'));
        }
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
