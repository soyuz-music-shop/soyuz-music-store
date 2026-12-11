'use strict';
(() => {
  const make = (tag, cls, value) => {const e=document.createElement(tag);if(cls)e.className=cls;if(value!==undefined)e.textContent=String(value);return e;};
  const params=new URLSearchParams(location.search),type=params.get('type'),id=params.get('id');
  const target=document.querySelector('#publication-content'),back=document.querySelector('#publication-back');
  const fail=()=>target.replaceChildren(make('p','editorial-empty','Публикация не найдена.'));
  if(!['news','articles'].includes(type)||!id||!/^[a-zA-Z0-9_-]{1,100}$/.test(id)){fail();return;}
  back.href=type==='news'?'/#news-feed':'/#music-articles';
  fetch('/api/v1/editorial',{cache:'no-store',credentials:'same-origin'}).then(r=>{if(!r.ok)throw Error('feed');return r.json();}).then(data=>{
    const item=Array.isArray(data[type])&&data[type].find(x=>x.id===id);
    if(!item||typeof item.title!=='string'||!item.title.trim()){fail();return;}
    const label=make('p','eyebrow',type==='news'?'Новости и новинки':'Музыкальные статьи');
    const title=make('h1','',item.title);document.title=item.title+' — Союз Мьюзик';
    const date=new Date(item.published_at);const content=[label,title];
    if(!Number.isNaN(date.getTime()))content.push(make('time','editorial-date',new Intl.DateTimeFormat('ru-RU',{dateStyle:'long',timeZone:'Europe/Moscow'}).format(date)));
    if(typeof item.image==='string' && (/^\/assets\/editorial-images\/[a-zA-Z0-9._-]+\.(?:webp|png|jpg|jpeg)$/.test(item.image)||/^\/api\/v1\/catalog\/content-media\/[a-f0-9]{64}$/.test(item.image)||/^\/api\/v1\/editorial\/images\/vk_-?\d+_\d+\.(?:jpg|png|webp)$/.test(item.image))){const img=make('img','publication-image');img.src=item.image;img.alt='';content.push(img);}
    const body=make('div','publication-body');for(const paragraph of String(item.body||'').split(/\n\s*\n/).map(x=>x.trim()).filter(Boolean))body.append(make('p','',paragraph));
    if(!body.children.length)body.append(make('p','',item.excerpt||''));content.push(body);
    if(typeof item.source_url==='string'){try{const u=new URL(item.source_url);if(u.protocol==='https:'&&['vk.com','www.vk.com','vk.ru','www.vk.ru'].includes(u.hostname)){const a=make('a','publication-source',item.external_only?'Читать полностью во ВКонтакте ↗':'Оригинал во ВКонтакте ↗');a.href=u.href;a.target='_blank';a.rel='noopener noreferrer';content.push(a);}}catch(_){}}
    target.replaceChildren(...content);
  }).catch(()=>target.replaceChildren(make('p','editorial-empty','Не удалось загрузить публикацию. Попробуйте обновить страницу.')));
})();
