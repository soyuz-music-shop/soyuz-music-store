// V42: editor-curated new-release carousel. Product ids are links only;
// slide artwork is a separately uploaded PNG, never a product photo from Ozon.
let featuredConfig = null;
let featuredPage = 0;
let featuredTimer = null;
let featuredProductsById = new Map();

function featuredPageSize() {
  return window.innerWidth < 700 ? 1 : (window.innerWidth < 960 ? 2 : 3);
}

function visibleFeaturedSlides() {
  const config = featuredConfig;
  if (!config?.enabled || !Array.isArray(config.slides)) return [];
  return config.slides.filter(slide => /^new-release-images\/[a-zA-Z0-9._-]+\.png$/.test(slide.image || '')
    && featuredProductsById.has(String(slide.productId)) && slide.productId).map(slide => ({
      product: featuredProductsById.get(String(slide.productId)),
      image: slide.image,
      optimizedImage: /^new-release-images\/[a-zA-Z0-9._-]+\.webp$/.test(slide.optimizedImage || '') ? slide.optimizedImage : '',
      // Existing v42/v43 slides have no editable labels: use the COMPLETE catalog strings.
      artist: typeof slide.artist === 'string' ? slide.artist : null,
      title: typeof slide.title === 'string' ? slide.title : null,
      text: typeof slide.text === 'string' ? slide.text : ''
    }));
}

function stopFeaturedTimer() {
  if (featuredTimer) clearInterval(featuredTimer);
  featuredTimer = null;
}

function renderFeaturedCarousel() {
  const section = document.querySelector('#new-carousel');
  if (!section) return;
  const slides = visibleFeaturedSlides();
  section.hidden = !slides.length;
  stopFeaturedTimer();
  if (!slides.length) return;
  el('#featured-carousel-title').textContent = String(featuredConfig.title || 'Новинки');
  el('#featured-carousel-subtitle').textContent = String(featuredConfig.text || featuredConfig.subtitle || '');
  el('#featured-carousel-subtitle').hidden = !(featuredConfig.text || featuredConfig.subtitle);
  const pageSize = featuredPageSize();
  const pageCount = Math.ceil(slides.length / pageSize);
  featuredPage = Math.max(0, Math.min(featuredPage, pageCount - 1));
  const slice = slides.slice(featuredPage * pageSize, (featuredPage + 1) * pageSize);
  // v45: fill the entire carousel width with the cards on the CURRENT page,
  // including partially filled last pages (1 or 2 items of a 3-item page).
  const featuredGrid = el('#featured-items');
  featuredGrid.style.setProperty('--featured-visible-columns', String(slice.length));
  featuredGrid.dataset.visibleCount = String(slice.length);
  featuredGrid.innerHTML = slice.map(({product,image,optimizedImage,artist,title,text}) => {
    // Do NOT use productDisplayName(): it splits off bracketed details.
    // Editing only changes carousel presentation, never product data or its link.
    const slideArtist = artist === null ? String(product.artist || '').trim() : artist;
    const slideTitle = title === null ? String(product.title || '').trim() : title;
    const slideText = String(text || '');
    const responsiveImage = optimizedImage
      ? `<picture><source srcset="${safe(optimizedImage)}" type="image/webp"><img src="${safe(image)}" alt="" loading="lazy" decoding="async"></picture>`
      : `<img src="${safe(image)}" alt="" loading="lazy" decoding="async">`;
    return `<button class="featured-item" type="button" data-featured-product="${safe(product.id)}" aria-label="Открыть карточку: ${safe(slideArtist)} — ${safe(slideTitle)}">
      <span class="featured-image">${responsiveImage}</span>
      <span class="featured-item-text"><strong class="featured-item-artist">${safe(slideArtist)}</strong><span class="featured-item-album">${safe(slideTitle)}</span>${slideText ? `<span class="featured-item-description">${safe(slideText)}</span>` : ''}</span>
    </button>`;
  }).join('');
  const dots = el('#featured-pagination');
  dots.innerHTML = Array.from({length: pageCount},(_,i) => `<button class="featured-dot" type="button" data-featured-page="${i}" aria-label="Страница ${i+1}" aria-current="${featuredPage===i}"></button>`).join('');
  el('#featured-prev').disabled = pageCount < 2;
  el('#featured-next').disabled = pageCount < 2;
  if (featuredConfig.autoplay && pageCount > 1 && !window.matchMedia('(prefers-reduced-motion: reduce)').matches && !document.hidden) {
    const seconds = Math.min(20, Math.max(3, Number(featuredConfig.intervalSeconds) || 5));
    featuredTimer = setInterval(() => { featuredPage = (featuredPage + 1) % pageCount; renderFeaturedCarousel(); }, seconds * 1000);
  }
}

// v47: vertical scrolling stays native; a deliberate horizontal touch swipe changes pages.
// No third-party slider, no extra downloads and no accidental product opening after a swipe.
(() => {
  const track = document.querySelector('#featured-items');
  if (!track) return;
  let start = null;
  let ignoreClick = false;
  track.addEventListener('touchstart', event => {
    if (event.touches.length !== 1) { start = null; return; }
    const touch = event.touches[0];
    start = { x: touch.clientX, y: touch.clientY };
  }, { passive: true });
  track.addEventListener('touchcancel', () => { start = null; }, { passive: true });
  track.addEventListener('touchend', event => {
    if (!start || event.changedTouches.length !== 1) { start = null; return; }
    const touch = event.changedTouches[0];
    const dx = touch.clientX - start.x;
    const dy = touch.clientY - start.y;
    start = null;
    if (Math.abs(dx) < 45 || Math.abs(dx) < Math.abs(dy) * 1.3) return;
    const pages = Math.ceil(visibleFeaturedSlides().length / featuredPageSize());
    if (pages < 2) return;
    ignoreClick = true;
    setTimeout(() => { ignoreClick = false; }, 450);
    featuredPage = (featuredPage + (dx < 0 ? 1 : -1) + pages) % pages;
    renderFeaturedCarousel();
  }, { passive: true });
  track.addEventListener('click', event => {
    if (!ignoreClick) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    ignoreClick = false;
  }, true);
})();

document.addEventListener('click', event => {
  const item = event.target.closest('[data-featured-product]');
  if (item) {
    const product = products.find(product => String(product.id) === item.dataset.featuredProduct);
    if (product) openProduct(product);
    return;
  }
  const page = event.target.closest('[data-featured-page]');
  if (page) { featuredPage = Number(page.dataset.featuredPage); renderFeaturedCarousel(); return; }
  if (event.target.closest('#featured-prev') || event.target.closest('#featured-next')) {
    const totalPages = Math.ceil(visibleFeaturedSlides().length / featuredPageSize());
    if (totalPages < 2) return;
    featuredPage = (featuredPage + (event.target.closest('#featured-next') ? 1 : -1) + totalPages) % totalPages;
    renderFeaturedCarousel();
  }
});
window.addEventListener('resize', () => {
  const current = featuredPageSize();
  if (current !== window.soyuzFeaturedPageSize) { window.soyuzFeaturedPageSize = current; featuredPage = 0; renderFeaturedCarousel(); }
});
document.addEventListener('visibilitychange', () => {
  // Pause offscreen rotation without reconstructing the cards or refetching assets.
  if (document.hidden) stopFeaturedTimer();
  else if (featuredConfig?.autoplay) renderFeaturedCarousel();
});

