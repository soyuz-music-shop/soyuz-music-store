(() => {
  'use strict';
  const page = document.body.dataset.editorialPage || 'home';
  const safeImage = value => typeof value === 'string' && /^editorial-images\/vk_-?\d+_\d+_\d+\.(?:jpg|png|webp)$/.test(value);
  const safeSource = value => { try { const u = new URL(value); return u.protocol === 'https:' && ['vk.com','www.vk.com','vk.ru','www.vk.ru'].includes(u.hostname) ? u.href : null; } catch { return null; } };
  const formatDate = value => { const date = new Date(value); return Number.isNaN(date.getTime()) ? '' : new Intl.DateTimeFormat('ru-RU',{day:'numeric',month:'long',year:'numeric'}).format(date); };
  const el = (tag, className, value) => { const node = document.createElement(tag); if (className) node.className = className; if (value) node.textContent = value; return node; };
  const imagesOf = item => Array.isArray(item.images) && item.images.length ? item.images.filter(safeImage) : (safeImage(item.image) ? [item.image] : []);
  const linkName = url => {
    const host = url.hostname.replace(/^www\./,'').toLowerCase();
    if (host === 't.me' || host === 'telegram.me') return 'Telegram';
    if (host === 'max.ru') return 'MAX';
    if (host === 'ozon.ru') return 'Ozon';
    if (host === 'wildberries.ru') return 'Wildberries';
    if (host === 'market.yandex.ru') return 'Яндекс Маркет';
    if (host === 'avito.ru' || host === 'm.avito.ru') return 'Авито';
    if (host === 'vk.com' || host === 'vk.ru') return 'ВКонтакте';
    return host;
  };
  const marketplaceName = value => {
    const name = value.toLowerCase();
    if (name === 'wb' || name === 'wildberries') return 'Wildberries';
    if (name === 'авито' || name === 'avito') return 'Avito';
    if (name.startsWith('яндекс')) return 'Яндекс Маркет';
    return 'Ozon';
  };
  function appendLinkedText(container, value, clickable) {
    const text = typeof value === 'string' ? value : '';
    const matches = /(?:https?:\/\/|www\.)[^\s<>"'`]+/gi;
    let cursor = 0, match;
    while ((match = matches.exec(text))) {
      const segment = text.slice(cursor,match.index);
      const marketplaceMatch = segment.match(/(^|\s|[\p{Extended_Pictographic}\uFE0F])(?:(?:Купить|Заказать)[ \t]+на[ \t]+)?(Ozon|Озон|Wildberries|WB|Авито|Avito|Яндекс[ \t]+Маркет(?:е)?)[ \t]*[:\-–—→][ \t]*(?:\r?\n[ \t]*)?$/iu);
      const labelMatch = marketplaceMatch || segment.match(/(^|\s|[\p{Extended_Pictographic}\uFE0F])([\p{L}\p{N}][\p{L}\p{N} ._-]{0,40}):[ \t]*(?:\r?\n[ \t]*)?$/u);
      const before = labelMatch ? segment.slice(0,labelMatch.index + labelMatch[1].length) : segment;
      const raw = match[0].replace(/[.,;!?)]*$/,'');
      const suffix = match[0].slice(raw.length);
      let url;
      try { url = new URL(raw.startsWith('www.') ? `https://${raw}` : raw); } catch { url = null; }
      if (!url || !['https:','http:'].includes(url.protocol) || url.username || url.password) {
        container.append(document.createTextNode(segment + match[0]));
      } else {
        container.append(document.createTextNode(before));
        const label = marketplaceMatch ? marketplaceName(marketplaceMatch[2]) : labelMatch ? labelMatch[2].trim() : linkName(url);
        if (clickable) {
          const link = el('a','editorial-text-link',label); link.href = url.href; link.target = '_blank'; link.rel = 'noopener noreferrer'; container.append(link);
        } else container.append(document.createTextNode(label));
        if (suffix) container.append(document.createTextNode(suffix));
      }
      cursor = matches.lastIndex;
    }
    if (cursor < text.length) container.append(document.createTextNode(text.slice(cursor)));
  }
  function card(item, kind) {
    const url = new URL('publication.html', location.href);
    url.searchParams.set('type', kind); url.searchParams.set('id', item.id);
    const link = el('a','editorial-card'); link.href = url.href;
    const images = imagesOf(item).map(path=>'/api/v1/editorial/images/'+path.split('/').pop());
    if (images.length) { const frame = el('div','editorial-card-image'); const img = el('img'); img.src = images[0]; img.alt = item.title || 'Фото публикации'; img.loading = 'lazy'; frame.append(img); link.append(frame); }
    const body = el('div','editorial-card-body');
    const time = el('time','',formatDate(item.published_at)); time.dateTime = item.published_at; body.append(time);
    const excerpt = el('p'); appendLinkedText(excerpt,item.excerpt || '',false);
    body.append(el('h3','',item.title || 'Публикация'),excerpt);
    if (images.length > 1) body.append(el('span','editorial-count',`Фото: ${images.length}`));
    link.append(body); return link;
  }
  function empty(container, message) { container.replaceChildren(el('p','editorial-empty',message)); }
  function list(container, items, kind, pageSize) {
    let visible = 0;
    const more = document.querySelector('#editorial-more');
    const add = () => { const chunk = items.slice(visible,visible + pageSize); container.append(...chunk.map(item => card(item,kind))); visible += chunk.length; if (more) more.hidden = visible >= items.length; };
    if (!items.length) { empty(container,'Публикации пока не загружены.'); return; }
    add(); if (more) more.addEventListener('click',add);
  }
  function publication(data) {
    const container = document.querySelector('#editorial-publication');
    const query = new URLSearchParams(location.search); const kind = query.get('type'); const id = query.get('id');
    const item = (kind === 'news' || kind === 'articles') && data[kind].find(entry => entry.id === id);
    if (!item) { container.append(el('h1','','Публикация не найдена')); return; }
    document.title = `${item.title} — Союз Мьюзик`;
    const back = el('a','editorial-back','← К списку публикаций'); back.href = kind === 'news' ? 'news.html' : 'articles.html';
    const time = el('time','',formatDate(item.published_at)); time.dateTime = item.published_at;
    container.append(back,time,el('h1','',item.title));
    if (kind === 'articles') {
      const publisher = el('p', 'editorial-publisher', 'Статью публикует официальное сообщество ');
      const community = el('a', 'editorial-text-link', '«Куртка Болтендаля»');
      community.href = 'https://vk.ru/boltendal';
      community.target = '_blank';
      community.rel = 'noopener noreferrer';
      publisher.append(community, ' во ВКонтакте.');
      container.append(publisher);
    }
    const images = imagesOf(item).map(path=>'/api/v1/editorial/images/'+path.split('/').pop());
    if (images.length) {
      const gallery = el('div','editorial-gallery');
      let zoom, zoomImage;
      if (kind === 'news') {
        zoom = el('dialog','editorial-zoom');
        const close = el('button','editorial-zoom-close','Закрыть ×'); close.type = 'button'; close.addEventListener('click',() => zoom.close());
        zoomImage = el('img');
        zoom.append(close,zoomImage);
        zoom.addEventListener('click',event => { if (event.target === zoom) zoom.close(); });
        document.body.append(zoom);
      }
      images.forEach((source,index) => {
        const figure = el('figure'); const img = el('img'); img.src = source; img.alt = `${item.title} — фото ${index + 1} из ${images.length}`; img.loading = index ? 'lazy' : 'eager';
        if (zoom) {
          const trigger = el('button','editorial-zoom-trigger'); trigger.type = 'button'; trigger.setAttribute('aria-label',`Увеличить фото ${index + 1}`);
          trigger.append(img); trigger.addEventListener('click',() => { zoomImage.src = source; zoomImage.alt = img.alt; zoom.showModal(); }); figure.append(trigger);
        } else figure.append(img);
        figure.append(el('figcaption','',`Фото ${index + 1} из ${images.length}`)); gallery.append(figure);
      });
      container.append(gallery);
    }
    if (item.body) { const body = el('div','editorial-body'); appendLinkedText(body,item.body,true); container.append(body); }
    const source = safeSource(item.source_url);
    if (source && item.external_only) { const link = el('a','editorial-source','Читать статью полностью во ВКонтакте ↗'); link.href = source; link.target = '_blank'; link.rel = 'noopener noreferrer'; container.append(link); }
  }
  fetch('/api/v1/editorial',{cache:'no-store'}).then(response => { if (!response.ok) throw Error('Editorial feed unavailable'); return response.json(); }).then(data => {
    if (data.version !== 1 || !Array.isArray(data.news) || !Array.isArray(data.articles)) throw Error('Invalid editorial feed');
    if (page === 'home') list(document.querySelector('#editorial-home-news'),data.news,'news',5);
    else if (page === 'publication') publication(data);
    else list(document.querySelector('#editorial-list'),data[page] || [],page,12);
  }).catch(() => { const container = document.querySelector('#editorial-home-news,#editorial-list,#editorial-publication'); if (container) empty(container,'Не удалось загрузить публикации. Попробуйте обновить страницу.'); });
})();

