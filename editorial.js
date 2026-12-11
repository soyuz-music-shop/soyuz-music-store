(() => {
  'use strict';
  const page = document.body.dataset.editorialPage || 'home';
  const safeImage = value => typeof value === 'string' && /^editorial-images\/vk_-?\d+_\d+_\d+\.(?:jpg|png|webp)$/.test(value);
  const safeSource = value => { try { const u = new URL(value); return u.protocol === 'https:' && ['vk.com','www.vk.com','vk.ru','www.vk.ru'].includes(u.hostname) ? u.href : null; } catch { return null; } };
  const formatDate = value => { const date = new Date(value); return Number.isNaN(date.getTime()) ? '' : new Intl.DateTimeFormat('ru-RU',{day:'numeric',month:'long',year:'numeric'}).format(date); };
  const el = (tag, className, value) => { const node = document.createElement(tag); if (className) node.className = className; if (value) node.textContent = value; return node; };
  const imagesOf = item => Array.isArray(item.images) && item.images.length ? item.images.filter(safeImage) : (safeImage(item.image) ? [item.image] : []);
  function card(item, kind) {
    const url = new URL('publication.html', location.href);
    url.searchParams.set('type', kind); url.searchParams.set('id', item.id);
    const link = el('a','editorial-card'); link.href = url.href;
    const images = imagesOf(item);
    if (images.length) { const frame = el('div','editorial-card-image'); const img = el('img'); img.src = images[0]; img.alt = item.title || 'Фото публикации'; img.loading = 'lazy'; frame.append(img); link.append(frame); }
    const body = el('div','editorial-card-body');
    const time = el('time','',formatDate(item.published_at)); time.dateTime = item.published_at; body.append(time);
    body.append(el('h3','',item.title || 'Публикация'),el('p','',item.excerpt || ''));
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
    const images = imagesOf(item);
    if (images.length) {
      const gallery = el('div','editorial-gallery');
      images.forEach((source,index) => { const figure = el('figure'); const img = el('img'); img.src = source; img.alt = `${item.title} — фото ${index + 1} из ${images.length}`; img.loading = index ? 'lazy' : 'eager'; figure.append(img,el('figcaption','',`Фото ${index + 1} из ${images.length}`)); gallery.append(figure); });
      container.append(gallery);
    }
    if (item.body) container.append(el('div','editorial-body',item.body));
    const source = safeSource(item.source_url);
    if (source) { const link = el('a','editorial-source',item.external_only ? 'Читать статью полностью во ВКонтакте ↗' : 'Открыть исходный пост ↗'); link.href = source; link.target = '_blank'; link.rel = 'noopener noreferrer'; container.append(link); }
  }
  fetch('editorial-data.json',{cache:'no-store'}).then(response => { if (!response.ok) throw Error('Editorial feed unavailable'); return response.json(); }).then(data => {
    if (data.version !== 1 || !Array.isArray(data.news) || !Array.isArray(data.articles)) throw Error('Invalid editorial feed');
    if (page === 'home') list(document.querySelector('#editorial-home-news'),data.news,'news',3);
    else if (page === 'publication') publication(data);
    else list(document.querySelector('#editorial-list'),data[page] || [],page,12);
  }).catch(() => { const container = document.querySelector('#editorial-home-news,#editorial-list,#editorial-publication'); if (container) empty(container,'Не удалось загрузить публикации. Попробуйте обновить страницу.'); });
})();