let products = [];
let checkSnapshot;
const checkoutDemo = document.documentElement.hasAttribute('data-checkout-demo');
let demoBarcodes;
let artistNames = [];
let waitlistRows = [];

window.addEventListener('pageshow', () => {
  if ('scrollRestoration' in history) history.scrollRestoration = 'manual';
  if (location.hash) history.replaceState(null, '', location.pathname + location.search);
  resetCategoryToAll();
  requestAnimationFrame(() => window.scrollTo({ top: 0, left: 0, behavior: 'instant' }));
});

const state = {
  search: '',
  category: 'all',
  edition: 'all',
  artist: '',
  label: '',
  stockOnly: false,
  maxPrice: 100000,
  sort: 'new',
  favoritesOnly: false,
  visibleCount: 48,
  favorites: new Set(checkoutDemo ? [] : JSON.parse(localStorage.getItem('soyuz-favorites') || '[]')),
  cart: checkoutDemo ? [] : readCart()
};

const el = (selector) => document.querySelector(selector);
const all = (selector) => [...document.querySelectorAll(selector)];
const money = (value) => new Intl.NumberFormat('ru-RU').format(value) + ' ₽';
const itemPrice = product => product.price > 0 ? money(product.price) : '—';
const onSale = product => product.price > 0 && product.available !== false && cartLimit(product) > 0;
const NEW_PRODUCT_WINDOW_DAYS = 7;

function isRecentlyPublished(value, windowDays = NEW_PRODUCT_WINDOW_DAYS) {
  const match = String(value || '').match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (!match) return false;
  const publishedDay = Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  const now = new Date();
  const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
  const ageDays = Math.floor((today - publishedDay) / 86400000);
  return ageDays >= 0 && ageDays <= windowDays;
}
const normalizeSearchText = value => String(value ?? '')
  .toLocaleLowerCase('ru')
  .replace(/ё/g, 'е')
  .replace(/[^a-zа-я0-9]+/gi, ' ')
  .trim();
const safe = (value) => String(value ?? '').replace(/[&<>'"]/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;'
}[char]));

function splitProductTitle(value) {
  const text = String(value || '').trim();
  const bracket = text.indexOf('(');
  if (bracket <= 0) return { main: text, details: '' };
  return {
    main: text.slice(0, bracket).trim(),
    details: text.slice(bracket).trim()
  };
}

function productDisplayName(product) {
  const artist = splitProductTitle(product.artist);
  const title = splitProductTitle(product.title);
  return {
    artist: artist.main,
    title: title.main,
    details: [artist.details, title.details].filter(Boolean).join(' ')
  };
}

const artistGroup = artist => {
  const firstLetter = normalizeSearchText(artist).charAt(0).toLocaleUpperCase('ru') || '#';
  return /[A-ZА-Я0-9]/.test(firstLetter) ? firstLetter : '#';
};

const artistNameScore = artist => {
  const letters = String(artist).replace(/[^a-zа-яё]/gi, '');
  const hasUpper = /[A-ZА-ЯЁ]/.test(letters);
  const hasLower = /[a-zа-яё]/.test(letters);
  return (hasUpper && hasLower ? 10 : 0) + Math.min(String(artist).length, 100) / 1000;
};

function renderArtistList(query = '') {
  const normalizedQuery = normalizeSearchText(query);
  const groups = new Map();
  artistNames
    .filter(artist => !normalizedQuery || normalizeSearchText(artist).includes(normalizedQuery))
    .forEach(artist => {
      const letter = artistGroup(artist);
      if (!groups.has(letter)) groups.set(letter, []);
      groups.get(letter).push(artist);
    });
  const rank = letter => /[А-Я]/.test(letter) ? 0 : /[A-Z]/.test(letter) ? 1 : /[0-9]/.test(letter) ? 2 : 3;
  const orderedGroups = [...groups.entries()].sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b, 'ru'));
  el('#artist-dropdown').innerHTML = orderedGroups.length
    ? orderedGroups.map(([letter, names]) => `<div class="artist-letter">${safe(letter)}</div>${names.map(artist => `<button class="artist-option" type="button" role="option" data-artist="${safe(artist)}">${safe(artist)}</button>`).join('')}`).join('')
    : '<p class="artist-empty">Исполнители не найдены</p>';
}

function setArtistDropdown(open) {
  el('#artist-dropdown').hidden = !open;
  el('#artist-filter').setAttribute('aria-expanded', String(open));
}

function descriptionHtml(value) {
  const raw = String(value || '').trim();
  const text = raw.replace(/\s+/g, ' ').trim();
  if (!text) return '';
  const heading = raw.match(/трек\s*-?\s*лист\s*:?\s*/i);
  if (!heading) return `<p class="detail-description">${safe(text)}</p>`;

  const intro = raw.slice(0, heading.index).replace(/\s+/g, ' ').trim();
  const trackText = raw.slice(heading.index + heading[0].length).trim();
  let tracks = trackText.split(/\n+/).map(line => line.trim()).filter(Boolean);
  if (tracks.length < 2) {
    const markers = [...trackText.matchAll(/(?:^|\s)((?:[A-ZА-Я]\s*)?\d{1,3})[.)]\s*/gi)];
    tracks = markers.map((marker, index) => {
      const start = marker.index + marker[0].length;
      const end = index + 1 < markers.length ? markers[index + 1].index : trackText.length;
      const title = trackText.slice(start, end).trim();
      return title ? `${marker[1]}. ${title}` : '';
    }).filter(Boolean);
  }
  if (!tracks.length) return `<p class="detail-description">${safe(text)}</p>`;

  return `${intro ? `<p class="detail-description">${safe(intro)}</p>` : ''}
    <div class="tracklist-block">
      <strong>Треклист</strong>
      <div class="tracklist-lines">${tracks.map(track => `<div>${safe(track)}</div>`).join('')}</div>
    </div>`;
}
const categoryName = { vinyl: 'Винил', cd: 'CD', tape: 'Кассета', book: 'Книга', movie: 'Фильм' };
const categoryColor = {
  vinyl: 'linear-gradient(135deg,#111,#6b5018)',
  cd: 'linear-gradient(135deg,#1d2430,#5f6470)',
  tape: 'linear-gradient(135deg,#111,#b18c30)',
  book: 'linear-gradient(135deg,#171613,#876b32)',
  movie: 'linear-gradient(135deg,#251b1b,#7a2020)'
};

