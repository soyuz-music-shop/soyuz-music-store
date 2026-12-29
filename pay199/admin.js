// Load as a deferred classic script after the server-199 admin.js.
// Reuse its session, CSRF header, navigation, dialog and DOM helpers.
(() => {
  'use strict';
  const views = {'pay-orders':'Заказы', 'pay-finance':'Оплата', 'pay-shipping':'Доставка'};
  const modes = {seller:'Ozon Seller / FBS', b2c:'Для любого бизнеса / Shared'};
  const payers = {shop:'Магазин', buyer:'Покупатель', split:'Совместно'};
  const payments = {
    pending:'Ожидает оплаты', paid:'Оплачено', failed:'Платёж не прошёл', expired:'Срок оплаты истёк',
    partial_refund:'Частичный возврат', refunded:'Возвращено', review:'Нужна сверка'
  };
  const labels = {
    ...payments, cancelled:'Отменён', canceled:'Отменён', delivered:'Доставлен', created:'Создан',
    processing:'В обработке', complete:'Завершён', shipped:'Отправлен', returned:'Товар вернули',
    ozon:'Учёт в Ozon FBS', packing:'Сборка', transit:'В пути', mixed:'Статусы отправлений различаются',
    awaiting_payment:'Ожидает оплаты', pending_inventory:'Проверяем наличие', inventory_confirmed:'Наличие подтверждено',
    inventory_rejected:'Отказ по наличию', handed_off:'Передан в доставку', return_requested:'Запрошен возврат',
    not_created:'Не создано', not_started:'Нет операций', draft:'Черновик', none:'Нет', pending:'Ожидание'
  };
  const format = (map, key) => Object.hasOwn(map, key) ? map[key] : key || '—';
  const money = n => Number.isSafeInteger(n) && n >= 0 ? orderMoney(String(n)) : '—';
  const localTime = n => Number.isFinite(n) ? new Date(n*1000).toLocaleString('ru-RU', {timeZone:'Europe/Moscow'}) + ' МСК' : '—';
  const panel = q('#panel'), nav = q('#panel nav'), section = el('section');
  section.id = 'view-pay';
  section.hidden = true;
  q('.workspace-main').append(section);
  const title = el('h2'), head = el('div', undefined, 'section-head'), notice = el('p'), content = el('div');
  notice.setAttribute('role','status');
  const reload = button('Обновить', () => load());
  head.append(title, reload);
  section.append(head, notice, content);

  // The host only grants a view with an unassigned permission to the owner.
  // Never rely on this check for authorization. The API must enforce it independently.
  const owner = () => workspaceOpen && !panel.hidden && identity?.role === 'owner' && !identity.must_change_password;
  const active = () => owner() && Object.hasOwn(views, viewNow) && !section.hidden;
  let generation = 0, submitting = false;
  const tabs = [];
  // A retry after a network error must not create another financial operation.
  // The backend checks the same key and enforces the remaining quantities.
  const keys = new Map();
  function keyFor(action) {
    const id = JSON.stringify(action);
    if (!keys.has(id)) keys.set(id,crypto.randomUUID());
    return keys.get(id);
  }
  for (const [name, text] of Object.entries(views)) {
    viewPermissions[name] = 'pay.owner';
    const tab = button(text, () => {
      if (!owner() || submitting) return;
      selectView(name);
      if (viewNow !== name) return;
      section.hidden = false;
      title.textContent = text;
      load();
    });
    tab.hidden = true;
    tab.dataset.view = name;
    tab.setAttribute('aria-controls',section.id);
    nav.querySelector('[data-view="reports"]').before(tab);
    tabs.push(tab);
  }
  function clear() {
    generation++;
    section.hidden = true;
    content.replaceChildren();
    notice.textContent = '';
  }
  function sync() {
    const hidden = !owner();
    if (hidden) keys.clear();
    for (const tab of tabs) if (tab.hidden !== hidden) tab.hidden = hidden;
    if (!active() && !section.hidden) clear();
  }
  const observer = new MutationObserver(sync);
  observer.observe(panel, {attributes:true, attributeFilter:['hidden']});
  observer.observe(nav, {subtree:true, attributes:true, attributeFilter:['aria-current','hidden']});
  sync();
  window.addEventListener('pagehide',clear);
  window.addEventListener('pageshow', e => { if (e.persisted && owner() && Object.hasOwn(views,viewNow)) selectView(firstView()); });

  function errorMessage(e) {
    if (['unauthenticated','forbidden'].includes(e.message)) {
      csrf = '';
      show(false);
      status('Войдите снова под учётной записью владельца.');
      return '';
    }
    const errors = {
      fresh_auth_required:'Подтвердите личность в разделе «Безопасность».',
      conflict:'Данные изменились. Обновите список перед повторной проверкой.',
      not_ready:'Подключение не проверено. Приём платежей недоступен.',
      disabled:'Подключение отключено.', invalid_request:'Проверьте параметры запроса.',
      active_shipments:'Сначала отмените активные отправления в разделе «Доставка» и сверьте статус заказа.',
      delivery_unavailable:'Сверьте способ отправки, габариты и вес заказа.'
    };
    return Object.hasOwn(errors,e.message) ? errors[e.message] :
      'Нет подтверждения операции. Обновите список и сверьте статус перед повторным действием.';
  }

  async function load(message='', expand=null) {
    if (!active() || submitting) return;
    const seq = ++generation;
    notice.textContent = 'Загрузка…';
    content.replaceChildren();
    reload.disabled = true;
    try {
      const data = await api('pay');
      if (seq !== generation || !active()) return;
      if (!data.settings || !Array.isArray(data.orders)) throw Error('unavailable');
      const s = data.settings;
      notice.textContent = message;
      content.append(el('p', [
        format(modes,s.mode),
        data.ready ? (s.enabled ? 'Оформление включено' : 'Оформление выключено') : 'Подключение не проверено. Оформление недоступно.'
      ].join(' · ')));
      if (data.catalog) {
        const c = data.catalog;
        content.append(el('h3','Каталог Shadow'),el('p',[
          'Снимок Ozon ' + localTime(c.generated_at), 'Строк в источнике ' + (c.source_count ?? '—'),
          'На витрине ' + c.total, 'Цены Авито ' + c.avito, 'По формуле Shadow ' + c.formula,
          'Без цены ' + c.missing, 'В наличии ' + c.available
        ].join(' · ')));
      }
      if (viewNow !== 'pay-orders') renderSettings(s,data.ready);
      renderList(data.orders,expand);
    } catch (e) {
      if (seq === generation && active()) {
        content.replaceChildren();
        notice.textContent = message + ' ' + errorMessage(e);
      }
    } finally { if (seq === generation) reload.disabled = false; }
  }

  async function perform(payload, question) {
    if (submitting || !active() || !csrf) return;
    const seq = generation;
    submitting = true;
    section.inert = true;
    let message;
    try {
      if (!await uiConfirm(question) || !active() || seq !== generation) return;
      notice.textContent = 'Отправляем запрос…';
      const result = await api('pay',payload);
      if (result.ok !== true) throw Error(result.error || 'unavailable');
      message = payload.action === 'configure' ? 'Настройки сохранены.' :
        'Запрос принят. Результат операции смотрите в статусах заказа.';
    } catch (e) {
      if (active() && seq === generation) message = errorMessage(e);
    } finally {
      submitting = false;
      section.inert = false;
    }
    if (active() && seq === generation) await load(message,payload.order_id);
  }

  function field(parent, caption, input) {
    const label = el('label',caption);
    label.append(input);
    parent.append(label);
    return input;
  }
  function select(values, value) {
    const node = el('select');
    for (const [id,label] of Object.entries(values)) node.append(new Option(label,id));
    node.value = value;
    node.required = true;
    return node;
  }
  function renderSettings(s, ready) {
    const box = el('div',undefined,'security-card'), fields = el('div',undefined,'pay-fields');
    const mode = field(fields,'Схема учёта',select(modes,s.mode));
    const payer = field(fields,'Кто оплачивает доставку',select(payers,s.payer));
    const limit = field(fields,'Лимит магазина, ₽',el('input'));
    limit.inputMode = 'decimal';
    limit.placeholder = '0,00';
    limit.required = true;
    limit.pattern = '[0-9]{1,10}([,.][0-9]{1,2})?';
    if (s.limit_minor > 0) limit.value = (s.limit_minor/100).toFixed(2).replace('.',',');
    const ttl = field(fields,'Срок оплаты, мин',el('input'));
    ttl.type = 'number';
    ttl.required = true;
    ttl.min = '5';
    ttl.max = '1440';
    ttl.step = '1';
    ttl.value = s.ttl_minutes;
    const enabled = el('input');
    enabled.type = 'checkbox';
    enabled.checked = !!s.enabled;
    const toggle = el('label');
    toggle.append(enabled,' Разрешить оформление заказов');
    const update = () => {
      limit.parentElement.hidden = limit.disabled = payer.value !== 'split';
      limit.setCustomValidity('');
      const [rubles,kopecks=''] = limit.value.split(/[,.]/);
      const minor = limit.disabled ? 0 : Number(rubles+kopecks.padEnd(2,'0'));
      if (!limit.disabled && !(minor > 0 && minor <= 1000000000)) limit.setCustomValidity('Укажите лимит от 0,01 до 10 000 000 ₽.');
      const changed = mode.value !== s.mode || payer.value !== s.payer || minor !== (s.limit_minor || 0);
      if (changed) enabled.checked = false;
      enabled.disabled = changed || (!ready && !s.enabled);
      return minor;
    };
    if (s.enabled) mode.disabled = true;
    mode.onchange = payer.onchange = limit.oninput = update;
    update();
    const save = button('Сохранить настройки', () => {
      const limit_minor = update();
      if (![mode,payer,limit,ttl].every(i => i.reportValidity())) return;
      const settings = {mode:mode.value, payer:payer.value, limit_minor, ttl_minutes:ttl.valueAsNumber, enabled:enabled.checked, version:s.version};
      perform({action:'configure',settings},
        'Сохранить настройки? ' + [modes[settings.mode], 'доставка — ' + payers[settings.payer] + (limit_minor ? ', лимит ' + money(limit_minor) : ''),
          settings.ttl_minutes + ' мин', settings.enabled ? 'оформление включено' : 'оформление отключено'].join(' · '));
    });
    box.append(el('h3','Ozon Pay и доставка'), fields, toggle,
      el('p','Сверьте схему, плательщика и лимит совместной оплаты в кабинете Ozon. После изменения этих параметров оформление отключается до повторной проверки.','muted'),
      el('p','Для смены схемы отключите оформление и завершите открытые заказы. Подтвердите личность в разделе «Безопасность» перед изменениями.','muted'), save);
    content.append(box);
  }

  function renderList(orders, expand) {
    if (!orders.length) { content.append(el('p','Заказов пока нет.','muted')); return; }
    const search = field(content,'Поиск в загруженных заказах',el('input'));
    search.type = 'search';
    search.placeholder = 'Номер заказа, платежа, отправления или EAN';
    const count = el('p',undefined,'muted');
    count.setAttribute('role','status');
    content.append(count);
    const entries = orders.map(o => {
      const row = el('details',undefined,'pay-order');
      const summary = el('summary');
      const focus = viewNow === 'pay-shipping' ? format(labels,o.delivery) :
        viewNow === 'pay-finance' ? format(payments,o.payment) : format(labels,o.state);
      summary.append(el('strong','№ ' + o.order_id), el('span',focus), el('strong',money(o.total_minor)),
        el('span',localTime(o.created_at),'muted'));
      row.append(summary);
      row.addEventListener('toggle', () => {
        if (row.open && row.children.length === 1) renderOrder(row,o);
      });
      row.open = o.order_id === expand;
      content.append(row);
      return [row, [o.order_id, o.shadow_id, o.pay_id, ...o.lines.map(l=>l.ean), ...o.shipments.map(s=>s.id)].join(' ').toLowerCase()];
    });
    search.oninput = () => {
      const needle = search.value.trim().toLowerCase();
      let n = 0;
      for (const [row,keys] of entries) {
        row.hidden = !keys.includes(needle);
        if (!row.hidden) n++;
      }
      count.textContent = 'Заказов показано ' + n + ' из ' + entries.length;
    };
    search.oninput();
  }
  function renderOrder(row,o) {
    const grid = el('dl',undefined,'detail-grid');
    for (const [label,value] of [
      ['Схема',format(modes,o.mode)],['Заказ',format(labels,o.state)],['Оплата',format(payments,o.payment)],
      ['Склад',format(labels,o.inventory)],['Доставка',format(labels,o.delivery)],
      ['Товары',money(o.goods_minor)],['Доставка покупателю',money(o.delivery_minor)],['Итого',money(o.total_minor)],
      ['Возвращено',money(o.refunded_minor)],['Shadow',o.shadow_id],['Ozon Pay',o.pay_id]
    ]) grid.append(el('dt',label),el('dd',value ?? '—'));
    row.append(grid,button('Запросить сверку',() => perform({action:'refresh',order_id:o.order_id},
      'Сверить статус заказа № ' + o.order_id + ' с данными сервера?')));
    if (viewNow === 'pay-shipping') renderShipments(row,o);
    renderLines(row,o);
    if (viewNow !== 'pay-shipping') renderShipments(row,o);
    row.append(el('h3','История событий'));
    for (const event of o.events) {
      const entry = el('p',[localTime(event.at),event.source,event.kind].join(' · '));
      if (event.error) entry.append(el('strong',' · ' + event.error));
      row.append(entry);
    }
    if (!o.events.length) row.append(el('p','Событий пока нет.','muted'));
  }

  function renderPacking(row,o) {
    if (!o.methods?.length) {
      row.append(el('p','Запросите сверку заказа, чтобы получить доступные способы отправки.','muted'));
      return;
    }
    const box = el('div',undefined,'security-card'), fields = el('div',undefined,'pay-fields');
    const method = el('select');
    method.required = true;
    method.append(new Option('Выберите способ',''));
    for (const m of o.methods) method.append(new Option(m.name,m.id));
    field(fields,'Способ отправки',method);
    const sizes = {};
    for (const [k,name] of Object.entries({length:'Длина, мм',width:'Ширина, мм',height:'Высота, мм',weight:'Вес, г'})) {
      const input = field(fields,name,el('input'));
      input.type = 'number';
      input.inputMode = 'numeric';
      input.min = input.step = '1';
      input.max = '100000000';
      input.required = true;
      sizes[k] = input;
    }
    const pack = button('Создать отправление',() => {
      if (![method,...Object.values(sizes)].every(i=>i.reportValidity())) return;
      const dimensions = {};
      for (const [key,input] of Object.entries(sizes)) {
        if (!Number.isSafeInteger(input.valueAsNumber)) { notice.textContent = 'Проверьте габариты посылки.'; return; }
        dimensions[key] = input.valueAsNumber;
      }
      const {length,width,height,weight} = dimensions;
      perform({action:'pack',order_id:o.order_id,key:keyFor(['pack',o.order_id]),method_id:method.value,dimensions},
        'Создать одно отправление для заказа № ' + o.order_id + '? ' + method.selectedOptions[0].textContent +
        ' · ' + [length,width,height].join(' × ') + ' мм · ' + weight + ' г');
    });
    box.append(el('h3','Упаковка заказа'), el('p','Укажите размеры и вес одной посылки со всеми товарами и упаковкой.'),fields,pack);
    row.append(box);
  }
  function renderShipments(row,o) {
    row.append(el('h3','Отправления'));
    if (viewNow === 'pay-shipping' && o.mode === 'b2c' && o.payment === 'paid' && o.delivery === 'draft' &&
        o.inventory === 'inventory_confirmed' && o.state !== 'review' && o.shipments.length) renderPacking(row,o);
    if (o.shipments.length && viewNow === 'pay-finance') row.append(el('p','Для отмены отправлений откройте раздел «Доставка».','muted'));
    if (viewNow === 'pay-shipping' && o.mode === 'b2c' && o.payment === 'refunded' && o.shipments.length) {
      const shipment_ids = o.shipments.map(s=>s.id).sort();
      const send = (action,question) => perform({
        action,order_id:o.order_id,shipment_ids,key:keyFor([action,o.order_id,shipment_ids])
      },question);
      if (o.inventory === 'inventory_confirmed' && o.delivery === 'cancelled')
        row.append(button('Подтвердить, что заказ не передавался', () => send('unshipped',
          'Все товары по заказу № ' + o.order_id + ' остались на складе и не передавались в доставку? Shadow снимет резерв всего заказа.')));
      if (o.inventory === 'handed_off' && ['cancelled','delivered'].includes(o.delivery))
        row.append(button('Зарегистрировать ожидание возврата', () => send('return_requested',
          'Ожидать возврат всех товаров по заказу № ' + o.order_id + '? Остатки до приёмки не увеличатся.')));
    }
    if (!o.shipments.length) row.append(el('p','Отправлений пока нет.','muted'));
    for (const item of o.shipments) {
      const line = el('div',undefined,'section-head pay-line');
      line.append(el('span',item.id + ' · ' + format(labels,item.status)));
      if (item.tracking_number) line.append(el('span','Трек-номер ' + item.tracking_number));
      if (item.tracking_url) {
        try {
          const u = new URL(item.tracking_url);
          if (u.protocol === 'https:' && !u.username && !u.password && !u.port && /(^|\.)ozon\.ru$/.test(u.hostname)) {
            const link = el('a','Отследить');
            link.href = u.href;
            link.target = '_blank';
            link.rel = 'noopener noreferrer';
            line.append(link);
          }
        } catch { /* Invalid tracking data must not prevent a status check. */ }
      }
      if (viewNow === 'pay-shipping' && ['paid','partial_refund'].includes(o.payment) &&
          o.state !== 'review' && ['packing','pending','draft','shipped','transit'].includes(item.status)) {
        line.append(button('Отменить отправление', () => perform({
          action:'cancel_shipment',order_id:o.order_id,shipment_id:item.id,key:keyFor(['cancel',o.order_id,item.id])
        },'Отменить отправление ' + item.id + ' по заказу № ' + o.order_id + '? Перед возвратом денег проверьте результат отмены и статус оплаты.')));
      }
      row.append(line);
    }
  }
  function renderLines(row,o) {
    row.append(el('h3','Состав заказа'));
    const controls = [];
    const paid = viewNow === 'pay-finance' && ['paid','partial_refund'].includes(o.payment);
    const canRefund = paid && o.state !== 'review' && o.shipments.length > 0 &&
      ['cancelled','delivered','returned'].includes(o.shipments[0].status) &&
      o.shipments.every(s=>s.status === o.shipments[0].status);
    if (paid && !canRefund) row.append(el('p','Возврат доступен после сверки, когда все отправления имеют один статус. Они должны быть отменены, доставлены или возвращены.','muted'));
    for (const line of o.lines) {
      const block = el('div',undefined,'section-head pay-line');
      const detail = el('div');
      detail.append(el('strong',line.title), el('div',[line.ean,line.quantity + ' × ' + money(line.unit_price_minor),
        'возвращено ' + line.refunded_quantity].join(' · '),'muted'));
      block.append(detail);
      const left = line.quantity - line.refunded_quantity;
      if (canRefund && left > 0) {
        const input = field(block,'К возврату, шт.',el('input'));
        input.type = 'number';
        input.required = true;
        input.min = input.value = '0';
        input.max = String(left);
        input.step = '1';
        controls.push({input,line});
      }
      row.append(block);
    }
    if (!controls.length) return;
    row.append(el('p','При отмене заказа с доставкой сначала отмените отправление и проверьте, не вернул ли Ozon деньги автоматически. Возврат денег сам по себе не восстанавливает остаток.','muted'));
    const total = el('strong');
    const refund = button('Запросить возврат',() => {
      if (!controls.every(c=>c.input.reportValidity())) return;
      const items = controls.filter(c=>c.input.valueAsNumber>0).map(c=>({ean:c.line.ean,quantity:c.input.valueAsNumber}));
      if (!items.length) return;
      perform({action:'refund',expected_refunded_minor:o.refunded_minor,order_id:o.order_id,key:keyFor(['refund',o.order_id,o.refunded_minor,items]),items},
        'Запросить возврат по заказу № ' + o.order_id + '? ' + total.textContent + '. ' + items.map(i=>i.ean + ' × ' + i.quantity).join(', '));
    });
    function update() {
      const amount = controls.reduce((sum,c)=>sum+c.input.valueAsNumber*c.line.unit_price_minor,0);
      refund.disabled = !controls.every(c=>c.input.validity.valid) || !Number.isSafeInteger(amount) || amount<=0 || amount>o.total_minor-o.refunded_minor;
      total.textContent = 'Товары к возврату — ' + money(amount);
    }
    for (const {input} of controls) input.oninput = update;
    update();
    const actions = el('div',undefined,'section-head');
    actions.append(button('Выбрать всё',() => {for (const {input} of controls) input.value=input.max; update();}),total,refund);
    row.append(actions);
  }
})();
