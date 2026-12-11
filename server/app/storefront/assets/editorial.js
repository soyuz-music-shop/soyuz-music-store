'use strict';
(() => {
  const make = (tag, cls, value) => {const e=document.createElement(tag);if(cls)e.className=cls;if(value!==undefined)e.textContent=String(value);return e;};
  const permittedImage = src => typeof src==='string' && (/^\/assets\/editorial-images\/[a-zA-Z0-9._-]+\.(?:webp|png|jpg|jpeg)$/.test(src) || /^\/api\/v1\/catalog\/content-media\/[a-f0-9]{64}$/.test(src) || /^\/api\/v1\/editorial\/images\/vk_-?\d+_\d+(?:_\d+)?\.(?:jpg|png|webp)$/.test(src));
  const date = value => {const d=new Date(value);return Number.isNaN(d.getTime())?'':new Intl.DateTimeFormat('ru-RU',{dateStyle:'long',timeZone:'Europe/Moscow'}).format(d);};
  function cards(list,container,type){
    const more=document.querySelector(type==='news'?'#news-more':'#article-more');
    const entries=Array.isArray(list)?list.filter(x=>x&&typeof x.id==='string'&&/^[a-zA-Z0-9_-]{1,100}$/.test(x.id)&&typeof x.title==='string'):[];
    let visible=9;
    function render(){
    container.replaceChildren();
    if(!entries.length){container.append(make('p','editorial-empty','Публикации скоро появятся.'));more.hidden=true;return;}
    for(const entry of entries.slice(0,visible)){
      if(!entry||typeof entry.id!=='string'||!/^[a-zA-Z0-9_-]{1,100}$/.test(entry.id)||typeof entry.title!=='string')continue;
      const card=make('article','editorial-card'),link=make('a','editorial-card-link');
      link.href='/publication.html?type='+type+'&id='+encodeURIComponent(entry.id);
      if(permittedImage(entry.image)) {const img=make('img','editorial-card-image');img.src=entry.image;img.alt='';img.loading='lazy';img.decoding='async';img.addEventListener('error',()=>img.remove(),{once:true});link.append(img);}
      const copy=make('span','editorial-card-copy');
      const published=date(entry.published_at);if(published)copy.append(make('time','editorial-date',published));
      copy.append(make('strong','editorial-card-title',entry.title));
      if(Array.isArray(entry.images)&&entry.images.length>1)copy.append(make('span','editorial-photo-count',entry.images.length+' фото'));
      if(entry.excerpt)copy.append(make('span','editorial-excerpt',entry.excerpt));
      copy.append(make('span','editorial-read','Читать →'));link.append(copy);card.append(link);container.append(card);
    }
    more.hidden=visible>=entries.length;
    }
    more.addEventListener('click',()=>{visible+=9;render();});render();
  }
  fetch('/api/v1/editorial',{cache:'no-store',credentials:'same-origin'}).then(r=>{if(!r.ok)throw Error('feed');return r.json();}).then(data=>{
    const news=document.querySelector('#news-items'),articles=document.querySelector('#article-items');
    if(news)cards(data.news,news,'news');
    if(articles)cards(data.articles,articles,'articles');
  }).catch(()=>{for(const selector of ['#news-items','#article-items']){const target=document.querySelector(selector);if(target)target.replaceChildren(make('p','editorial-empty','Не удалось загрузить публикации. Попробуйте обновить страницу.'));}});
})();