// Ozon names contain the carrier in parentheses (e.g. 2LP/Виниловая пластинка).
// Prefer an explicit type from the name or carrier attributes to the legacy category.
const carrierMarkers = [
  ['book', /(?:печатн[а-яё]*\s+)?книг[а-яё]*|книжн[а-яё]*\s+издани[а-яё]*|\bbook\b/i],
  ['vinyl', /винил[а-яё]*|грампластин[а-яё]*|пластинк[а-яё]*|\b(?:\d+\s*)?lp\b|\bvinyl\b/i],
  ['tape', /аудиокассет[а-яё]*|кассет[а-яё]*|\b(?:\d+\s*)?mc\b|\bcassette\b/i],
  ['cd', /компакт[\s-]*диск[а-яё]*|\b(?:\d+\s*)?(?:sacd|cd)\b/i],
  ['movie', /(?:видео)?фильм[а-яё]*|\b(?:\d+\s*)?(?:dvd|blu[\s-]*ray|bd)\b/i]
];
const knownCategories = new Set(carrierMarkers.map(([category]) => category));
const uniqueCategories = categories => [...new Set(categories.filter(category => knownCategories.has(category)))];
function categoriesFromCarrier(value, explicitOnly = false) {
  const source = String(value ?? '').trim();
  const matches = [];
  for (const [category, pattern] of carrierMarkers) {
    for (const match of source.matchAll(new RegExp(pattern.source, 'gi'))) {
      matches.push({ category, index: match.index, end: match.index + match[0].length });
    }
  }
  matches.sort((a, b) => a.index - b.index);
  const accepted = [];
  for (const match of matches) {
    const prefix = source.slice(0, match.index);
    const previous = accepted[accepted.length - 1];
    if (explicitOnly && prefix.trim() && !/[\/|+&,;]\s*$/.test(prefix)
        && !/\s(?:and|и)\s*$/i.test(prefix)
        && !(previous && !source.slice(previous.end, match.index).trim())) continue;
    accepted.push(match);
  }
  return uniqueCategories(accepted.map(match => match.category));
}
function categoriesFromOzonName(value, allowSuffix = true) {
  const name = String(value ?? '').trim();
  const groups = [...name.matchAll(/\(([^()]*)\)|\[([^\[\]]*)\]/g)];
  const grouped = uniqueCategories(groups.flatMap(group => categoriesFromCarrier(group[1] ?? group[2], true)));
  if (grouped.length) return grouped;
  if (!allowSuffix) return [];
  const token = /(?:\d+\s*)?(?:LP|MC|SACD|CD|DVD|Blu[\s-]*Ray|Виниловая пластинка|Аудиокассета|Компакт[\s-]*диск|Печатная книга|Книга)/.source;
  const suffix = name.match(new RegExp('(?:^|[\\s/])(' + token + '(?:\\s*(?:[+&/|,;]|and|и)\\s*' + token + ')*)\\s*$', 'i'));
  return suffix ? categoriesFromCarrier(suffix[1]) : [];
}
const carrierSpecKeys = ['тип носителя', 'формат носителя', 'тип книги', 'тип товара', 'тип', 'формат', 'тип издания'];
function categoriesFromSpecs(specs = {}) {
  const fields = Object.entries(specs ?? {});
  for (const key of carrierSpecKeys) {
    const entry = fields.find(([name]) => String(name).trim().toLocaleLowerCase('ru') === key);
    const categories = categoriesFromCarrier(entry?.[1]);
    if (categories.length) return categories;
  }
  const isbn = fields.find(([name]) => String(name).trim().toLowerCase() === 'isbn');
  return /\d{9,}/.test(String(isbn?.[1] ?? '').replace(/[\s-]/g, '')) ? ['book'] : [];
}
function catalogCategories(product) {
  const named = categoriesFromOzonName(product.title);
  if (!named.length) named.push(...categoriesFromOzonName(product.artist, false));
  const spec = categoriesFromSpecs(product.specs);
  const recorded = uniqueCategories(Array.isArray(product.categories) ? product.categories : []);
  if (named.length > 1) return named;
  if (named.length) return spec.length > 1 && spec.includes(named[0]) ? uniqueCategories([...named, ...spec]) : named;
  if (spec.length) return spec;
  const format = categoriesFromCarrier(product.format);
  if (format.length > 1) return format;
  if (recorded.length > 1) return recorded;
  const stored = knownCategories.has(product.category) ? product.category : recorded[0] || '';
  if (stored === 'cd' && format.length && format[0] !== 'cd') return format;
  return stored ? [stored] : format;
}
function carrierBadges(product) {
  const categories = product.categories || catalogCategories(product);
  const labels = { vinyl: 'LP', cd: 'CD', tape: 'MC', book: 'Книга' };
  const relevantSpecs = Object.entries(product.specs || {}).filter(([name]) => carrierSpecKeys.includes(String(name).trim().toLocaleLowerCase('ru'))).map(([,value]) => value);
  const source = [product.title, product.artist, product.format, ...relevantSpecs].join(' ');
  return categories.flatMap(category => {
    if (category !== 'movie') return labels[category] ? [labels[category]] : [];
    const video = [];
    if (/\b(?:\d+\s*)?dvd\b/i.test(source)) video.push('DVD');
    if (/\b(?:\d+\s*)?(?:blu[\s-]*ray|bd)\b/i.test(source)) video.push('Blu-ray');
    return video.length ? video : ['Фильм'];
  });
}

function editionMatches(product, selection) {
  if (selection === 'all') return true;
  // Edition classification is sourced only from the catalog's "Издание" spec.
  // Semicolon-combined values such as "Импортное;Коллекционное" are supported.
  const editions = String(product.specs?.['Издание'] || '')
    .split(/[;,|]/)
    .map(value => value.trim().toLocaleLowerCase('ru'));
  return editions.includes(selection === 'import' ? 'импортное' : 'российское');
}

// Catalog label values are taken from the product card, not inferred from its title or vendor.
const normalizeLabel = value => String(value ?? '').normalize('NFKC').trim().replace(/\s+/g, ' ');
const labelKey = value => normalizeLabel(value).toLocaleLowerCase('ru');
const unspecifiedLabels = new Set(['', '-', '—', '–', 'нет', 'не указан', 'не указано', 'без лейбла', 'другой', 'другой лейбл', 'other', 'other label', 'n/a']);
function productLabelNames(product) {
  const specs = product.specs || {};
  const candidates = [
    ...Object.entries(specs).filter(([name]) => /^(?:музыкальный\s+)?лейбл$/i.test(normalizeLabel(name))).map(([,value]) => value),
    product.publisher,
    ...Object.entries(specs).filter(([name]) => /^издатель(?:ство)?$/i.test(normalizeLabel(name))).map(([,value]) => value)
  ];
  for (const candidate of candidates) {
    const names = (Array.isArray(candidate) ? candidate : [candidate])
      .flatMap(value => normalizeLabel(value).split(';'))
      .map(normalizeLabel).filter(name => !unspecifiedLabels.has(labelKey(name)));
    if (names.length) return [...new Map(names.map(name => [labelKey(name), name])).values()];
  }
  return [];
}

let productLabelKeys = new Map();
function populateLabelFilter() {
  const namesByKey = new Map();
  productLabelKeys = new Map();
  products.forEach(product => {
    const names = productLabelNames(product);
    const keys = names.map(name => 'label:' + labelKey(name));
    productLabelKeys.set(product, keys);
    names.forEach((name, index) => {
      const current = namesByKey.get(keys[index]);
      if (!current || artistNameScore(name) > artistNameScore(current)) namesByKey.set(keys[index], name);
    });
  });
  const collator = new Intl.Collator('ru', { sensitivity: 'base', numeric: true });
  const select = el('#label-filter');
  const options = [['', 'Все лейблы'], ...[...namesByKey.entries()].sort((a,b) => collator.compare(a[1],b[1]))];
  select.replaceChildren(...options.map(([key, name]) => new Option(name, key)));
  if (!options.some(([key]) => key === state.label)) state.label = '';
  select.value = state.label;
}
function labelMatches(product, selection) {
  return !selection || (productLabelKeys.get(product) || []).includes(selection);
}

function filteredProducts() {
  const queryTokens = normalizeSearchText(state.search).split(/\s+/).filter(Boolean);
  const artistQuery = normalizeSearchText(state.artist);
  const result = products.filter(product => {
    const searchable = normalizeSearchText([
      product.artist,
      product.title,
      product.format,
      product.detail,
      product.genre,
      product.publisher,
      product.description,
      ...Object.entries(product.specs || {}).flat()
    ].join(' '));
    return (!queryTokens.length || queryTokens.every(token => searchable.includes(token)))
      && (state.category === 'all' || product.categories.includes(state.category))
      && editionMatches(product, state.edition)
      && (!artistQuery || normalizeSearchText(product.artist).includes(artistQuery))
      && labelMatches(product, state.label)
      && (!state.stockOnly || onSale(product))
      && (product.price == null || product.price <= state.maxPrice)
      && (!state.favoritesOnly || state.favorites.has(product.id));
  });
  result.sort((a, b) => {
    if (state.sort.startsWith('price-') && (a.price == null || b.price == null)) {
      return Number(a.price == null) - Number(b.price == null);
    }
    if (state.sort === 'price-asc') return a.price - b.price;
    if (state.sort === 'price-desc') return b.price - a.price;
    if (state.sort === 'title') return `${a.artist}${a.title}`.localeCompare(`${b.artist}${b.title}`, 'ru');
    return String(b.publishedAt || '').localeCompare(String(a.publishedAt || '')) || (b.year || 0) - (a.year || 0);
  });
  return result;
}

function productCard(product) {
  const favorite = state.favorites.has(product.id);
  const available = onSale(product);
  const waiting = window.SOYUZ_AUTH?.isWaiting(product.id) || false;
  const cover = product.image
    ? `<img class="cover-image" src="${safe(product.image)}" alt="" loading="lazy" decoding="async">`
    : '';
  const badges = carrierBadges(product);
  const displayName = productDisplayName(product);
  const badge = product.badge && product.badge !== 'Новинка'
    ? product.badge
    : (isRecentlyPublished(product.publishedAt) ? 'Новинка' : '');
  return `<article class="product-card" data-category="${safe(product.category)}" data-product="${safe(product.id)}" tabindex="0" aria-label="Подробнее: ${safe(displayName.artist)} — ${safe(displayName.title)}">
    <div class="cover ${product.image ? 'has-image' : ''}" style="--cover:${categoryColor[product.category] || categoryColor.cd}" data-mark="${safe(product.artist)}">
      ${cover}
      ${badge ? `<span class="badge">${safe(badge)}</span>` : ''}
    </div>
    <div class="product-info">
      <div class="product-title-row"><div class="product-title-copy"><h3>${safe(displayName.artist)}</h3>${displayName.title ? `<h4>${safe(displayName.title)}</h4>` : ''}</div><button class="favorite-button ${favorite ? 'active' : ''}" type="button" data-favorite="${safe(product.id)}" aria-label="${favorite ? 'Убрать из избранного' : 'Добавить в избранное'}">${favorite ? '♥' : '♡'}</button></div>
      ${displayName.details ? `<p class="album-details">${safe(displayName.details)}</p>` : '<p class="album-details empty" aria-hidden="true"></p>'}
      ${badges.length ? `<div class="chips">${badges.map(label => `<span>${safe(label)}</span>`).join('')}</div>` : ''}
      <div class="price-row"><span class="price">${itemPrice(product)}</span><span class="stock ${available ? '' : 'out'}">${available ? '✓ В продаже' : 'Нет в наличии'}</span></div>
      <button class="buy-button" type="button" ${available ? `data-buy="${safe(product.id)}"` : `data-waitlist="${safe(product.id)}"${waiting ? ' data-waiting="true" aria-pressed="true"' : ''}`}>${available ? 'В корзину' : (waiting ? '✓ В листе ожидания' : 'Сообщить о поступлении')}</button>
    </div>
  </article>`;
}

let openProductId = null;

function openProduct(product) {
  if (!product) return;
  openProductId = product.id;
  const favorite = state.favorites.has(product.id);
  const available = onSale(product);
  const waiting = window.SOYUZ_AUTH?.isWaiting(product.id) || false;
  const images = (product.images?.length ? product.images : [product.image]).filter(Boolean);
  const specs = Object.entries(product.specs || {});
  const description = descriptionHtml(product.description);
  const displayName = productDisplayName(product);
  const defaultTab = description ? 'description' : 'specs';
  el('#product-detail').innerHTML = `
    <div class="detail-gallery">
      ${images[0] ? `<img class="detail-main-image" id="detail-main-image" src="${safe(images[0])}" alt="${safe(displayName.title || displayName.artist)}">` : '<div class="detail-image-placeholder">Нет изображения</div>'}
      ${images.length > 1 ? `<div class="detail-thumbnails">${images.slice(0, 10).map((image, index) => `<button type="button" data-detail-image="${safe(image)}" aria-label="Показать фото ${index + 1}"><img src="${safe(image)}" alt="" loading="lazy"></button>`).join('')}</div>` : ''}
    </div>
    <div class="detail-content">
      <p class="eyebrow">${safe(product.categories.map(category => categoryName[category]).filter(Boolean).join(' + ') || 'Товар')}</p>
      <h2>${safe(displayName.artist)}</h2>
      ${displayName.title ? `<p class="detail-title">${safe(displayName.title)}</p>` : ''}
      ${displayName.details ? `<p class="album-details detail-name-details">${safe(displayName.details)}</p>` : ''}
      <div class="detail-price-row"><strong>${itemPrice(product)}</strong><span class="stock ${available ? '' : 'out'}">${available ? '✓ В продаже' : 'Нет в наличии'}</span></div>
      <div class="detail-actions">
        <button class="buy-button" type="button" ${available ? `data-buy="${safe(product.id)}"` : `data-waitlist="${safe(product.id)}"${waiting ? ' data-waiting="true" aria-pressed="true"' : ''}`}>${available ? 'В корзину' : (waiting ? '✓ В листе ожидания' : 'Сообщить о поступлении')}</button>
        <button class="detail-favorite ${favorite ? 'active' : ''}" type="button" data-favorite="${safe(product.id)}">${favorite ? '♥ В избранном' : '♡ В избранное'}</button>
      </div>
      <div class="detail-tabs" role="tablist" aria-label="Информация о товаре">
        <button class="detail-tab ${defaultTab === 'description' ? 'active' : ''}" type="button" role="tab" aria-selected="${defaultTab === 'description'}" data-detail-tab="description" ${description ? '' : 'disabled'}>Описание</button>
        <button class="detail-tab ${defaultTab === 'specs' ? 'active' : ''}" type="button" role="tab" aria-selected="${defaultTab === 'specs'}" data-detail-tab="specs" ${specs.length ? '' : 'disabled'}>Характеристики</button>
      </div>
      <section class="detail-tab-panel" data-detail-panel="description" role="tabpanel" ${defaultTab === 'description' ? '' : 'hidden'}>
        ${description || '<p class="detail-empty">Описание пока не добавлено.</p>'}
      </section>
      <section class="detail-tab-panel" data-detail-panel="specs" role="tabpanel" ${defaultTab === 'specs' ? '' : 'hidden'}>
        ${specs.length ? `<dl class="detail-specs">${specs.map(([label, value]) => `<div><dt>${safe(label)}</dt><dd>${safe(value)}</dd></div>`).join('')}</dl>` : '<p class="detail-empty">Характеристики пока не добавлены.</p>'}
      </section>
    </div>`;
  if (!el('#product-dialog').open) el('#product-dialog').showModal();
}

function render() {
  const result = filteredProducts();
  el('#product-grid').innerHTML = result.slice(0, state.visibleCount).map(productCard).join('');
  el('#result-count').textContent = result.length;
  el('#empty-state').hidden = result.length !== 0;
  el('#load-more').hidden = state.visibleCount >= result.length;
  el('#favorite-count').textContent = state.favorites.size;
  el('#cart-count').textContent = state.cart.length;
  if (checkoutDemo) updateDemoButton();
  el('#favorites-button').classList.toggle('selected', state.favoritesOnly);
  el('#favorites-back').hidden = !state.favoritesOnly;
  renderNotifications();
}

function availableNotifications() {
  const productMap = new Map(products.map(product => [String(product.id), product]));
  return waitlistRows
    .map(row => ({ row, product: productMap.get(String(row.product_id)) }))
    .filter(item => item.product && onSale(item.product));
}

function renderNotifications() {
  const notifications = availableNotifications();
  const unread = notifications.filter(item => !item.row.read_at);
  const counter = el('#notification-count');
  counter.textContent = unread.length;
  counter.hidden = unread.length === 0;
  el('#notification-list').innerHTML = notifications.length
    ? notifications.map(({ row, product }) => `
      <button class="notification-item" type="button" data-notification-product="${safe(product.id)}">
        <strong>${safe(row.product_title || [product.artist, product.title].filter(Boolean).join(' — '))}</strong>
        <span>Товар снова в наличии — открыть карточку</span>
      </button>`).join('')
    : '<p class="notification-empty">Новых уведомлений нет.</p>';
}

function persist() {
  if (checkoutDemo) return;
  localStorage.setItem('soyuz-favorites', JSON.stringify([...state.favorites]));
  localStorage.setItem('soyuz-cart', JSON.stringify(state.cart));
}

let toastTimer;
function toast(message) {
  const node = el('#toast');
  node.textContent = message;
  node.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.classList.remove('show'), 1800);
}

document.addEventListener('click', async event => {
  const favorite = event.target.closest('[data-favorite]');
  const buy = event.target.closest('[data-buy]');
  const waitlist = event.target.closest('[data-waitlist]');
  const jump = event.target.closest('[data-category-jump]');
  const detailImage = event.target.closest('[data-detail-image]');
  const detailTab = event.target.closest('[data-detail-tab]');
  const notificationProduct = event.target.closest('[data-notification-product]');
  const card = event.target.closest('[data-product]');
  if (notificationProduct) {
    el('#notification-dialog').close();
    openProduct(products.find(item => item.id === notificationProduct.dataset.notificationProduct));
    return;
  }
  if (favorite) {
    const id = favorite.dataset.favorite;
    state.favorites.has(id) ? state.favorites.delete(id) : state.favorites.add(id);
    persist();
    render();
    if (el('#product-dialog')?.open && openProductId === id) openProduct(products.find(item => item.id === id));
    return;
  }
  if (buy) {
    checkSnapshot?.();
    const product = products.find(item => item.id === buy.dataset.buy);
    if (!product || !onSale(product)) return;
    const count = state.cart.filter(id => id === product.id).length;
    if (count >= cartLimit(product) || (!count && new Set(state.cart).size >= 100)) {
      if (el('#product-dialog').open) el('#product-dialog').close();
      renderCart();
      el('#cart-note').textContent = count >= cartLimit(product)
        ? 'Больше экземпляров этого товара добавить нельзя.'
        : 'В заказе может быть до 100 разных товаров.';
      el('#cart-dialog').showModal();
      return;
    }
    state.cart.push(product.id);
    persist();
    render();
    toast(`${product.artist} — добавлено в корзину`);
    return;
  }
  if (waitlist) {
    if (checkoutDemo) {
      toast('Лист ожидания отключён в тесте');
      return;
    }
    const product = products.find(item => item.id === waitlist.dataset.waitlist);
    if (!product) return;
    if (window.SOYUZ_AUTH?.isWaiting(product.id)) {
      toast('Вы уже в листе ожидания');
      return;
    }
    try {
      if (!window.SOYUZ_AUTH?.getSession()?.access_token) {
        window.SOYUZ_AUTH?.requestWaitlistAfterLogin(product);
        return;
      }
      const added = await window.SOYUZ_AUTH?.addToWaitlist(product);
      if (added) {
        render();
        if (el('#product-dialog')?.open && openProductId === product.id) openProduct(product);
        toast('Товар добавлен в лист ожидания');
      }
    } catch (error) {
      toast(error.message);
    }
    return;
  }
  if (jump) {
    const input = document.querySelector(`input[name="category"][value="${jump.dataset.categoryJump}"]`);
    input.checked = true;
    state.category = input.value;
    state.visibleCount = 48;
    render();
    el('#catalog').scrollIntoView();
    return;
  }
  if (detailImage) {
    el('#detail-main-image').src = detailImage.dataset.detailImage;
    return;
  }
  if (detailTab && !detailTab.disabled) {
    all('[data-detail-tab]').forEach(tab => {
      const active = tab === detailTab;
      tab.classList.toggle('active', active);
      tab.setAttribute('aria-selected', String(active));
    });
    all('[data-detail-panel]').forEach(panel => {
      panel.hidden = panel.dataset.detailPanel !== detailTab.dataset.detailTab;
    });
    return;
  }
  if (card) openProduct(products.find(item => item.id === card.dataset.product));
});

document.addEventListener('keydown', event => {
  const card = event.target.closest?.('[data-product]');
  if (card && (event.key === 'Enter' || event.key === ' ')) {
    event.preventDefault();
    openProduct(products.find(item => item.id === card.dataset.product));
  }
});

all('input[name="category"]').forEach(input => input.addEventListener('change', () => {
  state.category = input.value;
  state.visibleCount = 48;
  render();
}));
all('input[name="edition"]').forEach(input => input.addEventListener('change', () => {
  state.edition = input.value;
  state.visibleCount = 48;
  render();
}));

function resetCategoryToAll() {
  state.category = 'all';
  state.visibleCount = 48;
  const allCategory = document.querySelector('input[name="category"][value="all"]');
  if (allCategory) allCategory.checked = true;
  if (products.length) render();
}

window.addEventListener('soyuz-auth-change', resetCategoryToAll);
window.addEventListener('soyuz-waitlist-change', event => {
  waitlistRows = event.detail?.rows || [];
  if (products.length) render();
  else renderNotifications();
});
el('#artist-filter').addEventListener('input', event => {
  state.artist = event.target.value;
  state.visibleCount = 48;
  renderArtistList(event.target.value);
  setArtistDropdown(true);
  render();
});
el('#artist-filter').addEventListener('focus', () => {
  renderArtistList();
  setArtistDropdown(true);
});
el('#artist-filter').addEventListener('keydown', event => {
  if (event.key === 'Escape') setArtistDropdown(false);
  if (event.key === 'ArrowDown') {
    event.preventDefault();
    setArtistDropdown(true);
    el('#artist-dropdown .artist-option')?.focus();
  }
});
el('#artist-dropdown').addEventListener('click', event => {
  const option = event.target.closest('[data-artist]');
  if (!option) return;
  state.artist = option.dataset.artist;
  state.visibleCount = 48;
  el('#artist-filter').value = state.artist;
  setArtistDropdown(false);
  render();
});
document.addEventListener('click', event => {
  if (!event.target.closest('.artist-combobox')) setArtistDropdown(false);
});
el('#label-filter').addEventListener('change', event => {
  state.label = event.target.value;
  state.visibleCount = 48;
  render();
});
el('#stock-only').addEventListener('change', event => {
  state.stockOnly = event.target.checked;
  state.visibleCount = 48;
  render();
});
el('#price-range').addEventListener('input', event => {
  state.maxPrice = Number(event.target.value);
  state.visibleCount = 48;
  el('#price-output').textContent = money(state.maxPrice);
  render();
});
el('#sort-select').addEventListener('change', event => {
  state.sort = event.target.value;
  state.visibleCount = 48;
  render();
});
el('#search-form').addEventListener('submit', event => {
  event.preventDefault();
  state.search = el('#header-search').value.trim();
  state.category = 'all';
  state.edition = 'all';
  state.artist = '';
  state.label = '';
  state.stockOnly = false;
  state.maxPrice = Number(el('#price-range').max);
  state.favoritesOnly = false;
  state.visibleCount = 48;
  el('#artist-filter').value = '';
  el('#label-filter').value = '';
  el('#stock-only').checked = false;
  el('#price-range').value = state.maxPrice;
  el('#price-output').textContent = money(state.maxPrice);
  document.querySelector('input[name="category"][value="all"]').checked = true;
  document.querySelector('input[name="edition"][value="all"]').checked = true;
  setArtistDropdown(false);
  render();
  el('#catalog').scrollIntoView({ behavior: 'smooth', block: 'start' });
});
el('#header-search').addEventListener('input', event => {
  if (event.target.value || !state.search) return;
  state.search = '';
  state.visibleCount = 48;
  render();
});
el('#favorites-button').addEventListener('click', () => {
  state.favoritesOnly = !state.favoritesOnly;
  state.visibleCount = 48;
  render();
  el('#catalog').scrollIntoView();
});
el('#favorites-back').addEventListener('click', () => {
  state.favoritesOnly = false;
  state.visibleCount = 48;
  render();
  el('#catalog').scrollIntoView({ behavior: 'smooth', block: 'start' });
});
function resetFilters() {
  const maxPrice = Number(el('#price-range').max);
  state.search = '';
  state.category = 'all';
  state.edition = 'all';
  state.artist = '';
  state.label = '';
  state.stockOnly = false;
  state.maxPrice = maxPrice;
  state.favoritesOnly = false;
  state.visibleCount = 48;
  el('#header-search').value = '';
  el('#artist-filter').value = '';
  el('#label-filter').value = '';
  el('#stock-only').checked = false;
  el('#price-range').value = maxPrice;
  el('#price-output').textContent = money(maxPrice);
  document.querySelector('input[name="category"][value="all"]').checked = true;
  document.querySelector('input[name="edition"][value="all"]').checked = true;
  render();
}
document.querySelectorAll('[data-reset-filters]').forEach(button => button.addEventListener('click', resetFilters));
el('#filter-toggle').addEventListener('click', () => el('#filters').classList.toggle('open'));
el('#load-more').addEventListener('click', () => {
  state.visibleCount += 48;
  render();
});
el('.menu-toggle').addEventListener('click', event => {
  const open = el('#main-nav').classList.toggle('open');
  event.currentTarget.setAttribute('aria-expanded', String(open));
});

function readCart() {
  try {
    const ids = JSON.parse(localStorage.getItem('soyuz-cart') || '[]');
    return Array.isArray(ids) ? ids.filter(id => typeof id === 'string' || Number.isSafeInteger(id)) : [];
  } catch {
    return [];
  }
}

function cartLimit(product) {
  if (product.available === false) return 0;
  return product.stock == null ? 99 : Number.isSafeInteger(product.stock) ? Math.max(0, Math.min(99, product.stock)) : 0;
}

function cartLines() {
  const counts = new Map();
  state.cart.forEach(id => counts.set(id, (counts.get(id) || 0) + 1));
  const result = [];
  let total = 0;
  let invalid = counts.size > 100;
  for (const [id, quantity] of counts) {
    const product = products.find(item => item.id === id);
    if (!product) {
      invalid = true;
      continue;
    }
    const limit = cartLimit(product);
    const minor = Math.round(product.price * 100);
    const priced = Number.isSafeInteger(minor) && minor > 0 && minor <= 1000000000 && minor / 100 === Number(product.price);
    if (!priced || quantity > limit) invalid = true;
    if (priced) total += minor * quantity;
    const ean = checkoutDemo ? demoBarcodes?.get(product) : product.ean;
    result.push({ product, limit, priced, line: { ean, quantity, unit_price_minor: minor } });
  }
  const verified = !!checkSnapshot && result.length > 0 && result.every(({ product }) =>
    product.shadowCatalogVersion === 1 && typeof product.ean === 'string' && /^[0-9]{1,80}$/.test(product.ean));
  return { result, total, invalid, verified };
}

function renderCart() {
  const { result, total, invalid, verified } = cartLines();
  const lines = result.map(({ product, limit, priced, line }) => {
    const id = product.id;
    const { quantity, unit_price_minor: minor } = line;
    const name = productDisplayName(product);
    const title = [name.title, name.details].filter(Boolean).join(' ');
    const label = safe([name.artist, title].join(' '));
    const barcode = checkoutDemo ? '<br><small>' + (line.ean ? 'Штрихкод ' + safe(line.ean)
      : 'Штрихкод не указан или неоднозначен') + '</small>' : '';
    const problem = !priced || !limit ? 'Нет в наличии' : quantity > limit ? `Доступно до ${limit} шт.` : '';
    return `<div class="cart-line local-cart-line" data-offer="${safe(id)}">
      <div><b>${safe(name.artist)}</b>${title ? `<br><small>${safe(title)}</small>` : ''}${barcode}
      ${problem ? `<div class="cart-warning">${problem}</div>` : ''}</div>
      <strong>${priced ? money(quantity * minor / 100) : '—'}</strong>
      <div class="local-cart-count">
        <button type="button" data-step="-1" aria-label="Уменьшить количество ${label}" ${quantity <= 1 ? 'disabled' : ''}>−</button>
        <span>${quantity}</span>
        <button type="button" data-step="1" aria-label="Увеличить количество ${label}" ${quantity >= limit || !priced ? 'disabled' : ''}>+</button>
        <small>${priced ? '× ' + money(minor / 100) : ''}</small>
      </div>
      <button type="button" data-remove aria-label="Удалить ${label}">Удалить</button>
    </div>`;
  });
  el('#cart-items').innerHTML = lines.join('') || '<p>Корзина пока пуста.</p>';
  el('#cart-total').textContent = invalid ? '—' : money(total / 100);
  if (checkoutDemo) {
    el('.checkout-button').disabled = !result.length || invalid || !window.SoyuzCheckout?.preview;
    el('#cart-note').textContent = invalid ? 'Проверьте количество, наличие и цены товаров.'
      : 'Тест без списаний и резервов. Цены и наличие взяты из каталога сайта без сверки с Ozon.';
    updateDemoButton();
    return;
  }
  const available = window.SoyuzCheckout?.available;
  el('.checkout-button').disabled = !available || invalid || !verified;
  el('#cart-orders').hidden = !available;
  el('#cart-note').textContent = result.length > 100 ? 'В заказе может быть до 100 разных товаров.'
    : invalid ? 'Проверьте количество, наличие и цены товаров.'
    : !available || (result.length && !verified) ? 'Онлайн-оплата временно недоступна.'
    : result.length ? 'Проверим цены и наличие перед оформлением.' : '';
}

window.addEventListener('storage', event => {
  if (checkoutDemo) return;
  if (event.key !== 'soyuz-cart' && event.key !== null) return;
  state.cart = readCart();
  el('#cart-count').textContent = state.cart.length;
  if (el('#cart-dialog').open) renderCart();
});

el('#cart-button').addEventListener('click', () => {
  checkSnapshot?.();
  renderCart();
  el('#cart-dialog').showModal();
});
function updateDemoButton() {
  const start = el('#demo-start');
  start.disabled = !window.SoyuzCheckout?.preview || (!state.cart.length && !products.some(onSale));
  start.textContent = !window.SoyuzCheckout?.preview ? 'Тест недоступен'
    : start.disabled ? 'Нет доступных товаров'
    : state.cart.length ? 'Открыть тестовую корзину' : 'Добавить товар и начать';
}
if (checkoutDemo) {
  el('#checkout-demo').hidden = false;
  el('#account-button').hidden = true;
  el('#notification-button').hidden = true;
  el('#cart-title').textContent = 'Тестовая корзина';
  el('.checkout-button').textContent = 'Оформить тестовый заказ';
  el('#demo-start').addEventListener('click', () => {
    checkSnapshot?.();
    if (!state.cart.length) {
      const product = products.find(onSale);
      if (!product) return;
      state.cart.push(product.id);
      el('#cart-count').textContent = state.cart.length;
    }
    el('#cart-button').click();
  });
}
el('#notification-button').addEventListener('click', async () => {
  if (!window.SOYUZ_AUTH?.getSession()?.access_token) {
    el('#account-button').click();
    return;
  }
  renderNotifications();
  el('#notification-dialog').showModal();
  const unreadIds = availableNotifications().filter(item => !item.row.read_at).map(item => item.row.id);
  if (unreadIds.length) {
    try { await window.SOYUZ_AUTH.markNotificationsRead(unreadIds); } catch (error) { console.error(error); }
  }
});
el('.notification-close').addEventListener('click', () => el('#notification-dialog').close());
el('.notification-home').addEventListener('click', () => {
  el('#notification-dialog').close();
  window.scrollTo({ top: 0, behavior: 'smooth' });
});
el('.cart-dialog .close-button').addEventListener('click', () => el('#cart-dialog').close());
el('.product-close').addEventListener('click', () => el('#product-dialog').close());
el('#cart-items').addEventListener('click', event => {
  checkSnapshot?.();
  const button = event.target.closest('button');
  if (!button || button.disabled) return;
  const row = button.closest('[data-offer]');
  const product = products.find(item => String(item.id) === row.dataset.offer);
  if (!product) return;
  const id = product.id;
  const count = state.cart.filter(item => item === id).length;
  if (button.hasAttribute('data-remove')) state.cart = state.cart.filter(item => item !== id);
  else if (button.dataset.step === '1' && count < cartLimit(product)) state.cart.push(id);
  else if (button.dataset.step === '-1' && count > 1) state.cart.splice(state.cart.indexOf(id), 1);
  else return;
  const position = [...row.parentElement.children].indexOf(row);
  persist();
  el('#cart-count').textContent = state.cart.length;
  renderCart();
  const nextRow = el('#cart-items').children[position];
  const next = nextRow?.querySelector(`[data-step="${button.dataset.step}"]:enabled`) || nextRow?.querySelector('button:enabled');
  (next || el('.cart-dialog .close-button')).focus({ preventScroll: true });
});
el('.checkout-button').addEventListener('click', () => {
  checkSnapshot?.();
  const { result, invalid, verified } = cartLines();
  if (checkoutDemo) {
    if (result.length && !invalid) window.SoyuzCheckout?.preview?.(result.map(({ product, line }) => ({
      ...line, title: [product.artist, product.title].filter(Boolean).join(' · ')
    })));
    return;
  }
  if (invalid || !verified || !window.SoyuzCheckout?.available) return;
  const lines = result.map(item => item.line);
  window.SoyuzCheckout.open(lines, () => {
    checkSnapshot?.();
    const latest = cartLines();
    return latest.verified && !latest.invalid && JSON.stringify(latest.result.map(item => item.line)) === JSON.stringify(lines);
  });
});
el('#cart-orders').addEventListener('click', () => window.SoyuzCheckout?.orders());
el('#year').textContent = new Date().getFullYear();

function updatePriceRange() {
  const maxPrice = Math.ceil(products.reduce((max, p) => Math.max(max, p.price || 0), 1000) / 5000) * 5000;
  const range = el('#price-range');
  const unrestricted = Number(range.value) === Number(range.max);
  range.max = maxPrice;
  if (unrestricted) range.value = maxPrice;
  state.maxPrice = Number(range.value);
  el('#price-output').textContent = money(state.maxPrice);
}

function refreshShadowView() {
  updatePriceRange();
  render();
  if (el('#product-dialog').open) openProduct(products.find(item => item.id === openProductId));
  if (el('#cart-dialog').open) renderCart();
}

async function loadProducts() {
  try {
    const [response, overridesResponse] = await Promise.all([
      fetch('products.json', { cache: 'no-store' }),
      fetch(`admin-overrides.json?t=${Date.now()}`, { cache: 'no-store' }).catch(() => null)
    ]);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const baseProducts = await response.json();
    const legacyPages = location.hostname.endsWith('.github.io') && !window.SoyuzShadow.marked(baseProducts);
    const shadow = legacyPages ? undefined : await window.SoyuzShadow.read();
    const overrides = overridesResponse?.ok
      ? await overridesResponse.json()
      : { items: {}, added: [], deleted: [] };
    const deleted = new Set((overrides.deleted || []).map(String));
    const itemOverrides = overrides.items || {};
    const originals = new WeakMap();
    products = baseProducts
      .filter(product => !deleted.has(String(product.id)))
      .map(product => {
        const override = itemOverrides[String(product.id)] || {};
        const card = { ...product, ...override, id: product.id };
        if (checkoutDemo && override.specs) card.specs = { ...product.specs, ...override.specs };
        originals.set(card, product);
        return card;
      });
    const positions = new Map(products.map((product, index) => [String(product.id), index]));
    (overrides.added || []).forEach(product => {
      const id = String(product.id || '');
      if (!id || deleted.has(id)) return;
      if (positions.has(id)) products[positions.get(id)] = product;
      else {
        positions.set(id, products.length);
        products.push(product);
      }
    });
    if (legacyPages) {
      // Automatic archiving does not remove a product from the FBS assortment.
      const archivedCards = new Map(baseProducts.filter(p => p.ozonArchive).map(p => [String(p.id), p]));
      for (const product of products) {
        const source = archivedCards.get(String(product.id));
        if (source?.ozonArchive === 'auto') {
          product.ozonArchive = 'auto';
          product.stock = source.stock;
          product.available = source.available !== false && Number.isSafeInteger(source.stock) && source.stock > 0;
        } else if (source || product.ozonArchive) {
          product.available = false;
        }
      }
    }
    checkSnapshot = window.SoyuzShadow.apply(shadow, baseProducts, products, originals, refreshShadowView);
    if (checkoutDemo) demoBarcodes = window.SoyuzDemoBarcodes?.(baseProducts, products, originals);
    products.forEach(product => {
      product.categories = catalogCategories(product);
      product.category = product.categories[0] || '';
    });
    const validIds = new Set(products.map(product => product.id));
    state.cart = state.cart.filter(id => validIds.has(id));
    state.favorites = new Set([...state.favorites].filter(id => validIds.has(id)));
    const counts = products.reduce((acc, product) => {
      product.categories.forEach(category => {
        acc[category] = (acc[category] || 0) + 1;
      });
      return acc;
    }, {});
    const catalogTotal = el('#catalog-total');
    if (catalogTotal) {
      const plural = new Intl.PluralRules('ru-RU').select(products.length);
      const word = { one: 'товар', few: 'товара' }[plural] || 'товаров';
      catalogTotal.textContent = new Intl.NumberFormat('ru-RU').format(products.length) + ' ' + word;
      catalogTotal.hidden = false;
    }
    all('[data-count]').forEach(node => {
      node.textContent = node.dataset.count === 'all' ? products.length : (counts[node.dataset.count] || 0);
    });
    const canonicalArtists = new Map();
    products.forEach(product => {
      const artist = String(product.artist || '').trim();
      if (!artist) return;
      const key = normalizeSearchText(artist);
      const current = canonicalArtists.get(key);
      if (!current || artistNameScore(artist) > artistNameScore(current)) canonicalArtists.set(key, artist);
    });
    products.forEach(product => {
      const key = normalizeSearchText(product.artist);
      if (key && canonicalArtists.has(key)) product.artist = canonicalArtists.get(key);
    });
    artistNames = [...canonicalArtists.values()]
      .sort((a, b) => a.localeCompare(b, 'ru', { sensitivity: 'base' }));
    renderArtistList();
    populateLabelFilter();
    featuredProductsById = new Map(products.map(product => [String(product.id), product]));
    updatePriceRange();
    persist();
    render();
    if (el('#cart-dialog').open) renderCart();
    renderFeaturedCarousel();
  } catch (error) {
    el('#product-grid').innerHTML = '<p class="loading">Не удалось загрузить каталог. Обновите страницу.</p>';
    if (checkoutDemo) el('#demo-start').textContent = 'Обновите страницу';
    console.error(error);
  }
}

async function loadSiteContent() {
  try {
    const response = await fetch(`site-content.json?t=${Date.now()}`, { cache: 'no-store' });
    if (!response.ok) return;
    const content = await response.json();
    featuredConfig = content.newReleases || null;
    featuredPage = 0;
    renderFeaturedCarousel();
    const about = content.about || {};
    const aboutSection = el('#about');
    const headingSize = Math.min(88, Math.max(28, Number(about.headingFontSize) || 72));
    const bodySize = Math.min(28, Math.max(14, Number(about.bodyFontSize) || 22));
    aboutSection.style.setProperty('--about-heading-size', `${headingSize}px`);
    aboutSection.style.setProperty('--about-body-size', `${bodySize}px`);
    if (about.eyebrow) el('#about-eyebrow').textContent = about.eyebrow;
    if (about.heading) {
      const heading = el('#about-title');
      heading.textContent = '';
      String(about.heading).split(/\r?\n/).forEach((line, index, lines) => {
        const match = line.match(/^(.*?)(SOYUZ MUSIC\.?)$/i);
        if (match) {
          heading.append(document.createTextNode(match[1]));
          const emphasis = document.createElement('em');
          emphasis.textContent = match[2];
          heading.append(emphasis);
        } else {
          heading.append(document.createTextNode(line));
        }
        if (index < lines.length - 1) heading.append(document.createElement('br'));
      });
    }
    if (Array.isArray(about.paragraphs) && about.paragraphs.length) {
      const copy = el('#about-copy');
      copy.textContent = '';
      about.paragraphs.forEach((text, index) => {
        const paragraph = document.createElement('p');
        if (index === about.paragraphs.length - 1) paragraph.className = 'about-signature';
        String(text).split(/\r?\n/).forEach((line, lineIndex, lines) => {
          const labelPrefix = 'Компания СОЮЗ МЬЮЗИК';
          if (line.startsWith(labelPrefix)) {
            const labelLink = document.createElement('a');
            labelLink.className = 'about-label-link';
            labelLink.href = 'https://soyuz-music.ru/';
            labelLink.target = '_blank';
            labelLink.rel = 'noopener noreferrer';
            labelLink.title = 'Официальный сайт лейбла Soyuz Music';
            labelLink.textContent = 'СОЮЗ МЬЮЗИК';
            paragraph.append(document.createTextNode('Компания '), labelLink, document.createTextNode(line.slice(labelPrefix.length)));
          } else {
            paragraph.append(document.createTextNode(line));
          }
          if (lineIndex < lines.length - 1) paragraph.append(document.createElement('br'));
        });
        copy.append(paragraph);
      });
    }
  } catch (error) {
    console.error(error);
  }
}

loadSiteContent();
loadProducts();
